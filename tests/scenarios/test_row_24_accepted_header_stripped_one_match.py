"""Failure matrix row 24: accepted header stripped one match."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(strip_header=True); w.gmail.script_send("timeout_accept"); w.send()
    w.clock.advance(minutes=1); w.reconcile()
    assert (w.state(), w.sends()) == ("SENT", 1)
    assert w.attempts()[0]["result"] == "ACCEPTED"
