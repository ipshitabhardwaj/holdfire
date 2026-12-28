"""Failure matrix row 63: late not sent on old newer unknown."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused", "timeout")
    old = w.pause("w1", "after_send")
    w.to_review_while_in_flight(); w.override(); w.send("w2")
    before = w.step()
    old.finish(); w.hf.reconciler().apply_reports()
    after = w.step()
    assert w.attempts()[0]["result"] == "NOT_SENT"
    for field in ("state", "due_at", "send_failures", "send_calls", "rate_limit_hits"):
        assert after[field] == before[field]
    assert (after["state"], w.sends()) == ("UNKNOWN", 0)
