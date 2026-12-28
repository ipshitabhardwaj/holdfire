"""Failure matrix row 50: same out of office read many times."""
from world import AUTO


def test(world):
    w = world
    w.create(); w.due(); w.reply("Out of office, back on 2027-01-20.", headers=AUTO); w.send()
    first = w.step()["deadline_at"]
    for _ in range(5):
        w.q("UPDATE steps SET due_at = %s RETURNING id", w.clock.now())    # force another wakeup
        w.send()
    assert (w.step()["deadline_at"], w.sends()) == (first, 0)
    assert len(w.events("decision_made")) == 6
