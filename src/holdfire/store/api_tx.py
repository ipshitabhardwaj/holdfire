"""Transactions behind the API: create, read, cancel and resolve."""
import hashlib
import uuid
from datetime import timedelta

from psycopg import errors as pg
from psycopg.types.json import Jsonb

from ..domain.deadlines import base_due, timing
from ..domain.errors import ApiError, NotFoundError
from ..domain.states import Result, State, is_blocking
from ..policy.model import DISMISSABLE, MessageClass, STOP_CLASSES
from . import core


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(value):
    return value.isoformat().replace("+00:00", "Z") if value else None


class ApiStore:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg

    def add_mailbox(self, email: str, token: str, credentials: bytes | None = None) -> str:
        with self.db.tx() as t:
            row = t.one(
                "INSERT INTO mailboxes (id, email, api_token_hash, credentials_encrypted) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (email) DO UPDATE SET api_token_hash = excluded.api_token_hash, status = 'ACTIVE', "
                "credentials_encrypted = coalesce(excluded.credentials_encrypted, mailboxes.credentials_encrypted) "
                "RETURNING id", (uuid.uuid4(), email.lower(), hash_token(token), credentials))
            return str(row["id"])

    def mailbox_for_token(self, token: str) -> dict | None:
        with self.db.tx() as t:
            return t.one("SELECT * FROM mailboxes WHERE api_token_hash = %s", (hash_token(token),))

    def mailbox(self, mailbox_id) -> dict:
        with self.db.tx() as t:
            return t.one("SELECT * FROM mailboxes WHERE id = %s", (mailbox_id,))

    def stored_response(self, mailbox_id, key: str) -> dict | None:
        with self.db.tx() as t:
            return t.one("SELECT * FROM idempotency_keys WHERE mailbox_id = %s AND key = %s", (mailbox_id, key))

    def create_sequence(self, *, mailbox_id, key: str, request_hash: str, recipient: str, thread_id: str,
                        initial_message_id: str, initial_sent_at, steps: list[dict]) -> dict:
        """The idempotency key, the sequence and its steps commit together or not at all."""
        try:
            with self.db.tx() as t:
                if t.one("SELECT 1 FROM observations WHERE mailbox_id = %s AND class = 'OPT_OUT' "
                         "AND evidence->>'from' = %s", (mailbox_id, recipient)):
                    raise ApiError(422, "recipient_opted_out", "This address asked not to be contacted.")
                seq_id = uuid.uuid4()
                t.run("INSERT INTO sequences (id, mailbox_id, recipient_email, thread_id, initial_message_id, "
                      "initial_sent_at) VALUES (%s,%s,%s,%s,%s,%s)",
                      (seq_id, mailbox_id, recipient, thread_id, initial_message_id, initial_sent_at))
                out = []
                for s in sorted(steps, key=lambda s: s["step_no"]):
                    step_id, delay = uuid.uuid4(), timedelta(hours=s["delay_hours"])
                    tm = (timing(base_due(initial_sent_at, delay, self.cfg), [], self.cfg)
                          if s["step_no"] == 1 else None)
                    t.run("INSERT INTO steps (id, sequence_id, step_no, delay, body, state, base_due_at, "
                          "policy_due_at, due_at, deadline_at) VALUES (%s,%s,%s,%s,%s,'SCHEDULED',%s,%s,%s,%s)",
                          (step_id, seq_id, s["step_no"], delay, s["body"],
                           tm and tm.base_due_at, tm and tm.policy_due_at, tm and tm.policy_due_at,
                           tm and tm.deadline_at))
                    out.append({"id": str(step_id), "state": "SCHEDULED",
                                "due_at": _iso(tm and tm.policy_due_at)})
                body = {"id": str(seq_id), "status": "ACTIVE", "steps": out}
                t.run("INSERT INTO idempotency_keys VALUES (%s,%s,%s,%s,%s,%s)",
                      (mailbox_id, key, request_hash, 201, Jsonb(body), t.now))
                t.event("sequence_created", sequence_id=seq_id, actor="api")
                return body
        except pg.UniqueViolation as e:
            name = e.diag.constraint_name or ""
            if "thread" in name:
                raise ApiError(409, "sequence_exists", "This thread already has a sequence.") from None
            if name == "one_active_recipient":
                raise ApiError(409, "recipient_active", "This recipient already has an active sequence.") from None
            raise

    def get_sequence(self, mailbox_id, sequence_id) -> dict:
        with self.db.tx() as t:
            seq = t.one("SELECT * FROM sequences WHERE id = %s AND mailbox_id = %s", (sequence_id, mailbox_id))
            if not seq:
                raise NotFoundError("Sequence")
            steps = t.all("SELECT * FROM steps WHERE sequence_id = %s ORDER BY step_no", (sequence_id,))
            attempts = t.all("SELECT a.* FROM attempts a JOIN steps s ON s.id = a.step_id "
                             "WHERE s.sequence_id = %s ORDER BY s.step_no, a.attempt_no", (sequence_id,))
            events = t.all("SELECT * FROM events WHERE sequence_id = %s ORDER BY id", (sequence_id,))
            observations = t.all("SELECT * FROM observations WHERE sequence_id = %s ORDER BY occurred_at",
                                 (sequence_id,))
        return {
            "id": str(seq["id"]), "status": seq["status"], "stop_reason": seq["stop_reason"],
            "recipient_email": seq["recipient_email"],
            "steps": [{
                "id": str(s["id"]), "step_no": s["step_no"], "state": s["state"], "reason": s["reason"],
                "version": s["version"], "due_at": _iso(s["due_at"]), "deadline_at": _iso(s["deadline_at"]),
                "send_calls": s["send_calls"], "sent_at": _iso(s["sent_at"]),
                "duplicate_risk": any(a["step_id"] == s["id"] and a["overridden_at"] and a["result"] != "NOT_SENT"
                                      for a in attempts),
                "attempts": [{"id": str(a["id"]), "attempt_no": a["attempt_no"], "result": a["result"],
                              "error_class": a["error_class"], "call_started_at": _iso(a["call_started_at"]),
                              "overridden": a["overridden_at"] is not None}
                             for a in attempts if a["step_id"] == s["id"]],
            } for s in steps],
            "observations": [{"id": str(o["id"]), "class": o["class"], "occurred_at": _iso(o["occurred_at"]),
                              "wait_until": _iso(o["wait_until"]), "message_id": o["gmail_message_id"],
                              "dismissed": o["dismissed_at"] is not None} for o in observations],
            "timeline": [{"type": e["type"], "at": _iso(e["at"]), "actor": e["actor"],
                          "step_id": e["step_id"] and str(e["step_id"]),
                          "attempt_id": e["attempt_id"] and str(e["attempt_id"]),
                          **{k: v for k, v in e["payload"].items() if k != "seen_message_ids"}} for e in events],
        }

    def cancel(self, mailbox_id, sequence_id, actor: str = "student") -> dict:
        with self.db.tx() as t:
            if not t.one("SELECT 1 FROM sequences WHERE id = %s AND mailbox_id = %s", (sequence_id, mailbox_id)):
                raise NotFoundError("Sequence")
            seq, steps = core.lock_sequence(t, sequence_id)
            core.stop_sequence(t, seq, steps, "cancelled", actor)
            maybe = []
            for s in steps:
                if s["state"] != State.SENT and any(
                        a["call_started_at"] and a["result"] != Result.NOT_SENT
                        for a in core.attempts_of(t, s["id"])):
                    maybe.append(str(s["id"]))
            return {"status": seq["status"],
                    "stopped_steps": [str(s["id"]) for s in steps if s["state"] == State.STOPPED],
                    "may_already_be_sent": maybe}

    def resolve(self, mailbox_id, step_id, *, action: str, expected_version: int,
                accept_duplicate_risk: bool = False, note: str | None = None,
                observation_id: str | None = None, actor: str = "student") -> dict:
        with self.db.tx() as t:
            if not t.one("SELECT 1 FROM steps s JOIN sequences q ON q.id = s.sequence_id "
                         "WHERE s.id = %s AND q.mailbox_id = %s", (step_id, mailbox_id)):
                raise NotFoundError("Step")
            seq, step, steps = core.lock_step(t, step_id)
            if step["version"] != expected_version:
                raise ApiError(409, "version_conflict", "The step changed. Read it again.")
            attempts = core.attempts_of(t, step_id)
            if action == "override_and_retry":      # refused early for UNKNOWN steps as well
                self._check_waited(t, attempts)
            if step["state"] != State.REVIEW:
                raise ApiError(409, "not_in_review", "Only a step in REVIEW can be resolved.")
            where = dict(sequence_id=seq["id"], step_id=step["id"], actor=actor)
            overridden: list[str] = []

            if action == "mark_sent":
                core.mark_sent(t, self.cfg, seq, steps, step, message_id=None, sent_at=t.now, label="T16")
            elif action == "stop":
                core.stop_sequence(t, seq, steps, "stopped_by_person", actor)
            else:
                if any(a["reported_outcome"] == Result.ACCEPTED and a["report_applied_at"] is None for a in attempts):
                    raise ApiError(409, "version_conflict", "New evidence is waiting. Read the step again.")
                if action == "confirm_not_sent":
                    if any(a["result"] != Result.NOT_SENT for a in attempts):
                        raise ApiError(422, "no_proof_of_non_delivery",
                                       "The server does not hold proof that every attempt did not send.")
                    label = "T21"
                elif action == "override_and_retry":
                    overridden = self._override(t, seq, step, attempts, accept_duplicate_risk, note, actor)
                    label = "T22"
                elif action == "dismiss":
                    self._dismiss(t, seq, attempts, observation_id, actor)
                    label = "T23"
                else:
                    raise ApiError(400, "unknown_action", "Unknown action.")
                self._release(t, seq, steps, step, label, actor)
            t.event("manual_resolution", **where, action=action)
            return {"state": step["state"], "version": step["version"],
                    **({"overridden_attempts": overridden} if overridden else {})}

    def _override(self, t, seq, step, attempts, accept, note, actor) -> list[str]:
        blocking = [a for a in attempts if is_blocking(a["result"], a["overridden_at"] is not None)]
        if not blocking:
            raise ApiError(422, "nothing_to_override", "There is no unresolved attempt.")
        if seq["status"] != "ACTIVE":
            raise ApiError(422, "sequence_not_active", "The sequence is not active.")
        if accept is not True:
            raise ApiError(422, "risk_not_accepted", "accept_duplicate_risk must be true.")
        if not (note and note.strip()):
            raise ApiError(422, "note_required", "A note is required.")
        for a in blocking:
            t.run("UPDATE attempts SET overridden_at=%s, overridden_by=%s, override_note=%s, "
                  "result=coalesce(result,'UNKNOWN') WHERE id=%s", (t.now, actor, note, a["id"]))
            t.event("override_authorised", sequence_id=seq["id"], step_id=step["id"], attempt_id=a["id"],
                    actor=actor)
        return [str(a["id"]) for a in blocking]

    def _check_waited(self, t, attempts):
        last_call = max((a["call_started_at"] for a in attempts if a["call_started_at"]), default=None)
        if last_call and t.now - last_call < self.cfg.override_wait:
            raise ApiError(422, "too_soon", "Wait 15 minutes after the last send call.")

    def _dismiss(self, t, seq, attempts, observation_id, actor):
        try:
            oid = uuid.UUID(str(observation_id))
        except ValueError:
            raise ApiError(422, "observation_required", "dismiss needs a valid observation_id.") from None
        o = t.one("SELECT * FROM observations WHERE id = %s AND sequence_id = %s", (oid, seq["id"]))
        if not o:
            raise ApiError(422, "unknown_observation", "That observation is not part of this sequence.")
        if MessageClass(o["class"]) not in DISMISSABLE:
            raise ApiError(422, "cannot_dismiss", f"{o['class']} cannot be dismissed.")
        if any(is_blocking(a["result"], a["overridden_at"] is not None) for a in attempts):
            raise ApiError(422, "unresolved_attempt", "An attempt is unresolved; dismiss cannot release it.")
        t.run("UPDATE observations SET dismissed_by=%s, dismissed_at=%s WHERE id=%s", (actor, t.now, oid))

    def _release(self, t, seq, steps, step, label, actor):
        """A person's release restarts the clock and re-runs the stored stopping evidence."""
        stopping = t.one("SELECT class FROM observations WHERE sequence_id=%s AND class = ANY(%s) LIMIT 1",
                         (seq["id"], [c.value for c in STOP_CLASSES]))
        if stopping and seq["status"] == "ACTIVE":
            core.stop_sequence(t, seq, steps, stopping["class"].lower(), actor)
            return
        core.move(t, seq, step, label, State.SCHEDULED, reason=None, send_failures=0, lease_expiries=0,
                  read_failures=0, **core.release_fields(t, seq, t.now, self.cfg))
