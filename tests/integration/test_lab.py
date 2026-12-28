import pytest

from holdfire.config import Settings
from holdfire.lab import SCENARIOS, run_scenario


@pytest.mark.parametrize("name", SCENARIOS)
def test_simple_sender_duplicates_and_holdfire_does_not(database, name):
    settings = Settings(database["app"], database["owner"], "holdfire_app", "fake", "unused", (), None)
    result = run_scenario(settings, name)
    assert (result["simple"]["emails"], result["holdfire"]["emails"]) == (2, 1)
