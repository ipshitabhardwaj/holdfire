"""Failure matrix row 39: override then late success before new authorisation."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(hide_sent=True)
    paused = w.pause("w1", "after_send")
    w.to_review_while_in_flight()
    w.override()
    paused.finish(); w.reconcile(); w.send("w2")
    assert (w.state(), w.sends(), len(w.gmail.calls())) == ("SENT", 1, 1)
