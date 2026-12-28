"""Failure matrix row 46b: then later attempt accepted."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused")
    w.interrupted_send("after_send", lambda: (w.expire_lease(), w.reap()))
    w.reconcile(); w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 1)
