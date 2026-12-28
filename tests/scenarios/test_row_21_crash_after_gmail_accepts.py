"""Failure matrix row 21: crash after gmail accepts."""
def test(world):
    w = world
    w.create(); w.due(); w.crash_send("after_send")
    w.expire_lease(); w.reap()
    assert w.state() == "UNKNOWN"
    w.reconcile(); w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 1)
