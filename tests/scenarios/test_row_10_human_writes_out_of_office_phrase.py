"""Failure matrix row 10: human writes out of office phrase."""
def test(world):
    w = world
    w.create(); w.due(); w.reply("Sorry, I am on leave this week, will look after."); w.send()
    assert (w.state(), w.sends()) == ("REVIEW", 0)
