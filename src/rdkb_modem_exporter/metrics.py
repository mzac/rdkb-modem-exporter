"""Prometheus exposition: one custom collector reading State at scrape time (no modem access)."""

from __future__ import annotations

import time

from prometheus_client import CollectorRegistry, ProcessCollector, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, HistogramMetricFamily

from rdkb_modem_exporter import __version__
from rdkb_modem_exporter.config import Config
from rdkb_modem_exporter.models import REASONS, summarize
from rdkb_modem_exporter.state import REQUEST_BUCKETS, State

P = "rdkb_modem_"
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _g(name, doc, labels=()):
    return GaugeMetricFamily(P + name, doc, labels=list(labels))


class ModemCollector:
    def __init__(self, state: State, cfg: Config, clock=time.time):
        self.state = state
        self.cfg = cfg
        self.clock = clock

    def describe(self):  # unchecked collector: no registration-time collect()
        return []

    def collect(self):  # noqa: C901 - one flat list of families is the clearest form
        v = self.state.view()
        cfg = self.cfg
        now = self.clock()

        info = _g("exporter_build_info", "Version of rdkb_modem_exporter.", ["version"])
        info.add_metric([__version__], 1)
        yield info

        up = _g(
            "up",
            "1 if the last poll of the modem succeeded, 0 if it failed (or none finished yet).",
        )
        up.add_metric([], 1 if v.up else 0)
        yield up
        if v.last_attempt is not None:
            g = _g(
                "last_scrape_timestamp_seconds",
                "Unix time of the last poll attempt (absent before the first).",
            )
            g.add_metric([], v.last_attempt)
            yield g
        if v.last_success is not None:
            g = _g(
                "last_scrape_success_timestamp_seconds",
                "Unix time of the last successful poll (absent until one succeeds).",
            )
            g.add_metric([], v.last_success)
            yield g
        if v.last_duration_s is not None:
            g = _g("scrape_duration_seconds", "Duration of the last poll (login, fetch and parse).")
            g.add_metric([], v.last_duration_s)
            yield g
        c = CounterMetricFamily(P + "scrapes", "Polls of the modem since start.", labels=["result"])
        for r in ("success", "error"):
            c.add_metric([r], v.scrapes.get(r, 0))
        yield c
        c = CounterMetricFamily(P + "scrape_errors", "Failed polls by reason.", labels=["reason"])
        for r in REASONS:
            c.add_metric([r], v.scrape_errors.get(r, 0))
        yield c
        c = CounterMetricFamily(
            P + "logins", "Login attempts made to the modem.", labels=["result"]
        )
        for r in ("success", "rejected", "error"):
            c.add_metric([r], v.logins.get(r, 0))
        yield c
        g = _g("consecutive_failures", "Consecutive failed polls (0 after a success).")
        g.add_metric([], v.consecutive_failures)
        yield g
        g = _g(
            "backoff_seconds",
            "Current delay between polls while backing off after failures (0 = normal).",
        )
        g.add_metric([], v.backoff_seconds)
        yield g
        g = _g(
            "circuit_open",
            "1 while polls are paused (modem looks overloaded or down).",
        )
        g.add_metric([], 1 if v.circuit_open else 0)
        yield g
        h = HistogramMetricFamily(
            P + "request_duration_seconds",
            "Duration of HTTP requests to the modem, by page.",
            labels=["page"],
        )
        c = CounterMetricFamily(
            P + "request_timeouts",
            "Requests to the modem that timed out, by page.",
            labels=["page"],
        )
        for page, r in sorted(v.requests.items()):
            buckets = []
            for le, n in zip(REQUEST_BUCKETS, r["buckets"], strict=True):
                buckets.append((str(float(le)), n))
            buckets.append(("+Inf", r["count"]))
            h.add_metric([page], buckets, r["sum"])
            c.add_metric([page], r["timeouts"])
        yield h
        yield c
        g = _g("parse_warnings", "Parser warnings in the last successful poll.")
        g.add_metric([], v.parse_warnings)
        yield g
        g = _g("poll_interval_seconds", "Configured poll interval.")
        g.add_metric([], cfg.poll_interval)
        yield g

        snap = v.snapshot
        if snap is not None and now - snap.ts <= cfg.stale_after:
            yield from self._snapshot_families(snap)

        c = CounterMetricFamily(
            P + "reboots", "Modem restarts (uptime reset) seen by this process since start."
        )
        c.add_metric([], v.reboots)
        yield c
        c = CounterMetricFamily(
            P + "events",
            "Derived events since this process started, by kind and severity.",
            labels=["kind", "severity"],
        )
        for (kind, sev), n in sorted(v.event_counts.items()):
            c.add_metric([kind, sev], n)
        yield c

        g = _g("mqtt_enabled", "1 if MQTT publishing is configured.")
        g.add_metric([], 1 if cfg.mqtt_enabled else 0)
        yield g
        if cfg.mqtt_enabled:
            g = _g(
                "mqtt_connected",
                "1 if connected to the MQTT broker (only emitted when MQTT is enabled).",
            )
            g.add_metric([], 1 if v.mqtt_connected else 0)
            yield g
            c = CounterMetricFamily(
                P + "mqtt_publish_errors", "MQTT publishes that failed (only when enabled)."
            )
            c.add_metric([], v.mqtt_publish_errors)
            yield c
        if cfg.history_enabled:
            if v.db_size_bytes is not None:
                g = _g(
                    "db_size_bytes",
                    "Size of the SQLite history file (only when history is enabled).",
                )
                g.add_metric([], v.db_size_bytes)
                yield g
            c = CounterMetricFamily(P + "db_write_errors", "Failed writes to the history database.")
            c.add_metric([], v.db_write_errors)
            yield c

    def _snapshot_families(self, snap):
        v = self.state.view()
        info = snap.info
        s = summarize(snap)
        g = _g(
            "info",
            "Modem identification read from the status page.",
            ["vendor", "model", "product_type", "firmware", "hardware_version"],
        )
        g.add_metric(
            [
                info.vendor or "",
                info.model or "",
                info.product_type or "",
                info.firmware or "",
                info.hardware_version or "",
            ],
            1,
        )
        yield g
        if info.internet_up is not None:
            g = _g("internet_up", "1 if the modem reports its Internet connection as active.")
            g.add_metric([], 1 if info.internet_up else 0)
            yield g
        if info.uptime_seconds is not None:
            g = _g("uptime_seconds", "Modem uptime as reported by the modem.")
            g.add_metric([], info.uptime_seconds)
            yield g
        ext = v.extended
        mem = (ext.get("hardware") or {}).get("memory") or {}
        if mem:
            g = _g("memory_bytes", "Modem memory by kind (hardware page).", ["kind"])
            for k, n in sorted(mem.items()):
                g.add_metric([k], n)
            yield g
        ports = (ext.get("lan") or {}).get("ports") or []
        if ports:
            g = _g("lan_port_up", "1 if the Ethernet port has a link.", ["port"])
            for p in ports:
                g.add_metric([str(p["port"])], 1 if p["up"] else 0)
            yield g
            g = _g("lan_port_speed_bits_per_second", "Negotiated Ethernet speed.", ["port"])
            for p in ports:
                if p.get("speed_bps") is not None:
                    g.add_metric([str(p["port"])], p["speed_bps"])
            yield g
        conn = ext.get("connection_status") or {}
        if "lan_clients" in conn:
            g = _g("lan_clients", "Clients the modem lists on the LAN.")
            g.add_metric([], conn["lan_clients"])
            yield g
        if v.pages:
            g = _g("page_up", "1 if the last read of the extended page worked.", ["page"])
            g2 = _g(
                "page_last_success_timestamp_seconds",
                "Unix time of the last good read of the extended page.",
                ["page"],
            )
            for name, pg in sorted(v.pages.items()):
                g.add_metric([name], 1 if pg.get("ok") else 0)
                if pg.get("last_success"):
                    g2.add_metric([name], pg["last_success"])
            yield g
            yield g2
        if info.boot_ts is not None:
            g = _g(
                "boot_timestamp_seconds",
                "Unix time the modem booted (now minus uptime, held steady against jitter).",
            )
            g.add_metric([], info.boot_ts)
            yield g
        if info.registration is not None:
            g = _g("cm_registered", "1 if all seven registration steps are complete.")
            g.add_metric([], 1 if all(x.complete for x in info.registration) else 0)
            yield g
            g = _g("cm_init_step_complete", "1 if the registration step is Complete.", ["step"])
            for x in info.registration:
                g.add_metric([x.key], 1 if x.complete else 0)
            yield g
        if info.primary_downstream is not None:
            g = _g("primary_downstream_channel", "Channel ID of the primary downstream channel.")
            g.add_metric([], info.primary_downstream)
            yield g
        if info.dhcp_lease_remaining_s is not None:
            g = _g("dhcp_lease_remaining_seconds", "Time left on the WAN DHCP lease.", ["family"])
            g.add_metric(["4"], info.dhcp_lease_remaining_s)
            yield g
        if info.bridge_mode is not None:
            g = _g("bridge_mode", "1 if the modem reports bridge mode.")
            g.add_metric([], 1 if info.bridge_mode else 0)
            yield g
        for name, doc, key in (
            ("downstream_channels", "Downstream channels listed by the modem.", "ds_total"),
            ("downstream_channels_locked", "Downstream channels in state Locked.", "ds_locked"),
            ("upstream_channels", "Upstream channels listed by the modem.", "us_total"),
            ("upstream_channels_locked", "Upstream channels in state Locked.", "us_locked"),
        ):
            g = _g(name, doc)
            g.add_metric([], s[key])
            yield g

        ds_info = _g(
            "downstream_channel_info",
            "Downstream channel modulation and type.",
            ["channel", "modulation", "type"],
        )
        ds_lock = _g("downstream_locked", "1 if the downstream channel is locked.", ["channel"])
        ds_freq = _g(
            "downstream_frequency_hertz", "Downstream channel centre frequency.", ["channel"]
        )
        ds_snr = _g(
            "downstream_snr_db", "Downstream signal-to-noise ratio (MER) in dB.", ["channel"]
        )
        ds_pwr = _g("downstream_power_dbmv", "Downstream received power in dBmV.", ["channel"])
        cw = CounterMetricFamily(
            P + "downstream_codewords",
            "Codewords counted by the modem since its last reset, per downstream channel.",
            labels=["channel", "state"],
        )
        for ch in snap.downstream:
            k = str(ch.channel_id)
            ds_info.add_metric([k, ch.modulation, ch.kind], 1)
            if ch.locked is not None:
                ds_lock.add_metric([k], 1 if ch.locked else 0)
            if ch.frequency_hz is not None:
                ds_freq.add_metric([k], ch.frequency_hz)
            if ch.snr_db is not None:
                ds_snr.add_metric([k], ch.snr_db)
            if ch.power_dbmv is not None:
                ds_pwr.add_metric([k], ch.power_dbmv)
            for state, val in (
                ("unerrored", ch.unerrored),
                ("corrected", ch.corrected),
                ("uncorrectable", ch.uncorrectable),
            ):
                if val is not None:
                    cw.add_metric([k, state], val)
        yield from (ds_info, ds_lock, ds_freq, ds_snr, ds_pwr, cw)

        us_info = _g(
            "upstream_channel_info",
            "Upstream channel modulation and type.",
            ["channel", "modulation", "channel_type", "type"],
        )
        us_lock = _g("upstream_locked", "1 if the upstream channel is locked.", ["channel"])
        us_freq = _g("upstream_frequency_hertz", "Upstream channel centre frequency.", ["channel"])
        us_pwr = _g("upstream_power_dbmv", "Upstream transmit power in dBmV.", ["channel"])
        us_sym = _g(
            "upstream_symbol_rate",
            "Upstream symbol rate as reported by the modem (ksym/s).",
            ["channel"],
        )
        for ch in snap.upstream:
            k = str(ch.channel_id)
            us_info.add_metric([k, ch.modulation, ch.channel_type, ch.kind], 1)
            if ch.locked is not None:
                us_lock.add_metric([k], 1 if ch.locked else 0)
            if ch.frequency_hz is not None:
                us_freq.add_metric([k], ch.frequency_hz)
            if ch.power_dbmv is not None:
                us_pwr.add_metric([k], ch.power_dbmv)
            if ch.symbol_rate is not None:
                us_sym.add_metric([k], ch.symbol_rate)
        yield from (us_info, us_lock, us_freq, us_pwr, us_sym)


def build_registry(state: State, cfg: Config, clock=time.time) -> CollectorRegistry:
    reg = CollectorRegistry()
    reg.register(ModemCollector(state, cfg, clock))
    ProcessCollector(registry=reg)
    return reg


def render(registry: CollectorRegistry) -> bytes:
    return generate_latest(registry)
