"""A tiny fake modem (real HTTP on 127.0.0.1) for the end-to-end tests."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIX = Path(__file__).parent / "fixtures"
LOGIN = (FIX / "login_page.html").read_text(encoding="utf-8")


class FakeModem:
    def __init__(self, password: str, stats_html: str | None = None):
        self.password = password
        self.stats = stats_html or (FIX / "synthetic_network_setup.html").read_text("utf-8")
        self.reject = False
        self.stall = 0.0
        self.valid: set[str] = set()
        self.posts = 0
        self.gets = 0
        self.logouts = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self._lock = threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", headers=None):
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _enter(self):
                with outer._lock:
                    outer.in_flight += 1
                    outer.max_in_flight = max(outer.max_in_flight, outer.in_flight)
                if outer.stall:
                    time.sleep(outer.stall)

            def _leave(self):
                with outer._lock:
                    outer.in_flight -= 1

            def do_GET(self):  # noqa: N802
                self._enter()
                try:
                    outer.gets += 1
                    cookie = self.headers.get("Cookie", "")
                    ok = any(f"DUKSID={s}" in cookie for s in outer.valid)
                    if self.path.startswith("/network_setup.jst"):
                        if ok:
                            self._send(200, outer.stats.encode())
                        else:
                            self._send(200, LOGIN.encode())
                    elif self.path.startswith("/logout.jst"):
                        outer.logouts += 1
                        outer.valid.clear()
                        self._send(302, headers={"Location": "index.jst"})
                    else:
                        self._send(200, LOGIN.encode())
                finally:
                    self._leave()

            def do_POST(self):  # noqa: N802
                self._enter()
                try:
                    outer.posts += 1
                    n = int(self.headers.get("Content-Length", 0))
                    body = self.rfile.read(n).decode()
                    good = (
                        not outer.reject
                        and f"password={outer.password}" in body
                        and "username=admin" in body
                    )
                    if good:
                        sid = f"sid{outer.posts}"
                        outer.valid.add(sid)
                        self._send(
                            302,
                            headers={
                                "Location": "at_a_glance.jst",
                                "Set-Cookie": f"DUKSID={sid}; Path=/",
                            },
                        )
                    else:
                        self._send(
                            200, b"<html><script>alert('Incorrect password');</script></html>"
                        )
                finally:
                    self._leave()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def expire_session(self) -> None:
        self.valid.clear()

    def start(self) -> FakeModem:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
