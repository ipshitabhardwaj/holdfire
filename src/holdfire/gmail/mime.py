"""RFC 5322 building and parsing shared by the real adapter and fixtures."""
import re
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses

from ..policy.classify import address
from ..policy.model import DeliveryReport, Message
from .port import OutgoingMessage

KEEP_HEADERS = ("auto-submitted", "precedence", "x-autoreply", "x-autorespond", "x-holdfire-draft",
                "message-id", "in-reply-to", "references", "x-failed-recipients")


def reply_subject(subject: str) -> str:
    return subject if re.match(r"\s*re:", subject or "", re.I) else f"Re: {subject or ''}"


def build(message: OutgoingMessage) -> bytes:
    m = EmailMessage(policy=policy.SMTP)
    m["From"], m["To"], m["Subject"] = message.sender, message.to, message.subject
    m["X-Holdfire-Draft"] = message.draft_key
    if message.in_reply_to:
        m["In-Reply-To"] = message.in_reply_to
        m["References"] = message.references or message.in_reply_to
    m.set_content(message.body)
    return m.as_bytes()


def _text(part) -> str:
    try:
        return part.get_content()
    except (LookupError, ValueError, KeyError):
        raw = part.get_payload(decode=True) or b""
        return raw.decode("utf-8", "replace")


def _report(msg) -> DeliveryReport | None:
    for part in msg.walk():
        if part.get_content_type() != "message/delivery-status":
            continue
        action = status = None
        recipients = []
        payload = part.get_payload()
        blocks = payload if isinstance(payload, list) else []
        for block in blocks:
            action = action or (block.get("Action") and str(block["Action"]).strip().lower())
            status = status or (block.get("Status") and str(block["Status"]).strip())
            for name in ("Final-Recipient", "Original-Recipient"):
                if block.get(name):
                    recipients.append(str(block[name]).split(";")[-1].strip().lower())
        return DeliveryReport(action, status, tuple(dict.fromkeys(recipients)))
    failed = msg.get("X-Failed-Recipients")
    if failed:
        return DeliveryReport(None, None, tuple(a.strip().lower() for a in str(failed).split(",")))
    return None


def parse(raw: bytes, *, message_id: str, thread_id: str, at: datetime) -> Message:
    try:
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        headers = {k: str(msg[k]) for k in KEEP_HEADERS if msg[k] is not None}
        sender = address(str(msg.get("From", "")))
        recipients = tuple(a.lower() for _, a in getaddresses(
            [str(v) for h in ("To", "Cc", "Bcc") for v in msg.get_all(h, [])]) if a)
        plain, html = [], []
        for part in msg.walk():
            if part.is_multipart() or part.get_content_disposition() == "attachment":
                continue
            if part.get_content_type() == "text/plain":
                plain.append(_text(part))
            elif part.get_content_type() == "text/html":
                html.append(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", _text(part))))
        text = "\n".join(plain or html)
        return Message(message_id, thread_id, sender, recipients, at, str(msg.get("Subject", "")),
                       text, headers, _report(msg), readable=bool(sender and (plain or html)))
    except Exception:           # malformed mail must never look like "no mail"
        return Message(message_id, thread_id, "", (), at, readable=False)
