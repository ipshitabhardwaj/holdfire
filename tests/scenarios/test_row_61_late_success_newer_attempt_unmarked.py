"""Failure matrix row 61: late success newer attempt unmarked."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(hide_sent=True)
    old = w.pause("w1", "after_send")
    w.to_review_while_in_flight(); w.override()
    new = w.pause("w2", "before_mark")
    old.finish(); w.hf.reconciler().apply_reports()
    new.finish()
    assert (w.state(), w.sends(), len(w.gmail.calls())) == ("SENT", 1, 1)
    assert w.attempts()[1]["error_class"] == "SUPERSEDED"
