"""Failure matrix row 53: repeated rate limit past deadline."""
def test(world):
    w = world
    w.create(); w.due()
    for _ in range(12):
        w.gmail.script_send("429"); w.send(); w.clock.advance(hours=5)
    assert (w.state(), w.sends(), w.step()["send_failures"]) == ("REVIEW", 0, 0)
    assert w.step()["rate_limit_hits"] >= 3
