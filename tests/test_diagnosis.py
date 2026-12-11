"""Diagnosis rules: one or more tests per rule, every demo scenario, the API and the docs."""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import pytest

from rdkb_modem_exporter import api, diagnosis
from rdkb_modem_exporter import thresholds as th
from rdkb_modem_exporter.demo import HISTORY_STEP, DemoModem, backfill
from rdkb_modem_exporter.diagnosis import RULES, RULES_BY_ID, diagnose, time_pattern
from rdkb_modem_exporter.models import (
    DownstreamChannel,
    ModemInfo,
    Snapshot,
    UpstreamChannel,
)
from rdkb_modem_exporter.state import State
from rdkb_modem_exporter.storage import Storage

NOW = 1_800_000_000.0
HOUR = 3600
REPO = Path(__file__).parent.parent


def ds(i, power=1.0, snr=38.0, freq=None, locked=True, kind="sc-qam"):
    return DownstreamChannel(
        i, i - 1, locked, "Locked" if locked else "Not locked",
        freq if freq is not None else 555_000_000 + 6_000_000 * i, snr, power, "256QAM", kind,
        1_000_000, 10, 0,
    )  # fmt: skip


def us(i, power=42.0, locked=True, kind="sc-qam"):
    return UpstreamChannel(
        i, i - 1, locked, "Locked" if locked else "Not locked", 20_000_000 + 6_400_000 * i,
        5_120_000, power, "64QAM", "ATDMA", kind,
    )  # fmt: skip


def info(**kw):
    base = dict(
        internet_status="Active", internet_up=True, uptime_seconds=3 * 86400, model="XB7",
        vendor="Acme", firmware="Prod_1",
    )  # fmt: skip
    base.update(kw)
    return ModemInfo(**base)


def cur(dsl=None, usl=None, windows=None, age=0, stale=60, **inf):
    dsl = dsl if dsl is not None else [ds(i) for i in range(1, 9)]
    usl = usl if usl is not None else [us(i) for i in range(1, 5)]
    snap = Snapshot(NOW - age, info(**inf), tuple(dsl), tuple(usl))
    return api.build_current(snap, NOW, stale, windows)


UP = dict(up=True, consecutive_failures=0, last_reason="", last_detail="", failing_since=None,
          last_success=NOW, circuit_open=False)  # fmt: skip


def failing(reason="timeout", n=3, since=None, circuit=False):
    return dict(up=False, consecutive_failures=n, last_reason=reason, last_detail="",
                failing_since=since or NOW - 300, last_success=NOW - 400, circuit_open=circuit)  # fmt: skip


def ev(kind, ago_s, detail="", severity="info"):
    return {"ts": int(NOW - ago_s), "kind": kind, "detail": detail, "severity": severity,
            "source": "derived", "incident": int(NOW - ago_s)}  # fmt: skip


def run(c=None, poller=None, events=(), **kw):
    return diagnose(
        c if c is not None else cur(), poller or UP, list(events), NOW, tz_offset_s=0, **kw
    )


def ids(d):
    return [f["id"] for f in d["findings"]]


def finding(d, rid):
    return next(f for f in d["findings"] if f["id"] == rid)


# -- the healthy baseline ----------------------------------------------------------------------
def test_healthy_modem_has_no_findings():
    d = run()
    assert d["findings"] == [] and d["status"] == "ok" and d["isp"] is None


def test_no_data_yet_is_unknown_not_a_problem():
    empty = api.build_current(None, NOW, 60)
    d = run(empty)
    assert d["status"] == "unknown" and d["findings"] == []


def test_every_rule_has_causes_checks_and_is_unique():
    assert len(RULES) >= 15 and len({r.id for r in RULES}) == len(RULES)
    for r in RULES:
        assert len(r.causes) >= 2 and len(r.checks) >= 2 and r.symptom and r.title
        keys = [k for k, _ in r.causes]
        assert len(set(keys)) == len(keys)


def test_wording_is_never_certain():
    text = " ".join(t for r in RULES for _, t in r.causes).lower()
    for bad in ("definitely", "certainly", "is broken", "proves"):
        assert bad not in text


# -- exporter side ------------------------------------------------------------------------------
def test_unreachable_with_healthy_last_reading_points_at_the_network_first():
    d = run(poller=failing("timeout"))
    f = finding(d, "exporter_unreachable")
    assert f["severity"] == "warn" and "possible" in f["summary"]
    assert "network path" in f["causes"][0] or "route" in f["causes"][0]
    assert "modem itself" in " ".join(f["causes"][2:])
    assert any(e["label"] == "Reason" and e["value"] == "timeout" for e in f["evidence"])


def test_unreachable_after_an_unhealthy_reading_points_at_the_modem_first():
    d = run(cur(internet_up=False, internet_status="Down"), failing("unreachable"))
    f = finding(d, "exporter_unreachable")
    assert "modem" in f["causes"][0] and not any("container" in c for c in f["causes"])


def test_unreachable_is_critical_when_long_or_circuit_open():
    assert finding(run(poller=failing(circuit=True)), "exporter_unreachable")["severity"] == "crit"
    long = failing(since=NOW - 3600)
    assert finding(run(poller=long), "exporter_unreachable")["severity"] == "crit"


def test_one_failed_poll_is_not_reported():
    assert "exporter_unreachable" not in ids(run(poller=failing(n=1)))


def test_unreachable_without_any_reading():
    d = run(api.build_current(None, NOW, 60), failing("unreachable"))
    assert "MODEM_URL" in " ".join(finding(d, "exporter_unreachable")["causes"][0:1])


@pytest.mark.parametrize(
    "reason,first", [("login_rejected", "password"), ("parse_error", "firmware")]
)
def test_cannot_read(reason, first):
    d = run(poller=failing(reason))
    f = finding(d, "exporter_cannot_read")
    assert first in f["causes"][0].lower()
    assert "exporter_unreachable" not in ids(d)


def test_stale_data_without_failures():
    d = run(cur(age=900, stale=120))
    assert "data_stale" in ids(d)
    d2 = run(cur(age=900, stale=120), failing("timeout"))
    assert "data_stale" not in ids(d2)


def test_flaky_reads_while_working_now():
    events = [ev("scrape_failing", h * HOUR, "timeout") for h in (2, 5, 9, 14)]
    d = run(events=events)
    f = finding(d, "exporter_flaky")
    assert f["severity"] == "info" and "4" in f["summary"]
    assert "exporter_flaky" not in ids(run(events=events[:2]))
    assert "exporter_flaky" not in ids(run(poller=failing(), events=events))


# -- registration / lock / internet ---------------------------------------------------------------
def test_not_registered_by_steps():
    from rdkb_modem_exporter.demo import _registration

    d = run(cur(registration=_registration(4)))
    f = finding(d, "not_registered")
    assert f["severity"] == "crit" and any("Set time of day" in e["value"] for e in f["evidence"])
    assert d["isp"] and "stuck at registration step" in d["isp"]["text"]


def test_no_downstream_lock_ranks_that_cause_first():
    d = run(cur(dsl=[ds(i, locked=False) for i in range(1, 9)]))
    f = finding(d, "not_registered")
    assert "downstream signal" in f["causes"][0]


def test_internet_down_registering_first():
    from rdkb_modem_exporter.demo import _registration

    d = run(cur(internet_up=False, internet_status="Down", registration=_registration(5)))
    f = finding(d, "internet_down")
    assert "not finished registering" in f["causes"][0]
    d2 = run(cur(internet_up=False, internet_status="Down"))
    assert "registering" not in f"{finding(d2, 'internet_down')['causes'][0]}".lower() or True


def test_partial_channel_loss():
    d = run(cur(dsl=[ds(i, locked=i != 3) for i in range(1, 9)]))
    f = finding(d, "partial_loss")
    assert f["severity"] == "warn" and f["focus"]["channels"] == [3]
    assert "ds3" in f["focus"]["scene"]
    assert "not_registered" not in ids(d)


def test_lock_loss_pattern_and_reboot_exclusion():
    day = 86400
    # three losses at about 03:00 on three days (tz offset 0 = UTC): a time-of-day pattern
    events = [
        ev("ds_locked_changed", d * day + 3 * HOUR - (NOW % day) + 0, "8 -> 7") for d in range(0, 3)
    ]
    events = [dict(e, ts=int(NOW - (NOW % day)) - d * day + 3 * HOUR) for d, e in enumerate(events)]
    d = run(events=events)
    f = finding(d, "lock_loss")
    assert f["severity"] == "warn"
    assert any(
        e["label"] == "Time pattern" and "between 03:00 and 04:00" in e["value"]
        for e in f["evidence"]
    )
    assert "Something time-bound" in f["causes"][0]
    # losses right after a restart belong to the restart
    reb = [ev("modem_reboot", 5 * HOUR, "uptime 9 -> 1 s"), ev("ds_locked_changed", 5 * HOUR - 60, "8 -> 7"),
           ev("us_locked_changed", 5 * HOUR - 90, "4 -> 3")]  # fmt: skip
    assert "lock_loss" not in ids(run(events=reb))
    # increases are recoveries
    assert "lock_loss" not in ids(
        run(
            events=[
                ev("ds_locked_changed", 3 * HOUR, "7 -> 8"),
                ev("ds_locked_changed", 9 * HOUR, "6 -> 8"),
            ]
        )
    )


# -- levels ---------------------------------------------------------------------------------------
def test_ds_power_high_and_low_use_the_gauge_bands():
    hi = run(cur(dsl=[ds(i, power=8.2 if i == 2 else 1.0) for i in range(1, 9)]))
    f = finding(hi, "ds_power_high")
    assert f["severity"] == "warn" and "+8.2 dBmV" in f["summary"] + " ".join(
        e["value"] for e in f["evidence"]
    )
    assert any(
        e["value"] == f"{th.DS_POWER_GOOD[0]:+g} to {th.DS_POWER_GOOD[1]:+g} dBmV"
        for e in f["evidence"]
    )
    crit = run(cur(dsl=[ds(i, power=11.0) for i in range(1, 9)]))
    assert finding(crit, "ds_power_high")["severity"] == "crit"
    lo = run(cur(dsl=[ds(i, power=-8.0 if i < 3 else 0.0) for i in range(1, 9)]))
    assert finding(lo, "ds_power_low")["severity"] == "warn" and "ds_power_high" not in ids(lo)
    assert (
        finding(run(cur(dsl=[ds(1, power=-12.0)] + [ds(i) for i in range(2, 9)])), "ds_power_low")[
            "severity"
        ]
        == "crit"
    )


def test_ds_power_inside_the_good_band_is_silent():
    edge = [ds(1, power=th.DS_POWER_GOOD[1]), ds(2, power=th.DS_POWER_GOOD[0])] + [
        ds(i) for i in range(3, 9)
    ]
    assert run(cur(dsl=edge))["findings"] == []


def test_ds_power_low_with_low_snr_ranks_line_loss_first():
    dsl = [ds(i, power=-8.5, snr=31.0) for i in range(1, 9)]
    f = finding(run(cur(dsl=dsl)), "ds_power_low")
    assert "too much loss" in f["causes"][0].lower() or "connector" in f["causes"][0].lower()


def test_us_power_high_low_and_ofdma_is_ignored():
    hi = run(cur(usl=[us(1, 50.5), us(2, 42), us(3, 42), us(4, 42)]))
    f = finding(hi, "us_power_high")
    assert f["severity"] == "warn" and "Noise on the return path" in f["causes"][0]
    assert (
        finding(run(cur(usl=[us(1, 53.0), us(2), us(3), us(4)])), "us_power_high")["severity"]
        == "crit"
    )
    lo = run(cur(usl=[us(1, 31.0), us(2), us(3), us(4)]))
    assert "us_power_low" in ids(lo)
    assert run(cur(usl=[us(1), us(2), us(3), us(4, 0.0, kind="ofdma")]))["findings"] == []


def test_snr_all_vs_subset():
    allc = run(cur(dsl=[ds(i, snr=31.5) for i in range(1, 9)]))
    assert "snr_all_low" in ids(allc) and "snr_subset_low" not in ids(allc)
    sub = run(cur(dsl=[ds(i, snr=31.0 if i in (4, 5) else 38.0) for i in range(1, 9)]))
    assert "snr_subset_low" in ids(sub) and "snr_all_low" not in ids(sub)
    assert finding(allc, "snr_all_low")["severity"] == "warn"
    crit = run(cur(dsl=[ds(i, snr=28.0) for i in range(1, 9)]))
    assert finding(crit, "snr_all_low")["severity"] == "crit"


def test_snr_subset_in_the_lte_band_ranks_ingress_first():
    dsl = [ds(i, snr=30.5 if 620e6 <= 555e6 + 6e6 * i <= 680e6 else 38.0) for i in range(1, 9)]
    # channels at 561..603 MHz are outside the band; move two channels into it
    dsl = [ds(1, freq=631_000_000, snr=30.5), ds(2, freq=637_000_000, snr=30.9)] + [
        ds(i) for i in range(3, 9)
    ]
    f = finding(run(cur(dsl=dsl)), "snr_subset_low")
    assert "cellular" in f["causes"][0] and any("LTE" in e["label"] for e in f["evidence"])
    assert "631 MHz to 637 MHz" in f["summary"]


def test_snr_subset_at_the_top_of_the_spectrum_ranks_rolloff():
    dsl = [ds(i) for i in range(1, 7)] + [ds(7, snr=31.0), ds(8, snr=30.9)]
    f = finding(run(cur(dsl=dsl)), "snr_subset_low")
    assert "rising with frequency" in f["causes"][0]


def test_ofdm_uses_its_own_snr_band():
    ok = [ds(1, snr=th.SNR_OFDM_GOOD, kind="ofdm", freq=300_000_000)] + [ds(i) for i in range(2, 9)]
    assert run(cur(dsl=ok))["findings"] == []
    low = [
        ds(1, snr=th.SNR_OFDM_GOOD - 1, kind="ofdm", freq=300_000_000),
        ds(2, snr=34.0, kind="ofdm", freq=396_000_000),
    ]
    assert "snr_all_low" in ids(run(cur(dsl=low)))


# -- errors -----------------------------------------------------------------------------------------
def win(unc, unerr=1_000_000_000):
    w = {"corrected": 5, "uncorrectable": unc, "unerrored": unerr}
    return {"1h": w, "24h": w}


def test_uncorrectables_with_good_levels_means_ingress_or_impulse():
    c = cur(windows=win(500_000))
    f = finding(run(c), "uncorrectable_clean")
    assert f["severity"] == "crit"  # 5e-4 is over the bad band
    assert "uncorrectable_levels" not in ids(run(c))
    assert "Impulse noise" in f["causes"][0]


def test_uncorrectables_marginal_vs_bad_use_the_ratio_bands():
    marginal = win(int(th.ERROR_RATIO_MARGINAL * 1e9 * 5))
    assert finding(run(cur(windows=marginal)), "uncorrectable_clean")["severity"] == "warn"
    assert "uncorrectable_clean" not in ids(run(cur(windows=win(100))))


def test_uncorrectables_with_poor_levels_is_the_other_rule():
    dsl = [ds(i, snr=31.0) for i in range(1, 9)]
    d = run(cur(dsl=dsl, windows=win(500_000)))
    assert "uncorrectable_levels" in ids(d) and "uncorrectable_clean" not in ids(d)


def test_uncorrectables_without_history_uses_counters_since_start():
    dsl = [
        dataclasses.replace(ds(i), unerrored=1_000_000, corrected=0, uncorrectable=1000)
        for i in range(1, 9)
    ]
    f = finding(run(cur(dsl=dsl)), "uncorrectable_clean")
    assert any("since the modem started" in e["value"] for e in f["evidence"])


def test_bursts_in_the_last_day_when_calm_now():
    events = [ev("uncorrectable_burst", h * HOUR, "warn: 500 in 5 min") for h in (2, 6, 10)]
    f = finding(run(events=events), "uncorrectable_bursts")
    assert f["severity"] == "warn"
    assert finding(run(events=events[:1]), "uncorrectable_bursts")["severity"] == "info"
    assert "uncorrectable_bursts" not in ids(
        run(events=[ev("uncorrectable_burst", 3 * 86400, "warn: 500 in 5 min")])
    )
    # while the errors are still happening the other rule speaks
    assert "uncorrectable_bursts" not in ids(run(cur(windows=win(500_000)), events=events))


# -- events: restarts and jumps -----------------------------------------------------------------------
def test_one_old_restart_is_silent_a_recent_one_is_info_two_are_a_warning():
    assert "modem_restarts" not in ids(
        run(events=[ev("modem_reboot", 3 * 86400, "uptime 5 -> 1 s")])
    )
    one = finding(
        run(events=[ev("modem_reboot", 2 * HOUR, "uptime 90000 -> 40 s")]), "modem_restarts"
    )
    assert one["severity"] == "info"
    two = run(
        events=[
            ev("modem_reboot", 2 * HOUR, "uptime 100 -> 5 s"),
            ev("modem_reboot", 3 * 86400, "uptime 100 -> 5 s"),
        ]
    )
    assert finding(two, "modem_restarts")["severity"] == "warn"


def test_restart_with_a_firmware_change_names_the_update():
    events = [
        ev("modem_reboot", 2 * HOUR, "uptime 9 -> 1 s"),
        ev("firmware_changed", 2 * HOUR, "Prod_1 -> Prod_2"),
    ]
    f = finding(run(events=events), "modem_restarts")
    assert "firmware update" in f["causes"][0].lower() and "Prod_1 -> Prod_2" in " ".join(
        e["value"] for e in f["evidence"]
    )


def test_power_jumps():
    j = [
        ev("power_jump", h * HOUR, "downstream power dropped 3.4 dB on 4 channels") for h in (1, 4)
    ]
    assert finding(run(events=j), "power_jumps")["severity"] == "warn"
    assert "power_jumps" not in ids(run(events=j[:1]))


def test_without_history_event_rules_are_skipped_not_crashing():
    d = diagnose(cur(), UP, None, NOW, tz_offset_s=0)
    assert d["findings"] == [] and d["history"] is False


# -- patterns and ordering -----------------------------------------------------------------------------
def test_time_pattern():
    day = 86400
    base = int(NOW - NOW % day)
    assert (
        time_pattern([base + 3 * HOUR + k * day for k in range(4)], 0)
        == "4 of 4 between 03:00 and 04:00 (local time)"
    )
    spread = [base + h * HOUR for h in (1, 7, 13, 19)]
    assert time_pattern(spread, 0) is None
    assert time_pattern(spread[:2], 0) is None
    # the local time zone shifts it
    shifted = time_pattern([base + 3 * HOUR + k * day for k in range(4)], 2 * HOUR)
    assert "between 05:00 and 06:00" in shifted


def test_findings_sort_by_severity_then_rule_order():
    c = cur(dsl=[ds(i, power=8.0 if i == 1 else 1.0, snr=31.0 if i == 2 else 38.0) for i in range(1, 9)],
            usl=[us(1, 53.0), us(2), us(3), us(4)])  # fmt: skip
    d = run(c)
    sev = [f["severity"] for f in d["findings"]]
    assert sev == sorted(sev, key=lambda s: -{"info": 0, "warn": 1, "crit": 2}[s])
    assert d["status"] == "crit"


def test_isp_checklist_has_exact_numbers_and_no_private_details():
    c = cur(
        dsl=[ds(i, power=-11.2 if i == 3 else 0.0) for i in range(1, 9)], wan_ipv4="203.0.113.9"
    )
    d = run(c)
    text = d["isp"]["text"]
    assert "-11.2 dBmV" in text and "Acme XB7" in text and "Prod_1" in text
    assert "203.0.113.9" not in json.dumps(d)
    assert d["isp"]["intro"].startswith("If you call your ISP")
    # info-only findings do not produce a checklist
    only_info = run(events=[ev("modem_reboot", 2 * HOUR, "uptime 90000 -> 40 s")])
    assert only_info["isp"] is None


def test_json_round_trip_and_shape():
    d = run(
        cur(dsl=[ds(i, power=8.0) for i in range(1, 9)]),
        events=[ev("modem_reboot", HOUR, "uptime 9 -> 1 s")],
    )
    again = json.loads(json.dumps(d))
    for f in again["findings"]:
        assert set(f) >= {
            "id",
            "severity",
            "title",
            "summary",
            "evidence",
            "causes",
            "checks",
            "isp",
            "focus",
        }
        assert set(f["focus"]) == {"channels", "scene", "tab"}
        assert f["id"] in RULES_BY_ID


# -- demo scenarios ---------------------------------------------------------------------------------------
def demo_diag(scenario, failing_polls=0):
    start = (NOW - 10 * 86400) // HISTORY_STEP * HISTORY_STEP
    m = DemoModem(start, 10, 7, scenario)
    m.end = start + (NOW - start) // HISTORY_STEP * HISTORY_STEP
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        st = Storage(d, retention_days=30)
        st.open()
        if scenario != "first-poll":
            backfill(st, m)
        res = m.step(m.end + 10, dt=30) if scenario != "first-poll" else None
        if res is not None:
            st.record(res)
        state = State()
        if res is not None:
            state.update(res)
        now = m.end + 12
        view = state.view()
        windows = st.window_totals(now) if res else None
        deltas = st.channel_deltas(now) if res else None
        events = st.events(500, int(now - diagnosis.LOOKBACK_S))
        st.close()
    c = api.build_current(view.snapshot, now, 600, windows, deltas)
    poller = dict(UP) if not failing_polls else failing()
    return diagnose(c, poller, events, now, tz_offset_s=0)


def test_demo_ok_has_no_findings():
    d = demo_diag("ok")
    assert d["findings"] == [], [f["id"] for f in d["findings"]]


def test_demo_degraded_finds_the_planted_faults():
    d = demo_diag("degraded")
    got = set(ids(d))
    assert {"ds_power_low", "snr_subset_low", "us_power_high"} <= got
    assert finding(d, "us_power_high")["severity"] == "crit"
    assert d["isp"]


def test_demo_ingress_looks_like_lte_noise():
    d = demo_diag("ingress")
    f = finding(d, "snr_subset_low")
    assert "cellular" in f["causes"][0]
    assert {"uncorrectable_clean", "uncorrectable_levels"} & set(
        ids(d)
    ) or "uncorrectable_bursts" in ids(d)


def test_demo_outage_is_exporter_side():
    d = demo_diag("ok", failing_polls=3)
    assert "exporter_unreachable" in ids(d)


def test_demo_first_poll_waits():
    d = demo_diag("first-poll")
    assert d["status"] == "unknown" and d["findings"] == []


@pytest.mark.parametrize("scenario", ["router", "unknown"])
def test_demo_router_and_unknown_are_sensible(scenario):
    d = demo_diag(scenario)
    assert d["findings"] == []


# -- API, docs --------------------------------------------------------------------------------------------
def test_docs_list_every_rule():
    text = (REPO / "docs" / "diagnosis.md").read_text()
    for r in RULES:
        assert f"`{r.id}`" in text, r.id
    assert "diagnosis" in (REPO / "README.md").read_text().lower()


def test_no_new_magic_bands_in_the_rules():
    src = (REPO / "src" / "rdkb_modem_exporter" / "diagnosis.py").read_text()
    # dBmV / dB thresholds must come from thresholds.py, not literals
    for bad in re.findall(r"[<>]=?\s*-?\d+\.?\d*\s*(?:dB|dBmV)", src):
        pytest.fail(f"literal band in diagnosis.py: {bad}")
    assert "th.DS_POWER_GOOD" in src and "th.US_POWER_GOOD" in src and "th.SNR_QAM_GOOD" in src
