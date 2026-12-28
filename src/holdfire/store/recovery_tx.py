"""Reaper, late reports, reconciliation and the crossed-reply check. One transaction per method."""
from ..domain.states import Result, State
from ..gmail import port
from ..policy.classify import classify
from ..policy.model import MessageClass
from . import core
from .evidence import find_sent
from .worker_tx import store_observation

CROSSING = {MessageClass.HUMAN_REPLY, MessageClass.OPT_OUT, MessageClass.COLLEAGUE,
            MessageClass.UNCLASSIFIED, MessageClass.AUTO_REPLY_UNDATED, MessageClass.MANUAL_FOLLOW_UP}


class RecoveryStore:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg

    # ---- reaper --------------------------------------------------------------
    def expired_sends(self) -> list:
        with self.db.tx() as t:
            return [r["id"] for r in t.all(
                "SELECT id FROM steps WHERE state = 'SENDING' AND lease_expires_at <= %s", (t.now,))]

    def reap(self, step_id) -> str | None:
        with self.db.tx() as t:
            seq, step, _ = core.lock_step(t, step_id)
            if step["state"] != State.SENDING or step["lease_expires_at"] > t.now:
                return None
            attempt = core.attempts_of(t, step_id)[-1]
            expiries = step["lease_expiries"] + 1
            where = dict(sequence_id=seq["id"], step_id=step_id, attempt_id=attempt["id"], actor="reaper")
            if attempt["call_started_at"] is None:
                t.run("UPDATE attempts SET result='NOT_SENT', error_class='LEASE_EXPIRED', finished_at=%s "
                      "WHERE id=%s", (t.now, attempt["id"]))
                t.event("send_not_sent", **where, error_class="LEASE_EXPIRED")
                if expiries >= self.cfg.lease_expiry_limit and seq["status"] == "ACTIVE":
                    core.move(t, seq, step, "T10", State.REVIEW, reason="lease_expired_repeatedly",
                              lease_expiries=expiries)
                else:
                    core.move(t, seq, step, "T9", State.SCHEDULED, due_at=max(t.now, step["policy_due_at"]),
                              lease_expiries=expiries, reason="lease_expired")
                return "unsent"
            t.run("UPDATE attempts SET result='UNKNOWN', error_class='LEASE_EXPIRED' WHERE id=%s AND result IS NULL",
                  (attempt["id"],))
            core.move(t, seq, step, "T11", State.UNKNOWN, lease_expiries=expiries, reason="outcome_unknown",
                      next_reconcile_at=t.now)
            t.event("outcome_unknown", **where, error_class="LEASE_EXPIRED")
            return "unknown"

    # ---- late reports ---------------------------------------------------------
    def unapplied_reports(self) -> list[dict]:
        with self.db.tx() as t:
            return t.all("SELECT id, step_id, reported_outcome FROM attempts WHERE reported_at IS NOT NULL "
                         "AND report_applied_at IS NULL ORDER BY reported_at")

    def apply_report(self, attempt_id, step_id, messages=None) -> bool:
        """messages: a complete mailbox read, needed before a NOT_SENT report may free an UNKNOWN step."""
        with self.db.tx() as t:
            seq, step, steps = core.lock_step(t, step_id)
            attempts = core.attempts_of(t, step_id)
            a = next(x for x in attempts if x["id"] == attempt_id)
            if a["reported_at"] is None or a["report_applied_at"] is not None:
                return False
            newest = a["attempt_no"] == attempts[-1]["attempt_no"]
            outcome = a["reported_outcome"]
            if (outcome == Result.NOT_SENT and newest and step["state"] == State.UNKNOWN
                    and a["result"] != Result.ACCEPTED and messages is None):
                return False
            where = dict(sequence_id=seq["id"], step_id=step_id, attempt_id=attempt_id, actor="reconciler")
            if outcome == Result.ACCEPTED:
                self._late_accepted(t, seq, steps, step, attempts, a, where)
            elif outcome == Result.NOT_SENT and a["result"] != Result.ACCEPTED:
                self._late_not_sent(t, seq, steps, step, attempts, a, newest, messages, where)
            elif outcome == Result.UNKNOWN:
                t.run("UPDATE attempts SET result='UNKNOWN' WHERE id=%s AND result IS NULL", (attempt_id,))
            t.run("UPDATE attempts SET report_applied_at = %s WHERE id = %s", (t.now, attempt_id))
            # A person acting on an old view now gets 409. A step a worker currently holds is left alone,
            # or a report about an old attempt would fence out the newer worker.
            if step["state"] not in core.LEASED:
                core.update_step(t, step)
            t.event("late_report_applied", **where, outcome=outcome)
            return True

    def _late_accepted(self, t, seq, steps, step, attempts, a, where):
        message_id = a["reported_message_id"]
        violation = a["result"] == Result.NOT_SENT
        if violation:
            t.event("classification_violation", **where)
        else:
            t.run("UPDATE attempts SET result='ACCEPTED', gmail_message_id=%s, finished_at=%s WHERE id=%s",
                  (message_id, t.now, a["id"]))
        possible_duplicate = False
        if step["state"] != State.SENT:
            for newer in (x for x in attempts if x["attempt_no"] > a["attempt_no"]):
                if newer["result"] is None and newer["call_started_at"] is None:
                    t.run("UPDATE attempts SET result='NOT_SENT', error_class='SUPERSEDED', finished_at=%s "
                          "WHERE id=%s", (t.now, newer["id"]))
                elif newer["call_started_at"] is not None and newer["result"] != Result.NOT_SENT:
                    possible_duplicate = True
            core.mark_sent(t, self.cfg, seq, steps, step, message_id=message_id, sent_at=a["reported_at"])
        elif step["sent_message_id"] is None:
            core.update_step(t, step, sent_message_id=message_id)
        elif step["sent_message_id"] != message_id:
            t.event("duplicate_detected", **where, message_ids=[step["sent_message_id"], message_id])
            core.stop_sequence(t, seq, steps, "duplicate_detected")
        if possible_duplicate:
            t.event("duplicate_detected", **where, possible=True)
            core.stop_sequence(t, seq, steps, "possible_duplicate")
        if violation:
            core.stop_sequence(t, seq, steps, "classification_violation")

    def _late_not_sent(self, t, seq, steps, step, attempts, a, newest, messages, where):
        reason = a["reported_error_class"]
        t.run("UPDATE attempts SET result='NOT_SENT', error_class=%s, finished_at=%s WHERE id=%s",
              (reason, t.now, a["id"]))
        a["result"] = Result.NOT_SENT
        if not newest or step["state"] not in (State.UNKNOWN, State.REVIEW):
            return
        rate = reason == port.RATE_LIMITED
        failures = step["send_failures"] + (0 if rate else 1)
        core.update_step(t, step, send_failures=failures,
                         rate_limit_hits=step["rate_limit_hits"] + (1 if rate else 0))
        if rate:
            t.run("UPDATE mailboxes SET blocked_until=%s WHERE id=%s",
                  (t.now + self.cfg.default_rate_limit_block, seq["mailbox_id"]))
        if step["state"] == State.REVIEW:
            return
        proof = self._proof(t, seq, steps, step, attempts, messages)
        if proof:                                     # positive evidence beats NOT_SENT
            self._record_proof(t, seq, steps, step, proof, where)
        elif reason == port.REJECTED or failures >= self.cfg.send_failure_limit:
            core.move(t, seq, step, "T14", State.REVIEW, reason="send_rejected" if reason == port.REJECTED
                      else "send_failures")
        else:
            core.move(t, seq, step, "T13", State.SCHEDULED, due_at=max(t.now, step["policy_due_at"]),
                      reason=(reason or "not_sent").lower())

    # ---- evidence -------------------------------------------------------------
    def _proof(self, t, seq, steps, step, attempts, messages):
        mailbox = t.one("SELECT email FROM mailboxes WHERE id = %s", (seq["mailbox_id"],))
        known = {seq["initial_message_id"]} | {s["sent_message_id"] for s in steps if s["sent_message_id"]}
        return find_sent(step, attempts, messages, mailbox_email=mailbox["email"],
                         recipient=seq["recipient_email"], thread_id=seq["thread_id"], known_ids=known)

    def _record_proof(self, t, seq, steps, step, proof, where):
        if proof.attempt_id:
            t.run("UPDATE attempts SET result='ACCEPTED', gmail_message_id=%s, finished_at=%s "
                  "WHERE id=%s AND result IS DISTINCT FROM 'NOT_SENT'", (proof.message.id, t.now, proof.attempt_id))
        core.mark_sent(t, self.cfg, seq, steps, step, message_id=proof.message.id, sent_at=proof.message.at)
        t.event("reconciled", **{**where, "attempt_id": proof.attempt_id}, message_id=proof.message.id)
        if proof.extra_ids:
            t.event("duplicate_detected", **where, message_ids=[proof.message.id, *proof.extra_ids])
            core.stop_sequence(t, seq, steps, "duplicate_detected")

    # ---- reconciliation -------------------------------------------------------
    def due_reconciliations(self) -> list[dict]:
        with self.db.tx() as t:
            return t.all("SELECT id, version, state FROM steps WHERE state IN ('UNKNOWN','REVIEW') "
                         "AND next_reconcile_at IS NOT NULL AND next_reconcile_at <= %s "
                         "ORDER BY next_reconcile_at", (t.now,))

    def reconcile(self, step_id, version: int, messages) -> str | None:
        """messages is None when the mailbox could not be read completely."""
        with self.db.tx() as t:
            seq, step, steps = core.lock_step(t, step_id)
            if step["version"] != version or step["state"] not in (State.UNKNOWN, State.REVIEW):
                return None
            attempts = core.attempts_of(t, step_id)
            where = dict(sequence_id=seq["id"], step_id=step_id, actor="reconciler")
            if messages is not None:
                proof = self._proof(t, seq, steps, step, attempts, messages)
                if proof:
                    self._record_proof(t, seq, steps, step, proof, where)
                    return State.SENT
            calls = [a["call_started_at"] for a in attempts if a["call_started_at"]]
            age = t.now - max(calls) if calls else None
            if step["state"] == State.UNKNOWN:
                limit = self.cfg.unreadable_review_after if messages is None else self.cfg.unknown_review_after
                if age is None or age >= limit:
                    core.move(t, seq, step, "T14", State.REVIEW, reason="outcome_unresolved",
                              next_reconcile_at=t.now + self.cfg.review_recheck)
                    return State.REVIEW
                core.update_step(t, step, next_reconcile_at=t.now + self.cfg.unknown_recheck)
                return State.UNKNOWN
            nxt = t.now + self.cfg.review_recheck
            if age is None or age > self.cfg.review_window:
                nxt = None
            # Rechecks leave the version alone so a person's view does not go stale for nothing.
            t.run("UPDATE steps SET next_reconcile_at = %s WHERE id = %s", (nxt, step_id))
            return State.REVIEW

    # ---- crossed replies ------------------------------------------------------
    def due_crosschecks(self) -> list:
        with self.db.tx() as t:
            return [r["id"] for r in t.all(
                "SELECT id FROM steps WHERE state = 'SENT' AND next_reconcile_at IS NOT NULL "
                "AND next_reconcile_at <= %s", (t.now,))]

    def crosscheck(self, step_id, messages, *, final: bool) -> list[str]:
        """Find inbound mail that the final read did not see but that predates what we sent."""
        with self.db.tx() as t:
            seq, step, steps = core.lock_step(t, step_id)
            if step["state"] != State.SENT:
                return []
            if messages is None:
                if t.now - step["sent_at"] > self.cfg.unreadable_review_after:
                    t.run("UPDATE steps SET next_reconcile_at = NULL WHERE id = %s", (step_id,))
                    t.event("crosscheck_abandoned", sequence_id=seq["id"], step_id=step_id, actor="reconciler")
                return []
            mailbox = t.one("SELECT email FROM mailboxes WHERE id = %s", (seq["mailbox_id"],))
            attempts = t.all("SELECT a.* FROM attempts a JOIN steps s ON s.id=a.step_id WHERE s.sequence_id=%s",
                             (seq["id"],))
            keys = frozenset({a["draft_key"] for a in attempts} | {s["draft_key"] for s in steps if s["draft_key"]})
            known = frozenset({seq["initial_message_id"]} | {s["sent_message_id"] for s in steps if s["sent_message_id"]})
            where = dict(sequence_id=seq["id"], step_id=step_id, actor="reconciler")

            own_keys = {a["draft_key"] for a in attempts if a["step_id"] == step["id"]}
            ours = [m for m in messages if m.headers.get("x-holdfire-draft") in own_keys
                    and m.sender == mailbox["email"].lower()]
            sent = next((m for m in messages if m.id == step["sent_message_id"]), None)
            if len({m.id for m in ours} | ({step["sent_message_id"]} if step["sent_message_id"] else set())) > 1:
                if not t.one("SELECT 1 FROM events WHERE step_id = %s AND type = 'duplicate_detected'", (step_id,)):
                    t.event("duplicate_detected", **where,
                            message_ids=sorted({m.id for m in ours} | {step["sent_message_id"]} - {None}))
                    core.stop_sequence(t, seq, steps, "duplicate_detected")

            authorised = t.one("SELECT payload FROM events WHERE step_id = %s AND type = 'send_authorised' "
                               "ORDER BY id DESC LIMIT 1", (step_id,))
            crossed = []
            if authorised and step["sent_at"]:
                sent_at = sent.at if sent else step["sent_at"]      # our own message may lag in search
                seen = set(authorised["payload"].get("seen_message_ids", []))
                for m in messages:
                    if m.id in seen or m.at > sent_at or m.at < seq["initial_sent_at"]:
                        continue
                    o = classify(m, mailbox_email=mailbox["email"], recipient_email=seq["recipient_email"],
                                 thread_id=seq["thread_id"], known_draft_keys=keys, known_message_ids=known)
                    if o is None or o.cls not in CROSSING:
                        continue
                    store_observation(t, seq, o)
                    if not t.one("SELECT 1 FROM events WHERE step_id=%s AND type='crossed_reply' "
                                 "AND payload->>'message_id' = %s", (step_id, m.id)):
                        t.event("crossed_reply", **where, message_id=m.id, cls=o.cls.value)
                        crossed.append(m.id)
            if crossed:
                core.stop_sequence(t, seq, steps, "crossed_reply")
            if final:
                t.run("UPDATE steps SET next_reconcile_at = NULL WHERE id = %s", (step_id,))
            return crossed

    # ---- cleaner ---------------------------------------------------------------
    def cleanable(self) -> list[dict]:
        """Drafts of STOPPED or SENT steps with no unresolved attempt."""
        with self.db.tx() as t:
            return t.all(
                """SELECT s.id, s.sequence_id, q.mailbox_id, s.draft_key,
                          array(SELECT DISTINCT draft_key FROM attempts WHERE step_id = s.id) AS keys
                     FROM steps s JOIN sequences q ON q.id = s.sequence_id
                    WHERE s.state IN ('SENT','STOPPED') AND s.draft_key IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM attempts a WHERE a.step_id = s.id
                                       AND (a.result IS NULL OR a.result = 'UNKNOWN'))""")

    def cleaned(self, step_id, draft_key):
        with self.db.tx() as t:
            t.run("UPDATE steps SET draft_key = NULL, draft_id = NULL WHERE id = %s AND draft_key = %s "
                  "AND state IN ('SENT','STOPPED')", (step_id, draft_key))
