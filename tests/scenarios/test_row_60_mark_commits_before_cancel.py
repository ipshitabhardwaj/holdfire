"""Failure matrix row 60: mark commits before cancel."""
def test(world):
    w = world
    w.create(steps=2); w.due()
    paused = w.pause("w1", "after_mark")
    answer = w.cancel()
    paused.finish()
    assert answer["may_already_be_sent"] == [str(w.step_ids[0])]
    assert (w.state(), w.state(1), w.sends()) == ("SENT", "STOPPED", 1)
