"""The two earlier baseline senders, run against the same fake mailbox.

A checks only for a reply in the thread. B also checks the sender and retries failures.
Both record 'sent' only after the call returns, which is what a simple cron job does.
"""
from holdfire.gmail import port
from holdfire.sim import ME, THEM
from holdfire.worker.hooks import SimulatedCrash

MBX = port.MailboxRef("baseline", ME)


class Baseline:
    check_sender = False
    retries = 0

    def __init__(self, sim):
        self.sim, self.sent_flag, self.crash_point = sim, False, None
        self.first_at = sim.clock.now()

    def _replied(self) -> bool:
        g = self.sim.gmail
        if any(m.sender == THEM for m in g.get_thread(MBX, self.sim.thread)):
            return True
        return self.check_sender and bool(g.search_messages(MBX, THEM, self.first_at))

    def run(self):
        if self.sent_flag or self._replied():
            return
        for _ in range(1 + self.retries):
            g = self.sim.gmail
            draft = g.create_draft(MBX, self.sim.thread, port.OutgoingMessage(
                ME, THEM, "Re: Internship", "Following up on my note.", "baseline"))
            if self.crash_point == "before_call":
                self.crash_point = None
                raise SimulatedCrash()
            result = g.send_draft(MBX, draft, 30)
            if self.crash_point == "after_accept":
                self.crash_point = None
                raise SimulatedCrash()
            if result.outcome == port.ACCEPTED:
                self.sent_flag = True
                return


class BaselineA(Baseline):
    pass


class BaselineB(Baseline):
    check_sender = True
    retries = 2
