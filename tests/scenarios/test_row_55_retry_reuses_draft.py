"""Failure matrix row 55: retry reuses draft."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused"); w.send(); w.clock.advance(minutes=2); w.send()
    a, b = w.attempts()
    assert (a["draft_key"], a["draft_id"]) == (b["draft_key"], b["draft_id"])
    assert (w.state(), w.sends()) == ("SENT", 1)
