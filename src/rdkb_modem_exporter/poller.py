"""The poller thread: the ONLY code that ever talks to the modem."""

from __future__ import annotations

import logging
import random
import threading
import time
from pathlib import Path

from rdkb_modem_exporter.client import AccessDenied, LoginRejected, ModemClient, ModemError
from rdkb_modem_exporter.config import Config
from rdkb_modem_exporter.events import severity_of
from rdkb_modem_exporter.models import ModemInfo, PollResult, Snapshot, summarize
from rdkb_modem_exporter.pages import PAGES, parse_page
from rdkb_modem_exporter.parser import NoChannelTables, ParseError, parse_network_setup
from rdkb_modem_exporter.sanitize import SanitizeAbort, sanitize_html
from rdkb_modem_exporter.state import State

log = logging.getLogger(__name__)

SLICE = 5.0
OVERRUN_DELAY = 5.0
# the modem itself looks unhealthy (overloaded, rebooting, down): back off exponentially
UNHEALTHY = frozenset({"unreachable", "timeout", "http_error"})


def backoff_seconds(n: int) -> int:
    """Wait after the n-th consecutive rejected login: 5, 10, 20, 40, 60 min (capped)."""
    return min(3600, 300 * 2 ** (n - 1))


class Poller:
    def __init__(
        self,
        cfg: Config,
        client: ModemClient,
        state: State,
        storage=None,
        mqtt=None,
        clock=time.time,
        stop: threading.Event | None = None,
        wait=None,
        rng: random.Random | None = None,
    ):
        self.cfg = cfg
        self.client = client
        self.state = state
        self.storage = storage
        self.mqtt = mqtt
        self.clock = clock
        self.stop = stop or threading.Event()
        self._wait = wait or self.stop.wait
        self.rejections = 0
        self.backoff_until: float | None = None
        self.next_poll: float = 0.0
        self._last_warnings: tuple[str, ...] | None = None
        self.rng = rng or random.Random()  # noqa: S311 - schedule jitter, not security
        self._poll_lock = threading.Lock()
        self.unhealthy = 0  # consecutive polls where the modem itself failed
        self.circuit_open = False
        self._ext: dict[str, dict] = {}  # page -> {last_attempt, last_success, ok, error, data}
        self._ext_denied: dict[str, float] = {}
        self.delay = float(cfg.poll_interval)

    # ---------------------------------------------------------------------------------
    def run(self) -> None:
        self.state.set_poller_alive(True)
        try:
            self.next_poll = self.clock()
            while not self.stop.is_set():
                try:
                    self.step()
                except Exception:  # noqa: BLE001 - the thread must never die (Docker
                    # does not restart an unhealthy container: it would serve stale data)
                    log.exception("poller error")
                    self._wait(SLICE)
        finally:
            self.state.set_poller_alive(False)

    def step(self) -> None:
        """One turn of the loop: heartbeat, then sleep a slice or poll."""
        self.state.beat()
        now = self.clock()
        if self.backoff_until is not None:
            if now < self.backoff_until:
                self._wait(min(SLICE, self.backoff_until - now))
                return
            self.backoff_until = None
            self.state.set_schedule(
                self.next_poll, None, self.delay if self.unhealthy else 0.0, self.circuit_open
            )
        if now < self.next_poll:
            self._wait(min(SLICE, self.next_poll - now))
            return
        if self.cfg.session_mode == "reuse" and not self.client.has_session():
            wait = self.client.login_wait()
            if wait > 0:  # at most one login per MODEM_LOGIN_MIN_INTERVAL
                self.next_poll = now + wait
                self._wait(min(SLICE, wait))
                return
        self.poll_once()

    def next_delay(self, result: PollResult) -> float:
        """Seconds from the start of this poll to the next one (backoff + jitter)."""
        cfg = self.cfg
        interval = float(cfg.poll_interval)
        if not result.ok and result.reason in UNHEALTHY:
            self.unhealthy += 1
            n = self.unhealthy
            if n >= cfg.breaker_threshold:
                delay = max(interval, float(cfg.backoff_max))
                if not self.circuit_open:
                    self.circuit_open = True
                    log.warning(
                        "modem looks overloaded or down (%d failed polls in a row, last: %s): "
                        "pausing to one poll every %d s until it answers",
                        n,
                        result.reason,
                        delay,
                    )
            else:
                delay = max(interval, min(float(cfg.backoff_max), interval * 2**n))
        else:
            if self.circuit_open:
                self.circuit_open = False
                log.info("modem answers again: polling at the normal interval")
            self.unhealthy = 0
            delay = interval
        j = cfg.poll_jitter_pct / 100.0
        if j:
            delay *= 1 + self.rng.uniform(-j, j)
        self.delay = delay
        return delay

    # ---------------------------------------------------------------------------------
    def poll_once(self) -> PollResult | None:
        """One poll. A second concurrent call returns None: polls never overlap."""
        if not self._poll_lock.acquire(blocking=False):
            return None
        try:
            return self._poll_once()
        finally:
            self._poll_lock.release()

    def _poll_once(self) -> PollResult:
        t0 = self.clock()
        result = self._fetch(t0)
        t1 = self.clock()
        result = PollResult(
            result.ts,
            result.ok,
            result.reason,
            result.detail,
            max(0.0, t1 - t0),
            result.logged_in,
            result.snapshot,
        )
        self._after(result)
        self.next_poll = t0 + self.next_delay(result)
        if t1 >= self.next_poll:
            self.next_poll = t1 + OVERRUN_DELAY
        self._extended_slot(result)
        in_backoff = self.unhealthy > 0
        self.state.set_schedule(
            self.next_poll,
            self.backoff_until,
            self.delay if in_backoff else 0.0,
            self.circuit_open,
        )
        return result

    def _extended_slot(self, result: PollResult) -> None:
        """At most ONE extra page request per cycle, only after a healthy stats poll. It never
        logs in, never fails the poll and is skipped when the next poll is near."""
        cfg = self.cfg
        if not cfg.extended_stats or not result.ok or result.logged_in:
            return
        now = self.clock()
        if self.circuit_open or self.unhealthy or result.duration_s >= 20:
            return
        if self.next_poll - now < 30 or not self.client.has_session():
            return
        enabled = [p for p in PAGES if not cfg.extended_pages or p.name in cfg.extended_pages]
        best, best_due = None, 1.0
        for p in enabled:
            st = self._ext.get(p.name, {})
            every = max(p.interval, cfg.extended_interval)
            if now < self._ext_denied.get(p.name, 0):
                continue
            due = (now - st.get("last_attempt", 0)) / every if st else 1e9
            if due >= best_due:
                best, best_due = p, due
        if best is None:
            return
        st = self._ext.setdefault(best.name, {})
        st["last_attempt"] = now
        try:
            html = self.client.fetch_page(best.path, best.name, best.timeout)
            data = parse_page(best.name, html, cfg.expose_wan_ip)
            st.update(ok=data is not None, error="" if data is not None else "unexpected_page")
            if data is not None:
                st.update(last_success=now, data=data)
        except AccessDenied:
            self._ext_denied[best.name] = now + 86400  # retried daily
            st.update(ok=False, error="access_denied")
        except ModemError as e:
            st.update(ok=False, error=e.reason)
            if e.reason == "unreachable":
                self.client.drop_session()
        except Exception:  # noqa: BLE001
            log.debug("extended page failed", exc_info=True)
            st.update(ok=False, error="internal")
        self.state.set_extended(
            {n: s["data"] for n, s in self._ext.items() if s.get("data") and s.get("ok")},
            {
                n: {
                    "ok": s.get("ok"),
                    "error": s.get("error", ""),
                    "last_success": s.get("last_success"),
                    "last_attempt": s.get("last_attempt"),
                }
                for n, s in self._ext.items()
            },
        )

    def _fetch(self, t0: float) -> PollResult:
        html = ""
        try:
            html, logged_in = self.client.fetch_stats_html()
            self.rejections = 0
            res = parse_network_setup(html, self.cfg.expose_wan_ip)
            snap = Snapshot(t0, res.info or ModemInfo(), res.downstream, res.upstream, res.warnings)
            return PollResult(t0, True, snapshot=snap, logged_in=logged_in)
        except LoginRejected as e:
            self.rejections += 1
            wait = backoff_seconds(self.rejections)
            self.backoff_until = self.clock() + wait
            self.client.drop_session()
            if self.rejections == 1:
                log.error("modem rejected the login: %s (backing off %d s)", e.detail, wait)
            else:
                log.warning(
                    "modem rejected the login again (%d): backing off %d s", self.rejections, wait
                )
            return PollResult(t0, False, e.reason, e.detail, logged_in=e.logged_in)
        except ModemError as e:
            if e.reason == "unreachable":
                self.client.drop_session()  # a rebooted modem forgot our session
            # a slow modem (timeout / 5xx) still knows us: keep the session, never re-login
            return PollResult(t0, False, e.reason, e.detail, logged_in=e.logged_in)
        except ParseError as e:
            reason = "unexpected_page" if isinstance(e, NoChannelTables) else "parse_error"
            log.warning("cannot parse the modem page: %s", e)
            self._debug_dump(html)
            return PollResult(t0, False, reason, str(e)[:200])
        except Exception as e:  # noqa: BLE001 - the loop must survive anything
            log.exception("internal error while polling")
            return PollResult(t0, False, "internal", type(e).__name__)

    def _debug_dump(self, html: str) -> None:
        if not (self.cfg.debug_save_html and html):
            return
        try:
            out, _ = sanitize_html(html, [self.cfg.modem_password, self.cfg.mqtt_password])
            d = Path(self.cfg.data_dir) / "debug"
            d.mkdir(parents=True, exist_ok=True)
            (d / "last_parse_failure.html").write_text(out, encoding="utf-8")
        except (OSError, SanitizeAbort) as e:
            log.warning("could not save the debug page: %s", type(e).__name__)

    # ---------------------------------------------------------------------------------
    def _after(self, result: PollResult) -> None:
        prev_failures = self.state.view().consecutive_failures
        prev_since = self.state.view().last_failure_since
        self.state.update(result)
        self.state.set_logins(self.client.login_results)
        self._log(result, prev_failures, prev_since)
        events: list = []
        if self.storage is not None:
            try:
                events = self.storage.record(result)
                self.storage.maintain()
                self.state.set_db(
                    True, self.storage.write_errors, self.storage.db_info()["size_bytes"]
                )
            except Exception:  # noqa: BLE001
                log.exception("storage failure")
        for kind, detail in events:
            log.info("event %s %s", kind, detail)
        self.state.add_events([(k, severity_of(k, d)) for k, d in events])
        if self.mqtt is not None:
            try:
                self.mqtt.publish(result)
                self.state.set_mqtt(self.mqtt.connected, self.mqtt.publish_errors)
            except Exception:  # noqa: BLE001
                log.exception("mqtt failure")

    def _log(self, result: PollResult, prev_failures: int, prev_since) -> None:
        if result.ok and result.snapshot is not None:
            snap = result.snapshot
            if prev_failures:
                since = prev_since or result.ts
                log.info(
                    "modem reachable again after %d s (%d failed polls)",
                    result.ts - since,
                    prev_failures,
                )
            if snap.warnings != self._last_warnings and snap.warnings:
                log.warning("parser warnings: %s", "; ".join(snap.warnings))
            self._last_warnings = snap.warnings
            s = summarize(snap)
            snr = (
                f"{s['ds_snr_min']}-{s['ds_snr_max']} dB" if s["ds_snr_min"] is not None else "n/a"
            )
            log.info(
                "poll ok in %.1fs: ds %d/%d locked, snr %s, us %d/%d",
                result.duration_s,
                s["ds_locked"],
                s["ds_total"],
                snr,
                s["us_locked"],
                s["us_total"],
            )
            return
        n = prev_failures + 1
        if prev_failures == 0 and result.reason != "login_rejected":
            log.warning("poll failed: %s %s", result.reason, result.detail)
        elif n % 10 == 0:
            log.info("modem still failing (%d polls): %s", n, result.reason)
