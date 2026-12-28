"""Failure matrix row 65: no wait observations."""
from datetime import timedelta


def test(world):
    w = world
    w.create()
    s = w.step()
    assert s["deadline_at"] == s["base_due_at"] + timedelta(hours=48) and w.sends() == 0
