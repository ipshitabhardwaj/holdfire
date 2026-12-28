"""Failure matrix row 01: no replies step due."""
def test(world):
    w = world
    w.create(); w.due(); w.send()
    assert (w.state(), w.sends()) == ("SENT", 1)
