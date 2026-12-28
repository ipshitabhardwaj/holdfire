"""holdfire: migrate, serve, worker, auth, mailbox, sequence tools and the demo."""
import argparse
import os
import json
import secrets
import sys
import threading

from .config import Settings
from .observability import log


def _print(value):
    print(json.dumps(value, indent=2, default=str))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="holdfire")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="apply migrations (uses HOLDFIRE_OWNER_DATABASE_URL)")
    sub.add_parser("keygen", help="print a new HOLDFIRE_SECRET_KEY")
    serve = sub.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--with-worker", action="store_true")
    sub.add_parser("worker", help="run sender, reaper, reconciler and cleaner")
    add = sub.add_parser("add-fake-mailbox", help="register a fake mailbox and print its API token")
    add.add_argument("email")
    auth = sub.add_parser("auth", help="connect one of your own Gmail test accounts")
    auth.add_argument("--client-secrets", required=True)
    auth.add_argument("--no-browser", action="store_true")
    for name in ("status", "cancel"):
        c = sub.add_parser(name)
        c.add_argument("sequence_id")
        c.add_argument("--mailbox", required=True)
    sub.add_parser("report", help="SQL report")
    demo = sub.add_parser("demo", help="narrated scenarios against the fake mailbox")
    demo.add_argument("name", nargs="?", default="all")
    verify = sub.add_parser("verify-gmail", help="day-0 experiments between your own two accounts")
    verify.add_argument("--mailbox", required=True)
    verify.add_argument("--recipient", required=True)
    live = sub.add_parser("verify-reply", help="live check: a real reply holds the follow-up")
    live.add_argument("--mailbox", required=True)
    live.add_argument("--recipient", required=True)
    web = sub.add_parser("web-demo", help="the live reply check as a web page")
    web.add_argument("--mailbox", default=os.environ.get("HOLDFIRE_DEMO_MAILBOX"))
    web.add_argument("--recipient", default=os.environ.get("HOLDFIRE_ALLOWED_RECIPIENTS", "").split(",")[0])
    web.add_argument("--port", type=int, default=8800)
    args = p.parse_args(argv)
    log.configure()

    if args.cmd == "keygen":
        from cryptography.fernet import Fernet
        print(Fernet.generate_key().decode())
        return 0
    settings = Settings.load()
    if args.cmd == "migrate":
        from .store.migrate import migrate
        _print({"applied": migrate(settings.owner_database_url, settings.app_password)})
        return 0
    if args.cmd == "demo":
        from .demo import run_demo
        return run_demo(settings, args.name)
    if args.cmd == "verify-gmail":
        from .verify_gmail import verify_gmail
        return verify_gmail(settings, args.mailbox, args.recipient)

    if args.cmd == "verify-reply":
        from .verify_reply import verify_reply
        return verify_reply(settings, args.mailbox, args.recipient)

    if args.cmd == "web-demo":
        from .web_demo import serve
        if not args.mailbox:
            raise SystemExit("Pass --mailbox, or set HOLDFIRE_DEMO_MAILBOX.")
        return serve(settings, args.mailbox, args.recipient, args.port)

    hf = settings.build()

    def mailbox_row(email):
        with hf.db.tx() as t:
            row = t.one("SELECT * FROM mailboxes WHERE email = %s", (email.lower(),))
        if not row:
            raise SystemExit("No such mailbox.")
        return row

    try:
        if args.cmd == "serve":
            import uvicorn
            from .api.routes import create_app
            api = create_app(hf)
            stop = threading.Event()
            if settings.gmail == "fake":
                from .api import dev
                if args.host not in ("127.0.0.1", "localhost", "0.0.0.0"):
                    raise SystemExit("Refusing to expose fake-mailbox endpoints on that host.")
                dev.mount(api, hf, "me@fake.test")
            if args.with_worker:
                from .worker.runner import run
                threading.Thread(target=run, args=(hf, stop), daemon=True).start()
            uvicorn.run(api, host=args.host, port=args.port, log_level="warning")
            stop.set()
        elif args.cmd == "worker":
            from .worker.runner import run
            try:
                run(hf)
            except KeyboardInterrupt:
                pass
        elif args.cmd == "add-fake-mailbox":
            if settings.gmail != "fake":
                raise SystemExit("Only with HOLDFIRE_GMAIL=fake.")
            token = secrets.token_urlsafe(32)
            hf.api.add_mailbox(args.email, token)
            print(f"API token (shown once): {token}")
        elif args.cmd == "auth":
            if settings.gmail != "real":
                raise SystemExit("Set HOLDFIRE_GMAIL=real first.")
            from .gmail.oauth import authorise
            email, credentials = authorise(args.client_secrets, open_browser=not args.no_browser)
            token = secrets.token_urlsafe(32)
            hf.api.add_mailbox(email, token, hf.cipher.encrypt(credentials))
            print(f"Connected {email}.\nAPI token (shown once): {token}")
        elif args.cmd == "status":
            _print(hf.api.get_sequence(mailbox_row(args.mailbox)["id"], args.sequence_id))
        elif args.cmd == "cancel":
            _print(hf.api.cancel(mailbox_row(args.mailbox)["id"], args.sequence_id))
        elif args.cmd == "report":
            from .observability.report import report
            _print(report(hf.db))
        return 0
    finally:
        hf.close()


if __name__ == "__main__":
    sys.exit(main())
