"""Redaction of a captured modem page so it can be committed as a test fixture."""

from __future__ import annotations

import ipaddress
import re

from bs4 import BeautifulSoup

# Allowlist: a form value is kept ONLY when its label is listed here. Everything else on the
# page (addresses, MACs, serial, SSID, passwords, WPS PIN, DNS, account data ...) is redacted.
# (The 1.x-era design only redacted by blocklist; the real page showed a "WPS PIN" that a
# blocklist missed, so the rule is an allowlist.)
SAFE_LABELS = frozenset(
    {
        "internet",
        "local time",
        "system uptime",
        "dhcp client (ipv4)",
        "dhcp client (ipv6)",
        "initialize hardware",
        "acquire downstream channel",
        "upstream ranging",
        "dhcp bound",
        "set time-of-day",
        "configuration file download",
        "registration",
        "hw version",
        "vendor",
        "boot version",
        "model",
        "product type",
        "flash part",
        "download version",
        "core version",
        "device status",
        "port detail",
    }
)
_MAC = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6 = re.compile(r"(?<![0-9A-Za-z:.])[0-9A-Fa-f:]{3,}(?![0-9A-Za-z:.])")
_PRIVATE = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
]


class SanitizeAbort(Exception):
    """A secret is still in the output: nothing must be written."""


def _ipv4_sub(m: re.Match) -> str:
    try:
        ip = ipaddress.ip_address(m.group(0))
    except ValueError:
        return m.group(0)
    if any(ip in n for n in _PRIVATE):
        return m.group(0)
    return "203.0.113.1"


def sanitize_html(html: str, secrets: list[str] | tuple[str, ...] = ()) -> tuple[str, list[str]]:
    """Return (sanitized html, report lines). Raises :class:`SanitizeAbort`."""
    report: list[str] = []
    soup = BeautifulSoup(html, "lxml")

    n = 0
    kept: dict[str, str] = {}
    for row in soup.select("div.form-row"):
        labels, values = row.select("span.readonlyLabel"), row.select("span.value")
        for lab, val in zip(labels, values, strict=False):
            key = re.sub(r"\s+", " ", lab.get_text(" ").replace("\xa0", " ")).strip().lower()
            key = key.rstrip(":").strip()
            text = re.sub(r"\s+", " ", val.get_text(" ")).strip()
            if key in SAFE_LABELS:
                if text:
                    token = f"@@KEEP{len(kept)}@@"
                    kept[token] = text
                    val.string = token
            elif text:
                val.string = "REDACTED"
                n += 1
    report.append(f"form values redacted (label not on the allowlist): {n}")

    n = 0
    for inp in soup.find_all("input"):
        if (inp.get("type") or "").lower() in ("password", "hidden") and inp.get("value"):
            inp["value"] = ""
            n += 1
    report.append(f"password/hidden input values emptied: {n}")

    scripts = soup.find_all("script")
    for s in scripts:
        s.clear()
    report.append(f"script bodies removed: {len(scripts)}")

    out = str(soup)
    counts = {"mac": 0, "ipv4": 0, "ipv6": 0}

    def _mac(_m):
        counts["mac"] += 1
        return "00:00:00:00:00:00"

    def _v4(m):
        r = _ipv4_sub(m)
        if r != m.group(0):
            counts["ipv4"] += 1
        return r

    def _v6(m):
        tok = m.group(0)
        try:
            ipaddress.IPv6Address(tok)
        except ValueError:
            return tok  # clock times, MACs and other colon strings are not IPv6
        counts["ipv6"] += 1
        return "2001:db8::1"

    out = _IPV6.sub(_v6, out)
    out = _MAC.sub(_mac, out)
    out = _IPV4.sub(_v4, out)
    report.append(f"MAC addresses replaced: {counts['mac']}")
    report.append(f"public IPv4 addresses replaced: {counts['ipv4']}")
    report.append(f"IPv6 addresses replaced: {counts['ipv6']}")

    for token, text in kept.items():
        out = out.replace(token, text.replace("&", "&amp;").replace("<", "&lt;"))

    for s in secrets:
        if s and len(s) >= 4 and s in out:
            raise SanitizeAbort("a configured secret still appears in the sanitized page")
    return out, report
