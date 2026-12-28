"""Failure matrix row 37: late success after review."""
def test(world):
    w = world
    w.create(steps=2); w.due(); w.gmail.set(hide_sent=True)
    paused = w.pause("w1", "after_send")
    w.to_review_while_in_flight()
    paused.finish(); w.reconcile()
    assert (w.state(), w.sends()) == ("SENT", 1)
    assert w.state(1) == "SCHEDULED" and w.step(1)["due_at"] is not None
