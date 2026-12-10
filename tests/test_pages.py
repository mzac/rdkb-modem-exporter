"""Extended pages: registry rules, parsers over synthetic values, scheduler invariants."""

import pytest
from conftest import make_cfg

from rdkb_modem_exporter.client import AccessDenied, ModemClient, SessionExpired
from rdkb_modem_exporter.models import PollResult
from rdkb_modem_exporter.pages import PAGES, check_registry, parse_page, to_bits_per_s, to_bytes
from rdkb_modem_exporter.poller import Poller
from rdkb_modem_exporter.state import State


def row(label, value):
    return f'<div class="form-row"><span class="readonlyLabel">{label}:</span><span class="value">{value}</span></div>'


def mod(head, *rows):
    return f'<div class="module forms block"><h2>{head}</h2>{"".join(rows)}</div>'


HW = "<html><body>" + mod("System Hardware", row("Model", "X"), row("Serial Number", "SN-SECRET-1"),
    row("DRAM Total Memory", "1024 MB"), row("DRAM Used Memory", "512 MB"), row("Flash Total Memory", "256 MB")) + "</body></html>"  # fmt: skip
LAN = "<html><body>" + mod("LAN Ethernet Port 1", row("LAN Ethernet link status", "Active"),
    row("MAC Address", "MAC-SECRET-1"), row("Connection Speed", "1000 Mbps")) + mod("LAN Ethernet Port 2",
    row("LAN Ethernet link status", "Inactive"), row("Connection Speed", "")) + "</body></html>"  # fmt: skip
CONN = "<html><body>" + mod("Local IP Network", row("No of Clients connected", "7"), row("SSID", "MyWifi")) + "</body></html>"  # fmt: skip


def test_registry_is_clean_and_checker_catches_bad_paths():
    assert check_registry() == []
    from rdkb_modem_exporter.pages import PageSpec

    for bad in (
        "/actionHandler/x.jst",
        "/reboot.jst",
        "/home_loggedout.jst",
        "/wifi_edit.jst",
        "/a/b.jst",
    ):
        assert check_registry([PageSpec("x", bad, 60)]) == [bad]
    assert [p.name for p in PAGES] == ["connection_status", "hardware", "lan"]


def test_units():
    assert to_bytes("1024 MB") == 1024**3 and to_bytes("12 kb") == 12288 and to_bytes("n/a") is None
    assert to_bits_per_s("1000 Mbps") == 10**9 and to_bits_per_s("2.5 Gbps") == 2_500_000_000
    assert to_bits_per_s("") is None


def test_parsers_and_privacy():
    hw = parse_page("hardware", HW)
    assert hw == {
        "memory": {"dram_total": 1024**3, "dram_used": 512 * 1024**2, "flash_total": 256 * 1024**2}
    }
    lan = parse_page("lan", LAN)
    assert lan == {
        "ports": [
            {"port": 1, "up": True, "speed_bps": 10**9},
            {"port": 2, "up": False, "speed_bps": None},
        ]
    }
    assert parse_page("connection_status", CONN) == {"lan_clients": 7}
    blob = repr([hw, lan, parse_page("connection_status", CONN)])
    for secret in ("SN-SECRET", "MAC-SECRET", "MyWifi"):
        assert secret not in blob


def test_unexpected_pages_give_none():
    for name in ("hardware", "lan", "connection_status"):
        assert parse_page(name, "<html>nothing</html>") is None
        assert parse_page(name, "") is None


class Fake:
    def __init__(self):
        self.pages, self.session, self.calls, self.deny = {}, True, [], set()
        self.login_results = {}

    def has_session(self):
        return self.session

    def drop_session(self):
        self.session = False

    def fetch_page(self, path, page, timeout=10.0):
        self.calls.append(page)
        if page in self.deny:
            raise AccessDenied("403")
        if not self.session:
            raise SessionExpired("x")
        return {"hardware": HW, "lan": LAN, "connection_status": CONN}[page]


def poller(tmp_path, client, now, **env):
    cfg = make_cfg(tmp_path, **env)
    p = Poller(cfg, client, State(lambda: now[0]), clock=lambda: now[0])
    p.next_poll = now[0] + 100
    return p


def ok(ts, dur=2.0, logged_in=False):
    return PollResult(ts, True, duration_s=dur, logged_in=logged_in)


def test_one_page_per_cycle_and_all_covered(tmp_path):
    now, c = [1000.0], Fake()
    p = poller(tmp_path, c, now)
    for _ in range(3):
        p._extended_slot(ok(now[0]))
        assert len(c.calls) <= 3
        now[0] += 120
        p.next_poll = now[0] + 100
    assert sorted(c.calls) == ["connection_status", "hardware", "lan"]
    assert set(p.state.view().extended) == {"connection_status", "hardware", "lan"}
    p._extended_slot(ok(now[0]))  # all fresh (< 600 s): nothing due
    assert len(c.calls) == 3


@pytest.mark.parametrize(
    "case", ["failed", "login", "slow", "circuit", "unhealthy", "near", "nosession", "off"]
)
def test_slot_is_skipped(tmp_path, case):
    now, c = [1000.0], Fake()
    p = poller(tmp_path, c, now, **({"EXTENDED_STATS": "false"} if case == "off" else {}))
    res = ok(now[0])
    if case == "failed":
        res = PollResult(now[0], False, "timeout", "", 1.0)
    elif case == "login":
        res = ok(now[0], logged_in=True)
    elif case == "slow":
        res = ok(now[0], dur=25)
    elif case == "circuit":
        p.circuit_open = True
    elif case == "unhealthy":
        p.unhealthy = 1
    elif case == "near":
        p.next_poll = now[0] + 20
    elif case == "nosession":
        c.session = False
    p._extended_slot(res)
    assert c.calls == []


def test_access_denied_is_retried_daily_and_session_loss_does_not_log_in(tmp_path):
    now, c = [1000.0], Fake()
    c.deny = {"hardware"}
    p = poller(tmp_path, c, now)
    for _ in range(3):
        p._extended_slot(ok(now[0]))
        now[0] += 120
        p.next_poll = now[0] + 100
    assert p.state.view().pages["hardware"]["error"] == "access_denied"
    n = c.calls.count("hardware")
    now[0] += 700
    for _ in range(3):
        p._extended_slot(ok(now[0]))
        now[0] += 120
        p.next_poll = now[0] + 100
    assert c.calls.count("hardware") == n  # not before a day
    now[0] += 86400
    for _ in range(3):  # one page per cycle: the denied page comes round again
        p._extended_slot(ok(now[0]))
        now[0] += 120
        p.next_poll = now[0] + 100
    assert c.calls.count("hardware") == n + 1


def test_client_refuses_unregistered_path(tmp_path):
    cl = ModemClient(make_cfg(tmp_path))
    with pytest.raises(ValueError):
        cl.fetch_page("/reboot.jst", "x")
    with pytest.raises(SessionExpired):
        cl.fetch_page("/hardware.jst", "hardware")  # no session: never logs in
