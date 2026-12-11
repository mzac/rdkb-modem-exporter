#!/usr/bin/env python3
"""Regenerate the README screenshots from the synthetic demo data (never a real modem).

    pip install playwright pillow && playwright install chromium
    python scripts/screenshots.py [--out docs/images] [--port 18090]

Starts ``rdkb-modem-exporter demo`` (seeded, so every run draws the same history), drives
headless Chromium and writes PNGs, re-saved losslessly with Pillow (no metadata); only a file over
MAX_KB is reduced to 256 colours (pngquant when installed, else Pillow).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess  # noqa: S404
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

MAX_KB = 450


def start_demo(port: int, scenario: str = "ok") -> subprocess.Popen:
    proc = subprocess.Popen(  # noqa: S603
        [
            sys.executable, "-m", "rdkb_modem_exporter", "demo", "--scenario", scenario,
            "--port", str(port), "--days", "10", "--seed", "7", "--interval", "120",
        ]
    )  # fmt: skip
    url = f"http://127.0.0.1:{port}/healthz"
    for _ in range(240):
        try:
            urllib.request.urlopen(url, timeout=1)  # noqa: S310
            # one read of /metrics, as a Prometheus would do: the "scraped" output lights up
            urllib.request.urlopen(url.replace("healthz", "metrics"), timeout=5)  # noqa: S310
            time.sleep(2)  # the first live reading of the scenario
            return proc
        except OSError:
            time.sleep(0.5)
    proc.terminate()
    raise SystemExit("demo did not start")


def optimise(path: Path) -> None:
    """Lossless re-save without metadata. Quantising to 256 colours is the fallback for a file
    over MAX_KB only: it turns the small amber and gold details of the scene grey."""
    try:
        from PIL import Image
    except ImportError:
        print(f"  (no Pillow: {path.name} not optimised)")
        return
    img = Image.open(path).convert("RGB")
    img.save(path, optimize=True)  # no metadata is written
    if path.stat().st_size <= MAX_KB * 1024:
        return
    pngquant = shutil.which("pngquant")
    if pngquant:
        cmd = [pngquant, "--force", "--skip-if-larger", "--strip", "--output", str(path)]
        subprocess.run([*cmd, "256", str(path)], check=False)  # noqa: S603
    else:
        img.quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(path, optimize=True)


def clip(page, first: str, last: str, path: Path) -> None:
    """Screenshot of the page area from the top of ``first`` to the bottom of ``last``."""
    box = page.evaluate(
        """([a, b]) => {
          const q = (s) => s.startsWith('//') ? document.evaluate(s, document, null, 9, null).singleNodeValue : document.querySelector(s);
          const r1 = q(a).getBoundingClientRect(), r2 = q(b).getBoundingClientRect();
          const y = r1.top + scrollY - 8;
          return {x: 0, y, width: innerWidth, height: r2.bottom + scrollY - y + 8};
        }""",
        [first, last],
    )
    page.screenshot(path=str(path), clip=box, full_page=True)


def scenario_shots(out: Path, port: int, scenario: str) -> list[Path]:
    """The Overview of one demo scenario (dark and light desktop, phone): for review, not for the README."""
    proc = start_demo(port, scenario)
    written: list[Path] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for name, width, scheme, scale in (
                ("dark", 1380, "dark", 1), ("light", 1380, "light", 1), ("phone", 390, "dark", 2),
            ):  # fmt: skip
                ctx = browser.new_context(
                    viewport={"width": width, "height": 900},
                    color_scheme=scheme,
                    device_scale_factor=scale,
                )
                page = ctx.new_page()
                page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                page.wait_for_selector("#flow svg.sp")
                page.wait_for_timeout(500)
                f = out / f"scenario-{scenario}-{name}.png"
                page.screenshot(path=str(f), full_page=True)
                written.append(f)
                ctx.close()
            browser.close()
    finally:
        proc.terminate()
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="docs/images")
    ap.add_argument("--port", type=int, default=18090)
    ap.add_argument(
        "--scenario",
        action="append",
        help="only shoot the Overview of this demo scenario (repeatable); files scenario-<name>-*.png",
    )
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.scenario:
        for i, sc in enumerate(args.scenario):
            for f in scenario_shots(out, args.port + i, sc):
                optimise(f)
                print(f"{f}  {f.stat().st_size / 1024:.0f} KB")
        return 0
    proc = start_demo(args.port)
    base = f"http://127.0.0.1:{args.port}/"
    written: list[Path] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for scheme in ("light", "dark"):
                ctx = browser.new_context(
                    viewport={"width": 1380, "height": 1300}, color_scheme=scheme
                )
                page = ctx.new_page()
                page.goto(base, wait_until="networkidle")
                page.wait_for_selector("#spectrum .bar")
                page.wait_for_timeout(500)
                f = out / f"overview-{scheme}.png"
                page.screenshot(path=str(f))
                written.append(f)
                if scheme == "dark":
                    f = out / "rear-panel.png"
                    page.locator("#h-rear").locator("xpath=..").screenshot(path=str(f))
                    written.append(f)
                    # the Network card with the addresses shown (the demo's are documentation ranges)
                    page.click("#nethead .hide-btn")
                    page.wait_for_timeout(300)
                    f = out / "network.png"
                    page.locator("#network").screenshot(path=str(f))
                    written.append(f)
                    page.click("#nethead .hide-btn")  # masked again, the default
                    page.wait_for_timeout(300)
                    page.set_viewport_size({"width": 1280, "height": 640})
                    page.wait_for_timeout(400)
                    f = out / "social.png"
                    page.screenshot(path=str(f))
                    written.append(f)
                    page.set_viewport_size({"width": 1380, "height": 1300})
                if scheme == "light":
                    page.evaluate("location.hash = '#history'")
                    page.wait_for_selector(".chart canvas")
                    page.click("#ranges button:text-is('7 d')")
                    page.wait_for_timeout(1200)
                    f = out / "history.png"
                    clip(page, "#ranges", "#charts", f)
                    written.append(f)
                    page.click(".chip >> nth=11")
                    page.wait_for_timeout(300)
                    f = out / "history-highlight.png"
                    clip(page, "#ranges", "#charts", f)
                    written.append(f)
                    page.evaluate("location.hash = '#channels'")
                    page.wait_for_timeout(300)
                    f = out / "channels.png"
                    clip(page, "//h2[text()='Downstream']", "#us", f)
                    written.append(f)
                    page.evaluate("location.hash = '#events'")
                    page.wait_for_timeout(300)
                    f = out / "events.png"
                    clip(page, "//h2[text()='Events']", "#events", f)
                    written.append(f)
                    page.evaluate("location.hash = '#about'")
                    page.wait_for_timeout(300)
                    f = out / "signal-levels.png"
                    clip(page, "//h2[text()='Signal levels']", "#legendnote", f)
                    written.append(f)
                ctx.close()
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, device_scale_factor=2, color_scheme="light"
            )
            page = ctx.new_page()
            page.goto(base, wait_until="networkidle")
            page.wait_for_selector("#spectrum .bar")
            f = out / "phone.png"
            page.screenshot(path=str(f))
            written.append(f)
            page.evaluate("location.hash = '#history'")
            page.wait_for_selector(".chart canvas")
            f = out / "phone-history.png"
            clip(page, "#ranges", "#charts", f)
            written.append(f)
            browser.close()
    finally:
        proc.terminate()
    # the same scene with the modem not answering: where a fault shows
    proc = start_demo(args.port + 1, "outage")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1380, "height": 900}, color_scheme="dark")
            page.goto(f"http://127.0.0.1:{args.port + 1}/", wait_until="networkidle")
            page.wait_for_selector("#flow svg.sp.old")
            page.wait_for_timeout(400)
            f = out / "overview-outage.png"
            clip(page, "#say", ".ov-hero", f)
            written.append(f)
            browser.close()
    finally:
        proc.terminate()
    # the Diagnosis card with a few planted faults, pointing at the affected channels in the scene
    proc = start_demo(args.port + 2, "degraded")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1380, "height": 1000}, color_scheme="dark")
            page.goto(f"http://127.0.0.1:{args.port + 2}/", wait_until="networkidle")
            page.wait_for_selector("#diag .dg-find")
            page.click("#diag .dg-find >> nth=0 >> text=Show in the signal path")
            page.wait_for_timeout(900)
            f = out / "diagnosis-degraded.png"
            clip(page, ".ov-hero", ".dg-card", f)
            written.append(f)
            browser.close()
    finally:
        proc.terminate()
    for f in written:
        optimise(f)
        kb = f.stat().st_size / 1024
        print(f"{f}  {kb:.0f} KB" + ("  (over the target)" if kb > MAX_KB else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
