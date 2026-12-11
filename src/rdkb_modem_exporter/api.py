"""JSON builders for /api/v1/*. No HTTP in here: unit-testable."""

from __future__ import annotations

from rdkb_modem_exporter import __version__, diagnosis
from rdkb_modem_exporter import thresholds as th
from rdkb_modem_exporter.events import title_of
from rdkb_modem_exporter.models import Snapshot, summarize


def error_window(corrected, uncorrectable, unerrored) -> dict:
    total = None
    if None not in (corrected, uncorrectable, unerrored):
        total = corrected + uncorrectable + unerrored
    ratio = None
    if uncorrectable is not None and total:
        ratio = uncorrectable / total
    return {
        "corrected": corrected,
        "uncorrectable": uncorrectable,
        "unerrored": unerrored,
        "uncorrectable_ratio": ratio,
        "band": th.classify_error_ratio(uncorrectable, total),
    }


def build_current(
    snap: Snapshot | None,
    now: float,
    stale_after: float,
    windows: dict | None = None,
    chan_deltas: dict | None = None,
) -> dict:
    """The /api/v1/current document.

    ``windows`` = {"1h": {corrected, uncorrectable, unerrored}, "24h": ...} and ``chan_deltas`` =
    {channel_id: {"d1h": {...}, "d24h": {...}}}; both None when history is off.
    """
    if snap is None:
        return {
            "ts": None,
            "age_s": None,
            "stale": True,
            "modem": None,
            "summary": None,
            "downstream": [],
            "upstream": [],
            "warnings": [],
        }
    age = max(0, int(now - snap.ts))
    summ = summarize(snap)
    ds = []
    bands = []
    for c in snap.downstream:
        pb = th.classify_ds_power(c.power_dbmv, c.kind)
        sb = th.classify_ds_snr(c.snr_db, c.kind)
        bands += [pb, sb]
        d = (chan_deltas or {}).get(c.channel_id) if chan_deltas is not None else None
        ds.append(
            {
                "channel_id": c.channel_id,
                "locked": c.locked,
                "lock_status": c.lock_status,
                "frequency_hz": c.frequency_hz,
                "modulation": c.modulation,
                "kind": c.kind,
                "snr_db": c.snr_db,
                "snr_band": sb,
                "power_dbmv": c.power_dbmv,
                "power_band": pb,
                "unerrored": c.unerrored,
                "corrected": c.corrected,
                "uncorrectable": c.uncorrectable,
                "d1h": d.get("d1h") if d else None,
                "d24h": d.get("d24h") if d else None,
            }
        )
    us = []
    for c in snap.upstream:
        pb = th.classify_us_power(c.power_dbmv, c.kind)
        bands.append(pb)
        us.append(
            {
                "channel_id": c.channel_id,
                "locked": c.locked,
                "lock_status": c.lock_status,
                "frequency_hz": c.frequency_hz,
                "symbol_rate": c.symbol_rate,
                "modulation": c.modulation,
                "channel_type": c.channel_type,
                "kind": c.kind,
                "power_dbmv": c.power_dbmv,
                "power_band": pb,
            }
        )
    errors = None
    if windows is not None:
        errors = {k: error_window(**v) for k, v in windows.items()}
        if "1h" in errors:
            bands.append(errors["1h"]["band"])
    summ["errors"] = errors
    summ["worst_band"] = th.worst_band(bands)
    info = snap.info
    return {
        "ts": int(snap.ts),
        "age_s": age,
        "stale": age > stale_after,
        "modem": {
            "internet_status": info.internet_status,
            "internet_up": info.internet_up,
            "uptime_seconds": info.uptime_seconds,
            "uptime_text": info.uptime_text,
            "wan_ipv4": info.wan_ipv4,
            "vendor": info.vendor,
            "model": info.model,
            "product_type": info.product_type,
            "firmware": info.firmware,
            "boot_ts": info.boot_ts,
            "bridge_mode": info.bridge_mode,
            "primary_downstream": info.primary_downstream,
            "dhcp_lease_remaining_s": info.dhcp_lease_remaining_s,
            "registration": _registration(info),
        },
        "summary": summ,
        "downstream": ds,
        "upstream": us,
        "warnings": list(snap.warnings),
    }


def _registration(info) -> dict | None:
    if info.registration is None:
        return None
    steps = [
        {"key": s.key, "label": s.label, "state": s.state, "complete": s.complete}
        for s in info.registration
    ]
    done = sum(1 for s in steps if s["complete"])
    return {"registered": done == len(steps), "complete": done, "total": len(steps), "steps": steps}


def build_events(rows: list[dict]) -> list[dict]:
    """Event rows as stored plus a human ``title`` (the raw kind and detail stay)."""
    return [{**r, "title": title_of(r["kind"], r["detail"])} for r in rows]


def build_diagnosis(cur: dict, view, events: list[dict] | None, now: float) -> dict:
    """The /api/v1/diagnosis document: rules over the current readings, poller health, events."""
    poller = {
        "up": view.up,
        "consecutive_failures": view.consecutive_failures,
        "last_reason": view.last_reason,
        "last_detail": view.last_detail,
        "failing_since": _i(view.last_failure_since),
        "last_success": _i(view.last_success),
        "circuit_open": view.circuit_open,
    }
    return diagnosis.diagnose(cur, poller, events, now)


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _one_int(q: dict, name: str, default: int, lo: int, hi: int) -> int:
    vals = q.get(name)
    if not vals:
        return default
    try:
        v = int(vals[0])
    except ValueError:
        raise ApiError(400, f"{name} must be an integer") from None
    if not lo <= v <= hi:
        raise ApiError(400, f"{name} must be between {lo} and {hi}")
    return v


def build_status(cfg, view, db_info: dict | None, now: float) -> dict:
    return {
        "version": __version__,
        "now": int(now),
        "started": int(view.started),
        "config": cfg.public_dict(),
        "poller": {
            "up": view.up,
            "last_attempt": _i(view.last_attempt),
            "last_success": _i(view.last_success),
            "last_reason": view.last_reason,
            "last_detail": view.last_detail,
            "last_duration_s": view.last_duration_s,
            "consecutive_failures": view.consecutive_failures,
            "failing_since": _i(view.last_failure_since),
            "next_poll": _i(view.next_poll),
            "backoff_seconds": round(view.backoff_seconds, 1),
            "circuit_open": view.circuit_open,
            "requests": {
                p: {
                    "count": r["count"],
                    "timeouts": r["timeouts"],
                    "avg_s": round(r["sum"] / r["count"], 2) if r["count"] else None,
                }
                for p, r in view.requests.items()
            },
            "backoff_until": _i(view.backoff_until),
            "scrapes": view.scrapes,
            "logins": view.logins,
        },
        "mqtt": {
            "enabled": cfg.mqtt_enabled,
            "connected": view.mqtt_connected,
            "publish_errors": view.mqtt_publish_errors,
        },
        "outputs": {"metrics_last_scrape": _i(view.metrics_last_scrape)},
        "db": db_info,
    }


def _i(v):
    return None if v is None else int(v)


def parse_history(query: dict, cfg, now: float, metrics) -> tuple[str, int, int]:
    metric = (query.get("metric") or [""])[0]
    if metric not in metrics:
        raise ApiError(400, "metric must be one of " + ", ".join(metrics))
    rng = _one_int(query, "range", 86400, 300, cfg.retention_days * 86400)
    end = _one_int(query, "end", int(now), 0, int(now) + 86400)
    return metric, end - rng, end


def parse_polls(query: dict, cfg, now: float) -> tuple[int, int]:
    rng = _one_int(query, "range", 86400, 300, cfg.retention_days * 86400)
    return int(now) - rng, int(now)


def parse_limit(query: dict) -> int:
    return _one_int(query, "limit", 100, 1, 500)


def parse_events(query: dict, now: float) -> tuple[int, int | None]:
    limit = parse_limit(query)
    if "range" not in query:
        return limit, None
    rng = _one_int(query, "range", 86400, 60, 400 * 86400)
    return limit, int(now) - rng
