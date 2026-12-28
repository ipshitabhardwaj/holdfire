"""Failure matrix row 38: late success then override with old version."""
import pytest
from holdfire.domain.errors import ApiError


def test(world):
    w = world
    w.create(); w.due(); w.gmail.set(hide_sent=True)
    paused = w.pause("w1", "after_send")
    w.to_review_while_in_flight()
    old = w.step()["version"]
    paused.finish(); w.reconcile()
    with pytest.raises(ApiError) as e:
        w.resolve("override_and_retry", expected_version=old, accept_duplicate_risk=True, note="n")
    assert e.value.status == 409 and w.sends() == 1
