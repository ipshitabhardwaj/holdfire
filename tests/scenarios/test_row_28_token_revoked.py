"""Failure matrix row 28: token revoked."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(revoked=True); w.send()
    assert w.q("SELECT status FROM mailboxes")[0]["status"] == "NEEDS_AUTH"
    w.clock.advance(hours=1)
    assert w.send() is False and w.sends() == 0
