"""HTTP client for the modem: login, fetch the stats page, logout.

Exactly one thread talks to the modem (the poller). One call to :meth:`fetch_stats_html` makes
at most one login POST and two GETs. Nothing here logs payloads, passwords or cookies.
"""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import urlsplit

import requests

from rdkb_modem_exporter.config import Config
from rdkb_modem_exporter.parser import is_login_page

log = logging.getLogger(__name__)

# Unchanged from 1.x on purpose (known to work; whether the firmware cares is unknown).
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
_ALERT = re.compile(r"""alert\(\s*(["'])(.*?)\1\s*\)""", re.S)


class ModemError(Exception):
    reason = "internal"
    logged_in = False  # a login POST was made during the failed call

    def __init__(self, detail: str = ""):
        super().__init__(detail)
        self.detail = detail


class ModemUnreachable(ModemError):
    reason = "unreachable"


class ModemTimeout(ModemError):
    reason = "timeout"


class ModemHTTPError(ModemError):
    reason = "http_error"


class AccessDenied(ModemError):
    reason = "access_denied"


class LoginRejected(ModemError):
    reason = "login_rejected"


class SessionExpired(ModemError):
    """The modem dropped our session and a new login would break MODEM_LOGIN_MIN_INTERVAL."""

    reason = "session_expired"


def _safe_exc(e: Exception, url: str) -> str:
    """Exception text we may log: type + URL path only (never a body, header or cookie)."""
    return f"{type(e).__name__} {urlsplit(url).path}"


class ModemClient:
    def __init__(
        self,
        cfg: Config,
        session: requests.Session | None = None,
        sleep=time.sleep,
        clock=time.time,
        observer=None,
    ):
        self.cfg = cfg
        self._sleep = sleep
        self._clock = clock
        self._mono = time.monotonic
        # observer(page, seconds, timed_out): request timing, for the metrics
        self.observer = observer
        self.last_login_attempt: float | None = None
        self._last_request_end: float | None = None
        self.login_results = {"success": 0, "rejected": 0, "error": 0}
        self.base = cfg.modem_url
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": ACCEPT})
        self.verify = cfg.modem_tls_verify if self.base.startswith("https") else True
        self._timeout = (cfg.connect_timeout, cfg.modem_timeout)
        if self.base.startswith("https") and not cfg.modem_tls_verify:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    # -- session helpers ---------------------------------------------------------------
    def has_session(self) -> bool:
        return len(self.session.cookies) > 0

    def drop_session(self) -> None:
        self.session.cookies.clear()

    def login_wait(self) -> float:
        """Seconds until a login may be made without an expired session being detected."""
        if self.last_login_attempt is None:
            return 0.0
        return max(0.0, self.last_login_attempt + self.cfg.login_min_interval - self._clock())

    def _gap(self) -> None:
        """Strictly sequential requests with a pause between them (the modem is slow)."""
        if self._last_request_end is not None and self.cfg.request_gap > 0:
            wait = self._last_request_end + self.cfg.request_gap - self._mono()
            if wait > 0:
                self._sleep(wait)

    def _request(self, method: str, path: str, page: str, timeout=None, **kw):
        url = self.base + path
        self._gap()
        t0 = self._mono()
        timed_out = False
        try:
            return self.session.request(
                method,
                url,
                timeout=timeout or self._timeout,
                allow_redirects=False,
                verify=self.verify,
                **kw,
            )
        except requests.exceptions.ReadTimeout as e:
            timed_out = True
            raise ModemTimeout(_safe_exc(e, url)) from None
        except requests.exceptions.ConnectTimeout as e:
            timed_out = True
            raise ModemUnreachable(_safe_exc(e, url)) from None
        except requests.exceptions.RequestException as e:
            raise ModemUnreachable(_safe_exc(e, url)) from None
        finally:
            self._last_request_end = self._mono()
            if self.observer is not None:
                try:
                    self.observer(page, self._last_request_end - t0, timed_out)
                except Exception:  # noqa: BLE001
                    log.debug("request observer failed", exc_info=True)

    # -- login / logout ----------------------------------------------------------------
    def _login(self) -> None:
        try:
            self._do_login()
        except LoginRejected:
            self.login_results["rejected"] += 1
            raise
        except ModemError:
            self.login_results["error"] += 1
            raise
        self.login_results["success"] += 1

    def _do_login(self) -> None:
        self.drop_session()
        payload = {
            "username": self.cfg.modem_username.lower(),
            "password": self.cfg.modem_password,
            "locale": "false",
        }
        self.last_login_attempt = self._clock()
        resp = self._request("POST", "/check.jst", "login", data=payload)
        status = resp.status_code
        if status >= 500:
            raise ModemHTTPError(f"login answered status {status}")
        text = resp.text or "" if status == 200 else ""
        m = _ALERT.search(text)
        if m and "logout" not in text.lower():
            # the modem's own message ("Incorrect password"), even if it also set a cookie
            detail = re.sub(r"\s+", " ", m.group(2)).strip()[:200] or f"status {status}"
            raise LoginRejected(detail)
        location = (resp.headers.get("Location") or "").lower()
        if (
            status in (302, 303)
            and location
            and "index" not in location
            and "login" not in location
        ):
            return
        redirect_to_login = status in (302, 303) and ("index" in location or "login" in location)
        if (
            status in (200, 302)
            and not redirect_to_login
            and self.has_session()
            and not is_login_page(resp.text or "")
        ):
            return
        raise LoginRejected(f"status {status}")

    def logout(self, timeout: float = 5) -> None:
        """Best effort: errors are swallowed."""
        try:
            self._request(
                "GET",
                "/logout.jst",
                "logout",
                timeout=(min(timeout, self.cfg.connect_timeout), timeout),
            )
        except ModemError as e:
            log.debug("logout failed: %s", e.detail)
        finally:
            self.drop_session()

    # -- the one page we read ----------------------------------------------------------
    def _get_stats(self):
        return self._request("GET", "/network_setup.jst", "stats")

    @staticmethod
    def _expired(resp) -> bool:
        return 300 <= resp.status_code < 400 or (
            resp.status_code == 200 and is_login_page(resp.text or "")
        )

    def fetch_stats_html(self) -> tuple[str, bool]:
        per_poll = self.cfg.session_mode == "per_poll"
        logged_in = False
        try:
            if per_poll or not self.has_session():
                logged_in = True
                self._login()
            resp = self._get_stats()
            if self._expired(resp):
                if logged_in:
                    raise LoginRejected("login accepted but stats page still shows login")
                if self.login_wait() > 0:
                    # never log in more often than MODEM_LOGIN_MIN_INTERVAL: the poller waits
                    self.drop_session()
                    raise SessionExpired("the modem ended the session; next login delayed")
                logged_in = True
                self._login()
                resp = self._get_stats()
                if self._expired(resp):
                    raise LoginRejected("login accepted but stats page still shows login")
            if resp.status_code != 200:
                raise ModemHTTPError(f"stats page answered status {resp.status_code}")
            if not resp.encoding:
                resp.encoding = "utf-8"
            try:
                text = resp.content.decode(resp.encoding, errors="replace")
            except (LookupError, AttributeError):
                text = resp.text
            return text, logged_in
        except ModemError as e:
            e.logged_in = logged_in
            raise
        finally:
            if per_poll:
                self.logout()

    def fetch_page(self, path: str, page: str, timeout: float = 10.0) -> str:
        """GET one registered extended page. Never logs in: no session or an expired one is
        ``SessionExpired`` (the stats poll owns the session)."""
        from rdkb_modem_exporter import pages as _pages

        if path not in {p.path for p in _pages.PAGES}:
            raise ValueError(f"page {path!r} is not in the registry")
        if not self.has_session():
            raise SessionExpired("no session for an extended page")
        resp = self._request("GET", path, page, timeout=timeout)
        if self._expired(resp):
            raise SessionExpired("extended page answered with the login page")
        if resp.status_code in (401, 403, 404):
            raise AccessDenied(f"status {resp.status_code}")
        if resp.status_code != 200:
            raise ModemHTTPError(f"extended page answered status {resp.status_code}")
        if not resp.encoding:
            resp.encoding = "utf-8"
        return resp.content.decode(resp.encoding, errors="replace")

    def close(self) -> None:
        self.session.close()
