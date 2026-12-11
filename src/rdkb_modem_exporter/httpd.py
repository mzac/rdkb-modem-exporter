"""Tiny read-only HTTP server (stdlib): UI, JSON API, /metrics, probes. Nothing here can reach
the modem client: handlers only read State, Storage and the metrics registry."""

from __future__ import annotations

import gzip
import ipaddress
import json
import logging
import mimetypes
import re
import sqlite3
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlsplit

from rdkb_modem_exporter import __version__, api, diagnosis, metrics, network
from rdkb_modem_exporter import thresholds as th
from rdkb_modem_exporter.auth import REALM, Authenticator
from rdkb_modem_exporter.config import Config
from rdkb_modem_exporter.state import State

log = logging.getLogger(__name__)

HEARTBEAT_MIN_AGE = 120


def heartbeat_max_age(cfg: Config) -> float:
    """The poller beats between polls and after every modem request, so the longest silence
    is one request (connect + read timeout) plus the gap before it."""
    return max(HEARTBEAT_MIN_AGE, cfg.connect_timeout + cfg.modem_timeout + cfg.request_gap + 60)


_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".md": "text/plain; charset=utf-8",
}
_COMPRESSIBLE = ("text/", "application/json", "image/svg")


def load_static() -> dict[str, tuple[bytes, str, int]]:
    """name -> (bytes, content type, max-age). Built once at start: URLs never become paths."""
    out: dict[str, tuple[bytes, str, int]] = {}
    root = resources.files("rdkb_modem_exporter") / "static"
    for entry in root.iterdir():
        if entry.is_file():
            out[f"/static/{entry.name}"] = (entry.read_bytes(), _ctype(entry.name), 3600)
    vendor = root / "vendor"
    if vendor.is_dir():
        for entry in vendor.iterdir():
            if entry.is_file() and not entry.name.upper().startswith(("LICENSE", "README")):
                out[f"/static/vendor/{entry.name}"] = (
                    entry.read_bytes(),
                    _ctype(entry.name),
                    604800,
                )
    if "/static/index.html" in out:
        # ?v=<version> on every asset: a browser never runs a cached app.js against a newer API
        page = re.sub(
            rb'((?:href|src)="static/[^"?]+)"',
            rb"\1?v=" + __version__.encode() + b'"',
            out["/static/index.html"][0],
        )
        out["/static/index.html"] = (page, _ctype("index.html"), 0)
        out["/"] = out["/static/index.html"]
    if "/static/favicon.svg" in out:
        out["/favicon.ico"] = out["/static/favicon.svg"]
    return out


def _ctype(name: str) -> str:
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return _TYPES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


@dataclass
class Context:
    cfg: Config
    state: State
    registry: object
    storage: object | None = None
    clock: object = time.time
    static: dict = field(default_factory=load_static)
    auth: Authenticator | None = None
    sleep: object = time.sleep  # the delay after a failed login (tests replace it)

    def __post_init__(self) -> None:
        if self.auth is None and self.cfg.web_auth_enabled:
            self.auth = Authenticator(
                self.cfg.web_username,
                self.cfg.web_password,
                self.cfg.web_auth_metrics,
                self.clock,
            )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    server_version = "rdkb-modem-exporter"
    sys_version = ""
    ctx: Context  # set on the server
    # "main": everything (Basic auth if configured). "ingress": Home Assistant's ingress proxy
    # only (peer must be in INGRESS_ALLOWED), no Basic auth (HA already logged the user in), may
    # be framed by HA. "metrics": /metrics and the probes only (the add-on's optional open port).
    mode = "main"

    # quiet: access log at DEBUG only (probes)
    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def _send(
        self,
        status: int,
        body: bytes,
        ctype: str,
        max_age: int = 0,
        head: bool = False,
        extra: dict | None = None,
    ):
        enc = (self.headers.get("Accept-Encoding") or "").lower()
        gz = (
            "gzip" in enc and len(body) > 1024 and ctype.startswith(_COMPRESSIBLE) and status == 200
        )
        if gz:
            body = gzip.compress(body, 6, mtime=0)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", f"max-age={max_age}" if max_age else "no-store")
        if ctype.startswith("text/html"):
            frame = (
                "'self'" if self.mode == "ingress" else "'none'"
            )  # HA shows ingress in an iframe
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'self'; frame-ancestors {frame}; base-uri 'none'; "
                "form-action 'none'; object-src 'none'",
            )
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _json(self, status: int, obj, head=False):
        self._send(status, json.dumps(obj).encode(), "application/json", head=head)

    def _error(self, status: int, msg: str, head=False):
        self._json(status, {"error": msg}, head)

    def do_GET(self):  # noqa: N802
        self._handle(False)

    def do_HEAD(self):  # noqa: N802
        self._handle(True)

    def _other(self):
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _other  # noqa: N815

    def _handle(self, head: bool):
        try:
            self._route(head)
        except api.ApiError as e:
            self._error(e.status, e.message, head)
        except Exception:
            log.exception("handler error")
            try:
                self._error(500, "internal error", head)
            except Exception:  # noqa: BLE001
                log.debug("could not send the 500", exc_info=True)

    # -- routing -----------------------------------------------------------------------
    def _healthy(self) -> bool:
        v = self.ctx.state.view()
        return v.poller_alive and self.ctx.clock() - v.heartbeat < heartbeat_max_age(self.ctx.cfg)

    def _route(self, head: bool):
        ctx = self.ctx
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query)
        now = ctx.clock()
        if self.mode == "ingress" and not self._ingress_peer_ok():
            return self._send(403, b"forbidden\n", "text/plain", head=head)
        if self.mode == "metrics" and path not in ("/metrics", "/healthz", "/readyz"):
            return self._send(404, b"not found\n", "text/plain", head=head)
        if self.mode != "ingress" and ctx.auth is not None and ctx.auth.required(path):
            denied = self._authorized()
            if denied is not None:
                if denied > 0:
                    return self._too_many(path, denied, head)
                return self._unauthorized(path, head)
        if path in ctx.static:
            data, ctype, age = ctx.static[path]
            return self._send(200, data, ctype, age, head)
        if path == "/healthz":
            ok = self._healthy()
            return self._send(
                200 if ok else 503, b"ok\n" if ok else b"poller stalled\n", "text/plain", head=head
            )
        if path == "/readyz":
            ok = self._healthy() and (not ctx.cfg.history_enabled or ctx.storage is not None)
            return self._send(
                200 if ok else 503, b"ok\n" if ok else b"not ready\n", "text/plain", head=head
            )
        if path == "/metrics":
            ctx.state.note_metrics_scrape()
            return self._send(200, metrics.render(ctx.registry), metrics.CONTENT_TYPE, head=head)
        if path.startswith("/api/"):
            return self._api(path, query, now, head)
        if path.startswith("/static/"):
            return self._send(404, b"not found\n", "text/plain", head=head)
        self._send(404, b"not found\n", "text/plain", head=head)

    def _ingress_peer_ok(self) -> bool:
        """Only the Supervisor's ingress proxy (INGRESS_ALLOWED, default 172.30.32.2) may talk
        to the ingress port: that is what makes skipping our own login here safe."""
        try:
            ip = ipaddress.ip_address(self.client_address[0].split("%", 1)[0])
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            return any(
                ip in ipaddress.ip_network(n, strict=False) for n in self.ctx.cfg.ingress_allowed
            )
        except ValueError:
            return False

    def _authorized(self) -> int | None:
        """None = allowed; 0 = answer 401; N > 0 = answer 429 with Retry-After N."""
        auth = self.ctx.auth
        client = self.client_address[0]
        left = auth.locked_for(client)
        if left:
            return left  # locked: the credentials are not even looked at
        creds = auth.parse(self.headers.get("Authorization"))
        if creds is not None and auth.check(*creds):
            auth.success(client)
            return None
        if creds is not None:  # a wrong attempt, not the browser's first credential-less request
            delay = auth.failure_delay(client)
            if not auth.begin_sleep():
                return 1  # too many requests sleeping: shed this one at once
            try:
                self.ctx.sleep(delay)
            finally:
                auth.end_sleep()
        return 0

    def _too_many(self, path: str, retry: int, head: bool):
        extra = {"Retry-After": str(retry)}
        if path.startswith("/api/"):
            body, ctype = (
                json.dumps({"error": "too many failed logins"}).encode(),
                "application/json",
            )
        else:
            body, ctype = b"too many failed logins\n", "text/plain; charset=utf-8"
        self._send(429, body, ctype, head=head, extra=extra)

    def _unauthorized(self, path: str, head: bool):
        challenge = {"WWW-Authenticate": f'Basic realm="{REALM}", charset="UTF-8"'}
        if path.startswith("/api/"):
            body, ctype = (
                json.dumps({"error": "authentication required"}).encode(),
                "application/json",
            )
        else:
            body, ctype = b"authentication required\n", "text/plain; charset=utf-8"
        self._send(401, body, ctype, head=head, extra=challenge)

    def _history_on(self):
        if not self.ctx.cfg.history_enabled or self.ctx.storage is None:
            raise api.ApiError(404, "history disabled")

    def _api(self, path: str, query: dict, now: float, head: bool):
        ctx = self.ctx
        cfg = ctx.cfg
        if path == "/api/v1/status":
            info = ctx.storage.db_info() if ctx.storage is not None else None
            return self._json(200, api.build_status(cfg, ctx.state.view(), info, now), head)
        if path == "/api/v1/current":
            v = ctx.state.view()
            windows = deltas = None
            if ctx.storage is not None and v.snapshot is not None:
                try:
                    windows = ctx.storage.window_totals(now)
                    deltas = ctx.storage.channel_deltas(now)
                except sqlite3.Error:
                    log.debug("history read failed", exc_info=True)
            doc = api.build_current(v.snapshot, now, cfg.stale_after, windows, deltas)
            ext = dict(v.extended)
            cs = ext.get("connection_status")
            if isinstance(doc.get("modem"), dict):
                info = v.snapshot.info
                if not cfg.expose_wan_ip:
                    doc["modem"]["wan_ipv4"] = None
                doc["modem"]["network"] = network.build(
                    info.network, cs, info.bridge_mode, cfg.expose_wan_ip
                )
            if cs:  # the addresses live in modem.network only
                ext["connection_status"] = {k: x for k, x in cs.items() if k not in ("lan", "wan")}
            doc["extended"] = ext
            doc["pages"] = v.pages
            return self._json(200, doc, head)
        if path == "/api/v1/diagnosis":
            v = ctx.state.view()
            windows = deltas = events = None
            if ctx.storage is not None:
                try:
                    if v.snapshot is not None:
                        windows = ctx.storage.window_totals(now)
                        deltas = ctx.storage.channel_deltas(now)
                    events = ctx.storage.events(500, int(now - diagnosis.LOOKBACK_S))
                except sqlite3.Error:
                    log.debug("history read failed", exc_info=True)
            cur = api.build_current(v.snapshot, now, cfg.stale_after, windows, deltas)
            return self._json(200, api.build_diagnosis(cur, v, events, now), head)
        if path == "/api/v1/thresholds":
            return self._json(200, th.as_table(), head)
        if path == "/api/v1/history":
            self._history_on()
            metric, start, end = api.parse_history(query, cfg, now, ctx.storage.METRICS)
            return self._json(200, ctx.storage.history(metric, start, end), head)
        if path == "/api/v1/polls":
            self._history_on()
            start, end = api.parse_polls(query, cfg, now)
            return self._json(200, ctx.storage.polls(start, end), head)
        if path == "/api/v1/events":
            self._history_on()
            limit, since = api.parse_events(query, now)
            rows = ctx.storage.events(limit, since)
            return self._json(200, {"events": api.build_events(rows)}, head)
        self._error(404, "not found", head)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, ctx: Context, mode: str = "main"):
        handler = type("BoundHandler", (Handler,), {"ctx": ctx, "mode": mode})
        super().__init__(addr, handler)
        self.ctx = ctx
