"""decide(snapshot, now): apply every rule, take the most restrictive verdict."""
from datetime import datetime

from ..domain.config import Policy
from ..domain.deadlines import timing
from .classify import classify
from .model import (STOP_CLASSES, Decision, MessageClass, Observation, Snapshot, Verdict)

_VERDICT = {
    **{c: Verdict.STOP for c in STOP_CLASSES},
    MessageClass.AUTO_REPLY_UNDATED: Verdict.REVIEW,
    MessageClass.COLLEAGUE: Verdict.REVIEW,
    MessageClass.UNCLASSIFIED: Verdict.REVIEW,
}


def decide(snap: Snapshot, now: datetime, cfg: Policy = Policy()) -> Decision:
    dismissed = {o.message_id for o in snap.stored if o.dismissed}
    stored_ids = {(o.message_id, o.cls) for o in snap.stored}
    fresh: list[Observation] = []
    for m in snap.messages:
        if m.id == snap.initial_message_id or m.id in dismissed:
            continue
        o = classify(m, mailbox_email=snap.mailbox_email, recipient_email=snap.recipient_email,
                     thread_id=snap.thread_id, known_draft_keys=snap.known_draft_keys,
                     known_message_ids=snap.known_message_ids)
        if o is None or o.cls == MessageClass.OWN:
            continue
        if o.occurred_at < snap.initial_sent_at:
            continue
        fresh.append(o)

    new = [o for o in fresh if (o.message_id, o.cls) not in stored_ids]
    evidence = [o for o in snap.stored if not o.dismissed] + new

    hits: list[tuple[Verdict, str, str | None]] = []
    waits = [o.wait_until for o in snap.stored if o.wait_until] + [o.wait_until for o in new if o.wait_until]
    t = timing(snap.base_due_at, waits, cfg)

    if snap.suppressed:
        hits.append((Verdict.STOP, "address_suppressed", None))
    for o in evidence:
        if o.cls in _VERDICT:
            hits.append((_VERDICT[o.cls], o.cls.value.lower(), o.message_id))
    if t.policy_due_at - t.base_due_at > cfg.max_wait_span:
        hits.append((Verdict.REVIEW, "wait_exceeds_limit", None))
    if now > t.deadline_at:
        hits.append((Verdict.REVIEW, "deadline_passed", None))
    if now < t.policy_due_at:
        hits.append((Verdict.WAIT, "not_due", None))

    verdict = max((h[0] for h in hits), key=lambda v: v.rank, default=Verdict.SEND)
    decisive = [h for h in hits if h[0] == verdict]
    return Decision(
        verdict=verdict,
        rules=tuple(dict.fromkeys(h[1] for h in hits)),
        message_ids=tuple(dict.fromkeys(h[2] for h in hits if h[2])),
        new_observations=tuple(new),
        base_due_at=t.base_due_at, policy_due_at=t.policy_due_at, deadline_at=t.deadline_at,
        reason=decisive[0][1] if decisive else None,
    )
