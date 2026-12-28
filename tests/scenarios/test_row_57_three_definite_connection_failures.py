"""Failure matrix row 57: three definite connection failures."""
def test(world):
    w = world
    w.create(); w.due()
    for _ in range(3):
        w.gmail.script_send("refused"); w.send(); w.clock.advance(minutes=10)
    s = w.step()
    assert (s["state"], w.sends(), s["send_calls"], s["send_failures"]) == ("REVIEW", 0, 3, 3)
