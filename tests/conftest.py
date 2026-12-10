from __future__ import annotations

import socket
from pathlib import Path

import pytest
from synthetic import render_page

from rdkb_modem_exporter.config import Config

FIXTURES = Path(__file__).parent / "fixtures"
CANARY = "S3cr3t-Pa55-Canary"
MQTT_CANARY = "MqttS3cr3t-Canary"


@pytest.fixture(autouse=True)
def _no_outside_network(monkeypatch):
    """Any real socket connect outside 127.0.0.1 fails the test."""
    real = socket.socket.connect

    def guard(self, address, *a, **kw):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"network access to {address!r} in a test")
        return real(self, address, *a, **kw)

    monkeypatch.setattr(socket.socket, "connect", guard)


def make_cfg(tmp_path=None, **env) -> Config:
    base = {
        "MODEM_PASSWORD": CANARY,
        "MODEM_REQUEST_GAP": "0",
        "POLL_JITTER": "0",
    }
    if tmp_path is not None:
        base["DATA_DIR"] = str(tmp_path)
    base.update({k: str(v) for k, v in env.items()})
    return Config.from_env(base)


@pytest.fixture
def cfg(tmp_path):
    return make_cfg(tmp_path)


@pytest.fixture(scope="session")
def login_html() -> str:
    return (FIXTURES / "login_page.html").read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def stats_html() -> str:
    return (FIXTURES / "synthetic_network_setup.html").read_text(encoding="utf-8")


@pytest.fixture
def variant():
    return render_page
