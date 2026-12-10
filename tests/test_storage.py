import sqlite3
import threading

import pytest

from rdkb_modem_exporter.models import (
    DownstreamChannel,
    ModemInfo,
    PollResult,
    Snapshot,
    UpstreamChannel,
)
from rdkb_modem_exporter.storage import (
    DAY,
    DELTA_MAX_GAP,
    WRAP32,
    Storage,
    StorageError,
    counter_delta,
)

POLL = 120


def ds(cid, corrected=0, uncorr=0, unerrored=1000, snr=40.0, power=1.0, freq=600_000_000):
    return DownstreamChannel(cid, cid - 1, True, "Locked", freq, snr, power, "256QAM", "sc-qam",
                             unerrored, corrected, uncorr)  # fmt: skip


def us(cid):
    return UpstreamChannel(
        cid, cid - 1, True, "Locked", 20_000_000, 5120, 42.0, "QAM", "ATDMA", "sc-qam"
    )


def poll(
    ts,
    chans=(1, 2),
    counters=None,
    uptime=1000,
    internet=True,
    wan="203.0.113.7",
    ok=True,
    reason="",
):
    if not ok:
        return PollResult(ts, False, reason, "", 1.0)
    counters = counters or {}
    d = tuple(ds(c, *counters.get(c, (0, 0, 1000))) for c in chans)
    info = ModemInfo("Active", internet, "x", uptime, wan)
    return PollResult(ts, True, snapshot=Snapshot(ts, info, d, (us(1),)), duration_s=2.0)


@pytest.fixture
def store(tmp_path):
    s = Storage(tmp_path, retention_days=30, db_max_mb=256, poll_interval=POLL)
    s.open()
    yield s
    s.close()


def kinds(events):
    return [k for k, _ in events]


def test_schema_and_autovacuum(store):
    con = sqlite3.connect(store.path)
    assert con.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"meta", "poll", "ds_sample", "us_sample", "event"} <= names
    assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "1"


def test_deltas_and_sums(store):
    t = 1_000_000
    store.record(poll(t, counters={1: (10, 1, 1000), 2: (5, 0, 500)}))
    store.record(poll(t + POLL, counters={1: (15, 3, 1900), 2: (5, 0, 900)}))
    rows = dict(
        ((r[0], r[1]), r[2:])
        for r in store._query(
            "SELECT ts, channel, d_unerrored, d_corrected, d_uncorrectable FROM ds_sample"
        )
    )
    assert rows[(t, 1)] == (None, None, None)
    assert rows[(t + POLL, 1)] == (900, 5, 2)
    assert rows[(t + POLL, 2)] == (400, 0, 0)
    d = store._query(
        "SELECT d_corrected, d_uncorrectable, d_unerrored FROM poll WHERE ts=?", (t + POLL,)
    )[0]
    assert d == (5, 2, 1300)


def test_counter_reset_gives_null_and_one_event(store):
    t = 2_000_000
    store.record(poll(t, counters={1: (100, 5, 5000), 2: (100, 5, 5000)}))
    ev = store.record(poll(t + POLL, counters={1: (3, 0, 10), 2: (3, 0, 10)}))
    assert kinds(ev).count("counters_reset") == 1
    r = store._query("SELECT d_corrected FROM ds_sample WHERE ts=?", (t + POLL,))
    assert r == [(None,), (None,)]


def test_delta_kept_across_a_backoff_gap(store):
    t = 3_000_000
    store.record(poll(t, counters={1: (1, 0, 10)}, chans=(1,), uptime=5000))
    store.record(poll(t + 900, counters={1: (5, 2, 20)}, chans=(1,), uptime=5900))
    r = store._query("SELECT d_corrected, d_uncorrectable FROM ds_sample WHERE ts=?", (t + 900,))
    assert r == [(4, 2)]  # the errors of the incident are kept (P2-5)


def test_gap_longer_than_two_hours_gives_null(store):
    t = 3_100_000
    store.record(poll(t, counters={1: (1, 0, 10)}, chans=(1,)))
    later = t + DELTA_MAX_GAP + 1
    store.record(poll(later, counters={1: (5, 0, 20)}, chans=(1,), uptime=1000 + 7300))
    assert store._query("SELECT d_corrected FROM ds_sample WHERE ts=?", (later,)) == [(None,)]


def test_32bit_wrap_is_a_delta_not_a_reset(store):
    t = 3_200_000
    old_u = WRAP32 - 1_000
    store.record(poll(t, counters={1: (7, 1, old_u)}, chans=(1,), uptime=90_000))
    ev = store.record(poll(t + POLL, counters={1: (9, 1, 4_000)}, chans=(1,), uptime=90_120))
    assert "counters_reset" not in kinds(ev)
    r = store._query(
        "SELECT d_unerrored, d_corrected, d_uncorrectable FROM ds_sample WHERE ts=?", (t + POLL,)
    )
    assert r == [(5_000, 2, 0)]  # wrapped unerrored + the other two kept
    p = store._query("SELECT d_unerrored, d_corrected FROM poll WHERE ts=?", (t + POLL,))
    assert p == [(5_000, 2)]


def test_counters_down_after_reboot_is_a_reset(store):
    t = 3_300_000
    store.record(poll(t, counters={1: (7, 1, WRAP32 - 1_000)}, chans=(1,), uptime=90_000))
    ev = store.record(poll(t + POLL, counters={1: (0, 0, 4_000)}, chans=(1,), uptime=100))
    assert "counters_reset" in kinds(ev) and "modem_reboot" in kinds(ev)
    r = store._query("SELECT d_unerrored FROM ds_sample WHERE ts=?", (t + POLL,))
    assert r == [(None,)]


def test_counters_down_with_unknown_uptime_is_a_reset(store):
    t = 3_400_000
    store.record(poll(t, counters={1: (7, 1, WRAP32 - 1_000)}, chans=(1,), uptime=None))
    ev = store.record(poll(t + POLL, counters={1: (7, 1, 4_000)}, chans=(1,), uptime=None))
    assert "counters_reset" in kinds(ev)


@pytest.mark.parametrize(
    "new,old,same,want",
    [(10, 5, True, (5, False)), (5, 10, True, (None, True)),
     (100, WRAP32 - 100, True, (200, False)), (100, WRAP32 - 100, False, (None, True)),
     (WRAP32 // 2 + 1, WRAP32 - 100, True, (None, True))],
)  # fmt: skip
def test_counter_delta(new, old, same, want):
    assert counter_delta(new, old, same) == want


def test_events(store):
    t = 4_000_000
    store.record(poll(t, uptime=5000))
    ev = store.record(poll(t + POLL, chans=(1,), uptime=100, internet=False, wan="203.0.113.9"))
    k = kinds(ev)
    for want in (
        "modem_reboot",
        "internet_down",
        "ds_locked_changed",
        "channels_changed",
        "wan_ip_changed",
    ):
        assert want in k
    ev = store.record(poll(t + 2 * POLL, ok=False, reason="timeout"))
    assert kinds(ev) == ["scrape_failing"]
    assert store.record(poll(t + 3 * POLL, ok=False, reason="timeout")) == []
    assert "scrape_recovered" in kinds(
        store.record(poll(t + 4 * POLL, chans=(1,), uptime=300, internet=False, wan="203.0.113.9"))
    )
    store.add_event("app_start", "2.0.0", t)
    assert store.events(5)[0]["kind"] in ("app_start", "scrape_recovered")


def test_state_reloaded_after_restart(tmp_path):
    s = Storage(tmp_path, poll_interval=POLL)
    s.open()
    t = 5_000_000
    s.record(poll(t, counters={1: (1, 0, 10), 2: (1, 0, 10)}))
    s.close()
    s2 = Storage(tmp_path, poll_interval=POLL)
    s2.open()
    s2.record(poll(t + POLL, counters={1: (4, 0, 25), 2: (1, 0, 10)}))
    assert s2._query("SELECT d_corrected FROM ds_sample WHERE ts=? AND channel=1", (t + POLL,)) == [
        (3,)
    ]
    s2.close()


def test_retention_by_age(tmp_path):
    clock = [100 * DAY]
    s = Storage(tmp_path, retention_days=2, poll_interval=POLL, clock=lambda: clock[0])
    s.open()
    for i in range(4):
        s.record(poll(int(clock[0] - i * DAY)))
    s.maintain(force=True)
    left = [r[0] for r in s._query("SELECT ts FROM poll ORDER BY ts")]
    assert left == [int(clock[0] - 2 * DAY), int(clock[0] - DAY), int(clock[0])]  # cutoff inclusive
    assert s._query("SELECT COUNT(*) FROM ds_sample")[0][0] == 6
    s.close()


def test_size_cap_trims_oldest_days(tmp_path, caplog):
    clock = [200 * DAY]
    s = Storage(
        tmp_path, retention_days=3650, db_max_mb=0.2, poll_interval=POLL, clock=lambda: clock[0]
    )
    s.open()
    t = int(clock[0]) - 10 * DAY
    while t < clock[0]:
        s.record(poll(t, chans=tuple(range(1, 20))))
        t += 1800
    big = s._used_bytes()
    assert big > 0.2 * 1024 * 1024 * 0.9
    s.maintain(force=True)
    assert s._used_bytes() < big
    lo, hi = s._query("SELECT MIN(ts), MAX(ts) FROM poll")[0]
    assert lo > clock[0] - 10 * DAY and hi - lo >= DAY  # newest day(s) always kept
    assert "size cap" in caplog.text
    s.close()


def test_history_bucketing_alignment_and_nulls(store):
    t0 = 6_000_000 // POLL * POLL
    store.record(poll(t0, chans=(1, 2)))
    store.record(poll(t0 + POLL, chans=(1,)))
    store.record(poll(t0 + 2 * POLL, chans=(1, 2)))
    h = store.history("ds_snr", t0, t0 + 3 * POLL)
    assert h["step"] == POLL
    assert len(h["t"]) == 3
    for s in h["series"]:
        assert len(s["values"]) == len(h["t"])
    ch2 = next(s for s in h["series"] if s["key"] == "2")
    assert ch2["values"] == [40.0, None, 40.0]
    assert ch2["label"].startswith("Ch 2 (600 MHz)")


def test_history_step_grows_with_range(store):
    h = store.history("ds_snr", 0, 600 * 1000)
    assert h["step"] == 1000


def test_history_rates_are_per_minute(store):
    t0 = 7_000_000 // POLL * POLL
    store.record(poll(t0, chans=(1,), counters={1: (0, 0, 1000)}))
    store.record(poll(t0 + POLL, chans=(1,), counters={1: (120, 6, 1000)}))
    h = store.history("ds_corrected_rate", t0, t0 + 2 * POLL)
    assert h["series"][0]["values"][-1] == pytest.approx(60.0)  # 120 in 120 s = 60/min
    e = store.history("errors_rate", t0, t0 + 2 * POLL)
    assert [s["key"] for s in e["series"]] == ["corrected", "uncorrectable"]


@pytest.mark.parametrize("metric", Storage.METRICS)
def test_every_metric_runs(store, metric):
    t0 = 8_000_000 // POLL * POLL
    store.record(poll(t0))
    store.record(poll(t0 + POLL, counters={1: (1, 1, 1001)}))
    h = store.history(metric, t0 - 10, t0 + 10 * POLL)
    assert h["metric"] == metric and len(h["t"]) >= 1


def test_unknown_metric(store):
    with pytest.raises(ValueError):
        store.history("nope", 0, 10)


def test_polls_history(store):
    t0 = 9_000_000 // POLL * POLL
    store.record(poll(t0))
    store.record(poll(t0 + POLL, ok=False, reason="timeout"))
    p = store.polls(t0, t0 + 2 * POLL)
    assert p["ok"] == [1, 0] and p["reason"] == ["", "timeout"]


def test_window_totals_and_channel_deltas(store):
    import time

    now = int(time.time()) // POLL * POLL
    store.record(poll(now - POLL, counters={1: (0, 0, 100)}))
    store.record(poll(now, counters={1: (10, 2, 300)}))
    w = store.window_totals(now + 1)
    assert w["1h"] == {"corrected": 10, "uncorrectable": 2, "unerrored": 200}
    assert store.channel_deltas(now + 1)[1]["d1h"] == {"corrected": 10, "uncorrectable": 2}


def test_reader_works_while_writer_holds_file(store):
    t0 = 1_100_000
    store.record(poll(t0))
    store._con.execute("BEGIN")
    store._con.execute("INSERT INTO event (ts, kind, detail) VALUES (1, 'x', 'y')")
    errors = []

    def read():
        try:
            assert store.events(5) is not None
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    th = threading.Thread(target=read)
    th.start()
    th.join(5)
    store._con.execute("COMMIT")
    assert not errors and not th.is_alive()


def test_corrupt_file_moved_aside(tmp_path):
    (tmp_path / "modem.db").write_bytes(b"this is not a database" * 100)
    s = Storage(tmp_path, poll_interval=POLL)
    s.open()
    assert list(tmp_path.glob("modem.db.corrupt-*"))
    s.record(poll(1))
    s.close()


def test_newer_schema_moved_aside(tmp_path):
    s = Storage(tmp_path, poll_interval=POLL)
    s.open()
    s._con.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
    s.close()
    s2 = Storage(tmp_path, poll_interval=POLL)
    s2.open()
    assert list(tmp_path.glob("modem.db.corrupt-*"))
    s2.close()


def test_unwritable_dir_is_startup_error(tmp_path):
    f = tmp_path / "afile"
    f.write_text("x")
    with pytest.raises(StorageError):
        Storage(f / "sub").open()


def test_write_failure_is_counted_not_raised(store):
    store._con.execute("DROP TABLE poll")
    assert store.record(poll(10)) == []
    assert store.write_errors >= 1
