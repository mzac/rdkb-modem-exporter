import gzip
import http.client
import json
import threading
import time

import pytest
from conftest import CANARY, make_cfg

from rdkb_modem_exporter import api
from rdkb_modem_exporter.httpd import Context, Server
from rdkb_modem_exporter.metrics import build_registry
from rdkb_modem_exporter.models import ModemInfo, PollResult, Snapshot
from rdkb_modem_exporter.parser import parse_network_setup
from rdkb_modem_exporter.state import State
from rdkb_modem_exporter.storage import Storage


@pytest.fixture
def served(stats_html, tmp_path):
    cfg = make_cfg(tmp_path, LISTEN_ADDR="127.0.0.1", LISTEN_PORT=1)
    state = State()
    state.set_poller_alive(True)
    state.beat()
    st = Storage(tmp_path, poll_interval=cfg.poll_interval)
    st.open()
    res = parse_network_setup(stats_html)
    now = time.time()
    for i in (2, 1, 0):
        ts = now - i * 120
        snap = Snapshot(ts, res.info, res.downstream, res.upstream, res.warnings)
        r = PollResult(ts, True, snapshot=snap, duration_s=2.0)
        st.record(r)
        state.update(r)
    ctx = Context(cfg, state, build_registry(state, cfg), st)
    srv = Server(("127.0.0.1", 0), ctx)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv, ctx
    srv.shutdown()
    srv.server_close()
    st.close()


def req(srv, method, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request(method, path, headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


def get_json(srv, path):
    r, body = req(srv, "GET", path)
    return r.status, json.loads(body)


def test_status(served):
    srv, _ = served
    s, d = get_json(srv, "/api/v1/status")
    assert s == 200 and d["version"] == "2.1.0"
    assert set(d) >= {"version", "now", "started", "config", "poller", "mqtt", "db"}
    assert d["poller"]["up"] is True and d["poller"]["scrapes"]["success"] == 3
    for k in ("backoff_seconds", "circuit_open", "consecutive_failures", "requests"):
        assert k in d["poller"]
    assert CANARY not in json.dumps(d)


def test_current(served):
    srv, _ = served
    s, d = get_json(srv, "/api/v1/current")
    assert s == 200 and d["stale"] is False and d["age_s"] < 10
    assert d["summary"]["ds_locked"] == 32 and d["summary"]["errors"]["1h"]["band"] in (
        "good",
        "marginal",
        "bad",
        "na",
    )
    ch = d["downstream"][0]
    for k in ("channel_id", "snr_band", "power_band", "d1h", "d24h", "frequency_hz"):
        assert k in ch
    assert d["modem"]["wan_ipv4"] == "203.0.113.7"
    assert d["summary"]["worst_band"] in ("good", "marginal", "bad")


def test_current_before_first_poll(tmp_path):
    cfg = make_cfg(tmp_path, HISTORY_ENABLED="false")
    state = State()
    srv = Server(("127.0.0.1", 0), Context(cfg, state, build_registry(state, cfg), None))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s, d = get_json(srv, "/api/v1/current")
        assert s == 200 and d["ts"] is None and d["stale"] is True and d["downstream"] == []
        assert get_json(srv, "/api/v1/history?metric=ds_snr")[0] == 404
        assert get_json(srv, "/api/v1/events")[0] == 404
        assert get_json(srv, "/api/v1/status")[1]["db"] is None
    finally:
        srv.shutdown()
        srv.server_close()


def test_history(served):
    srv, _ = served
    s, d = get_json(srv, "/api/v1/history?metric=ds_snr&range=3600")
    assert s == 200 and d["metric"] == "ds_snr" and len(d["series"]) == 33
    assert all(len(x["values"]) == len(d["t"]) for x in d["series"])
    for m in ("ds_power", "us_power", "errors_rate", "locked", "summary_snr", "ds_corrected_rate"):
        assert get_json(srv, f"/api/v1/history?metric={m}&range=3600")[0] == 200


@pytest.mark.parametrize(
    "q",
    [
        "metric=nope",
        "",
        "metric=ds_snr&range=abc",
        "metric=ds_snr&range=10",
        "metric=ds_snr&range=99999999999",
        "metric=ds_snr&end=-5",
    ],
)
def test_history_bad_params(served, q):
    srv, _ = served
    s, d = get_json(srv, "/api/v1/history?" + q)
    assert s == 400 and "error" in d


def test_polls_events_thresholds(served):
    srv, _ = served
    s, d = get_json(srv, "/api/v1/polls?range=3600")
    assert s == 200 and set(d) >= {"t", "ok", "duration_s", "reason"}
    s, d = get_json(srv, "/api/v1/events?limit=5")
    assert s == 200 and isinstance(d["events"], list)
    assert get_json(srv, "/api/v1/events?limit=0")[0] == 400
    assert get_json(srv, "/api/v1/events?limit=501")[0] == 400
    s, d = get_json(srv, "/api/v1/thresholds")
    assert (
        s == 200
        and d["rows"]
        and set(d["bands"]) >= {"ds_power", "ds_snr_qam", "ds_snr_ofdm", "us_power", "error_ratio"}
    )


def test_metrics_endpoint(served):
    srv, _ = served
    r, body = req(srv, "GET", "/metrics")
    assert r.status == 200 and r.getheader("Content-Type").startswith("text/plain")
    assert b"rdkb_modem_up" in body and b"203.0.113.7" not in body


def test_unknown_404_and_post_405(served):
    srv, _ = served
    assert req(srv, "GET", "/nope")[0].status == 404
    r, body = req(srv, "GET", "/api/v1/nope")
    assert r.status == 404 and json.loads(body)["error"]
    assert req(srv, "POST", "/api/v1/current")[0].status == 405
    assert req(srv, "DELETE", "/")[0].status == 405
    assert req(srv, "HEAD", "/api/v1/status")[1] == b""


@pytest.mark.parametrize(
    "path",
    ["/static/../../etc/passwd", "/static/%2e%2e/%2e%2e/etc/passwd", "/static/..%2f..%2fetc/passwd",
     "/static/vendor/../app.py", "/static//etc/passwd", "/static/nope.js", "/%2e%2e/etc/passwd"],
)  # fmt: skip
def test_static_traversal_404(served, path):
    srv, _ = served
    r, body = req(srv, "GET", path)
    assert r.status == 404 and b"root:" not in body


def test_static_files_and_headers(served):
    srv, _ = served
    r, body = req(srv, "GET", "/")
    assert r.status == 200 and b"<title>" in body
    assert "default-src 'self'" in r.getheader("Content-Security-Policy")
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    assert r.getheader("Referrer-Policy") == "no-referrer"
    assert r.getheader("Cache-Control") == "no-store"
    csp = r.getheader("Content-Security-Policy")
    assert all(d in csp for d in ("base-uri 'none'", "form-action 'none'", "object-src 'none'"))
    from rdkb_modem_exporter import __version__

    assert f'src="static/app.js?v={__version__}"'.encode() in body  # cache-busted assets
    assert f'href="static/app.css?v={__version__}"'.encode() in body
    r, _ = req(srv, "GET", f"/static/app.js?v={__version__}")
    assert r.status == 200
    r, body = req(srv, "GET", "/static/vendor/uPlot.iife.min.js")
    assert r.status == 200 and "max-age=604800" in r.getheader("Cache-Control")
    r, _ = req(srv, "GET", "/static/app.js")
    assert r.status == 200 and "max-age=3600" in r.getheader("Cache-Control")
    assert req(srv, "GET", "/favicon.ico")[0].status == 200
    assert req(srv, "GET", "/static/vendor/LICENSE.uPlot")[0].status == 404


def test_gzip(served):
    srv, _ = served
    r, body = req(srv, "GET", "/api/v1/current", {"Accept-Encoding": "gzip"})
    assert r.getheader("Content-Encoding") == "gzip"
    assert json.loads(gzip.decompress(body))["ts"]
    r, body = req(srv, "GET", "/api/v1/current")
    assert r.getheader("Content-Encoding") is None


def test_healthz_independent_of_modem(served):
    srv, ctx = served
    ctx.state.update(PollResult(time.time(), False, "unreachable", "x", 1.0))
    ctx.state.beat()
    assert req(srv, "GET", "/healthz")[0].status == 200  # a dead modem never fails liveness
    assert req(srv, "GET", "/readyz")[0].status == 200


def test_healthz_fails_on_dead_or_stale_poller(served):
    srv, ctx = served
    ctx.state.set_poller_alive(False)
    assert req(srv, "GET", "/healthz")[0].status == 503
    ctx.state.set_poller_alive(True)
    ctx.state.beat()
    assert req(srv, "GET", "/healthz")[0].status == 200
    ctx.clock = lambda: time.time() + 200  # heartbeat now 200 s old
    assert req(srv, "GET", "/healthz")[0].status == 503
    assert req(srv, "GET", "/readyz")[0].status == 503


def test_index_has_no_inline_script_or_style():
    from pathlib import Path

    import rdkb_modem_exporter

    root = Path(rdkb_modem_exporter.__file__).parent / "static"
    html = (root / "index.html").read_text()
    import re

    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S):
        assert "src=" in m.group(1) and not m.group(2).strip()
    assert "<style" not in html and not re.search(r"\sstyle\s*=", html)
    assert not re.search(r'(?:src|href)="(?:/|https?:)', html)  # relative URLs only
    assert "innerHTML" not in (root / "app.js").read_text()


def test_handler_exception_returns_500(served, monkeypatch):
    srv, ctx = served
    monkeypatch.setattr(api, "build_status", lambda *a, **k: 1 / 0)
    r, body = req(srv, "GET", "/api/v1/status")
    assert r.status == 500 and json.loads(body) == {"error": "internal error"}


def test_build_current_stale_flag():

    snap = Snapshot(100.0, ModemInfo())
    assert api.build_current(snap, 1000.0, 360)["stale"] is True
    assert api.build_current(snap, 200.0, 360)["stale"] is False
    assert api.build_current(None, 1.0, 1)["ts"] is None


def test_heartbeat_max_age_follows_the_request_timeouts(tmp_path):
    from rdkb_modem_exporter.httpd import heartbeat_max_age

    assert heartbeat_max_age(make_cfg(tmp_path)) == 120  # defaults: 5 + 30 + 60 < 120
    assert heartbeat_max_age(make_cfg(tmp_path, MODEM_TIMEOUT=120)) == 185


def test_every_modem_request_beats_the_heartbeat(tmp_path):
    from rdkb_modem_exporter.app import App

    now = [1000.0]
    app = App(make_cfg(tmp_path, HISTORY_ENABLED="false"), clock=lambda: now[0], run_poller=False)
    now[0] = 1500.0
    app.client.observer("stats", 25.0, False)
    v = app.state.view()
    assert v.heartbeat == 1500.0 and v.requests["stats"]["count"] == 1


def test_diagnosis_endpoint(served):
    srv, _ = served
    status, doc = get_json(srv, "/api/v1/diagnosis")
    assert status == 200
    assert doc["status"] in ("ok", "info", "warn", "crit") and isinstance(doc["findings"], list)
    assert doc["history"] is True and "Possible causes" in doc["note"]
    r, _ = req(srv, "HEAD", "/api/v1/diagnosis")
    assert r.status == 200


def test_current_network_document(served):
    srv, ctx = served
    st, doc = get_json(srv, "/api/v1/current")
    net = doc["modem"]["network"]
    assert doc["modem"]["wan_ipv4"] == net["wan"]["ipv4"]  # kept for compatibility
    assert net["addresses_shown"] is True and set(net) >= {"mode", "wan", "cm", "mta", "lan"}
    assert "lan" not in doc["extended"].get("connection_status", {})


def test_current_network_hidden_when_not_exposed(served):
    srv, ctx = served
    ctx.cfg.__dict__["expose_wan_ip"] = False  # frozen dataclass: the handler reads cfg live
    st, doc = get_json(srv, "/api/v1/current")
    net = doc["modem"]["network"]
    assert net is None or (net["addresses_shown"] is False and net["wan"]["ipv4"] is None)
    assert doc["modem"]["wan_ipv4"] is None
