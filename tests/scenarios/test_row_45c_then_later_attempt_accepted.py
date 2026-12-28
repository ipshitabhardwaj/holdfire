"""Failure matrix row 45c: then later attempt accepted."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused")
    paused = w.pause("w1", "after_send")
    w.to_review_while_in_flight()
    paused.finish(); w.reconcile(); w.resolve("confirm_not_sent"); w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 1)
