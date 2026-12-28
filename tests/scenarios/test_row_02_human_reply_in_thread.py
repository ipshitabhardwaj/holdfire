"""Failure matrix row 02: human reply in thread."""
def test(world):
    w = world
    w.create(); w.due(); w.reply(); w.send()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
