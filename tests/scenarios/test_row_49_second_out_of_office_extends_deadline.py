"""Failure matrix row 49: second out of office extends deadline."""
from datetime import datetime, timedelta, timezone
from world import AUTO


def day(n):
    return datetime(2027, 1, n, tzinfo=timezone.utc)


def test(world):
    w = world
    w.create(); w.due(); w.reply("Out of office, back on 2027-01-08.", headers=AUTO); w.send()
    w.clock.set(day(9) + timedelta(hours=1))
    w.reply("Out of office, back on 2027-01-12.", headers=AUTO); w.send()
    assert w.step()["deadline_at"] == day(13) + timedelta(hours=48)
    w.clock.set(day(13) + timedelta(hours=1)); w.send()
    assert (w.state(), w.sends()) == ("SENT", 1)
