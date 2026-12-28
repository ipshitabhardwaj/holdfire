"""Failure matrix row 06: temporary delay report."""
from holdfire.policy.model import DeliveryReport


def test(world):
    w = world
    w.create(); w.due()
    w.reply("Still trying", sender="mailer-daemon@googlemail.com",
            report=DeliveryReport("delayed", "4.4.7", (w.recipient,)))
    w.send()
    assert (w.state(), w.sends()) == ("SCHEDULED", 0)
    assert w.step()["due_at"] > w.clock.now()
