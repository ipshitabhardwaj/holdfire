"""Failure matrix row 29: read fails on second search page."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_read("search_page"); w.send()
    assert (w.state(), w.sends()) == ("SCHEDULED", 0)
    assert w.attempts() == [] and not w.events("send_authorised")
