"""Wires everything together and runs the service."""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Mapping

from rdkb_modem_exporter import __version__, addon, api
from rdkb_modem_exporter.client import ModemClient
from rdkb_modem_exporter.config import Config, ConfigError
from rdkb_modem_exporter.events import title_of
from rdkb_modem_exporter.httpd import Context, Server
from rdkb_modem_exporter.logging_setup import setup_logging
from rdkb_modem_exporter.metrics import build_registry
from rdkb_modem_exporter.models import Snapshot
from rdkb_modem_exporter.poller import Poller
from rdkb_modem_exporter.state import State
from rdkb_modem_exporter.storage import Storage, StorageError

log = logging.getLogger(__name__)


class App:
    def __init__(
        self, cfg: Config, client=None, mqtt_factory=None, clock=time.time, run_poller: bool = True
    ):
        self.cfg = cfg
        self.clock = clock
        self.run_poller = run_poller
        self.stop_event = threading.Event()
        self.state = State(clock)
        self.storage: Storage | None = None
        if cfg.history_enabled:
            self.storage = Storage(
                cfg.data_dir,
                retention_days=cfg.retention_days,
                db_max_mb=cfg.db_max_mb,
                poll_interval=cfg.poll_interval,
                clock=clock,
            )
        self.client = client or ModemClient(cfg, observer=self._observe_request)
        self.mqtt = None
        if cfg.mqtt_enabled:
            from rdkb_modem_exporter.mqtt import MqttPublisher

            self.mqtt = MqttPublisher(cfg, mqtt_factory)
            self.mqtt.extras = self._mqtt_extras
        self.poller = Poller(
            cfg, self.client, self.state, self.storage, self.mqtt, clock, self.stop_event
        )
        self.registry = build_registry(self.state, cfg, clock)
        self.server: Server | None = None
        self._threads: list[threading.Thread] = []

    def _observe_request(self, page: str, seconds: float, timed_out: bool = False) -> None:
        """Called by the client after every modem request: timing + liveness heartbeat (a
        slow poll must not look like a hung poller)."""
        self.state.observe_request(page, seconds, timed_out)
        self.state.beat()

    def _mqtt_extras(self, snap: Snapshot) -> dict:
        if self.storage is None:
            return {"worst_band": api.build_current(snap, snap.ts, 1)["summary"]["worst_band"]}
        w = self.storage.window_totals(self.clock())
        doc = api.build_current(snap, self.clock(), self.cfg.stale_after, w, {})
        last = self.storage.events(1)
        day = self.storage.events(500, int(self.clock()) - 86400)
        ev = {"events_24h": len(day)}
        if last:
            e = last[0]
            ev["last_event"] = title_of(e["kind"], e["detail"])
            ev["last_event_attrs"] = {"kind": e["kind"], "severity": e["severity"], "ts": e["ts"]}
        return {
            **ev,
            "uncorrectable_1h": w["1h"]["uncorrectable"],
            "correctable_1h": w["1h"]["corrected"],
            "worst_band": doc["summary"]["worst_band"],
        }

    @property
    def port(self) -> int:
        return self.server.server_address[1] if self.server else 0

    def start(self) -> None:
        if self.storage is not None:
            self.storage.open()  # StorageError -> caller exits 2
            self.storage.add_event("app_start", __version__)
            self.storage.maintain(force=True)
            self.state.set_db(True, 0, self.storage.db_info()["size_bytes"])
        ctx = Context(self.cfg, self.state, self.registry, self.storage, self.clock)
        self.server = Server(
            (self.cfg.listen_addr, self.cfg.listen_port),
            ctx,
            "metrics" if self.cfg.metrics_only else "main",
        )
        self.ingress: Server | None = None
        if self.cfg.ingress_port:
            self.ingress = Server((self.cfg.listen_addr, self.cfg.ingress_port), ctx, "ingress")
        if self.mqtt is not None:
            self.mqtt.start()
        targets = [("http", self.server.serve_forever)]
        if self.ingress is not None:
            targets.append(("ingress", self.ingress.serve_forever))
        if self.run_poller:
            targets.insert(0, ("poller", self.poller.run))
        for name, target in targets:
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        log.info("listening on %s:%d", self.cfg.listen_addr, self.port)
        if self.ingress is not None:
            log.info("ingress on %s:%d", self.cfg.listen_addr, self.ingress.server_address[1])

    def stop(self) -> None:
        self.stop_event.set()
        poller_thread = next((t for t in self._threads if t.name == "poller"), None)
        joined = True
        if poller_thread is not None:
            poller_thread.join(10)
            joined = not poller_thread.is_alive()
        if joined and self.cfg.session_mode == "reuse":
            self.client.logout(timeout=2)
        if self.mqtt is not None:
            self.mqtt.stop()
        for srv in (self.server, self.ingress):
            if srv is not None:
                srv.shutdown()
                srv.server_close()
        if self.storage is not None and joined:
            self.storage.close()
        log.info("stopped")


def run_serve(environ: Mapping[str, str]) -> int:
    import sys

    try:
        cfg = Config.from_env(environ)
    except ConfigError as e:
        for line in e.errors:
            print(f"config error: {line}", file=sys.stderr)
        return 2
    # started as root (Home Assistant add-on: /data is root's): own the data dir, become uid 10001
    addon.drop_privileges(cfg.data_dir)
    setup_logging(cfg.log_level, cfg.log_format)
    addon.flush_notes()
    log.info("rdkb-modem-exporter %s starting, config: %r", __version__, cfg)
    for w in cfg.config_warnings:
        log.warning("%s", w)
    if cfg.modem_url.startswith("https") and not cfg.modem_tls_verify:
        log.info("TLS certificate verification for the modem is OFF (MODEM_TLS_VERIFY=false)")
    app = App(cfg)
    try:
        app.start()
    except StorageError as e:
        log.error("%s", e)
        return 2
    except OSError as e:
        log.error("cannot start the HTTP server on %s:%d: %s", cfg.listen_addr, cfg.listen_port, e)
        return 1
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    log.info("shutting down")
    app.stop()
    return 0
