"""Optional MQTT publisher with Home Assistant discovery.

Compatibility goal: an existing Home Assistant install keeps its entities and history, so the
discovery topics, ``unique_id`` values, state topics, JSON keys and device identifiers are the
ones the 1.x publisher used. Additions are new unique_ids only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from rdkb_modem_exporter.config import ENTITY_GROUPS, Config
from rdkb_modem_exporter.models import ModemInfo, PollResult, Snapshot, summarize

log = logging.getLogger(__name__)


def iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sensor(uid, name, key, topic="state", **extra):
    return {"uid": uid, "name": name, "key": key, "topic": topic, **extra}


def _static_sensors():
    """(unique_id suffix, name, JSON key, extra discovery fields). Legacy 13 first."""
    snr = {
        "unit_of_measurement": "dB",
        "device_class": "signal_strength",
        "state_class": "measurement",
    }
    dbmv = {"unit_of_measurement": "dBmV", "state_class": "measurement"}
    return [
        _sensor("internet_status", "Internet Status", "internet_status", icon="mdi:web"),
        _sensor("uptime", "System Uptime", "system_uptime", icon="mdi:clock-outline"),
        _sensor("wan_ip", "WAN IP", "wan_ip", icon="mdi:ip-network"),
        _sensor("ds_snr_min", "DS SNR Min", "ds_snr_min", **snr),
        _sensor("ds_snr_max", "DS SNR Max", "ds_snr_max", **snr),
        _sensor("ds_snr_avg", "DS SNR Avg", "ds_snr_avg", **snr),
        _sensor("ds_power_min", "DS Power Min", "ds_power_min", **dbmv),
        _sensor("ds_power_max", "DS Power Max", "ds_power_max", **dbmv),
        _sensor("us_power_min", "US Power Min", "us_power_min", **dbmv),
        _sensor("us_power_max", "US Power Max", "us_power_max", **dbmv),
        _sensor("us_power_avg", "US Power Avg", "us_power_avg", **dbmv),
        _sensor("uncorrectable", "Total Uncorrectable Codewords", "total_uncorrectable",
                icon="mdi:alert-circle", state_class="total_increasing"),
        _sensor("correctable", "Total Correctable Codewords", "total_correctable",
                icon="mdi:check-circle", state_class="total_increasing"),
        # new in 2.0 (new unique_ids)
        _sensor("uptime_seconds", "Uptime", "uptime_seconds", device_class="duration",
                unit_of_measurement="s", state_class="measurement",
                entity_category="diagnostic"),
        _sensor("ds_channels_locked", "DS Channels Locked", "ds_locked", state_class="measurement",
                entity_category="diagnostic"),
        _sensor("ds_channels", "DS Channels", "ds_total", state_class="measurement",
                entity_category="diagnostic"),
        _sensor("us_channels_locked", "US Channels Locked", "us_locked", state_class="measurement",
                entity_category="diagnostic"),
        _sensor("us_channels", "US Channels", "us_total", state_class="measurement",
                entity_category="diagnostic"),
        _sensor("ds_power_avg", "DS Power Avg", "ds_power_avg", **dbmv),
        _sensor("uncorrectable_1h", "Uncorrectable Codewords (1 h)", "uncorrectable_1h",
                icon="mdi:alert-circle", state_class="measurement"),
        _sensor("correctable_1h", "Correctable Codewords (1 h)", "correctable_1h",
                icon="mdi:check-circle", state_class="measurement"),
        _sensor("signal_quality", "Signal Quality", "worst_band", icon="mdi:signal"),
    ]  # fmt: skip


def _new_defaults():
    """2.1 default entities: new unique_ids only (state keys ``internet``, ``registered``...)."""
    return [
        _sensor("last_restart", "Last Restart", "last_restart", device_class="timestamp",
                entity_category="diagnostic"),
        _sensor("last_event", "Last Event", "last_event", icon="mdi:calendar-alert",
                json_attributes_topic="state",
                json_attributes_template="{{ value_json.last_event_attrs | tojson }}"),
    ]  # fmt: skip


def _group_sensors(group: str) -> list[dict]:
    diag = {"entity_category": "diagnostic"}
    if group == "registration":
        return [_sensor("registration_steps", "Registration Steps Complete", "reg_complete",
                        icon="mdi:check-network", state_class="measurement", **diag)]  # fmt: skip
    if group == "system":
        return [
            _sensor("primary_channel", "Primary Downstream Channel", "primary_channel", **diag),
            _sensor("bridge_mode", "Mode", "mode", icon="mdi:router-network", **diag),
            _sensor("dhcp_lease", "WAN DHCP Lease Remaining", "dhcp_lease_remaining_s",
                    device_class="duration", unit_of_measurement="s", **diag),
        ]  # fmt: skip
    if group == "events":
        return [_sensor("events_24h", "Events (24 h)", "events_24h",
                        state_class="measurement", **diag)]  # fmt: skip
    return []  # lan, wan, wifi, moca, security, battery: need the extended pages


# A session shorter than this right after connecting counts as a possible client-id takeover.
SHORT_SESSION_S = 10.0
TAKEOVER_WINDOW_S = 60.0
TAKEOVER_COUNT = 3
MAX_RECONNECT_DELAY_S = 120
CLIENT_ID_MAX = 23  # MQTT 3.1.1: every broker must accept 1-23 characters [0-9a-zA-Z]


def client_id(device_name: str, data_dir: str | None) -> str:
    """``rdkb-<device id>-<6 hex>``, at most 23 characters, unique per instance and stable across
    restarts. The suffix is a random id kept in DATA_DIR/mqtt_client_id; without a writable data
    directory it is derived from the host name (a pod name or container id is stable for its life).
    Two copies publishing the same device id used to share one client id, and a broker answers that
    with a session takeover: both were kicked off every second."""
    suffix = None
    if data_dir:
        path = os.path.join(data_dir, "mqtt_client_id")
        try:
            with open(path, encoding="ascii") as fh:
                got = fh.read().strip()
            if re.fullmatch(r"[0-9a-f]{6}", got):
                suffix = got
        except OSError:
            pass
        if suffix is None:
            new = secrets.token_hex(3)
            try:
                with open(path, "w", encoding="ascii") as fh:
                    fh.write(new + "\n")
                suffix = new
            except OSError:
                suffix = None
    if suffix is None:
        suffix = hashlib.sha256(socket.gethostname().encode()).hexdigest()[:6]
    stem = re.sub(r"[^0-9A-Za-z_-]", "", device_name)
    room = CLIENT_ID_MAX - len("rdkb--") - len(suffix)
    return f"rdkb-{stem[:room]}-{suffix}"


LEGACY_COUNT = 13
DEFAULT_DEVICE_TITLE = "Cable Modem"


def _identity(info: ModemInfo | None) -> tuple:
    """The parts of the modem info that go into the HA device block."""
    if info is None:
        return (None, None, None, None)
    return (info.vendor, info.model, info.product_type, info.firmware)


class MqttPublisher:
    def __init__(self, cfg: Config, client_factory: Callable | None = None):
        self.cfg = cfg
        self.d = cfg.device_name
        self.prefix = cfg.mqtt_discovery_prefix
        self._factory = client_factory
        self.client = None
        self.connected = False
        self.publish_errors = 0
        self.extras: Callable[[Snapshot], dict] | None = None
        self._lock = threading.RLock()
        self._channels: tuple | None = None  # (ds ids, us ids) of the last snapshot
        self._discovered: tuple | None = None
        self._identity: tuple | None = None  # None until the first good poll
        self._announced: set[str] = set()  # per-channel config topics sent by this process
        self._cleared = False
        self._last_success: str | None = None
        self._clock: Callable[[], float] = time.monotonic
        self._connected_at: float | None = None
        self._short_sessions: list[float] = []
        self._min_delay = 1
        self.takeover_warned = False
        # State is not retained, so the values published right after a (new) discovery config are
        # lost while Home Assistant is still creating the entity: send the last ones once more.
        self.republish_delay = 4.0
        self._timer_factory: Callable = threading.Timer
        self._timer = None
        self._last_state: tuple[str, str] | None = None  # (state json, channels json)

    # -- discovery ---------------------------------------------------------------------
    def device_info(self, identity: tuple | None = None) -> dict:
        """HA device block. ``identifiers`` never changes (1.x entities and history stay);
        name, manufacturer and model come from the modem's own page."""
        vendor, model, product, firmware = identity or (None, None, None, None)
        model_text = model or product
        if model and product and product.lower() not in model.lower():
            model_text = f"{model} ({product})"
        auto = " ".join(p for p in (vendor, model_text) if p)
        dev = {
            "identifiers": [self.d],
            "name": self.cfg.mqtt_device_label or auto or DEFAULT_DEVICE_TITLE,
        }
        if vendor:
            dev["manufacturer"] = vendor
        if model_text:
            dev["model"] = model_text
        if firmware:
            dev["sw_version"] = firmware
        return dev

    def _config_for(self, spec: dict, dev: dict) -> dict:
        d = self.d
        cfg = {
            "name": spec["name"],
            "unique_id": f"{d}_{spec['uid']}",
            "state_topic": f"{d}/{spec['topic']}",
            "value_template": "{{ value_json." + spec["key"] + " }}",
        }
        for k in (
            "unit_of_measurement",
            "device_class",
            "state_class",
            "icon",
            "entity_category",
            "json_attributes_topic",
            "json_attributes_template",
        ):
            if k in spec:
                cfg[k] = spec[k]
        cfg["expire_after"] = 3 * self.cfg.poll_interval
        cfg["device"] = dev
        cfg["availability_topic"] = f"{d}/availability"
        return cfg

    def channel_specs(self, ds, us) -> list[dict]:
        """Per-channel sensors according to MQTT_PER_CHANNEL (ds/us = (id, index) tuples)."""
        mode = self.cfg.mqtt_per_channel
        if mode == "none":
            return []
        dsl = sorted(ds, key=lambda t: t[1])
        if mode == "legacy":
            dsl = dsl[:4]
        specs = []
        base = {"state_class": "measurement"}
        for cid, _ in dsl:
            specs.append(
                _sensor(
                    f"ds{cid}_snr",
                    f"DS Ch{cid} SNR",
                    f"ds_{cid}_snr",
                    "channels",
                    unit_of_measurement="dB",
                    device_class="signal_strength",
                    **base,
                )
            )
            specs.append(
                _sensor(
                    f"ds{cid}_power",
                    f"DS Ch{cid} Power",
                    f"ds_{cid}_power",
                    "channels",
                    unit_of_measurement="dBmV",
                    **base,
                )
            )
        for cid, _ in sorted(us, key=lambda t: t[1]):
            specs.append(
                _sensor(
                    f"us{cid}_power",
                    f"US Ch{cid} Power",
                    f"us_{cid}_power",
                    "channels",
                    unit_of_measurement="dBmV",
                    **base,
                )
            )
        return specs  # fmt: skip

    def _sensor_topic(self, uid: str) -> str:
        return f"{self.prefix}/sensor/{self.d}/{self.d}_{uid}/config"

    def discovery_messages(self, ds=(), us=(), identity: tuple | None = None):
        """All discovery messages as (topic, payload dict or None for 'remove')."""
        dev = self.device_info(identity)
        out = []
        group_specs = {g: _group_sensors(g) for g in ENTITY_GROUPS}
        enabled = [s for g in self.cfg.mqtt_entities for s in group_specs[g]]
        for spec in _static_sensors() + _new_defaults() + enabled + self.channel_specs(ds, us):
            topic = self._sensor_topic(spec["uid"])
            if spec["uid"] == "wan_ip" and not self.cfg.expose_wan_ip:
                out.append((topic, None))
            else:
                out.append((topic, self._config_for(spec, dev)))
        for g, specs in group_specs.items():  # groups left off: clear any retained config
            if g not in self.cfg.mqtt_entities:
                out += [(self._sensor_topic(s["uid"]), None) for s in specs]
        for uid, name, tmpl, dc, cat in (
            (
                "internet",
                "Internet",
                "{{ 'ON' if value_json.internet else 'OFF' }}",
                "connectivity",
                None,
            ),
            (
                "registered",
                "Registered",
                "{{ 'ON' if value_json.registered else 'OFF' }}",
                None,
                "diagnostic",
            ),
        ):
            cfg = {
                "name": name, "unique_id": f"{self.d}_{uid}", "state_topic": f"{self.d}/state",
                "value_template": tmpl, "device": dev,
                "availability_topic": f"{self.d}/availability",
            }  # fmt: skip
            if dc:
                cfg["device_class"] = dc
            if cat:
                cfg["entity_category"] = cat
            out.append((f"{self.prefix}/binary_sensor/{self.d}/{self.d}_{uid}/config", cfg))
        bin_topic = f"{self.prefix}/binary_sensor/{self.d}/{self.d}_modem_reachable/config"
        out.append(
            (
                bin_topic,
                {
                    "name": "Modem Reachable",
                    "unique_id": f"{self.d}_modem_reachable",
                    "state_topic": f"{self.d}/status",
                    "value_template": "{{ 'ON' if value_json.reachable else 'OFF' }}",
                    "device_class": "connectivity",
                    "device": dev,
                    "availability_topic": f"{self.d}/availability",
                },
            )
        )
        return out

    def _send_discovery(self) -> None:
        """Sent once the modem has been read (the device title comes from its page)."""
        if self._identity is None:
            return
        ds, us = ([], [])
        if self._channels:
            ds, us = self._channels
        msgs = self.discovery_messages(ds, us, self._identity)
        channel_topics = {self._sensor_topic(spec["uid"]) for spec in self.channel_specs(ds, us)}
        for topic, payload in msgs:
            self._pub(topic, "" if payload is None else json.dumps(payload), qos=1, retain=True)
        # channels that went away: remove their sensors from Home Assistant
        for topic in sorted(self._announced - channel_topics):
            self._pub(topic, "", qos=1, retain=True)
        self._announced = channel_topics
        self._discovered = (self._channels, self._identity)
        log.info("published Home Assistant discovery")
        self._schedule_republish()

    def _schedule_republish(self) -> None:
        """Once, a few seconds after a discovery send, on a timer (never blocks the poll loop)."""
        if self._timer is not None:
            self._timer.cancel()
        t = self._timer_factory(self.republish_delay, self._republish_state)
        t.daemon = True
        self._timer = t
        t.start()

    def _republish_state(self) -> None:
        with self._lock:
            self._timer = None
            if self._last_state is None or not self.connected:
                return
            state, channels = self._last_state
            self._pub(f"{self.d}/state", state, qos=0, retain=False)
            self._pub(f"{self.d}/channels", channels, qos=0, retain=False)
            log.debug("republished the state after discovery")

    # -- connection --------------------------------------------------------------------
    def start(self) -> None:
        import paho.mqtt.client as paho

        factory = self._factory or (
            lambda cid: paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=cid)
        )
        c = factory(client_id(self.d, self.cfg.data_dir))
        self.client = c
        if self.cfg.mqtt_username:
            c.username_pw_set(self.cfg.mqtt_username, self.cfg.mqtt_password or None)
        if self.cfg.mqtt_tls:
            c.tls_set()
            if self.cfg.mqtt_tls_insecure:
                c.tls_insecure_set(True)
        c.will_set(f"{self.d}/availability", "offline", qos=1, retain=True)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.reconnect_delay_set(1, 120)
        c.connect_async(self.cfg.mqtt_host, self.cfg.mqtt_port, 60)
        c.loop_start()

    def stop(self) -> None:
        c = self.client
        if c is None:
            return
        if self._timer is not None:
            self._timer.cancel()
        try:
            if self.connected:
                self._pub(f"{self.d}/availability", "offline", qos=1, retain=True)
        except Exception:  # noqa: BLE001
            log.debug("mqtt offline publish failed", exc_info=True)
        try:
            c.disconnect()
            c.loop_stop()
        except Exception:  # noqa: BLE001
            log.debug("mqtt stop failed", exc_info=True)
        self.connected = False

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        failed = getattr(reason_code, "is_failure", reason_code not in (0, None))
        if failed:
            log.error("MQTT connection refused: %s", reason_code)
            return
        with self._lock:
            self.connected = True
            self._connected_at = self._clock()
            log.info("connected to the MQTT broker")
            self._pub(f"{self.d}/availability", "online", qos=1, retain=True)
            client.subscribe(f"{self.prefix}/status", qos=1)
            if not self._cleared:
                # old 1.x state topics were retained: clear them once
                self._pub(f"{self.d}/state", "", qos=1, retain=True)
                self._pub(f"{self.d}/channels", "", qos=1, retain=True)
                self._cleared = True
            self._send_discovery()

    def _on_disconnect(self, client, userdata, flags=None, reason_code=None, properties=None):
        self.connected = False
        log.warning("disconnected from the MQTT broker: %s", reason_code)
        self._watch_session(client)

    def _watch_session(self, client) -> None:
        """Short sessions right after connecting, again and again = another client with the same
        client id / device id (the broker takes the session over). Warn once and back off."""
        now = self._clock()
        started, self._connected_at = self._connected_at, None
        if started is None:
            return
        if now - started >= SHORT_SESSION_S:
            self._short_sessions.clear()
            if self._min_delay != 1:
                self._min_delay = 1
                self._set_delay(client)
            return
        self._short_sessions = [t for t in self._short_sessions if now - t <= TAKEOVER_WINDOW_S]
        self._short_sessions.append(now)
        self._min_delay = min(self._min_delay * 2, MAX_RECONNECT_DELAY_S)
        self._set_delay(client)
        if len(self._short_sessions) >= TAKEOVER_COUNT and not self.takeover_warned:
            self.takeover_warned = True
            log.warning(
                "the MQTT broker keeps dropping this connection right after it connects: "
                "another client is probably using the same MQTT client id or device id "
                "(another copy of the exporter?). Set a different device_name on one of them. "
                "Reconnecting more slowly (every %d s) meanwhile",
                self._min_delay,
            )

    def _set_delay(self, client) -> None:
        try:
            client.reconnect_delay_set(self._min_delay, MAX_RECONNECT_DELAY_S)
        except Exception:  # noqa: BLE001
            log.debug("mqtt reconnect delay not set", exc_info=True)

    def _on_message(self, client, userdata, msg):
        try:
            if msg.topic == f"{self.prefix}/status" and bytes(msg.payload).strip() == b"online":
                with self._lock:
                    self._send_discovery()
        except Exception:  # noqa: BLE001
            log.exception("mqtt message handling failed")

    # -- publishing --------------------------------------------------------------------
    def _pub(self, topic: str, payload: str, qos: int = 0, retain: bool = False) -> bool:
        c = self.client
        if c is None or not self.connected:
            return False
        try:
            info = c.publish(topic, payload, qos=qos, retain=retain)
            if getattr(info, "rc", 0) != 0:
                self.publish_errors += 1
                return False
            return True
        except Exception:  # noqa: BLE001
            self.publish_errors += 1
            log.debug("mqtt publish failed", exc_info=True)
            return False

    def state_payload(self, snap: Snapshot) -> dict:
        s = summarize(snap)
        info = snap.info
        out = {
            "internet_status": info.internet_status,
            "system_uptime": info.uptime_text,
            "wan_ip": info.wan_ipv4 if self.cfg.expose_wan_ip else None,
            "timestamp": iso(snap.ts),
            "ds_snr_min": s["ds_snr_min"],
            "ds_snr_max": s["ds_snr_max"],
            "ds_snr_avg": s["ds_snr_avg"],
            "ds_power_min": s["ds_power_min"],
            "ds_power_max": s["ds_power_max"],
            "ds_power_avg": s["ds_power_avg"],
            "us_power_min": s["us_power_min"],
            "us_power_max": s["us_power_max"],
            "us_power_avg": s["us_power_avg"],
            "total_uncorrectable": s["total_uncorrectable"],
            "total_correctable": s["total_corrected"],
            "uptime_seconds": info.uptime_seconds,
            "ds_locked": s["ds_locked"],
            "ds_total": s["ds_total"],
            "us_locked": s["us_locked"],
            "us_total": s["us_total"],
            "uncorrectable_1h": None,
            "correctable_1h": None,
            "worst_band": None,
            "internet": info.internet_up,
            "registered": None
            if info.registration is None
            else all(x.complete for x in info.registration),
            "last_restart": iso(info.boot_ts),
            "last_event": None,
            "last_event_attrs": {},
            "reg_complete": None
            if info.registration is None
            else sum(1 for x in info.registration if x.complete),
            "primary_channel": info.primary_downstream,
            "mode": None
            if info.bridge_mode is None
            else ("bridge" if info.bridge_mode else "router"),
            "dhcp_lease_remaining_s": info.dhcp_lease_remaining_s,
            "events_24h": None,
        }
        if self.extras is not None:
            try:
                out.update(self.extras(snap))
            except Exception:  # noqa: BLE001
                log.debug("mqtt extras failed", exc_info=True)
        return out

    @staticmethod
    def channels_payload(snap: Snapshot) -> dict:
        ch = {}
        for c in snap.downstream:
            ch[f"ds_{c.channel_id}_snr"] = c.snr_db
            ch[f"ds_{c.channel_id}_power"] = c.power_dbmv
        for c in snap.upstream:
            ch[f"us_{c.channel_id}_power"] = c.power_dbmv
        return ch

    def publish(self, result: PollResult) -> None:
        with self._lock:
            if result.ok:
                self._last_success = iso(result.ts)
            status = {
                "reachable": bool(result.ok),
                "reason": result.reason,
                "last_success": self._last_success,
            }
            if not result.ok:
                self._pub(f"{self.d}/status", json.dumps(status), qos=1, retain=True)
                return
            snap = result.snapshot
            if snap is None:
                return
            self._pub(f"{self.d}/status", json.dumps(status), qos=1, retain=True)
            channels = (
                tuple((c.channel_id, c.index) for c in snap.downstream),
                tuple((c.channel_id, c.index) for c in snap.upstream),
            )
            self._channels = channels
            self._identity = _identity(snap.info)
            if self.connected and self._discovered != (channels, self._identity):
                self._send_discovery()
            state = json.dumps(self.state_payload(snap))
            chans = json.dumps(self.channels_payload(snap))
            self._last_state = (state, chans)
            self._pub(f"{self.d}/state", state, qos=0, retain=False)
            self._pub(f"{self.d}/channels", chans, qos=0, retain=False)
