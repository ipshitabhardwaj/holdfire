"""Failure matrix row 19: crash after draft creation."""
def test(world):
    w = world
    w.create(); w.due(); w.crash_send("after_draft_create")
    assert w.step()["draft_key"] and not w.step()["draft_id"]
    w.expire_lease(); w.send("w2"); w.clean()
    assert (w.state(), w.sends()) == ("SENT", 1)
    assert w.gmail.drafts() == {}
