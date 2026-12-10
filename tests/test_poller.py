import logging
import random
import threading

import pytest
from conftest import make_cfg

from rdkb_modem_exporter.client import (
    LoginRejected,
    ModemHTTPError,
    ModemTimeout,
    ModemUnreachable,
    SessionExpired,
)
from rdkb_modem_exporter.poller import Poller, backoff_seconds
from rdkb_modem_exporter.state import State
from rdkb_modem_exporter.storage import Storage


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def wait(self, timeout):
        self.t += timeout
        return False


class FakeClient:
    """outcomes: list of html str | Exception, consumed in order (last repeats)."""

    def __init__(self, outcomes, clock=None, take=0.0, html=None):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.session = True
        self.dropped = 0
        self.login_results = {"success": 0, "rejected": 0, "error": 0}
        self.clock = clock
        self.take = take
        self.wait_for_login = 0.0

    def fetch_stats_html(self):
        self.calls += 1
        if self.clock:
            self.clock.t += self.take
        o = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(o, Exception):
            raise o
        self.session = True
        return o, False

    def has_session(self):
        return self.session

    def drop_session(self):
        self.session = False
        self.dropped += 1

    def login_wait(self):
        return self.wait_for_login

    def logout(self, timeout=5):
        pass


def make(stats_html, outcomes=None, tmp_path=None, storage=False, mqtt=None, take=0.0, **env):
    clock = Clock()
    cfg = make_cfg(tmp_path, POLL_INTERVAL=env.pop("POLL_INTERVAL", 120), **env)
    client = FakeClient(outcomes if outcomes is not None else [stats_html], clock, take)
    state = State(clock)
    st = None
    if storage:
        st = Storage(tmp_path, poll_interval=cfg.poll_interval, clock=clock)
        st.open()
    p = Poller(cfg, client, state, st, mqtt, clock, wait=clock.wait, rng=random.Random(1))
    return p, client, state, clock, st


def test_success_path_updates_everything(stats_html, tmp_path):
    published = []

    class M:
        connected = True
        publish_errors = 0

        def publish(self, result):
            published.append(result)

    p, client, state, clock, st = make(stats_html, tmp_path=tmp_path, storage=True, mqtt=M())
    r = p.poll_once()
    assert r.ok and len(r.snapshot.downstream) == 33
    v = state.view()
    assert v.up and v.snapshot is r.snapshot and v.scrapes["success"] == 1
    assert published == [r]
    assert st._query("SELECT COUNT(*) FROM poll")[0][0] == 1
    assert st._query("SELECT COUNT(*) FROM ds_sample")[0][0] == 33
    assert p.next_poll == pytest.approx(1_000_000 + 120)


@pytest.mark.parametrize(
    "exc,reason",
    [
        (ModemTimeout("t"), "timeout"),
        (ModemUnreachable("u"), "unreachable"),
        (ModemHTTPError("h"), "http_error"),
    ],
)
def test_modem_errors_become_failed_scrapes(stats_html, exc, reason):
    p, client, state, *_ = make(stats_html, [exc])
    r = p.poll_once()
    assert not r.ok and r.reason == reason
    v = state.view()
    assert not v.up and v.scrape_errors[reason] == 1 and v.consecutive_failures == 1


def test_parse_errors(stats_html):
    p, *_ = make(stats_html, ["<html>nothing</html>"])
    assert p.poll_once().reason == "unexpected_page"
    p2, *_ = make(stats_html, [""])
    assert p2.poll_once().reason == "parse_error"
    # a parse failure does not back off or drop the session
    assert p.client.dropped == 0 and p.unhealthy == 0


def test_internal_error_survives(stats_html, caplog):
    p, *_ = make(stats_html, [RuntimeError("boom")])
    assert p.poll_once().reason == "internal"
    assert "internal error" in caplog.text


def test_previous_snapshot_kept_on_failure(stats_html):
    p, client, state, *_ = make(stats_html, [stats_html, ModemTimeout("t")])
    p.poll_once()
    snap = state.view().snapshot
    p.poll_once()
    assert state.view().snapshot is snap and not state.view().up


def test_login_backoff_sequence():
    assert [backoff_seconds(n) for n in range(1, 7)] == [300, 600, 1200, 2400, 3600, 3600]


def test_rejected_login_backs_off_and_makes_no_requests(stats_html):
    p, client, state, clock, _ = make(stats_html, [LoginRejected("nope")])
    waits = []
    for n in range(1, 6):
        client.calls = 0
        p.next_poll = clock.t  # due now
        p.step()
        assert client.calls == 1
        assert p.backoff_until == pytest.approx(clock.t + backoff_seconds(n), abs=0.01)
        waits.append(round(p.backoff_until - clock.t))
        calls_at_start = client.calls
        while clock.t < p.backoff_until - 1:  # sleep through the backoff
            p.step()
        assert client.calls == calls_at_start  # NO client call while backing off
        clock.t = p.backoff_until + 0.001
    assert waits == [300, 600, 1200, 2400, 3600]
    assert state.view().last_reason == "login_rejected"


def test_success_resets_rejections(stats_html):
    p, client, *_ = make(stats_html, [LoginRejected("x"), stats_html])
    p.poll_once()
    assert p.rejections == 1
    p.backoff_until = None
    p.poll_once()
    assert p.rejections == 0


def test_heartbeat_advances_while_backing_off(stats_html):
    p, client, state, clock, _ = make(stats_html, [LoginRejected("x")])
    p.poll_once()
    hb = state.view().heartbeat
    p.step()
    assert state.view().heartbeat > hb or clock.t > hb
    hb1 = state.view().heartbeat
    p.step()
    assert state.view().heartbeat > hb1
    assert state.view().backoff_until == p.backoff_until


def test_session_dropped_only_when_unreachable(stats_html):
    p, client, *_ = make(stats_html, [ModemTimeout("t")])
    p.poll_once()
    assert client.has_session()  # a slow modem still knows us
    p2, client2, *_ = make(stats_html, [ModemUnreachable("u")])
    p2.poll_once()
    assert not client2.has_session()


def test_failure_backoff_schedule_and_reset(stats_html):
    p, client, state, clock, _ = make(stats_html, [ModemTimeout("t")] * 3 + [stats_html])
    delays = []
    for _ in range(3):
        t0 = clock.t
        p.poll_once()
        delays.append(p.next_poll - t0)
    assert delays == [240, 480, 900]  # 2x, 4x, then the circuit opens at the cap (threshold 3)
    assert p.circuit_open and state.view().circuit_open
    assert state.view().backoff_seconds == 900
    t0 = clock.t
    p.poll_once()
    assert p.next_poll - t0 == 120 and not p.circuit_open and p.unhealthy == 0
    assert state.view().backoff_seconds == 0 and not state.view().circuit_open


def test_exponential_before_circuit_with_high_threshold(stats_html):
    p, client, state, clock, _ = make(
        stats_html, [ModemTimeout("t")], MODEM_BREAKER_THRESHOLD=20, MODEM_BACKOFF_MAX=900
    )
    delays = []
    for _ in range(5):
        t0 = clock.t
        p.poll_once()
        delays.append(p.next_poll - t0)
    assert delays == [240, 480, 900, 900, 900]  # capped at MODEM_BACKOFF_MAX


def test_circuit_logged_once(stats_html, caplog):
    caplog.set_level(logging.INFO)
    p, *_ = make(stats_html, [ModemTimeout("t")])
    for _ in range(6):
        p.poll_once()
    assert caplog.text.count("looks overloaded") == 1


def test_clamped_interval_is_what_the_poller_uses(stats_html):
    p, client, state, clock, _ = make(stats_html, POLL_INTERVAL=10)
    t0 = clock.t
    p.poll_once()
    assert p.next_poll - t0 == 60


def test_jitter_bounds(stats_html):
    p, client, state, clock, _ = make(stats_html, [stats_html], POLL_JITTER=10)
    seen = []
    for _ in range(300):
        t0 = clock.t
        p.poll_once()
        seen.append(p.next_poll - t0)
    assert min(seen) >= 120 * 0.9 - 1e-9 and max(seen) <= 120 * 1.1 + 1e-9
    assert max(seen) - min(seen) > 5  # it does vary


def test_overrun_never_back_to_back(stats_html):
    p, client, state, clock, _ = make(stats_html, take=200.0)  # poll takes 200 s > 120 s
    p.poll_once()
    assert p.next_poll == pytest.approx(clock.t + 5)
    assert p.next_poll > clock.t


def test_storage_and_mqtt_exceptions_do_not_stop(stats_html, tmp_path):
    class Boom:
        connected = False
        publish_errors = 0

        def publish(self, r):
            raise RuntimeError("mqtt down")

    p, client, state, clock, st = make(stats_html, tmp_path=tmp_path, storage=True, mqtt=Boom())
    st.record = lambda r: (_ for _ in ()).throw(RuntimeError("disk"))
    assert p.poll_once().ok
    assert p.poll_once().ok


def test_no_concurrent_polls(stats_html):
    gate = threading.Event()
    inflight = []

    class Slow(FakeClient):
        def fetch_stats_html(self):
            inflight.append(1)
            assert len(inflight) == 1
            gate.wait(5)
            inflight.pop()
            return stats_html, False

    p, _, state, clock, _ = make(stats_html)
    p.client = Slow([stats_html])
    results = []
    t = threading.Thread(target=lambda: results.append(p.poll_once()))
    t.start()
    while not inflight:
        pass
    assert p.poll_once() is None  # a second poll is refused while one runs
    gate.set()
    t.join(5)
    assert results[0].ok


def test_login_throttle_defers_poll(stats_html):
    p, client, state, clock, _ = make(stats_html)
    client.session = False
    client.wait_for_login = 200.0
    p.next_poll = clock.t
    p.step()
    assert client.calls == 0 and p.next_poll == pytest.approx(clock.t - 5 + 200, abs=5.1)
    client.wait_for_login = 0
    clock.t = p.next_poll + 1
    p.step()
    assert client.calls == 1


def test_run_survives_an_exception_outside_the_poll(stats_html, caplog):
    p, client, state, clock, _ = make(stats_html)
    orig = p.step
    n = []

    def step():
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("boom in set_schedule")
        orig()
        if len(n) > 3:
            p.stop.set()

    p.step = step
    with caplog.at_level(logging.ERROR):
        p.run()
    assert len(n) == 4 and client.calls >= 1  # the thread kept going
    assert "poller error" in caplog.text


def test_session_expired_waits_for_the_login_interval(stats_html):
    p, client, state, clock, _ = make(stats_html, [SessionExpired("x"), stats_html])
    r = p.poll_once()
    assert not r.ok and r.reason == "session_expired"
    client.session = False
    client.wait_for_login = 200
    clock.t = p.next_poll + 1
    p.step()
    assert client.calls == 1  # deferred until a login is allowed again


def test_run_exits_on_stop_and_marks_dead(stats_html):
    p, client, state, clock, _ = make(stats_html)
    orig = p.step
    n = []

    def step():
        orig()
        n.append(1)
        if len(n) > 3:
            p.stop.set()

    p.step = step
    p.run()
    assert not state.view().poller_alive and client.calls >= 1


def test_keepalive_only_between_polls_when_idle(stats_html):
    p, client, state, clock, _ = make(
        stats_html, MODEM_KEEPALIVE="true", MODEM_KEEPALIVE_INTERVAL="300"
    )
    calls = []
    client.idle_for = lambda: idle[0]
    client.keepalive = lambda: calls.append(clock.t)
    idle = [100.0]
    p.next_poll = clock.t + 3000
    p.step()
    assert calls == []  # not idle long enough
    idle[0] = 400.0
    p.step()
    assert len(calls) == 1
    p.next_poll = clock.t + 10
    p.step()
    assert len(calls) == 1  # too close to the next poll


def test_keepalive_off_by_default(stats_html):
    p, client, state, clock, _ = make(stats_html)
    client.idle_for = lambda: 10_000.0
    client.keepalive = lambda: (_ for _ in ()).throw(AssertionError("must not run"))
    p.next_poll = clock.t + 3000
    p.step()
