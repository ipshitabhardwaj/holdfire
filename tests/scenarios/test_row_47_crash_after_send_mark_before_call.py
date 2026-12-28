"""Failure matrix row 47: crash after send mark before call."""
def test(world):
    w = world
    w.create(); w.due(); w.crash_send("after_mark")
    w.expire_lease(); w.reap(); w.clock.advance(minutes=16); w.reconcile(); w.send("w2")
    assert (w.state(), w.sends(), w.gmail.calls()) == ("REVIEW", 0, [])
