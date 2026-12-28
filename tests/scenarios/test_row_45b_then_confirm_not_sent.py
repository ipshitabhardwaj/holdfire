"""Failure matrix row 45b: then confirm not sent."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused")
    paused = w.pause("w1", "after_send")
    w.to_review_while_in_flight()
    paused.finish(); w.reconcile()
    w.resolve("confirm_not_sent")
    assert (w.state(), w.sends()) == ("SCHEDULED", 0)
