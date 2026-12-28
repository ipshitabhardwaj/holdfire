"""A simulated world (fake clock, fake mailbox, real PostgreSQL) used by the demo and evaluation."""
import uuid

import psycopg

from .app import Holdfire
from .domain.clock import FakeClock
from .gmail.fake import FakeGmail
from .worker.hooks import Hooks, SimulatedCrash

ME, THEM = "student@fake.test", "founder@startup.example"
TABLES = "events, observations, attempts, steps, sequences, idempotency_keys, worker_heartbeats, mailboxes"


class Sim:
    def __init__(self, app_dsn: str, owner_dsn_for_reset: str | None = None):
        if owner_dsn_for_reset:
            with psycopg.connect(owner_dsn_for_reset, autocommit=True) as c:
                c.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
        self.clock = FakeClock()
        self.gmail = FakeGmail(self.clock)
        self.hf = Holdfire(app_dsn, self.gmail, clock=self.clock, pool_size=6)
        self.mailbox_id = self.hf.api.add_mailbox(ME, uuid.uuid4().hex)

    def create(self, steps: int = 1):
        first = self.gmail.deliver(sender=ME, to=THEM, subject="Internship", text="My first note.")
        self.thread = first.thread_id
        spec = [{"step_no": 1, "delay_hours": 96, "body": "Following up on my note."},
                {"step_no": 2, "delay_hours": 72, "body": "One last note from me."}][:steps]
        body = self.hf.api.create_sequence(
            mailbox_id=self.mailbox_id, key=uuid.uuid4().hex, request_hash="sim", recipient=THEM,
            thread_id=first.thread_id, initial_message_id=first.id, initial_sent_at=first.at, steps=spec)
        self.seq_id = uuid.UUID(body["id"])

    def reply(self, text="Thanks, happy to chat.", *, sender=THEM, thread=True, headers=None, report=None,
              subject="Re: Internship"):
        self.gmail.deliver(sender=sender, to=ME, subject=subject, text=text, headers=headers, report=report,
                           thread_id=self.thread if thread else None)

    def view(self) -> dict:
        return self.hf.api.get_sequence(self.mailbox_id, self.seq_id)

    def state(self, i: int = 0) -> str:
        return self.view()["steps"][i]["state"]

    def send(self, worker: str = "w1", hooks: Hooks | None = None) -> bool:
        return self.hf.sender(worker, hooks=hooks or Hooks()).run_once()

    def crash(self, point: str) -> None:
        hooks = Hooks()
        hooks.crash_at(point)
        try:
            self.send(hooks=hooks)
        except SimulatedCrash:
            pass

    def recover(self, minutes: float = 3) -> None:
        self.clock.advance(minutes=minutes)
        self.hf.reaper().run_once()
        self.hf.reconciler().run_once()
        self.send("w2")

    def sends(self) -> int:
        return len(self.gmail.accepted())

    def close(self):
        self.hf.close()
