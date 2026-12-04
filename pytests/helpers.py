"""Run the command-line telemetry tool the way a person would."""
import subprocess
import sys
from pathlib import Path

COLLECTOR = Path(__file__).resolve().parents[1] / "clients" / "ev_telemetry.py"


def run_collector(url):
    return subprocess.run(
        [sys.executable, str(COLLECTOR), "ABB", "--url", url,
         "--advance", "120", "--interval", "0", "--max-samples", "15"],
        capture_output=True,
        text=True,
        timeout=20,
    )
