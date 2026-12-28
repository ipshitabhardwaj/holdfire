"""Failure matrix row 16: old worker reports late success."""
def test(world):
    w = world
    w.create(); w.due()
    w.interrupted_send("after_send", lambda: (w.expire_lease(), w.reap()))
    assert w.state() == "UNKNOWN"
    assert w.attempts()[0]["reported_outcome"] == "ACCEPTED"
    w.hf.reconciler().apply_reports()
    assert (w.state(), w.sends()) == ("SENT", 1)
