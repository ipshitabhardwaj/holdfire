"""Failure matrix row 48: reaper beats send mark."""
def test(world):
    w = world
    w.create(); w.due()
    paused = w.pause("w1", "before_mark")
    w.expire_lease(); w.reap()
    paused.finish()
    assert w.gmail.calls() == [] and w.state() == "SCHEDULED"
    w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 1)
