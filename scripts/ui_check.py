#!/usr/bin/env python3
"""Layout and error check of the web UI with Playwright (headless Chromium).

    python scripts/ui_check.py [URL]        # default: start `rdkb-modem-exporter demo` itself

Fails (exit 1) when, at 1380/1440 px desktop and 390 px phone, in light and dark:
  * two chart cards overlap, or a chart canvas / legend sticks out of its card,
  * the page scrolls sideways, a chart is blank,
  * the console shows an error/warning, a CSP violation or a page error, or a request fails,
  * the signal-path scene of the Overview has overlapping or clipped parts, does not animate, keeps
    animating while hidden or with reduced motion, or does not draw in a demo scenario,
  * the key-figures strip is not directly under the status sentence (one row on desktop, two columns
    on the phone), the Network card sticks out or overlaps, an address is visible while hidden, the
    hide switch / reveal click / copy button / System table do not work.
Needs `pip install playwright && playwright install chromium`. Not part of the unit tests.
"""

from __future__ import annotations

import os
import subprocess  # noqa: S404
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import sync_playwright

VIEWPORTS = ((1380, 900), (1440, 900), (390, 844))
JS_LAYOUT = """() => {
  const out = [];
  const cards = [...document.querySelectorAll('.chart')];
  const r = (e) => e.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  for (let i = 0; i < cards.length; i++) {
    const t = cards[i].querySelector('h3').textContent, a = r(cards[i]);
    for (let j = i + 1; j < cards.length; j++)
      if (hit(a, r(cards[j]))) out.push('chart cards overlap: ' + t + ' / ' + cards[j].querySelector('h3').textContent);
    for (const sel of ['canvas', '.u-legend', '.u-wrap']) {
      const e = cards[i].querySelector(sel);
      if (!e) continue;
      const b = r(e);
      if (b.right > a.right + 1 || b.left < a.left - 1) out.push(t + ': ' + sel + ' sticks out of its card by ' + Math.round(Math.max(b.right - a.right, a.left - b.left)) + ' px');
    }
    if (a.width < 250) out.push(t + ': card narrower than 250 px (' + Math.round(a.width) + ')');
  }
  if (document.documentElement.scrollWidth > document.documentElement.clientWidth) out.push('page scrolls sideways');
  if (!cards.length) out.push('no charts');
  return out;
}"""
JS_BLANK = """() => [...document.querySelectorAll('.chart canvas')].filter((c) => {
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  for (let i = 3; i < d.length; i += 28) if (d[i]) return false;
  return true;
}).length"""


# the first two charts hold the 18-channel lines: coloured pixels prove the series are drawn
JS_COLOURED = """() => [...document.querySelectorAll('.chart canvas')].slice(0, 2).map((c) => {
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let n = 0;
  for (let i = 0; i < d.length; i += 4)
    if (d[i + 3] && Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 80) n++;
  return n;
})"""


JS_EQUAL_ROWS = """() => {
  const out = [], rows = {};
  for (const c of document.querySelectorAll('.chart')) {
    const b = c.getBoundingClientRect();
    (rows[Math.round(b.top)] = rows[Math.round(b.top)] || []).push(b.height);
  }
  for (const [top, hs] of Object.entries(rows))
    if (Math.max(...hs) - Math.min(...hs) > 2) out.push('chart cards in the row at y=' + top + ' differ in height: ' + hs.map(Math.round));
  return out;
}"""
JS_TD_BORDER = """() => {
  const out = [];
  for (const td of document.querySelectorAll('td.good, td.marginal, td.bad, td.na')) {
    const cs = getComputedStyle(td);
    if (cs.borderLeftColor === cs.color) { out.push('a band cell border has the text colour'); break; }
  }
  return out;
}"""
# red pixels in the "Codeword errors" canvas: the uncorrectable series must be visible
JS_RED = """() => {
  const card = [...document.querySelectorAll('.chart')].find((c) => c.querySelector('h3').textContent.startsWith('Codeword errors'));
  if (!card) return -1;
  const c = card.querySelector('canvas'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let n = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 200 && d[i] > 180 && d[i + 1] < 90 && d[i + 2] < 90) n++;
  return n;
}"""
JS_PILL = """() => {
  const p = document.getElementById('pill');
  if (!p.classList.contains('good') && /^\\W*OK$/.test(p.textContent.trim())) return ['pill says OK in class ' + p.className];
  return [];
}"""


JS_TABS = """() => [...document.querySelectorAll('[role=tabpanel]')].filter((e) => !e.hidden).map((e) => e.id)"""
JS_SIDEWAYS = (
    """() => document.documentElement.scrollWidth > document.documentElement.clientWidth"""
)
JS_SERIES = """() => RDKB.state.charts.map((u) => [u.series.length, (u.bands || []).length])"""
TABS = ("overview", "channels", "history", "events", "system", "about")


def tab_checks(page, seen: list[str]) -> None:
    for tab in TABS:
        page.evaluate(f"location.hash = '#{tab}'")
        page.wait_for_timeout(250)
        shown = page.evaluate(JS_TABS)
        if shown != [f"p-{tab}"]:
            seen.append(f"#{tab}: visible tabpanels {shown}")
        if page.evaluate(JS_SIDEWAYS):
            seen.append(f"#{tab}: page scrolls sideways")
    # keyboard: a tab is reachable and the arrow keys move between tabs
    page.evaluate("location.hash = '#overview'")
    page.focus("#tab-overview")
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(200)
    if page.evaluate("location.hash") != "#channels":
        seen.append("ArrowRight on the tab bar did not open Channels")
    page.keyboard.press("End")
    page.wait_for_timeout(200)
    if page.evaluate("location.hash") != "#about":
        seen.append("End on the tab bar did not open About")


JS_OV_OVERLAP = """() => {
  const out = [];
  for (const svg of document.querySelectorAll('#overview svg')) {
    const t = [...svg.querySelectorAll('text.tk')].map((e) => [e.textContent, e.getBoundingClientRect()]);
    for (let i = 0; i < t.length; i++) for (let j = i + 1; j < t.length; j++) {
      const a = t[i][1], b = t[j][1];
      if (a.width && b.width && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1)
        out.push('tick labels overlap: ' + t[i][0] + ' / ' + t[j][0]);
    }
    const r = svg.getBoundingClientRect();
    for (const e of svg.querySelectorAll('text')) { const b = e.getBoundingClientRect();
      if (b.width && (b.left < r.left - 1 || b.right > r.right + 1)) out.push('text outside its svg: ' + e.textContent); }
  }
  return out.slice(0, 5);
}"""


# the signal-path scene: every part inside the drawing, no tile or label on top of another
JS_SCENE = """() => {
  const out = [], s = document.querySelector('#flow svg.sp');
  if (!s) return ['no signal-path scene'];
  const R = s.getBoundingClientRect(), r = (e) => e.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  const tiles = [...s.querySelectorAll('.tile')].map((t) => [t.dataset.k, r(t.querySelector('.t-bg')), t]);
  if (tiles.length !== 8) out.push('scene: ' + tiles.length + ' tiles instead of 4 stations + 4 outputs');
  for (let i = 0; i < tiles.length; i++) {
    for (let j = i + 1; j < tiles.length; j++) if (hit(tiles[i][1], tiles[j][1])) out.push('scene: tiles overlap: ' + tiles[i][0] + ' / ' + tiles[j][0]);
    for (const t of tiles[i][2].querySelectorAll('text')) { const b = r(t);
      if (b.width && (b.left < tiles[i][1].left - 1 || b.right > tiles[i][1].right + 1)) out.push('scene: text sticks out of ' + tiles[i][0] + ': ' + t.textContent); }
  }
  const labels = [...s.querySelectorAll('.bl, .pl-t, .mode')].map((g) => [g.dataset.k, r(g)]);
  for (let i = 0; i < labels.length; i++) {
    for (const t of tiles) if (hit(labels[i][1], t[1])) out.push('scene: label ' + labels[i][0] + ' overlaps tile ' + t[0]);
    for (let j = i + 1; j < labels.length; j++) if (hit(labels[i][1], labels[j][1])) out.push('scene: labels overlap: ' + labels[i][0] + ' / ' + labels[j][0]);
  }
  for (const t of s.querySelectorAll('text')) { const b = r(t);
    if (b.width && (b.left < R.left - 1 || b.right > R.right + 1 || b.bottom > R.bottom + 1)) out.push('scene: text outside the drawing: ' + t.textContent); }
  if (s.querySelectorAll('.coax .lane').length < 8) out.push('scene: fewer than 8 strands in the cable');
  if (s.querySelectorAll('.led').length < 11) out.push('scene: the modem lights are missing');
  if (s.querySelectorAll('.jack').length < 1) out.push('scene: no Ethernet jacks');
  for (const h of s.querySelectorAll('.sp-hot[tabindex]')) if (!h.getAttribute('aria-label')) out.push('scene: a focusable part has no label');
  return out.slice(0, 8);
}"""
JS_REAR = """() => {
  const out = [], s = document.querySelector('#rear svg.rear');
  if (!s) return ['no rear panel'];
  const R = s.getBoundingClientRect(), r = (e) => e.getBoundingClientRect();
  const pads = [...s.querySelectorAll('.port')].map((g) => [g.dataset.k, r(g.querySelector('.pad'))]);
  if (!s.querySelector('.port.eth')) out.push('rear panel: no Ethernet port');
  if (s.querySelectorAll('.port.coaxp').length !== 1) out.push('rear panel: no cable connector');
  for (let i = 0; i < pads.length; i++) for (let j = i + 1; j < pads.length; j++) { const a = pads[i][1], b = pads[j][1];
    if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) out.push('rear panel: ports overlap: ' + pads[i][0] + ' / ' + pads[j][0]); }
  for (const t of s.querySelectorAll('text')) { const b = r(t);
    if (b.width && (b.left < R.left - 1 || b.right > R.right + 1)) out.push('rear panel: text outside: ' + t.textContent); }
  const box = r(document.getElementById('rear'));
  if (R.right > box.right + 1) out.push('rear panel: wider than its card');
  if (!document.getElementById('rearnote').textContent) out.push('rear panel: no note under it');
  return out.slice(0, 6);
}"""
# the XB7 rear is a tall tower; its pairing button is a passive drawing (never focusable, never a control)
JS_TOWER = """() => {
  const s = document.querySelector('#rear svg.rear.tower');
  if (!s) return null;
  const out = [], r = s.getBoundingClientRect(), b = s.querySelector('.pairbtn');
  if (!(r.height > r.width * 1.2)) out.push('rear panel: the XB7 drawing is not a tall panel');
  if (!b || b.getAttribute('aria-hidden') !== 'true' || b.querySelector('[tabindex], .sp-hot, button, a') || b.closest('[tabindex]')) out.push('rear panel: the pairing button is not a passive drawing');
  if (s.querySelectorAll('.port.eth').length !== 4 || s.querySelectorAll('.port.tel').length !== 2 || !s.querySelector('.port.pwr') || !s.querySelector('.port.eth.mg')) out.push('rear panel: XB7 ports missing');
  const t = s.textContent.toLowerCase();
  if (/press|reset|wps|push/.test(t)) out.push('rear panel: text suggests a control');
  return out;
}"""
JS_ANIM = """() => [...document.querySelectorAll('#flow .pulse')].map((e) => getComputedStyle(e)).map((c) => [c.animationName, c.animationPlayState])"""
JS_HIDE = """(h) => { Object.defineProperty(document, 'hidden', { value: h, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); }"""


def scene_checks(page, seen: list[str], scenario: str = "ok") -> None:
    page.wait_for_selector("#flow svg.sp", timeout=15000)
    seen.extend(page.evaluate(JS_SCENE))
    seen.extend(page.evaluate(JS_REAR))
    tower = page.evaluate(JS_TOWER)
    if scenario == "unknown":
        if tower is not None:
            seen.append("rear panel: an unknown model got the XB7 tower")
    elif scenario == "first-poll":
        pass  # no model reported yet: the generic panel is expected
    elif tower is None:
        seen.append("rear panel: the XB7 tower is not drawn")
    else:
        seen.extend(tower)
    if scenario == "unknown" and "Generic drawing" not in page.inner_text("#rearnote"):
        seen.append("rear panel: an unknown model does not get the generic layout")
    anim = page.evaluate(JS_ANIM)
    cls = page.get_attribute("#flow svg.sp", "class")
    if scenario in ("outage", "first-poll"):
        if any(a[0] != "none" for a in anim if a) and page.locator("#flow .coax .pulse").count():
            seen.append("scene: the cable still animates without current data")
        want = "old" if scenario == "outage" else "first"
        if want not in cls.split():
            seen.append(f"scene: class '{want}' missing in the {scenario} scenario")
    elif not anim or any(a[0] == "none" or a[1] != "running" for a in anim):
        seen.append("scene: the signal pulses are not animated")
    expect = {
        "outage": "#flow .lk.poll.bad",
        "degraded": "#flow .coax .lane.marginal",
        "ok": "#flow .coax .lane.gr",
    }.get(scenario)
    if expect and not page.locator(expect).count():
        seen.append(f"scene: {expect} missing in the {scenario} scenario")
    text = page.text_content("#flow svg.sp") if scenario in ("router", "unknown") else ""
    if scenario == "router" and "ROUTER MODE" not in text:
        seen.append("scene: no ROUTER MODE badge")
    if scenario == "unknown" and "model not reported" not in text:
        seen.append("scene: unknown model not said")
    if scenario != "ok":
        return
    # no animation work while the tab is hidden, none at all with reduced motion
    page.evaluate(JS_HIDE, True)
    if any(a[1] != "paused" for a in page.evaluate(JS_ANIM)):
        seen.append("scene: animation keeps running while the tab is hidden")
    page.evaluate(JS_HIDE, False)
    page.emulate_media(reduced_motion="reduce")
    if any(a[0] != "none" for a in page.evaluate(JS_ANIM)):
        seen.append("scene: animation runs with prefers-reduced-motion")
    page.emulate_media(reduced_motion="no-preference")
    # keyboard: a station takes focus, shows its numbers, Enter drills down
    page.focus("#flow .sp-hot[data-k=modem]")
    if page.evaluate("document.querySelector('#flow .sp-tip').hidden"):
        seen.append("scene: no tooltip on keyboard focus")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    if page.evaluate("location.hash") != "#system":
        seen.append("scene: Enter on the modem did not open System")
    page.evaluate("location.hash = '#overview'")
    page.wait_for_timeout(200)
    page.focus("#rear .port.eth")
    if page.evaluate("document.querySelector('#rear .sp-tip').hidden"):
        seen.append("rear panel: no tooltip on keyboard focus")
    page.evaluate("document.activeElement.blur()")


DIAG_WANT = {  # scenario -> finding ids that must appear ([] = calm "No problems found", None = not asserted)
    "ok": [],
    "router": None,  # these two run on 2 days of history: a burst "in the last 24 h" is expected
    "unknown": None,
    "degraded": ["ds_power_low", "snr_subset_low", "us_power_high"],
    "ingress": ["snr_subset_low"],
    "outage": ["exporter_unreachable"],
}
JS_DIAG_IDS = """() => [...document.querySelectorAll('#diag .dg-find')].map((e) => e.dataset.id)"""
JS_DIAG_BOXES = """() => {
  const out = [], card = document.querySelector('.dg-card').getBoundingClientRect();
  for (const e of document.querySelectorAll('#diag .dg-find, #diag .dg-isp, #diag .dg-calm')) {
    const b = e.getBoundingClientRect();
    if (b.right > card.right + 1 || b.left < card.left - 1) out.push('outside the card: ' + (e.dataset.id || e.className));
    if (e.scrollWidth > e.clientWidth + 1) out.push('overflow: ' + (e.dataset.id || e.className));
  }
  return out;
}"""


def diagnosis_checks(page, seen: list[str], scenario: str) -> None:
    """The Diagnosis card: calm when fine, the planted findings otherwise, ISP checklist + highlight."""
    page.evaluate("location.hash = '#overview'")
    page.wait_for_selector("#diag .dg-calm, #diag .dg-find", timeout=15000)
    want = DIAG_WANT.get(scenario)
    if scenario == "first-poll":
        if "Waiting" not in page.inner_text("#diag"):
            seen.append("diagnosis: first-poll scenario does not say it is waiting")
        return
    got = page.evaluate(JS_DIAG_IDS)
    if want is None:
        seen.extend("diagnosis: " + x for x in page.evaluate(JS_DIAG_BOXES))
        return
    if want == []:
        if got or "No problems found" not in page.inner_text("#diag"):
            seen.append(f"diagnosis: {scenario} should be calm, got {got}")
        return
    missing = [w for w in want or [] if w not in got]
    if missing:
        seen.append(f"diagnosis: {scenario} lacks findings {missing} (got {got})")
        return
    seen.extend("diagnosis: " + x for x in page.evaluate(JS_DIAG_BOXES))
    if not page.locator("#diag .dg-find[open]").count():
        seen.append("diagnosis: no finding is open by default")
    if "Possible causes" not in page.inner_text("#diag"):
        seen.append("diagnosis: causes are not shown")
    if scenario == "outage":
        return
    if not page.locator("#diag .dg-isp").count():
        seen.append("diagnosis: no ISP checklist")
    else:
        page.click("#diag .dg-isp .dg-btn")
        page.wait_for_timeout(300)
        if not page.inner_text("#diag .dg-copied").strip():
            seen.append("diagnosis: Copy gave no feedback")
    # pointing at a finding rings parts of the scene
    first = page.locator("#diag .dg-find").first
    first.locator("summary").click()  # close
    first.locator("summary").click()  # open: focus
    page.wait_for_timeout(300)
    if not page.locator("#flow .diag-ring").count():
        seen.append("diagnosis: opening a finding did not ring the scene")
    if page.evaluate(JS_SIDEWAYS):
        seen.append("diagnosis: page scrolls sideways")


# the key-figures strip sits right under the status sentence, above the scene; the Network card
# follows the scene; no part of either sticks out or overlaps
JS_NET_LAYOUT = """() => {
  const out = [], r = (e) => e.getBoundingClientRect(), $ = (i) => document.getElementById(i);
  const cards = $('cards'), say = $('say'), flow = $('flow'), net = $('network');
  if (!(r(say).bottom <= r(cards).top + 1 && r(cards).bottom <= r(flow).top + 1)) out.push('key figures are not between the status sentence and the scene');
  if (!(r(flow).bottom <= r(net).top + 1)) out.push('the Network card is not below the scene');
  const k = [...cards.children], w = window.innerWidth;
  if (k.length < 5) out.push('key figures: only ' + k.length + ' cards');
  const tops = new Set(k.map((c) => Math.round(r(c).top / 4)));
  if (w >= 1000 && tops.size !== 1) out.push('key figures are not one row at ' + w + ' px (' + tops.size + ' rows)');
  if (w <= 640) { const lefts = new Set(k.map((c) => Math.round(r(c).left))); if (lefts.size !== 2) out.push('key figures are not a 2-column grid on the phone (' + lefts.size + ' columns)'); }
  for (let i = 0; i < k.length; i++) {
    const a = r(k[i]);
    if (k[i].scrollWidth > k[i].clientWidth + 1) out.push('key figure text sticks out: ' + k[i].querySelector('.t').textContent);
    if (a.right > document.documentElement.clientWidth + 1) out.push('key figure beyond the window: ' + k[i].querySelector('.t').textContent);
    for (let j = i + 1; j < k.length; j++) { const b = r(k[j]); if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) out.push('key figures overlap'); }
  }
  const rc = document.querySelector('.rear-card'), rb = r(rc), diag = r(document.querySelector('.dg-card'));
  if (diag.top < r(net).bottom - 1) out.push('the Diagnosis card overlaps the Network card');
  if (w > 900 && !rc.classList.contains('wide') && !(diag.right <= rb.left + 1)) out.push('Diagnosis and rear panel cards overlap');
  if (w > 900 && !rc.classList.contains('wide') && !(r(net).right <= rb.left + 1)) out.push('Network and rear panel cards overlap side by side');
  if (w <= 900 && !(r(net).bottom <= rb.top + 1)) out.push('Network and rear panel cards overlap when stacked');
  const nb = r(net);
  for (const e of net.querySelectorAll('.nrow, .nsec, .nh, .nmode, .hide-btn, .addr, .cp')) {
    const b = r(e);
    if (b.width && (b.right > nb.right + 1 || b.left < nb.left - 1)) out.push('Network card: ' + e.className + ' sticks out');
  }
  for (const e of net.querySelectorAll('.nrow')) {
    const kids = [...e.children].map(r);
    for (let i = 0; i < kids.length; i++) for (let j = i + 1; j < kids.length; j++) { const a = kids[i], b = kids[j];
      if (a.width && b.width && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) out.push('Network card: a row overlaps itself'); }
  }
  return out.slice(0, 6);
}"""
JS_ADDR_TEXT = """() => [...document.querySelectorAll('#cards .addr:not(.plain), #network .addr:not(.plain)')].map((e) => e.textContent)"""
# the demo's addresses in full (a mask keeps the first two groups: 2001:db8:•••• is fine)
DOC_ADDR = (
    "203.0.113",
    "198.51.100",
    "2001:db8:100",
    "2001:db8:abcd",
    "2001:db8:53",
    "192.0.2.",
    "fe80::",
)


def network_checks(page, seen: list[str], scenario: str = "ok") -> None:
    """Key figures + the Network card: layout, masked by default, the switch, copy, System table."""
    if scenario == "first-poll":
        return
    page.evaluate("localStorage.removeItem('rdkb.hideaddr'); location.hash = '#overview'")
    page.reload(wait_until="networkidle")
    page.wait_for_selector("#cards .card", timeout=15000)
    page.wait_for_timeout(500)
    seen.extend(page.evaluate(JS_NET_LAYOUT))
    if scenario in ("outage", "unknown"):
        return
    if not page.locator("#network .addr").count():
        seen.append("Network card: no addresses")
        return
    shown = page.evaluate(JS_ADDR_TEXT)
    if any(any(d in t for d in DOC_ADDR) for t in shown) or not all("\u2022" in t for t in shown):
        seen.append(f"addresses are not masked by default: {shown[:3]}")
    if not page.locator("#cards .card .ip .addr").count() or "details" not in page.inner_text(
        "#cards"
    ):
        seen.append("the Internet key figure has no masked address + details link")
    body = page.inner_text("#network") + page.inner_text("#cards")
    if any(d in body for d in DOC_ADDR):
        seen.append("an address is visible in the page text while hidden")
    if scenario == "router" and "Your side" not in body:
        seen.append("router mode: no LAN section")
    if scenario != "router" and "Your side" in body:
        seen.append("bridge mode: LAN section shown")
    # click one address: only that one shows
    first = page.locator("#network .addr").first
    first.click()
    if "\u2022" in first.inner_text():
        seen.append("clicking an address did not reveal it")
    first.press("Enter")
    if "\u2022" not in first.inner_text():
        seen.append("Enter on a revealed address did not hide it again")
    # the switch: everything shows, and it is remembered
    page.click("#nethead .hide-btn")
    page.wait_for_timeout(200)
    if any("\u2022" in t for t in page.evaluate(JS_ADDR_TEXT)):
        seen.append("the switch did not show the addresses")
    if page.evaluate("localStorage.getItem('rdkb.hideaddr')") != "0":
        seen.append("the switch is not remembered")
    seen.extend(page.evaluate(JS_NET_LAYOUT))
    page.reload(wait_until="networkidle")
    page.wait_for_selector("#network .addr", timeout=15000)
    if any("\u2022" in t for t in page.evaluate(JS_ADDR_TEXT)):
        seen.append("the shown state did not survive a reload")
    page.click("#nethead .hide-btn")  # back to hidden
    page.click("#network .cp >> nth=0")
    page.wait_for_timeout(200)
    if not page.locator("#network .cp .sr", has_text="Cop").count():
        seen.append("a copy button gave no feedback")
    # the Internet key figure jumps to the card
    page.evaluate("window.scrollTo(0, 0)")
    page.click("#cards .linkbtn")
    page.wait_for_timeout(700)
    top = page.evaluate("document.getElementById('network').getBoundingClientRect().top")
    if not -2 <= top < 200:
        seen.append(f"'details' did not scroll to the Network card (top {top})")
    # System tab: the full table, hidden too, no sideways scroll
    page.evaluate("location.hash = '#system'")
    page.wait_for_timeout(300)
    if not page.locator("#system .nettable .addr").count():
        seen.append("System tab: no address table")
    elif any(
        any(d in t for d in DOC_ADDR) for t in page.locator("#system .addr").all_inner_texts()
    ):
        seen.append("System tab: an address is visible while hidden")
    if page.evaluate(JS_SIDEWAYS):
        seen.append("System tab scrolls sideways")
    page.evaluate("location.hash = '#overview'")


def scenario_checks(url: str, scenario: str) -> list[str]:
    """The Overview of one demo scenario at desktop and phone width: the scene must draw cleanly."""
    problems: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width, scheme in ((1380, "dark"), (390, "light")):
            page = browser.new_page(viewport={"width": width, "height": 900}, color_scheme=scheme)
            seen: list[str] = []
            page.on(
                "console",
                lambda m, s=seen: m.type in ("error", "warning") and s.append("console: " + m.text),
            )
            page.on("pageerror", lambda e, s=seen: s.append(f"page error: {e}"))
            page.add_init_script(
                "document.addEventListener('securitypolicyviolation', e => console.error('CSP ' + e.violatedDirective))"
            )
            page.goto(url, wait_until="networkidle")
            page.wait_for_timeout(400)
            scene_checks(page, seen, scenario)
            diagnosis_checks(page, seen, scenario)
            network_checks(page, seen, scenario)
            if page.evaluate(JS_SIDEWAYS):
                seen.append("page scrolls sideways")
            problems += [f"{scenario} {width}px {scheme}: {x}" for x in seen]
            page.close()
        browser.close()
    return problems


def overview_checks(page, seen: list[str]) -> None:
    page.evaluate("location.hash = '#overview'")
    page.wait_for_selector("#gauges .gauge", timeout=15000)
    page.wait_for_selector("#spectrum .bar", timeout=15000)
    page.wait_for_timeout(300)
    if page.locator("#gauges .gauge").count() < 4:
        seen.append("Overview: fewer than 4 gauges")
    if page.locator("#spectrum .bar").count() < 10:
        seen.append("Overview: spectrum has fewer than 10 bars")
    seen.extend("Overview: " + x for x in page.evaluate(JS_OV_OVERLAP))
    scene_checks(page, seen)
    network_checks(page, seen)
    if page.locator("#timeline svg").count() != 1:
        seen.append("Overview: no timeline")
    if page.evaluate(JS_SIDEWAYS):
        seen.append("Overview scrolls sideways")
    for mode in ("snr", "errors", "power"):
        page.click(f"#specmodes [data-mode={mode}]")
        page.wait_for_timeout(150)
        if page.locator("#spectrum .bar").count() < 10:
            seen.append(f"Overview: spectrum empty in {mode} mode")
        seen.extend(f"Overview {mode}: " + x for x in page.evaluate(JS_OV_OVERLAP))
    page.focus("#spectrum svg")
    before = page.inner_text("#specread")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    if page.inner_text("#specread") == before:
        seen.append("Overview: ArrowRight did not move the spectrum selection")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    if not page.evaluate("location.hash").startswith(("#history", "#channels")):
        seen.append("Overview: Enter on a spectrum bar did not open its channel")
    page.evaluate("location.hash = '#overview'")


def history_checks(page, seen: list[str]) -> None:
    page.evaluate("localStorage.removeItem('rdkb.hmode'); location.hash = '#history'")
    page.wait_for_selector(".chart canvas", timeout=15000)
    page.wait_for_timeout(500)
    first = page.evaluate(JS_SERIES)[:3]
    if any(n != 4 or b < 1 for n, b in first):
        seen.append(
            f"Summary mode: expected 3 series + a filled band in the first 3 charts, got {first}"
        )
    page.evaluate("location.hash = '#history?ch=12'")
    page.wait_for_timeout(1500)
    if (
        page.evaluate(
            "document.querySelector('.chip[data-key=\"12\"]')?.getAttribute('aria-pressed')"
        )
        != "true"
    ):
        seen.append("#history?ch=12 did not press the chip of channel 12")
    if (
        page.evaluate(
            "document.querySelector('#hmode [data-mode=all]').getAttribute('aria-pressed')"
        )
        != "true"
    ):
        seen.append("#history?ch=12 did not switch to All channels")
    page.evaluate("localStorage.removeItem('rdkb.hmode')")


def check(url: str) -> list[str]:
    problems: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width, height in VIEWPORTS:
            for scheme in ("light", "dark"):
                tag = f"{width}px {scheme}"
                page = browser.new_page(
                    viewport={"width": width, "height": height}, color_scheme=scheme
                )
                seen: list[str] = []
                page.on(
                    "console",
                    lambda m, s=seen: (
                        m.type in ("error", "warning")
                        and "willReadFrequently" not in m.text  # our own getImageData probes
                        and s.append("console: " + m.text)
                    ),
                )
                page.on("pageerror", lambda e, s=seen: s.append(f"page error: {e}"))
                page.on("requestfailed", lambda r, s=seen: s.append("request failed: " + r.url))
                page.on(
                    "response",
                    lambda r, s=seen: r.status >= 400 and s.append(f"HTTP {r.status} {r.url}"),
                )
                page.add_init_script(
                    "document.addEventListener('securitypolicyviolation', e => console.error('CSP ' + e.violatedDirective))"
                )
                page.goto(url, wait_until="networkidle")
                page.wait_for_selector("#pill", timeout=15000)
                tab_checks(page, seen)
                overview_checks(page, seen)
                diagnosis_checks(page, seen, "ok")
                history_checks(page, seen)
                page.evaluate("location.hash = '#history'")
                page.wait_for_selector(".chart canvas", timeout=15000)
                # all-channels mode is the one with 18 lines per chart
                page.click("#hmode [data-mode=all]")
                page.wait_for_timeout(700)
                for label in ("1 h", "24 h", "7 d"):
                    page.click(f"#ranges button:text-is('{label}')")
                    page.wait_for_timeout(700)
                    seen.extend(f"[{label}] {x}" for x in page.evaluate(JS_LAYOUT))
                    if page.evaluate(JS_BLANK):
                        seen.append(f"[{label}] a chart canvas is blank")
                    if min(page.evaluate(JS_COLOURED)) < 200:
                        seen.append(f"[{label}] the channel lines are not drawn")
                    seen.extend(f"[{label}] {x}" for x in page.evaluate(JS_EQUAL_ROWS))
                    if label == "7 d" and page.evaluate(JS_RED) < 20:
                        seen.append("[7 d] the uncorrectable series is not visible")
                page.click(".chip >> nth=3")  # highlight one channel: the lines must stay drawn
                page.wait_for_timeout(300)
                if min(page.evaluate(JS_COLOURED)) < 50:
                    seen.append("highlighting a channel wiped the charts")
                page.click(".chip >> nth=3")
                page.evaluate("localStorage.removeItem('rdkb.hmode'); location.hash = '#channels'")
                page.wait_for_timeout(300)
                seen.extend(page.evaluate(JS_TD_BORDER))
                page.evaluate("location.hash = '#overview'")
                seen.extend(page.evaluate(JS_PILL))
                problems += [f"{tag}: {x}" for x in seen]
                page.close()
        browser.close()
    return problems


PREFIX = "/api/hassio_ingress/UiCheckToken123"  # what Home Assistant puts in front of an add-on


def start_prefix_proxy(target_port: int, port: int) -> ThreadingHTTPServer:
    """Stands in for HA's ingress proxy: serves only under PREFIX and strips it before forwarding
    (so an absolute /static/... or /api/... URL in the UI answers 404 here, like in Home Assistant)."""

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if not self.path.startswith(PREFIX + "/"):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            path = self.path[len(PREFIX) :]
            req = urllib.request.Request(  # noqa: S310
                f"http://127.0.0.1:{target_port}{path}",
                headers={"X-Ingress-Path": PREFIX, "X-Forwarded-Prefix": PREFIX},
            )
            try:
                r = urllib.request.urlopen(req, timeout=30)  # noqa: S310
            except urllib.error.HTTPError as e:
                r = e
            body = r.read()
            self.send_response(r.status)
            for k in ("Content-Type", "Content-Security-Policy", "Cache-Control"):
                if r.headers.get(k):
                    self.send_header(k, r.headers[k])
            self.send_header("Content-Length", str(len(body)))
            try:
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the browser left the page while it was loading

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def start_demo(
    port: int, scenario: str = "ok", ingress_port: int = 0
) -> tuple[subprocess.Popen, str]:
    cmd = [
        sys.executable, "-m", "rdkb_modem_exporter", "demo", "--port", str(port),
        "--days", "10" if scenario == "ok" else "2", "--scenario", scenario,
    ]  # fmt: skip
    if ingress_port:
        cmd += ["--ingress-port", str(ingress_port)]
    proc = subprocess.Popen(cmd)  # noqa: S603
    url = f"http://127.0.0.1:{port}/"
    for _ in range(120):
        try:
            urllib.request.urlopen(url + "healthz", timeout=1)  # noqa: S310
            break
        except OSError:
            time.sleep(0.5)
    return proc, url


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else None
    proc = None
    own = url is None
    if own:
        proc, url = start_demo(18080)
    try:
        problems = check(url)
    finally:
        if proc:
            proc.terminate()
    print(f"ui_check: main pass done, {len(problems)} problem(s)", flush=True)
    if own:  # every other demo scenario: the signal-path scene must hold up in each
        for i, scenario in enumerate(
            ("degraded", "outage", "first-poll", "router", "unknown", "ingress")
        ):
            proc, url = start_demo(18081 + i, scenario)
            try:
                time.sleep(2)  # the first live reading (or failed poll) of the scenario
                problems += scenario_checks(url, scenario)
            finally:
                proc.terminate()
    if own:  # the add-on's view: the whole UI behind an ingress path prefix, no absolute URLs
        proc, _ = start_demo(18090, "ok", ingress_port=18091)
        proxy = start_prefix_proxy(18091, 18092)
        try:
            problems += [f"[ingress prefix] {x}" for x in check(f"http://127.0.0.1:18092{PREFIX}/")]
        finally:
            proxy.shutdown()
            proc.terminate()
        print("ui_check: ingress prefix pass done", flush=True)
    for p in problems:
        print("FAIL", p)
    print("ui_check:", "FAILED" if problems else "ok")
    return 1 if problems else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(main())
