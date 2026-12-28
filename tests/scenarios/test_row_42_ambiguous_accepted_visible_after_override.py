"""Failure matrix row 42: ambiguous accepted visible after override."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(hide_sent=True); w.gmail.script_send("timeout_accept"); w.send()
    w.clock.advance(minutes=16); w.reconcile(); w.override()
    w.gmail.reveal(); w.send("w2")
    assert (w.state(), w.sends(), len(w.gmail.calls())) == ("SENT", 1, 1)
