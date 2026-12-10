"""Signal level bands: single source for the UI, the API and the docs.

Commonly cited operator/installer guidance for DOCSIS 3.0 SC-QAM plus the DOCSIS 3.1 PHY
minimum-CNR table for OFDM. These are guidelines, not the ISP's provisioning limits.
"""

from __future__ import annotations

GOOD, MARGINAL, BAD, NA = "good", "marginal", "bad", "na"
_ORDER = {NA: -1, GOOD: 0, MARGINAL: 1, BAD: 2}

DS_POWER_GOOD = (-7.0, 7.0)
DS_POWER_MARGINAL = (-10.0, 10.0)
SNR_QAM_GOOD = 33.0
SNR_QAM_MARGINAL = 30.0
SNR_OFDM_GOOD = 38.0
SNR_OFDM_MARGINAL = 34.0
US_POWER_GOOD = (35.0, 49.0)
US_POWER_MARGINAL = (30.0, 52.0)
ERROR_RATIO_MARGINAL = 1e-6  # below this a handful of uncorrectables is normal (good)
ERROR_RATIO_BAD = 1e-4


def classify_ds_power(v: float | None, kind: str = "unknown") -> str:
    if v is None:
        return NA
    if DS_POWER_GOOD[0] <= v <= DS_POWER_GOOD[1]:
        return GOOD
    if DS_POWER_MARGINAL[0] <= v <= DS_POWER_MARGINAL[1]:
        return MARGINAL
    return BAD


def classify_ds_snr(v: float | None, kind: str = "unknown") -> str:
    if v is None:
        return NA
    good, marginal = (
        (SNR_OFDM_GOOD, SNR_OFDM_MARGINAL) if kind == "ofdm" else (SNR_QAM_GOOD, SNR_QAM_MARGINAL)
    )
    if v >= good:
        return GOOD
    if v >= marginal:
        return MARGINAL
    return BAD


def classify_us_power(v: float | None, kind: str = "unknown") -> str:
    if v is None or kind == "ofdma":
        return NA
    if US_POWER_GOOD[0] <= v <= US_POWER_GOOD[1]:
        return GOOD
    if US_POWER_MARGINAL[0] <= v <= US_POWER_MARGINAL[1]:
        return MARGINAL
    return BAD


def classify_error_ratio(uncorrectable: int | None, total: int | None) -> str:
    if uncorrectable is None or total is None or total <= 0:
        return NA
    ratio = uncorrectable / total
    if ratio < ERROR_RATIO_MARGINAL:
        return GOOD
    if ratio < ERROR_RATIO_BAD:
        return MARGINAL
    return BAD


def worst_band(bands) -> str:
    worst = NA
    for b in bands:
        if _ORDER.get(b, -1) > _ORDER[worst]:
            worst = b
    return worst


def bands() -> dict:
    """The numbers behind the bands, for the charts, gauges and spectrum (one source)."""
    return {
        "ds_power": {
            "domain": [-15, 15],
            "good": list(DS_POWER_GOOD),
            "marginal": list(DS_POWER_MARGINAL),
        },
        "ds_snr_qam": {
            "domain": [25, 45],
            "good_min": SNR_QAM_GOOD,
            "marginal_min": SNR_QAM_MARGINAL,
        },
        "ds_snr_ofdm": {
            "domain": [28, 48],
            "good_min": SNR_OFDM_GOOD,
            "marginal_min": SNR_OFDM_MARGINAL,
        },
        "us_power": {
            "domain": [25, 57],
            "good": list(US_POWER_GOOD),
            "marginal": list(US_POWER_MARGINAL),
        },
        "error_ratio": {"marginal_min": ERROR_RATIO_MARGINAL, "bad_min": ERROR_RATIO_BAD},
    }


def as_table() -> dict:
    """The band table as data, for /api/v1/thresholds and the UI legend."""
    return {
        "bands": bands(),
        "note": (
            "Commonly cited operator/installer guidance for DOCSIS 3.0 SC-QAM, with the DOCSIS 3.1 "
            "PHY minimum-CNR table for OFDM. Guidelines, not your ISP's provisioning limits."
        ),
        "rows": [
            {
                "measure": "Downstream power, SC-QAM and OFDM (dBmV)",
                "good": "-7 to +7",
                "marginal": "-10 to -7, +7 to +10",
                "bad": "below -10 or above +10",
                "notes": "DOCSIS receive range is -15..+15; most guides ask for within +/-7.",
            },
            {
                "measure": "Downstream SNR/MER, SC-QAM 256-QAM (dB)",
                "good": ">= 33",
                "marginal": "30 to 33",
                "bad": "< 30",
                "notes": "256-QAM needs about 30 dB; 33+ gives margin.",
            },
            {
                "measure": "Downstream MER, OFDM (dB)",
                "good": ">= 38",
                "marginal": "34 to 38",
                "bad": "< 34",
                "notes": "About 41 dB for 4096-QAM, 37 for 2048-QAM, 34 for 1024-QAM.",
            },
            {
                "measure": "Upstream power, SC-QAM (dBmV)",
                "good": "35 to 49",
                "marginal": "30 to 35, 49 to 52",
                "bad": "< 30 or > 52",
                "notes": "Near the top there is no headroom left.",
            },
            {
                "measure": "Upstream power, OFDMA",
                "good": "na",
                "marginal": "na",
                "bad": "na",
                "notes": "Reported on a different basis; no band.",
            },
            {
                "measure": "Uncorrectable codeword ratio",
                "good": "< 1e-6",
                "marginal": "1e-6 to < 1e-4",
                "bad": ">= 1e-4",
                "notes": "A few uncorrectables are common; a sustained ratio means packet loss.",
            },
            {
                "measure": "Lock",
                "good": "locked",
                "marginal": "",
                "bad": "not locked",
                "notes": "Unknown lock state = na.",
            },
        ],
    }
