"""Failure matrix row 46a: late not sent newest attempt unknown."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused")
    w.interrupted_send("after_send", lambda: (w.expire_lease(), w.reap()))
    assert w.state() == "UNKNOWN"
    w.reconcile()
    assert w.attempts()[0]["result"] == "NOT_SENT"
    assert (w.state(), w.sends()) == ("SCHEDULED", 0)
