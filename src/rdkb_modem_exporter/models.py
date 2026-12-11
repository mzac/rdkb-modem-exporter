"""Plain data classes shared by parser, poller, storage, API, metrics and MQTT.

``None`` always means "the modem did not give a usable value": never substitute 0.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class DownstreamChannel:
    channel_id: int
    index: int
    locked: bool | None
    lock_status: str
    frequency_hz: int | None
    snr_db: float | None
    power_dbmv: float | None
    modulation: str
    kind: str  # "sc-qam" | "ofdm" | "unknown"
    unerrored: int | None = None
    corrected: int | None = None
    uncorrectable: int | None = None


@dataclass(frozen=True, slots=True)
class UpstreamChannel:
    channel_id: int
    index: int
    locked: bool | None
    lock_status: str
    frequency_hz: int | None
    symbol_rate: int | None
    power_dbmv: float | None
    modulation: str
    channel_type: str
    kind: str  # "sc-qam" | "ofdma" | "unknown"


@dataclass(frozen=True, slots=True)
class RegStep:
    """One step of the modem's registration procedure ("Initialization Procedure")."""

    key: str  # hardware, downstream, ranging, dhcp, tod, config, registration
    label: str
    state: str
    complete: bool


@dataclass(frozen=True, slots=True)
class ModemInfo:
    internet_status: str | None = None
    internet_up: bool | None = None
    uptime_text: str | None = None
    uptime_seconds: int | None = None
    wan_ipv4: str | None = None
    model: str | None = None
    firmware: str | None = None
    hardware_version: str | None = None
    vendor: str | None = None
    product_type: str | None = None
    # free fields of the same page (2.1)
    registration: tuple[RegStep, ...] | None = None  # None = this firmware does not show the steps
    primary_downstream: int | None = None
    dhcp_lease_remaining_s: int | None = None
    bridge_mode: bool | None = None
    local_time: float | None = None  # the modem's wall clock read as if UTC (epoch seconds)
    boot_ts: int | None = None  # filled by State: stabilised, see State.update
    network: dict | None = None  # addressing of the stats page (network.parse_setup_blocks)


@dataclass(frozen=True, slots=True)
class Snapshot:
    ts: float
    info: ModemInfo
    downstream: tuple[DownstreamChannel, ...] = ()
    upstream: tuple[UpstreamChannel, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PollResult:
    ts: float
    ok: bool
    reason: str = ""
    detail: str = ""
    duration_s: float = 0.0
    logged_in: bool = False
    snapshot: Snapshot | None = None


@dataclass(frozen=True, slots=True)
class ParseResult:
    info: ModemInfo
    downstream: tuple[DownstreamChannel, ...]
    upstream: tuple[UpstreamChannel, ...]
    warnings: tuple[str, ...] = field(default=())


REASONS = (
    "unreachable",
    "timeout",
    "http_error",
    "login_rejected",
    "session_expired",
    "unexpected_page",
    "parse_error",
    "internal",
)


def _stats(values: list[float]) -> tuple[float | None, float | None, float | None]:
    if not values:
        return None, None, None
    return min(values), max(values), round(sum(values) / len(values), 1)


def _usable(channels, attr: str) -> list[float]:
    out = []
    for ch in channels:
        if ch.locked is False:
            continue
        v = getattr(ch, attr)
        if v is not None:
            out.append(v)
    return out


def _total(channels, attr: str) -> int | None:
    vals = [getattr(c, attr) for c in channels if getattr(c, attr) is not None]
    return sum(vals) if vals else None


def summarize(snap: Snapshot) -> dict[str, float | int | None]:
    """Summary values used by the API, MQTT and metrics (one definition)."""
    ds, us = snap.downstream, snap.upstream
    snr = _stats(_usable(ds, "snr_db"))
    dpw = _stats(_usable(ds, "power_dbmv"))
    upw = _stats(_usable(us, "power_dbmv"))
    return {
        "ds_total": len(ds),
        "ds_locked": sum(1 for c in ds if c.locked is True),
        "us_total": len(us),
        "us_locked": sum(1 for c in us if c.locked is True),
        "ds_snr_min": snr[0],
        "ds_snr_max": snr[1],
        "ds_snr_avg": snr[2],
        "ds_power_min": dpw[0],
        "ds_power_max": dpw[1],
        "ds_power_avg": dpw[2],
        "us_power_min": upw[0],
        "us_power_max": upw[1],
        "us_power_avg": upw[2],
        "total_unerrored": _total(ds, "unerrored"),
        "total_corrected": _total(ds, "corrected"),
        "total_uncorrectable": _total(ds, "uncorrectable"),
    }
