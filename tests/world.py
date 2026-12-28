"""One test universe: a fake clock, a fake mailbox and a real database."""
import random
import threading
import uuid

from holdfire.app import Holdfire
from holdfire.domain.clock import FakeClock
from holdfire.gmail.fake import FakeGmail
from holdfire.worker.hooks import Hooks, SimulatedCrash

ME, THEM = "student@fake.test", "founder@startup.example"
AUTO = {"Auto-Submitted": "auto-replied"}


class Paused:
    def __init__(self, world, worker, point):
        self.reached, self.go, self.error = threading.Event(), threading.Event(), None
        hooks = Hooks()

        def hold():
            self.reached.set()
            assert self.go.wait(30), "never released"
        hooks.on(point, hold)

        def run():
            try:
                world.hf.sender(worker, hooks=hooks).run_once()
            except BaseException as e:          # surfaced by finish()
                self.error = e
                self.reached.set()
        self.thread = threading.Thread(target=run)
        self.thread.start()
        assert self.reached.wait(30), f"{worker} never reached {point}"

    def finish(self):
        self.go.set()
        self.thread.join(30)
        assert not self.thread.is_alive()
        if self.error:
            raise self.error


class World:
    def __init__(self, dsn):
        self.clock = FakeClock()
        self.gmail = FakeGmail(self.clock)
        self.dsn = dsn
        self.apps = []
        self.hf = self.new_app()
        self.hooks = self.hf.hooks
        self.token = "test-token-" + uuid.uuid4().hex
        self.mailbox_id = self.hf.api.add_mailbox(ME, self.token)
        self.seq_id = None

    def new_app(self):
        hf = Holdfire(self.dsn, self.gmail, clock=self.clock, rng=random.Random(1), pool_size=6)
        self.apps.append(hf)
        return hf

    def close(self):
        for a in self.apps:
            a.close()

    # ---- setup ------------------------------------------------------------------
    def create(self, *, steps=1, recipient=THEM, delay=96, second_delay=72, key=None, age_hours=0):
        initial = self.gmail.deliver(sender=ME, to=recipient, subject="Internship", text="My first note.")
        self.initial, self.recipient, self.thread = initial, recipient, initial.thread_id
        spec = [{"step_no": 1, "delay_hours": delay, "body": "Following up on my note."}]
        if steps == 2:
            spec.append({"step_no": 2, "delay_hours": second_delay, "body": "One last note from me."})
        body = self.hf.api.create_sequence(
            mailbox_id=self.mailbox_id, key=key or uuid.uuid4().hex, request_hash="h", recipient=recipient,
            thread_id=initial.thread_id, initial_message_id=initial.id, initial_sent_at=initial.at, steps=spec)
        self.seq_id = uuid.UUID(body["id"])
        self.step_ids = [uuid.UUID(s["id"]) for s in body["steps"]]
        return body

    def due(self, **extra):
        """Move past the first follow-up's due time."""
        self.clock.advance(hours=97, **extra)

    def reply(self, text="Thanks, happy to chat.", *, sender=None, thread=True, subject="Re: Internship", **kw):
        return self.gmail.deliver(sender=sender or self.recipient, to=ME, subject=subject, text=text,
                                  thread_id=self.thread if thread else None, **kw)

    # ---- actors -----------------------------------------------------------------
    def send(self, worker="w1", app=None) -> bool:
        return (app or self.hf).sender(worker).run_once()

    def crash_send(self, point, worker="w1"):
        self.hooks.crash_at(point)
        try:
            self.send(worker)
        except SimulatedCrash:
            return
        raise AssertionError(f"crash point {point} was never reached")

    def pause(self, worker, point) -> "Paused":
        """Run a sender in its own thread, on its own connections, and hold it at a named point."""
        return Paused(self, worker, point)

    def once(self, point, action):
        """Run action inside the worker at a named point, one time."""
        done = []

        def run():
            if not done:
                done.append(True)
                action()
        self.hooks.on(point, run)

    def interrupted_send(self, point, action, worker="w1"):
        self.once(point, action)
        return self.send(worker)

    def other_worker(self, worker="w2"):
        return self.hf.sender(worker, hooks=Hooks()).run_once()

    def to_review_while_in_flight(self):
        """The first worker is presumed dead and its step parked in REVIEW."""
        self.expire_lease()
        self.reap()
        self.clock.advance(minutes=16)
        self.reconcile()
        assert self.state() == "REVIEW"

    def outage(self, hours, every=6):
        for _ in range(hours // every):
            self.gmail.script_read("unavailable")
            self.send()
            self.clock.advance(hours=every)
        self.gmail.set(read_script=[])

    def observe(self, cls="HUMAN_REPLY", wait_until=None):
        """Store an observation directly, as an earlier read would have."""
        from holdfire.policy.model import MessageClass, Observation
        from holdfire.store.worker_tx import store_observation
        with self.hf.db.tx() as t:
            seq = t.one("SELECT * FROM sequences WHERE id = %s", (self.seq_id,))
            store_observation(t, seq, Observation(uuid.uuid4().hex, MessageClass(cls), t.now, wait_until,
                                                  self.recipient))
        return str(self.q("SELECT id FROM observations ORDER BY occurred_at DESC LIMIT 1")[0]["id"])

    def client(self):
        from fastapi.testclient import TestClient
        from holdfire.api.routes import create_app
        return TestClient(create_app(self.hf), headers={"Authorization": f"Bearer {self.token}"})

    def check_invariant(self):
        """Accepted messages per step never exceed 1 plus the number of overrides."""
        for s in self.q("SELECT id, draft_key FROM steps"):
            attempts = self.q("SELECT draft_key, overridden_at FROM attempts WHERE step_id = %s", s["id"])
            keys = {a["draft_key"] for a in attempts}
            accepted = [m for m in self.gmail.accepted() if m.headers.get("x-holdfire-draft") in keys]
            assert len(accepted) <= 1 + sum(a["overridden_at"] is not None for a in attempts)

    def reap(self):
        return self.hf.reaper().run_once()

    def reconcile(self):
        return self.hf.reconciler().run_once()

    def clean(self):
        return self.hf.cleaner().run_once()

    def expire_lease(self):
        self.clock.advance(seconds=121)

    def recover(self):
        """What a fresh process would do after a crash."""
        self.expire_lease()
        self.reap()
        self.reconcile()
        self.send("w2")

    def cancel(self):
        return self.hf.api.cancel(self.mailbox_id, self.seq_id)

    def resolve(self, action, step=0, **kw):
        kw.setdefault("expected_version", self.step(step)["version"])
        return self.hf.api.resolve(self.mailbox_id, self.step_ids[step], action=action, **kw)

    def override(self, step=0):
        return self.resolve("override_and_retry", step, accept_duplicate_risk=True,
                            note="Not in Sent; I accept a possible duplicate")

    def ambiguous_to_review(self, outcome="500"):
        """A send with an unknown result that ends in REVIEW after 15 minutes."""
        self.create()
        self.due()
        self.gmail.script_send(outcome)
        self.send()
        self.clock.advance(minutes=16)
        self.reconcile()

    # ---- observations -------------------------------------------------------------
    def q(self, sql, *params):
        with self.hf.db.tx() as t:
            return t.all(sql, params)

    def step(self, i=0):
        return self.q("SELECT * FROM steps WHERE id = %s", self.step_ids[i])[0]

    def state(self, i=0):
        return self.step(i)["state"]

    def sequence(self):
        return self.q("SELECT * FROM sequences WHERE id = %s", self.seq_id)[0]

    def attempts(self, i=0):
        return self.q("SELECT * FROM attempts WHERE step_id = %s ORDER BY attempt_no", self.step_ids[i])

    def events(self, type_=None):
        rows = self.q("SELECT * FROM events ORDER BY id")
        return [r for r in rows if type_ is None or r["type"] == type_]

    def sends(self):
        """'Sends' counts messages the fake Gmail accepted."""
        return len(self.gmail.accepted())
