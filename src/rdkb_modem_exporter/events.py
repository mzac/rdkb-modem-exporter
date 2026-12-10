"""Severity and human titles of the derived events (raw ``kind`` and ``detail`` stay in the API).

Severity: ``info`` | ``warn`` | ``crit``. One poll's events share an incident id (the poll time),
so the UI can show the worst one as the headline and fold the rest.
"""

from __future__ import annotations

import re

_ORDER = {"info": 0, "warn": 1, "crit": 2}
_ARROW = re.compile(r"(-?\d+)\s*->\s*(-?\d+)")
_BANDS = {"na": -1, "good": 0, "marginal": 1, "bad": 2}


def worse(a: str, b: str) -> bool:
    return _ORDER.get(a, 0) > _ORDER.get(b, 0)


def severity_of(kind: str, detail: str = "") -> str:
    if kind in ("modem_reboot", "internet_down"):
        return "crit"
    if kind in ("scrape_failing", "firmware_changed", "bridge_mode_changed", "power_jump"):
        return "warn"
    if kind in ("foreign_admin_login",):
        return "warn"
    if kind in ("ds_locked_changed", "us_locked_changed"):
        m = _ARROW.search(detail)
        return "warn" if m and int(m.group(2)) < int(m.group(1)) else "info"
    if kind == "registration_changed":
        return "crit" if detail.startswith("incomplete") else "info"
    if kind == "signal_band_changed":
        m = re.match(r"(\w+) -> (\w+)", detail)
        if m and _BANDS.get(m.group(2), 0) > _BANDS.get(m.group(1), 0):
            return "crit" if m.group(2) == "bad" else "warn"
        return "info"
    if kind == "uncorrectable_burst":
        return "crit" if detail.startswith("crit") else "warn"
    if kind == "lan_port_changed":
        return "warn" if "slower" in detail else "info"
    return "info"


def _dur(s: int) -> str:
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return (f"{d} d " if d else "") + (f"{h} h" if (h or d) else f"{m} min")


def title_of(kind: str, detail: str = "") -> str:
    """A sentence for the event; falls back to the kind for ones this version does not know."""
    m = _ARROW.search(detail)
    a, b = (m.group(1), m.group(2)) if m else ("", "")
    if kind == "modem_reboot":
        prev = re.search(r"uptime (\d+)", detail)
        return "Modem restarted" + (f" after {_dur(int(prev.group(1)))}" if prev else "")
    if kind == "scrape_failing":
        return f"Exporter could not read the modem: {detail or 'unknown reason'}"
    if kind == "scrape_recovered":
        return "Reading the modem again"
    if kind == "internet_down":
        return "Internet connection went down"
    if kind == "internet_up":
        return "Internet connection is back"
    if kind == "ds_locked_changed":
        return f"Downstream channels locked: {a} -> {b}"
    if kind == "us_locked_changed":
        return f"Upstream channels locked: {a} -> {b}"
    if kind == "channels_changed":
        return "The channel list changed (" + detail + ")"
    if kind == "counters_reset":
        return "Error counters were reset by the modem"
    if kind == "wan_ip_changed":
        return "WAN address changed"
    if kind == "registration_changed":
        return (
            "Modem is re-registering: " + detail.split(": ", 1)[-1]
            if detail.startswith("incomplete")
            else "Modem registration is complete again"
        )
    if kind == "primary_channel_changed":
        return f"Primary downstream channel changed: {a} -> {b}"
    if kind == "firmware_changed":
        return "Firmware changed: " + detail
    if kind == "signal_band_changed":
        return "Signal is now " + detail.replace(" -> ", " (was ").replace(": ", "): ", 1)
    if kind == "power_jump":
        return detail[:1].upper() + detail[1:]
    if kind == "uncorrectable_burst":
        return "Burst of uncorrectable errors: " + detail.split(": ", 1)[-1]
    if kind == "uncorrectable_burst_end":
        return "Uncorrectable errors stopped"
    if kind == "lease_renewed":
        return "DHCP lease renewed"
    if kind == "lan_port_changed":
        return "Ethernet port " + detail.replace(" slower", "")
    if kind == "bridge_mode_changed":
        return "Bridge mode changed: " + detail
    if kind == "app_start":
        return "Exporter started" + (f" (v{detail})" if detail else "")
    if kind == "foreign_admin_login":
        return "Someone logged in to the modem's web page"
    return kind.replace("_", " ")
