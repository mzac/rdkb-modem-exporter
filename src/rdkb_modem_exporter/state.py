"""Thread-safe shared state: the latest snapshot and the poller's health."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from rdkb_modem_exporter.models import REASONS, PollResult, Snapshot

REQUEST_BUCKETS = (0.5, 1, 2, 5, 10, 20, 30, 60, 120)
PAGES = ("login", "stats", "logout", "keepalive")


@dataclass
class StateView:
    started: float
    snapshot: Snapshot | None
    up: bool
    last_attempt: float | None
    last_success: float | None
    last_reason: str
    last_detail: str
    last_duration_s: float | None
    consecutive_failures: int
    next_poll: float | None
    backoff_until: float | None
    scrapes: dict
    scrape_errors: dict
    logins: dict
    parse_warnings: int
    heartbeat: float
    poller_alive: bool
    mqtt_connected: bool
    mqtt_publish_errors: int
    db_ok: bool
    db_write_errors: int
    db_size_bytes: int | None
    last_failure_since: float | None = None
    backoff_seconds: float = 0.0
    circuit_open: bool = False
    requests: dict = field(default_factory=dict)  # page -> {buckets, sum, count, timeouts}


@dataclass
class State:
    clock: object = time.time
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self.started = self.clock()
        self._snapshot: Snapshot | None = None
        self._up = False
        self._last_attempt: float | None = None
        self._last_success: float | None = None
        self._last_reason = ""
        self._last_detail = ""
        self._last_duration: float | None = None
        self._failures = 0
        self._failure_since: float | None = None
        self._next_poll: float | None = None
        self._backoff_until: float | None = None
        self._scrapes = {"success": 0, "error": 0}
        self._errors = {r: 0 for r in REASONS}
        self._logins = {"success": 0, "rejected": 0, "error": 0}
        self._warn = 0
        self._heartbeat = self.clock()
        self._poller_alive = False
        self._mqtt_connected = False
        self._mqtt_errors = 0
        self._db_ok = True
        self._db_errors = 0
        self._db_size: int | None = None
        self._backoff_seconds = 0.0
        self._circuit_open = False
        self._requests = {
            p: {"buckets": [0] * len(REQUEST_BUCKETS), "sum": 0.0, "count": 0, "timeouts": 0}
            for p in PAGES
        }

    def observe_request(self, page: str, seconds: float, timed_out: bool = False) -> None:
        with self._lock:
            r = self._requests.setdefault(
                page,
                {"buckets": [0] * len(REQUEST_BUCKETS), "sum": 0.0, "count": 0, "timeouts": 0},
            )
            r["count"] += 1
            r["sum"] += seconds
            if timed_out:
                r["timeouts"] += 1
            for i, le in enumerate(REQUEST_BUCKETS):
                if seconds <= le:
                    r["buckets"][i] += 1

    def update(self, result: PollResult) -> None:
        with self._lock:
            self._last_attempt = result.ts
            self._last_duration = result.duration_s
            if result.ok and result.snapshot is not None:
                self._snapshot = result.snapshot
                self._up = True
                self._last_success = result.ts
                self._last_reason = ""
                self._last_detail = ""
                self._failures = 0
                self._failure_since = None
                self._scrapes["success"] += 1
                self._warn = len(result.snapshot.warnings)
            else:
                self._up = False
                self._last_reason = result.reason
                self._last_detail = result.detail
                if self._failures == 0:
                    self._failure_since = result.ts
                self._failures += 1
                self._scrapes["error"] += 1
                self._errors[result.reason if result.reason in self._errors else "internal"] += 1

    def set_logins(self, logins: dict) -> None:
        with self._lock:
            self._logins = dict(logins)

    def set_schedule(
        self,
        next_poll: float | None,
        backoff_until: float | None,
        backoff_seconds: float = 0.0,
        circuit_open: bool = False,
    ) -> None:
        with self._lock:
            self._next_poll = next_poll
            self._backoff_until = backoff_until
            self._backoff_seconds = backoff_seconds
            self._circuit_open = circuit_open

    def beat(self) -> None:
        with self._lock:
            self._heartbeat = self.clock()

    def set_poller_alive(self, alive: bool) -> None:
        with self._lock:
            self._poller_alive = alive

    def set_mqtt(self, connected: bool, errors: int) -> None:
        with self._lock:
            self._mqtt_connected = connected
            self._mqtt_errors = errors

    def set_db(self, ok: bool, write_errors: int, size: int | None) -> None:
        with self._lock:
            self._db_ok = ok
            self._db_errors = write_errors
            self._db_size = size

    def view(self) -> StateView:
        with self._lock:
            return StateView(
                started=self.started,
                snapshot=self._snapshot,
                up=self._up,
                last_attempt=self._last_attempt,
                last_success=self._last_success,
                last_reason=self._last_reason,
                last_detail=self._last_detail,
                last_duration_s=self._last_duration,
                consecutive_failures=self._failures,
                next_poll=self._next_poll,
                backoff_until=self._backoff_until,
                scrapes=dict(self._scrapes),
                scrape_errors=dict(self._errors),
                logins=dict(self._logins),
                parse_warnings=self._warn,
                heartbeat=self._heartbeat,
                poller_alive=self._poller_alive,
                mqtt_connected=self._mqtt_connected,
                mqtt_publish_errors=self._mqtt_errors,
                db_ok=self._db_ok,
                db_write_errors=self._db_errors,
                db_size_bytes=self._db_size,
                last_failure_since=self._failure_since,
                backoff_seconds=self._backoff_seconds,
                circuit_open=self._circuit_open,
                requests={
                    p: {**r, "buckets": list(r["buckets"])} for p, r in self._requests.items()
                },
            )
