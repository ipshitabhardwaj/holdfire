"""'Break it': a simple retrying sender and Holdfire go through the same failure, side by side.

SIMULATION. The mailbox is fake and the clock is simulated, because a timeout or a crash cannot be
ordered from real Gmail. Holdfire's code and PostgreSQL are real. The simple sender is written here
for comparison; it is not Otter or any other product.
"""
import threading

from .domain.clock import FakeClock
from .gmail import port
from .gmail.fake import FakeGmail
from .sim import ME, THEM, Sim
from .tempdb import temporary_database
from .worker.hooks import SimulatedCrash

FOLLOW_UP = "Following up on my note."
SCENARIOS = ("timeout", "crash", "workers")


class _SimpleSender:
    """Check for a reply, send, and remember 'sent' only after Gmail confirms. Otherwise try again."""

    def __init__(self):
        self.gmail = FakeGmail(FakeClock())
        self.first = self.gmail.deliver(sender=ME, to=THEM, subject="Internship", text="My first note.")
        self.mbx = port.MailboxRef("simple", ME)
        self.sent = False

    def run(self, *, after_check=lambda: None, crash=False, attempts=2):
        if self.sent or self.gmail.search_messages(self.mbx, THEM, self.first.at):
            return
        after_check()
        for _ in range(attempts):
            draft = self.gmail.create_draft(self.mbx, self.first.thread_id, port.OutgoingMessage(
                ME, THEM, "Re: Internship", FOLLOW_UP, "simple"))
            result = self.gmail.send_draft(self.mbx, draft, 30)
            if crash:
                raise SimulatedCrash()
            if result.outcome == port.ACCEPTED:
                self.sent = True
                return

    def count(self) -> int:
        return len(self.gmail.accepted())


def _together(*jobs):
    threads = [threading.Thread(target=job) for job in jobs]
    [t.start() for t in threads]
    [t.join() for t in threads]


def _simple(name: str) -> dict:
    s, steps = _SimpleSender(), []
    if name == "timeout":
        s.gmail.script_send("timeout_accept")
        s.run()
        steps = ["Sends. Gmail delivers it, but the answer is lost.", "Hears nothing back, so it sends again."]
    elif name == "crash":
        try:
            s.run(crash=True)
        except SimulatedCrash:
            pass
        steps = ["Sends, then crashes before writing down 'sent'.", "Restarts, sees no 'sent', and sends again."]
        s.run()
    else:
        both_checked = threading.Barrier(2)
        _together(*[lambda: s.run(after_check=lambda: both_checked.wait(10))] * 2)
        steps = ["Two copies of the program both see the follow-up is due.", "Both send it."]
    return {"emails": s.count(), "steps": steps}


def _holdfire(settings, name: str) -> dict:
    with temporary_database(settings.owner_database_url, settings.app_password) as dsn:
        sim = Sim(dsn)
        try:
            sim.create()
            sim.clock.advance(hours=97)
            if name == "timeout":
                sim.gmail.script_send("timeout_accept")
                sim.send()
                first = f"Sends. The answer is lost, so it records {sim.state()} and does not retry."
                sim.send("w2")
                sim.recover(1)
                last = f"Looks in the mailbox, finds the email, and records {sim.state()}."
            elif name == "crash":
                sim.crash("after_send")
                first = f"Sends, then crashes. The database still says {sim.state()}."
                sim.recover()
                last = f"Restarts, checks the mailbox before anything else, and records {sim.state()}."
            else:
                start = threading.Barrier(2)
                won = []

                def work(n):
                    start.wait(10)
                    won.append(sim.send(f"w{n}"))
                _together(lambda: work(1), lambda: work(2))
                first = f"Two workers start together. The database lets {sum(won)} of them take the follow-up."
                last = f"That one sends it and records {sim.state()}."
            return {"emails": sim.sends(), "steps": [first, last]}
        finally:
            sim.close()


def run_scenario(settings, name: str) -> dict:
    if name not in SCENARIOS:
        raise ValueError("unknown scenario")
    return {"simple": _simple(name), "holdfire": _holdfire(settings, name)}
