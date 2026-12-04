"""Does a normal charge work from start to finish?"""
from ev_client import EvChargerClient

from helpers import run_collector


def test_normal_charge_passes_all_checks(start_charger):
    url = start_charger()
    EvChargerClient(url).start("ABB", budget=20, battery_percent=20)

    result = run_collector(url)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "checks         all passed" in result.stdout
    assert "session ended" in result.stdout
