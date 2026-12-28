"""Failure matrix row 08: same auto reply date passed."""
from datetime import datetime, timezone
from world import AUTO


def test(world):
    w = world
    w.create(); w.due(); w.reply("I am out of office, back on 2027-01-10.", headers=AUTO); w.send()
    w.clock.set(datetime(2027, 1, 11, 1, tzinfo=timezone.utc)); w.send()
    assert (w.state(), w.sends()) == ("SENT", 1)
