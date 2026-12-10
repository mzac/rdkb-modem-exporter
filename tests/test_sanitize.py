import pytest
from conftest import CANARY

from rdkb_modem_exporter import sanitize as san
from rdkb_modem_exporter.parser import parse_network_setup
from rdkb_modem_exporter.sanitize import SanitizeAbort, sanitize_html, scrub_network

PAGE = """<html><body>
<script>var tok = "TOKEN-12345"; // S3cr3t-Pa55-Canary</script>
<form><input type="password" name="p" value="hunter22"><input type="hidden" name="h" value="abc">
<input type="text" name="ssid" value="MyHomeWifi-Canary"><input type="submit" value="Save">
<textarea name="notes">wifi key TextareaSecret</textarea></form>
<!-- debug: admin password CommentSecret -->
<div class="form-row" onclick="x('OnClickSecret')" data-key="DataAttrSecret" title="TitleSecret">
<label>Network Key:</label><span class="value">UnlabelledValueSecret</span></div>
<span class="value">LooseValueSecret</span>
<div class="form-row"><span class="readonlyLabel">Internet:</span><span class="value">Active</span>
<span class="value">SecondValueSecret</span></div>
<table><tr><td><b>Key</b></td><td><span class="readonlyLabel">Vendor:</span></td>
<td><span class="value">TableValueSecret</span></td></tr></table>
<div class="form-row"><span class="readonlyLabel">Internet:</span><span class="value">Active</span></div>
<div class="form-row"><span class="readonlyLabel">WPS PIN:</span><span class="value">51693855</span></div>
<div class="form-row"><span class="readonlyLabel">Serial Number:</span><span class="value">SN123456</span></div>
<div class="form-row"><span class="readonlyLabel">CM MAC:</span><span class="value">aa:bb:cc:dd:ee:ff</span></div>
<div class="form-row"><span class="readonlyLabel">BOOT Version:</span><span class="value">S1TC-3.63.20.104</span></div>
<div class="form-row"><span class="readonlyLabel">Something New:</span><span class="value">secret-ish</span></div>
<p>peer 84.1.2.3 lan 192.168.0.5 modem 10.0.0.1 v6 2001:db8:85a3::8a2e:370:7334
 mac 00-11-22-33-44-55 time 12:30:45</p>
</body></html>"""


def test_allowlist_redacts_unknown_labels():
    out, report = sanitize_html(PAGE)
    assert "51693855" not in out and "SN123456" not in out and "secret-ish" not in out
    assert "Active" in out
    assert "S1TC-3.63.20.104" in out  # an allowlisted version string survives the IP rule
    assert any("redacted" in r for r in report)


def test_network_rules():
    text = (
        "peer 84.1.2.3 lan 192.168.0.5 modem 10.0.0.1 v6 2001:db8:85a3::8a2e:370:7334"
        " mac 00-11-22-33-44-55 aa:bb:cc:dd:ee:ff time 12:30:45"
    )
    out, counts = scrub_network(text)
    assert "aa:bb:cc:dd:ee:ff" not in out and "00-11-22-33-44-55" not in out
    assert "84.1.2.3" not in out and "203.0.113.1" in out
    assert "192.168.0.5" in out and "10.0.0.1" in out
    assert "2001:db8:85a3" not in out and "2001:db8::1" in out
    assert "12:30:45" in out  # a clock time is not an IPv6 address
    assert counts == {"mac": 2, "ipv4": 1, "ipv6": 1}


def test_inputs_and_scripts():
    out, _ = sanitize_html(PAGE)
    assert "hunter22" not in out and "TOKEN-12345" not in out and 'value="abc"' not in out
    assert "MyHomeWifi-Canary" not in out and "TextareaSecret" not in out
    assert 'value="Save"' in out  # buttons keep their caption


@pytest.mark.parametrize(
    "secret",
    ["UnlabelledValueSecret", "LooseValueSecret", "SecondValueSecret", "TableValueSecret",
     "CommentSecret", "OnClickSecret", "DataAttrSecret", "TitleSecret"],
)  # fmt: skip
def test_allowlist_has_no_holes(secret):
    out, _ = sanitize_html(PAGE)
    assert secret not in out


def test_sanitizing_is_idempotent():
    once, _ = sanitize_html(PAGE)
    twice, _ = sanitize_html(once)
    assert once == twice


def test_abort_when_secret_remains(monkeypatch):
    page = PAGE.replace("<p>", f"<p>{CANARY} ")
    assert CANARY not in sanitize_html(page, [CANARY])[0]  # the text rule already removes it
    monkeypatch.setattr(san, "_cell_ok", lambda text: True)  # a rule disabled: the canary fires
    with pytest.raises(SanitizeAbort):
        sanitize_html(page, [CANARY])


def test_short_secret_ignored():
    sanitize_html(PAGE + "<p>abc</p>", ["abc"])


def test_channel_tables_untouched(stats_html):
    out, _ = sanitize_html(stats_html)
    a, b = parse_network_setup(stats_html), parse_network_setup(out)
    assert a.downstream == b.downstream and a.upstream == b.upstream
    assert "SYNTHETIC-SERIAL" not in out


def test_real_fixture_is_stable(tmp_path):
    from pathlib import Path

    p = Path(__file__).parent / "fixtures" / "real" / "prod_24.2_PD.html"
    html = p.read_text(encoding="utf-8")
    out, _ = sanitize_html(html)
    assert out == html  # the committed fixture is the sanitizer's own output
    assert parse_network_setup(out).downstream == parse_network_setup(html).downstream


# ---- sanitizer v2: one synthetic page per leak path -------------------------------------
LEAKS = """<html><body>
<div id="header"><ul><li class="first-child">hostuser-Canary</li></ul></div>
<div id="content">
<h1>Gateway > Connection > Status</h1>
<h2>Private Wi-Fi Network- <span class="connection_text">HomeSsid-Canary</span></h2>
<div class="module"><div class="form-row"><span class="readonlyLabel">Model:</span>
<span class="value">CGM4331COM</span></div>
<div class="form-row"><span class="readonlyLabel">Security:</span><span class="value">WpaSecret-Canary</span></div>
<div class="form-row"><span class="readonlyLabel">Connection Speed:</span><span class="value">2500 Mbps</span></div>
<div class="form-row"><span class="readonlyLabel">Vendor:</span><span class="value">Technicolor</span></div>
</div>
<table><tr><th>Host Name</th><th>Connection</th></tr>
<tr><td><b><font>LaptopOfBob-Canary</font></b></td><td>Ethernet</td></tr>
<tr><td>44</td><td>12.5 dB</td></tr></table>
<p>Welcome back Alice-Canary</p>
<script>var isBridge = "bridge-static"; var token = "ScriptSecret-Canary"; var HTTPPORT = 8080;</script>
</div></body></html>"""
CANARIES = [
    "hostuser-Canary",
    "HomeSsid-Canary",
    "WpaSecret-Canary",
    "LaptopOfBob-Canary",
    "Alice-Canary",
    "ScriptSecret-Canary",
]


def test_every_leak_path_comes_out_clean():
    out, report = sanitize_html(LEAKS)
    for c in CANARIES:
        assert c.lower() not in out.lower(), c
    assert "CGM4331COM" in out and "2500 Mbps" in out and "12.5 dB" in out  # allowed + grammar
    assert 'var isBridge = "bridge-static";' in out and "HTTPPORT" in out  # allowlisted vars
    assert "token" not in out
    assert "REDACTED-HEADING" not in out or "Wi-Fi" in out
    assert any(r.startswith("kept: model = CGM4331COM") for r in report)


def test_allowed_label_with_the_wrong_grammar_is_blanked():
    page = LEAKS.replace("2500 Mbps", "my-private-name-Canary")
    out, _ = sanitize_html(page)
    assert "my-private-name-canary" not in out.lower()


def test_sanitizer_v2_is_idempotent_on_the_leak_page():
    once, _ = sanitize_html(LEAKS)
    twice, _ = sanitize_html(once)
    assert once == twice


@pytest.mark.parametrize("rule", ["_cell_ok", "_grammar_ok"])
def test_canary_aborts_when_a_rule_is_disabled(monkeypatch, rule):
    monkeypatch.setattr(san, rule, lambda *a: True)
    with pytest.raises(SanitizeAbort):
        sanitize_html(LEAKS)


def test_extra_secret_strings_abort(monkeypatch):
    monkeypatch.setattr(san, "_cell_ok", lambda text: True)
    with pytest.raises(SanitizeAbort):
        sanitize_html(LEAKS, ["Alice-Canary"])


def test_planted_token_never_survives_outside_the_allowlist():
    import random

    from bs4 import BeautifulSoup, NavigableString

    rng = random.Random(5)
    for n in range(40):
        soup = BeautifulSoup(LEAKS, "lxml")
        nodes = [
            t for t in soup.find_all(string=True)
            if isinstance(t, NavigableString) and t.strip() and t.parent.name != "script"
        ]  # fmt: skip
        t = rng.choice(nodes)
        token = f"plant{n}zzq"
        parent = t.parent
        t.replace_with(str(t) + token)
        out, _ = sanitize_html(str(soup))
        label_or_static = parent.name == "label" or "readonlyLabel" in (parent.get("class") or [])
        if not label_or_static and "value" not in (parent.get("class") or []):
            assert token not in out, (n, parent.name)


def test_bridge_banner_survives():
    page = '<html><body><div id="header"><p class="bridmar">The Device is currently in Bridge Mode.</p></div><div id="content"></div></body></html>'
    out, _ = sanitize_html(page)
    assert "currently in Bridge Mode" in out


def _discovery_fixtures():
    from pathlib import Path

    d = Path(__file__).parent / "fixtures" / "discovery"
    return sorted(d.glob("*.html")) if d.is_dir() else []


@pytest.mark.parametrize("path", _discovery_fixtures(), ids=lambda p: p.name)
def test_discovery_fixtures_are_byte_stable(path):
    html = path.read_text(encoding="utf-8")
    out, _ = sanitize_html(html)
    again, _ = sanitize_html(out)
    assert out == again


def test_heading_text_is_blanked_even_if_the_heading_rule_is_disabled(monkeypatch):
    page = LEAKS.replace("<h1>", "<h1>Alice's Home-Canary ")
    monkeypatch.setattr(san, "_heading_ok", lambda text: True)
    assert "home-canary" not in sanitize_html(page)[0].lower()  # the text rule is the 2nd layer
