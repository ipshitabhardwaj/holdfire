"""Failure matrix row 56: draft deleted after ambiguous send then override."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("timeout"); w.send()
    w.gmail.remove_draft(w.step()["draft_id"])
    w.clock.advance(minutes=16); w.reconcile(); w.override(); w.send()
    a, b = w.attempts()
    assert a["draft_key"] != b["draft_key"] and a["result"] == "UNKNOWN"
    assert (w.state(), w.sends()) == ("SENT", 1)
