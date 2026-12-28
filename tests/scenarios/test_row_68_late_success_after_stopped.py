"""Failure matrix row 68: late success after stopped."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(hide_sent=True)
    paused = w.pause("w1", "after_send")
    w.to_review_while_in_flight()
    w.cancel()
    assert w.state() == "STOPPED"
    paused.finish(); w.reconcile()
    assert (w.state(), w.sends(), w.sequence()["status"]) == ("SENT", 1, "STOPPED")
