"""Fields read from the page that is fetched anyway (2.1): registration, primary channel, lease..."""

from pathlib import Path

import pytest

from rdkb_modem_exporter.metrics import build_registry, render
from rdkb_modem_exporter.models import ModemInfo, PollResult, Snapshot
from rdkb_modem_exporter.parser import lease_to_seconds, parse_network_setup
from rdkb_modem_exporter.state import State

REAL = Path(__file__).parent / "fixtures" / "real" / "prod_24.2_PD.html"


def test_real_page_registration_primary_bridge_time():
    info = parse_network_setup(REAL.read_text(encoding="utf-8")).info
    assert info.registration is not None and len(info.registration) == 7
    assert all(s.complete for s in info.registration)
    assert [s.key for s in info.registration][:2] == ["hardware", "downstream"]
    assert info.primary_downstream is not None
    assert info.bridge_mode is True
    assert info.local_time is not None and info.local_time > 1.7e9


def _page(extra="", steps=True, banner=True):
    rows = ""
    if steps:
        for lab in ("Initialize Hardware", "Acquire Downstream Channel", "Upstream Ranging",
                    "DHCP Bound", "Set Time-of-Day", "Configuration File Download", "Registration"):  # fmt: skip
            rows += f'<div class="form-row"><span class="readonlyLabel">{lab}:</span><span class="value">Complete</span></div>'
    rows += extra
    ban = (
        '<p id="bridmess" class="bridmar">The Device is currently in Bridge Mode.</p>'
        if banner
        else ""
    )
    tab = (
        "<table><tr><th>Channel ID</th><td>1</td></tr><tr><th>Lock Status</th><td>Locked</td></tr>"
        "<tr><th>Frequency</th><td>600 MHz</td></tr><tr><th>SNR</th><td>38 dB</td></tr>"
        "<tr><th>Power Level</th><td>1 dBmV</td></tr><tr><th>Modulation</th><td>256 QAM</td></tr></table>"
    )
    return (
        f"<html><body><div id='content'>{ban}{rows}<span>Downstream</span>{tab}</div></body></html>"
    )


def test_missing_steps_mean_unknown_not_unregistered():
    info = parse_network_setup(_page(steps=False)).info
    assert info.registration is None


def test_one_incomplete_step():
    html = _page().replace(">Complete<", ">In Progress<", 3)
    reg = parse_network_setup(html).info.registration
    assert [s.complete for s in reg].count(False) == 3 and reg[0].state == "In Progress"


@pytest.mark.parametrize(
    "text,secs",
    [("2d:4h:5m", 2 * 86400 + 4 * 3600 + 300), ("0d:0h:30m", 1800), ("", None), ("n/a", None),
     ("12 days 3h: 4m", 12 * 86400 + 3 * 3600 + 240)],
)  # fmt: skip
def test_lease(text, secs):
    assert lease_to_seconds(text) == secs


def test_bridge_banner_true_false_unknown():
    assert parse_network_setup(_page()).info.bridge_mode is True
    assert parse_network_setup(_page(banner=False)).info.bridge_mode is False


def test_primary_channel_and_lease_rows():
    extra = (
        '<div class="form-row"><span class="readonlyLabel">DHCP Lease Expire Time (IPv4):</span>'
        '<span class="value">1d:2h:3m</span></div>'
        "<p>*Channel ID 7 is the Primary channel</p>"
    )
    info = parse_network_setup(_page(extra)).info
    assert info.primary_downstream == 7 and info.dhcp_lease_remaining_s == 86400 + 7200 + 180


def snap(ts, up):
    return Snapshot(ts, ModemInfo("Active", True, "x", up), (), ())


def test_boot_time_does_not_wobble_and_moves_on_reboot():
    st = State()
    boots = []
    for i, jitter in enumerate((0, 4, -6, 3, 30, -25)):  # fetch-latency jitter well under 120 s
        t = 10_000 + i * 120
        st.update(PollResult(t, True, snapshot=snap(t, 5000 + i * 120 + jitter), duration_s=1))
        boots.append(st.view().snapshot.info.boot_ts)
    assert len(set(boots)) == 1 and st.view().reboots == 0
    t = 10_000 + 6 * 120
    st.update(PollResult(t, True, snapshot=snap(t, 40), duration_s=1))
    assert st.view().snapshot.info.boot_ts == t - 40 and st.view().reboots == 1
    st.update(PollResult(t + 120, True, snapshot=snap(t + 120, 160), duration_s=1))
    assert st.view().snapshot.info.boot_ts == t - 40 and st.view().reboots == 1


def test_new_metrics(tmp_path):
    from conftest import make_cfg

    cfg = make_cfg(tmp_path)
    st = State()
    info = parse_network_setup(REAL.read_text(encoding="utf-8")).info
    s = Snapshot(1_000_000, info, (), ())
    st.update(PollResult(1_000_000, True, snapshot=s, duration_s=1))
    st.add_events([("modem_reboot", "crit")])
    text = render(build_registry(st, cfg, lambda: 1_000_010)).decode()
    for needle in (
        "rdkb_modem_cm_registered 1.0",
        'rdkb_modem_cm_init_step_complete{step="registration"} 1.0',
        "rdkb_modem_bridge_mode 1.0",
        "rdkb_modem_boot_timestamp_seconds",
        "rdkb_modem_primary_downstream_channel",
        'rdkb_modem_events_total{kind="modem_reboot",severity="crit"} 1.0',
        "rdkb_modem_reboots_total 0.0",
    ):
        assert needle in text, needle


def test_metrics_scrape_time_is_noted():
    st = State(lambda: 123.0)
    assert st.view().metrics_last_scrape is None
    st.note_metrics_scrape()
    assert st.view().metrics_last_scrape == 123.0
