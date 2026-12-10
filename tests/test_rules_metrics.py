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
