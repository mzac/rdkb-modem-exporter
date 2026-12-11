"""Home Assistant blueprints and examples: valid YAML, current syntax, and they only name entities
that the default MQTT discovery really creates."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from conftest import make_cfg

from rdkb_modem_exporter.mqtt import MqttPublisher

REPO = Path(__file__).parent.parent
BLUEPRINTS = sorted((REPO / "blueprints" / "automation" / "rdkb_modem_exporter").glob("*.yaml"))
EXAMPLES = sorted((REPO / "examples" / "home-assistant").glob("*.yaml"))
RAW = "https://raw.githubusercontent.com/mzac/rdkb-modem-exporter/main/"


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!input", lambda loader, node: "!input " + node.value)


def load(path):
    return yaml.load(path.read_text(), Loader)  # noqa: S506 - SafeLoader subclass


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


@pytest.fixture(scope="module")
def default_entities():
    """(domain, slug of the entity name) of the default discovery, plus the unique_ids."""
    cfg = make_cfg(MQTT_HOST="broker.invalid")
    pub = MqttPublisher(cfg)
    msgs = pub.discovery_messages()
    names, uids = set(), set()
    for topic, payload in msgs:
        if payload is None:
            continue
        domain = topic.split("/")[1]
        names.add((domain, slug(payload["name"])))
        uids.add(payload["unique_id"])
    return names, uids, cfg


def test_there_are_the_six_blueprints():
    assert {p.stem for p in BLUEPRINTS} == {
        "internet_down", "modem_restarted", "signal_quality",
        "uncorrectable_burst", "lost_lock", "summary",
    }  # fmt: skip


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda p: p.stem)
def test_blueprint_uses_current_syntax(path):
    doc = load(path)
    bp = doc["blueprint"]
    assert bp["domain"] == "automation" and bp["name"] and bp["description"]
    assert bp["source_url"].endswith(f"blueprints/automation/rdkb_modem_exporter/{path.name}")
    assert "triggers" in doc and "actions" in doc
    for old in ("trigger", "action", "condition"):
        assert old not in doc, f"old singular top-level key {old}:"
    for t in doc["triggers"]:
        assert "trigger" in t and "platform" not in t
    # every !input reference names a declared input
    declared = set(bp["input"])
    used = set(re.findall(r"!input (\w+)", path.read_text()))
    assert used <= declared, used - declared
    assert declared <= used, f"declared but unused inputs: {declared - used}"


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda p: p.stem)
def test_entity_inputs_are_mqtt_only_and_name_a_default_entity(path, default_entities):
    names, _, _ = default_entities
    for key, spec in load(path)["blueprint"]["input"].items():
        sel = spec.get("selector", {})
        if "entity" in sel:
            flt = sel["entity"]["filter"]
            assert all(f["integration"] == "mqtt" for f in flt), key
            m = re.search(
                r"Entity: \*\*(.+?)\*\* \((binary sensor|sensor)[,)]", spec["description"]
            )
            assert m, f"{path.name}:{key} must say which entity it is for"
            domain = "binary_sensor" if m.group(2) == "binary sensor" else "sensor"
            assert (domain, slug(m.group(1))) in names, f"{path.name}:{key}: {m.group(1)}"
            assert flt[0]["domain"] == domain, key
        if "action" in sel:
            assert key == "notify"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_examples_only_name_default_entities(path, default_entities):
    names, _, _ = default_entities
    text = path.read_text()
    ents = re.findall(r"\b(binary_sensor|sensor)\.(\w+)", text)
    assert ents
    for domain, ent in ents:
        assert ent.startswith("cable_modem_"), f"generic entity ids only: {ent}"
        assert (domain, ent.removeprefix("cable_modem_")) in names, f"{path.name}: {domain}.{ent}"
    load(path)


def test_default_entities_the_blueprints_rely_on_are_default(default_entities):
    """Group-free defaults: the blueprints must work without MQTT_ENTITIES."""
    names, uids, cfg = default_entities
    assert cfg.mqtt_entities == ()
    for want in ("internet", "registered", "last_restart", "signal_quality",
                 "uncorrectable_1h", "ds_channels_locked", "ds_channels", "us_channels_locked",
                 "us_channels", "uptime_seconds"):  # fmt: skip
        assert f"{cfg.device_name}_{want}" in uids, want


def test_readme_and_docs_have_import_badges_for_every_blueprint():
    from urllib.parse import quote

    for doc in ("README.md", "docs/home-assistant.md"):
        text = (REPO / doc).read_text()
        for p in BLUEPRINTS:
            url = quote(f"{RAW}blueprints/automation/rdkb_modem_exporter/{p.name}", safe="")
            assert (
                "https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=" + url
                in text
            ), (doc, p.name)


def test_no_private_details_in_blueprints_or_examples():
    for p in [*BLUEPRINTS, *EXAMPLES]:
        t = p.read_text().lower()
        for bad in ("north" + "co", "192.168.", "video" + "tron"):
            assert bad not in t, (p.name, bad)
