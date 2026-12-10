import json
import logging

import pytest
from conftest import CANARY, make_cfg

from rdkb_modem_exporter.config import Config, ConfigError
from rdkb_modem_exporter.logging_setup import JsonFormatter


def env(**kw):
    return {"MODEM_PASSWORD": "pw", **{k: str(v) for k, v in kw.items()}}


def test_defaults():
    c = Config.from_env(env())
    assert c.modem_url == "http://10.0.0.1"
    assert c.modem_username == "admin"
    assert c.modem_tls_verify is False
    assert c.modem_timeout == 30 and c.connect_timeout == 5
    assert c.session_mode == "reuse"
    assert c.poll_interval == 120 and c.stale_after == 600
    assert c.poll_jitter_pct == 10 and c.request_gap == 1.0
    assert (c.listen_addr, c.listen_port, c.data_dir) == ("0.0.0.0", 8080, "/data")
    assert c.history_enabled and c.retention_days == 30 and c.db_max_mb == 256
    assert c.expose_wan_ip and not c.debug_save_html
    assert (c.log_level, c.log_format) == ("INFO", "text")
    assert not c.mqtt_enabled and c.mqtt_port == 1883
    assert c.device_name == "helix_modem" and c.mqtt_per_channel == "legacy"
    assert c.mqtt_discovery_prefix == "homeassistant"


def test_legacy_modem_host():
    assert Config.from_env(env(MODEM_HOST="192.168.100.1")).modem_url == "http://192.168.100.1"
    c = Config.from_env(env(MODEM_HOST="x", MODEM_URL="https://10.0.0.1/"))
    assert c.modem_url == "https://10.0.0.1"


def test_username_lowercased():
    assert Config.from_env(env(MODEM_USERNAME="ADMIN")).modem_username == "admin"


@pytest.mark.parametrize(
    "key,val",
    [
        ("MODEM_URL", "ftp://x"),
        ("MODEM_URL", "http://x/path"),
        ("MODEM_TIMEOUT", 4),
        ("MODEM_TIMEOUT", 121),
        ("POLL_INTERVAL", 3601),
        ("POLL_INTERVAL", "abc"),
        ("LISTEN_PORT", 0),
        ("RETENTION_DAYS", 0),
        ("DB_MAX_MB", 15),
        ("MODEM_SESSION_MODE", "weird"),
        ("LOG_LEVEL", "LOUD"),
        ("LOG_FORMAT", "xml"),
        ("EXPOSE_WAN_IP", "maybe"),
        ("DEVICE_NAME", "bad name!"),
        ("MQTT_PER_CHANNEL", "some"),
        ("MQTT_TLS_INSECURE", "true"),
        ("MODEM_REQUEST_GAP", "-1"),
        ("POLL_JITTER", 51),
    ],
)
def test_invalid_values_are_named(key, val):
    with pytest.raises(ConfigError) as ei:
        Config.from_env(env(**{key: val}))
    assert any(key in e for e in ei.value.errors)


def test_modem_url_with_credentials_is_not_echoed():
    with pytest.raises(ConfigError) as ei:
        Config.from_env(env(MODEM_URL="http://admin:Hunter2-Canary@10.0.0.1"))
    text = " ".join(ei.value.errors) + str(ei.value)
    assert "MODEM_URL" in text and "Hunter2-Canary" not in text and "admin:" not in text


def test_poll_interval_clamped_with_warning():
    c = Config.from_env(env(POLL_INTERVAL=30))
    assert c.poll_interval == 60
    assert c.config_warnings and "POLL_INTERVAL" in c.config_warnings[0]
    assert Config.from_env(env(POLL_INTERVAL=60)).config_warnings == ()


def test_stale_after_default_is_three_polls_or_ten_minutes():
    assert Config.from_env(env(POLL_INTERVAL=1000)).stale_after == 3000
    assert Config.from_env(env(POLL_INTERVAL=120)).stale_after == 600
    assert Config.from_env(env(POLL_INTERVAL=300, MODEM_BACKOFF_MAX=3600)).stale_after == 900
    assert Config.from_env(env(STALE_AFTER=77)).stale_after == 77


@pytest.mark.parametrize(
    "raw,expected", [("TRUE", True), ("0", False), ("Yes", True), ("off", False)]
)
def test_booleans(raw, expected):
    assert Config.from_env(env(HISTORY_ENABLED=raw)).history_enabled is expected


def test_password_required_and_file(tmp_path):
    with pytest.raises(ConfigError):
        Config.from_env({})
    assert Config.from_env({}, require_password=False).modem_password == ""
    f = tmp_path / "pw"
    f.write_text("fromfile\n")
    assert Config.from_env({"MODEM_PASSWORD_FILE": str(f)}).modem_password == "fromfile"
    with pytest.raises(ConfigError) as ei:
        Config.from_env({"MODEM_PASSWORD": "a", "MODEM_PASSWORD_FILE": str(f)})
    assert "both set" in str(ei.value)
    with pytest.raises(ConfigError):
        Config.from_env({"MODEM_PASSWORD_FILE": str(tmp_path / "missing")})


def test_mqtt_off_unless_host():
    assert not Config.from_env(env(MQTT_HOST="")).mqtt_enabled
    assert Config.from_env(env(MQTT_HOST="broker")).mqtt_enabled


def test_redacted_repr_and_public_dict():
    c = Config.from_env(env(MODEM_PASSWORD=CANARY, MQTT_PASSWORD="mq-secret", MQTT_HOST="b"))
    for text in (
        repr(c),
        str(c),
        json.dumps(c.public_dict()),
        json.dumps(c.redacted(), default=str),
    ):
        assert CANARY not in text and "mq-secret" not in text
    assert "***" in repr(c)


def test_json_log_line_parses():
    rec = logging.LogRecord("n", logging.INFO, "f", 1, "hello %s", ("x",), None)
    rec.extra_field = 7
    obj = json.loads(JsonFormatter().format(rec))
    assert obj["msg"] == "hello x" and obj["level"] == "INFO" and obj["extra_field"] == 7


def test_make_cfg_helper(tmp_path):
    assert make_cfg(tmp_path).data_dir == str(tmp_path)
