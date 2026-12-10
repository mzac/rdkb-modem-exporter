import base64
import http.client
import json
import threading
import time

import pytest
from conftest import CANARY, make_cfg

from rdkb_modem_exporter.auth import Authenticator
from rdkb_modem_exporter.config import Config, ConfigError
from rdkb_modem_exporter.httpd import Context, Server
from rdkb_modem_exporter.metrics import build_registry
from rdkb_modem_exporter.state import State

WEB_PW = "W3b-Pa55-Canary"


def basic(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def start(tmp_path, **env):
    cfg = make_cfg(tmp_path, LISTEN_ADDR="127.0.0.1", LISTEN_PORT=1, HISTORY_ENABLED="false", **env)
    state = State()
    state.set_poller_alive(True)
    state.beat()
    delays = []
    ctx = Context(cfg, state, build_registry(state, cfg), None, sleep=delays.append)
    srv = Server(("127.0.0.1", 0), ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, delays


def req(srv, path, headers=None, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request(method, path, headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


@pytest.fixture
def locked(tmp_path):
    srv, delays = start(tmp_path, WEB_USERNAME="viewer", WEB_PASSWORD=WEB_PW)
    yield srv, delays
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def open_srv(tmp_path):
    srv, _ = start(tmp_path)
    yield srv
    srv.shutdown()
    srv.server_close()


def test_open_by_default(open_srv):
    for path in ("/", "/api/v1/status", "/metrics", "/static/app.js"):
        r, _ = req(open_srv, path)
        assert r.status == 200, path
    assert open_srv.ctx.auth is None


def test_challenge_without_credentials(locked):
    srv, delays = locked
    for path in ("/", "/static/app.js", "/api/v1/status", "/api/v1/current", "/favicon.ico"):
        r, body = req(srv, path)
        assert r.status == 401, path
        assert r.getheader("WWW-Authenticate", "").startswith("Basic realm=")
        assert r.getheader("Cache-Control") == "no-store"
        assert b"rdkb_modem" not in body
    assert delays == []  # no credentials yet = the browser's first request: no penalty
    r, body = req(srv, "/api/v1/status")
    assert json.loads(body) == {"error": "authentication required"}


def test_right_credentials(locked):
    srv, _ = locked
    r, _ = req(srv, "/", basic("viewer", WEB_PW))
    assert r.status == 200
    r, body = req(srv, "/api/v1/status", basic("viewer", WEB_PW))
    assert r.status == 200
    d = json.loads(body)
    assert d["config"]["web_auth"] is True
    assert WEB_PW not in body.decode() and CANARY not in body.decode()
    r, _ = req(srv, "/", basic("viewer", WEB_PW), method="HEAD")
    assert r.status == 200


@pytest.mark.parametrize(
    "creds",
    [
        ("viewer", "wrong"),
        ("Viewer", WEB_PW),
        ("other", WEB_PW),
        ("", ""),
        ("viewer", WEB_PW + "x"),
    ],
)
def test_wrong_credentials_401_and_delay(locked, creds):
    srv, delays = locked
    r, _ = req(srv, "/api/v1/current", basic(*creds))
    assert r.status == 401
    assert len(delays) == 1 and 0 < delays[0] <= 3.0


def test_malformed_headers(locked):
    srv, _ = locked
    for h in (
        "Basic",
        "Basic !!!notbase64",
        "Bearer abc",
        "Basic " + base64.b64encode(b"nocolon").decode(),
    ):
        r, _ = req(srv, "/api/v1/status", {"Authorization": h})
        assert r.status == 401, h


def test_probes_stay_open(locked):
    srv, _ = locked
    for path in ("/healthz", "/readyz"):
        r, _ = req(srv, path)
        assert r.status in (200, 503) and r.status != 401


def test_metrics_open_unless_flagged(locked, tmp_path):
    srv, _ = locked
    r, body = req(srv, "/metrics")
    assert r.status == 200 and b"rdkb_modem_" in body
    srv2, _ = start(tmp_path, WEB_USERNAME="viewer", WEB_PASSWORD=WEB_PW, WEB_AUTH_METRICS="true")
    try:
        r, _ = req(srv2, "/metrics")
        assert r.status == 401
        r, body = req(srv2, "/metrics", basic("viewer", WEB_PW))
        assert r.status == 200 and b"rdkb_modem_" in body
        r, _ = req(srv2, "/healthz")
        assert r.status != 401
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_delay_grows_and_resets():
    now = [1000.0]
    a = Authenticator("u", "p", clock=lambda: now[0])
    seq = [a.failure_delay("1.2.3.4") for _ in range(6)]
    assert seq == sorted(seq) and seq[-1] == 3.0 and seq[0] < seq[-1]
    assert a.failure_delay("5.6.7.8") == seq[0]  # per client
    a.success("1.2.3.4")
    assert a.failure_delay("1.2.3.4") == seq[0]
    now[0] += 10_000  # a quiet client starts over
    assert a.failure_delay("1.2.3.4") == seq[0]


def test_tracking_is_bounded_and_evicts_the_oldest():
    now = [0.0]
    a = Authenticator("u", "p", clock=lambda: now[0])
    a.failure_delay("10.9.9.9")  # the oldest entry
    for i in range(5000):
        now[0] += 0.01
        a.failure_delay(f"10.0.{i // 250}.{i % 250}")
    assert len(a._fails) <= 1024 and "10.9.9.9" not in a._fails
    assert "10.0.19.249" in a._fails  # the newest are kept, nothing was cleared wholesale


def test_ipv6_clients_are_tracked_by_their_64():
    a = Authenticator("u", "p")
    for i in range(3):
        a.failure_delay(f"2001:db8:1:2::{i + 1}")
    a.failure_delay("2001:db8:1:3::1")
    assert len(a._fails) == 2 and a._fails["2001:db8:1:2::/64"][0] == 3


def test_lock_after_five_failures_and_it_ends_after_60_s():
    now = [1000.0]
    a = Authenticator("u", "p", clock=lambda: now[0])
    for _ in range(5):
        assert a.locked_for("1.2.3.4") == 0
        a.failure_delay("1.2.3.4")
    assert a.locked_for("1.2.3.4") == 60
    now[0] += 59
    assert 0 < a.locked_for("1.2.3.4") <= 1
    now[0] += 2
    assert a.locked_for("1.2.3.4") == 0
    assert a.failure_delay("1.2.3.4") == 0.5  # starts over


def test_sleeper_cap():
    a = Authenticator("u", "p")
    assert all(a.begin_sleep() for _ in range(16))
    assert not a.begin_sleep()
    a.end_sleep()
    assert a.begin_sleep()


def test_sixth_wrong_attempt_is_429_without_sleep_and_a_correct_one_stays_locked(locked):
    srv, delays = locked
    for _ in range(5):
        assert req(srv, "/api/v1/current", basic("viewer", "wrong"))[0].status == 401
    assert len(delays) == 5
    r, _ = req(srv, "/api/v1/current", basic("viewer", "wrong"))
    assert r.status == 429 and 1 <= int(r.getheader("Retry-After")) <= 60
    assert len(delays) == 5  # no sleep for the 429
    r, _ = req(srv, "/api/v1/current", basic("viewer", WEB_PW))  # right password, still locked
    assert r.status == 429
    r, _ = req(srv, "/healthz")  # probes are never locked
    assert r.status != 429
    r, _ = req(srv, "/")
    assert r.status == 429


def test_check_is_exact():
    a = Authenticator("u", "p@ss:word")
    assert a.check("u", "p@ss:word")
    assert not a.check("u", "p@ss") and not a.check("U", "p@ss:word")
    assert Authenticator.parse("basic " + base64.b64encode(b"u:p@ss:word").decode()) == (
        "u",
        "p@ss:word",
    )


# --- configuration --------------------------------------------------------------------
def cfg_env(**kw):
    return {"MODEM_PASSWORD": "pw", **kw}


def test_config_off_by_default():
    c = Config.from_env(cfg_env())
    assert not c.web_auth_enabled and c.web_username == "" and not c.web_auth_metrics
    assert c.public_dict()["web_auth"] is False


def test_config_on_and_masked():
    c = Config.from_env(cfg_env(WEB_USERNAME="viewer", WEB_PASSWORD=WEB_PW))
    assert c.web_auth_enabled
    assert WEB_PW not in repr(c) and WEB_PW not in str(c)
    assert c.redacted()["web_password"] == "***"
    pub = json.dumps(c.public_dict())
    assert WEB_PW not in pub and "viewer" not in pub


def test_config_password_file(tmp_path):
    f = tmp_path / "pw"
    f.write_text(WEB_PW + "\n")
    c = Config.from_env(cfg_env(WEB_USERNAME="viewer", WEB_PASSWORD_FILE=str(f)))
    assert c.web_password == WEB_PW


@pytest.mark.parametrize(
    "env,needle",
    [
        ({"WEB_USERNAME": "viewer"}, "WEB_USERNAME is set but WEB_PASSWORD"),
        ({"WEB_PASSWORD": WEB_PW}, "WEB_USERNAME is not"),
        ({"WEB_USERNAME": "a:b", "WEB_PASSWORD": "x"}, "must not contain ':'"),
        ({"WEB_AUTH_METRICS": "true"}, "WEB_AUTH_METRICS=true needs"),
        ({"WEB_USERNAME": "u", "WEB_PASSWORD": "x", "WEB_PASSWORD_FILE": "/nope"}, "both set"),
        ({"WEB_USERNAME": "u", "WEB_PASSWORD_FILE": "/nonexistent/pw"}, "WEB_PASSWORD_FILE"),
    ],
)
def test_config_errors(env, needle):
    with pytest.raises(ConfigError) as e:
        Config.from_env(cfg_env(**env))
    text = " | ".join(e.value.errors)
    assert needle in text
    assert WEB_PW not in text


def test_config_error_exits_2_at_start(capsys):
    from rdkb_modem_exporter.cli import main

    assert main(["serve"], cfg_env(WEB_USERNAME="viewer")) == 2
    assert "WEB_PASSWORD" in capsys.readouterr().err


def test_password_never_in_logs(tmp_path, caplog):
    srv, _ = start(tmp_path, WEB_USERNAME="viewer", WEB_PASSWORD=WEB_PW)
    try:
        with caplog.at_level("DEBUG"):
            req(srv, "/api/v1/status", basic("viewer", "guess-" + WEB_PW))
        assert WEB_PW not in caplog.text and "viewer" not in caplog.text
        assert "web login failed" in caplog.text
    finally:
        srv.shutdown()
        srv.server_close()


def test_real_sleep_is_used_by_default(tmp_path):
    cfg = make_cfg(tmp_path, WEB_USERNAME="u", WEB_PASSWORD="p")
    ctx = Context(cfg, State(), build_registry(State(), cfg), None)
    assert ctx.sleep is time.sleep
