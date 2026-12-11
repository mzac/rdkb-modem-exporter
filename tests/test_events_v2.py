"""Derived events (2.1): schema migration, severity, incident grouping and each new kind."""

import sqlite3

import pytest
from test_storage import POLL, ds, poll, us

from rdkb_modem_exporter.events import severity_of, title_of
from rdkb_modem_exporter.models import ModemInfo, PollResult, RegStep, Snapshot
from rdkb_modem_exporter.storage import Storage

T0 = 1_000_000
STEPS = ("hardware", "downstream", "ranging", "dhcp", "tod", "config", "registration")


def reg(done=7, state="Complete"):
    return tuple(
        RegStep(k, k.title(), "Complete" if i < done else state, i < done)
        for i, k in enumerate(STEPS)
    )


def rich(ts, *, uptime=1000, power=1.0, ds_power=None, unc=0, firmware="Prod_1", **info_kw):
    """A poll with the 2.1 info fields; ds_power = {channel: dBmV} overrides ``power``."""
    chans = []
    for c in (1, 2):
        p = (ds_power or {}).get(c, power)
        chans.append(ds(c, 0, unc, 1000, power=p))
    info = ModemInfo("Active", True, "x", uptime, "203.0.113.7", firmware=firmware, **info_kw)
    snap = Snapshot(ts, info, tuple(chans), (us(1),))
    return PollResult(ts, True, snapshot=snap, duration_s=2.0)


@pytest.fixture
def st(tmp_path):
    s = Storage(tmp_path, poll_interval=POLL)
    s.open()
    yield s
    s.close()


def run(st, *results):
    out = []
    for r in results:
        out.append([k for k, _ in st.record(r)])
    return out


def test_migration_from_v1_keeps_rows(tmp_path):
    con = sqlite3.connect(tmp_path / "modem.db")
    con.executescript(
        """CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
        INSERT INTO meta VALUES ('schema_version', '1');
        CREATE TABLE poll (ts INTEGER PRIMARY KEY, ok INTEGER NOT NULL, reason TEXT NOT NULL DEFAULT '',
          duration_ms INTEGER NOT NULL, internet_up INTEGER, uptime_s INTEGER, ds_total INTEGER,
          ds_locked INTEGER, us_total INTEGER, us_locked INTEGER, d_corrected INTEGER,
          d_uncorrectable INTEGER, d_unerrored INTEGER);
        CREATE TABLE ds_sample (ts INTEGER NOT NULL, channel INTEGER NOT NULL, locked INTEGER,
          freq_hz INTEGER, snr_db REAL, power_dbmv REAL, modulation TEXT, unerrored INTEGER,
          corrected INTEGER, uncorrectable INTEGER, d_unerrored INTEGER, d_corrected INTEGER,
          d_uncorrectable INTEGER, PRIMARY KEY (ts, channel)) WITHOUT ROWID;
        CREATE TABLE us_sample (ts INTEGER NOT NULL, channel INTEGER NOT NULL, locked INTEGER,
          freq_hz INTEGER, symbol_rate INTEGER, power_dbmv REAL, modulation TEXT,
          channel_type TEXT, PRIMARY KEY (ts, channel)) WITHOUT ROWID;
        CREATE TABLE event (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,
          kind TEXT NOT NULL, detail TEXT NOT NULL);
        INSERT INTO event (ts, kind, detail) VALUES (5, 'modem_reboot', 'uptime 900 -> 10 s');"""
    )
    con.commit()
    con.close()
    s = Storage(tmp_path, poll_interval=POLL)
    s.open()
    ev = s.events(10)
    assert ev == [
        {"ts": 5, "kind": "modem_reboot", "detail": "uptime 900 -> 10 s",
         "severity": "info", "source": "derived", "incident": None}
    ]  # fmt: skip
    ver = s._con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
    assert ver == "2"
    names = {r[0] for r in s._con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"ext_sample", "modem_log", "own_login"} <= names
    s.record(poll(T0))  # and it is writable
    s.close()
    s2 = Storage(tmp_path, poll_interval=POLL)
    s2.open()  # a second open of the migrated file is a no-op
    assert not list(tmp_path.glob("modem.db.corrupt-*"))
    s2.close()


def test_severity_and_titles():
    assert severity_of("modem_reboot") == "crit" and severity_of("internet_down") == "crit"
    assert severity_of("ds_locked_changed", "18 -> 17") == "warn"
    assert severity_of("ds_locked_changed", "17 -> 18") == "info"
    assert severity_of("signal_band_changed", "good -> bad: x") == "crit"
    assert severity_of("signal_band_changed", "marginal -> good: x") == "info"
    assert (
        severity_of("registration_changed", "incomplete: Upstream ranging is In Progress") == "crit"
    )
    assert severity_of("something_new") == "info"
    assert title_of("modem_reboot", "uptime 718534 -> 95 s") == "Modem restarted after 8 d 7 h"
    assert title_of("ds_locked_changed", "18 -> 17") == "Downstream channels locked: 18 -> 17"
    assert title_of("something_new") == "something new"


def test_reboot_reset_and_lock_change_share_one_incident(st):
    st.record(poll(T0, uptime=5000, counters={1: (500, 5, 1000), 2: (500, 5, 1000)}))
    # 3 polls later the modem restarted: uptime drops, counters restart, a channel is gone
    r = poll(T0 + POLL, uptime=40, chans=(1,), counters={1: (1, 0, 10)})
    kinds = [k for k, _ in st.record(r)]
    assert {"modem_reboot", "counters_reset", "ds_locked_changed"} <= set(kinds)
    rows = st.events(20)
    inc = {e["incident"] for e in rows if e["ts"] == T0 + POLL}
    assert inc == {T0 + POLL} and {e["severity"] for e in rows if e["kind"] == "modem_reboot"} == {
        "crit"
    }


def test_registration_change_and_back(st):
    out = run(st, rich(T0, registration=reg()), rich(T0 + POLL, registration=reg(3, "In Progress")),
              rich(T0 + 2 * POLL, registration=reg()))  # fmt: skip
    assert (
        out[0] == [] and out[1] == ["registration_changed"] and out[2] == ["registration_changed"]
    )
    ev = st.events(10)
    assert (ev[1]["severity"], ev[1]["detail"]) == ("crit", "incomplete: Dhcp is In Progress")
    assert ev[0]["severity"] == "info"
    assert run(st, rich(T0 + 3 * POLL, registration=None))[0] == []  # unknown firmware: no event


def test_primary_firmware_bridge_lease(st):
    a = rich(T0, primary_downstream=1, bridge_mode=True, dhcp_lease_remaining_s=100_000)
    b = rich(T0 + POLL, primary_downstream=2, bridge_mode=False, dhcp_lease_remaining_s=200_000)
    res = run(st, a, b)
    assert set(res[1]) >= {"primary_channel_changed", "bridge_mode_changed", "lease_renewed"}
    # a lease that merely counts down is not a renewal
    assert "lease_renewed" not in run(st, rich(T0 + 2 * POLL, dhcp_lease_remaining_s=199_000))[0]
    assert "firmware_changed" in run(st, rich(T0 + 3 * POLL, firmware="Prod_2"))[0]


def test_power_jump_needs_3_db(st):
    assert run(st, rich(T0), rich(T0 + POLL, power=3.9))[1] == []  # +2.9 dB
    out = run(st, rich(T0 + 2 * POLL, power=7.0))  # +3.1 dB on both channels
    assert out[0] == ["power_jump"]
    ev = st.events(1)[0]
    assert ev["detail"].startswith("downstream power rose 3.1 dB on 2 channels")
    # more than 15 minutes apart: no comparison
    assert "power_jump" not in run(st, rich(T0 + 2 * POLL + 1000, power=1.0))[0]


def test_signal_band_must_stay_two_polls(st):
    out = run(st, rich(T0), rich(T0 + POLL, power=9.0), rich(T0 + 2 * POLL, power=1.0))
    assert "signal_band_changed" not in sum(out, [])  # one marginal poll, then back: no event
    out = run(st, rich(T0 + 3 * POLL, power=9.0), rich(T0 + 4 * POLL, power=9.5))
    assert out[1].count("signal_band_changed") == 1
    e = [x for x in st.events(20) if x["kind"] == "signal_band_changed"][0]
    assert e["detail"].startswith("good -> marginal") and e["severity"] == "warn"


def test_burst_opens_once_closes_after_three_clean_polls(st):
    counters = lambda n, x: {1: (0, x, 5_000_000 * n), 2: (0, 0, 5_000_000 * n)}  # noqa: E731
    run(st, poll(T0, counters=counters(0, 0)))
    ks = []
    for i, x in enumerate((150, 400, 400, 400, 400, 400), start=1):  # +150, +250, then clean
        ks.append([k for k, _ in st.record(poll(T0 + i * POLL, counters=counters(i, x)))])
    flat = sum(ks, [])
    assert flat.count("uncorrectable_burst") == 1 and flat.count("uncorrectable_burst_end") == 1
    assert ks[0] == ["uncorrectable_burst"] and ks[4] == ["uncorrectable_burst_end"]
    assert ks[2] == [] and ks[3] == []  # the 1st and 2nd clean polls say nothing


def test_small_error_deltas_are_not_a_burst(st):
    run(st, poll(T0, counters={1: (0, 0, 1000), 2: (0, 0, 1000)}))
    out = run(st, poll(T0 + POLL, counters={1: (0, 99, 10_000_000), 2: (0, 0, 10_000_000)}))
    assert out[0] == []  # 99 < 100 and the ratio is tiny
