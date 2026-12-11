"""Addressing information (2.1): what the stats page and the connection-status page show about
the modem's addresses, parsed tolerantly and gated by ``EXPOSE_WAN_IP``.

Rules: every address is validated with :mod:`ipaddress` (anything else is ``None``); a blank
field is ``None``; with ``expose=False`` no address is kept at all (only states and lease
countdowns, which are not addresses); addresses never reach a metric label.
"""

from __future__ import annotations

import ipaddress
import re

__all__ = ["parse_setup_blocks", "parse_connection_blocks", "build", "ip_of", "prefix_len"]

_DHMS = re.compile(r"\b([dhms])\s*:\s*(\d+)", re.I)
_LEASE = re.compile(r"(\d+)\s*d\w*\s*[: ]\s*(\d+)\s*h\w*\s*[: ]\s*(\d+)\s*m", re.I)
_MULT = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_STATE = re.compile(r"[A-Za-z][A-Za-z ]{0,23}")


def ip_of(text: str | None, version: int | None = None) -> str | None:
    """One valid, normalised IP address or None (unspecified 0.0.0.0 / :: count as blank)."""
    t = (text or "").strip().split("%", 1)[0].strip()
    try:
        a = ipaddress.ip_address(t)
    except ValueError:
        return None
    if a.is_unspecified or (version and a.version != version):
        return None
    return str(a)


def _ips(text: str | None, version: int | None = None) -> list[str]:
    out = []
    for tok in re.split(r"[\s,;]+", (text or "").strip()):
        a = ip_of(tok, version)
        if a and a not in out:
            out.append(a)
    return out


def _net(text: str | None) -> str | None:
    """A prefix such as 2001:db8:1::/56 (a bare address is kept as an address)."""
    t = (text or "").strip()
    if "/" not in t:
        return ip_of(t, 6)
    try:
        n = ipaddress.ip_network(t, strict=False)
    except ValueError:
        return None
    return None if n.prefixlen == 0 else str(n)


def prefix_len(mask: str | None) -> int | None:
    a = ip_of(mask, 4)
    if a is None:
        return None
    try:
        return ipaddress.ip_network("0.0.0.0/" + a).prefixlen
    except ValueError:  # not a netmask
        return None


def _dur(text: str | None) -> int | None:
    """ "2d:4h:5m" or "D:0 H:1 M:2 S:3" to seconds; blank / unparsable = None."""
    m = _LEASE.search(text or "")
    if m:
        d, h, mi = (int(x) for x in m.groups())
        return d * 86400 + h * 3600 + mi * 60
    found = _DHMS.findall(text or "")
    if not found:
        return None
    return sum(int(n) * _MULT[u.lower()] for u, n in found)


def _state(text: str | None) -> str | None:
    t = " ".join((text or "").split())
    return t if _STATE.fullmatch(t) else None


def _ver(rows: dict, key: str, version: int, expose: bool) -> str | None:
    return ip_of(rows.get(key), version) if expose else None


def _any(d: dict) -> bool:
    return any(v not in (None, [], {}) for v in d.values())


def parse_setup_blocks(blocks: list[tuple[str, dict[str, str]]], expose: bool) -> dict | None:
    """The stats page: ``{"wan": {...}, "cm": {...}, "mta": {...}}`` (parts without data absent)."""
    wan_rows: dict[str, str] = {}
    named: dict[str, dict[str, str]] = {}
    for head, rows in blocks:
        h = head.lower()
        if "wan ip address (ipv4)" in rows and not wan_rows:
            wan_rows = rows
        elif "cm dhcp parameters" in h:
            named["cm"] = rows
        elif "cm ip time remaining" in h:
            named["cm_t"] = rows
        elif "mta dhcp parameters" in h:
            named["mta"] = rows
        elif "mta ip time remaining" in h:
            named["mta_t"] = rows
        elif "mta dhcp option 6" in h:
            named["mta_dns"] = rows
    out: dict = {}
    wan = {
        "ipv4": _ver(wan_rows, "wan ip address (ipv4)", 4, expose),
        "gateway_v4": _ver(wan_rows, "wan default gateway address (ipv4)", 4, expose),
        "dns_v4": [
            a
            for k in ("primary dns server (ipv4)", "secondary dns server (ipv4)")
            for a in (_ips(wan_rows.get(k), 4) if expose else [])
        ],
        "ipv6": _ver(wan_rows, "wan ip address (ipv6)", 6, expose),
        "gateway_v6": _ver(wan_rows, "wan default gateway address (ipv6)", 6, expose),
        "delegated_prefix": _net(wan_rows.get("delegated prefix (ipv6)")) if expose else None,
        "dns_v6": [
            a
            for k in ("primary dns server (ipv6)", "secondary dns server (ipv6)")
            for a in (_ips(wan_rows.get(k), 6) if expose else [])
        ],
        "link_local": _ver(wan_rows, "wan link local address (ipv6)", 6, expose),
        "dhcp_v4": _dhcp(wan_rows, "dhcp client (ipv4)", "dhcp lease expire time (ipv4)"),
        "dhcp_v6": _dhcp(wan_rows, "dhcp client (ipv6)", "dhcp lease expire time (ipv6)"),
    }
    if _any({k: v for k, v in wan.items() if k not in ("dhcp_v4", "dhcp_v6")}) or any(
        wan[k] for k in ("dhcp_v4", "dhcp_v6")
    ):
        out["wan"] = wan
    cm_rows, cm_t = named.get("cm", {}), named.get("cm_t", {})
    cm = {
        "ip": _ver(cm_rows, "cm ip address", 4, expose),
        "mask": _ver(cm_rows, "cm subnet mask", 4, expose),
        "gateway": _ver(cm_rows, "cm ip gateway", 4, expose),
        "tftp": _ver(cm_rows, "cm tftp server", 4, expose),
        "time_server": _ver(cm_rows, "cm time server", 4, expose),
        "lease_s": _dur(cm_t.get("dhcp lease time")),
        "renew_s": _dur(cm_t.get("dhcp renew time")),
        "rebind_s": _dur(cm_t.get("dhcp rebind time")),
    }
    if _any(cm) and (cm["ip"] or any(cm[k] for k in ("lease_s", "renew_s", "rebind_s"))):
        out["cm"] = cm
    mrows, mt, md = named.get("mta", {}), named.get("mta_t", {}), named.get("mta_dns", {})
    mta = {
        "ip": _ver(mrows, "mta ip address", 4, expose),
        "mask": _ver(mrows, "mta ip subnet mask", 4, expose),
        "gateway": _ver(mrows, "mta ip gateway", 4, expose),
        "dns": [
            a
            for k in ("network primary dns", "network secondary dns")
            for a in (_ips(md.get(k)) if expose else [])
        ],
        "lease_s": _dur(mt.get("dhcp lease time")),
    }
    if _any(mta) and (mta["ip"] or mta["lease_s"]):
        out["mta"] = mta
    return out or None


def _dhcp(rows: dict, state_key: str, lease_key: str) -> dict | None:
    d = {"state": _state(rows.get(state_key)), "lease_remaining_s": _dur(rows.get(lease_key))}
    return d if _any(d) else None


def parse_connection_blocks(blocks: list[tuple[str, dict[str, str]]], expose: bool) -> dict | None:
    """The connection-status page: the LAN side ("Local IP Network") and the WAN summary."""
    out: dict = {}
    lan_rows: dict[str, str] = {}
    wan_rows: dict[str, str] = {}
    for head, rows in blocks:
        if "local ip" in head.lower():
            lan_rows = lan_rows or rows
        else:
            for k, v in rows.items():
                wan_rows.setdefault(k, v)
    srv = lan_rows.get("dhcpv4 server")
    lan = {
        "ipv4": ip_of(lan_rows.get("ip address (ipv4)"), 4),
        "mask": ip_of(lan_rows.get("subnet mask"), 4),
        "dhcp_server": ip_of(srv, 4) or _state(srv),
        "dhcp_lease_s": _dur(lan_rows.get("dhcpv4 lease time")),
        "gateway_ll_v6": _ver(lan_rows, "link local gateway address (ipv6)", 6, expose),
        "gateway_v6": _ver(lan_rows, "global gateway address (ipv6)", 6, expose),
        "delegated_prefix": _net(lan_rows.get("delegated prefix")) if expose else None,
        "dns_v6": _ips(lan_rows.get("ipv6 dns"), 6) if expose else [],
    }
    if lan["dhcp_server"] and not _state(srv):
        lan["dhcp_server"] = lan["dhcp_server"] if expose else None
    if _any(lan):
        out["lan"] = lan
    if any(k.startswith(("wan ip", "wan ipv6", "dhcp")) for k in wan_rows):
        w = {
            "ipv4": ip_of(
                wan_rows.get("wan ip address (ipv4)") or wan_rows.get("wan ip address"), 4
            )
            if expose
            else None,
            "ipv6": _ver(wan_rows, "wan ip address (ipv6)", 6, expose)
            or _ver(wan_rows, "wan ipv6 address", 6, expose),
            "dhcp_state": _state(wan_rows.get("dhcp client")),
            "lease_remaining_s": _dur(wan_rows.get("dhcp expire time")),
        }
        if _any(w):
            out["wan"] = w
    return out or None


_PRIVATE_KEEP = ("ipv4", "mask", "cidr", "dhcp_server", "prefix_len")


def _is_addr(v) -> bool:
    return isinstance(v, str) and (ip_of(v) is not None or _net(v) is not None or "/" in v)


def _hide(doc: dict) -> dict:
    """Defence in depth: whatever an older snapshot kept, no address leaves with expose=False
    (the private LAN side, 10.0.0.1 and its mask, is not a public address)."""

    def walk(v):
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [x for x in v if not _is_addr(x)]
        return None if _is_addr(v) else v

    out = {k: (walk(x) if k != "lan" or x is None else _hide_lan(x)) for k, x in doc.items()}
    return out


def _hide_lan(lan: dict) -> dict:
    return {
        k: (
            v
            if k in _PRIVATE_KEEP
            else (None if _is_addr(v) else ([] if isinstance(v, list) else v))
        )
        for k, v in lan.items()
    }


def _pick(*vals):
    for v in vals:
        if v not in (None, [], ""):
            return v
    return None


def build(
    setup: dict | None, conn: dict | None, bridge_mode: bool | None, expose: bool
) -> dict | None:
    """The ``modem.network`` document of /api/v1/current (None when nothing is known)."""
    setup, conn = setup or {}, conn or {}
    w = setup.get("wan") or {}
    cw = conn.get("wan") or {}
    wan = {
        "ipv4": _pick(w.get("ipv4"), cw.get("ipv4")),
        "gateway_v4": w.get("gateway_v4"),
        "dns_v4": list(w.get("dns_v4") or []),
        "ipv6": _pick(w.get("ipv6"), cw.get("ipv6")),
        "gateway_v6": w.get("gateway_v6"),
        "delegated_prefix": w.get("delegated_prefix"),
        "dns_v6": list(w.get("dns_v6") or []),
        "link_local": w.get("link_local"),
        "dhcp_v4": w.get("dhcp_v4")
        or (
            {"state": cw.get("dhcp_state"), "lease_remaining_s": cw.get("lease_remaining_s")}
            if cw.get("dhcp_state") or cw.get("lease_remaining_s") is not None
            else None
        ),
        "dhcp_v6": w.get("dhcp_v6"),
        "subnet_mask": None,  # no page of this firmware shows the WAN netmask
    }
    lan = conn.get("lan") if bridge_mode is not True else None
    if lan:
        lan = {**lan, "prefix_len": prefix_len(lan.get("mask")), "dhcp_pool": None}
        lan["cidr"] = (
            f"{lan['ipv4']}/{lan['prefix_len']}" if lan["ipv4"] and lan["prefix_len"] else None
        )
    doc = {
        "mode": None if bridge_mode is None else ("bridge" if bridge_mode else "router"),
        "addresses_shown": bool(expose),
        "wan": wan,
        "cm": setup.get("cm"),
        "mta": setup.get("mta"),
        "lan": lan,
    }
    if not expose:
        doc = _hide(doc)
    has = _any(doc["wan"]) or any(doc[k] for k in ("cm", "mta", "lan"))
    return doc if has or doc["mode"] else None
