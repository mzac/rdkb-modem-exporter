"""Extended pages (2.1): a registry of the few read-only pages that are fetched besides the stats
page, and allowlisted parsers for them.

Rules (design 3.1): GET only, no page is ever fetched unless it is listed here, a parser reads
only the fields named below (never MACs, host names, SSIDs, serials or keys), and a page that
does not look as expected gives ``None``, never an exception.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

from bs4 import BeautifulSoup

from rdkb_modem_exporter import network

__all__ = ["PAGES", "PageSpec", "check_registry", "parse_page", "to_bytes", "to_bits_per_s"]


@dataclass(frozen=True)
class PageSpec:
    name: str
    path: str
    interval: int  # seconds between reads
    timeout: float = 10.0


PAGES: tuple[PageSpec, ...] = (
    PageSpec("connection_status", "/connection_status.jst", 600),
    PageSpec("hardware", "/hardware.jst", 600),
    PageSpec("lan", "/lan.jst", 600),
)

FORBIDDEN = ("logout", "loggedout", "reboot", "restore", "reset", "wps", "edit", "add", "download",
             "actionhandler", "ajaxset", "network_diagnostic")  # fmt: skip


def check_registry(pages=PAGES) -> list[str]:
    """Problems with a registry (empty = fine). Also used by the tests and by the client."""
    bad = []
    for p in pages:
        low = p.path.lower()
        if not re.fullmatch(r"/[a-z_]+\.jst", low) or any(t in low for t in FORBIDDEN):
            bad.append(p.path)
    return bad


_UNITS = {"b": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3}


def to_bytes(text: str | None) -> int | None:
    m = re.fullmatch(r"\s*([\d.]+)\s*([kmg]?b)(?:ytes?)?\s*", text or "", re.I)
    if not m:
        return None
    return int(float(m.group(1)) * _UNITS[m.group(2).lower()])


def to_bits_per_s(text: str | None) -> int | None:
    m = re.search(r"([\d.]+)\s*([mg]?)(?:bps|b/s)", text or "", re.I)
    if not m:
        return None
    mult = {"": 1, "m": 10**6, "g": 10**9}[m.group(2).lower()]
    return int(float(m.group(1)) * mult)


def _blocks(html: str) -> list[tuple[str, dict[str, str]]]:
    return blocks_of(BeautifulSoup(html, "lxml"))


def blocks_of(soup) -> list[tuple[str, dict[str, str]]]:
    """[(heading, {label: value})] of every ``div.module`` (the page's own layout)."""
    out = []
    for mod in soup.select("div.module"):
        h = mod.find("h2")
        rows: dict[str, str] = {}
        for lab in mod.select("span.readonlyLabel"):
            val = lab.find_next_sibling("span", class_="value")
            if val is not None:
                key = lab.get_text(" ", strip=True).rstrip(":").strip().lower()
                rows.setdefault(key, val.get_text(" ", strip=True))
        out.append((h.get_text(" ", strip=True) if h else "", rows))
    return out


def _hardware(html: str) -> dict | None:
    mem = {}
    for _, rows in _blocks(html):
        for key, kind in (
            ("dram total memory", "dram_total"),
            ("dram used memory", "dram_used"),
            ("dram available memory", "dram_available"),
            ("flash total memory", "flash_total"),
            ("flash used memory", "flash_used"),
            ("flash available memory", "flash_available"),
        ):
            v = to_bytes(rows.get(key))
            if v is not None:
                mem[kind] = v
    return {"memory": mem} if mem else None


def _lan(html: str) -> dict | None:
    ports = []
    for head, rows in _blocks(html):
        m = re.fullmatch(r"LAN Ethernet Port (\d+)", head, re.I)
        if not m:
            continue
        status = rows.get("lan ethernet link status")
        if status is None:
            continue
        ports.append(
            {
                "port": int(m.group(1)),
                "up": status.strip().lower() in ("active", "up", "connected"),
                "speed_bps": to_bits_per_s(rows.get("connection speed")),
            }
        )
    return {"ports": ports} if ports else None


def _connection(html: str, expose: bool = True) -> dict | None:
    blocks = _blocks(html)
    out: dict = {}
    for _, rows in blocks:
        for key, val in rows.items():
            if key.startswith("no of clients connected") and val.strip().isdigit():
                out["lan_clients"] = int(val.strip())
                break
        if "lan_clients" in out:
            break
    with contextlib.suppress(Exception):  # the addresses are a bonus; the client count stays
        out.update(network.parse_connection_blocks(blocks, expose) or {})
    return out or None


_PARSERS = {"connection_status": _connection, "hardware": _hardware, "lan": _lan}


def parse_page(name: str, html: str, expose: bool = True) -> dict | None:
    try:
        if name == "connection_status":
            return _connection(html, expose)
        return _PARSERS[name](html)
    except Exception:  # noqa: BLE001 - a page that changed shape must not hurt the poller
        return None
