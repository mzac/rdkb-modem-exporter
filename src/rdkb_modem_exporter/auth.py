"""Optional HTTP Basic auth for the web UI, the API and (optionally) /metrics.

Credentials come from the environment (WEB_USERNAME + WEB_PASSWORD). The check compares SHA-256
digests with ``hmac.compare_digest`` and always evaluates both fields, so timing says nothing
about which one was wrong. Failed attempts are slowed down per client address; nothing here
ever logs or returns a password.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import threading
import time

log = logging.getLogger(__name__)

REALM = "rdkb-modem-exporter"
OPEN_PATHS = frozenset({"/healthz", "/readyz"})  # probes never carry credentials
MAX_DELAY = 3.0  # seconds; first failure waits 0.5 s, then doubles
RESET_AFTER = 600  # a quiet client starts over after this many seconds
MAX_TRACKED = 1024


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


class Authenticator:
    def __init__(
        self, username: str, password: str, protect_metrics: bool = False, clock=time.time
    ):
        self._user = _digest(username)
        self._pw = _digest(password)
        self.protect_metrics = protect_metrics
        self.clock = clock
        self._lock = threading.Lock()
        self._fails: dict[str, tuple[int, float]] = {}

    def required(self, path: str) -> bool:
        if path in OPEN_PATHS:
            return False
        if path == "/metrics":
            return self.protect_metrics
        return True

    @staticmethod
    def parse(header: str | None) -> tuple[str, str] | None:
        """The (user, password) of a ``Basic`` Authorization header, or None."""
        if not header:
            return None
        scheme, _, rest = header.partition(" ")
        if scheme.lower() != "basic" or len(rest) > 4096:
            return None
        try:
            raw = base64.b64decode(rest.strip(), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return None
        user, sep, pw = raw.partition(":")
        return (user, pw) if sep else None

    def check(self, user: str, password: str) -> bool:
        ok_user = hmac.compare_digest(_digest(user), self._user)
        ok_pw = hmac.compare_digest(_digest(password), self._pw)
        return ok_user and ok_pw

    def failure_delay(self, client: str) -> float:
        """Record one failed attempt from ``client``; returns the seconds to wait."""
        now = self.clock()
        with self._lock:
            if len(self._fails) >= MAX_TRACKED:
                self._fails = {c: v for c, v in self._fails.items() if now - v[1] < RESET_AFTER}
                if len(self._fails) >= MAX_TRACKED:
                    self._fails.clear()
            n, last = self._fails.get(client, (0, now))
            n = 1 if now - last > RESET_AFTER else n + 1
            self._fails[client] = (n, now)
        if n == 1 or (n & (n - 1)) == 0:  # 1, 2, 4, 8 ...: no log flood from a scanner
            log.warning("web login failed from %s (%d in a row)", client, n)
        return min(MAX_DELAY, 0.25 * 2**n)

    def success(self, client: str) -> None:
        with self._lock:
            self._fails.pop(client, None)
