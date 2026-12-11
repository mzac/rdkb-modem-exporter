import dataclasses
import json
import logging
import time
import urllib.request

import pytest
from conftest import CANARY, MQTT_CANARY, make_cfg
from fake_modem import FakeModem

from rdkb_modem_exporter.app import App


@pytest.fixture
def modem():
    m = FakeModem(CANARY).start()
    yield m
    m.stop()


def make_app(tmp_path, modem, run_poller=False, **env):
    cfg = make_cfg(
        tmp_path, MODEM_URL=modem.url, LISTEN_ADDR="127.0.0.1", MQTT_PASSWORD=MQTT_CANARY, **env
    )
    cfg = dataclasses.replace(cfg, listen_port=0)
    app = App(cfg, run_poller=run_poller)
    app.start()
    return app


def fetch(app, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{app.port}{path}", timeout=10) as r:  # noqa: S310
        return r.read().decode()


def test_end_to_end(tmp_path, modem, caplog):
    caplog.set_level(logging.DEBUG)
    app = make_app(tmp_path, modem, EXTENDED_STATS="false")  # the stats-only request pattern
    try:
        r = app.poller.poll_once()
        assert r.ok and r.logged_in
        assert modem.posts == 1 and modem.gets == 1
        cur = json.loads(fetch(app, "/api/v1/current"))
        assert cur["summary"]["ds_total"] == 33 and cur["stale"] is False
        metrics = fetch(app, "/metrics")
        assert "rdkb_modem_up 1.0" in metrics
        assert 'rdkb_modem_logins_total{result="success"} 1.0' in metrics
        row = app.storage._query("SELECT ok, ds_total, us_total FROM poll")
        assert row == [(1, 33, 4)]
        hist = json.loads(fetch(app, "/api/v1/history?metric=ds_snr&range=3600"))
        assert len(hist["series"]) == 33

        # session reuse: no second login
        app.poller.poll_once()
        assert modem.posts == 1 and modem.gets == 2
        # the modem forgets the session inside MODEM_LOGIN_MIN_INTERVAL: no new login
        modem.expire_session()
        r = app.poller.poll_once()
        assert not r.ok and r.reason == "session_expired"
        assert modem.posts == 1 and modem.gets == 3
        # once the interval has passed: exactly one re-login
        app.client.last_login_attempt -= 3600
        assert app.poller.poll_once().ok
        assert modem.posts == 2 and modem.gets == 4  # session was dropped: login, then GET

        # wrong password from now on: login_rejected, then NO requests while backing off
        modem.reject = True
        modem.expire_session()
        app.client.last_login_attempt -= 3600
        r = app.poller.poll_once()
        assert not r.ok and r.reason == "login_rejected"
        posts = modem.posts
        status = json.loads(fetch(app, "/api/v1/status"))["poller"]
        assert (
            status["last_reason"] == "login_rejected"
            and status["backoff_until"] > time.time() + 250
        )
        for _ in range(3):
            app.poller.step()
        assert modem.posts == posts
        text = fetch(app, "/metrics")
        assert 'rdkb_modem_scrape_errors_total{reason="login_rejected"} 1.0' in text
        assert 'rdkb_modem_logins_total{result="rejected"} 1.0' in text
        # stale-but-served: last good values are still there
        assert "rdkb_modem_downstream_snr_db" in text

        # the canaries are in no log record, API answer or metrics output
        outputs = [text, fetch(app, "/api/v1/status"), fetch(app, "/api/v1/current"), caplog.text]
        for out in outputs:
            assert CANARY not in out and MQTT_CANARY not in out
    finally:
        t0 = time.time()
        modem.reject = False
        app.stop()
        assert time.time() - t0 < 15


def test_threaded_loop_polls_and_stops_with_logout(tmp_path, modem):
    app = make_app(tmp_path, modem, run_poller=True)
    try:
        deadline = time.time() + 20
        while time.time() < deadline and app.state.view().scrapes["success"] < 1:
            time.sleep(0.1)
        assert app.state.view().scrapes["success"] == 1
        assert json.loads(fetch(app, "/api/v1/status"))["poller"]["up"] is True
        assert fetch(app, "/healthz").strip() == "ok"
    finally:
        t0 = time.time()
        app.stop()
        assert time.time() - t0 < 15
    assert modem.logouts == 1  # the session is freed on shutdown


def test_per_poll_mode_logs_out_every_poll(tmp_path, modem):
    app = make_app(tmp_path, modem, MODEM_SESSION_MODE="per_poll")
    try:
        app.poller.poll_once()
        app.poller.poll_once()
        assert modem.posts == 2 and modem.logouts == 2
    finally:
        app.stop()


def test_stalled_modem_times_out_as_failed_scrape(tmp_path, modem):
    app = make_app(tmp_path, modem, MODEM_TIMEOUT="5")
    try:
        modem.stall = 6.5
        r = app.poller.poll_once()
        assert not r.ok and r.reason == "timeout"
        assert app.state.view().scrape_errors["timeout"] == 1
        assert app.poller.next_poll - r.ts == pytest.approx(240, abs=1)  # 2x backoff
        modem.stall = 0
        text = fetch(app, "/metrics")
        assert 'rdkb_modem_request_timeouts_total{page="login"} 1.0' in text
    finally:
        modem.stall = 0
        app.stop()


def test_port_in_use_raises(tmp_path, modem):
    app = make_app(tmp_path, modem)
    try:
        cfg2 = dataclasses.replace(app.cfg, listen_port=app.port)
        other = App(cfg2, run_poller=False)
        with pytest.raises(OSError):
            other.start()
    finally:
        app.stop()


def test_history_off_has_no_storage(tmp_path, modem):
    app = make_app(tmp_path, modem, HISTORY_ENABLED="false")
    try:
        assert app.storage is None
        app.poller.poll_once()
        assert not (tmp_path / "modem.db").exists()
        assert json.loads(fetch(app, "/api/v1/current"))["summary"]["errors"] is None
    finally:
        app.stop()
