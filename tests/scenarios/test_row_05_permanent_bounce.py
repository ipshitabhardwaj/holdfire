"""Failure matrix row 05: permanent bounce."""
from holdfire.policy.model import DeliveryReport


def test(world):
    w = world
    w.create(); w.due()
    w.reply("Address not found", sender="mailer-daemon@googlemail.com",
            report=DeliveryReport("failed", "5.1.1", (w.recipient,)))
    w.send()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
