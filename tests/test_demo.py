import json
import threading
import urllib.request

import pytest

from rdkb_modem_exporter.cli import main
from rdkb_modem_exporter.demo import HISTORY_STEP, DemoModem, backfill
from rdkb_modem_exporter.storage import Storage

DAY = 86400


def test_generator_shape():
    m = DemoModem(1_700_000_000, 10)
    res = m.step(m.start + 10 * HISTORY_STEP)
    snap = res.snapshot
    assert len(snap.downstream) == 18 and len(snap.upstream) == 4
    assert sum(c.kind == "sc-qam" for c in snap.downstream) == 16
    assert sum(c.kind == "ofdm" for c in snap.downstream) == 2
    assert snap.info.wan_ipv4.startswith("203.0.113.")
    assert (snap.info.model, snap.info.firmware) == ("CGM4331COM", "Prod_24.2_PD")


def test_same_seed_same_data():
    a, b = DemoModem(1_700_000_000, 2, seed=3), DemoModem(1_700_000_000, 2, seed=3)
    ts = a.start + 5 * HISTORY_STEP
    assert a.step(ts).snapshot == b.step(ts).snapshot


def test_history_has_the_story(tmp_path):
    m = DemoModem(1_700_000_000, 7)
    st = Storage(tmp_path, retention_days=30)
    st.open()
    backfill(st, m)
    kinds = [e["kind"] for e in st.events(500)]
    for k in ("modem_reboot", "scrape_failing", "scrape_recovered", "counters_reset"):
        assert k in kinds, k
    now = m.end
    w = st.window_totals(now)
    assert w["24h"]["unerrored"] > 0
    # one short uncorrectable spike somewhere in the week
    totals = st._query("SELECT SUM(d_uncorrectable) FROM poll WHERE ts >= ?", (m.start,))[0][0]
    assert totals and totals > 100
    pr = st.polls(m.start, m.end)
    assert 0 in pr["ok"] and 1 in pr["ok"]
    st.close()


def test_demo_command_serves_ui(tmp_path):
    from rdkb_modem_exporter import demo

    ready, stop = threading.Event(), threading.Event()
    box = {}
    # port 0 is rejected by config (1-65535): pick a free one
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    t = threading.Thread(
        target=lambda: box.update(
            rc=demo.run_demo(
                {}, port=port, days=2, interval=3600, data_dir=str(tmp_path), ready=ready, stop=stop
            )
        )
    )
    t.start()
    assert ready.wait(60)
    try:
        base = f"http://127.0.0.1:{port}"
        cur = json.load(urllib.request.urlopen(base + "/api/v1/current", timeout=10))  # noqa: S310
        assert cur["summary"]["ds_total"] == 18 and cur["modem"]["model"] == "CGM4331COM"
        assert urllib.request.urlopen(base + "/metrics", timeout=10).status == 200  # noqa: S310
        ev = json.load(urllib.request.urlopen(base + "/api/v1/events?limit=50", timeout=10))  # noqa: S310
        assert any(e["kind"] == "modem_reboot" for e in ev["events"])
    finally:
        stop.set()
        t.join(30)
    assert box["rc"] == 0


def test_demo_subcommand_is_registered(capsys):
    with pytest.raises(SystemExit):
        main(["demo", "--help"], {})
    assert "synthetic" in capsys.readouterr().out


@pytest.mark.parametrize(
    "scenario", ["ok", "degraded", "outage", "first-poll", "router", "unknown", "ingress"]
)
def test_scenarios_are_known_and_step(scenario):
    from rdkb_modem_exporter.demo import DemoModem

    assert scenario in DemoModem.SCENARIOS
    m = DemoModem(1_000_000, 1, 7, scenario)
    res = m.step(1_000_000 + 86400, dt=30)
    assert res.ok and res.snapshot
    if scenario == "router":
        assert res.snapshot.info.bridge_mode is False
