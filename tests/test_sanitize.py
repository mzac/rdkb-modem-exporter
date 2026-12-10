import pytest
from conftest import CANARY

from rdkb_modem_exporter.parser import parse_network_setup
from rdkb_modem_exporter.sanitize import SanitizeAbort, sanitize_html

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
    out, _ = sanitize_html(PAGE)
    assert "aa:bb:cc:dd:ee:ff" not in out and "00-11-22-33-44-55" not in out
    assert "84.1.2.3" not in out and "203.0.113.1" in out
    assert "192.168.0.5" in out and "10.0.0.1" in out
    assert "2001:db8:85a3" not in out and "2001:db8::1" in out
    assert "12:30:45" in out  # a clock time is not an IPv6 address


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


def test_abort_when_secret_remains():
    page = PAGE.replace("<p>", f"<p>{CANARY} ")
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
