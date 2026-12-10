"""Every metric the shipped alerts and dashboard use must be one the exporter emits."""

import json
import re
from pathlib import Path

from conftest import make_cfg

from rdkb_modem_exporter.metrics import build_registry, render
from rdkb_modem_exporter.state import State

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "charts" / "rdkb-modem-exporter"


def emitted(tmp_path):
    cfg = make_cfg(tmp_path, MQTT_HOST="b")
    text = render(build_registry(State(), cfg)).decode()
    names = set(re.findall(r"^# TYPE (rdkb_modem_\w+) ", text, re.M))
    full = set(names)
    for n in names:
        full |= {n + "_total", n + "_bucket", n + "_count", n + "_sum"}
    # snapshot-gated families are absent before the first poll: take them from the source
    src = (ROOT / "src/rdkb_modem_exporter/metrics.py").read_text()
    return full, src


def used(text):
    return set(re.findall(r"rdkb_modem_[a-z_]+", text))


def known(name, full, src):
    base = re.sub(r"_(total|bucket|count|sum)$", "", name)
    short = base.removeprefix("rdkb_modem_")
    return name in full or f'"{short}"' in src or f"'{short}'" in src


def test_alert_and_dashboard_metrics_exist(tmp_path):
    full, src = emitted(tmp_path)
    alerts = (CHART / "files" / "alerts.yaml").read_text()
    dash = json.dumps(json.loads((CHART / "dashboards" / "rdkb-modem-exporter.json").read_text()))
    for text in (alerts, dash):
        for n in used(text):
            if n.startswith("rdkb_modem_exporter") or n.startswith("rdkb_modem:"):
                continue
            assert known(n, full, src), n


def _rules():
    text = (CHART / "files" / "alerts.yaml").read_text()
    out = {}
    for m in re.finditer(
        r"- (?:alert|record): (\S+)\n(.*?)(?=\n      - (?:alert|record):|\n  - name:|\Z)",
        text,
        re.S,
    ):
        out[m.group(1)] = m.group(2)
    return out


def _seconds(window):
    return sum(
        int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u]
        for n, u in re.findall(r"(\d+)([dhms])", window)
    )


def test_outage_alert_windows_outlast_the_slowest_retry():
    """P2-1: the rules must not clear between two polls of a modem that stays down."""
    from rdkb_modem_exporter.poller import backoff_seconds

    rules = _rules()
    cfg_max_backoff, max_jitter = 3600, 0.5  # MODEM_BACKOFF_MAX upper bound, POLL_JITTER 50 %
    slowest_poll = cfg_max_backoff * (1 + max_jitter)
    slowest_login = backoff_seconds(99)
    for name, slowest in (("RdkbModemUnreachable", slowest_poll),
                          ("RdkbModemLoginRejected", slowest_login)):  # fmt: skip
        windows = re.findall(r"\[(\w+)\]", rules[name])
        assert windows and all(_seconds(w) > slowest for w in windows), (name, windows)
        assert "rdkb_modem_up == 0" in rules[name]  # ends on recovery


def test_rules_are_per_exporter():
    """P2-13: no aggregation or join that would mix two exporters."""
    for name, body in _rules().items():
        assert not re.search(r"\b(sum|count|max|min)\s*\(", body), name
        assert not re.search(r"\bon\((?![^)]*\binstance\b)[^)]*\)", body), name
        assert 'job=~"' not in body, name
