"""Optional HTTP Basic auth for the web UI, the API and (optionally) /metrics.

Credentials come from the environment (WEB_USERNAME + WEB_PASSWORD). The check compares SHA-256
digests with ``hmac.compare_digest`` and always evaluates both fields, so timing says nothing
about which one was wrong. The first failed attempts from an address are slowed down (a short
sleep); after MAX_SLOW_FAILS in a row the address is locked for LOCK_SECONDS and answered with
429 + Retry-After at once, without checking credentials. At most MAX_SLEEPERS requests sleep at
the same time (more get 429), so a parallel attacker cannot pin the server threads. IPv6
clients are tracked by their /64. Nothing here ever logs or returns a password.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import logging
import threading
import time

log = logging.getLogger(__name__)

REALM = "rdkb-modem-exporter"
OPEN_PATHS = frozenset({"/healthz", "/readyz"})  # probes never carry credentials
MAX_DELAY = 3.0  # seconds; first failure waits 0.5 s, then doubles
RESET_AFTER = 600  # a quiet client starts over after this many seconds
MAX_TRACKED = 1024
MAX_SLOW_FAILS = 5  # failures that are only slowed down; the next one locks the address
LOCK_SECONDS = 60  # a locked address is answered 429 until this long after its last failure
MAX_SLEEPERS = 16  # requests allowed to sleep at once (more get 429 at once)


def client_key(addr: str) -> str:
    """The tracking key of a client: the address, or the /64 of an IPv6 address."""
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return addr
    if ip.version == 6:
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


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
        self._sleepers = 0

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

    def locked_for(self, client: str) -> int:
        """Seconds left of the lock on ``client`` (0 = not locked). Checked BEFORE the
        credentials: a correct password does not unlock a locked address early."""
        client = client_key(client)
        now = self.clock()
        with self._lock:
            n, last = self._fails.get(client, (0, now))
            if n >= MAX_SLOW_FAILS:
                left = last + LOCK_SECONDS - now
                if left > 0:
                    return max(1, int(left + 0.999))
                self._fails.pop(client, None)  # lock over: start again
        return 0

    def failure_delay(self, client: str) -> float:
        """Record one failed attempt from ``client``; returns the seconds to wait."""
        client = client_key(client)
        now = self.clock()
        with self._lock:
            while len(self._fails) >= MAX_TRACKED and client not in self._fails:
                oldest = min(self._fails, key=lambda c: self._fails[c][1])  # evict the oldest
                del self._fails[oldest]
            n, last = self._fails.get(client, (0, now))
            n = 1 if now - last > RESET_AFTER else n + 1
            self._fails[client] = (n, now)
        if n == 1 or (n & (n - 1)) == 0:  # 1, 2, 4, 8 ...: no log flood from a scanner
            log.warning("web login failed from %s (%d in a row)", client, n)
        return min(MAX_DELAY, 0.25 * 2**n)

    def success(self, client: str) -> None:
        with self._lock:
            self._fails.pop(client_key(client), None)

    def begin_sleep(self) -> bool:
        """Reserve one of the MAX_SLEEPERS sleeping slots; False = answer 429 instead."""
        with self._lock:
            if self._sleepers >= MAX_SLEEPERS:
                return False
            self._sleepers += 1
            return True

    def end_sleep(self) -> None:
        with self._lock:
            self._sleepers = max(0, self._sleepers - 1)
