"""Failure matrix row 41: ambiguous never accepted then override."""
def test(world):
    w = world
    w.ambiguous_to_review(); w.override(); w.send()
    assert (w.state(), w.sends()) == ("SENT", 1)
    first = w.attempts()[0]
    assert first["result"] == "UNKNOWN" and first["overridden_at"] is not None
