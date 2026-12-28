"""Failure matrix row 09: auto reply without date."""
from world import AUTO


def test(world):
    w = world
    w.create(); w.due(); w.reply("I am away and will reply later.", headers=AUTO); w.send()
    assert (w.state(), w.sends()) == ("REVIEW", 0)
