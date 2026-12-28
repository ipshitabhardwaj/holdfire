"""Failure matrix row 33: cancel arrives during send."""
def test(world):
    w = world
    w.create(steps=2); w.due()
    paused = w.pause("w1", "after_mark")
    answer = w.cancel()
    paused.finish()
    assert answer["may_already_be_sent"] == [str(w.step_ids[0])]
    assert answer["stopped_steps"] == [str(w.step_ids[1])]
    assert (w.state(1), w.sends()) == ("STOPPED", 1)
