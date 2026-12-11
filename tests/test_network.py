"""Addressing information: parser (real structure + synthetic values), masking of what is not
an address, EXPOSE_WAN_IP=false and the API document. Documentation-range values only."""

import json
import re
from pathlib import Path

import pytest

from rdkb_modem_exporter import network, pages
from rdkb_modem_exporter.parser import parse_network_setup

FIX = Path(__file__).parent / "fixtures" / "discovery"
SETUP = (FIX / "network_setup.html").read_text(encoding="utf-8")
CONN = (FIX / "connection_status.html").read_text(encoding="utf-8")


def fill(html: str, values: dict[str, list[str]]) -> str:
    """Set the value of every label (in page order, per label) over the real structure."""
    todo = {k: list(v) for k, v in values.items()}
    return re.sub(
        r'(<span class="readonlyLabel"[^>]*>[^<]*</span>)\s*<span class="value"[^>]*>(.*?)</span>',
        lambda m: sub_one(m, todo),
        html,
        flags=re.S,
    )


def sub_one(m, todo):
    label = re.sub(r"<[^>]+>|\s+", " ", m.group(1)).strip().rstrip(":").lower()
    q = todo.get(label)
    if not q:
        return m.group(0)
    return f'{m.group(1)}<span class="value">{q.pop(0)}</span>'


SETUP_VALUES = {
    "wan ip address (ipv4)": ["203.0.113.42"],
    "wan default gateway address (ipv4)": ["203.0.113.1"],
    "wan ip address (ipv6)": ["2001:DB8:100:0:0:0:0:42"],
    "wan default gateway address (ipv6)": ["fe80::1%erouter0"],
    "delegated prefix (ipv6)": ["2001:db8:abcd::/56"],
    "primary dns server (ipv4)": ["198.51.100.53"],
    "secondary dns server (ipv4)": ["198.51.100.54"],
    "primary dns server (ipv6)": ["2001:db8:53::53"],
    "secondary dns server (ipv6)": ["not an address"],
    "wan link local address (ipv6)": ["fe80::a00:1"],
    "dhcp lease expire time (ipv4)": ["2d:4h:5m"],
    "dhcp lease expire time (ipv6)": ["0d:12h:0m"],
    "cm ip address": ["192.0.2.42"],
    "cm subnet mask": ["255.255.255.0"],
    "cm ip gateway": ["192.0.2.1"],
    "dhcp lease time": ["D:5 H:1 M:0 S:0", "D:1 H:0 M:0 S:0"],
    "dhcp renew time": ["D:2 H:0 M:0 S:0", "D:0 H:6 M:0 S:0"],
    "dhcp rebind time": ["D:4 H:0 M:0 S:0", "D:0 H:9 M:0 S:0"],
    "mta ip address": ["192.0.2.77"],
    "network primary dns": ["198.51.100.1"],
}
CONN_VALUES = {
    "ip address (ipv4)": ["10.0.0.1"],
    "subnet mask": ["255.255.255.0"],
    "dhcpv4 server": ["Enabled"],
    "dhcpv4 lease time": ["1d:0h:0m"],
    "link local gateway address (ipv6)": ["fe80::1"],
    "global gateway address (ipv6)": ["2001:db8:abcd::1"],
    "delegated prefix": ["2001:db8:abcd::/64"],
    "ipv6 dns": ["2001:db8:53::53, 2001:db8:53::54"],
    "wan ip address (ipv4)": ["203.0.113.42"],
    "dhcp client": ["Enabled"],
    "dhcp expire time": ["1d:2h:3m"],
}


def setup(expose=True, values=SETUP_VALUES):
    return parse_network_setup(fill(SETUP, values), expose).info.network


def test_real_structure_blank_values_give_nothing_invented():
    # the discovery fixture has blanked values: no address may be made up from them
    net = parse_network_setup(SETUP).info.network
    assert net is None or all(
        not v for part in net.values() for k, v in part.items() if k not in ("dhcp_v4", "dhcp_v6")
    )


def test_wan_parsed_and_normalised():
    w = setup()["wan"]
    assert w["ipv4"] == "203.0.113.42" and w["gateway_v4"] == "203.0.113.1"
    assert w["dns_v4"] == ["198.51.100.53", "198.51.100.54"]
    assert w["ipv6"] == "2001:db8:100::42"  # compressed, lower case
    assert w["gateway_v6"] == "fe80::1"  # zone id dropped
    assert w["delegated_prefix"] == "2001:db8:abcd::/56"
    assert w["dns_v6"] == ["2001:db8:53::53"]  # the invalid one is dropped
    assert w["link_local"] == "fe80::a00:1"
    assert w["dhcp_v4"] == {"state": "Enabled", "lease_remaining_s": 2 * 86400 + 4 * 3600 + 300}
    assert w["dhcp_v6"]["lease_remaining_s"] == 12 * 3600


def test_cm_and_mta_only_with_data():
    n = setup()
    assert n["cm"]["ip"] == "192.0.2.42" and n["cm"]["mask"] == "255.255.255.0"
    assert n["cm"]["lease_s"] == 5 * 86400 + 3600 and n["cm"]["renew_s"] == 2 * 86400
    assert n["mta"]["ip"] == "192.0.2.77" and n["mta"]["dns"] == ["198.51.100.1"]
    only_wan = setup(values={"wan ip address (ipv4)": ["203.0.113.42"]})
    assert "cm" not in only_wan and "mta" not in only_wan


def test_garbage_is_none():
    n = setup(values={"wan ip address (ipv4)": ["999.1.1.1"], "wan ip address (ipv6)": ["0.0.0.0"]})
    assert n is None or "wan" not in n or (n["wan"]["ipv4"] is None and n["wan"]["ipv6"] is None)
    assert network.ip_of("0.0.0.0") is None and network.ip_of("::") is None
    assert network.ip_of("203.0.113.7", 6) is None and network.ip_of("<b>x</b>") is None


def test_expose_false_keeps_no_address():
    n = setup(expose=False)
    blob = json.dumps(n)
    for needle in ("203.0.113", "198.51.100", "2001:db8", "fe80", "192.0.2"):
        assert needle not in blob
    assert n["wan"]["dhcp_v4"]["lease_remaining_s"]  # a countdown is not an address
    assert n["cm"]["lease_s"] if "cm" in n else True


def test_synthetic_page_without_modules():
    from synthetic import render_page

    res = parse_network_setup(render_page())
    assert res.info.network["wan"]["ipv4"] == "203.0.113.7"
    assert res.info.network["wan"]["ipv6"] == "2001:db8::7"


def test_connection_status_lan_and_wan():
    d = pages.parse_page("connection_status", fill(CONN, CONN_VALUES))
    assert d["lan"]["ipv4"] == "10.0.0.1" and d["lan"]["mask"] == "255.255.255.0"
    assert d["lan"]["dhcp_server"] == "Enabled" and d["lan"]["dhcp_lease_s"] == 86400
    assert d["lan"]["dns_v6"] == ["2001:db8:53::53", "2001:db8:53::54"]
    assert d["lan"]["delegated_prefix"] == "2001:db8:abcd::/64"
    assert d["wan"]["ipv4"] == "203.0.113.42" and d["wan"]["lease_remaining_s"] == 93780


def test_connection_status_expose_false():
    d = pages.parse_page("connection_status", fill(CONN, CONN_VALUES), expose=False)
    blob = json.dumps(d)
    assert "203.0.113" not in blob and "2001:db8" not in blob and "fe80" not in blob
    assert d["lan"]["ipv4"] == "10.0.0.1"  # the private LAN side is not a public address


def test_build_document():
    s = setup()
    c = pages.parse_page("connection_status", fill(CONN, CONN_VALUES))
    bridge = network.build(s, c, True, True)
    assert bridge["mode"] == "bridge" and bridge["lan"] is None
    assert bridge["wan"]["ipv4"] == "203.0.113.42" and bridge["wan"]["subnet_mask"] is None
    router = network.build(s, c, False, True)
    assert router["mode"] == "router" and router["lan"]["cidr"] == "10.0.0.1/24"
    assert router["lan"]["prefix_len"] == 24
    assert network.build(None, None, None, True) is None


def test_prefix_len():
    assert network.prefix_len("255.255.255.0") == 24
    assert network.prefix_len("255.0.255.0") is None
    assert network.prefix_len("nonsense") is None


@pytest.mark.parametrize(
    "text,want", [("2d:4h:5m", 187500), ("D:1 H:2 M:3 S:4", 93784), ("", None), ("x", None)]
)
def test_durations(text, want):
    assert network._dur(text) == want


def _all_ips(v):
    if isinstance(v, dict):
        for x in v.values():
            yield from _all_ips(x)
    elif isinstance(v, list):
        for x in v:
            yield from _all_ips(x)
    elif isinstance(v, str):
        import ipaddress

        try:
            yield ipaddress.ip_network(v, strict=False)
        except ValueError:
            return


@pytest.mark.parametrize("scenario", ["ok", "router", "degraded", "ingress"])
def test_demo_addresses_are_documentation_ranges(scenario):
    import ipaddress

    from rdkb_modem_exporter.demo import DemoModem

    allowed = [ipaddress.ip_network(n) for n in (
        "203.0.113.0/24", "198.51.100.0/24", "192.0.2.0/24", "2001:db8::/32", "fe80::/10", "10.0.0.0/24",
        "255.255.255.0/32",
    )]  # fmt: skip
    m = DemoModem(1_700_000_000, 1, 7, scenario)
    res = m.step(m.end)
    info = res.snapshot.info
    doc = network.build(
        info.network, {"lan": {"ipv4": "10.0.0.1", "mask": "255.255.255.0"}}, info.bridge_mode, True
    )
    nets = list(_all_ips(doc))
    assert nets, "the demo has addresses"
    for n in nets:
        assert any(n.version == a.version and n.subnet_of(a) for a in allowed), n
