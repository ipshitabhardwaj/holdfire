"""Shared row locking and the transition helpers every writer goes through.

Lock order everywhere: sequence row first, then its step rows in step order.
"""
from datetime import datetime

from ..domain.config import Policy
from ..domain.deadlines import base_due, timing
from ..domain.states import State, check_transition
from .db import Tx

LEASED = (State.CLAIMED, State.SENDING)


def lock_step(t: Tx, step_id):
    """Lock the sequence, then all its steps. Returns (sequence, step, steps)."""
    ref = t.one("SELECT sequence_id FROM steps WHERE id = %s", (step_id,))
    if not ref:
        return None, None, []
    seq, steps = lock_sequence(t, ref["sequence_id"])
    return seq, next(s for s in steps if str(s["id"]) == str(step_id)), steps


def lock_sequence(t: Tx, sequence_id):
    seq = t.one("SELECT * FROM sequences WHERE id = %s FOR UPDATE", (sequence_id,))
    if not seq:
        return None, []
    steps = t.all("SELECT * FROM steps WHERE sequence_id = %s ORDER BY step_no FOR UPDATE", (sequence_id,))
    return seq, steps


def attempts_of(t: Tx, step_id):
    return t.all("SELECT * FROM attempts WHERE step_id = %s ORDER BY attempt_no", (step_id,))


def update_step(t: Tx, step: dict, **fields):
    """Write fields, bump the version and keep the in-memory row current."""
    fields["version"] = step["version"] + 1
    names = ", ".join(f"{k} = %s" for k in fields)
    t.run(f"UPDATE steps SET {names} WHERE id = %s", (*fields.values(), step["id"]))
    step.update(fields)


def move(t: Tx, seq: dict, step: dict, label: str, target: State, **fields) -> State:
    """A state change, checked against the transition table."""
    check_transition(label, step["state"], target)
    if target == State.SCHEDULED and seq["status"] != "ACTIVE":
        target = State.STOPPED          # "any transition to SCHEDULED goes to STOPPED instead"
    if target not in LEASED:
        fields.update(lease_token=None, lease_owner=None, lease_expires_at=None)
    if target not in (State.UNKNOWN, State.REVIEW, State.SENT):
        fields.setdefault("next_reconcile_at", None)
    update_step(t, step, state=target, **fields)
    if target == State.REVIEW:
        t.event("review_required", sequence_id=seq["id"], step_id=step["id"], reason=fields.get("reason"))
    return target


def waits(t: Tx, sequence_id) -> list[datetime]:
    return [r["wait_until"] for r in t.all(
        "SELECT wait_until FROM observations WHERE sequence_id = %s AND wait_until IS NOT NULL", (sequence_id,))]


def release_fields(t: Tx, seq: dict, base: datetime, cfg: Policy) -> dict:
    tm = timing(base, waits(t, seq["id"]), cfg)
    return dict(base_due_at=tm.base_due_at, policy_due_at=tm.policy_due_at,
                deadline_at=tm.deadline_at, due_at=tm.policy_due_at)


_SENT_LABEL = {State.SENDING: "T8", State.UNKNOWN: "T12", State.SCHEDULED: "T15",
               State.CLAIMED: "T15", State.REVIEW: "T15", State.STOPPED: "T20"}


def mark_sent(t: Tx, cfg: Policy, seq: dict, steps: list, step: dict, *, message_id: str | None,
              sent_at: datetime, label: str | None = None) -> None:
    move(t, seq, step, label or _SENT_LABEL[State(step["state"])], State.SENT,
         sent_at=sent_at, sent_message_id=message_id, reason=None,
         next_reconcile_at=t.now + cfg.crosscheck_delay)
    following = next((s for s in steps if s["step_no"] == step["step_no"] + 1), None)
    if following and following["state"] == State.SCHEDULED and following["base_due_at"] is None:
        base = base_due(sent_at, following["delay"], cfg)
        update_step(t, following, **release_fields(t, seq, base, cfg))
    if seq["status"] == "ACTIVE" and all(s["state"] == State.SENT for s in steps):
        t.run("UPDATE sequences SET status = 'COMPLETED', version = version + 1 WHERE id = %s", (seq["id"],))
        seq["status"] = "COMPLETED"


def stop_sequence(t: Tx, seq: dict, steps: list, reason: str, actor: str = "system") -> None:
    """Stop everything that can still be stopped. A marked send stays SENDING."""
    if seq["status"] != "STOPPED":
        t.run("UPDATE sequences SET status = 'STOPPED', stop_reason = %s, version = version + 1 WHERE id = %s",
              (reason, seq["id"]))
        seq.update(status="STOPPED", stop_reason=reason)
        t.event("sequence_stopped", sequence_id=seq["id"], actor=actor, reason=reason)
    for step in steps:
        state = State(step["state"])
        if state in (State.SCHEDULED, State.CLAIMED):
            move(t, seq, step, "T17", State.STOPPED, reason=reason)
        elif state == State.REVIEW:
            move(t, seq, step, "T19", State.STOPPED, reason=reason)
        elif state == State.SENDING:
            cancelled = t.run(
                "UPDATE attempts SET result = 'NOT_SENT', error_class = 'CANCELLED', finished_at = %s "
                "WHERE step_id = %s AND result IS NULL AND call_started_at IS NULL", (t.now, step["id"]))
            if cancelled:
                move(t, seq, step, "T18", State.STOPPED, reason=reason)
