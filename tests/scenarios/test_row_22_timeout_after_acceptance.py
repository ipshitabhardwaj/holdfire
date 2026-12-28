"""Failure matrix row 22: timeout after acceptance."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("timeout_accept"); w.send()
    assert w.state() == "UNKNOWN"
    w.reconcile(); w.clock.advance(minutes=1); w.reconcile()
    assert (w.state(), w.sends()) == ("SENT", 1)
