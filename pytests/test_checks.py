"""Boundary tests for the check() function. No server needed."""
import pytest
from ev_telemetry import check


def sample(battery=50.0, energy=10.0, cost=4.5):
    return {"battery_percent": battery, "energy_delivered_kwh": energy, "cost_so_far": cost}


@pytest.mark.parametrize(
    "battery, is_valid",
    [(-0.1, False), (0.0, True), (100.0, True), (100.1, False)],
)
def test_battery_limits(battery, is_valid):
    problems = check(None, sample(battery=battery), price=0.45, fee=0.0)

    assert (problems == []) is is_valid
