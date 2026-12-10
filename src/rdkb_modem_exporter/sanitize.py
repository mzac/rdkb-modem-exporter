"""Redaction of a captured modem page so it can be committed as a test fixture.

Default-deny: only the content area of a page is kept, and every text node in it must be on a
list (labels, static page text) or match a grammar (number + unit, lock words, enum words ...)
or it becomes ``REDACTED``. Before anything is written a canary check compares the raw page's
private values with the output and aborts when one survived.
"""

from __future__ import annotations

import ipaddress
import re

from bs4 import BeautifulSoup, Comment, NavigableString

from rdkb_modem_exporter.sanitize_static import STATIC

_G = {
    "word": r"[A-Za-z][A-Za-z ,()/+-]{0,40}",
    "token": r"[A-Za-z0-9._ /+&:-]{1,70}",
    "count": r"\d{1,5}",
    "size": r"\d{1,6}(?:\.\d+)? ?(?:KB|MB|GB)",
    "freq": r"\d{1,5}(?:\.\d+)? ?(?:MHz|GHz)",
    "speed": r"(?:\d{1,6} ?[MG]bps|Not Applicable|N/A)",
    "duration": r"[\dA-Za-z: ]{1,40}",
    "time": r"\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}:\d{2}",
    "moca": r"[A-Za-z0-9]{1,6} ?\(\d{3,5} MHz\)|[A-Za-z ]{0,20}",
    "protocols": r"[A-Z](?:,[A-Z]{1,2}){0,5}",
    "security": (
        r"(?:WPA\d?(?:/WPA\d)?(?:-(?:PSK|Enterprise|SAE))?|WEP|None|Open)"
        r"(?: \((?:AES|TKIP|AES\+TKIP)\))?"
    ),
}
_GRAMMAR = {k: re.compile(v) for k, v in _G.items()}

# Allowlist: label -> grammar. A form value is kept ONLY when its label is listed here AND the
# text fits the grammar. Everything else (addresses, MACs, serial, SSID, passwords, WPS PIN,
# DNS, account data ...) is redacted: the real page showed a "WPS PIN" a blocklist missed.
ALLOWED_VALUES = {
    "internet": "word",
    "local time": "time",
    "system uptime": "duration",
    "dhcp client (ipv4)": "word",
    "dhcp client (ipv6)": "word",
    "initialize hardware": "word",
    "acquire downstream channel": "word",
    "upstream ranging": "word",
    "dhcp bound": "word",
    "set time-of-day": "word",
    "configuration file download": "word",
    "registration": "word",
    "hw version": "token",
    "hardware revision": "token",
    "vendor": "token",
    "boot version": "token",
    "model": "token",
    "product type": "token",
    "flash part": "size",
    "download version": "token",
    "core version": "token",
    "device status": "word",
    "port detail": "word",
    "processor speed": "freq",
    "dram total memory": "size",
    "dram used memory": "size",
    "dram available memory": "size",
    "flash total memory": "size",
    "flash used memory": "size",
    "flash available memory": "size",
    "software image name": "token",
    "advanced services": "token",
    "packet cable": "token",
    "current operational mode": "word",
    "wan network status": "word",
    "dhcpv4 server": "word",
    "dhcpv4 lease time": "duration",
    "dhcp lease expire time (ipv4)": "duration",
    "no of clients connected": "count",
    "no of nodes": "count",
    "moca network": "word",
    "moca privacy": "word",
    "moca channel": "moca",
    "lan ethernet link status": "word",
    "connection speed": "speed",
    "wi-fi link status": "word",
    "supported protocols": "protocols",
    "security": "security",
    "firewall security level": "word",
}
SAFE_LABELS = frozenset(ALLOWED_VALUES)  # kept for callers that import the old name

_CELL = re.compile(
    r"-?\d+(?:\.\d+)?(?: ?(?:MHz|GHz|kHz|dBmV|dB|%|Mbps|Gbps|MB|KB|GB|QAM|Msym/s|ksym/s))?"
    r"|\d{1,2}:\d{2}:\d{2}"
    r"|(?:Not )?[Ll]ocked|Unlocked|Upstream|Downstream|ATDMA|SCDMA|TDMA|OFDMA?|QAM|\d+ ?QAM"
    r"|Active|Inactive|Enabled|Disabled|Yes|No|Not Applicable|N/A|[:*-]"
    r"|\*?Channel ID \d+ is the Primary channel\.?"
    r"|REDACTED|REDACTED-HEADING"
)
# a text that carries private data on its face is never kept, whatever the lists say
_SCRIPT_VARS = {
    "isBridge": r"[A-Za-z-]{1,20}",
    "HTTP": r"true|false",
    "HTTPS": r"true|false",
    "HTTPPORT": r"\d{1,5}",
    "HTTPSPORT": r"\d{1,5}",
}
_BLOCKED_LABEL = re.compile(
    r"serial|mac|ssid|network name|password|pin\b|key|host|fqdn|boot file|address|\bip\b|gateway"
    r"|dns|prefix|name|passphrase|secret|token|server|user",
    re.I,
)
_BRIDGE_TEXT = "The Device is currently in Bridge Mode."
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


def _heading_ok(text: str) -> bool:
    return text in STATIC


def _cell_ok(text: str) -> bool:
    return bool(_CELL.fullmatch(text)) or text in STATIC or text == _BRIDGE_TEXT


def _canaries(soup, secrets) -> set[str]:
    """Strings in the RAW page that must not survive: private values, input values, the
    text of headings and heading child spans (the SSID path), cells and loose text the rules
    will blank, and the configured secrets. Computed independently of the rules (own checks)."""
    out: set[str] = set(secrets)
    static = lambda x: bool(_CELL.fullmatch(x)) or x in STATIC or x == _BRIDGE_TEXT  # noqa: E731
    for val in soup.select("span.value"):
        lab = val.find_previous_sibling("span", class_="readonlyLabel")
        key = _label_key(lab) if lab is not None else ""
        txt = _text(val)
        g = ALLOWED_VALUES.get(key)
        if g is not None:
            if not _GRAMMAR[g].fullmatch(txt):
                out.add(txt)
        elif not key or _BLOCKED_LABEL.search(key):
            out.add(txt)
    for inp in soup.find_all("input"):
        if (inp.get("type") or "text").lower() not in _BUTTONS and inp.get("value"):
            out.add(inp["value"])
    for sp in soup.select("h1 span, h2 span, h3 span, legend span"):
        out.add(_text(sp))
    for h in soup.select("h1, h2, h3, legend"):
        for t in h.find_all(string=True, recursive=False):
            x = " ".join(str(t).split())
            if x and not static(x):
                out.add(x)
    for td in soup.find_all(["td", "th"]):
        txt = _text(td)
        if td.select("span.readonlyLabel, label"):
            continue  # a cell that holds a label: the label text is static
        if txt and not txt.endswith(":") and not static(txt):
            out.add(txt)
    return {
        c.strip()
        for c in out
        if c
        and len(c.strip()) >= 4
        and not c.strip().startswith("REDACTED")
        and c.strip() not in STATIC
    }


def _grammar_ok(label_key: str, text: str) -> bool:
    g = ALLOWED_VALUES.get(label_key)
    return g is not None and bool(_GRAMMAR[g].fullmatch(text))


def scrub_network(out: str) -> tuple[str, dict]:
    """MAC / IPv4 / IPv6 replacement on a piece of text."""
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
    return out, counts


def sanitize_html(html: str, secrets: list[str] | tuple[str, ...] = ()) -> tuple[str, list[str]]:
    """Return (sanitized html, report lines). Raises :class:`SanitizeAbort`."""
    report: list[str] = []
    raw = BeautifulSoup(html, "lxml")
    canaries = _canaries(raw, [s for s in secrets if s])

    # script variables worth keeping, read from the raw page before anything is dropped
    stubs = []
    for sc in raw.find_all("script"):
        for name, grammar in _SCRIPT_VARS.items():
            m = re.search(rf"\bvar\s+{name}\s*=\s*[\"']?({grammar})[\"']?\s*;", sc.get_text())
            if m and name not in [x[0] for x in stubs]:
                stubs.append((name, m.group(1)))
    bridge = any(_BRIDGE_TEXT in _text(p) for p in raw.find_all("p"))
    content = raw.find(id="content")

    soup = BeautifulSoup("<html><head></head><body></body></html>", "lxml")
    body = soup.body
    if bridge:
        div = soup.new_tag("div", id="bridmess")
        p = soup.new_tag("p", attrs={"class": "bridmar"})
        p.string = _BRIDGE_TEXT
        div.append(p)
        body.append(div)
    if content is not None:
        content.extract()
        body.append(content)
        report.append("kept the content area only (header, navigation, footer dropped)")
    else:  # an unknown layout (login page, access-denied stub): keep the body, drop chrome
        src = raw.body or raw
        for sel in ("header", "nav", "footer", "#header", "#nav", "#footer", "script"):
            for t in src.select(sel):
                t.decompose()
        for ch in list(src.children):
            body.append(ch.extract())
        report.append("no content area found: kept the whole body without header/nav/footer")

    for ch in list(body.children):  # whitespace between the kept blocks: a second pass must agree
        if isinstance(ch, NavigableString) and not ch.strip():
            ch.extract()
    kept: dict[str, str] = {}
    n_val = n_txt = n_head = 0
    for val in body.select("span.value"):
        lab = val.find_previous_sibling("span", class_="readonlyLabel")
        key = ""
        if lab is not None and lab.find_next_sibling("span", class_="value") is val:
            key = _label_key(lab)
        text = _text(val)
        if not text or text.startswith("REDACTED"):
            continue
        if _grammar_ok(key, text):
            token = f"@@KEEP{len(kept)}@@"
            kept[token] = text
            val.string = token
            report.append(f"kept: {key} = {text}")
        else:
            val.string = "REDACTED"
            n_val += 1

    for h in body.find_all(["h1", "h2", "h3", "legend"]):
        for sp in h.find_all(True):  # child spans (the SSID path) are always blanked
            if sp.name == "span" and _text(sp):
                sp.string = "REDACTED"
        for t in list(h.find_all(string=True, recursive=False)):
            x = _text(t.parent) if False else " ".join(str(t).split())
            if x and not _heading_ok(x) and x != "REDACTED":
                t.replace_with("REDACTED-HEADING")
                n_head += 1

    for t in list(body.find_all(string=True)):
        if isinstance(t, Comment) or t.parent is None:
            continue
        par = t.parent
        if par.name in ("script", "style", "textarea"):
            continue
        cls = par.get("class") or []
        if "value" in cls or "readonlyLabel" in cls or par.name == "label":
            continue
        if par.name in ("h1", "h2", "h3", "legend") and str(t) == "REDACTED-HEADING":
            continue
        if par.name == "option" and par.get("value") is not None:
            pass
        x = " ".join(str(t).replace("\xa0", " ").split())
        if not x or x.startswith("@@KEEP"):
            continue
        if _cell_ok(x):
            continue
        t.replace_with("REDACTED")
        n_txt += 1
    report.append(f"form values redacted (label not allowed or text off grammar): {n_val}")
    report.append(f"text nodes redacted (not static page text, not a number/word cell): {n_txt}")
    report.append(f"headings redacted: {n_head}")

    n = 0
    for inp in body.find_all("input"):
        if (inp.get("type") or "text").lower() not in _BUTTONS and inp.get("value"):
            inp["value"] = ""
            n += 1
    for ta in body.find_all("textarea"):
        if ta.get_text():
            ta.clear()
            n += 1
    for opt in body.find_all("option"):
        if opt.get("value"):
            del opt["value"]
            n += 1
    report.append(f"input/textarea/option values emptied: {n}")

    comments = soup.find_all(string=lambda t: isinstance(t, Comment))
    for c in comments:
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
            if low.startswith(("on", "data-")) or low in ("title", "placeholder", "alt"):
                del tag[attr]
                n += 1
            elif low in ("href", "src", "action") and isinstance(tag[attr], str):
                tag[attr] = re.split(r"[?#]", tag[attr])[0]
    report.append(f"event/data/title attributes removed: {n}")

    for s in soup.find_all("script"):
        s.decompose()
    soup.smooth()
    for t in list(soup.find_all(string=True)):  # blank runs: one newline or one space, always
        if isinstance(t, NavigableString) and not isinstance(t, Comment) and not t.strip():
            t.replace_with("\n" if "\n" in t else " ")
    report.append("script bodies removed (allowlisted variables re-written as stubs)")
    for name, value in stubs:
        sc = soup.new_tag("script")
        sc.string = f'var {name} = "{value}";'
        body.append(sc)
        report.append(f"kept script variable: {name} = {value}")

    out, counts = scrub_network(str(soup))
    report.append(f"MAC addresses replaced: {counts['mac']}")
    report.append(f"public IPv4 addresses replaced: {counts['ipv4']}")
    report.append(f"IPv6 addresses replaced: {counts['ipv6']}")

    for token, text in kept.items():
        out = out.replace(token, text.replace("&", "&amp;").replace("<", "&lt;"))

    low = out.lower()
    for c in sorted(canaries):
        if c.lower() in low:
            raise SanitizeAbort("a private value from the raw page still appears in the output")
    return out, report
