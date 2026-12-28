"""Deciding whether a mailbox shows that a step was sent. Pure."""
from dataclasses import dataclass
from datetime import timedelta

from ..domain.states import Result
from ..gmail.port import body_hash
from ..policy.classify import HEADER_DRAFT_KEY
from ..policy.model import Message

CLOCK_SKEW = timedelta(seconds=60)


@dataclass(frozen=True)
class SentProof:
    message: Message
    attempt_id: object | None       # None when the message cannot be credited to one attempt
    extra_ids: tuple[str, ...] = () # further messages on this step's keys: duplicates


def could_have_sent(a: dict) -> bool:
    return a["call_started_at"] is not None and a["result"] != Result.NOT_SENT


def find_sent(step: dict, attempts: list[dict], messages, *, mailbox_email: str, recipient: str,
              thread_id: str, known_ids: set[str]) -> SentProof | None:
    own = sorted((m for m in messages if m.sender == mailbox_email.lower()), key=lambda m: (m.at, m.id))
    keys = {a["draft_key"] for a in attempts} | ({step["draft_key"]} if step["draft_key"] else set())
    hits = [m for m in own if m.headers.get(HEADER_DRAFT_KEY) in keys]
    if hits:
        first = hits[0]
        key = first.headers[HEADER_DRAFT_KEY]
        reported = [a for a in attempts if first.id in (a["gmail_message_id"], a["reported_message_id"])]
        candidates = reported or [a for a in attempts if a["draft_key"] == key and could_have_sent(a)]
        return SentProof(first, candidates[0]["id"] if len(candidates) == 1 else None,
                         tuple(m.id for m in hits[1:]))
    # Header stripped: thread, recipient, time and body hash, and only a single unambiguous match.
    matches: dict[str, tuple[Message, list]] = {}
    for a in attempts:
        if not could_have_sent(a):
            continue
        for m in own:
            if (m.thread_id == thread_id and recipient.lower() in m.recipients
                    and HEADER_DRAFT_KEY not in m.headers and m.id not in known_ids
                    and m.at >= a["call_started_at"] - CLOCK_SKEW and body_hash(m.text) == a["body_hash"]):
                matches.setdefault(m.id, (m, []))[1].append(a)
    if len(matches) == 1:
        message, candidates = next(iter(matches.values()))
        return SentProof(message, candidates[0]["id"] if len(candidates) == 1 else None)
    return None
