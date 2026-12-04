"""What happens when the charger server cannot be reached, or has no session?"""
import socket

from helpers import run_collector


def test_no_server_returns_1():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))  # reserve a port that nothing is listening on
        result = run_collector(f"http://127.0.0.1:{s.getsockname()[1]}")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "cannot reach" in result.stderr
