"""Failure matrix row 66: override with stored human reply."""
def test(world):
    w = world
    w.ambiguous_to_review(); w.observe("HUMAN_REPLY"); w.override()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
