"""Day-0 experiments against real Gmail, between your own two accounts.

Sends two short test messages from the connected mailbox to one allow-listed address.
Records only yes/no answers, status codes and timings: no content.
"""
import secrets
import time

from .gmail import port
from .gmail.real import API, RealGmail


def verify_gmail(settings, mailbox_email: str, recipient: str, gmail: RealGmail | None = None,
                 sleep=time.sleep, out: str = "docs/gmail-findings-run.md") -> int:
    if gmail is None and settings.gmail != "real":
        raise SystemExit("Set HOLDFIRE_GMAIL=real. This command talks to Google.")
    recipient = recipient.strip().lower()
    if recipient not in {a.strip().lower() for a in settings.allowed_recipients}:
        raise SystemExit("The recipient must be listed in HOLDFIRE_ALLOWED_RECIPIENTS.")
    hf = settings.build()
    try:
        with hf.db.tx() as t:
            row = t.one("SELECT * FROM mailboxes WHERE email = %s", (mailbox_email.lower(),))
        if not row:
            raise SystemExit("Connect the mailbox first: holdfire auth")
        mbx = hf.mailbox_ref(row)
        gmail = gmail or hf.gmail
        findings: list[tuple[str, str]] = []

        def note(question, answer):
            findings.append((question, str(answer)))
            print(f"{question}: {answer}")

        def draft(thread_id, subject, reply_to=None):
            key = secrets.token_hex(16)
            message = port.OutgoingMessage(mbx.email, recipient, subject, "Holdfire test message.", key,
                                           reply_to, reply_to)
            if thread_id:
                return key, gmail.create_draft(mbx, thread_id, message)
            import base64
            from .gmail import mime
            raw = base64.urlsafe_b64encode(mime.build(message)).decode()
            return key, gmail._request(mbx, "POST", "/drafts", json={"message": {"raw": raw}})["id"]

        _, first_draft = draft(None, "Holdfire day-0 test")
        first = gmail.send_draft(mbx, first_draft, 30)
        note("initial test send", first.outcome)
        if first.outcome != port.ACCEPTED:
            return 1
        initial = gmail.get_message(mbx, first.message_id)
        key, draft_id = draft(first.thread_id, "Re: Holdfire day-0 test", initial.headers.get("message-id"))
        started = time.monotonic()
        sent = gmail.send_draft(mbx, draft_id, 30)
        note("follow-up send", sent.outcome)
        if sent.outcome != port.ACCEPTED:
            return 1
        stored = gmail.get_message(mbx, sent.message_id)
        note("custom header survives drafts.send", "yes" if stored.headers.get("x-holdfire-draft") == key else "NO")
        note("follow-up kept the same thread on the sender side", "yes" if stored.thread_id == first.thread_id else "NO")
        note("draft gone after send", "yes" if not gmail.get_draft(mbx, draft_id).exists else "NO")
        second = gmail.http.post(f"{API}/drafts/send", json={"id": draft_id},
                                 headers={"Authorization": f"Bearer {gmail._token(mbx)}"})
        note("second send of the same draft id returns HTTP", second.status_code)
        for label, check in (
            ("seconds until visible in search", lambda: sent.message_id in gmail.search_messages(
                mbx, mbx.email, initial.at.replace(microsecond=0) - hf.cfg.min_gap)),
            ("seconds until visible in the thread", lambda: any(
                m.id == sent.message_id for m in gmail.get_thread(mbx, first.thread_id))),
        ):
            for _ in range(60):
                if check():
                    note(label, f"{time.monotonic() - started:.1f}")
                    break
                sleep(1)
            else:
                note(label, "more than 60")
        with open(out, "w", encoding="utf-8") as f:
            f.write("# Gmail findings (one run)\n\n| Question | Answer |\n|---|---|\n")
            f.writelines(f"| {q} | {a} |\n" for q, a in findings)
        print(f"\nWritten to {out}. Check threading in the recipient mailbox by eye; see docs/gmail-findings.md.")
        return 0
    finally:
        hf.close()
