"""Failure matrix row 67: dismiss a stopping observation."""
import pytest
from holdfire.domain.errors import ApiError


def test(world):
    w = world
    w.ambiguous_to_review()
    oid = w.observe("HUMAN_REPLY")
    with pytest.raises(ApiError) as e:
        w.resolve("dismiss", observation_id=oid)
    assert (e.value.status, e.value.code, w.sends()) == (422, "cannot_dismiss", 0)
