import json
from types import SimpleNamespace

from conftest import make_cfg

from rdkb_modem_exporter.models import ModemInfo, PollResult, Snapshot
from rdkb_modem_exporter.mqtt import MqttPublisher
from rdkb_modem_exporter.parser import parse_network_setup


class FakePaho:
    def __init__(self, client_id):
        self.client_id = client_id
        self.pubs = []
        self.subs = []
        self.calls = []
        self.rc = 0

    def username_pw_set(self, *a):
        self.calls.append(("user",))

    def tls_set(self):
        self.calls.append(("tls",))

    def tls_insecure_set(self, v):
        self.calls.append(("tls_insecure", v))

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, qos, retain)

    def reconnect_delay_set(self, a, b):
        self.delay = (a, b)

    def connect_async(self, host, port, keepalive):
        self.calls.append(("connect_async", host, port))

    def loop_start(self):
        self.calls.append(("loop_start",))

    def loop_stop(self):
        pass

    def disconnect(self):
        self.calls.append(("disconnect",))

    def subscribe(self, topic, qos=0):
        self.subs.append(topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.pubs.append((topic, payload, qos, retain))
        return SimpleNamespace(rc=self.rc)

    def topics(self):
        return [p[0] for p in self.pubs]


def build(tmp_path, **env):
    cfg = make_cfg(tmp_path, MQTT_HOST="broker", MQTT_USERNAME="u", MQTT_PASSWORD="p", **env)
    made = []

    def factory(cid):
        c = FakePaho(cid)
        made.append(c)
        return c

    m = MqttPublisher(cfg, factory)
    m.start()
    return m, made[0], cfg


def connect(m, fake):
    m._on_connect(fake, None, {}, SimpleNamespace(is_failure=False), None)


def result(stats_html, ts=1_800_000_000.0, ok=True):
    res = parse_network_setup(stats_html)
    snap = Snapshot(ts, res.info, res.downstream, res.upstream, res.warnings)
    return PollResult(ts, True, snapshot=snap)


# Golden list: the 1.x discovery set (git show 983ec29:mqtt_publisher.py). unique_id -> (name, key)
LEGACY = {
    "helix_modem_internet_status": ("Internet Status", "internet_status"),
    "helix_modem_uptime": ("System Uptime", "system_uptime"),
    "helix_modem_wan_ip": ("WAN IP", "wan_ip"),
    "helix_modem_ds_snr_min": ("DS SNR Min", "ds_snr_min"),
    "helix_modem_ds_snr_max": ("DS SNR Max", "ds_snr_max"),
    "helix_modem_ds_snr_avg": ("DS SNR Avg", "ds_snr_avg"),
    "helix_modem_ds_power_min": ("DS Power Min", "ds_power_min"),
    "helix_modem_ds_power_max": ("DS Power Max", "ds_power_max"),
    "helix_modem_us_power_min": ("US Power Min", "us_power_min"),
    "helix_modem_us_power_max": ("US Power Max", "us_power_max"),
    "helix_modem_us_power_avg": ("US Power Avg", "us_power_avg"),
    "helix_modem_uncorrectable": ("Total Uncorrectable Codewords", "total_uncorrectable"),
    "helix_modem_correctable": ("Total Correctable Codewords", "total_correctable"),
}


def discovery(fake):
    out = {}
    for topic, payload, qos, retain in fake.pubs:
        if "/config" in topic:
            out[topic] = (json.loads(payload) if payload else None, qos, retain)
    return out


def test_legacy_discovery_reproduced_exactly(tmp_path, stats_html):
    m, fake, cfg = build(tmp_path)
    m._channels = (
        tuple((c.channel_id, c.index) for c in parse_network_setup(stats_html).downstream),
        tuple((c.channel_id, c.index) for c in parse_network_setup(stats_html).upstream),
    )
    connect(m, fake)
    disc = discovery(fake)
    for uid, (name, key) in LEGACY.items():
        topic = f"homeassistant/sensor/helix_modem/{uid}/config"
        payload, qos, retain = disc[topic]
        assert payload["unique_id"] == uid and payload["name"] == name
        assert payload["state_topic"] == "helix_modem/state"
        assert payload["value_template"] == "{{ value_json." + key + " }}"
        assert payload["availability_topic"] == "helix_modem/availability"
        assert payload["device"]["identifiers"] == ["helix_modem"]
        assert payload["device"]["name"] == "Videotron Helix Modem"
        assert payload["device"]["manufacturer"] == "Technicolor"
        assert payload["device"]["model"] == "CGM4331COM (XB7)"
        assert qos == 1 and retain is True
        assert payload["expire_after"] == 360
    snr = disc["homeassistant/sensor/helix_modem/helix_modem_ds_snr_min/config"][0]
    assert (snr["unit_of_measurement"], snr["device_class"], snr["state_class"]) == (
        "dB",
        "signal_strength",
        "measurement",
    )
    unc = disc["homeassistant/sensor/helix_modem/helix_modem_uncorrectable/config"][0]
    assert unc["state_class"] == "total_increasing" and unc["icon"] == "mdi:alert-circle"
    assert (
        disc["homeassistant/sensor/helix_modem/helix_modem_wan_ip/config"][0]["icon"]
        == "mdi:ip-network"
    )


def test_per_channel_legacy_first_four_and_all_upstream(tmp_path):
    m, fake, cfg = build(tmp_path)
    ds = [(cid, i) for i, cid in enumerate([16, 1, 2, 3, 4, 5])]
    specs = m.channel_specs(ds, [(1, 0), (2, 1)])
    uids = [s["uid"] for s in specs]
    assert uids == ["ds16_snr", "ds16_power", "ds1_snr", "ds1_power", "ds2_snr", "ds2_power",
                    "ds3_snr", "ds3_power", "us1_power", "us2_power"]  # fmt: skip
    msgs = dict(m.discovery_messages(ds, [(1, 0)]))
    p = msgs["homeassistant/sensor/helix_modem/helix_modem_ds16_snr/config"]
    assert p["state_topic"] == "helix_modem/channels"
    assert p["value_template"] == "{{ value_json.ds_16_snr }}" and p["name"] == "DS Ch16 SNR"
    assert "homeassistant/sensor/helix_modem/helix_modem_ds4_snr/config" not in msgs


def test_per_channel_modes(tmp_path):
    ds = [(i, i) for i in range(1, 9)]
    m, *_ = build(tmp_path, MQTT_PER_CHANNEL="all")
    assert len(m.channel_specs(ds, [(1, 0)])) == 17
    m, *_ = build(tmp_path, MQTT_PER_CHANNEL="none")
    assert m.channel_specs(ds, [(1, 0)]) == []


def test_new_entities_and_reachable_binary_sensor(tmp_path):
    m, fake, cfg = build(tmp_path)
    connect(m, fake)
    disc = discovery(fake)
    for uid in ("uptime_seconds", "ds_channels_locked", "ds_channels", "us_channels_locked", "us_channels",
                "ds_power_avg", "uncorrectable_1h", "correctable_1h", "signal_quality"):  # fmt: skip
        assert f"homeassistant/sensor/helix_modem/helix_modem_{uid}/config" in disc
    b = disc["homeassistant/binary_sensor/helix_modem/helix_modem_modem_reachable/config"][0]
    assert b["state_topic"] == "helix_modem/status" and b["device_class"] == "connectivity"
    assert "expire_after" not in b


def test_connect_publishes_availability_clears_old_state_and_subscribes(tmp_path):
    m, fake, cfg = build(tmp_path)
    assert fake.client_id == "helix_modem_publisher"
    assert fake.will == ("helix_modem/availability", "offline", 1, True)
    assert fake.delay == (1, 120) and ("connect_async", "broker", 1883) in fake.calls
    connect(m, fake)
    assert ("helix_modem/availability", "online", 1, True) in fake.pubs
    assert ("helix_modem/state", "", 1, True) in fake.pubs and (
        "helix_modem/channels",
        "",
        1,
        True,
    ) in fake.pubs
    assert "homeassistant/status" in fake.subs and m.connected


def test_nulls_not_zeros(tmp_path, stats_html):
    m, fake, _ = build(tmp_path)
    connect(m, fake)
    snap = Snapshot(1.0, ModemInfo(), (), ())  # modem with no channels at all
    m.publish(PollResult(1.0, True, snapshot=snap))
    state = json.loads([p for p in fake.pubs if p[0] == "helix_modem/state"][-1][1])
    assert state["ds_snr_min"] is None and state["total_correctable"] is None
    assert state["ds_snr_avg"] is None and state["us_power_min"] is None


def test_state_not_retained_qos0_and_iso_timestamp(tmp_path, stats_html):
    m, fake, _ = build(tmp_path)
    connect(m, fake)
    m.publish(result(stats_html))
    st = [p for p in fake.pubs if p[0] == "helix_modem/state"][-1]
    assert st[2] == 0 and st[3] is False
    d = json.loads(st[1])
    assert d["timestamp"].endswith("Z") and d["wan_ip"] == "203.0.113.7"
    assert d["ds_locked"] == 32 and d["total_correctable"] > 0
    ch = json.loads([p for p in fake.pubs if p[0] == "helix_modem/channels"][-1][1])
    assert ch["ds_1_snr"] == 38.0 and "us_4_power" in ch
    status = json.loads([p for p in fake.pubs if p[0] == "helix_modem/status"][-1][1])
    assert status["reachable"] is True and status["last_success"].endswith("Z")


def test_failed_poll_publishes_status_only(tmp_path, stats_html):
    m, fake, _ = build(tmp_path)
    connect(m, fake)
    m.publish(result(stats_html))
    fake.pubs.clear()
    m.publish(PollResult(5.0, False, "timeout", "x", 1.0))
    assert fake.topics() == ["helix_modem/status"]
    s = json.loads(fake.pubs[0][1])
    assert s["reachable"] is False and s["reason"] == "timeout" and s["last_success"]
    assert fake.pubs[0][3] is True  # status is retained


def test_rediscovery_on_reconnect_birth_and_channel_change(tmp_path, stats_html):
    m, fake, _ = build(tmp_path)
    connect(m, fake)
    m.publish(result(stats_html))
    n_cfg = lambda: sum(1 for t in fake.topics() if "/config" in t)  # noqa: E731
    base = n_cfg()
    m.publish(result(stats_html))
    assert n_cfg() == base  # unchanged channel set: not re-sent
    connect(m, fake)  # reconnect
    after_reconnect = n_cfg()
    assert after_reconnect > base
    m._on_message(fake, None, SimpleNamespace(topic="homeassistant/status", payload=b"online"))
    assert n_cfg() > after_reconnect
    n = n_cfg()
    m._on_message(fake, None, SimpleNamespace(topic="homeassistant/status", payload=b"offline"))
    assert n_cfg() == n
    # a channel appears
    res = parse_network_setup(stats_html)
    snap = Snapshot(1.0, res.info, res.downstream[:-1], res.upstream)
    m._channels = None
    m.publish(PollResult(1.0, True, snapshot=snap))
    assert n_cfg() > n


def test_wan_ip_removed_when_not_exposed(tmp_path, stats_html):
    m, fake, _ = build(tmp_path, EXPOSE_WAN_IP="false")
    connect(m, fake)
    disc = discovery(fake)
    assert disc["homeassistant/sensor/helix_modem/helix_modem_wan_ip/config"][0] is None
    m.publish(result(stats_html))
    assert (
        json.loads([p for p in fake.pubs if p[0] == "helix_modem/state"][-1][1])["wan_ip"] is None
    )


def test_publish_errors_counted_and_never_raise(tmp_path, stats_html):
    m, fake, _ = build(tmp_path)
    connect(m, fake)
    fake.rc = 4
    m.publish(result(stats_html))
    assert m.publish_errors > 0

    def boom(*a, **k):
        raise OSError("x")

    fake.publish = boom
    m.publish(result(stats_html))


def test_not_connected_publishes_nothing(tmp_path, stats_html):
    m, fake, _ = build(tmp_path)
    m.publish(result(stats_html))
    assert fake.pubs == []


def test_failed_connect_stays_disconnected(tmp_path):
    m, fake, _ = build(tmp_path)
    m._on_connect(fake, None, {}, SimpleNamespace(is_failure=True), None)
    assert not m.connected


def test_tls_options(tmp_path):
    m, fake, _ = build(tmp_path, MQTT_TLS="true", MQTT_TLS_INSECURE="true")
    assert ("tls",) in fake.calls and ("tls_insecure", True) in fake.calls


def test_stop_publishes_offline(tmp_path):
    m, fake, _ = build(tmp_path)
    connect(m, fake)
    m.stop()
    assert ("helix_modem/availability", "offline", 1, True) in fake.pubs
    assert ("disconnect",) in fake.calls


def test_disabled_when_host_unset(tmp_path):
    from rdkb_modem_exporter.app import App

    app = App(make_cfg(tmp_path))
    assert app.mqtt is None and not app.cfg.mqtt_enabled


def test_extras_are_merged(tmp_path, stats_html):
    m, fake, _ = build(tmp_path)
    m.extras = lambda snap: {"uncorrectable_1h": 3, "correctable_1h": 9, "worst_band": "good"}
    connect(m, fake)
    m.publish(result(stats_html))
    d = json.loads([p for p in fake.pubs if p[0] == "helix_modem/state"][-1][1])
    assert (d["uncorrectable_1h"], d["correctable_1h"], d["worst_band"]) == (3, 9, "good")
