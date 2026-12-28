"""Failure matrix row 15: lease expires before authorisation."""
def test(world):
    w = world
    w.create(); w.due()

    def takeover():
        w.expire_lease()
        w.other_worker()
    w.interrupted_send("before_authorise", takeover)
    assert (w.state(), w.sends()) == ("SENT", 1)
    assert w.events("stale_write_rejected")
    assert len(w.attempts()) == 1
