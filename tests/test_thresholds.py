import pytest

from rdkb_modem_exporter import thresholds as th
from rdkb_modem_exporter.models import DownstreamChannel, ModemInfo, Snapshot, summarize


@pytest.mark.parametrize(
    "v,band",
    [(None, "na"), (-10.1, "bad"), (-10, "marginal"), (-7.01, "marginal"), (-7, "good"),
     (0, "good"), (7, "good"), (7.01, "marginal"), (10, "marginal"), (10.01, "bad")],
)  # fmt: skip
def test_ds_power(v, band):
    assert th.classify_ds_power(v) == band
    assert th.classify_ds_power(v, "ofdm") == band


@pytest.mark.parametrize(
    "v,kind,band",
    [(29.9, "sc-qam", "bad"), (30, "sc-qam", "marginal"), (32.9, "sc-qam", "marginal"),
     (33, "sc-qam", "good"), (33.5, "unknown", "good"), (33.9, "ofdm", "bad"),
     (34, "ofdm", "marginal"), (37.9, "ofdm", "marginal"), (38, "ofdm", "good"), (None, "ofdm", "na")],
)  # fmt: skip
def test_ds_snr(v, kind, band):
    assert th.classify_ds_snr(v, kind) == band


@pytest.mark.parametrize(
    "v,band",
    [(29.9, "bad"), (30, "marginal"), (34.9, "marginal"), (35, "good"), (49, "good"),
     (49.1, "marginal"), (52, "marginal"), (52.1, "bad"), (None, "na")],
)  # fmt: skip
def test_us_power(v, band):
    assert th.classify_us_power(v, "sc-qam") == band


def test_us_power_ofdma_has_no_band():
    assert th.classify_us_power(40, "ofdma") == "na"


@pytest.mark.parametrize(
    "unc,total,band",
    [(0, 1000, "good"), (1, 1_000_000, "marginal"), (1, 10_000, "bad"), (1, 20_000, "marginal"),
     (5, 0, "na"), (None, 5, "na"), (5, None, "na")],
)  # fmt: skip
def test_error_ratio(unc, total, band):
    assert th.classify_error_ratio(unc, total) == band


def test_worst_band():
    assert th.worst_band(["na", "good"]) == "good"
    assert th.worst_band(["good", "bad", "marginal"]) == "bad"
    assert th.worst_band(["na"]) == "na"
    assert th.worst_band([]) == "na"


def test_as_table():
    t = th.as_table()
    assert t["rows"] and "guideline" in t["note"].lower()


def ch(i, locked, snr, power, **kw):
    return DownstreamChannel(i, i, locked, "", 600_000_000, snr, power, "256QAM", "sc-qam", **kw)


def test_summarize_ignores_unlocked_and_none():
    snap = Snapshot(
        0,
        ModemInfo(),
        (ch(1, True, 40.0, 1.0, corrected=5, uncorrectable=1), ch(2, False, 10.0, -20.0),
         ch(3, None, None, None), ch(4, True, 41.0, 2.0, corrected=7, uncorrectable=None)),
    )  # fmt: skip
    s = summarize(snap)
    assert (s["ds_total"], s["ds_locked"]) == (4, 2)
    assert (s["ds_snr_min"], s["ds_snr_max"], s["ds_snr_avg"]) == (40.0, 41.0, 40.5)
    assert (s["ds_power_min"], s["ds_power_max"]) == (1.0, 2.0)
    assert s["total_corrected"] == 12 and s["total_uncorrectable"] == 1


def test_summarize_empty_is_none():
    s = summarize(Snapshot(0, ModemInfo()))
    assert s["ds_snr_min"] is None and s["us_power_avg"] is None
    assert s["total_corrected"] is None and s["ds_total"] == 0
