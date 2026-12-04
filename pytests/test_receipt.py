"""The final receipt is checked by the web collector's Run class."""
import pytest
from ev_client import EvChargerClient
from ev_telemetry_web import Run


@pytest.mark.parametrize(
    "fault, expected_problems",
    [("none", 0), ("receipt-mismatch", 1)],
)
def test_receipt_check(start_charger, fault, expected_problems):
    run = Run(EvChargerClient(start_charger(fault)))

    run.start({"mode": "drive", "charger": "ABB", "budget": 50, "battery_percent": 20,
               "step": 120, "kw": 150, "interval": 0})
    run.thread.join(timeout=20)
    outcome = run.snapshot()

    assert outcome["status"] == "done", outcome["error"]
    assert len(outcome["problems"]) == expected_problems, outcome["problems"]
    if expected_problems:
        assert outcome["problems"][0].startswith("receipt: charged")
