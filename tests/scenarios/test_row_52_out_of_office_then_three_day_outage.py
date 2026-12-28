"""Failure matrix row 52: out of office then three day outage."""
from datetime import datetime, timezone
from world import AUTO


def test(world):
    w = world
    w.create(); w.due(); w.reply("Out of office, back on 2027-01-10.", headers=AUTO); w.send()
    w.clock.set(datetime(2027, 1, 11, 1, tzinfo=timezone.utc))
    w.outage(72); w.send()
    assert (w.state(), w.sends()) == ("REVIEW", 0)
