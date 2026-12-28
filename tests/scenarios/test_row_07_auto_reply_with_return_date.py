"""Failure matrix row 07: auto reply with return date."""
from datetime import datetime, timezone
from world import AUTO


def test(world):
    w = world
    w.create(); w.due(); w.reply("I am out of office, back on 2027-01-10.", headers=AUTO); w.send()
    assert (w.state(), w.sends()) == ("SCHEDULED", 0)
    assert w.step()["due_at"] == datetime(2027, 1, 11, tzinfo=timezone.utc)
