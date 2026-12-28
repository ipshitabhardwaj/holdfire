"""Failure matrix row 54: out of office beyond thirty days."""
from world import AUTO


def test(world):
    w = world
    w.create(); w.due(); w.reply("Out of office, back on 2027-03-01.", headers=AUTO); w.send()
    assert (w.state(), w.sends(), w.step()["reason"]) == ("REVIEW", 0, "wait_exceeds_limit")
