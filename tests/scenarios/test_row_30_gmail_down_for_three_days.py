"""Failure matrix row 30: gmail down for three days."""
def test(world):
    w = world
    w.create(); w.due(); w.outage(72); w.send()
    assert (w.state(), w.sends()) == ("REVIEW", 0)
    assert w.step()["reason"] == "deadline_passed"
