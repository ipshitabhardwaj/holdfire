"""Failure matrix row 26: connection refused once."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("refused"); w.send()
    assert w.state() == "SCHEDULED"
    w.clock.advance(minutes=2); w.send()
    assert (w.state(), w.sends()) == ("SENT", 1)
