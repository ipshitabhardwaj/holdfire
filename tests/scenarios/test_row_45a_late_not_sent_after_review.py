"""Failure matrix row 45a: late not sent after review."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused")
    paused = w.pause("w1", "after_send")
    w.to_review_while_in_flight()
    paused.finish(); w.reconcile()
    assert w.attempts()[0]["result"] == "NOT_SENT"
    assert (w.state(), w.sends()) == ("REVIEW", 0)
