"""Command line: serve (default) | once | capture | demo | healthcheck | version."""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import sys
import time
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path

from rdkb_modem_exporter import __version__, api
from rdkb_modem_exporter.client import ModemClient, ModemError
from rdkb_modem_exporter.config import Config, ConfigError
from rdkb_modem_exporter.logging_setup import setup_logging
from rdkb_modem_exporter.models import ModemInfo, Snapshot
from rdkb_modem_exporter.parser import ParseError, parse_network_setup
from rdkb_modem_exporter.sanitize import SanitizeAbort, sanitize_html

log = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rdkb-modem-exporter",
        description="RDK-B cable gateway (XB6/XB7/XB8) signal stats: web UI, Prometheus metrics, "
        "Home Assistant MQTT. "
        "Configuration is by environment variables only (no passwords on the command line).",
    )
    sub = p.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the poller, web UI, metrics and MQTT (default)")
    once = sub.add_parser("once", help="one poll, print the current JSON, exit")
    once.add_argument("--pretty", action="store_true", help="indent the JSON")
    once.add_argument("--html", metavar="FILE", help="parse a saved page offline (no modem access)")
    cap = sub.add_parser("capture", help="save a sanitized copy of the stats page")
    cap.add_argument("--out", metavar="FILE", help="file for the stats page (single capture)")
    cap.add_argument(
        "--all",
        metavar="DIR",
        help="also capture every registered extended page into DIR (sanitized, GET only, "
        "one login) with a manifest.json; never combine with --raw",
    )
    cap.add_argument("--raw", action="store_true", help="do not sanitize (never commit the file)")
    sub.add_parser("healthcheck", help="GET /healthz of the local server (Docker HEALTHCHECK)")
    demo = sub.add_parser(
        "demo",
        help="serve the UI on synthetic data (no modem, nothing is contacted)",
        description="Serve the real UI, API and /metrics on synthetic data: no modem is contacted.",
    )
    demo.add_argument("--port", type=int, default=8080)
    demo.add_argument("--addr", default="127.0.0.1", help="listen address (default 127.0.0.1)")
    demo.add_argument("--days", type=float, default=10, help="days of history (default 10)")
    demo.add_argument("--interval", type=float, default=30, help="seconds between new readings")
    demo.add_argument("--data-dir", help="keep the SQLite history here (default: a temp dir)")
    demo.add_argument("--seed", type=int, default=7)
    demo.add_argument(
        "--scenario",
        choices=("ok", "degraded", "outage", "first-poll", "router", "unknown", "ingress"),
        default="ok",
        help="what the live readings show (default ok): for trying the UI's other states",
    )
    demo.add_argument(
        "--ingress-port",
        type=int,
        default=0,
        help="also serve the add-on ingress listener on this port (accepts 127.0.0.1 only; for "
        "testing the UI behind a path prefix, see scripts/ui_check.py)",
    )
    sub.add_parser("version", help="print the version")
    return p


def _config(environ: Mapping[str, str], *, require_password: bool) -> Config | None:
    try:
        return Config.from_env(environ, require_password=require_password)
    except ConfigError as e:
        for line in e.errors:
            print(f"config error: {line}", file=sys.stderr)
        return None


def _dump(obj, pretty: bool) -> None:
    print(json.dumps(obj, indent=2 if pretty else None, sort_keys=False))


def cmd_once(args, environ: Mapping[str, str]) -> int:
    cfg = _config(environ, require_password=not args.html)
    if cfg is None:
        return 2
    setup_logging(cfg.log_level, cfg.log_format, stream=sys.stderr)
    if args.html:
        try:
            with open(args.html, encoding="utf-8", errors="replace") as fh:
                html = fh.read()
            res = parse_network_setup(html, cfg.expose_wan_ip)
        except (OSError, ParseError) as e:
            _dump({"ok": False, "reason": "parse_error", "detail": str(e)[:200]}, args.pretty)
            return 1
    else:
        client = ModemClient(cfg)
        try:
            html, _ = client.fetch_stats_html()
            res = parse_network_setup(html, cfg.expose_wan_ip)
        except ModemError as e:
            _dump({"ok": False, "reason": e.reason, "detail": e.detail}, args.pretty)
            return 1
        except ParseError as e:
            _dump({"ok": False, "reason": "parse_error", "detail": str(e)[:200]}, args.pretty)
            return 1
        finally:
            client.logout()
            client.close()
    now = time.time()
    snap = Snapshot(now, res.info or ModemInfo(), res.downstream, res.upstream, res.warnings)
    _dump(api.build_current(snap, now, cfg.stale_after), args.pretty)
    return 0


def _password_for_capture(cfg_env: dict[str, str]) -> dict[str, str]:
    if not cfg_env.get("MODEM_PASSWORD") and not cfg_env.get("MODEM_PASSWORD_FILE"):
        if sys.stdin.isatty():
            cfg_env["MODEM_PASSWORD"] = getpass.getpass("Modem password: ")
    return cfg_env


def _write_private(path: str, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)


def cmd_capture_all(args, cfg) -> int:
    """Stats page + every registered extended page, sanitized (sanitizer v2) into a directory."""
    from rdkb_modem_exporter.pages import PAGES

    if args.raw:
        print("capture --all never writes raw pages", file=sys.stderr)
        return 2
    outdir = Path(args.all)
    outdir.mkdir(parents=True, exist_ok=True)
    client = ModemClient(cfg)
    secrets = [cfg.modem_password, cfg.mqtt_password]
    manifest: list[dict] = []
    try:
        html, _ = client.fetch_stats_html()
        pages = [("network_setup", html)]
        for spec in PAGES:
            try:
                pages.append((spec.name, client.fetch_page(spec.path, spec.name, spec.timeout)))
            except ModemError as e:
                manifest.append({"page": spec.name, "status": f"not captured: {e.reason}"})
        for name, raw in pages:
            try:
                out, report = sanitize_html(raw, secrets)
            except SanitizeAbort as e:
                manifest.append({"page": name, "status": f"aborted by the sanitizer: {e}"})
                continue
            _write_private(str(outdir / f"{name}.html"), out)
            manifest.append({"page": name, "status": "ok", "bytes": len(out), "sanitizer": report})
    except ModemError as e:
        print(f"capture failed: {e.reason}: {e.detail}", file=sys.stderr)
        return 1
    finally:
        client.logout()
        client.close()
    _write_private(str(outdir / "manifest.json"), json.dumps(manifest, indent=2))
    for m in manifest:
        print(f"{m['page']}: {m['status']}")
    print(f"wrote {outdir}/ - read every file before sharing it")
    return 0 if all(m["status"] == "ok" for m in manifest) else 1


def cmd_capture(args, environ: Mapping[str, str]) -> int:
    if not args.out and not args.all:
        print("capture needs --out FILE or --all DIR", file=sys.stderr)
        return 2
    env = _password_for_capture(dict(environ))
    cfg = _config(env, require_password=True)
    if cfg is None:
        return 2
    setup_logging(cfg.log_level, cfg.log_format, stream=sys.stderr)
    if args.all:
        return cmd_capture_all(args, cfg)
    client = ModemClient(cfg)
    try:
        html, _ = client.fetch_stats_html()
    except ModemError as e:
        print(f"capture failed: {e.reason}: {e.detail}", file=sys.stderr)
        return 1
    finally:
        client.logout()
        client.close()
    if args.raw:
        print("WARNING: --raw: the file is NOT sanitized, never commit it", file=sys.stderr)
        out, report = html, []
    else:
        try:
            out, report = sanitize_html(html, [cfg.modem_password, cfg.mqtt_password])
        except SanitizeAbort as e:
            print(f"capture aborted, nothing written: {e}", file=sys.stderr)
            return 1
    # owner-only: a --raw capture holds the Wi-Fi password, serial and MACs
    _write_private(args.out, out)
    for line in report:
        print(line)
    print(f"wrote {args.out} ({len(out)} bytes)")
    return 0


def cmd_healthcheck(environ: Mapping[str, str]) -> int:
    port = environ.get("LISTEN_PORT", "8080")  # in an add-on this is the metrics listener
    try:
        with urllib.request.urlopen(  # noqa: S310 - fixed http://127.0.0.1 URL
            f"http://127.0.0.1:{int(port)}/healthz", timeout=4
        ) as r:
            return 0 if r.status == 200 else 1
    except Exception:  # noqa: BLE001
        return 1


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    environ = os.environ if environ is None else environ
    args = _parser().parse_args(argv)
    cmd = args.command or "serve"
    if cmd == "version":
        print(__version__)
        return 0
    if cmd == "healthcheck":
        return cmd_healthcheck(environ)
    if cmd == "once":
        return cmd_once(args, environ)
    if cmd == "capture":
        return cmd_capture(args, environ)
    if cmd == "demo":
        from rdkb_modem_exporter.demo import run_demo

        try:
            return run_demo(
                environ, port=args.port, addr=args.addr, days=args.days,
                interval=args.interval, data_dir=args.data_dir, seed=args.seed,
                scenario=args.scenario, ingress_port=args.ingress_port,
            )  # fmt: skip
        except ConfigError as e:
            for line in e.errors:
                print(f"config error: {line}", file=sys.stderr)
            return 2
    from rdkb_modem_exporter import addon
    from rdkb_modem_exporter.app import run_serve

    # Home Assistant add-on: options -> environment, MQTT from the Supervisor (before the
    # privileges are dropped in run_serve: /data/options.json belongs to root)
    environ, _ = addon.prepare(environ)
    return run_serve(environ)


if __name__ == "__main__":
    sys.exit(main())
