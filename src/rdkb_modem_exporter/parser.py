"""Pure parsing of the modem's ``network_setup.jst`` page (no I/O).

The page model (from the 1.x scraper, which worked on firmware Prod_23.2_231009):
label/value ``span`` pairs in ``div.form-row`` plus transposed tables (row = attribute,
column = channel) that may contain malformed ``<th>...</td>`` markup, hence lxml.
Everything here is tolerant on purpose: the cell formats were never captured from a real
page, so several spellings are accepted (see ``ROW_ALIASES``).
"""

from __future__ import annotations

import calendar
import dataclasses
import re

from bs4 import BeautifulSoup

from rdkb_modem_exporter import network, pages
from rdkb_modem_exporter.models import (
    DownstreamChannel,
    ModemInfo,
    ParseResult,
    RegStep,
    UpstreamChannel,
)

__all__ = [
    "ROW_ALIASES",
    "NoChannelTables",
    "ParseError",
    "ParseResult",
    "is_login_page",
    "lease_to_seconds",
    "parse_network_setup",
    "to_float",
    "to_hz",
    "to_int",
    "uptime_to_seconds",
]


class ParseError(Exception):
    """The page could not be parsed at all."""


class NoChannelTables(ParseError):
    """The page has no channel tables: probably not the stats page (reason unexpected_page)."""


# ONE table: label key (see ``_key``) -> field name. A new firmware/translation = one line.
ROW_ALIASES: dict[str, str] = {
    "channel id": "id",
    "index": "id",
    "lock status": "lock",
    "frequency": "freq",
    "snr": "snr",
    "snr/mer": "snr",
    "mer": "snr",
    "power level": "power",
    "power": "power",
    "modulation": "modulation",
    "symbol rate": "symbol_rate",
    "channel type": "channel_type",
    "unerrored codewords": "unerrored",
    "correctable codewords": "corrected",
    "corrected codewords": "corrected",
    "uncorrectable codewords": "uncorrectable",
}

_INFO_ALIASES = {
    "internet": ("internet",),
    "uptime": ("system uptime",),
    "wan": ("wan ip address (ipv4)", "wan ip address"),
    "model": ("model",),
    "firmware": ("download version", "software version", "firmware version"),
    "hardware": ("hw version", "hardware version"),
    "vendor": ("vendor", "manufacturer"),
    "product_type": ("product type",),
}

# the seven registration steps: key, label shown by the page (lower case), display label
_REG_STEPS = (
    ("hardware", ("initialize hardware",), "Initialize hardware"),
    ("downstream", ("acquire downstream channel",), "Acquire downstream channel"),
    ("ranging", ("upstream ranging",), "Upstream ranging"),
    ("dhcp", ("dhcp bound",), "DHCP bound"),
    ("tod", ("set time-of-day", "set time of day"), "Set time of day"),
    ("config", ("configuration file download",), "Configuration file download"),
    ("registration", ("registration",), "Registration"),
)
_PRIMARY = re.compile(r"Channel ID (\d+) is the Primary channel", re.I)
_LEASE = re.compile(r"(\d+)\s*d\w*\s*[: ]\s*(\d+)\s*h\w*\s*[: ]\s*(\d+)\s*m", re.I)
_LOCAL_TIME = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2}):(\d{2})")
_INTERNET_UP = {"active", "connected", "online"}
_MAX_WARNINGS = 20
_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")
_WS = re.compile(r"\s+")


def _clean(s: str | None) -> str:
    if not s:
        return ""
    return _WS.sub(" ", s.replace("\xa0", " ")).strip()


def _key(s: str | None) -> str:
    return _clean(s).lower().rstrip(":").strip()


def to_float(text: str) -> float | None:
    m = _NUM.search(text or "")
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except ValueError:
        return None


def to_int(text: str) -> int | None:
    t = (text or "").replace(",", "").replace(" ", "").replace("\xa0", "")
    m = re.search(r"-?\d+", t)
    return int(m.group(0)) if m else None


_UNITS = (("ghz", 1e9), ("mhz", 1e6), ("khz", 1e3), ("hz", 1.0))
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?=\D|$)")


def to_hz(text: str) -> int | None:
    """Frequency to Hz: "609 MHz", "609000000", "0.6 GHz", "108-300 MHz" (first number)."""
    t = _clean(text)
    if not t:
        return None
    thousands = _THOUSANDS.match(t)
    if thousands:
        t = thousands.group(0).replace(",", "") + t[thousands.end() :]
    m = _NUM.search(t)
    if not m:
        return None
    try:
        val = float(m.group(0).replace(",", "."))
    except ValueError:
        return None
    rest = t[m.end() :].lower()
    mult = None
    for unit, factor in _UNITS:
        if re.search(rf"\b{unit}\b", rest):
            mult = factor
            break
    if mult is None:
        mult = 1.0 if val >= 100000 else 1e6
    hz = int(round(val * mult))
    return hz if hz > 0 else None


def _is_range(text: str) -> bool:
    return bool(re.search(r"\d\s*-\s*\d", _clean(text)))


_DAY = re.compile(r"(\d+)\s*(?:d|days?)\b", re.I)
_HOUR = re.compile(r"(\d+)\s*(?:h|hours?|hrs?)\b", re.I)
_MIN = re.compile(r"(\d+)\s*(?:m|mins?|minutes?)\b", re.I)
_SEC = re.compile(r"(\d+)\s*(?:s|secs?|seconds?)\b", re.I)


def uptime_to_seconds(text: str | None) -> int | None:
    if not text:
        return None
    total, found = 0, False
    for rx, mult in ((_DAY, 86400), (_HOUR, 3600), (_MIN, 60), (_SEC, 1)):
        m = rx.search(text)
        if m:
            total += int(m.group(1)) * mult
            found = True
    return total if found else None


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def _has_channel_table(soup) -> bool:
    for table in soup.find_all("table"):
        try:
            if _classify(_read_table(table)) is not None:
                return True
        except Exception:  # noqa: BLE001, S112 - an unreadable table is not a channel table
            continue
    return False


def is_login_page(html: str) -> bool:
    try:
        soup = _soup(html)
        if soup.select_one('form[action$="check.jst"]') or soup.select_one("#index_header"):
            return True
        # a password field alone is not enough: a router-mode stats page can carry one
        return bool(soup.select_one("input[type=password]")) and not _has_channel_table(soup)
    except Exception:  # noqa: BLE001 - a page we cannot read is not "the login page"
        return False


class _Warnings:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, msg: str) -> None:
        msg = msg[:200]
        if msg not in self.items and len(self.items) < _MAX_WARNINGS:
            self.items.append(msg)


def _form_rows(soup) -> dict[str, str]:
    rows: dict[str, str] = {}
    for div in soup.select("div.form-row"):
        labels = div.select("span.readonlyLabel")
        values = div.select("span.value")
        for lab, val in zip(labels, values, strict=False):
            k = _key(lab.get_text(" "))
            if not k or "serial" in k or re.search(r"\bmac\b", k):
                continue
            rows.setdefault(k, _clean(val.get_text(" ")))
    return rows


def _lookup(rows: dict[str, str], name: str) -> str | None:
    for alias in _INFO_ALIASES[name]:
        v = rows.get(alias)
        if v:
            return v
    return None


def _firmware(text: str | None) -> str | None:
    """Some firmware prints "Prod_24.2_PD & Prod_24.2_PD" (two banks): collapse equal halves."""
    if not text:
        return text
    parts = [p.strip() for p in text.split("&")]
    if len(parts) > 1 and all(p == parts[0] for p in parts) and parts[0]:
        return parts[0]
    return text


def lease_to_seconds(text: str | None) -> int | None:
    """ "2d:4h:5m" (any separators) to seconds; blank / unparsable = None."""
    m = _LEASE.search(text or "")
    if not m:
        return None
    d, h, mi = (int(x) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60


def _local_time(text: str | None) -> float | None:
    m = _LOCAL_TIME.search(text or "")
    if not m:
        return None
    try:
        return float(calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)))
    except (ValueError, OverflowError):
        return None


def _registration(rows: dict[str, str]) -> tuple[RegStep, ...] | None:
    steps = []
    for key, labels, shown in _REG_STEPS:
        text = next((rows[x] for x in labels if rows.get(x)), None)
        if text is None:
            return None  # unknown firmware: do not guess
        steps.append(RegStep(key, shown, text, text.strip().lower() == "complete"))
    return tuple(steps)


def _bridge_mode(soup, rows: dict[str, str]) -> bool | None:
    for p in soup.select("#bridmess p, p.bridmar, #bridmess"):
        if "bridge mode" in _clean(p.get_text(" ")).lower():
            return True
    return False if rows else None


def _network(soup, expose: bool) -> dict | None:
    try:
        blocks = pages.blocks_of(soup)
        if not any(rows for _, rows in blocks):
            blocks = [("", {k: v for k, v in _raw_rows(soup).items()})]
        return network.parse_setup_blocks(blocks, expose)
    except Exception:  # noqa: BLE001 - addressing is a bonus: never hurt the stats parse
        return None


def _raw_rows(soup) -> dict[str, str]:
    rows: dict[str, str] = {}
    for div in soup.select("div.form-row"):
        for lab, val in zip(
            div.select("span.readonlyLabel"), div.select("span.value"), strict=False
        ):
            rows.setdefault(_key(lab.get_text(" ")), _clean(val.get_text(" ")))
    return rows


def _parse_info(soup, expose_wan_ip: bool) -> ModemInfo:
    rows = _form_rows(soup)
    primary = _PRIMARY.search(soup.get_text(" "))
    internet = _lookup(rows, "internet")
    uptime = _lookup(rows, "uptime")
    return ModemInfo(
        internet_status=internet,
        internet_up=None if internet is None else internet.lower() in _INTERNET_UP,
        uptime_text=uptime,
        uptime_seconds=uptime_to_seconds(uptime),
        wan_ipv4=_lookup(rows, "wan") if expose_wan_ip else None,
        model=_lookup(rows, "model"),
        firmware=_firmware(_lookup(rows, "firmware")),
        hardware_version=_lookup(rows, "hardware"),
        vendor=_lookup(rows, "vendor"),
        product_type=_lookup(rows, "product_type"),
        registration=_registration(rows),
        primary_downstream=int(primary.group(1)) if primary else None,
        dhcp_lease_remaining_s=lease_to_seconds(rows.get("dhcp lease expire time (ipv4)")),
        bridge_mode=_bridge_mode(soup, rows),
        local_time=_local_time(rows.get("local time")),
        network=_network(soup, expose_wan_ip),
    )


class _Table:
    def __init__(self, title: str, rows: dict[str, list[str]]):
        self.title = title
        self.rows = rows  # field -> cells (first occurrence wins)

    @property
    def ncols(self) -> int:
        if "id" in self.rows:
            return len(self.rows["id"])
        return max((len(v) for v in self.rows.values()), default=0)


def _read_table(table) -> _Table:
    title = ""
    rows: dict[str, list[str]] = {}
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = tr.find_all(["th", "td"], recursive=False)
        if len(cells) == 1 and not title:
            title = _clean(cells[0].get_text(" "))
            continue
        if len(cells) < 2:
            continue
        k = _key(cells[0].get_text(" "))
        if not k:
            continue
        fld = ROW_ALIASES.get(k)
        if fld is None or fld in rows:
            continue
        rows[fld] = [_clean(c.get_text(" ")) for c in cells[1:]]
    if not title:
        head = table.find("thead")
        if head is not None:
            first = head.find(["th", "td"])
            title = _clean(first.get_text(" ")) if first is not None else ""
    return _Table(title, rows)


def _classify(t: _Table) -> str | None:
    r, title = t.rows, t.title.lower()
    if "uncorrectable" in r:
        return "errors"
    if "symbol_rate" in r or "channel_type" in r or "upstream" in title:
        return "upstream"
    if "snr" in r or "downstream" in title:
        return "downstream"
    return None


def _cell(t: _Table, fld: str, i: int) -> str:
    row = t.rows.get(fld)
    if row is None or i >= len(row):
        return ""
    return row[i]


def _parse_lock(text: str, w: _Warnings, where: str) -> bool | None:
    low = text.lower()
    if not low:
        return None
    if "not" in low or "unlock" in low:
        return False
    if low == "locked":
        return True
    w.add(f"{where}: unknown lock status {text[:40]!r}")
    return None


def _norm_mod(text: str) -> str:
    return re.sub(r"[\s\-]+", "", text).upper()


def _columns(t: _Table, w: _Warnings, where: str):
    """Yield (index, channel_id, dup_checked) for each usable column of the table."""
    seen: set[int] = set()
    if "id" in t.rows:
        ids = t.rows["id"]
    else:
        w.add(f"{where}: no Channel ID row, using column numbers")
        ids = [str(i + 1) for i in range(t.ncols)]
    for i, raw in enumerate(ids):
        cid = to_int(raw)
        if cid is None:
            others = [c for f, row in t.rows.items() if f != "id" for c in row[i : i + 1] if c]
            if others:
                w.add(f"{where}: column {i + 1} has data but no usable Channel ID")
            continue
        if cid in seen:
            w.add(f"{where}: duplicate channel id {cid}")
            continue
        seen.add(cid)
        yield i, cid


def _parse_downstream(t: _Table, w: _Warnings):
    chans: list[DownstreamChannel] = []
    dropped: set[int] = set()
    for i, cid in _columns(t, w, "downstream"):
        lock_txt = _cell(t, "lock", i)
        freq_txt = _cell(t, "freq", i)
        freq = to_hz(freq_txt)
        if freq_txt and _is_range(freq_txt):
            w.add(f"downstream channel {cid}: frequency is a range, using the first number")
        snr = to_float(_cell(t, "snr", i))
        power = to_float(_cell(t, "power", i))
        locked = _parse_lock(lock_txt, w, f"downstream channel {cid}")
        if locked is not True and freq is None and not snr and not power:
            # empty bonding slot: no frequency and SNR/power missing or a placeholder 0
            dropped.add(cid)
            continue
        mod = _norm_mod(_cell(t, "modulation", i))
        kind = "ofdm" if "OFDM" in mod else "sc-qam" if "QAM" in mod else "unknown"
        chans.append(
            DownstreamChannel(
                channel_id=cid,
                index=i,
                locked=locked,
                lock_status=lock_txt,
                frequency_hz=freq,
                snr_db=snr,
                power_dbmv=power,
                modulation=mod,
                kind=kind,
            )
        )
    return chans, dropped


def _parse_upstream(t: _Table, w: _Warnings):
    chans: list[UpstreamChannel] = []
    for i, cid in _columns(t, w, "upstream"):
        lock_txt = _cell(t, "lock", i)
        freq_txt = _cell(t, "freq", i)
        freq = to_hz(freq_txt)
        if freq_txt and _is_range(freq_txt):
            w.add(f"upstream channel {cid}: frequency is a range, using the first number")
        sym = to_int(_cell(t, "symbol_rate", i))
        power = to_float(_cell(t, "power", i))
        locked = _parse_lock(lock_txt, w, f"upstream channel {cid}")
        if locked is not True and freq is None and not power and not sym:
            continue  # empty slot (values missing or a placeholder 0)
        mod = _norm_mod(_cell(t, "modulation", i))
        ctype = _cell(t, "channel_type", i)
        both = f"{mod} {ctype.upper()}"
        if "OFDMA" in both:
            kind = "ofdma"
        elif "QAM" in both or "TDMA" in both:
            kind = "sc-qam"
        else:
            kind = "unknown"
        chans.append(
            UpstreamChannel(
                channel_id=cid,
                index=i,
                locked=locked,
                lock_status=lock_txt,
                frequency_hz=freq,
                symbol_rate=sym,
                power_dbmv=power,
                modulation=mod,
                channel_type=ctype,
                kind=kind,
            )
        )
    return chans


_DUP_MIN = 1_000_000  # small counters (0, 2, 18 ...) can be equal by chance

Counters = tuple[int | None, int | None, int | None]


def _drop_duplicate_counters(by_id: dict[int, Counters], kinds: dict[int, str], w) -> None:
    """Firmware bug (seen on CGM4331COM Prod_24.2_PD): the primary channel's column repeats
    another channel's counters. Two channels cannot have three identical large counters, so a
    duplicated triple is kept only for its one OFDM channel; the others get no counters."""
    groups: dict[Counters, list[int]] = {}
    for cid, e in by_id.items():
        if None in e or e[0] < _DUP_MIN:
            continue
        groups.setdefault(e, []).append(cid)
    for cids in groups.values():
        if len(cids) < 2:
            continue
        ofdm = [c for c in cids if kinds.get(c) == "ofdm"]
        keep = ofdm[0] if len(ofdm) == 1 else None
        dropped = sorted(c for c in cids if c != keep)
        for c in dropped:
            by_id[c] = (None, None, None)
        w.add(
            f"error codewords: channels {sorted(cids)} report identical counters "
            f"(firmware bug); no counters for {dropped}"
        )


def _join_errors(
    ds: list[DownstreamChannel],
    ds_ncols: int,
    dropped: set[int],
    errs: _Table,
    w: _Warnings,
) -> list[DownstreamChannel]:
    by_id: dict[int, Counters] = {}
    if "id" in errs.rows:
        for i, cid in _columns(errs, w, "error codewords"):
            by_id[cid] = (
                to_int(_cell(errs, "unerrored", i)),
                to_int(_cell(errs, "corrected", i)),
                to_int(_cell(errs, "uncorrectable", i)),
            )
        known = {c.channel_id for c in ds} | dropped
        for cid in by_id:
            if cid not in known:
                w.add(f"error codewords: channel {cid} has no downstream channel")
    else:
        if errs.ncols != ds_ncols:
            w.add("error codewords: no Channel ID row and a different column count: not joined")
            return ds
        w.add("error codewords: no Channel ID row, joined by column position")
        for c in ds:
            by_id[c.channel_id] = (
                to_int(_cell(errs, "unerrored", c.index)),
                to_int(_cell(errs, "corrected", c.index)),
                to_int(_cell(errs, "uncorrectable", c.index)),
            )
    _drop_duplicate_counters(by_id, {c.channel_id: c.kind for c in ds}, w)
    out = []
    for c in ds:
        e = by_id.get(c.channel_id)
        out.append(
            dataclasses.replace(c, unerrored=e[0], corrected=e[1], uncorrectable=e[2]) if e else c
        )
    return out


def _sort_key(c):
    return (c.frequency_hz is None, c.frequency_hz or 0, c.channel_id)


def parse_network_setup(html: str, expose_wan_ip: bool = True) -> ParseResult:
    """Parse the stats page. Raises only :class:`ParseError`."""
    try:
        return _parse(html, expose_wan_ip)
    except ParseError:
        raise
    except Exception as e:  # noqa: BLE001 - contract: nothing but ParseError escapes
        raise ParseError(f"unexpected parser failure: {type(e).__name__}") from e


def _parse(html: str, expose_wan_ip: bool) -> ParseResult:
    if not isinstance(html, str) or not html.strip():
        raise ParseError("empty page")
    w = _Warnings()
    soup = _soup(html)
    info = _parse_info(soup, expose_wan_ip)

    found: dict[str, _Table] = {}
    for table in soup.find_all("table"):
        try:
            t = _read_table(table)
            kind = _classify(t)
        except Exception as e:  # noqa: BLE001
            w.add(f"table skipped: {type(e).__name__}")
            continue
        if kind is None:
            continue
        if kind in found:
            w.add(f"more than one {kind} table: using the first")
            continue
        found[kind] = t

    if "downstream" not in found and "upstream" not in found:
        raise NoChannelTables("no channel tables")

    ds: list[DownstreamChannel] = []
    us: list[UpstreamChannel] = []
    dropped: set[int] = set()
    ds_ncols = 0
    if "downstream" in found:
        try:
            ds, dropped = _parse_downstream(found["downstream"], w)
            ds_ncols = found["downstream"].ncols
        except Exception as e:  # noqa: BLE001
            w.add(f"downstream table failed: {type(e).__name__}")
    if "upstream" in found:
        try:
            us = _parse_upstream(found["upstream"], w)
        except Exception as e:  # noqa: BLE001
            w.add(f"upstream table failed: {type(e).__name__}")
    if "errors" in found and ds:
        try:
            ds = _join_errors(ds, ds_ncols, dropped, found["errors"], w)
        except Exception as e:  # noqa: BLE001
            w.add(f"error table failed: {type(e).__name__}")

    ds.sort(key=_sort_key)
    us.sort(key=_sort_key)
    return ParseResult(info, tuple(ds), tuple(us), tuple(w.items))
