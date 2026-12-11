"""Home Assistant add-on mode: options, Supervisor MQTT service, ingress listener, privileges."""

from __future__ import annotations

import base64
import http.client
import json
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

import pytest
from conftest import CANARY, MQTT_CANARY, make_cfg

from rdkb_modem_exporter import addon
from rdkb_modem_exporter.config import Config, ConfigError
from rdkb_modem_exporter.httpd import Context, Server
from rdkb_modem_exporter.metrics import build_registry
from rdkb_modem_exporter.state import State

TOKEN = "supervisor-token-canary"


# -- options ------------------------------------------------------------------------------
def write_options(tmp_path, **opts):
    p = tmp_path / "options.json"
    p.write_text(json.dumps(opts))
    return str(p)


def test_options_map_to_env():
    env = addon.options_to_env(
        {
            "modem_url": "http://10.0.0.1",
            "modem_username": "admin",
            "modem_password": CANARY,
            "poll_interval": 180,
            "extended_stats": False,
            "expose_wan_ip": True,
            "mqtt_entities": ["registration", "events"],
            "device_label": "My modem",
            "log_level": "DEBUG",
            "mqtt_host": "",  # empty = not set
            "mqtt_port": None,
        }
    )
    assert env == {
        "MODEM_URL": "http://10.0.0.1",
        "MODEM_USERNAME": "admin",
        "MODEM_PASSWORD": CANARY,
        "POLL_INTERVAL": "180",
        "EXTENDED_STATS": "false",
        "EXPOSE_WAN_IP": "true",
        "MQTT_ENTITIES": "registration,events",
        "MQTT_DEVICE_LABEL": "My modem",
        "LOG_LEVEL": "DEBUG",
    }


def test_prepare_options_and_defaults(tmp_path):
    path = write_options(
        tmp_path, modem_password=CANARY, poll_interval=300, mqtt_entities=["system"]
    )
    env, is_addon = addon.prepare({"SUPERVISOR_TOKEN": "", "ADDON_MODE": "true"}, path)
    assert is_addon
    cfg = Config.from_env(env)  # the normal validation applies
    assert cfg.poll_interval == 300 and cfg.mqtt_entities == ("system",)
    assert cfg.data_dir == "/data" and cfg.metrics_only and cfg.ingress_port == 8099
    assert cfg.listen_port == 8080
    assert CANARY not in repr(cfg)


def test_explicit_env_wins(tmp_path):
    path = write_options(tmp_path, modem_password=CANARY, poll_interval=300)
    env, _ = addon.prepare({"ADDON_MODE": "true", "POLL_INTERVAL": "90", "DATA_DIR": "/x"}, path)
    assert env["POLL_INTERVAL"] == "90" and env["DATA_DIR"] == "/x"


def test_invalid_options_hit_config_validation(tmp_path):
    path = write_options(tmp_path, modem_password=CANARY, mqtt_entities=["nonsense"])
    env, _ = addon.prepare({"ADDON_MODE": "true"}, path)
    with pytest.raises(ConfigError) as e:
        Config.from_env(env)
    assert "nonsense" in str(e.value) and CANARY not in str(e.value)


def test_detection(tmp_path):
    path = write_options(tmp_path, modem_password="x")
    assert addon.in_addon({"SUPERVISOR_TOKEN": "t"}, path)
    assert not addon.in_addon({}, path)  # no token
    assert not addon.in_addon({"SUPERVISOR_TOKEN": "t"}, str(tmp_path / "missing.json"))
    assert not addon.in_addon({"SUPERVISOR_TOKEN": "t", "ADDON_MODE": "false"}, path)
    assert addon.in_addon({"ADDON_MODE": "true"}, str(tmp_path / "missing.json"))
    env = {"MODEM_PASSWORD": "x"}
    assert addon.prepare(env, str(tmp_path / "missing.json")) == (env, False)


# -- Supervisor MQTT service ----------------------------------------------------------------
@pytest.fixture
def supervisor():
    state = {"status": 200, "body": None, "seen": []}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            state["seen"].append((self.path, self.headers.get("Authorization")))
            if (
                self.path != "/services/mqtt"
                or self.headers.get("Authorization") != f"Bearer {TOKEN}"
            ):
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps(state["body"]).encode()
            self.send_response(state["status"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield state
    srv.shutdown()
    srv.server_close()


def test_mqtt_from_supervisor(tmp_path, supervisor, caplog):
    supervisor["body"] = {
        "result": "ok",
        "data": {
            "addon": "core_mosquitto", "host": "core-mosquitto", "port": 1883, "ssl": False,
            "protocol": "3.1.1", "username": "addons", "password": MQTT_CANARY,
        },
    }  # fmt: skip
    path = write_options(tmp_path, modem_password=CANARY)
    environ = {"ADDON_MODE": "true", "SUPERVISOR_TOKEN": TOKEN, "SUPERVISOR_URL": supervisor["url"]}
    with caplog.at_level(logging.DEBUG):
        env, _ = addon.prepare(environ, path)
        addon.flush_notes()
    cfg = Config.from_env(env)
    assert (cfg.mqtt_host, cfg.mqtt_port, cfg.mqtt_username) == ("core-mosquitto", 1883, "addons")
    assert cfg.mqtt_password == MQTT_CANARY and not cfg.mqtt_tls and cfg.mqtt_enabled
    assert supervisor["seen"] == [("/services/mqtt", f"Bearer {TOKEN}")]
    assert "SUPERVISOR_TOKEN" not in env
    assert MQTT_CANARY not in caplog.text and TOKEN not in caplog.text and CANARY not in caplog.text
    assert "MQTT broker from the Supervisor" in caplog.text


def test_mqtt_ssl_and_no_broker(tmp_path, supervisor, caplog):
    supervisor["body"] = {"data": {"host": "b", "port": 8883, "ssl": True, "username": "u"}}
    environ = {"ADDON_MODE": "true", "SUPERVISOR_TOKEN": TOKEN, "SUPERVISOR_URL": supervisor["url"]}
    path = write_options(tmp_path, modem_password=CANARY)
    env, _ = addon.prepare(environ, path)
    assert env["MQTT_TLS"] == "true" and env["MQTT_PORT"] == "8883"
    # no broker add-on: the Supervisor answers an error
    supervisor["status"] = 400
    supervisor["body"] = {"result": "error", "message": "MQTT not available"}
    with caplog.at_level(logging.INFO):
        env, _ = addon.prepare(environ, path)
        addon.flush_notes()
    assert "MQTT_HOST" not in env and not Config.from_env(env).mqtt_enabled
    assert "running without Home Assistant MQTT" in caplog.text
    # the status code, the Supervisor's message and the next step are logged; no credentials
    assert "HTTP 400: MQTT not available" in caplog.text
    assert "EMQX and external brokers do not" in caplog.text
    assert "mqtt_host" in caplog.text and "mqtt_password" in caplog.text
    assert TOKEN not in caplog.text and CANARY not in caplog.text


def test_supervisor_error_message_is_bounded_and_optional(tmp_path, supervisor, caplog):
    environ = {"ADDON_MODE": "true", "SUPERVISOR_TOKEN": TOKEN, "SUPERVISOR_URL": supervisor["url"]}
    path = write_options(tmp_path, modem_password=CANARY)
    supervisor["status"] = 400
    supervisor["body"] = {"result": "error", "message": "x\ny" + "z" * 500}
    with caplog.at_level(logging.INFO):
        addon.prepare(environ, path)
        addon.flush_notes()
    line = next(r.message for r in caplog.records if "no MQTT service" in r.message)
    assert "\n" not in line and len(line) < 200 and "HTTP 400: xyzzz" in line
    caplog.clear()
    supervisor["body"] = ["not", "an", "object"]  # no usable message: status code only
    with caplog.at_level(logging.INFO):
        addon.prepare(environ, path)
        addon.flush_notes()
    assert "(HTTP 400)" in caplog.text


def test_mqtt_option_skips_supervisor(tmp_path, supervisor):
    path = write_options(tmp_path, modem_password=CANARY, mqtt_host="broker.example")
    environ = {"ADDON_MODE": "true", "SUPERVISOR_TOKEN": TOKEN, "SUPERVISOR_URL": supervisor["url"]}
    env, _ = addon.prepare(environ, path)
    assert env["MQTT_HOST"] == "broker.example" and supervisor["seen"] == []


def test_explicit_mqtt_variable_skips_supervisor(tmp_path, supervisor):
    path = write_options(tmp_path, modem_password=CANARY)
    environ = {
        "ADDON_MODE": "true",
        "SUPERVISOR_TOKEN": TOKEN,
        "SUPERVISOR_URL": supervisor["url"],
        "MQTT_HOST": "emqx.example",
    }
    env, _ = addon.prepare(environ, path)
    assert env["MQTT_HOST"] == "emqx.example" and supervisor["seen"] == []


def test_emqx_style_manual_options_map_to_config(tmp_path, supervisor):
    path = write_options(
        tmp_path,
        modem_password=CANARY,
        mqtt_host="a0d7b954-emqx",
        mqtt_port=8883,
        mqtt_username="modem",
        mqtt_password=MQTT_CANARY,
        mqtt_tls=True,
        mqtt_tls_insecure=True,
        mqtt_discovery_prefix="ha",
    )
    environ = {"ADDON_MODE": "true", "SUPERVISOR_TOKEN": TOKEN, "SUPERVISOR_URL": supervisor["url"]}
    env, _ = addon.prepare(environ, path)
    cfg = Config.from_env(env)
    assert supervisor["seen"] == []
    assert (cfg.mqtt_host, cfg.mqtt_port, cfg.mqtt_username) == ("a0d7b954-emqx", 8883, "modem")
    assert cfg.mqtt_password == MQTT_CANARY and cfg.mqtt_tls and cfg.mqtt_tls_insecure
    assert cfg.mqtt_discovery_prefix == "ha"
    # unset TLS options stay unset (the default applies; the Supervisor may still say ssl)
    assert "MQTT_TLS" not in addon.options_to_env({"mqtt_host": "h"})


def test_supervisor_unreachable_is_not_fatal(tmp_path):
    path = write_options(tmp_path, modem_password=CANARY)
    environ = {
        "ADDON_MODE": "true",
        "SUPERVISOR_TOKEN": TOKEN,
        "SUPERVISOR_URL": "http://127.0.0.1:1",
    }
    env, _ = addon.prepare(environ, path)
    assert "MQTT_HOST" not in env


# -- ingress listener -------------------------------------------------------------------------
def serve(mode, **env):
    cfg = make_cfg(None, WEB_USERNAME="u", WEB_PASSWORD="pw-canary", **env)
    state = State()
    ctx = Context(cfg, state, build_registry(state, cfg), None)
    srv = Server(("127.0.0.1", 0), ctx, mode)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def get(srv, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request("GET", path, headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


@pytest.fixture
def servers():
    made = []

    def make(mode, **env):
        s = serve(mode, **env)
        made.append(s)
        return s

    yield make
    for s in made:
        s.shutdown()
        s.server_close()


def test_basic_auth_skipped_only_on_ingress(servers):
    main = servers("main")
    ingress = servers("ingress", INGRESS_ALLOWED="127.0.0.1")
    assert get(main, "/")[0].status == 401
    assert get(main, "/api/v1/status")[0].status == 401
    r, body = get(ingress, "/")
    assert r.status == 200 and b"<html" in body.lower()
    assert get(ingress, "/api/v1/status")[0].status == 200
    # a wrong login on the main port still fails; the ingress path never asked for one
    bad = {"Authorization": "Basic " + base64.b64encode(b"u:wrong").decode()}
    assert get(main, "/", bad)[0].status == 401


def test_ingress_only_from_the_supervisor(servers):
    # default allow-list = 172.30.32.2: a request from 127.0.0.1 is refused, even with a login
    ingress = servers("ingress")
    good = {"Authorization": "Basic " + base64.b64encode(b"u:pw-canary").decode()}
    for path in ("/", "/api/v1/status", "/metrics", "/healthz"):
        assert get(ingress, path, good)[0].status == 403
    # a network entry works too
    net = servers("ingress", INGRESS_ALLOWED="172.30.32.2, 127.0.0.0/8")
    assert get(net, "/")[0].status == 200


def test_ingress_page_may_be_framed_by_ha_only(servers):
    ingress = servers("ingress", INGRESS_ALLOWED="127.0.0.1")
    csp = get(ingress, "/")[0].getheader("Content-Security-Policy")
    assert "frame-ancestors 'self'" in csp
    assert "frame-ancestors 'none'" in get(
        servers("main"),
        "/",
        {"Authorization": "Basic " + base64.b64encode(b"u:pw-canary").decode()},
    )[0].getheader("Content-Security-Policy")


def test_metrics_listener_serves_only_metrics_and_probes(servers):
    m = servers("metrics")
    assert get(m, "/metrics")[0].status == 200
    assert get(m, "/healthz")[0].status in (200, 503)
    for path in ("/", "/api/v1/current", "/static/app.js"):
        assert get(m, path)[0].status == 404


def test_config_ingress_settings():
    base = {"MODEM_PASSWORD": "x"}
    c = Config.from_env({**base, "INGRESS_PORT": "8099", "METRICS_ONLY": "true"})
    assert c.ingress_port == 8099 and c.metrics_only and c.ingress_allowed == ("172.30.32.2",)
    with pytest.raises(ConfigError):
        Config.from_env({**base, "INGRESS_PORT": "8080"})
    with pytest.raises(ConfigError):
        Config.from_env({**base, "INGRESS_ALLOWED": "not-an-ip"})


# -- the UI under a path prefix ------------------------------------------------------------------
def test_ui_uses_relative_urls_only():
    """Under ingress the page lives at /api/hassio_ingress/<token>/: a root-absolute URL in the
    HTML, JS or CSS would hit Home Assistant instead. (scripts/ui_check.py runs the real browser
    behind a prefix proxy.)"""
    root = resources.files("rdkb_modem_exporter") / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'(?:href|src|action)="([^"]+)"', html)
    assert refs
    for ref in refs:
        assert not ref.startswith("/"), ref  # relative, or https://... / # / data:
    ctx_static = Context.__dataclass_fields__["static"].default_factory()
    for ref in refs:
        if ref.startswith(("static/", "metrics")):
            assert "/" + ref.split("?")[0] in ctx_static or ref == "metrics", ref
    for name in ("app.js", "overview.js", "diagnosis.js", "addr.js", "icons.js"):
        js = (root / name).read_text(encoding="utf-8")
        code = "\n".join(re.sub(r"//.*$", "", ln) for ln in js.splitlines())
        bad = re.findall(r"""(?:fetch|get|href\s*=|src\s*=|open)\s*\(?\s*["'`]/[A-Za-z]""", code)
        assert not bad, (name, bad)
    assert "url(/" not in (root / "app.css").read_text(encoding="utf-8")


# -- privileges ---------------------------------------------------------------------------------
def test_drop_privileges_noop_when_not_root(monkeypatch):
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    assert addon.drop_privileges("/nonexistent") is False


def test_drop_privileges_chowns_data_then_drops(tmp_path, monkeypatch):
    (tmp_path / "modem.db").write_text("x")
    calls = []
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr(
        "os.lchown", lambda p, u, g: calls.append(("chown", p.split("/")[-1], u, g))
    )
    monkeypatch.setattr("os.setgroups", lambda g: calls.append(("groups", g)))
    monkeypatch.setattr("os.setgid", lambda g: calls.append(("gid", g)))
    monkeypatch.setattr("os.setuid", lambda u: calls.append(("uid", u)))
    assert addon.drop_privileges(str(tmp_path)) is True
    assert ("chown", "modem.db", 10001, 10001) in calls
    assert calls[-3:] == [("groups", []), ("gid", 10001), ("uid", 10001)]


def test_drop_privileges_without_capability_keeps_running(tmp_path, monkeypatch):
    monkeypatch.setattr("os.geteuid", lambda: 0)

    def deny(*a):
        raise PermissionError

    monkeypatch.setattr("os.lchown", deny)
    monkeypatch.setattr("os.setgroups", deny)
    assert addon.drop_privileges(str(tmp_path)) is False
