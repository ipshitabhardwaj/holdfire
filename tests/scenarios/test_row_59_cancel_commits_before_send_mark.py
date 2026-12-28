"""Failure matrix row 59: cancel commits before send mark."""
def test(world):
    w = world
    w.create(); w.due()
    paused = w.pause("w1", "before_mark")
    answer = w.cancel()
    paused.finish()
    assert (w.state(), w.sends(), w.gmail.calls()) == ("STOPPED", 0, [])
    assert answer["may_already_be_sent"] == []
    assert w.cancel() == answer
