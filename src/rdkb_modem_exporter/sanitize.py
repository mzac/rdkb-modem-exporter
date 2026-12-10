"""Redaction of a captured modem page so it can be committed as a test fixture."""

from __future__ import annotations

import ipaddress
import re

from bs4 import BeautifulSoup, Comment, NavigableString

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


_BUTTONS = ("submit", "button", "reset")


def _text(tag) -> str:
    return re.sub(r"\s+", " ", tag.get_text(" ").replace("\xa0", " ")).strip()


def _label_key(lab) -> str:
    return _text(lab).lower().rstrip(":").strip()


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
    # every span.value in the document, wherever it sits; its label is the nearest preceding
    # sibling span.readonlyLabel, and only the first value after a label is paired with it
    for val in soup.select("span.value"):
        lab = val.find_previous_sibling("span", class_="readonlyLabel")
        key = ""
        if lab is not None and lab.find_next_sibling("span", class_="value") is val:
            key = _label_key(lab)
        text = _text(val)
        if not text:
            continue
        if key in SAFE_LABELS:
            token = f"@@KEEP{len(kept)}@@"
            kept[token] = text
            val.string = token
        else:
            val.string = "REDACTED"
            n += 1
    report.append(f"form values redacted (label not on the allowlist or no label): {n}")

    n = 0
    for inp in soup.find_all("input"):
        if (inp.get("type") or "text").lower() not in _BUTTONS and inp.get("value"):
            inp["value"] = ""
            n += 1
    for ta in soup.find_all("textarea"):
        if ta.get_text():
            ta.clear()
            n += 1
    report.append(f"input/textarea values emptied: {n}")

    comments = soup.find_all(string=lambda t: isinstance(t, Comment))
    for c in comments:
        # drop the blank line the comment leaves too, so a second pass changes nothing
        nxt = c.next_sibling
        if isinstance(nxt, NavigableString) and not nxt.strip() and not isinstance(nxt, Comment):
            prv = c.previous_sibling
            if isinstance(prv, NavigableString) and not prv.strip():
                nxt.extract()
        c.extract()
    report.append(f"HTML comments removed: {len(comments)}")

    n = 0
    for tag in soup.find_all(True):
        for attr in list(tag.attrs):
            low = attr.lower()
            if low.startswith(("on", "data-")) or low in ("title", "placeholder"):
                del tag[attr]
                n += 1
    report.append(f"event/data/title attributes removed: {n}")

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
