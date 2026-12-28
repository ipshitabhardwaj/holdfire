"""Failure matrix row 62: late success newer attempt marked."""
def test(world):
    w = world
    w.create(steps=2); w.due(); w.gmail.set(hide_sent=True)
    old = w.pause("w1", "after_send")
    w.to_review_while_in_flight(); w.override()
    new = w.pause("w2", "after_mark")
    old.finish(); w.hf.reconciler().apply_reports()
    new.finish(); w.hf.reconciler().apply_reports()
    assert (w.state(), w.sends()) == ("SENT", 2)
    assert w.events("duplicate_detected")
    assert (w.sequence()["status"], w.state(1)) == ("STOPPED", "STOPPED")
