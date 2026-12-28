"""Failure matrix row 25: draft missing no sent message."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("timeout"); w.send()
    w.gmail.remove_draft(w.step()["draft_id"])
    w.clock.advance(minutes=16); w.reconcile()
    assert (w.state(), w.sends()) == ("REVIEW", 0)
