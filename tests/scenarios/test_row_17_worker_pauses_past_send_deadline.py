"""Failure matrix row 17: worker pauses past send deadline."""
def test(world):
    w = world
    w.create(); w.due()
    w.interrupted_send("before_mark", lambda: w.clock.advance(seconds=11))
    assert w.state() == "SCHEDULED" and w.gmail.calls() == []
    w.clock.advance(minutes=2); w.send()
    assert (w.state(), w.sends(), w.step()["send_calls"]) == ("SENT", 1, 1)
