"""Fault injection: the fake charger lies, and the collector must notice."""
import pytest
from ev_client import EvChargerClient

from helpers import run_collector


@pytest.mark.parametrize(
    "fault, message",
    [
        ("drop-battery", "battery fell"),
        ("drop-energy", "energy fell"),
        ("bad-cost", "but fee + kWh x price"),
        ("over-100", "is outside 0-100"),
    ],
)
def test_collector_catches_fault(start_charger, fault, message):
    url = start_charger(fault)
    EvChargerClient(url).start("ABB", budget=20, battery_percent=20)

    result = run_collector(url)

    assert result.returncode == 2, result.stdout + result.stderr
    assert message in result.stdout
