"""Failure matrix row 03: recipient replies in new thread."""
def test(world):
    w = world
    w.create(); w.due(); w.reply(thread=False, subject="Your note"); w.send()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
