"""Failure matrix row 27: rate limited with retry time."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("429"); w.send()
    blocked = w.q("SELECT blocked_until FROM mailboxes")[0]["blocked_until"]
    assert blocked > w.clock.now() and w.send() is False
    w.clock.advance(minutes=11); w.send()
    assert (w.state(), w.sends()) == ("SENT", 1)
