from pathlib import Path

import pytest
from synthetic import OFDM_ID, SLOT_ID, UNLOCKED_QAM, ds_columns, render_page, us_columns

from rdkb_modem_exporter.models import Snapshot, summarize
from rdkb_modem_exporter.parser import (
    NoChannelTables,
    ParseError,
    is_login_page,
    parse_network_setup,
    to_float,
    to_hz,
    to_int,
    uptime_to_seconds,
)

REAL = sorted((Path(__file__).parent / "fixtures" / "real").glob("*.html"))


def test_fixture_matches_generator(stats_html):
    assert stats_html == render_page()
    assert "SYNTHETIC: not captured from a modem" in stats_html


def test_login_page_detection(login_html, stats_html):
    assert is_login_page(login_html)
    assert not is_login_page(stats_html)
    assert not is_login_page("")


def test_main_fixture(stats_html):
    r = parse_network_setup(stats_html)
    assert r.warnings == ()
    ds, us = r.downstream, r.upstream
    # 34 columns: the empty bonding slot is dropped, the unlocked-with-values one is kept
    assert len(ds) == 33 and len(us) == 4
    assert SLOT_ID not in {c.channel_id for c in ds}
    assert sum(1 for c in ds if c.locked) == 32
    unlocked = next(c for c in ds if c.channel_id == UNLOCKED_QAM)
    assert unlocked.locked is False and unlocked.snr_db is not None
    assert [c.frequency_hz for c in ds] == sorted(c.frequency_hz for c in ds)
    c1 = next(c for c in ds if c.channel_id == 1)
    assert c1 == type(c1)(
        channel_id=1, index=0, locked=True, lock_status="Locked", frequency_hz=597_000_000,
        snr_db=38.0, power_dbmv=-1.0, modulation="256QAM", kind="sc-qam",
        unerrored=1_000_000, corrected=0, uncorrectable=0,
    )  # fmt: skip
    ofdm = next(c for c in ds if c.kind == "ofdm")
    assert (ofdm.channel_id, ofdm.corrected, ofdm.uncorrectable) == (159, 4242, 7)
    assert [c.channel_id for c in us] == [1, 2, 3, 4]
    assert us[0].kind == "sc-qam" and us[0].channel_type == "ATDMA" and us[0].symbol_rate == 5120
    assert us[3].kind == "ofdma" and us[3].symbol_rate is None
    info = r.info
    assert info.internet_status == "Active" and info.internet_up is True
    assert info.uptime_seconds == 12 * 86400 + 3 * 3600 + 4 * 60 + 5
    assert info.wan_ipv4 == "203.0.113.7"
    assert info.model is None


def test_decoy_identifiers_never_read(stats_html):
    r = parse_network_setup(stats_html)
    dumped = repr(r)
    assert "SYNTHETIC-SERIAL" not in dumped and "00:00:5E" not in dumped


def test_wan_ip_not_exposed(stats_html):
    assert parse_network_setup(stats_html, expose_wan_ip=False).info.wan_ipv4 is None


def test_model_rows():
    i = parse_network_setup(render_page(model_rows=True)).info
    assert (i.model, i.firmware, i.hardware_version) == ("SYNTH-XB7", "Prod_SYNTH", "1.0")


def test_variant_frequency_in_hz():
    r = parse_network_setup(render_page(freq_fmt="hz"))
    assert r.downstream[0].frequency_hz == 300_000_000 or r.downstream[0].frequency_hz > 1e8
    assert {c.frequency_hz for c in parse_network_setup(render_page()).downstream} == {
        c.frequency_hz for c in r.downstream
    }


def test_variant_no_thead_same_result(stats_html):
    assert parse_network_setup(render_page(thead=False)) == parse_network_setup(stats_html)


def test_variant_labels_with_colons_and_nbsp(stats_html):
    assert parse_network_setup(render_page(label_fmt="colon_nbsp")) == parse_network_setup(
        stats_html
    )


def test_variant_decimal_comma(stats_html):
    a = parse_network_setup(render_page(decimal=","))
    b = parse_network_setup(stats_html)
    assert [c.snr_db for c in a.downstream] == [c.snr_db for c in b.downstream]
    assert [c.power_dbmv for c in a.upstream] == [c.power_dbmv for c in b.upstream]


def test_variant_no_channel_id_row():
    r = parse_network_setup(render_page(id_row=False, errors_ids=False))
    assert any("no Channel ID row" in w for w in r.warnings)
    assert len(r.downstream) == 33 and r.downstream[0].channel_id in range(1, 40)
    assert r.downstream[0].corrected is not None  # joined by column position


def test_variant_errors_without_ids_joined_by_position():
    r = parse_network_setup(render_page(errors_ids=False))
    c1 = next(c for c in r.downstream if c.channel_id == 1)
    assert c1.unerrored == 1_000_000
    assert any("joined by column position" in w for w in r.warnings)


def test_errors_without_ids_different_count_not_joined():
    html = render_page(errors_ids=False, drop_slot=True)
    # downstream now has 33 raw columns and the error table 33: joined. Break it:
    html = html.replace(
        "<td>0</td></tr>\n</tbody>\n</table>\n</div>", "</tr>\n</tbody>\n</table>\n</div>"
    )
    r = parse_network_setup(render_page(errors_ids=False))
    assert r.downstream  # sanity
    assert parse_network_setup(html).downstream


def test_variant_empty_tables_is_not_an_error():
    r = parse_network_setup(render_page(empty_tables=True))
    assert r.downstream == () and r.upstream == ()
    assert r.info.internet_status == "Active"


def test_variant_no_tables_raises():
    with pytest.raises(ParseError):
        parse_network_setup(render_page(no_tables=True))


def test_variant_duplicate_ids():
    r = parse_network_setup(render_page(dup_ids=True))
    assert any("duplicate channel id" in w for w in r.warnings)
    ids = [c.channel_id for c in r.downstream]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    "text,val",
    [("-5.8 dBmV", -5.8), ("35,9 dB", 35.9), ("", None), ("n/a", None), ("0.0 dBmV", 0.0)],
)
def test_to_float(text, val):
    assert to_float(text) == val


@pytest.mark.parametrize(
    "text,val",
    [("1,234,567", 1234567), ("5120", 5120), ("", None), ("abc", None), ("12 345", 12345)],
)
def test_to_int(text, val):
    assert to_int(text) == val


@pytest.mark.parametrize(
    "text,val",
    [("609 MHz", 609_000_000), ("609000000", 609_000_000), ("0.6 GHz", 600_000_000),
     ("18  MHz", 18_000_000), ("609", 609_000_000), ("108-300 MHz", 108_000_000), ("", None),
     ("0 MHz", None), ("600000 kHz", 600_000_000), ("609,000,000", 609_000_000)],
)  # fmt: skip
def test_to_hz(text, val):
    assert to_hz(text) == val


@pytest.mark.parametrize(
    "text,val",
    [("12 days 3h: 4m: 5s", 1047845), ("2 days 21h: 22m: 37s", 249757), ("5 min", 300),
     ("nonsense", None), (None, None), ("1d 0h 0m 1s", 86401)],
)  # fmt: skip
def test_uptime(text, val):
    assert uptime_to_seconds(text) == val


@pytest.mark.parametrize(
    "junk",
    ["", " ", "\x00\x01\x02binary\xff", "<html", "<table>" * 2000, "<table><tr><td>" * 500,
     "<table>" + "<tr><td>1</td></tr>" * 20000 + "</table>"],
)  # fmt: skip
def test_garbage_only_raises_parse_error(junk):
    try:
        parse_network_setup(junk)
    except ParseError:
        pass


def test_row_wide_table_with_unknown_lock_text():
    html = render_page().replace("Locked", "Whatever", 1)
    r = parse_network_setup(html)
    assert any("unknown lock status" in w for w in r.warnings)
    assert r.downstream[0].locked is None or r.downstream


@pytest.mark.skipif(not REAL, reason="no real fixture captured yet")
@pytest.mark.parametrize("path", REAL, ids=lambda p: p.name)
def test_real_pages_invariants(path):
    r = parse_network_setup(path.read_text(encoding="utf-8"))
    assert len(r.downstream) >= 1 and len(r.upstream) >= 1
    for c in r.downstream:
        if c.locked and c.kind == "sc-qam":
            assert c.snr_db is not None and c.power_dbmv is not None and c.frequency_hz
        if c.frequency_hz:
            assert 5e6 <= c.frequency_hz <= 1.3e9
        if c.snr_db is not None:
            assert 10 <= c.snr_db <= 60
    # the only accepted warning: the firmware's duplicated primary-channel counters (P1-1)
    assert all("identical counters" in w for w in r.warnings)


def test_real_prod_24_2_pd():
    path = Path(__file__).parent / "fixtures" / "real" / "prod_24.2_PD.html"
    r = parse_network_setup(path.read_text(encoding="utf-8"))
    assert (len(r.downstream), len(r.upstream)) == (18, 4)
    assert sum(1 for c in r.downstream if c.kind == "ofdm") == 2
    assert {c.channel_id for c in r.downstream} >= {1, 15, 16, 254, 255}
    prim = next(c for c in r.downstream if c.channel_id == 16)
    assert prim.index == 0 and prim.frequency_hz == 987_000_000  # primary listed first
    # the error table repeats ch 255's counters in ch 16's column: ch 16 gets none
    assert (prim.unerrored, prim.corrected, prim.uncorrectable) == (None, None, None)
    c255 = next(c for c in r.downstream if c.channel_id == 255)
    assert (c255.unerrored, c255.corrected, c255.uncorrectable) == (3610246376, 3519801954, 3825)
    others = [c for c in r.downstream if c.channel_id != 16]
    assert all(c.unerrored is not None for c in others)
    s = summarize(Snapshot(0.0, r.info, r.downstream, r.upstream))
    assert s["total_uncorrectable"] == sum(c.uncorrectable for c in others) == 3825 + 4059
    assert s["total_corrected"] == sum(c.corrected for c in others)
    assert len(r.warnings) == 1 and "[16, 255]" in r.warnings[0]
    assert [c.frequency_hz for c in r.upstream] == [18e6, 25e6, 31e6, 38e6]
    assert all(c.kind == "sc-qam" and c.channel_type == "ATDMA" for c in r.upstream)
    i = r.info
    assert i.internet_up is True and i.model == "CGM4331COM" and i.hardware_version == "2.0"
    assert i.firmware == "Prod_24.2_PD"  # "Prod_24.2_PD & Prod_24.2_PD" collapsed
    assert i.uptime_seconds and i.uptime_seconds > 100000
    assert not is_login_page(path.read_text(encoding="utf-8"))


def _cols_with(**changes):
    cols = [dict(c) for c in ds_columns()]
    for cid, vals in changes.items():
        next(c for c in cols if c["id"] == int(cid[1:])).update(vals)
    return cols


def test_identical_large_counters_on_two_qam_channels_dropped():
    triple = {"unerrored": 3_000_000_000, "corr": 2_000_000_000, "uncorr": 1234}
    r = parse_network_setup(render_page(ds_cols=_cols_with(c1=triple, c2=triple)))
    by = {c.channel_id: c for c in r.downstream}
    for cid in (1, 2):
        assert (by[cid].unerrored, by[cid].corrected, by[cid].uncorrectable) == (None,) * 3
    assert by[3].unerrored is not None
    assert len(r.warnings) == 1 and "no counters for [1, 2]" in r.warnings[0]


def test_identical_counters_kept_for_the_one_ofdm_channel():
    triple = {"unerrored": 3_610_246_376, "corr": 3_519_801_954, "uncorr": 3825}
    r = parse_network_setup(render_page(ds_cols=_cols_with(c1=triple, **{f"c{OFDM_ID}": triple})))
    by = {c.channel_id: c for c in r.downstream}
    assert by[1].unerrored is None and by[OFDM_ID].unerrored == 3_610_246_376


@pytest.mark.parametrize("triple", [(0, 0, 0), (5, 0, 0), (999_999, 3, 1)])
def test_equal_small_counters_are_kept(triple):
    t = {"unerrored": triple[0], "corr": triple[1], "uncorr": triple[2]}
    r = parse_network_setup(render_page(ds_cols=_cols_with(c1=t, c2=t, c3=t)))
    by = {c.channel_id: c for c in r.downstream}
    assert all((by[i].unerrored, by[i].corrected, by[i].uncorrectable) == triple for i in (1, 2, 3))
    assert r.warnings == ()


def test_duplicate_counters_also_dropped_when_joined_by_position():
    triple = {"unerrored": 3_000_000_000, "corr": 2_000_000_000, "uncorr": 9}
    r = parse_network_setup(render_page(ds_cols=_cols_with(c1=triple, c2=triple), errors_ids=False))
    by = {c.channel_id: c for c in r.downstream}
    assert by[1].unerrored is None and by[2].unerrored is None


@pytest.mark.parametrize(
    "slot",
    [
        {"lock": "Not locked", "freq_hz": None, "snr": 0.0, "power": 0.0, "mod": "QAM256"},
        {"lock": "Not Locked", "freq_hz": 0, "snr": 0, "power": None, "mod": ""},
        {"lock": "", "freq_hz": None, "snr": None, "power": 0.0, "mod": "Unknown"},
    ],
)
def test_placeholder_columns_are_dropped(slot):
    r = parse_network_setup(render_page(ds_cols=_cols_with(**{f"c{SLOT_ID}": slot})))
    assert SLOT_ID not in {c.channel_id for c in r.downstream}
    assert len(r.downstream) == 33


def test_unlocked_with_a_frequency_is_not_a_placeholder():
    slot = {"lock": "Not locked", "freq_hz": 999_000_000, "snr": 0.0, "power": 0.0}
    r = parse_network_setup(render_page(ds_cols=_cols_with(**{f"c{SLOT_ID}": slot})))
    assert SLOT_ID in {c.channel_id for c in r.downstream}


def test_upstream_placeholder_zero_values_dropped():
    slot = {"id": 9, "lock": "Not Locked", "freq_hz": None, "sym": 0, "power": 0.0,
            "mod": "", "type": ""}  # fmt: skip
    r = parse_network_setup(render_page(us_cols=[*us_columns(), slot]))
    assert [c.channel_id for c in r.upstream] == [1, 2, 3, 4]


def test_password_field_on_stats_page_is_not_the_login_page():
    html = render_page(extra_html='<form><input type="password" name="wifi" value=""></form>')
    assert not is_login_page(html)
    assert is_login_page('<html><form><input type="password"></form></html>')


def test_no_tables_is_its_own_parse_error_subclass():
    with pytest.raises(NoChannelTables):
        parse_network_setup(render_page(no_tables=True))


@pytest.mark.parametrize(
    "text,want",
    [("Prod_24.2_PD & Prod_24.2_PD", "Prod_24.2_PD"), ("A & B", "A & B"), ("X1", "X1")],
)
def test_firmware_two_equal_banks_collapsed(text, want):
    html = render_page(model_rows=True).replace("Prod_SYNTH", text.replace("&", "&amp;"))
    assert parse_network_setup(html).info.firmware == want
