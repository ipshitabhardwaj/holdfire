"""Failure matrix row 18: crash after claim."""
def test(world):
    w = world
    w.create(); w.due(); w.crash_send("after_claim")
    assert w.state() == "CLAIMED"
    w.expire_lease(); w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 1)
