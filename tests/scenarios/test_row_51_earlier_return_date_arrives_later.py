"""Failure matrix row 51: earlier return date arrives later."""
from world import AUTO


def test(world):
    w = world
    w.create(); w.due(); w.reply("Out of office, back on 2027-01-20.", headers=AUTO); w.send()
    first = w.step()["deadline_at"]
    w.clock.advance(days=1); w.reply("Out of office, back on 2027-01-09.", headers=AUTO)
    w.q("UPDATE steps SET due_at = %s RETURNING id", w.clock.now())
    w.send()
    assert (w.step()["deadline_at"], w.sends()) == (first, 0)
