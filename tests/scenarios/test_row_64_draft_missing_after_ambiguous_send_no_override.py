"""Failure matrix row 64: draft missing after ambiguous send no override."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("timeout"); w.send()
    w.gmail.remove_draft(w.step()["draft_id"])
    w.clock.advance(minutes=16); w.reconcile(); w.send("w2")
    assert (w.state(), w.attempts()[0]["result"], w.gmail.drafts(), w.sends()) == ("REVIEW", "UNKNOWN", {}, 0)
