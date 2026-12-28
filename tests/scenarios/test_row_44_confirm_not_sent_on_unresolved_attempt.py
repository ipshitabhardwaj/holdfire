"""Failure matrix row 44: confirm not sent on unresolved attempt."""
import pytest
from holdfire.domain.errors import ApiError


def test(world):
    w = world
    w.ambiguous_to_review()
    with pytest.raises(ApiError) as e:
        w.resolve("confirm_not_sent")
    assert (e.value.status, e.value.code, w.sends()) == (422, "no_proof_of_non_delivery", 0)
