"""Failure matrix row 12: opt out reply."""
import pytest
from holdfire.domain.errors import ApiError


def test(world):
    w = world
    w.create(); w.due(); w.reply("Please stop emailing me."); w.send()
    assert (w.state(), w.sends()) == ("STOPPED", 0)
    with pytest.raises(ApiError) as e:
        w.create()                      # the address stays suppressed, even on a new thread
    assert e.value.code == "recipient_opted_out"
