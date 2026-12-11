"""SQLite history: one writer (the poller thread), read-only connections per HTTP request."""

from __future__ import annotations

import logging
import math
import sqlite3
import time
from pathlib import Path

from rdkb_modem_exporter import thresholds as th
from rdkb_modem_exporter.events import severity_of
from rdkb_modem_exporter.models import PollResult

log = logging.getLogger(__name__)

SCHEMA_VERSION = 2
DAY = 86400
WRAP32 = 1 << 32
# deltas are kept across a gap (backoff, outage) as long as the modem did not reboot
DELTA_MAX_GAP = 2 * 3600
# tables new in schema 2 (also created when a v1 file is opened)
_V2_TABLES = """
CREATE TABLE IF NOT EXISTS ext_sample (ts INTEGER NOT NULL, key TEXT NOT NULL, value REAL,
  PRIMARY KEY (ts, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS modem_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe TEXT UNIQUE NOT NULL, log TEXT NOT NULL,
  ts_modem TEXT, ts_utc INTEGER, level TEXT, message TEXT, type TEXT NOT NULL DEFAULT 'other',
  self INTEGER NOT NULL DEFAULT 0, baseline INTEGER NOT NULL DEFAULT 0, first_seen INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS modem_log_ts ON modem_log(ts_utc);
CREATE TABLE IF NOT EXISTS own_login (ts INTEGER PRIMARY KEY);
"""
_SCHEMA = (
    """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE poll (
  ts INTEGER PRIMARY KEY, ok INTEGER NOT NULL, reason TEXT NOT NULL DEFAULT '',
  duration_ms INTEGER NOT NULL, internet_up INTEGER, uptime_s INTEGER,
  ds_total INTEGER, ds_locked INTEGER, us_total INTEGER, us_locked INTEGER,
  d_corrected INTEGER, d_uncorrectable INTEGER, d_unerrored INTEGER
);
CREATE TABLE ds_sample (
  ts INTEGER NOT NULL, channel INTEGER NOT NULL,
  locked INTEGER, freq_hz INTEGER, snr_db REAL, power_dbmv REAL, modulation TEXT,
  unerrored INTEGER, corrected INTEGER, uncorrectable INTEGER,
  d_unerrored INTEGER, d_corrected INTEGER, d_uncorrectable INTEGER,
  PRIMARY KEY (ts, channel)
) WITHOUT ROWID;
CREATE TABLE us_sample (
  ts INTEGER NOT NULL, channel INTEGER NOT NULL,
  locked INTEGER, freq_hz INTEGER, symbol_rate INTEGER, power_dbmv REAL,
  modulation TEXT, channel_type TEXT,
  PRIMARY KEY (ts, channel)
) WITHOUT ROWID;
CREATE TABLE event (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL,
  severity TEXT NOT NULL DEFAULT 'info', source TEXT NOT NULL DEFAULT 'derived', incident INTEGER
);
CREATE INDEX event_ts ON event(ts);
"""
    + _V2_TABLES
)
_DATA_TABLES = ("poll", "ds_sample", "us_sample", "event", "ext_sample")


def counter_delta(new: int, old: int, same_boot: bool) -> tuple[int | None, bool]:
    """(delta, is_reset). The modem's codeword counters are 32-bit and wrap about daily on
    a busy channel: a wrap within the same boot is a delta, not a reset."""
    if new >= old:
        return new - old, False
    if same_boot and WRAP32 // 2 <= old < WRAP32 and new < WRAP32 // 2:
        return new + WRAP32 - old, False
    return None, True


class StorageError(Exception):
    pass


def _b(v):
    return None if v is None else int(bool(v))


class Storage:
    def __init__(
        self,
        data_dir: str | Path,
        *,
        retention_days: int = 30,
        db_max_mb: float = 256,
        poll_interval: int = 120,
        clock=time.time,
    ):
        self.dir = Path(data_dir)
        self.path = self.dir / "modem.db"
        self.retention_days = retention_days
        self.max_bytes = int(db_max_mb * 1024 * 1024)
        self.poll_interval = poll_interval
        self.clock = clock
        self.write_errors = 0
        self._err_seen: dict[str, float] = {}
        self._con: sqlite3.Connection | None = None
        self._prev_counters: dict[int, tuple[int, int | None, int | None, int | None]] = {}
        self._prev: dict = {"failing": False}
        self._last_maintain = 0.0

    # -- open / schema -----------------------------------------------------------------
    def open(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            probe = self.dir / ".write-test"
            probe.write_text("x")
            probe.unlink()
        except OSError as e:
            raise StorageError(f"data directory {self.dir} is not writable: {e}") from e
        if self.path.exists() and not self._healthy():
            self._move_corrupt()
        new = not self.path.exists()
        con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        if new:
            con.execute("PRAGMA auto_vacuum=INCREMENTAL")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA temp_store=MEMORY")
        con.execute("PRAGMA busy_timeout=5000")
        have = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        if not have:
            con.executescript(_SCHEMA)
            con.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        else:
            self._migrate(con)
        self._con = con
        self._load_prev()

    @staticmethod
    def _migrate(con: sqlite3.Connection) -> None:
        """Bring an older file up to SCHEMA_VERSION (rows are kept)."""
        row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        have = int(row[0]) if row else 1
        if have >= SCHEMA_VERSION:
            return
        con.execute("BEGIN")
        try:
            if have < 2:
                cols = {r[1] for r in con.execute("PRAGMA table_info(event)")}
                for col, ddl in (
                    ("severity", "TEXT NOT NULL DEFAULT 'info'"),
                    ("source", "TEXT NOT NULL DEFAULT 'derived'"),
                    ("incident", "INTEGER"),
                ):
                    if col not in cols:
                        con.execute(f"ALTER TABLE event ADD COLUMN {col} {ddl}")  # noqa: S608
                for stmt in _V2_TABLES.split(";"):
                    if stmt.strip():
                        con.execute(stmt)
            con.execute(
                "INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )
            con.execute("COMMIT")
        except sqlite3.Error:
            con.execute("ROLLBACK")
            raise

    def _healthy(self) -> bool:
        try:
            con = sqlite3.connect(self.path)
            try:
                if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    return False
                row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                return row is not None and int(row[0]) <= SCHEMA_VERSION
            finally:
                con.close()
        except (sqlite3.Error, ValueError, TypeError):
            return False

    def _move_corrupt(self) -> None:
        for old in self.dir.glob("modem.db.corrupt-*"):
            old.unlink(missing_ok=True)
        dest = self.dir / f"modem.db.corrupt-{int(self.clock())}"
        log.error("history database is corrupt or newer than this version: moved to %s", dest)
        self.path.rename(dest)
        for suffix in ("-wal", "-shm"):
            Path(str(self.path) + suffix).unlink(missing_ok=True)

    def close(self) -> None:
        if self._con is not None:
            try:
                self._con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self._con.close()
            self._con = None

    def _load_prev(self) -> None:
        con = self._con
        row = con.execute(
            "SELECT ts, uptime_s, internet_up, ds_locked, us_locked FROM poll "
            "WHERE ok=1 ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        if not row:
            return
        ts = row[0]
        self._prev.update(
            ts=ts,
            uptime_s=row[1],
            internet_up=None if row[2] is None else bool(row[2]),
            ds_locked=row[3],
            us_locked=row[4],
            ds_ids={r[0] for r in con.execute("SELECT channel FROM ds_sample WHERE ts=?", (ts,))},
            us_ids={r[0] for r in con.execute("SELECT channel FROM us_sample WHERE ts=?", (ts,))},
        )
        for ch, u, c, x in con.execute(
            "SELECT channel, unerrored, corrected, uncorrectable FROM ds_sample WHERE ts=?", (ts,)
        ):
            self._prev_counters[ch] = (ts, u, c, x)

    # -- writing -----------------------------------------------------------------------
    def _log_write_error(self, msg: str) -> None:
        self.write_errors += 1
        now = self.clock()
        if now - self._err_seen.get(msg, 0) > 3600:
            self._err_seen[msg] = now
            log.error("history write failed: %s", msg)

    def add_event(
        self, kind: str, detail: str, ts: float | None = None, source: str = "derived"
    ) -> None:
        if self._con is None:
            return
        try:
            t = int(ts if ts is not None else self.clock())
            self._con.execute(
                "INSERT INTO event (ts, kind, detail, severity, source, incident) "
                "VALUES (?,?,?,?,?,?)",
                (t, kind, detail[:300], severity_of(kind, detail), source, t),
            )
        except sqlite3.Error as e:
            self._log_write_error(str(e))

    def record(self, result: PollResult) -> list[tuple[str, str]]:
        """Store one poll (good or bad); returns the events it produced. Never raises."""
        events: list[tuple[str, str]] = []
        try:
            events = self._record(result)
        except sqlite3.Error as e:
            self._log_write_error(str(e))
        return events

    def _record(self, result: PollResult) -> list[tuple[str, str]]:
        con = self._con
        if con is None:
            return []
        ts = int(result.ts)
        events: list[tuple[str, str]] = []
        prev = self._prev
        if not result.ok or result.snapshot is None:
            if not prev.get("failing"):
                events.append(("scrape_failing", result.reason))
            prev["failing"] = True
            con.execute(
                "INSERT OR REPLACE INTO poll (ts, ok, reason, duration_ms) VALUES (?,0,?,?)",
                (ts, result.reason, int(result.duration_s * 1000)),
            )
            self._write_events(ts, events)
            return events

        snap = result.snapshot
        if prev.get("failing"):
            events.append(("scrape_recovered", ""))
        prev["failing"] = False
        info = snap.info
        ds, us = snap.downstream, snap.upstream
        ds_locked = sum(1 for c in ds if c.locked is True)
        us_locked = sum(1 for c in us if c.locked is True)

        # deltas: per counter, across gaps up to DELTA_MAX_GAP, 32-bit wraps accepted
        up = info.uptime_seconds
        prev_up = prev.get("uptime_s")
        same_boot = up is not None and prev_up is not None and up >= prev_up - 60
        reset = False
        rows = []
        sums = {"c": None, "x": None, "u": None}
        for c in ds:
            d: tuple[int | None, ...] = (None, None, None)
            p = self._prev_counters.get(c.channel_id)
            cur = (c.unerrored, c.corrected, c.uncorrectable)
            if p and ts - p[0] <= DELTA_MAX_GAP:
                pairs = [
                    (None, False) if n is None or o is None else counter_delta(n, o, same_boot)
                    for n, o in zip(cur, p[1:], strict=True)
                ]
                d = tuple(v for v, _ in pairs)
                reset |= any(r for _, r in pairs)
            for k, v in zip(("u", "c", "x"), d, strict=True):
                if v is not None:
                    sums[k] = (sums[k] or 0) + v
            rows.append(
                (
                    ts, c.channel_id, _b(c.locked), c.frequency_hz, c.snr_db, c.power_dbmv,
                    c.modulation, c.unerrored, c.corrected, c.uncorrectable, d[0], d[1], d[2],
                )
            )  # fmt: skip
        if reset:
            events.append(("counters_reset", "modem counters went down"))

        # other events
        if up is not None and prev.get("uptime_s") is not None and up < prev["uptime_s"] - 60:
            events.append(("modem_reboot", f"uptime {prev['uptime_s']} -> {up} s"))
        if info.internet_up is not None and prev.get("internet_up") is not None:
            if info.internet_up != prev["internet_up"]:
                events.append(("internet_up" if info.internet_up else "internet_down", ""))
        if prev.get("ds_locked") is not None and prev["ds_locked"] != ds_locked:
            events.append(("ds_locked_changed", f"{prev['ds_locked']} -> {ds_locked}"))
        if prev.get("us_locked") is not None and prev["us_locked"] != us_locked:
            events.append(("us_locked_changed", f"{prev['us_locked']} -> {us_locked}"))
        ds_ids = {c.channel_id for c in ds}
        us_ids = {c.channel_id for c in us}
        for label, new, old in (
            ("downstream", ds_ids, prev.get("ds_ids")),
            ("upstream", us_ids, prev.get("us_ids")),
        ):
            if old is not None and new != old:
                events.append(
                    (
                        "channels_changed",
                        f"{label} added {sorted(new - old)} removed {sorted(old - new)}",
                    )
                )
        wan = info.wan_ipv4
        if wan and prev.get("wan") and wan != prev["wan"]:
            events.append(("wan_ip_changed", f"{prev['wan']} -> {wan}"))
        events += self._derived_events(snap, ts, sums, prev)

        con.execute("BEGIN")
        try:
            con.execute(
                "INSERT OR REPLACE INTO poll VALUES (?,1,'',?,?,?,?,?,?,?,?,?,?)",
                (
                    ts, int(result.duration_s * 1000), _b(info.internet_up), up,
                    len(ds), ds_locked, len(us), us_locked, sums["c"], sums["x"], sums["u"],
                ),
            )  # fmt: skip
            con.executemany(
                "INSERT OR REPLACE INTO ds_sample VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
            )
            con.executemany(
                "INSERT OR REPLACE INTO us_sample VALUES (?,?,?,?,?,?,?,?)",
                [
                    (
                        ts, c.channel_id, _b(c.locked), c.frequency_hz, c.symbol_rate,
                        c.power_dbmv, c.modulation, c.channel_type,
                    )
                    for c in us
                ],
            )  # fmt: skip
            self._write_events(ts, events)
            con.execute("COMMIT")
        except sqlite3.Error:
            con.execute("ROLLBACK")
            raise

        self._prev_counters = {
            c.channel_id: (ts, c.unerrored, c.corrected, c.uncorrectable) for c in ds
        }
        prev.update(
            ts=ts,
            uptime_s=up if up is not None else prev.get("uptime_s"),
            internet_up=info.internet_up
            if info.internet_up is not None
            else prev.get("internet_up"),
            ds_locked=ds_locked,
            us_locked=us_locked,
            ds_ids=ds_ids,
            us_ids=us_ids,
            wan=wan or prev.get("wan"),
        )
        return events

    # -- derived events (2.1) ------------------------------------------------------------
    @staticmethod
    def _first_fact(snap, band: str) -> str:
        for c in snap.downstream:
            if th.classify_ds_power(c.power_dbmv, c.kind) == band:
                return f"downstream power {c.power_dbmv} dBmV on ch {c.channel_id}"
            if th.classify_ds_snr(c.snr_db, c.kind) == band:
                return f"downstream SNR {c.snr_db} dB on ch {c.channel_id}"
        for u in snap.upstream:
            if th.classify_us_power(u.power_dbmv, u.kind) == band:
                return f"upstream power {u.power_dbmv} dBmV on ch {u.channel_id}"
        return "all signal measures are in range"

    def _derived_events(self, snap, ts: int, sums: dict, prev: dict) -> list[tuple[str, str]]:
        ev: list[tuple[str, str]] = []
        info = snap.info
        ds, us = snap.downstream, snap.upstream
        # registration steps
        if info.registration is not None:
            cur = tuple(s.complete for s in info.registration)
            old = prev.get("reg")
            if old is not None and cur != old:
                bad = next((s for s in info.registration if not s.complete), None)
                if bad is not None:
                    ev.append(("registration_changed", f"incomplete: {bad.label} is {bad.state}"))
                else:
                    ev.append(("registration_changed", "complete"))
            prev["reg"] = cur
        if info.primary_downstream is not None:
            old = prev.get("primary")
            if old is not None and old != info.primary_downstream:
                ev.append(("primary_channel_changed", f"{old} -> {info.primary_downstream}"))
            prev["primary"] = info.primary_downstream
        if info.firmware:
            if prev.get("firmware") and prev["firmware"] != info.firmware:
                ev.append(("firmware_changed", f"{prev['firmware']} -> {info.firmware}"))
            prev["firmware"] = info.firmware
        if info.bridge_mode is not None:
            old = prev.get("bridge")
            if old is not None and old != info.bridge_mode:
                ev.append(
                    ("bridge_mode_changed", "bridge -> router" if old else "router -> bridge")
                )
            prev["bridge"] = info.bridge_mode
        lease = info.dhcp_lease_remaining_s
        if lease is not None:
            if prev.get("lease") is not None and lease > prev["lease"] + 600:
                ev.append(("lease_renewed", ""))
            prev["lease"] = lease
        # signal band: must differ for two polls in a row before it counts
        bands = [th.classify_ds_power(c.power_dbmv, c.kind) for c in ds]
        bands += [th.classify_ds_snr(c.snr_db, c.kind) for c in ds]
        bands += [th.classify_us_power(c.power_dbmv, c.kind) for c in us]
        cur = th.worst_band(bands)
        if cur != th.NA:
            stable = prev.get("band")
            if stable is None:
                prev["band"] = cur
            elif cur == stable:
                prev["band_pending"] = None
            elif prev.get("band_pending") == cur:
                ev.append(
                    ("signal_band_changed", f"{stable} -> {cur}: {self._first_fact(snap, cur)}")
                )
                prev["band"], prev["band_pending"] = cur, None
            else:
                prev["band_pending"] = cur
        # power jumps between two polls <= 15 min apart
        for label, chans in (("downstream", ds), ("upstream", us)):
            now_p = {
                c.channel_id: c.power_dbmv for c in chans if c.locked and c.power_dbmv is not None
            }
            old_p = prev.get(f"pw_{label}")
            if old_p is not None and ts - prev.get("ts", 0) <= 900:
                diffs = [now_p[k] - old_p[k] for k in now_p if k in old_p]
                big = [d for d in diffs if abs(d) >= 3.0]
                if big:
                    mean = sum(big) / len(big)
                    mx = max(big, key=abs)
                    ev.append(
                        (
                            "power_jump",
                            f"{label} power {'dropped' if mean < 0 else 'rose'} "
                            f"{abs(mx):.1f} dB on {len(big)} channels",
                        )
                    )
            prev[f"pw_{label}"] = now_p
        # uncorrectable burst: opens once, closes after 3 clean polls
        x, c_, u_ = sums.get("x"), sums.get("c"), sums.get("u")
        if x is not None:
            total = (x or 0) + (c_ or 0) + (u_ or 0)
            ratio = x / total if total else 0.0
            hot = x >= 100 or ratio >= th.ERROR_RATIO_BAD
            if hot:
                prev["clean"] = 0
                if not prev.get("burst"):
                    prev["burst"] = True
                    sev = "crit" if ratio >= th.ERROR_RATIO_BAD else "warn"
                    mins = max(1, round((ts - prev.get("ts", ts - 120)) / 60))
                    ev.append(("uncorrectable_burst", f"{sev}: {x:,} in {mins} min"))
            elif prev.get("burst"):
                prev["clean"] = prev.get("clean", 0) + 1
                if prev["clean"] >= 3:
                    prev["burst"] = False
                    ev.append(("uncorrectable_burst_end", ""))
        return ev

    def _write_events(self, ts: int, events: list[tuple[str, str]]) -> None:
        if events and self._con is not None:
            self._con.executemany(
                "INSERT INTO event (ts, kind, detail, severity, source, incident) "
                "VALUES (?,?,?,?, 'derived', ?)",
                [(ts, k, d[:300], severity_of(k, d), ts) for k, d in events],
            )

    # -- retention ---------------------------------------------------------------------
    def _used_bytes(self) -> int:
        con = self._con
        pc = con.execute("PRAGMA page_count").fetchone()[0]
        fl = con.execute("PRAGMA freelist_count").fetchone()[0]
        ps = con.execute("PRAGMA page_size").fetchone()[0]
        return (pc - fl) * ps

    def maintain(self, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._last_maintain < 3600 and self._last_maintain:
            return
        self._last_maintain = now
        if self._con is None:
            return
        try:
            con = self._con
            cutoff = int(now - self.retention_days * DAY)
            for t in _DATA_TABLES:
                con.execute(f"DELETE FROM {t} WHERE ts < ?", (cutoff,))  # noqa: S608
            cut_short = False
            limit = self.max_bytes * 0.9
            while self._used_bytes() > limit:
                lo, hi = con.execute("SELECT MIN(ts), MAX(ts) FROM poll").fetchone()
                if lo is None or hi - lo <= DAY:
                    break
                for t in _DATA_TABLES:
                    con.execute(f"DELETE FROM {t} WHERE ts < ?", (lo + DAY,))  # noqa: S608
                cut_short = True
            if cut_short:
                log.warning("history retention cut short by the size cap (DB_MAX_MB)")
            con.execute("PRAGMA incremental_vacuum")
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as e:
            self._log_write_error(str(e))

    # -- reading (own read-only connection per call: safe from any thread) ---------------
    def _ro(self) -> sqlite3.Connection:
        con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)
        con.execute("PRAGMA busy_timeout=5000")
        return con

    def _query(self, sql: str, args=()):
        con = self._ro()
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def db_info(self) -> dict:
        try:
            size = self.path.stat().st_size
            wal = Path(str(self.path) + "-wal")
            if wal.exists():
                size += wal.stat().st_size
            row = self._query("SELECT MIN(ts) FROM poll")
            return {"size_bytes": size, "oldest_ts": row[0][0] if row else None}
        except (OSError, sqlite3.Error):
            return {"size_bytes": None, "oldest_ts": None}

    def window_totals(self, now: float) -> dict:
        """Sum of the per-poll codeword deltas over the last 1 h and 24 h."""
        out = {}
        for name, secs in (("1h", 3600), ("24h", DAY)):
            r = self._query(
                "SELECT SUM(d_corrected), SUM(d_uncorrectable), SUM(d_unerrored) "
                "FROM poll WHERE ts >= ? AND ok=1",
                (int(now - secs),),
            )[0]
            out[name] = {"corrected": r[0], "uncorrectable": r[1], "unerrored": r[2]}
        return out

    def channel_deltas(self, now: float) -> dict[int, dict]:
        out: dict[int, dict] = {}
        for name, secs in (("d1h", 3600), ("d24h", DAY)):
            for ch, c, x in self._query(
                "SELECT channel, SUM(d_corrected), SUM(d_uncorrectable) FROM ds_sample "
                "WHERE ts >= ? GROUP BY channel",
                (int(now - secs),),
            ):
                out.setdefault(ch, {})[name] = {"corrected": c, "uncorrectable": x}
        return out

    def events(self, limit: int = 100, since: int | None = None) -> list[dict]:
        where, args = ("WHERE ts >= ? ", (int(since), limit)) if since else ("", (limit,))
        rows = self._query(
            "SELECT ts, kind, detail, severity, source, incident FROM event "  # noqa: S608
            + where
            + "ORDER BY ts DESC, id DESC LIMIT ?",
            args,
        )
        return [
            {"ts": t, "kind": k, "detail": d, "severity": sv, "source": so, "incident": inc}
            for t, k, d, sv, so, inc in rows
        ]

    def step_for(self, start: float, end: float, max_points: int = 600) -> int:
        return max(self.poll_interval, math.ceil((end - start) / max_points))

    def polls(self, start: float, end: float, max_points: int = 600) -> dict:
        step = self.step_for(start, end, max_points)
        rows = self._query(
            "SELECT ts/?1*?1 AS b, MIN(ok), MAX(duration_ms), "
            "MIN(CASE WHEN reason != '' THEN reason END) FROM poll "
            "WHERE ts >= ?2 AND ts <= ?3 GROUP BY b ORDER BY b",
            (step, int(start), int(end)),
        )
        return {
            "t": [r[0] for r in rows],
            "ok": [r[1] for r in rows],
            "duration_s": [round(r[2] / 1000, 2) for r in rows],
            "reason": [r[3] or "" for r in rows],
            "step": step,
        }

    # metric -> (table, value expression, aggregate, unit, per-channel)
    _CHANNEL_METRICS = {
        "ds_snr": ("ds_sample", "snr_db", "AVG", "dB"),
        "ds_power": ("ds_sample", "power_dbmv", "AVG", "dBmV"),
        "us_power": ("us_sample", "power_dbmv", "AVG", "dBmV"),
        "ds_corrected_rate": ("ds_sample", "d_corrected", "SUM", "codewords/min"),
        "ds_uncorrectable_rate": ("ds_sample", "d_uncorrectable", "SUM", "codewords/min"),
    }
    METRICS = (
        *_CHANNEL_METRICS,
        "errors_rate",
        "locked",
        "summary_snr",
        "summary_ds_power",
        "summary_us_power",
    )

    def history(self, metric: str, start: float, end: float, max_points: int = 600) -> dict:
        if metric not in self.METRICS:
            raise ValueError(f"unknown metric {metric!r}")
        step = self.step_for(start, end, max_points)
        s, e = int(start), int(end)
        buckets: dict[int, dict[str, float | None]] = {}
        labels: dict[str, str] = {}
        unit = ""

        def put(bucket, key, val):
            buckets.setdefault(bucket, {})[key] = None if val is None else round(val, 3)

        if metric in self._CHANNEL_METRICS:
            table, col, agg, unit = self._CHANNEL_METRICS[metric]
            rate = agg == "SUM"
            rows = self._query(
                f"SELECT ts/?1*?1 AS b, channel, {agg}({col}), MAX(freq_hz) FROM {table} "  # noqa: S608
                "WHERE ts >= ?2 AND ts <= ?3 GROUP BY b, channel ORDER BY b",
                (step, s, e),
            )
            for b, ch, v, f in rows:
                key = str(ch)
                if v is not None and rate:
                    v = v * 60 / step
                put(b, key, v)
                if f and key not in labels:
                    labels[key] = f"Ch {ch} ({f / 1e6:g} MHz)"
                labels.setdefault(key, f"Ch {ch}")
        elif metric == "errors_rate":
            unit = "codewords/min"
            labels = {"corrected": "Corrected", "uncorrectable": "Uncorrectable"}
            for b, c, x in self._query(
                "SELECT ts/?1*?1 AS b, SUM(d_corrected), SUM(d_uncorrectable) FROM poll "
                "WHERE ts >= ?2 AND ts <= ?3 AND ok=1 GROUP BY b ORDER BY b",
                (step, s, e),
            ):
                put(b, "corrected", None if c is None else c * 60 / step)
                put(b, "uncorrectable", None if x is None else x * 60 / step)
        elif metric == "locked":
            unit = "channels"
            labels = {"ds_locked": "Downstream locked", "us_locked": "Upstream locked"}
            for b, d, u in self._query(
                "SELECT ts/?1*?1 AS b, MIN(ds_locked), MIN(us_locked) FROM poll "
                "WHERE ts >= ?2 AND ts <= ?3 AND ok=1 GROUP BY b ORDER BY b",
                (step, s, e),
            ):
                put(b, "ds_locked", d)
                put(b, "us_locked", u)
        else:  # summary_*
            table, col, unit = {
                "summary_snr": ("ds_sample", "snr_db", "dB"),
                "summary_ds_power": ("ds_sample", "power_dbmv", "dBmV"),
                "summary_us_power": ("us_sample", "power_dbmv", "dBmV"),
            }[metric]
            labels = {"min": "Min", "avg": "Average", "max": "Max"}
            for b, lo, av, hi in self._query(
                f"SELECT ts/?1*?1 AS b, MIN({col}), AVG({col}), MAX({col}) FROM {table} "  # noqa: S608
                "WHERE ts >= ?2 AND ts <= ?3 AND locked IS NOT 0 GROUP BY b ORDER BY b",
                (step, s, e),
            ):
                put(b, "min", lo)
                put(b, "avg", av)
                put(b, "max", hi)

        t = sorted(buckets)
        if metric in self._CHANNEL_METRICS:
            keys = sorted(labels, key=int)
        else:
            keys = list(labels)
        series = [
            {"key": k, "label": labels[k], "values": [buckets[b].get(k) for b in t]} for k in keys
        ]
        return {
            "metric": metric,
            "unit": unit,
            "start": s,
            "end": e,
            "step": step,
            "t": t,
            "series": series,
        }
