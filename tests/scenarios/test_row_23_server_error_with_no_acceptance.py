"""Failure matrix row 23: server error with no acceptance."""
def test(world):
    w = world
    w.ambiguous_to_review("500")
    assert (w.state(), w.sends()) == ("REVIEW", 0)
    assert w.send() is False and len(w.gmail.calls()) == 1
