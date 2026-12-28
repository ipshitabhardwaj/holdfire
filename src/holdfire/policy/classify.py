"""Message classification (specification section 8). Pure and deterministic."""
import re
from datetime import date, datetime
from email.utils import parseaddr

from ..domain.deadlines import bounce_wait_until, ooo_wait_until
from .model import Message, MessageClass, Observation

HEADER_DRAFT_KEY = "x-holdfire-draft"

PUBLIC_DOMAINS = frozenset("""gmail.com googlemail.com outlook.com hotmail.com live.com msn.com
yahoo.com yahoo.co.in yahoo.co.uk ymail.com icloud.com me.com mac.com aol.com proton.me
protonmail.com pm.me zoho.com zohomail.com gmx.com gmx.net mail.com yandex.com yandex.ru
rediffmail.com qq.com 163.com 126.com fastmail.com hey.com tutanota.com""".split())

DAEMONS = ("mailer-daemon", "postmaster")

OOO_PHRASES = re.compile(
    r"out of (the )?office|\bo\.?o\.?o\b|on (annual |sick |parental |maternity |paternity )?leave\b"
    r"|on vacation|automatic reply|auto[- ]?reply|away from (the office|my (desk|email))"
    r"|limited access to (my )?e?-?mail", re.I)

OPT_OUT_PHRASES = re.compile(
    r"\bunsubscribe\b|\bremove me\b|\btake me off\b|\bopt(ing)?[ -]?out\b"
    r"|\bstop (e-?mailing|contacting|messaging|sending|writing)\b"
    r"|\b(do not|don'?t|please don'?t|never) (e-?mail|contact|message|write to) me\b"
    r"|\bnot interested\b.{0,40}\b(e-?mail|contact)", re.I | re.S)

_MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
_MONTH = r"(january|february|march|april|may|june|july|august|september|october|november|december" \
         r"|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?"
_DATE = (r"(?:(?P<iso>\d{4}-\d{2}-\d{2})"
         r"|(?P<d1>\d{1,2})(?:st|nd|rd|th)?\s+(?P<m1>" + _MONTH + r")(?:,?\s+(?P<y1>\d{4}))?"
         r"|(?P<m2>" + _MONTH + r")\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?(?!\d)(?:,?\s+(?P<y2>\d{4}))?)")
_CUE = (r"(?:back(?:\s+in(?:\s+the)?\s+office)?(?:\s+on)?|return(?:ing)?(?:\s+on)?"
        r"|until|till|through)\s*:?\s+(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?(?:the\s+)?")
_RETURN = re.compile(r"\b" + _CUE + _DATE + r"\b", re.I)


def address(value: str) -> str:
    return parseaddr(value or "")[1].strip().lower()


def domain_of(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].lower()


def parse_return_date(text: str, sent_at: datetime) -> date | None:
    """A return date only when exactly one is stated after a return cue."""
    found: set[date] = set()
    for m in _RETURN.finditer(text or ""):
        try:
            if m["iso"]:
                d = date.fromisoformat(m["iso"])
            else:
                name = (m["m1"] or m["m2"]).rstrip(".").lower()[:3]
                month = next(v for k, v in _MONTHS.items() if k.startswith(name))
                day = int(m["d1"] or m["d2"])
                year = m["y1"] or m["y2"]
                d = date(int(year) if year else sent_at.year, month, day)
                if not year and d < sent_at.date():
                    d = d.replace(year=d.year + 1)
        except ValueError:
            return None
        found.add(d)
    if len(found) != 1:
        return None
    d = found.pop()
    return d if d >= sent_at.date() else None


def strip_quoted(text: str) -> str:
    """Drop quoted history so our own words are not read as the other person's."""
    out = []
    for line in (text or "").splitlines():
        if re.match(r"\s*On .{0,200}wrote:\s*$", line) or line.strip().startswith(
                ("-----Original Message", "________________________________")):
            break
        if not line.lstrip().startswith(">"):
            out.append(line)
    return "\n".join(out)


def has_auto_header(headers: dict) -> bool:
    auto = headers.get("auto-submitted", "").split(";")[0].strip().lower()
    if auto and auto != "no":
        return True
    if headers.get("precedence", "").strip().lower() == "auto_reply":
        return True
    return "x-autoreply" in headers or "x-autorespond" in headers


def _is_delivery_report(m: Message) -> bool:
    local = m.sender.split("@")[0]
    return m.report is not None or local in DAEMONS


def classify(m: Message, *, mailbox_email: str, recipient_email: str, thread_id: str,
             known_draft_keys: frozenset[str], known_message_ids: frozenset[str]) -> Observation | None:
    """Return an observation, or None when the message is unrelated to this sequence."""
    mailbox, recipient = mailbox_email.lower(), recipient_email.lower()
    in_thread = m.thread_id == thread_id

    def obs(cls, wait=None):
        return Observation(m.id, cls, m.at, wait, m.sender)

    if m.id in known_message_ids or m.headers.get(HEADER_DRAFT_KEY) in known_draft_keys:
        return obs(MessageClass.OWN)
    if m.sender == mailbox:
        return obs(MessageClass.MANUAL_FOLLOW_UP) if recipient in m.recipients else None

    if _is_delivery_report(m):
        rep = m.report
        related = in_thread or (rep is not None and recipient in rep.recipients) \
            or (rep is None or not rep.recipients) and recipient in (m.text or "").lower()
        if not related:
            return None
        if rep:
            action, status = (rep.action or "").lower(), rep.status or ""
            if action == "failed" or status.startswith("5."):
                return obs(MessageClass.BOUNCE_PERMANENT)
            if action == "delayed" or status.startswith("4."):
                return obs(MessageClass.BOUNCE_TRANSIENT, bounce_wait_until(m.at))
        return obs(MessageClass.UNCLASSIFIED)

    from_recipient = m.sender == recipient
    colleague = (not from_recipient and not in_thread
                 and domain_of(m.sender) == domain_of(recipient)
                 and domain_of(recipient) not in PUBLIC_DOMAINS)
    if not (from_recipient or in_thread or colleague):
        return None
    if not m.readable:
        return obs(MessageClass.UNCLASSIFIED)

    body = strip_quoted(m.text)
    words = f"{m.subject}\n{body}"
    auto = has_auto_header(m.headers)
    if auto:
        returning = parse_return_date(words, m.at)
        if returning:
            return obs(MessageClass.AUTO_REPLY_DATED, ooo_wait_until(returning))
        return obs(MessageClass.AUTO_REPLY_UNDATED)
    opted_out = bool(OPT_OUT_PHRASES.search(body))
    if not opted_out and OOO_PHRASES.search(words):
        return obs(MessageClass.AUTO_REPLY_UNDATED)     # a phrase alone never sends
    if from_recipient or in_thread:
        return obs(MessageClass.OPT_OUT if opted_out else MessageClass.HUMAN_REPLY)
    if not body.strip() and not m.subject.strip():
        return obs(MessageClass.UNCLASSIFIED)
    return obs(MessageClass.COLLEAGUE)
