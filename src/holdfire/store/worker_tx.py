"""The worker's four short transactions (plus the small draft bookkeeping ones).

Every method is one transaction, fenced by state, lease token and version.
No method here performs a mailbox call.
"""
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

from psycopg.types.json import Jsonb

from ..domain.deadlines import backoff
from ..domain.states import Result, State, is_blocking
from ..gmail import port
from ..policy.decide import decide
from ..policy.model import MessageClass, Observation, Snapshot, Verdict
from . import core
from .evidence import find_sent


@dataclass
class Claim:
    step_id: uuid.UUID
    sequence_id: uuid.UUID
    token: uuid.UUID
    version: int
    worker_id: str


@dataclass
class Authorisation:
    attempt_id: uuid.UUID
    draft_id: str
    read_at: datetime


def stale(t, claim: Claim, what: str):
    t.event("stale_write_rejected", sequence_id=claim.sequence_id, step_id=claim.step_id,
            actor=claim.worker_id, operation=what)
    return None


class WorkerStore:
    def __init__(self, db, cfg, rng):
        self.db, self.cfg, self.rng = db, cfg, rng

    # ---- transaction 1: claim ------------------------------------------------
    def claim(self, worker_id: str) -> Claim | None:
        with self.db.tx() as t:
            step = t.one(
                """SELECT s.* FROM steps s
                     JOIN sequences q ON q.id = s.sequence_id
                     JOIN mailboxes m ON m.id = q.mailbox_id
                    WHERE ((s.state = 'SCHEDULED' AND s.due_at <= %(now)s)
                        OR (s.state = 'CLAIMED' AND s.lease_expires_at <= %(now)s))
                      AND q.status = 'ACTIVE' AND m.status = 'ACTIVE'
                      AND (m.blocked_until IS NULL OR m.blocked_until <= %(now)s)
                    ORDER BY s.due_at, s.id
                    LIMIT 1 FOR UPDATE OF s SKIP LOCKED""", {"now": t.now})
            if not step:
                return None
            reclaim = step["state"] == State.CLAIMED
            expiries = step["lease_expiries"] + (1 if reclaim else 0)
            seq = {"id": step["sequence_id"], "status": "ACTIVE"}
            if reclaim and expiries >= self.cfg.lease_expiry_limit:
                core.move(t, seq, step, "T4", State.REVIEW, reason="lease_expired_repeatedly",
                          lease_expiries=expiries)
                return None
            token = uuid.uuid4()
            core.move(t, seq, step, "T7" if reclaim else "T1", State.CLAIMED, lease_token=token,
                      lease_owner=worker_id, lease_expires_at=t.now + self.cfg.lease, lease_expiries=expiries)
            t.event("step_claimed", sequence_id=step["sequence_id"], step_id=step["id"], actor=worker_id,
                    reclaimed=reclaim)
            return Claim(step["id"], step["sequence_id"], token, step["version"], worker_id)

    def _fenced(self, t, claim: Claim, state: State, check_lease: bool):
        seq, step, steps = core.lock_step(t, claim.step_id)
        ok = (step is not None and step["state"] == state and step["lease_token"] == claim.token
              and step["version"] == claim.version
              and (not check_lease or step["lease_expires_at"] > t.now))
        return (seq, step, steps) if ok else (None, None, None)

    def context(self, step_id) -> dict:
        """A lock-free read of what the worker needs before talking to the mailbox."""
        with self.db.tx() as t:
            step = t.one("SELECT * FROM steps WHERE id = %s", (step_id,))
            seq = t.one("SELECT * FROM sequences WHERE id = %s", (step["sequence_id"],))
            mbx = t.one("SELECT * FROM mailboxes WHERE id = %s", (seq["mailbox_id"],))
            return {"step": step, "sequence": seq, "mailbox": mbx,
                    "attempts": core.attempts_of(t, step_id)}

    def set_draft(self, claim: Claim, *, new_key: bool = False, draft_id: str | None = None) -> str | None:
        """Save the draft key before create_draft, and the draft id after it."""
        with self.db.tx() as t:
            seq, step, _ = self._fenced(t, claim, State.CLAIMED, check_lease=True)
            if step is None:
                return stale(t, claim, "set_draft")
            key = step["draft_key"]
            fields = {}
            if new_key or not key:
                key = secrets.token_hex(16)
                fields = {"draft_key": key, "draft_id": None}
            if draft_id:
                fields["draft_id"] = draft_id
            if fields:
                core.update_step(t, step, **fields)
            claim.version = step["version"]
            return key

    def pause_mailbox(self, mailbox_id) -> None:
        with self.db.tx() as t:
            t.run("UPDATE mailboxes SET status = 'NEEDS_AUTH' WHERE id = %s", (mailbox_id,))

    # ---- T2: nothing was authorised -----------------------------------------
    def read_failed(self, claim: Claim, *, retry_at=None, block: bool = False, needs_auth: bool = False,
                    error: str = "read_failed"):
        with self.db.tx() as t:
            seq, step, _ = self._fenced(t, claim, State.CLAIMED, check_lease=False)
            if step is None:
                return stale(t, claim, "read_failed")
            failures = step["read_failures"] + 1
            due = t.now + backoff(failures, self.cfg, self.rng.random())
            if retry_at:
                due = max(due, retry_at)
            if block and retry_at:
                t.run("UPDATE mailboxes SET blocked_until = %s WHERE id = %s", (retry_at, seq["mailbox_id"]))
            if needs_auth:
                t.run("UPDATE mailboxes SET status = 'NEEDS_AUTH' WHERE id = %s", (seq["mailbox_id"],))
            core.move(t, seq, step, "T2", State.SCHEDULED, due_at=max(due, step["policy_due_at"]),
                      read_failures=failures, lease_expiries=0, reason=error)
            t.event("decision_made", sequence_id=seq["id"], step_id=step["id"], actor=claim.worker_id,
                    verdict="WAIT", rules=[error], message_ids=[], policy_version=self.cfg.version)

    # ---- transaction 2: decide and authorise ---------------------------------
    def authorise(self, claim: Claim, messages: tuple, read_at: datetime) -> Authorisation | None:
        with self.db.tx() as t:
            seq, step, steps = self._fenced(t, claim, State.CLAIMED, check_lease=True)
            if step is None or seq["status"] != "ACTIVE":
                return stale(t, claim, "authorise")
            mailbox = t.one("SELECT * FROM mailboxes WHERE id = %s", (seq["mailbox_id"],))
            attempts = core.attempts_of(t, step["id"])
            all_attempts = t.all("SELECT a.* FROM attempts a JOIN steps s ON s.id = a.step_id "
                                 "WHERE s.sequence_id = %s", (seq["id"],))
            known_ids = {seq["initial_message_id"]} \
                | {s["sent_message_id"] for s in steps if s["sent_message_id"]} \
                | {a[c] for a in all_attempts for c in ("gmail_message_id", "reported_message_id") if a[c]}
            where = dict(sequence_id=seq["id"], step_id=step["id"], actor=claim.worker_id)

            # Proof that it already went beats everything: record it and never send again.
            reported = next((a for a in attempts if a["reported_outcome"] == Result.ACCEPTED
                             and a["result"] != Result.NOT_SENT), None)
            proof = find_sent(step, attempts, messages, mailbox_email=mailbox["email"],
                              recipient=seq["recipient_email"], thread_id=seq["thread_id"], known_ids=known_ids)
            if reported or proof:
                message_id = reported["reported_message_id"] if reported else proof.message.id
                credit = reported["id"] if reported else proof.attempt_id
                if credit:
                    t.run("UPDATE attempts SET result = 'ACCEPTED', gmail_message_id = %s, finished_at = %s "
                          "WHERE id = %s AND result IS DISTINCT FROM 'NOT_SENT'", (message_id, t.now, credit))
                core.mark_sent(t, self.cfg, seq, steps, step, message_id=message_id,
                               sent_at=proof.message.at if proof else t.now)
                t.event("reconciled", **where, attempt_id=credit, message_id=message_id, at_authorisation=True)
                if proof and proof.extra_ids:
                    t.event("duplicate_detected", **where, message_ids=[message_id, *proof.extra_ids])
                    core.stop_sequence(t, seq, steps, "duplicate_detected")
                return None

            # An earlier follow-up that shows up twice (a slow old call landing late).
            for done in (x for x in steps if x["state"] == State.SENT and x["sent_message_id"]):
                keys = {a["draft_key"] for a in all_attempts if a["step_id"] == done["id"]}
                extra = [m.id for m in messages if m.sender == mailbox["email"]
                         and m.headers.get("x-holdfire-draft") in keys and m.id != done["sent_message_id"]]
                if extra:
                    t.event("duplicate_detected", **{**where, "step_id": done["id"]},
                            message_ids=[done["sent_message_id"], *extra])
                    core.stop_sequence(t, seq, steps, "duplicate_detected")
                    return None

            self._store_observations(t, seq, mailbox, step, messages, known_ids, all_attempts, steps)
            stored = tuple(
                Observation(r["gmail_message_id"], MessageClass(r["class"]), r["occurred_at"], r["wait_until"],
                            r["evidence"].get("from", ""), r["dismissed_at"] is not None, str(r["id"]))
                for r in t.all("SELECT * FROM observations WHERE sequence_id = %s", (seq["id"],)))
            suppressed = t.one("SELECT 1 FROM observations WHERE mailbox_id = %s AND class = 'OPT_OUT' "
                               "AND evidence->>'from' = %s", (mailbox["id"], seq["recipient_email"]))
            decision = decide(self._snapshot(seq, step, mailbox, messages, stored, known_ids,
                                             all_attempts, steps, bool(suppressed)), t.now, self.cfg)
            t.event("decision_made", **where, verdict=decision.verdict.value, rules=list(decision.rules),
                    message_ids=list(decision.message_ids), policy_version=self.cfg.version,
                    now=t.now.isoformat(), read_at=read_at.isoformat())
            core.update_step(t, step, base_due_at=decision.base_due_at, policy_due_at=decision.policy_due_at,
                             deadline_at=decision.deadline_at, lease_expiries=0, read_failures=0)

            if decision.verdict == Verdict.STOP:
                core.stop_sequence(t, seq, steps, decision.reason, claim.worker_id)
                return None
            blocking = any(is_blocking(a["result"], a["overridden_at"] is not None) for a in attempts)
            if decision.verdict == Verdict.REVIEW or (decision.verdict == Verdict.SEND and blocking):
                unresolved = any(a["result"] != Result.NOT_SENT for a in attempts)
                core.move(t, seq, step, "T4", State.REVIEW, reason=decision.reason or "unresolved_attempt",
                          next_reconcile_at=t.now + self.cfg.review_recheck if unresolved else None)
                return None
            if decision.verdict == Verdict.WAIT:
                core.move(t, seq, step, "T2", State.SCHEDULED, due_at=decision.policy_due_at,
                          reason=decision.reason)
                return None

            latest_override = next((a["id"] for a in reversed(attempts) if a["overridden_at"]), None)
            attempt_id = uuid.uuid4()
            t.run("""INSERT INTO attempts (id, step_id, attempt_no, override_of_attempt_id, lease_token,
                        draft_key, draft_id, body_hash, authorised_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (attempt_id, step["id"], (attempts[-1]["attempt_no"] + 1) if attempts else 1,
                   latest_override, claim.token, step["draft_key"], step["draft_id"],
                   port.body_hash(step["body"]), t.now))
            core.move(t, seq, step, "T5", State.SENDING, reason=None)
            claim.version = step["version"]
            t.event("send_authorised", **where, attempt_id=attempt_id, read_at=read_at.isoformat(),
                    seen_message_ids=sorted(m.id for m in messages))
            return Authorisation(attempt_id, step["draft_id"], read_at)

    def _snapshot(self, seq, step, mailbox, messages, stored, known_ids, all_attempts, steps, suppressed):
        keys = {a["draft_key"] for a in all_attempts} | {s["draft_key"] for s in steps if s["draft_key"]}
        return Snapshot(
            mailbox_email=mailbox["email"], recipient_email=seq["recipient_email"], thread_id=seq["thread_id"],
            initial_message_id=seq["initial_message_id"], initial_sent_at=seq["initial_sent_at"],
            known_draft_keys=frozenset(keys), known_message_ids=frozenset(known_ids),
            messages=tuple(messages), stored=stored, base_due_at=step["base_due_at"], suppressed=suppressed)

    def _store_observations(self, t, seq, mailbox, step, messages, known_ids, all_attempts, steps):
        snap = self._snapshot(seq, step, mailbox, messages, (), known_ids, all_attempts, steps, False)
        for o in decide(snap, t.now, self.cfg).new_observations:
            store_observation(t, seq, o)

    # ---- transaction 3: the send mark ----------------------------------------
    def send_mark(self, claim: Claim, attempt_id) -> bool:
        """True only if the call may now be made. An unconfirmed commit raises, so no call happens."""
        with self.db.tx() as t:
            seq, step, _ = self._fenced(t, claim, State.SENDING, check_lease=True)
            if step is None or seq["status"] != "ACTIVE":
                stale(t, claim, "send_mark")
                return False
            done = t.run(
                "UPDATE attempts SET call_started_at = %s WHERE id = %s AND lease_token = %s "
                "AND result IS NULL AND call_started_at IS NULL AND authorised_at > %s",
                (t.now, attempt_id, claim.token, t.now - self.cfg.mark_deadline))
            if not done:
                return False
            core.move(t, seq, step, "T6", State.SENDING, send_calls=step["send_calls"] + 1)
            claim.version = step["version"]
            t.event("call_started", sequence_id=seq["id"], step_id=step["id"], attempt_id=attempt_id,
                    actor=claim.worker_id)
            return True

    def abort_unmarked(self, claim: Claim, attempt_id):
        with self.db.tx() as t:
            seq, step, _ = self._fenced(t, claim, State.SENDING, check_lease=False)
            if step is None:
                return stale(t, claim, "abort")
            if not t.run("UPDATE attempts SET result = 'NOT_SENT', error_class = 'ABORTED', finished_at = %s "
                         "WHERE id = %s AND result IS NULL AND call_started_at IS NULL", (t.now, attempt_id)):
                return None
            due = t.now + backoff(1, self.cfg, self.rng.random())
            core.move(t, seq, step, "T9", State.SCHEDULED, due_at=due, lease_expiries=0, read_failures=0,
                      reason="send_aborted")
            t.event("send_not_sent", sequence_id=seq["id"], step_id=step["id"], attempt_id=attempt_id,
                    actor=claim.worker_id, error_class="ABORTED")

    # ---- transaction 4: record the outcome -----------------------------------
    def record(self, claim: Claim, attempt_id, result: port.SendResult) -> bool:
        """False when this worker is stale; its knowledge is then kept as a late report."""
        with self.db.tx() as t:
            seq, step, steps = self._fenced(t, claim, State.SENDING, check_lease=False)
            if step is None:
                stale(t, claim, "record")
                self._late_report(t, claim, attempt_id, result)
                return False
            where = dict(sequence_id=seq["id"], step_id=step["id"], attempt_id=attempt_id, actor=claim.worker_id)
            normal = dict(lease_expiries=0, read_failures=0)
            if result.outcome == port.ACCEPTED:
                t.run("UPDATE attempts SET result='ACCEPTED', gmail_message_id=%s, finished_at=%s WHERE id=%s",
                      (result.message_id, t.now, attempt_id))
                core.update_step(t, step, **normal)
                core.mark_sent(t, self.cfg, seq, steps, step, message_id=result.message_id, sent_at=t.now)
                t.event("send_accepted", **where, message_id=result.message_id)
            elif result.outcome == port.NOT_SENT:
                t.run("UPDATE attempts SET result='NOT_SENT', error_class=%s, finished_at=%s WHERE id=%s",
                      (result.reason, t.now, attempt_id))
                t.event("send_not_sent", **where, error_class=result.reason)
                rate = result.reason == port.RATE_LIMITED
                failures = step["send_failures"] + (0 if rate else 1)
                counters = dict(send_failures=failures,
                                rate_limit_hits=step["rate_limit_hits"] + (1 if rate else 0), **normal)
                due = t.now + backoff(max(failures, 1), self.cfg, self.rng.random())
                if rate:
                    due = result.retry_at or t.now + self.cfg.default_rate_limit_block
                    t.run("UPDATE mailboxes SET blocked_until=%s WHERE id=%s", (due, seq["mailbox_id"]))
                if seq["status"] != "ACTIVE":
                    core.move(t, seq, step, "T9", State.SCHEDULED, **counters)     # becomes STOPPED
                elif result.reason == port.REJECTED:
                    core.move(t, seq, step, "T10", State.REVIEW, reason="send_rejected", **counters)
                elif failures >= self.cfg.send_failure_limit:
                    core.move(t, seq, step, "T10", State.REVIEW, reason="send_failures", **counters)
                else:
                    core.move(t, seq, step, "T9", State.SCHEDULED, due_at=due,
                              reason=result.reason.lower(), **counters)
            else:
                t.run("UPDATE attempts SET result='UNKNOWN', error_class=%s, finished_at=%s WHERE id=%s",
                      (result.reason, t.now, attempt_id))
                core.move(t, seq, step, "T11", State.UNKNOWN, reason="outcome_unknown",
                          next_reconcile_at=t.now + self.cfg.unknown_recheck, **normal)
                t.event("outcome_unknown", **where, error_class=result.reason)
            return True

    def _late_report(self, t, claim: Claim, attempt_id, result: port.SendResult):
        """The one write a stale worker may make: its own attempt's report columns."""
        stored = t.run(
            "UPDATE attempts SET reported_outcome = %s, reported_message_id = %s, reported_error_class = %s, "
            "reported_at = %s WHERE id = %s AND lease_token = %s AND reported_at IS NULL",
            (result.outcome, result.message_id if result.outcome == port.ACCEPTED else None,
             result.reason, t.now, attempt_id, claim.token))
        if stored:
            t.event("late_report_stored", sequence_id=claim.sequence_id, step_id=claim.step_id,
                    attempt_id=attempt_id, actor=claim.worker_id, outcome=result.outcome)


def store_observation(t, seq: dict, o: Observation) -> None:
    """First reading wins: rereading the same message never moves a wait."""
    t.run("INSERT INTO observations (id, mailbox_id, sequence_id, gmail_message_id, class, occurred_at, "
          "wait_until, evidence) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (sequence_id, gmail_message_id) "
          "DO NOTHING",
          (uuid.uuid4(), seq["mailbox_id"], seq["id"], o.message_id, o.cls.value, o.occurred_at, o.wait_until,
           Jsonb({"from": o.sender})))
