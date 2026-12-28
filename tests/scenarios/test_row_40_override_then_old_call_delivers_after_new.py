"""Failure matrix row 40: override then old call delivers after new."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("late"); w.send()
    w.clock.advance(minutes=16); w.reconcile(); w.override(); w.send("w2")
    assert (w.state(), w.sends()) == ("SENT", 1)
    w.gmail.deliver_pending()
    w.clock.advance(minutes=6); w.reconcile()
    assert (w.state(), w.sends()) == ("SENT", 2)
    assert w.events("duplicate_detected") and w.sequence()["status"] == "STOPPED"
