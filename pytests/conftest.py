"""Shared setup. pytest loads this file automatically."""
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

CLIENTS = Path(__file__).resolve().parents[1] / "clients"
sys.path.insert(0, str(CLIENTS))  # lets the tests import the code in clients/

import fake_charger  # noqa: E402


@pytest.fixture
def start_charger():
    """Start a fake charger with a chosen fault and return its address."""
    servers = []

    def start(fault="none"):
        handler = fake_charger.make_handler(fake_charger.State(fault))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)  # 0 = any free port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}"

    yield start  # the test runs here

    for server in servers:  # cleanup, even if the test failed
        server.shutdown()
        server.server_close()
