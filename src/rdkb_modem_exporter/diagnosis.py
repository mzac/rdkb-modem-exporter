"""Diagnosis: a table of rules that turn the readings into "what could be wrong, what to check".

Every rule is declarative data (:class:`Rule`: symptom, possible causes ranked most likely first,
what to check) plus one small ``detect`` function that decides whether the rule applies and
collects the evidence numbers. Signal levels are judged with the SAME reference bands as the
gauges (:mod:`rdkb_modem_exporter.thresholds`); the few counts used for patterns (how many events
make a "pattern") are named constants below and are not signal bands.

Wording is always "possible": the exporter only sees what the modem's status page shows, so it can
point at causes, never prove one. Nothing here talks to the modem; the input is the
``/api/v1/current`` document, the poller's health and the stored events.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from rdkb_modem_exporter import thresholds as th
from rdkb_modem_exporter.events import title_of

# pattern parameters (counts and windows, not signal bands)
LOOKBACK_S = 7 * 86400  # events considered
RECENT_S = 86400  # "recently"
ALL_SHARE = 0.75  # this share of the channels low = "all channels", fewer = "a subset"
PATTERN_MIN = 3  # events needed before a time-of-day pattern is mentioned
PATTERN_SHARE = 0.6  # share of the events inside the busiest window
PATTERN_WINDOW_H = 3  # width of that window
LOCK_LOSS_MIN = 2  # lock losses (outside reboots) that make "intermittent"
REBOOT_WARN = 2  # restarts in the lookback that deserve a warning
BURST_REPEAT = 3  # uncorrectable bursts in 24 h that deserve a warning
UNREACHABLE_AFTER = 2  # consecutive failed polls before the exporter says so
UNREACHABLE_CRIT_S = 900  # failing for this long = critical
FLAKY_MIN = 3  # failed-poll episodes in 24 h while the modem answers now
JUMP_MIN = 2  # sudden power jumps in 24 h
REBOOT_GRACE_S = 600  # lock changes this soon after a restart belong to the restart
FW_WINDOW_S = 86400  # a firmware change this close to a restart = likely update
LTE_MHZ = (600, 700)  # the cellular bands that leak into cable around here (ingress)

SEVERITIES = ("info", "warn", "crit")
_RANK = {"info": 0, "warn": 1, "crit": 2}
_NET_REASONS = ("unreachable", "timeout", "http_error")


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    symptom: str  # one line: what was seen
    causes: tuple[tuple[str, str], ...]  # (key, text), most likely first
    checks: tuple[str, ...]
    detect: Callable[[Ctx], Hit | None] = field(compare=False, repr=False)


@dataclass
class Hit:
    severity: str
    summary: str
    evidence: list[tuple[str, str]]
    isp: list[str] = field(default_factory=list)
    first: tuple[str, ...] = ()  # cause keys to move to the front
    drop: tuple[str, ...] = ()  # cause keys that do not apply here
    channels: tuple[int, ...] = ()
    scene: tuple[str, ...] = ()  # keys of the signal-path scene to point at
    tab: str | None = None  # where the details are: channels | events | history | system


@dataclass
class Ctx:
    cur: dict
    poller: dict
    events: list[dict] | None  # newest first; None = history off
    now: float
    tz_offset_s: int = 0

    @property
    def has_data(self) -> bool:
        return self.cur.get("ts") is not None

    @property
    def ds(self) -> list[dict]:
        return [c for c in self.cur.get("downstream") or [] if c.get("locked") is not False]

    @property
    def us(self) -> list[dict]:
        return [c for c in self.cur.get("upstream") or [] if c.get("locked") is not False]

    @property
    def summary(self) -> dict:
        return self.cur.get("summary") or {}

    @property
    def modem(self) -> dict:
        return self.cur.get("modem") or {}

    def events_of(self, kinds, since_s: int = LOOKBACK_S) -> list[dict]:
        t0 = self.now - since_s
        return [e for e in (self.events or []) if e["kind"] in kinds and e["ts"] >= t0]


# -- small formatting helpers ----------------------------------------------------------------
def _db(v: float) -> str:
    return f"{v:+.1f} dBmV"


def _rng(lo: float, hi: float, unit: str = "dBmV") -> str:
    return f"{lo:+g} to {hi:+g} {unit}" if unit == "dBmV" else f"{lo:g} to {hi:g} {unit}"


def _mhz(hz) -> str:
    return "?" if not hz else f"{hz / 1e6:g} MHz"


def _chs(chs: list[dict], limit: int = 6) -> str:
    ids = [str(c["channel_id"]) for c in chs[:limit]]
    return ", ".join(ids) + (f" and {len(chs) - limit} more" if len(chs) > limit else "")


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _clock(ts: float, tz: int) -> str:
    t = time.gmtime(ts + tz)
    return f"{t.tm_year}-{t.tm_mon:02d}-{t.tm_mday:02d} {t.tm_hour:02d}:{t.tm_min:02d}"


def _hour(ts: float, tz: int) -> int:
    return time.gmtime(ts + tz).tm_hour


def time_pattern(times: list[float], tz: int) -> str | None:
    """ "most (4 of 5) between 02:00 and 05:00" when the events cluster in a few hours of the day."""
    if len(times) < PATTERN_MIN:
        return None
    hours = [_hour(t, tz) for t in times]
    best_start, best = 0, -1
    for start in range(24):
        n = sum(1 for h in hours if (h - start) % 24 < PATTERN_WINDOW_H)
        if n > best:
            best_start, best = start, n
    if best / len(hours) < PATTERN_SHARE:
        return None
    offs = [(h - best_start) % 24 for h in hours if (h - best_start) % 24 < PATTERN_WINDOW_H]
    first, last = (best_start + min(offs)) % 24, (best_start + max(offs) + 1) % 24
    return f"{best} of {len(hours)} between {first:02d}:00 and {last:02d}:00 (local time)"


def _bad_or_marginal(band: str) -> bool:
    return band in (th.MARGINAL, th.BAD)


def _sev_from(bands: list[str]) -> str:
    return "crit" if th.BAD in bands else "warn"


# -- detect functions ------------------------------------------------------------------------
def d_unreachable(x: Ctx) -> Hit | None:
    p = x.poller
    if p.get("up") or p.get("last_reason") not in _NET_REASONS:
        return None
    fails = p.get("consecutive_failures") or 0
    if fails < UNREACHABLE_AFTER and not p.get("circuit_open"):
        return None
    since = p.get("failing_since")
    long = bool(since) and x.now - since >= UNREACHABLE_CRIT_S
    sev = "crit" if p.get("circuit_open") or long else "warn"
    ev = [("Reason", p.get("last_reason") or "unknown"), ("Failed polls in a row", str(fails))]
    if since:
        ev.append(("Failing since", _clock(since, x.tz_offset_s)))
    first: tuple[str, ...] = ()
    drop: tuple[str, ...] = ()
    if x.has_data:
        m = x.modem
        ev.append(("Last reading", _clock(x.cur["ts"], x.tz_offset_s)))
        ev.append(("Internet at that reading", m.get("internet_status") or "unknown"))
        worst = x.summary.get("worst_band") or th.NA
        ev.append(("Signal at that reading", worst))
        fine = m.get("internet_up") is not False and worst in (th.GOOD, th.NA)
        # the last reading was healthy: the break is more likely between the exporter and the modem
        first = ("lan", "docker") if fine else ("modem",)
        if not fine:
            drop = ("docker",)
        summary = (
            "The exporter cannot reach the modem, although its last reading was healthy: "
            "a problem between the exporter and the modem is possible."
            if fine
            else "The exporter cannot reach the modem, and its last reading was already unhealthy."
        )
    else:
        summary = "The exporter has not been able to read the modem yet."
        first = ("url", "lan", "docker")
    return Hit(sev, summary, ev, [], first, drop, scene=("poll", "exp"), tab="system")


def d_cannot_read(x: Ctx) -> Hit | None:
    p = x.poller
    r = p.get("last_reason")
    if p.get("up") or not r or r in _NET_REASONS or not (p.get("consecutive_failures") or 0):
        return None
    ev = [("Reason", r), ("Failed polls in a row", str(p.get("consecutive_failures")))]
    if p.get("last_detail"):
        ev.append(("Detail", str(p["last_detail"])[:160]))
    first = {
        "login_rejected": ("password", "lockout"),
        "session_expired": ("session",),
    }.get(r, ("firmware",))
    return Hit(
        "warn",
        "The modem answers but the exporter cannot read its status page.",
        ev,
        first=first,
        scene=("poll", "exp"),
        tab="system",
    )


def d_stale(x: Ctx) -> Hit | None:
    if not x.has_data or not x.cur.get("stale"):
        return None
    if d_unreachable(x) or d_cannot_read(x):
        return None
    ev = [
        ("Age of the last reading", f"{x.cur.get('age_s')} s"),
        ("Last reading", _clock(x.cur["ts"], x.tz_offset_s)),
    ]
    return Hit(
        "warn",
        "The numbers on this page are old: the exporter has not completed a poll recently.",
        ev,
        scene=("exp",),
        tab="system",
    )


def d_internet_down(x: Ctx) -> Hit | None:
    if not x.has_data or x.modem.get("internet_up") is not False:
        return None
    reg = x.modem.get("registration")
    unreg = bool(reg) and not reg["registered"]
    ev = [("Internet status", x.modem.get("internet_status") or "down")]
    ev += [("Downstream locked", f"{x.summary.get('ds_locked')} of {x.summary.get('ds_total')}")]
    ev += [("Upstream locked", f"{x.summary.get('us_locked')} of {x.summary.get('us_total')}")]
    ev_down = x.events_of(("internet_down",), RECENT_S)
    if ev_down:
        ev.append(("Times it dropped in 24 h", str(len(ev_down))))
    return Hit(
        "crit",
        "The modem reports that the Internet connection is down.",
        ev,
        [
            "The modem reports the Internet connection as down"
            f" (status: {x.modem.get('internet_status') or 'down'}).",
        ],
        first=("registering",) if unreg else (),
        scene=("prov", "modem"),
        tab="events",
    )


def d_not_registered(x: Ctx) -> Hit | None:
    if not x.has_data:
        return None
    reg = x.modem.get("registration")
    s = x.summary
    nolock_ds = (s.get("ds_total") or 0) > 0 and s.get("ds_locked") == 0
    nolock_us = (s.get("us_total") or 0) > 0 and s.get("us_locked") == 0
    unreg = bool(reg) and not reg["registered"]
    if not (unreg or nolock_ds or nolock_us):
        return None
    ev = []
    isp = []
    if reg:
        stuck = next((st for st in reg["steps"] if not st["complete"]), None)
        ev.append(("Registration steps done", f"{reg['complete']} of {reg['total']}"))
        if stuck:
            ev.append(("First step not done", f"{stuck['label']} ({stuck['state']})"))
            isp.append(
                f"The modem is stuck at registration step: {stuck['label']} ({stuck['state']})."
            )
    ev.append(("Downstream locked", f"{s.get('ds_locked')} of {s.get('ds_total')}"))
    ev.append(("Upstream locked", f"{s.get('us_locked')} of {s.get('us_total')}"))
    first: tuple[str, ...] = ()
    if nolock_ds:
        first = ("nods",)
    elif nolock_us:
        first = ("nous",)
    return Hit(
        "crit",
        "The modem is not fully registered on the cable network.",
        ev,
        isp,
        first=first,
        scene=("modem", "prov"),
        tab="channels",
    )


def d_partial_loss(x: Ctx) -> Hit | None:
    if not x.has_data:
        return None
    s = x.summary
    lost_ds = (s.get("ds_total") or 0) - (s.get("ds_locked") or 0)
    lost_us = (s.get("us_total") or 0) - (s.get("us_locked") or 0)
    if (lost_ds <= 0 and lost_us <= 0) or not (s.get("ds_locked") or s.get("us_locked")):
        return None
    if s.get("ds_locked") == 0 or s.get("us_locked") == 0:
        return None  # nothing locked on one side: that is the registration rule
    down = [c for c in x.cur["downstream"] if c.get("locked") is False]
    up = [c for c in x.cur["upstream"] if c.get("locked") is False]
    ev = []
    isp = []
    if lost_ds > 0:
        ev.append(("Downstream not locked", f"{lost_ds} of {s['ds_total']} (ch {_chs(down)})"))
        isp.append(
            f"{lost_ds} of {s['ds_total']} downstream channels are not locked (ch {_chs(down)})."
        )
    if lost_us > 0:
        ev.append(("Upstream not locked", f"{lost_us} of {s['us_total']} (ch {_chs(up)})"))
        isp.append(
            f"{lost_us} of {s['us_total']} upstream channels are not locked (ch {_chs(up)})."
        )
    freqs = [c["frequency_hz"] for c in down + up if c.get("frequency_hz")]
    if freqs:
        ev.append(("Frequencies affected", f"{_mhz(min(freqs))} to {_mhz(max(freqs))}"))
    return Hit(
        "warn",
        "Some channels are not locked while the others work.",
        ev,
        isp,
        channels=tuple(c["channel_id"] for c in down),
        scene=tuple([f"ds{c['channel_id']}" for c in down] + [f"us{c['channel_id']}" for c in up]),
        tab="channels",
    )


def _power_rule(x: Ctx, direction: str, high: bool) -> Hit | None:
    if not x.has_data:
        return None
    if direction == "ds":
        chans, good, marg, key = x.ds, th.DS_POWER_GOOD, th.DS_POWER_MARGINAL, "power_dbmv"
        usable = [c for c in chans if c.get(key) is not None]
        name = "Downstream"
    else:
        chans, good, marg, key = x.us, th.US_POWER_GOOD, th.US_POWER_MARGINAL, "power_dbmv"
        usable = [c for c in chans if c.get(key) is not None and c.get("power_band") != th.NA]
        name = "Upstream"
    off = [c for c in usable if (c[key] > good[1] if high else c[key] < good[0])]
    if not off:
        return None
    vals = [c[key] for c in off]
    worst = max(vals) if high else min(vals)
    sev = "crit" if (worst > marg[1] if high else worst < marg[0]) else "warn"
    ref = _rng(*good)
    word = "highest" if high else "lowest"
    ev = [
        (f"{name} power, {word}", _db(worst)),
        ("Channels outside the good range", f"{len(off)} of {len(usable)} (ch {_chs(off)})"),
        ("Reference", ref),
    ]
    first: tuple[str, ...] = ()
    if direction == "ds" and not high:
        snr_off = [c for c in x.ds if _bad_or_marginal(c.get("snr_band", ""))]
        if len(snr_off) >= 2:
            ev.append(("Also low SNR on", f"{len(snr_off)} channels"))
            first = ("loss", "connector")
    isp = [
        f"{name} power is {_db(worst)} at its {'highest' if high else 'lowest'} "
        f"on {len(off)} of {len(usable)} channels (reference {ref})."
    ]
    return Hit(
        sev,
        f"{name} power is {'above' if high else 'below'} the good range on "
        f"{_n(len(off), 'channel')}.",
        ev,
        isp,
        first=first,
        channels=tuple(c["channel_id"] for c in off),
        scene=tuple(f"{direction}{c['channel_id']}" for c in off),
        tab="channels",
    )


def d_ds_high(x: Ctx) -> Hit | None:
    return _power_rule(x, "ds", True)


def d_ds_low(x: Ctx) -> Hit | None:
    return _power_rule(x, "ds", False)


def d_us_high(x: Ctx) -> Hit | None:
    h = _power_rule(x, "us", True)
    if h is not None:
        h.first = ("noise_us", "loss_us")
    return h


def d_us_low(x: Ctx) -> Hit | None:
    return _power_rule(x, "us", False)


def _low_snr(x: Ctx) -> tuple[list[dict], list[dict]]:
    usable = [c for c in x.ds if c.get("snr_db") is not None]
    return usable, [c for c in usable if _bad_or_marginal(c.get("snr_band", ""))]


def _snr_ref(chans: list[dict]) -> str:
    kinds = {c.get("kind") for c in chans}
    parts = []
    if kinds & {"sc-qam", "unknown", None}:
        parts.append(f"{th.SNR_QAM_GOOD:g} dB or more for SC-QAM")
    if "ofdm" in kinds:
        parts.append(f"{th.SNR_OFDM_GOOD:g} dB or more for OFDM")
    return " and ".join(parts) or f"{th.SNR_QAM_GOOD:g} dB or more"


def d_snr_all(x: Ctx) -> Hit | None:
    if not x.has_data:
        return None
    usable, low = _low_snr(x)
    if len(usable) < 2 or len(low) / len(usable) < ALL_SHARE:
        return None
    vals = [c["snr_db"] for c in low]
    sev = _sev_from([c["snr_band"] for c in low])
    ref = _snr_ref(low)
    ev = [
        ("Lowest SNR", f"{min(vals):.1f} dB"),
        ("Channels below the good range", f"{len(low)} of {len(usable)}"),
        ("Reference", ref),
    ]
    pw = [c for c in x.ds if c.get("power_band") in (th.MARGINAL, th.BAD)]
    first: tuple[str, ...] = ()
    if pw:
        ev.append(("Downstream power also off on", f"{len(pw)} channels"))
        first = ("levels",)
    return Hit(
        sev,
        f"Signal-to-noise is low on nearly all downstream channels ({len(low)} of {len(usable)}).",
        ev,
        [
            f"Downstream SNR is as low as {min(vals):.1f} dB on {len(low)} of {len(usable)} channels "
            f"(reference {ref})."
        ],
        first=first,
        channels=tuple(c["channel_id"] for c in low),
        scene=("ds", *(f"ds{c['channel_id']}" for c in low)),
        tab="channels",
    )


def d_snr_subset(x: Ctx) -> Hit | None:
    if not x.has_data:
        return None
    usable, low = _low_snr(x)
    if not low or len(usable) < 2 or len(low) / len(usable) >= ALL_SHARE:
        return None
    vals = [c["snr_db"] for c in low]
    sev = _sev_from([c["snr_band"] for c in low])
    freqs = sorted(c["frequency_hz"] for c in low if c.get("frequency_hz"))
    ref = _snr_ref(low)
    ev = [
        ("Lowest SNR", f"{min(vals):.1f} dB"),
        ("Channels below the good range", f"{len(low)} of {len(usable)} (ch {_chs(low)})"),
        ("Reference", ref),
    ]
    first: tuple[str, ...] = ()
    drop: tuple[str, ...] = ()
    isp = [
        f"Downstream SNR is as low as {min(vals):.1f} dB on channels {_chs(low)} (reference {ref})."
    ]
    if freqs:
        ev.append(("Frequencies affected", f"{_mhz(freqs[0])} to {_mhz(freqs[-1])}"))
        isp[0] = isp[0][:-1] + f", at {_mhz(freqs[0])} to {_mhz(freqs[-1])}."
        lo, hi = LTE_MHZ
        inside = [f for f in freqs if lo <= f / 1e6 <= hi]
        if len(inside) == len(freqs):
            first = ("lte",)
            ev.append(("In the cellular (LTE) band", f"{lo} to {hi} MHz"))
        high_end = max(c["frequency_hz"] for c in usable if c.get("frequency_hz"))
        if freqs[-1] == high_end and len(low) >= 2 and not first:
            first = ("rolloff",)
    else:
        drop = ("lte", "rolloff")
    return Hit(
        sev,
        f"Signal-to-noise is low on {_n(len(low), 'downstream channel')} only"
        + (f" ({_mhz(freqs[0])} to {_mhz(freqs[-1])})." if freqs else "."),
        ev,
        isp,
        first=first,
        drop=drop,
        channels=tuple(c["channel_id"] for c in low),
        scene=tuple(f"ds{c['channel_id']}" for c in low),
        tab="channels",
    )


def _error_state(x: Ctx) -> tuple[str, dict | None, str]:
    """(band, window numbers, label) of the codeword errors: last hour, else since the restart."""
    e = (x.summary.get("errors") or {}).get("1h")
    if e and e.get("band") not in (None, th.NA):
        return e["band"], e, "in the last hour"
    unc, tot = x.summary.get("total_uncorrectable"), None
    parts = [
        x.summary.get(k) for k in ("total_unerrored", "total_corrected", "total_uncorrectable")
    ]
    if None not in parts:
        tot = sum(parts)
    band = th.classify_error_ratio(unc, tot)
    if band == th.NA:
        return th.NA, None, ""
    ratio = unc / tot if tot else None
    return band, {"uncorrectable": unc, "uncorrectable_ratio": ratio}, "since the modem started"


def _levels_ok(x: Ctx) -> bool:
    bands = [c.get("power_band") for c in x.ds] + [c.get("snr_band") for c in x.ds]
    bands += [c.get("power_band") for c in x.us]
    return not any(_bad_or_marginal(b) for b in bands if b)


def _worst_error_channels(x: Ctx) -> list[dict]:
    rows = [c for c in x.ds if (c.get("d1h") or {}).get("uncorrectable")]
    return sorted(rows, key=lambda c: c["d1h"]["uncorrectable"], reverse=True)


def _err_hit(x: Ctx, clean: bool) -> Hit | None:
    if not x.has_data:
        return None
    band, e, label = _error_state(x)
    if not _bad_or_marginal(band) or e is None or _levels_ok(x) != clean:
        return None
    ratio = e.get("uncorrectable_ratio")
    ev = [("Uncorrectable codewords", f"{e['uncorrectable']:,} {label}")]
    if ratio is not None:
        ev.append(("Share of all codewords", f"{ratio:.1e}"))
    ev.append(
        (
            "Reference",
            f"under {th.ERROR_RATIO_MARGINAL:g} is good, {th.ERROR_RATIO_BAD:g} or more is bad",
        )
    )
    worst = _worst_error_channels(x)[:4]
    if worst:
        ev.append(
            (
                "Most affected channels",
                ", ".join(f"{c['channel_id']} ({c['d1h']['uncorrectable']:,})" for c in worst),
            )
        )
    hl = x.events_of(("uncorrectable_burst",), RECENT_S)
    if hl:
        ev.append(("Bursts in the last 24 h", str(len(hl))))
    isp = [
        f"{e['uncorrectable']:,} uncorrectable codewords {label}"
        + (
            f" ({ratio:.1e} of all codewords; good is under {th.ERROR_RATIO_MARGINAL:g})."
            if ratio
            else "."
        )
    ]
    return Hit(
        "crit" if band == th.BAD else "warn",
        "Packets are being lost: the modem reports uncorrectable codewords"
        + (", although signal levels look fine." if clean else ", and some levels are off too."),
        ev,
        isp,
        channels=tuple(c["channel_id"] for c in worst),
        scene=tuple(f"ds{c['channel_id']}" for c in worst),
        tab="history",
    )


def d_unc_clean(x: Ctx) -> Hit | None:
    return _err_hit(x, True)


def d_unc_levels(x: Ctx) -> Hit | None:
    return _err_hit(x, False)


def d_bursts(x: Ctx) -> Hit | None:
    ev = x.events_of(("uncorrectable_burst",), RECENT_S)
    if not ev:
        return None
    band, _, _ = _error_state(x) if x.has_data else (th.NA, None, "")
    if _bad_or_marginal(band):
        return None  # happening now: the uncorrectable rules say it
    crit = any(e["detail"].startswith("crit") for e in ev)
    sev = "warn" if len(ev) >= BURST_REPEAT or crit else "info"
    rows = [
        ("Bursts in the last 24 h", str(len(ev))),
        (
            "Latest",
            f"{_clock(ev[0]['ts'], x.tz_offset_s)}: {title_of(ev[0]['kind'], ev[0]['detail'])}",
        ),
    ]
    pat = time_pattern([e["ts"] for e in ev], x.tz_offset_s)
    if pat:
        rows.append(("Time pattern", pat))
    return Hit(
        sev,
        f"{_n(len(ev), 'burst')} of uncorrectable errors in the last 24 hours (calm now).",
        rows,
        [
            f"{_n(len(ev), 'burst')} of uncorrectable errors in 24 h, latest "
            f"{_clock(ev[0]['ts'], x.tz_offset_s)}" + (f"; {pat}" if pat else "") + "."
        ],
        first=("timeofday",) if pat else (),
        scene=("ds", "us"),
        tab="events",
    )


def d_lock_loss(x: Ctx) -> Hit | None:
    if not x.events:
        return None
    reboots = [e["ts"] for e in x.events_of(("modem_reboot",))]
    lost = []
    for e in x.events_of(("ds_locked_changed", "us_locked_changed", "registration_changed")):
        d = e["detail"]
        if e["kind"] == "registration_changed":
            if not d.startswith("incomplete"):
                continue
        else:
            a, _, b = d.partition(" -> ")
            if not (
                a.strip().lstrip("-").isdigit()
                and b.strip().lstrip("-").isdigit()
                and int(b) < int(a)
            ):
                continue
        if any(
            0 <= e["ts"] - r <= REBOOT_GRACE_S or 0 <= r - e["ts"] <= REBOOT_GRACE_S
            for r in reboots
        ):
            continue
        lost.append(e)
    if len(lost) < LOCK_LOSS_MIN:
        return None
    ts = [e["ts"] for e in lost]
    pat = time_pattern(ts, x.tz_offset_s)
    rows = [
        ("Times it lost lock (7 d)", str(len(lost))),
        (
            "Latest",
            f"{_clock(ts[0], x.tz_offset_s)}: {title_of(lost[0]['kind'], lost[0]['detail'])}",
        ),
    ]
    if pat:
        rows.append(("Time pattern", pat))
    return Hit(
        "warn",
        f"The modem lost lock or registration {len(lost)} times in the last 7 days, without restarting.",
        rows,
        [
            f"The modem lost downstream/upstream lock or registration {len(lost)} times in 7 days, "
            f"latest {_clock(ts[0], x.tz_offset_s)}" + (f"; {pat}" if pat else "") + "."
        ],
        first=("timeofday", "intermittent") if pat else ("intermittent",),
        scene=("ds", "us", "modem"),
        tab="events",
    )


def d_reboots(x: Ctx) -> Hit | None:
    rb = x.events_of(("modem_reboot",))
    recent = [e for e in rb if e["ts"] >= x.now - RECENT_S]
    if not recent and len(rb) < REBOOT_WARN:
        return None
    if not rb:
        return None
    fw = x.events_of(("firmware_changed",))
    near = [f for f in fw if any(abs(f["ts"] - r["ts"]) <= FW_WINDOW_S for r in rb)]
    sev = "warn" if len(rb) >= REBOOT_WARN else "info"
    last = rb[0]
    rows = [
        ("Restarts in 7 days", str(len(rb))),
        (
            "Latest",
            f"{_clock(last['ts'], x.tz_offset_s)} ({title_of(last['kind'], last['detail'])})",
        ),
    ]
    if x.has_data and x.modem.get("uptime_seconds") is not None:
        rows.append(("Uptime now", _dur(x.modem["uptime_seconds"])))
    pat = time_pattern([e["ts"] for e in rb], x.tz_offset_s)
    if pat:
        rows.append(("Time pattern", pat))
    if near:
        rows.append(("Firmware change nearby", near[0]["detail"]))
    first: tuple[str, ...] = ()
    if near:
        first = ("update",)
    elif pat:
        first = ("maintenance",)
    return Hit(
        sev,
        f"The modem restarted {_n(len(rb), 'time')} in the last 7 days"
        + (" (a firmware change came with it)." if near else "."),
        rows,
        [
            f"The modem restarted {_n(len(rb), 'time')} in 7 days, latest {_clock(last['ts'], x.tz_offset_s)}"
            + (f"; firmware changed ({near[0]['detail']})" if near else "")
            + (f"; {pat}" if pat else "")
            + "."
        ],
        first=first,
        scene=("modem",),
        tab="events",
    )


def d_flaky(x: Ctx) -> Hit | None:
    if not x.events or not x.poller.get("up"):
        return None
    ev = x.events_of(("scrape_failing",), RECENT_S)
    if len(ev) < FLAKY_MIN:
        return None
    rows = [
        ("Failed-poll episodes in 24 h", str(len(ev))),
        ("Latest reason", ev[0]["detail"] or "unknown"),
    ]
    pat = time_pattern([e["ts"] for e in ev], x.tz_offset_s)
    if pat:
        rows.append(("Time pattern", pat))
    return Hit(
        "info",
        f"The exporter's reads failed {len(ev)} times in the last 24 hours but work now.",
        rows,
        first=("timeofday",) if pat else (),
        scene=("poll",),
        tab="events",
    )


def d_jumps(x: Ctx) -> Hit | None:
    ev = x.events_of(("power_jump",), RECENT_S)
    if len(ev) < JUMP_MIN:
        return None
    rows = [
        ("Sudden level jumps in 24 h", str(len(ev))),
        (
            "Latest",
            f"{_clock(ev[0]['ts'], x.tz_offset_s)}: {title_of(ev[0]['kind'], ev[0]['detail'])}",
        ),
    ]
    return Hit(
        "warn",
        f"Signal levels jumped suddenly {len(ev)} times in the last 24 hours.",
        rows,
        [
            f"Signal power jumped by 3 dB or more {len(ev)} times in 24 h, latest "
            f"{_clock(ev[0]['ts'], x.tz_offset_s)}."
        ],
        scene=("ds", "us"),
        tab="events",
    )


def _dur(s: int) -> str:
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return (f"{d} d " if d else "") + f"{h} h {m} min"


# -- the rule table --------------------------------------------------------------------------
RULES: tuple[Rule, ...] = (
    Rule(
        "exporter_unreachable",
        "The exporter cannot reach the modem",
        "Polls fail with no answer, a timeout or an HTTP error",
        (
            (
                "lan",
                "The network path between the exporter and the modem may be broken (cable, switch, VLAN, firewall or routing change, Wi-Fi drop).",
            ),
            (
                "docker",
                "The exporter's container or pod lost its route to the modem (Docker or Kubernetes network, an address that changed, a restarted network plugin).",
            ),
            ("url", "MODEM_URL points at the wrong address or port."),
            ("modem", "The modem itself is restarting, hung or without power."),
            (
                "busy",
                "The modem's web page is overloaded or only allows one session at a time and someone else is using it.",
            ),
        ),
        (
            "Open the modem's address from another device on the same network as the exporter.",
            "From the exporter's host or container, run curl against MODEM_URL.",
            "Look at the modem's lights and power; compare with the signal-path card.",
            "Check whether anything changed on the network around the time the failures started.",
        ),
        d_unreachable,
    ),
    Rule(
        "exporter_cannot_read",
        "The exporter cannot read the modem's page",
        "The modem answers, but login or parsing fails",
        (
            ("password", "The modem's password changed or MODEM_PASSWORD is wrong."),
            (
                "lockout",
                "The modem locked the login after repeated attempts and needs a few minutes.",
            ),
            ("session", "The modem ended the session (another login, a timeout)."),
            (
                "firmware",
                "A firmware update changed the page and the parser does not recognise it.",
            ),
        ),
        (
            "Log in to the modem's page by hand with the same user and password.",
            "Look at the exporter's log for the exact reason.",
            "If the page looks different after a firmware change, open an issue with a sanitised capture (see docs/fixtures.md).",
        ),
        d_cannot_read,
    ),
    Rule(
        "data_stale",
        "The readings are old",
        "The last reading is older than STALE_AFTER and no failure explains it",
        (
            ("stuck", "The poller is stuck or paused (a slow modem, a long backoff)."),
            ("restart", "The exporter was just started and has not finished its first poll."),
        ),
        (
            "Look at the System tab for the last poll and its duration.",
            "Restart the exporter if the poll time does not move.",
        ),
        d_stale,
    ),
    Rule(
        "not_registered",
        "The modem is not fully registered",
        "Registration steps incomplete, or no channel locked on one side",
        (
            (
                "nods",
                "No downstream signal reaches the modem: a disconnected, damaged or unpowered coax line, or a provider outage.",
            ),
            (
                "nous",
                "The modem hears the provider but is not heard (upstream blocked): a damaged return path, or a provider-side upstream problem.",
            ),
            ("registering", "It is still starting up and working through the registration steps."),
            ("outage", "An outage or maintenance in your area."),
            (
                "provisioning",
                "A provisioning or account problem (a new or unregistered modem, a changed account).",
            ),
        ),
        (
            "Check the coax at the wall and at the modem: finger tight, undamaged, nothing unscrewed or cut.",
            "Wait a few minutes: registration after a restart takes up to about ten minutes.",
            "Look at the provider's outage page or app for your address.",
            "Restart the modem once; if it stays stuck, call the provider with the step it stops at.",
        ),
        d_not_registered,
    ),
    Rule(
        "internet_down",
        "The Internet connection is down",
        "The modem reports its Internet status as not active",
        (
            ("registering", "The modem has not finished registering."),
            ("outage", "A provider outage or maintenance beyond the modem."),
            ("dhcp", "The provider did not hand out an address (provisioning or a DHCP problem)."),
            ("account", "An account or billing restriction."),
            ("modem", "The modem needs a restart."),
        ),
        (
            "Compare with another device plugged straight into the modem.",
            "Check the provider's outage page or app.",
            "Check the registration and lock numbers in this report: if signal is fine, the cause is probably beyond your house.",
            "Restart the modem once.",
        ),
        d_internet_down,
    ),
    Rule(
        "partial_loss",
        "Some channels are not locked",
        "Part of the downstream or upstream channels have lost lock",
        (
            (
                "band",
                "Interference or loss at specific frequencies (noise, a failing amplifier or splitter at those frequencies).",
            ),
            (
                "connector",
                "A poor connector or damaged cable that hurts some frequencies more than others.",
            ),
            (
                "plant",
                "Channel maintenance or a change in the provider's channel plan (usually clears by itself).",
            ),
            ("modem", "A modem tuner or firmware problem (rare)."),
        ),
        (
            "Open the Channels tab and look at the frequencies of the unlocked channels.",
            "Check whether the same channels lose lock again later.",
            "Inspect connectors and splitters; remove any splitter you do not need.",
        ),
        d_partial_loss,
    ),
    Rule(
        "ds_power_high",
        "Downstream power is too high",
        "Downstream power above the good range",
        (
            (
                "close",
                "The signal arrives strong (close to an amplifier or tap) and needs an attenuator.",
            ),
            ("amp", "A provider amplifier or tap is set too high."),
            ("splitter", "A splitter or amplifier in the house that adds gain."),
            ("modem", "A reading problem in the modem (rare)."),
        ),
        (
            "Remove any signal booster or amplifier you own; test again.",
            "Ask the provider whether an attenuator (pad) at the demarcation point suits your line.",
            "Compare values at different times of day to see whether they drift.",
        ),
        d_ds_high,
    ),
    Rule(
        "ds_power_low",
        "Downstream power is too low",
        "Downstream power below the good range",
        (
            (
                "loss",
                "Too much loss on the line: a long run, too many or poor splitters, aged cable.",
            ),
            ("connector", "A loose, corroded or poorly crimped connector."),
            ("damage", "Damaged or water-affected cable outdoors or in a wall."),
            ("tap", "A provider tap or amplifier problem outside the house."),
        ),
        (
            "Tighten every coax connector by hand, from the modem to the wall.",
            "Remove splitters you do not need; test with the modem on the first outlet after the provider's entry point.",
            "Look for kinks, cuts or water in the cable.",
            "If it stays low, the provider needs to check the line.",
        ),
        d_ds_low,
    ),
    Rule(
        "us_power_high",
        "Upstream power is too high",
        "Upstream power above the good range: the modem is shouting to be heard",
        (
            (
                "noise_us",
                "Noise on the return path makes the modem raise its upstream power to compensate.",
            ),
            (
                "loss_us",
                "Loss on the line (splitters, loose or corroded connectors, damaged cable) that the modem has to compensate.",
            ),
            ("far", "The modem sits far from the provider's node (long run)."),
            ("plant_us", "A provider-side upstream problem."),
        ),
        (
            "Remove splitters and test with the modem on the first outlet.",
            "Tighten and inspect connectors; replace any that are corroded.",
            "If upstream power is near the top of the range and levels keep rising, ask the provider to check the return path.",
        ),
        d_us_high,
    ),
    Rule(
        "us_power_low",
        "Upstream power is too low",
        "Upstream power below the good range",
        (
            (
                "close_us",
                "The modem is very close to the provider's equipment and the provider tuned it low.",
            ),
            ("amp_us", "An amplifier in the line adds upstream gain."),
            ("modem", "A reading problem in the modem (rare)."),
        ),
        (
            "Compare with the downstream values: low upstream with normal downstream is often harmless.",
            "Ask the provider only if you also see lost packets or lock losses.",
        ),
        d_us_low,
    ),
    Rule(
        "snr_all_low",
        "Signal-to-noise is low on all downstream channels",
        "SNR below the good range on nearly every downstream channel",
        (
            ("levels", "The signal is too weak or too strong overall, so noise dominates."),
            (
                "house",
                "Noise from inside the house: a poor connector, a bad splitter, a device leaking interference.",
            ),
            ("plant", "Noise on the provider's network shared with your neighbours."),
            ("amp", "A failing amplifier or tap."),
        ),
        (
            "Compare at a quiet time of day and in the evening: noise that follows neighbours' use points at the provider's network.",
            "Remove splitters and test at the first outlet.",
            "Tighten or replace connectors.",
            "Ask the provider whether neighbours report problems.",
        ),
        d_snr_all,
    ),
    Rule(
        "snr_subset_low",
        "Signal-to-noise is low on some channels",
        "SNR below the good range on a subset of downstream channels",
        (
            (
                "lte",
                "Ingress from cellular (LTE) signals around 600 to 700 MHz leaking in through a poor connector or damaged shield.",
            ),
            (
                "band",
                "Interference in a narrow band of frequencies (a device, a faulty amplifier or filter).",
            ),
            (
                "rolloff",
                "Loss rising with frequency (aged cable, a long run, a poor splitter): the highest channels suffer first.",
            ),
            ("plant", "An issue on the provider's network at those frequencies."),
        ),
        (
            "Check which frequencies are affected on the Channels tab.",
            "Replace suspect connectors and splitters; make sure no connector is loose.",
            "Look for a pattern with time of day, or with a nearby device switching on.",
            "Give the provider the frequencies and numbers below.",
        ),
        d_snr_subset,
    ),
    Rule(
        "uncorrectable_clean",
        "Packet loss while signal levels look fine",
        "Uncorrectable codewords although power and SNR are in range",
        (
            (
                "impulse",
                "Impulse noise: short bursts of interference, for example from an appliance, a motor or a loose connector.",
            ),
            ("ingress", "Ingress in a narrow band that the averaged SNR does not show."),
            ("connector", "A poor connector or splitter that fails only intermittently."),
            ("plant", "A problem on the provider's network."),
        ),
        (
            "Note when the errors happen and what else is on at that time (appliances, heating, lights).",
            "Check the Channels tab for the channels with most errors.",
            "Tighten or replace connectors.",
            "If it continues, ask the provider to check the line for noise.",
        ),
        d_unc_clean,
    ),
    Rule(
        "uncorrectable_levels",
        "Packet loss together with weak signal levels",
        "Uncorrectable codewords and some power or SNR values out of range",
        (
            ("levels", "The weak levels themselves cause the errors: fix those first."),
            ("noise", "Noise on top of the level problem."),
        ),
        (
            "Follow the level findings above first (power, SNR).",
            "Check whether the errors disappear when the levels are back in range.",
        ),
        d_unc_levels,
    ),
    Rule(
        "uncorrectable_bursts",
        "Bursts of uncorrectable errors",
        "Short periods with uncorrectable codewords, calm now",
        (
            (
                "timeofday",
                "Something in or near the house that runs at those times (an appliance, heating, lighting) or time-bound noise on the provider's network.",
            ),
            ("impulse", "Impulse noise from a loose connector or a device."),
            ("plant", "A provider-side event."),
        ),
        (
            "Compare the time of each burst on the Events tab with what runs in the house.",
            "Check connectors.",
        ),
        d_bursts,
    ),
    Rule(
        "lock_loss",
        "The modem keeps losing lock",
        "Several lock or registration losses without a restart",
        (
            (
                "timeofday",
                "Something time-bound: a device switching on, heat on the line, or the provider's maintenance.",
            ),
            (
                "intermittent",
                "An intermittent fault: a loose connector, a failing splitter or a damaged cable moving.",
            ),
            ("plant", "Instability on the provider's network."),
            ("power", "An unstable power supply for the modem."),
        ),
        (
            "Check the Events tab for the times and look for a pattern.",
            "Wiggle-test connectors gently while watching the lock count.",
            "Plug the modem straight into a wall outlet, not a power strip with other devices.",
            "Give the provider the times below.",
        ),
        d_lock_loss,
    ),
    Rule(
        "modem_restarts",
        "The modem restarted",
        "Uptime went back to zero",
        (
            ("update", "A firmware update pushed by the provider."),
            ("maintenance", "Scheduled provider maintenance, which often runs at night."),
            ("power", "A power blip, a loose power plug or an unstable outlet."),
            (
                "crash",
                "The modem crashed (overheating, a firmware bug); more likely when it repeats.",
            ),
            ("hands", "Someone restarted or reset it."),
        ),
        (
            "Check the exact times on the Events tab against power cuts or maintenance notices.",
            "Make sure the modem has air around it and a firm power connection.",
            "If it repeats, note the times and tell the provider.",
        ),
        d_reboots,
    ),
    Rule(
        "power_jumps",
        "Signal levels jump",
        "Power moved by 3 dB or more between two polls",
        (
            ("connector", "A connector or cable that makes and breaks contact."),
            ("temperature", "Temperature changes affecting cable or amplifiers."),
            ("plant", "A provider amplifier or tap switching."),
            ("handled", "Someone moved or touched the cable."),
        ),
        (
            "Check the connectors and cable runs for movement.",
            "Compare the times on the Events tab with your own activity.",
        ),
        d_jumps,
    ),
    Rule(
        "exporter_flaky",
        "The exporter's reads fail from time to time",
        "Several failed polls in 24 hours, working now",
        (
            (
                "timeofday",
                "Something that happens at those times (a backup, a Wi-Fi roam, a nightly reboot).",
            ),
            ("busy", "The modem's web page is slow or busy, or someone else logs in to it."),
            ("lan", "Packet loss between the exporter and the modem."),
        ),
        (
            "Check the poll time chart on the History tab.",
            "Raise MODEM_TIMEOUT / POLL_INTERVAL if the modem answers slowly.",
            "Do not stay logged in to the modem's own web page: it allows one session.",
        ),
        d_flaky,
    ),
)

RULES_BY_ID = {r.id: r for r in RULES}


def _ordered(rule: Rule, hit: Hit) -> list[str]:
    causes = [(k, t) for k, t in rule.causes if k not in hit.drop]
    front = [c for k in hit.first for c in causes if c[0] == k]
    rest = [c for c in causes if c not in front]
    return [t for _, t in front + rest]


def _isp_text(ctx: Ctx, findings: list[dict]) -> dict | None:
    bad = [f for f in findings if f["severity"] in ("warn", "crit")]
    if not bad or not ctx.has_data:
        return None
    s, m, tz = ctx.summary, ctx.modem, ctx.tz_offset_s
    lines = []
    ident = " ".join(p for p in (m.get("vendor"), m.get("model")) if p)
    lines.append(
        "Modem: "
        + (ident or "cable modem")
        + (f", firmware {m['firmware']}" if m.get("firmware") else "")
        + "."
    )
    lines.append(f"Readings taken {_clock(ctx.cur['ts'], tz)} (local time of the exporter).")
    if s.get("ds_power_min") is not None:
        lines.append(
            f"Downstream power {_db(s['ds_power_min'])} to {_db(s['ds_power_max'])}, "
            f"SNR {s['ds_snr_min']:.1f} to {s['ds_snr_max']:.1f} dB, "
            f"{s['ds_locked']} of {s['ds_total']} channels locked."
        )
    if s.get("us_power_min") is not None:
        lines.append(
            f"Upstream power {_db(s['us_power_min'])} to {_db(s['us_power_max'])}, "
            f"{s['us_locked']} of {s['us_total']} channels locked."
        )
    e = (s.get("errors") or {}).get("24h")
    if e and e.get("uncorrectable") is not None:
        lines.append(f"Uncorrectable codewords in 24 h: {e['uncorrectable']:,}.")
    if m.get("uptime_seconds") is not None:
        lines.append(f"Modem uptime: {_dur(m['uptime_seconds'])}.")
    lines.append("What I see:")
    items = [line for f in bad for line in f["isp"]]
    lines += ["- " + t for t in items]
    lines.append(
        "Reference bands I compare against are common installer guidance, not your limits."
    )
    return {
        "intro": "If you call your ISP, tell them:",
        "lines": lines,
        "text": "\n".join(lines),
    }


def diagnose(
    cur: dict,
    poller: dict,
    events: list[dict] | None,
    now: float | None = None,
    tz_offset_s: int | None = None,
) -> dict:
    """The /api/v1/diagnosis document."""
    now = time.time() if now is None else now
    if tz_offset_s is None:
        tz_offset_s = time.localtime(now).tm_gmtoff or 0
    ctx = Ctx(cur, poller, events, now, tz_offset_s)
    findings: list[dict] = []
    for order, rule in enumerate(RULES):
        hit = rule.detect(ctx)
        if hit is None:
            continue
        findings.append(
            {
                "id": rule.id,
                "severity": hit.severity,
                "title": rule.title,
                "symptom": rule.symptom,
                "summary": hit.summary,
                "evidence": [{"label": a, "value": b} for a, b in hit.evidence],
                "causes": _ordered(rule, hit),
                "checks": list(rule.checks),
                "isp": hit.isp,
                "focus": {"channels": list(hit.channels), "scene": list(hit.scene), "tab": hit.tab},
                "_o": order,
            }
        )
    findings.sort(key=lambda f: (-_RANK[f["severity"]], f["_o"]))
    for f in findings:
        del f["_o"]
    status = "unknown" if not ctx.has_data and not findings else "ok"
    if findings:
        status = max((f["severity"] for f in findings), key=_RANK.get)
    return {
        "ts": int(now),
        "status": status,
        "checked": len(RULES),
        "findings": findings,
        "isp": _isp_text(ctx, findings),
        "history": events is not None,
        "note": (
            "Possible causes only: the exporter sees what the modem's status page shows, nothing "
            "of the cabling. Levels are judged against common installer guidance (Signal levels "
            "on the About tab)."
        ),
    }
