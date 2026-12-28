"""Live check of the main promise, between your own two accounts: a real reply holds the follow-up.

Sends one test email, waits for you, then runs the ordinary worker once. It works in a throwaway
database with the minimum gap shortened from 24 hours to one second, so your real rows and the
normal timing rules are untouched. Prints states and reason codes, never message content.
"""
import base64
import secrets
import time
import uuid
from datetime import timedelta

from cryptography.fernet import InvalidToken

from .app import Holdfire
from .config import Cipher
from .domain.config import Policy
from .gmail import mime, port
from .gmail.real import RealGmail
from .tempdb import temporary_database

SUBJECT = "Holdfire reply test"


def verify_reply(settings, mailbox_email: str, recipient: str, *, gmail=None, clock=None, ask=input,
                 sleep=time.sleep) -> int:
    if gmail is None and settings.gmail != "real":
        raise SystemExit("Set HOLDFIRE_GMAIL=real. This command talks to Google.")
    mailbox_email, recipient = mailbox_email.strip().lower(), recipient.strip().lower()
    if recipient not in {a.strip().lower() for a in settings.allowed_recipients}:
        raise SystemExit("The recipient must be listed in HOLDFIRE_ALLOWED_RECIPIENTS.")
    if not settings.secret_key:
        raise SystemExit("Set HOLDFIRE_SECRET_KEY to the key you used for holdfire auth.")

    saved = settings.build()
    try:
        with saved.db.tx() as t:
            row = t.one("SELECT * FROM mailboxes WHERE email = %s", (mailbox_email,))
    finally:
        saved.close()
    if not row or not row["credentials_encrypted"]:
        raise SystemExit("Connect the mailbox first: holdfire auth")
    cipher = Cipher(settings.secret_key)
    encrypted = bytes(row["credentials_encrypted"])
    try:
        cipher.decrypt(encrypted)
    except InvalidToken:
        raise SystemExit("This key cannot read the saved login. Run holdfire auth again with the current key.") \
            from None
    gmail = gmail or RealGmail(settings.allowed_recipients)

    with temporary_database(settings.owner_database_url, settings.app_password) as dsn:
        hf = Holdfire(dsn, gmail, clock=clock, cipher=cipher, cfg=Policy(min_gap=timedelta(seconds=1)))
        try:
            return _run(hf, mailbox_email, recipient, encrypted, ask, sleep)
        finally:
            hf.close()


def _run(hf, mailbox_email, recipient, encrypted, ask, sleep) -> int:
    mailbox_id = hf.api.add_mailbox(mailbox_email, secrets.token_urlsafe(32), encrypted)
    with hf.db.tx() as t:
        mbx = hf.mailbox_ref(t.one("SELECT * FROM mailboxes WHERE id = %s", (mailbox_id,)))
    key = secrets.token_hex(16)
    subject = f"{SUBJECT} {key[:6]}"                 # new each run, so Gmail starts a new conversation
    message = port.OutgoingMessage(mbx.email, recipient, subject, "Holdfire reply test. Please reply.", key,
                                   None, None)
    raw = base64.urlsafe_b64encode(mime.build(message)).decode()
    draft_id = hf.gmail._request(mbx, "POST", "/drafts", json={"message": {"raw": raw}})["id"]
    first = hf.gmail.send_draft(mbx, draft_id, hf.cfg.api_timeout_seconds)
    if first.outcome != port.ACCEPTED:
        print(f"The first email was not accepted: {first.outcome} {first.reason or ''}")
        return 1
    initial = hf.gmail.get_message(mbx, first.message_id)
    body = hf.api.create_sequence(
        mailbox_id=mailbox_id, key=uuid.uuid4().hex, request_hash="verify-reply", recipient=recipient,
        thread_id=first.thread_id, initial_message_id=first.message_id, initial_sent_at=initial.at,
        steps=[{"step_no": 1, "delay_hours": 0, "body": "Holdfire follow-up test."}])
    sequence_id = uuid.UUID(body["id"])

    print(f"\nSent '{subject}' to {recipient}. A follow-up is scheduled.\n")
    ask(f"Now open {recipient}, reply or send a new email to {mailbox_email}, then come back and press Enter... ")
    print("Waiting 10 seconds for Gmail, then running the worker once.")
    sleep(10)
    hf.sender("verify-reply").run_once()

    view = hf.api.get_sequence(mailbox_id, sequence_id)
    step = view["steps"][0]
    seen = sorted({o["class"] for o in view["observations"]})
    calls = step["send_calls"]
    print(f"\n  follow-up state : {step['state']}\n  reason          : {step['reason'] or '-'}"
          f"\n  seen in mailbox : {', '.join(seen) or 'nothing'}\n  follow-ups sent : {calls}\n")
    if calls == 0 and "HUMAN_REPLY" in seen:
        print("HELD: Holdfire saw your reply and did not send the follow-up.")
        return 0
    if step["state"] == "SENT":
        print("SENT: Holdfire saw no reply, so it sent the follow-up. If you had replied, that is a failure.")
    else:
        print("The follow-up was not sent, but no ordinary reply was recorded. See the reason above.")
    return 2
