"""Failure matrix row 32: cancel wins race with authorisation."""
def test(world):
    w = world
    w.create(); w.due()
    paused = w.pause("w1", "before_authorise")
    w.cancel()
    paused.finish()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
    assert w.attempts() == []
