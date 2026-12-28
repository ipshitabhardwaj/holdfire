"""Failure matrix row 04: colleague writes in new thread."""
def test(world):
    w = world
    w.create(); w.due(); w.reply("I saw your note to our founder.", sender="cto@startup.example", thread=False); w.send()
    assert (w.state(), w.sends()) == ("REVIEW", 0)
