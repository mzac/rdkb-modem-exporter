import pytest
from conftest import CANARY, make_cfg
from prometheus_client.parser import text_string_to_metric_families

from rdkb_modem_exporter.metrics import build_registry, render
from rdkb_modem_exporter.models import PollResult, Snapshot
from rdkb_modem_exporter.parser import parse_network_setup
from rdkb_modem_exporter.state import State

NOW = 1_800_000_000.0

# name (without _total for counters) -> (type, label names)
ALWAYS = {
    "rdkb_modem_reboots": ("counter", set()),
    "rdkb_modem_events": ("counter", set()),
    "rdkb_modem_exporter_build_info": ("gauge", {"version"}),
    "rdkb_modem_up": ("gauge", set()),
    "rdkb_modem_last_scrape_timestamp_seconds": ("gauge", set()),
    "rdkb_modem_last_scrape_success_timestamp_seconds": ("gauge", set()),
    "rdkb_modem_scrape_duration_seconds": ("gauge", set()),
    "rdkb_modem_scrapes": ("counter", {"result"}),
    "rdkb_modem_scrape_errors": ("counter", {"reason"}),
    "rdkb_modem_logins": ("counter", {"result"}),
    "rdkb_modem_consecutive_failures": ("gauge", set()),
    "rdkb_modem_backoff_seconds": ("gauge", set()),
    "rdkb_modem_circuit_open": ("gauge", set()),
    "rdkb_modem_request_duration_seconds": ("histogram", {"page"}),
    "rdkb_modem_request_timeouts": ("counter", {"page"}),
    "rdkb_modem_parse_warnings": ("gauge", set()),
    "rdkb_modem_poll_interval_seconds": ("gauge", set()),
    "rdkb_modem_mqtt_enabled": ("gauge", set()),
    "rdkb_modem_db_size_bytes": ("gauge", set()),
    "rdkb_modem_db_write_errors": ("counter", set()),
}
STALE_GATED = {
    "rdkb_modem_boot_timestamp_seconds": ("gauge", set()),
    "rdkb_modem_bridge_mode": ("gauge", set()),
    "rdkb_modem_info": (
        "gauge",
        {"vendor", "model", "product_type", "firmware", "hardware_version"},
    ),
    "rdkb_modem_internet_up": ("gauge", set()),
    "rdkb_modem_uptime_seconds": ("gauge", set()),
    "rdkb_modem_downstream_channels": ("gauge", set()),
    "rdkb_modem_downstream_channels_locked": ("gauge", set()),
    "rdkb_modem_upstream_channels": ("gauge", set()),
    "rdkb_modem_upstream_channels_locked": ("gauge", set()),
    "rdkb_modem_downstream_channel_info": ("gauge", {"channel", "modulation", "type"}),
    "rdkb_modem_downstream_locked": ("gauge", {"channel"}),
    "rdkb_modem_downstream_frequency_hertz": ("gauge", {"channel"}),
    "rdkb_modem_downstream_snr_db": ("gauge", {"channel"}),
    "rdkb_modem_downstream_power_dbmv": ("gauge", {"channel"}),
    "rdkb_modem_downstream_codewords": ("counter", {"channel", "state"}),
    "rdkb_modem_upstream_channel_info": (
        "gauge",
        {"channel", "modulation", "channel_type", "type"},
    ),
    "rdkb_modem_upstream_locked": ("gauge", {"channel"}),
    "rdkb_modem_upstream_frequency_hertz": ("gauge", {"channel"}),
    "rdkb_modem_upstream_power_dbmv": ("gauge", {"channel"}),
    "rdkb_modem_upstream_symbol_rate": ("gauge", {"channel"}),
}
MQTT_ONLY = {
    "rdkb_modem_mqtt_connected": ("gauge", set()),
    "rdkb_modem_mqtt_publish_errors": ("counter", set()),
}


def fams(text):
    out = {}
    for f in text_string_to_metric_families(text):
        if f.name.startswith("rdkb_modem_"):
            labels = set()
            for s in f.samples:
                labels |= set(s.labels) - {"le"}
            out[f.name] = (f.type, labels)
    return out


def setup(stats_html, tmp_path, age=10, **env):
    cfg = make_cfg(tmp_path, **env)
    state = State(lambda: NOW)
    res = parse_network_setup(stats_html)
    snap = Snapshot(NOW - age, res.info, res.downstream, res.upstream, res.warnings)
    state.update(PollResult(NOW - age, True, snapshot=snap, duration_s=3.0))
    state.set_db(True, 0, 12345)
    state.observe_request("login", 1.2)
    state.observe_request("stats", 4.5, timed_out=False)
    state.observe_request("stats", 30.0, timed_out=True)
    return cfg, state


def render_text(cfg, state, now=NOW):
    return render(build_registry(state, cfg, lambda: now)).decode()


def test_names_types_labels_exact(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path)
    got = fams(render_text(cfg, state))
    want = {**ALWAYS, **STALE_GATED}
    assert got == want
    assert not any(n.endswith("_total") for n in got)


def test_total_suffix_on_the_wire(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path)
    text = render_text(cfg, state)
    for name in (
        "rdkb_modem_scrapes_total",
        "rdkb_modem_scrape_errors_total",
        "rdkb_modem_logins_total",
        "rdkb_modem_downstream_codewords_total",
        "rdkb_modem_request_timeouts_total",
        "rdkb_modem_db_write_errors_total",
    ):
        assert name + "{" in text or name + " " in text, name
    assert "rdkb_modem_request_duration_seconds_bucket" in text
    assert "process_cpu_seconds_total" in text


def test_mqtt_metrics_only_when_enabled(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path, MQTT_HOST="broker")
    got = fams(render_text(cfg, state))
    for k, v in MQTT_ONLY.items():
        assert got[k] == v
    assert got["rdkb_modem_mqtt_enabled"]


def test_db_metrics_absent_when_history_off(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path, HISTORY_ENABLED="false")
    got = fams(render_text(cfg, state))
    assert "rdkb_modem_db_size_bytes" not in got and "rdkb_modem_db_write_errors" not in got


def test_stale_snapshot_drops_channel_series_keeps_health(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path, age=5000)
    got = fams(render_text(cfg, state))
    assert not (set(STALE_GATED) & set(got))
    for k in (
        "rdkb_modem_up",
        "rdkb_modem_last_scrape_success_timestamp_seconds",
        "rdkb_modem_scrapes",
    ):
        assert k in got


def test_before_first_poll(tmp_path):
    cfg = make_cfg(tmp_path)
    state = State(lambda: NOW)
    got = fams(render_text(cfg, state))
    assert "rdkb_modem_last_scrape_timestamp_seconds" not in got
    assert "rdkb_modem_last_scrape_success_timestamp_seconds" not in got
    assert not (set(STALE_GATED) & set(got))
    text = render_text(cfg, state)
    assert "rdkb_modem_up 0.0" in text


def sample(text, name, **labels):
    for f in text_string_to_metric_families(text):
        for s in f.samples:
            if s.name == name and all(s.labels.get(k) == v for k, v in labels.items()):
                return s.value
    raise KeyError(name)


def test_values_and_none_not_emitted(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path)
    text = render_text(cfg, state)
    assert sample(text, "rdkb_modem_downstream_snr_db", channel="1") == 38.0
    assert sample(text, "rdkb_modem_downstream_frequency_hertz", channel="1") == 597e6
    assert (
        sample(text, "rdkb_modem_downstream_codewords_total", channel="159", state="corrected")
        == 4242
    )
    assert sample(text, "rdkb_modem_internet_up") == 1
    # upstream OFDMA channel 4 has no symbol rate: that series is simply not emitted
    with pytest.raises(KeyError):
        sample(text, "rdkb_modem_upstream_symbol_rate", channel="4")
    assert sample(text, "rdkb_modem_upstream_symbol_rate", channel="1") == 5120


def test_counters_preinitialised(tmp_path):
    cfg = make_cfg(tmp_path)
    text = render_text(cfg, State(lambda: NOW))
    for reason in (
        "unreachable",
        "timeout",
        "http_error",
        "login_rejected",
        "unexpected_page",
        "parse_error",
        "internal",
    ):
        assert sample(text, "rdkb_modem_scrape_errors_total", reason=reason) == 0
    for r in ("success", "rejected", "error"):
        assert sample(text, "rdkb_modem_logins_total", result=r) == 0
    for r in ("success", "error"):
        assert sample(text, "rdkb_modem_scrapes_total", result=r) == 0


def test_request_histogram_and_timeouts(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path)
    text = render_text(cfg, state)
    assert sample(text, "rdkb_modem_request_duration_seconds_count", page="stats") == 2
    assert sample(text, "rdkb_modem_request_duration_seconds_sum", page="stats") == pytest.approx(
        34.5
    )
    assert sample(text, "rdkb_modem_request_duration_seconds_bucket", page="stats", le="5.0") == 1
    assert sample(text, "rdkb_modem_request_duration_seconds_bucket", page="stats", le="+Inf") == 2
    assert sample(text, "rdkb_modem_request_timeouts_total", page="stats") == 1
    assert sample(text, "rdkb_modem_request_timeouts_total", page="login") == 0


def test_no_wan_ip_or_secrets_anywhere(stats_html, tmp_path):
    cfg, state = setup(stats_html, tmp_path)
    text = render_text(cfg, state)
    assert "203.0.113.7" not in text and CANARY not in text
