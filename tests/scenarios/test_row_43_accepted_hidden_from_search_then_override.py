"""Failure matrix row 43: accepted hidden from search then override."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(hide_sent=True); w.gmail.script_send("timeout_accept"); w.send()
    w.clock.advance(minutes=16); w.reconcile(); w.override()
    w.gmail.set(hide_sent=False); w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 2)        # a documented limit of overriding
    assert not w.events("duplicate_detected")
