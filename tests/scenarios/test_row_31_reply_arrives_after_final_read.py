"""Failure matrix row 31: reply arrives after final read."""
def test(world):
    w = world
    w.create(steps=2); w.due()
    w.interrupted_send("before_mark", lambda: w.reply("Wait, please hold on."))
    assert (w.state(), w.sends()) == ("SENT", 1)
    assert w.events("crossed_reply")
    assert (w.sequence()["status"], w.state(1)) == ("STOPPED", "STOPPED")
