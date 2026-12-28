"""Failure matrix row 11: student followed up by hand."""
from world import ME


def test(world):
    w = world
    w.create(); w.due()
    w.gmail.deliver(sender=ME, to=w.recipient, subject="Re: Internship", text="Just checking in.", thread_id=w.thread)
    w.send()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
