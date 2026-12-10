import logging
from types import SimpleNamespace

import pytest
import requests
from conftest import CANARY, make_cfg

from rdkb_modem_exporter.client import (
    LoginRejected,
    ModemClient,
    ModemHTTPError,
    ModemTimeout,
    ModemUnreachable,
    SessionExpired,
)


class Resp(SimpleNamespace):
    def __init__(self, status=200, text="", headers=None):
        super().__init__(
            status_code=status,
            text=text,
            content=text.encode(),
            headers=headers or {},
            encoding="utf-8",
        )


class FakeSession:
    """Scripted: handlers[(method, path)] is a list of Resp | Exception, consumed in order."""

    def __init__(self, script, login_sets_cookie=True):
        self.script = {k: list(v) for k, v in script.items()}
        self.cookies = requests.cookies.RequestsCookieJar()
        self.headers = {}
        self.calls = []
        self.login_sets_cookie = login_sets_cookie

    def request(self, method, url, **kw):
        path = "/" + url.split("/", 3)[3]
        self.calls.append((method, path, kw))
        items = self.script.get((method, path))
        if not items:
            raise AssertionError(f"unscripted {method} {path}")
        item = items.pop(0) if len(items) > 1 else items[0]
        if isinstance(item, Exception):
            raise item
        if method == "POST" and self.login_sets_cookie and item.status_code in (200, 302):
            if not item.headers.get("X-No-Cookie"):
                self.cookies.set("DUKSID", "abc")
        return item

    def close(self):
        pass

    @property
    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]

    @property
    def gets(self):
        return [c for c in self.calls if c[0] == "GET"]


OK_LOGIN = Resp(302, "", {"Location": "at_a_glance.jst"})
STATS = Resp(200, "<html><table><tr><th>SNR</th><td>1</td></tr></table></html>")


def client(script, tmp_path, session_kw=None, **env):
    s = FakeSession(script, **(session_kw or {}))
    return ModemClient(make_cfg(tmp_path, **env), s, sleep=lambda x: None), s


def test_login_by_redirect(tmp_path):
    c, s = client(
        {("POST", "/check.jst"): [OK_LOGIN], ("GET", "/network_setup.jst"): [STATS]}, tmp_path
    )
    html, logged_in = c.fetch_stats_html()
    assert logged_in and "SNR" in html
    assert len(s.posts) == 1 and len(s.gets) == 1
    assert s.posts[0][2]["data"] == {"username": "admin", "password": CANARY, "locale": "false"}
    assert s.posts[0][2]["allow_redirects"] is False
    assert c.login_results["success"] == 1


def test_login_by_cookie_status_200(tmp_path):
    ok200 = Resp(200, "<html>welcome</html>")
    c, _ = client(
        {("POST", "/check.jst"): [ok200], ("GET", "/network_setup.jst"): [STATS]}, tmp_path
    )
    assert c.fetch_stats_html()[1] is True


def test_login_rejected_with_alert_text(tmp_path):
    bad = Resp(200, "<script>alert('Incorrect password. 2 tries left');</script>")
    c, s = client(
        {("POST", "/check.jst"): [bad]}, tmp_path, session_kw={"login_sets_cookie": False}
    )
    with pytest.raises(LoginRejected) as ei:
        c.fetch_stats_html()
    assert "Incorrect password" in ei.value.detail and ei.value.reason == "login_rejected"
    assert ei.value.logged_in is True
    assert c.login_results["rejected"] == 1 and not s.gets


def test_login_redirect_to_index_is_rejected(tmp_path):
    bad = Resp(302, "", {"Location": "index.jst?error=1", "X-No-Cookie": "1"})
    c, _ = client({("POST", "/check.jst"): [bad]}, tmp_path)
    with pytest.raises(LoginRejected) as ei:
        c.fetch_stats_html()
    assert "status 302" in ei.value.detail


def test_login_5xx_is_http_error(tmp_path):
    c, _ = client({("POST", "/check.jst"): [Resp(503)]}, tmp_path)
    with pytest.raises(ModemHTTPError):
        c.fetch_stats_html()
    assert c.login_results["error"] == 1


def test_session_reuse_no_second_login(tmp_path):
    c, s = client(
        {("POST", "/check.jst"): [OK_LOGIN], ("GET", "/network_setup.jst"): [STATS]}, tmp_path
    )
    c.fetch_stats_html()
    html, logged_in = c.fetch_stats_html()
    assert not logged_in and len(s.posts) == 1 and len(s.gets) == 2


def test_expired_session_one_relogin(tmp_path, login_html):
    c, s = client(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [STATS, Resp(200, login_html), STATS],
        },
        tmp_path,
        MODEM_LOGIN_MIN_INTERVAL="0",
    )
    c.fetch_stats_html()
    html, logged_in = c.fetch_stats_html()
    assert logged_in and "SNR" in html
    assert len(s.posts) == 2 and len(s.gets) == 3


def test_expired_by_redirect(tmp_path):
    c, s = client(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [STATS, Resp(302, "", {"Location": "index.jst"}), STATS],
        },
        tmp_path,
        MODEM_LOGIN_MIN_INTERVAL="0",
    )
    c.fetch_stats_html()
    assert c.fetch_stats_html()[1] is True


def test_login_ok_but_still_login_page(tmp_path, login_html):
    c, s = client(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [Resp(200, login_html)],
        },
        tmp_path,
    )
    with pytest.raises(LoginRejected):
        c.fetch_stats_html()
    assert len(s.posts) == 1 and len(s.gets) == 1  # no login loop


def test_relogin_still_login_page_stops(tmp_path, login_html):
    c, s = client(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [STATS, Resp(200, login_html)],
        },
        tmp_path,
        MODEM_LOGIN_MIN_INTERVAL="0",
    )
    c.fetch_stats_html()
    with pytest.raises(LoginRejected):
        c.fetch_stats_html()
    assert len(s.posts) == 2 and len(s.gets) == 3  # at most 1 POST and 2 GETs per call


def test_stats_http_error(tmp_path):
    c, _ = client(
        {("POST", "/check.jst"): [OK_LOGIN], ("GET", "/network_setup.jst"): [Resp(500)]}, tmp_path
    )
    with pytest.raises(ModemHTTPError):
        c.fetch_stats_html()


@pytest.mark.parametrize(
    "exc,expected",
    [
        (requests.exceptions.ReadTimeout("secret " + CANARY), ModemTimeout),
        (requests.exceptions.ConnectTimeout("x"), ModemUnreachable),
        (requests.exceptions.ConnectionError("refused " + CANARY), ModemUnreachable),
        (requests.exceptions.RequestException("odd"), ModemUnreachable),
    ],
)
def test_exceptions_mapped_and_clean(tmp_path, exc, expected):
    c, _ = client({("POST", "/check.jst"): [exc]}, tmp_path)
    with pytest.raises(expected) as ei:
        c.fetch_stats_html()
    assert CANARY not in str(ei.value) and CANARY not in ei.value.detail
    assert "/check.jst" in ei.value.detail


def test_per_poll_logs_out(tmp_path):
    c, s = client(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [STATS],
            ("GET", "/logout.jst"): [Resp(302, "", {"Location": "index.jst"})],
        },
        tmp_path,
        MODEM_SESSION_MODE="per_poll",
    )
    c.fetch_stats_html()
    assert [p for _, p, _ in s.calls] == ["/check.jst", "/network_setup.jst", "/logout.jst"]
    assert not c.has_session()


def test_per_poll_logout_even_on_failure(tmp_path):
    c, s = client(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [Resp(500)],
            ("GET", "/logout.jst"): [Resp(200)],
        },
        tmp_path,
        MODEM_SESSION_MODE="per_poll",
    )
    with pytest.raises(ModemHTTPError):
        c.fetch_stats_html()
    assert s.calls[-1][1] == "/logout.jst"


def test_logout_errors_swallowed(tmp_path):
    c, _ = client({("GET", "/logout.jst"): [requests.exceptions.ConnectionError("x")]}, tmp_path)
    c.logout()


def test_password_never_logged(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    bad = Resp(200, "<script>alert('nope');</script>")
    c, _ = client(
        {("POST", "/check.jst"): [bad]}, tmp_path, session_kw={"login_sets_cookie": False}
    )
    with pytest.raises(LoginRejected):
        c.fetch_stats_html()
    assert CANARY not in caplog.text


def test_https_verify_off_by_default(tmp_path):
    c, _ = client({}, tmp_path, MODEM_URL="https://10.0.0.1")
    assert c.verify is False
    c2, _ = client({}, tmp_path, MODEM_URL="https://10.0.0.1", MODEM_TLS_VERIFY="true")
    assert c2.verify is True


def test_gap_between_requests_and_observer(tmp_path):
    sleeps, seen = [], []
    cfg = make_cfg(tmp_path, MODEM_REQUEST_GAP="2")
    s = FakeSession({("POST", "/check.jst"): [OK_LOGIN], ("GET", "/network_setup.jst"): [STATS]})
    c = ModemClient(cfg, s, sleep=sleeps.append, observer=lambda p, d, t: seen.append((p, t)))
    c.fetch_stats_html()
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 2  # one gap, between login and the GET
    assert seen == [("login", False), ("stats", False)]


def test_observer_marks_timeouts(tmp_path):
    seen = []
    cfg = make_cfg(tmp_path)
    s = FakeSession(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [requests.exceptions.ReadTimeout()],
        }
    )
    c = ModemClient(cfg, s, sleep=lambda x: None, observer=lambda p, d, t: seen.append((p, t)))
    with pytest.raises(ModemTimeout):
        c.fetch_stats_html()
    assert seen[-1] == ("stats", True)


def test_login_wait_rate_limit(tmp_path):
    now = [1000.0]
    cfg = make_cfg(tmp_path, MODEM_LOGIN_MIN_INTERVAL="300")
    s = FakeSession({("POST", "/check.jst"): [OK_LOGIN], ("GET", "/network_setup.jst"): [STATS]})
    c = ModemClient(cfg, s, sleep=lambda x: None, clock=lambda: now[0])
    assert c.login_wait() == 0
    c.fetch_stats_html()
    now[0] += 100
    assert 199 < c.login_wait() <= 200
    now[0] += 250
    assert c.login_wait() == 0


def test_keepalive_get_and_expiry(tmp_path, login_html):
    now = [1000.0]
    cfg = make_cfg(tmp_path)
    seen = []
    s = FakeSession(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [STATS],
            ("GET", "/at_a_glance.jst"): [Resp(200, "<html>ok</html>"), Resp(200, login_html)],
        }
    )
    c = ModemClient(
        cfg, s, sleep=lambda x: None, clock=lambda: now[0], observer=lambda p, d, t: seen.append(p)
    )
    c.fetch_stats_html()
    now[0] += 400
    assert c.idle_for() == 400
    c.keepalive()
    assert c.has_session() and "keepalive" in seen
    c.keepalive()  # the modem now answers with the login page: session dropped, login allowed at once
    assert not c.has_session() and c.login_wait() == 0


def test_expired_session_within_login_interval_waits(tmp_path, login_html):
    now = [1000.0]
    cfg = make_cfg(tmp_path, MODEM_LOGIN_MIN_INTERVAL="300")
    s = FakeSession(
        {
            ("POST", "/check.jst"): [OK_LOGIN],
            ("GET", "/network_setup.jst"): [STATS, Resp(200, login_html), STATS],
        }
    )
    c = ModemClient(cfg, s, sleep=lambda x: None, clock=lambda: now[0])
    c.fetch_stats_html()
    now[0] += 120  # the owner logged in to the admin UI and kicked our session out
    with pytest.raises(SessionExpired) as ei:
        c.fetch_stats_html()
    assert ei.value.reason == "session_expired" and ei.value.logged_in is False
    assert len(s.posts) == 1 and not c.has_session()  # no second login inside the interval
    assert 179 < c.login_wait() <= 180


def test_login_200_with_cookie_and_alert_is_rejected(tmp_path):
    bad = Resp(200, "<html><script>alert('Incorrect password');</script></html>")
    c, s = client({("POST", "/check.jst"): [bad]}, tmp_path)  # the modem also sets a cookie
    with pytest.raises(LoginRejected) as ei:
        c.fetch_stats_html()
    assert ei.value.detail == "Incorrect password" and not s.gets


def test_login_200_logged_in_page_with_alert_code_is_accepted(tmp_path):
    ok = Resp(200, "<html><a href='logout.jst'>Logout</a><script>alert('x')</script></html>")
    c, _ = client({("POST", "/check.jst"): [ok], ("GET", "/network_setup.jst"): [STATS]}, tmp_path)
    assert c.fetch_stats_html()[1] is True
