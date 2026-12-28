"""Failure matrix row 20: crash after authorising before send mark."""
def test(world):
    w = world
    w.create(); w.due(); w.crash_send("after_authorise")
    w.expire_lease(); w.reap(); w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 1)
    assert [a["result"] for a in w.attempts()] == ["NOT_SENT", "ACCEPTED"]
