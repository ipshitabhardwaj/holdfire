"""Failure matrix row 58: cancel after mark then rate limited."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("429")
    paused = w.pause("w1", "after_mark")
    w.cancel()
    paused.finish()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
