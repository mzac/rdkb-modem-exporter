"use strict";
/* Overview tab: "is this good?" gauges and the channel spectrum (flow diagram and timeline are
   added below). Pure SVG built with createElementNS, colours only through classes (the CSP forbids
   style attributes). Registers its hooks on window.RDKB (set by app.js). */
(function () {
  const R = window.RDKB, el = R.el, $ = (id) => document.getElementById(id);
  const NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs, parent, text) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }
  const BAND = { na: -1, good: 0, marginal: 1, bad: 2 };
  const worst = (list) => list.reduce((w, b) => (BAND[b] > BAND[w] ? b : w), "na");
  const bands = () => (R.state.thresholds && R.state.thresholds.bands) || null;
  const f1 = (v) => (v === null || v === undefined ? "n/a" : Number(v).toFixed(1));

  /* ================= gauges ================= */
  // zones of a gauge: [from, to, band] covering the domain
  function zonesTwoSided(d, g, m) {
    return [[d[0], m[0], "bad"], [m[0], g[0], "marginal"], [g[0], g[1], "good"], [g[1], m[1], "marginal"], [m[1], d[1], "bad"]];
  }
  function zonesMin(d, good, marg) { return [[d[0], marg, "bad"], [marg, good, "marginal"], [good, d[1], "good"]]; }
  function stats(vals) {
    const v = vals.filter((x) => x !== null && x !== undefined);
    return v.length ? { lo: Math.min(...v), hi: Math.max(...v), avg: v.reduce((a, b) => a + b, 0) / v.length } : null;
  }
  function gaugeDefs() {
    const b = bands(), c = R.state.current;
    if (!b || !c || !c.summary) return [];
    const ds = (c.downstream || []).filter((r) => r.locked !== false), us = (c.upstream || []).filter((r) => r.locked !== false && r.kind !== "ofdma");
    const qam = ds.filter((r) => r.kind !== "ofdm"), ofdm = ds.filter((r) => r.kind === "ofdm");
    const out = [];
    out.push({ id: "g-dspower", title: "Downstream power", unit: "dBmV", st: stats(ds.map((r) => r.power_dbmv)), domain: b.ds_power.domain,
      zones: zonesTwoSided(b.ds_power.domain, b.ds_power.good, b.ds_power.marginal), ticks: [b.ds_power.marginal[0], b.ds_power.good[0], b.ds_power.good[1], b.ds_power.marginal[1]],
      band: worst(ds.map((r) => r.power_band)), say: "Good range " + b.ds_power.good[0] + " to " + b.ds_power.good[1] });
    if (qam.length) out.push({ id: "g-snr", title: "Downstream SNR (SC-QAM)", unit: "dB", st: stats(qam.map((r) => r.snr_db)), domain: b.ds_snr_qam.domain,
      zones: zonesMin(b.ds_snr_qam.domain, b.ds_snr_qam.good_min, b.ds_snr_qam.marginal_min), ticks: [b.ds_snr_qam.marginal_min, b.ds_snr_qam.good_min],
      band: worst(qam.map((r) => r.snr_band)), say: "Good from " + b.ds_snr_qam.good_min });
    if (ofdm.length) out.push({ id: "g-mer", title: "Downstream MER (OFDM)", unit: "dB", st: stats(ofdm.map((r) => r.snr_db)), domain: b.ds_snr_ofdm.domain,
      zones: zonesMin(b.ds_snr_ofdm.domain, b.ds_snr_ofdm.good_min, b.ds_snr_ofdm.marginal_min), ticks: [b.ds_snr_ofdm.marginal_min, b.ds_snr_ofdm.good_min],
      band: worst(ofdm.map((r) => r.snr_band)), say: "Good from " + b.ds_snr_ofdm.good_min });
    if (us.length) out.push({ id: "g-uspower", title: "Upstream power", unit: "dBmV", st: stats(us.map((r) => r.power_dbmv)), domain: b.us_power.domain,
      zones: zonesTwoSided(b.us_power.domain, b.us_power.good, b.us_power.marginal), ticks: [b.us_power.marginal[0], b.us_power.good[0], b.us_power.good[1], b.us_power.marginal[1]],
      band: worst(us.map((r) => r.power_band)), say: "Good range " + b.us_power.good[0] + " to " + b.us_power.good[1] });
    const e = c.summary.errors && c.summary.errors["1h"];
    if (e && e.uncorrectable !== null) out.push({ id: "g-err", title: "Uncorrectable (1 h)", log: true, ratio: e.uncorrectable_ratio, n: e.uncorrectable, band: e.band,
      domain: [-9, -2], marg: Math.log10(b.error_ratio.marginal_min), bad: Math.log10(b.error_ratio.bad_min),
      say: "Good below " + b.error_ratio.marginal_min.toExponential(0).replace("e-", "e-") });
    return out;
  }
  function drawGauge(g, W) {
    const box = el("div", "gauge " + g.band); box.dataset.g = g.id;
    const lo = 6, hi = W - 6, H = 36;
    const x = (v) => lo + ((Math.min(Math.max(v, g.domain[0]), g.domain[1]) - g.domain[0]) / (g.domain[1] - g.domain[0])) * (hi - lo);
    let text, label;
    if (g.log) {
      text = R.int(g.n) + " · ratio " + (g.ratio === null ? "n/a" : g.ratio.toExponential(1));
      label = g.title + " " + text + ", " + R.bandWord[g.band];
    } else if (g.st) {
      text = f1(g.st.lo) + " .. " + f1(g.st.hi) + " " + g.unit;
      label = g.title + " " + text + ", " + R.bandWord[g.band] + ". " + g.say + ".";
    } else { text = "n/a"; label = g.title + " not available"; }
    box.setAttribute("role", "img"); box.setAttribute("aria-label", label);
    const head = el("div", "gh"); head.appendChild(el("span", "gt", g.title));
    const gv = el("span", "gv", text + " "); gv.appendChild(R.glyph(g.band)); gv.appendChild(R.sr(R.bandWord[g.band]));
    head.appendChild(gv); box.appendChild(head);
    const s = svg("svg", { class: "gs", width: W, height: H, viewBox: "0 0 " + W + " " + H }, box);
    let zones = g.zones, ticks = g.ticks, tickText = (v) => String(v), value = null;
    if (g.log) {
      const d = g.domain;
      zones = [[d[0], g.marg, "good"], [g.marg, g.bad, "marginal"], [g.bad, d[1], "bad"]];
      ticks = [g.marg, g.bad]; tickText = (v) => "1e" + v;
      if (g.ratio !== null && g.ratio > 0) value = Math.log10(g.ratio);
    }
    for (const [a, b, band] of zones) svg("rect", { class: "z " + band, x: x(a), y: 4, width: Math.max(0, x(b) - x(a)), height: 10 }, s);
    let last = -100;
    for (const t of ticks) {
      const tx = Math.min(Math.max(x(t), 12), W - 12);
      if (tx - last < 22) continue;  // never two labels on top of each other
      last = tx;
      svg("text", { class: "tk", x: tx, y: 31, "text-anchor": "middle" }, s, tickText(t));
    }
    if (g.log) {
      svg("text", { class: "tk", x: lo, y: 31, "text-anchor": "start" }, s, "0");
      // ratio 0 (or none) sits on the "0" stop at the left edge
      const px = value === null ? lo + 4 : x(value);
      svg("rect", { class: "span " + g.band, x: Math.max(lo, px - 3), y: 2, width: 6, height: 14, rx: 2 }, s);
    } else if (g.st) {
      const a = x(g.st.lo), b = x(g.st.hi);
      if (b - a < 4) svg("path", { class: "span " + g.band, d: "M" + (a + b) / 2 + " 1 l4 8 l-4 8 l-4 -8 z" }, s);
      else svg("rect", { class: "span " + g.band, x: a, y: 2, width: b - a, height: 14, rx: 2 }, s);
      svg("line", { class: "avg", x1: x(g.st.avg), x2: x(g.st.avg), y1: 0, y2: 18 }, s);
      if (g.st.lo < g.domain[0]) svg("text", { class: "clip", x: lo, y: 13 }, s, "◀");
      if (g.st.hi > g.domain[1]) svg("text", { class: "clip", x: hi - 8, y: 13 }, s, "▶");
    }
    box.addEventListener("click", () => R.go("#history"));
    return box;
  }
  function renderGauges() {
    const box = $("gauges"); if (!box) return;
    const defs = gaugeDefs();
    const W = Math.max(Math.floor(box.clientWidth) || 300, 180);
    box.replaceChildren();
    if (!defs.length) { box.appendChild(el("p", "muted", R.state.current && R.state.current.ts === null ? "Waiting for the first reading." : "No signal values yet.")); return; }
    for (const g of defs) box.appendChild(drawGauge(g, W));
  }

  /* ================= spectrum ================= */
  const spec = { mode: "power", sel: 0, bars: [], read: "" };
  const MARGIN = { l: 34, r: 8, t: 16, b: 22 };
  function niceStep(span, maxTicks) {
    const raw = span / Math.max(maxTicks, 1), p = Math.pow(10, Math.floor(Math.log10(raw)));
    for (const m of [1, 2, 5, 10]) if (m * p >= raw) return m * p;
    return 10 * p;
  }
  const chBand = (r) => (r.locked === false ? "bad" : worst([r.power_band, r.snr_band || "na"]));
  function barMhz(chs, up) {
    // width of one SC-QAM carrier in MHz
    if (up) return null;
    const f = chs.filter((c) => c.kind === "sc-qam" && c.frequency_hz).map((c) => c.frequency_hz / 1e6).sort((a, b) => a - b);
    let d = Infinity;
    for (let i = 1; i < f.length; i++) { const x = f[i] - f[i - 1]; if (x > 0.5 && x < d) d = x; }
    return d !== Infinity && d >= 7 ? 8 : 6;
  }
  function usMhz(c) {
    let sr = c.symbol_rate;
    if (!sr) return 6.4;
    if (sr < 100000) sr *= 1000;  // ksym/s
    return (sr * 1.25) / 1e6;
  }
  const asinh = (v) => Math.asinh(v);
  function specModel() {
    const c = R.state.current;
    if (!c || !c.summary) return null;
    const b = bands();
    return { c, b, ds: (c.downstream || []).slice().sort((a, b2) => (a.frequency_hz || 0) - (b2.frequency_hz || 0)), us: (c.upstream || []).slice().sort((a, b2) => (a.frequency_hz || 0) - (b2.frequency_hz || 0)) };
  }
  function drawSpectrum() {
    const box = $("spectrum"); if (!box) return;
    const m = specModel(), W = Math.max(Math.floor(box.clientWidth) || 320, 220);
    box.replaceChildren(); spec.bars = [];
    if (!m || !m.b) { box.appendChild(el("p", "muted", "Waiting for the first reading.")); return; }
    const H = W < 480 ? 180 : 220, plotW = W - MARGIN.l - MARGIN.r, plotH = H - MARGIN.t - MARGIN.b;
    const stackNarrow = W < 340;
    const root = svg("svg", { class: "spec", width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "group", tabindex: "0",
      "aria-label": "Channel spectrum: " + m.us.length + " upstream and " + m.ds.length + " downstream channels. The same data is in the Channels tab. Left and Right move between channels, Enter opens one." });
    box.appendChild(root);
    const errMode = spec.mode === "errors", snrMode = spec.mode === "snr";
    const usW = Math.max(90, Math.round(plotW * 0.22)), gap = 18;
    const panels = [
      { dir: "us", chs: m.us, x0: MARGIN.l, w: usW, title: "UPSTREAM" },
      { dir: "ds", chs: m.ds, x0: MARGIN.l + usW + gap, w: plotW - usW - gap, title: "DOWNSTREAM" },
    ];
    const y0 = MARGIN.t;
    const dom = (dir) => {
      if (dir === "us") return errMode ? null : snrMode ? null : m.b.us_power.domain;
      return errMode ? null : snrMode ? m.b.ds_snr_qam.domain : m.b.ds_power.domain;
    };
    const maxCor = Math.max(1, ...m.ds.map((r) => (r.d1h && r.d1h.corrected) || 0));
    for (const p of panels) {
      const g = svg("g", { class: "panel " + p.dir }, root);
      svg("text", { class: "pt", x: p.x0, y: 11 }, g, p.title);
      const withF = p.chs.filter((c) => c.frequency_hz);
      if (!withF.length) { svg("text", { class: "nodata", x: p.x0, y: y0 + 30 }, g, "no channels reported"); continue; }
      const fs = withF.map((c) => c.frequency_hz / 1e6);
      let fmin = Math.min(...fs), fmax = Math.max(...fs);
      const pad = Math.max(12, (fmax - fmin) * 0.05);
      fmin -= pad; fmax += pad;
      const sx = (f) => p.x0 + ((f - fmin) / (fmax - fmin)) * p.w;
      const d = dom(p.dir);
      const y = (v) => y0 + plotH - ((Math.min(Math.max(v, d[0]), d[1]) - d[0]) / (d[1] - d[0])) * plotH;
      // zone bands and y labels
      if (d) {
        let zones;
        if (p.dir === "us") zones = zonesTwoSided(d, m.b.us_power.good, m.b.us_power.marginal);
        else if (snrMode) zones = zonesMin(d, m.b.ds_snr_qam.good_min, m.b.ds_snr_qam.marginal_min);
        else zones = zonesTwoSided(d, m.b.ds_power.good, m.b.ds_power.marginal);
        for (const [a, b2, band] of zones) svg("rect", { class: "z " + band, x: p.x0, y: y(b2), width: p.w, height: Math.max(0, y(a) - y(b2)) }, g);
        let last = 1e9;
        const ticks = [...new Set(zones.flatMap((z) => [z[0], z[1]]))].filter((v) => v > d[0] && v < d[1]).sort((a, b2) => b2 - a);
        for (const t of ticks) { const ty = y(t); if (Math.abs(last - ty) < 11) continue; last = ty; svg("text", { class: "tk", x: p.x0 - 3, y: ty + 3, "text-anchor": "end" }, g, String(t)); }
      } else {
        svg("rect", { class: "z na", x: p.x0, y: y0, width: p.w, height: plotH }, g);
        if (errMode && p.dir === "ds") svg("text", { class: "tk", x: p.x0 - 3, y: y0 + 8, "text-anchor": "end" }, g, "more");
        if ((snrMode || errMode) && p.dir === "us")
          svg("text", { class: "nodata", x: p.x0 + 4, y: y0 + plotH / 2 }, g, snrMode ? "no upstream SNR reported" : "no upstream counters");
      }
      // x axis
      const step = niceStep(fmax - fmin, Math.max(2, Math.floor(p.w / 60)));
      for (let t = Math.ceil(fmin / step) * step; t <= fmax; t += step)
        svg("text", { class: "tk", x: sx(t), y: H - 6, "text-anchor": "middle" }, g, (Math.round(t * 10) / 10) + (t + step > fmax ? " MHz" : ""));
      const qamMhz = barMhz(p.chs, p.dir === "us");
      const bars = svg("g", { class: "bars", role: "list" }, g);
      for (const c of p.chs) {
        if (!c.frequency_hz) continue;
        const f = c.frequency_hz / 1e6, ofdm = c.kind === "ofdm" || c.kind === "ofdma";
        const mhz = p.dir === "us" ? usMhz(c) : qamMhz;
        const bw = ofdm ? 14 : Math.max(3, (mhz / (fmax - fmin)) * p.w - 1);
        const bx = sx(f) - bw / 2;
        const band = c.kind === "ofdma" ? (c.locked === false ? "bad" : "na") : chBand(c);
        let top;
        if (errMode) top = p.dir === "ds" ? y0 + plotH - (asinh((c.d1h && c.d1h.corrected) || 0) / asinh(maxCor)) * plotH : y0 + plotH;
        else if (snrMode) top = p.dir === "ds" ? y(c.snr_db === null ? d[0] : c.snr_db) : y0 + plotH;
        else top = y(c.power_dbmv === null ? d[0] : c.power_dbmv);
        const empty = (snrMode || errMode) && p.dir === "us";
        const bar = svg("g", { class: "bar " + band + (c.locked === false ? " nolock" : "") + (ofdm ? " blk" : ""), role: "listitem", "data-dir": p.dir, "data-ch": c.channel_id, "data-x": sx(f) }, bars);
        const label = (p.dir === "us" ? "Upstream" : "Downstream") + " channel " + c.channel_id + ", " + Math.round(f) + " MHz, " + (c.modulation || c.kind) +
          ", power " + f1(c.power_dbmv) + " dBmV " + R.bandWord[c.power_band] + (c.snr_db !== undefined ? ", SNR " + f1(c.snr_db) + " dB " + R.bandWord[c.snr_band || "na"] : "") + ", " + (c.locked === false ? "not locked" : "locked");
        bar.setAttribute("aria-label", label);
        const h = Math.max(2, y0 + plotH - top);
        const fill = svg("rect", { class: "fill", x: bx, y: y0 + plotH - h, width: bw, height: h }, bar);
        if (ofdm) { fill.classList.add("hatch"); if (p.dir === "ds" && !empty && h < plotH - 22) svg("text", { class: "ol", x: bx + bw / 2, y: y0 + plotH - h - 5, "text-anchor": "middle" }, bar, "OFDM"); }
        if (empty) fill.setAttribute("class", "fill empty");
        if (errMode && p.dir === "ds" && c.d1h && c.d1h.uncorrectable) {
          const uh = Math.max(2, (asinh(c.d1h.uncorrectable) / asinh(maxCor)) * plotH);
          svg("rect", { class: "unc", x: bx, y: y0 + plotH - uh, width: bw, height: uh }, bar);
        }
        if (snrMode && c.kind === "ofdm") for (const t of [m.b.ds_snr_ofdm.marginal_min, m.b.ds_snr_ofdm.good_min])
          svg("line", { class: "otick", x1: bx - 2, x2: bx + bw + 2, y1: y(t), y2: y(t) }, bar);
        const cap = c.locked === false ? "○" : band === "bad" ? "✖" : band === "marginal" ? "▲" : "";
        if (cap) svg("text", { class: "cap", x: bx + bw / 2, y: Math.max(y0 + 8, y0 + plotH - h - 2), "text-anchor": "middle" }, bar, cap);
        spec.bars.push({ node: bar, c, dir: p.dir, x: sx(f) });
        if (c.channel_id === (m.c.modem && m.c.modem.primary_downstream)) svg("text", { class: "prim", x: bx + bw / 2, y: H - 14, "text-anchor": "middle" }, bar, "P");
      }
      const hit = svg("rect", { class: "hit", fill: "transparent", x: p.x0, y: y0, width: p.w, height: plotH, "data-dir": p.dir }, g);
      const pick = (ev) => {
        const r = root.getBoundingClientRect(), px = ev.clientX - r.left;
        let best = -1, bd = 1e9;
        spec.bars.forEach((b, i) => { if (b.dir !== p.dir) return; const dx = Math.abs(b.x - px); if (dx < bd) { bd = dx; best = i; } });
        return best;
      };
      hit.addEventListener("pointermove", (ev) => { const i = pick(ev); if (i >= 0 && i !== spec.sel) select(i, false); });
      hit.addEventListener("click", (ev) => { const i = pick(ev); if (i >= 0) { select(i, false); openBar(spec.bars[i]); } });
    }
    // order for the keyboard: upstream then downstream, both by frequency (already the draw order)
    if (spec.sel >= spec.bars.length) spec.sel = 0;
    if (spec.bars.length) select(spec.sel, false);
    root.addEventListener("keydown", (ev) => {
      const n = spec.bars.length; if (!n) return;
      let i = spec.sel;
      if (ev.key === "ArrowRight") i = Math.min(n - 1, i + 1);
      else if (ev.key === "ArrowLeft") i = Math.max(0, i - 1);
      else if (ev.key === "Home") i = 0;
      else if (ev.key === "End") i = n - 1;
      else if (ev.key === "Enter") { ev.preventDefault(); openBar(spec.bars[i]); return; }
      else return;
      ev.preventDefault(); select(i, true);
    });
    const skipped = m.ds.concat(m.us).filter((c) => !c.frequency_hz).map((c) => c.channel_id);
    if (skipped.length) $("specnote").textContent = "Not drawn (no frequency): ch " + skipped.join(", ") + ".";
    else $("specnote").textContent = "";
  }
  function select(i, scroll) {
    spec.sel = i;
    spec.bars.forEach((b, j) => b.node.classList.toggle("on", j === i));
    const b = spec.bars[i]; if (!b) return;
    const c = b.c, w = R.bandWord;
    const d1 = c.d1h ? " · 1 h: " + R.int(c.d1h.corrected) + " corrected, " + R.int(c.d1h.uncorrectable) + " uncorrectable" : "";
    $("specread").textContent = (b.dir === "us" ? "Upstream " : "Downstream ") + "ch " + c.channel_id + " · " + (c.frequency_hz ? Math.round(c.frequency_hz / 1e5) / 10 + " MHz" : "n/a") + " · " + (c.modulation || c.kind) +
      " · power " + f1(c.power_dbmv) + " dBmV (" + w[c.power_band] + ")" + (b.dir === "ds" ? " · SNR " + f1(c.snr_db) + " dB (" + w[c.snr_band] + ")" : "") + d1 + " · " + (c.locked === false ? "not locked" : "locked");
    if (scroll && b.node.scrollIntoView) { /* the svg is small: nothing to scroll */ }
  }
  function openBar(b) {
    if (!b) return;
    R.go(b.dir === "ds" ? "#history?ch=" + b.c.channel_id : "#channels?ch=" + b.c.channel_id);
  }
  function buildSpectrumControls() {
    const modes = $("specmodes");
    if (!modes) return;
    for (const b of modes.children) b.addEventListener("click", () => {
      if (b.getAttribute("aria-disabled") === "true") return;
      spec.mode = b.dataset.mode;
      for (const x of modes.children) x.setAttribute("aria-pressed", x === b ? "true" : "false");
      drawSpectrum();
    });
  }
  function syncSpecModes() {
    const off = R.state.status && !R.state.status.config.history_enabled;
    const eb = document.querySelector('#specmodes [data-mode="errors"]');
    if (eb) { eb.setAttribute("aria-disabled", off ? "true" : "false"); eb.title = off ? "History is disabled: no codeword counts per hour" : ""; }
    if (off && spec.mode === "errors") spec.mode = "power";
  }


  /* ================= signal path: one illustrated SVG scene ================= */
  // Drawn in real pixels for the width at hand: a horizontal scene from 960 px, a vertical one below.
  // Colours and motion come from classes in app.css only (strict CSP); the tooltip is positioned through CSSOM.
  const ICON = window.RDKB_ICONS || {};
  const sp = { cur: null, M: null };
  const every = (s) => (s < 120 ? s + " s" : (s % 60 ? (s / 60).toFixed(1) : s / 60) + " min");
  const speed = (b) => (b >= 1e9 ? b / 1e9 + "G" : Math.round(b / 1e6) + "M");
  function icon(parent, name, x, y, size, cls) {
    return svg("path", { class: "ic" + (cls ? " " + cls : ""), d: ICON[name] || "", transform: "translate(" + x + "," + y + ") scale(" + size / 24 + ")", "aria-hidden": "true" }, parent);
  }
  function spDefs(root) {
    const d = svg("defs", {}, root);
    const lg = (id, a, b, x2, y2) => { const g = svg("linearGradient", { id, x1: 0, y1: 0, x2, y2 }, d); svg("stop", { offset: 0, class: a }, g); svg("stop", { offset: 1, class: b }, g); return g; };
    for (const b of ["good", "marginal", "bad", "na"]) {
      lg("spb-" + b, "st-" + b + "-a", "st-" + b + "-b", 1, 1);
      const r = svg("radialGradient", { id: "spg-" + b }, d);
      svg("stop", { offset: 0, class: "st-" + b + "-g" }, r); svg("stop", { offset: 1, class: "st-" + b + "-g0" }, r);
    }
    lg("sp-tile", "st-tile-a", "st-tile-b", 0, 1);
    lg("sp-face", "st-face-a", "st-face-b", 0, 1);
    lg("sp-shadow", "st-sh-a", "st-sh-b", 0, 1);
    lg("sp-sheath", "st-sheath-a", "st-sheath-b", 0, 1);
    lg("sp-metal", "st-metal-a", "st-metal-b", 0, 1);
    return d;
  }
  function tile(root, x, y, w, h, band) {
    const g = svg("g", { class: "tile " + band, transform: "translate(" + x + "," + y + ")" }, root);
    svg("rect", { class: "t-sh", x: 12, y: h - 12, width: w - 24, height: 22, rx: 11, fill: "url(#sp-shadow)" }, g);
    svg("rect", { class: "t-bg", x: 0, y: 0, width: w, height: h, rx: 14, fill: "url(#sp-tile)" }, g);
    svg("rect", { class: "t-hi", x: 0.5, y: 0.5, width: w - 1, height: h - 1, rx: 13.5 }, g);
    return g;
  }
  function badge(g, x, y, size, band, name) {
    svg("circle", { class: "b-glow", cx: x + size / 2, cy: y + size / 2 + 3, r: size * 0.95, fill: "url(#spg-" + band + ")" }, g);
    svg("rect", { class: "b-bg", x, y, width: size, height: size, rx: size * 0.3, fill: "url(#spb-" + band + ")" }, g);
    svg("rect", { class: "b-hi", x: x + 0.5, y: y + 0.5, width: size - 1, height: size - 1, rx: size * 0.3 - 0.5 }, g);
    const s = size * 0.6;
    icon(g, name, x + (size - s) / 2, y + (size - s) / 2, s, "b-ic");
  }
  function title(g, x, y, text, band, anchor) {
    const t = svg("text", { class: "sp-t", x, y, "text-anchor": anchor || "start" }, g, text + " ");
    svg("tspan", { class: "gl " + band }, t, R.GLYPH[band]);
    return t;
  }
  // the first variant that fits in maxW wins; the last one is kept when none does
  function fit(t, variants, maxW, tail) {
    for (const v of variants) {
      t.firstChild.nodeValue = v + (tail ? " " : "");
      if (!t.getComputedTextLength || t.getComputedTextLength() <= maxW) return v;
    }
    return variants[variants.length - 1];
  }
  function line(g, x, y, variants, maxW, anchor, cls) {
    const t = svg("text", { class: cls || "sp-l", x, y, "text-anchor": anchor || "start" }, g, "");
    t.appendChild(document.createTextNode(""));
    fit(t, [].concat(variants), maxW);
    return t;
  }
  function led(g, cx, cy, state, r) {
    const lit = state === "good" || state === "marginal" || state === "bad";
    if (lit) svg("circle", { class: "led-glow", cx, cy, r: r * 2.8, fill: "url(#spg-" + state + ")" }, g);
    const e = svg("g", { class: "led " + state }, g);
    if (state === "marginal") svg("path", { d: "M" + cx + " " + (cy - r - 1) + " l" + (r + 1) + " " + (2 * r + 1) + " h-" + (2 * r + 2) + " z" }, e);
    else if (state === "bad") svg("path", { class: "x", d: "M" + (cx - r) + " " + (cy - r) + " l" + 2 * r + " " + 2 * r + " M" + (cx + r) + " " + (cy - r) + " l-" + 2 * r + " " + 2 * r }, e);
    else svg("circle", { cx, cy, r: state === "off" ? r * 0.55 : r }, e);
    if (state === "good") svg("circle", { class: "spec-hi", cx: cx - r * 0.3, cy: cy - r * 0.35, r: r * 0.3 }, e);
    return e;
  }
  function face(g, x, y, w, h) {
    svg("rect", { class: "face", x, y, width: w, height: h, rx: 9, fill: "url(#sp-face)" }, g);
    svg("rect", { class: "face-hi", x: x + 0.5, y: y + 0.5, width: w - 1, height: h - 1, rx: 8.5 }, g);
  }

  /* ---- tooltip and "hot" (focusable, clickable) parts ---- */
  function tipShow(cx, lines, px, py) {
    const t = cx.tip; if (!t) return;
    t.replaceChildren();
    lines.filter(Boolean).forEach((l, i) => t.appendChild(el("div", i ? "" : "tt", l)));
    t.hidden = false;
    const bw = cx.box.clientWidth, tw = t.offsetWidth, th = t.offsetHeight;
    t.style.left = Math.max(4, Math.min(px + 14, bw - tw - 4)) + "px";
    t.style.top = (py + 18 + th > cx.box.clientHeight && py - th - 10 > 0 ? py - th - 10 : py + 18) + "px";
  }
  function tipHide(cx) { if (cx.tip) cx.tip.hidden = true; }
  function hot(g, o) {
    g.classList.add("sp-hot");
    g.dataset.k = o.k;
    const cx = sp.cur, hide = () => tipHide(cx);
    const rel = (ev) => { const r = cx.box.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    g.addEventListener("pointermove", (ev) => { const p = rel(ev); tipShow(cx, o.tip, p[0], p[1]); });
    g.addEventListener("pointerleave", hide);
    if (o.quiet) { g.setAttribute("aria-hidden", "true"); }
    else {
      g.setAttribute("tabindex", "0"); g.setAttribute("role", o.go ? "link" : "img"); g.setAttribute("aria-label", o.label || o.tip.filter(Boolean).join(". "));
      g.addEventListener("focus", () => { const r = cx.box.getBoundingClientRect(), b = g.getBoundingClientRect(); tipShow(cx, o.tip, b.left - r.left, b.bottom - r.top - 12); });
      g.addEventListener("blur", hide);
      g.addEventListener("keydown", (ev) => { if (o.go && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); o.go(); } else if (ev.key === "Escape") hide(); });
    }
    if (o.go) g.addEventListener("click", o.go);
    return g;
  }

  /* ---- what the scene says: one model for both layouts ---- */
  function spModel() {
    const c = R.state.current, st = R.state.status, p = st.poller || {}, cfg = st.config || {};
    const first = c.ts === null, m = c.modem || {}, s = c.summary || {}, w = R.bandWord;
    const failing = !!(p.circuit_open || p.consecutive_failures > 0);
    const old = !first && (failing || !!c.stale);
    const now = st.now || Math.floor(Date.now() / 1000), agoTs = (t) => (t ? R.ago(now - t) : "never");
    const byF = (a, b) => (a.frequency_hz || 0) - (b.frequency_hz || 0);
    const laneBand = (r, bands) => { if (r.locked === false) return "bad"; const b = worst(bands); return b === "na" ? (r.locked ? "good" : "na") : b; };
    const ds = (c.downstream || []).slice().sort(byF).map((r) => ({ r, dir: "ds", band: laneBand(r, [r.power_band, r.snr_band || "na"]), wide: r.kind === "ofdm", dead: r.locked === false, prim: r.channel_id === m.primary_downstream,
      tip: ["Downstream ch " + r.channel_id + (r.channel_id === m.primary_downstream ? " (primary)" : "") + " · " + R.mhz(r.frequency_hz) + " MHz" + (r.modulation ? " · " + r.modulation : ""),
        "power " + f1(r.power_dbmv) + " dBmV (" + w[r.power_band] + ") · " + (r.kind === "ofdm" ? "MER " : "SNR ") + f1(r.snr_db) + " dB (" + w[r.snr_band || "na"] + ")",
        r.locked === false ? "✖ not locked" : "locked" + (r.d1h ? " · last hour: " + R.int(r.d1h.corrected) + " corrected, " + R.int(r.d1h.uncorrectable) + " uncorrectable" : "")] }));
    const us = (c.upstream || []).slice().sort(byF).map((r) => ({ r, dir: "us", band: laneBand(r, [r.power_band]), wide: r.kind === "ofdma", dead: r.locked === false, prim: false,
      tip: ["Upstream ch " + r.channel_id + " · " + R.mhz(r.frequency_hz) + " MHz" + (r.modulation ? " · " + r.modulation : ""),
        "power " + f1(r.power_dbmv) + " dBmV (" + (r.power_band === "na" ? "not rated" : w[r.power_band]) + ")", r.locked === false ? "✖ not locked" : "locked"] }));
    const M = { first, failing, old, ds, us, c, st };
    // "WAN 203.0.•••.•• · gw 203.0.•••.•• · DNS 198.51.•••.••" (masked like everywhere else; empty when not shown)
    function lanLine() {
      const n = R.addr && R.addr.net(), l = n && n.lan; if (!l || !(l.cidr || l.ipv4)) return "";
      return "Gateway " + (l.cidr || l.ipv4) + (l.dhcp_server ? " · DHCP " + (/^[\d.]+$/.test(l.dhcp_server) ? R.addr.text(l.dhcp_server) : l.dhcp_server.toLowerCase()) : "");
    }
    function addrLine(mm) {
      const A = R.addr, n = A && A.net(); if (!n || !n.wan) return mm.wan_ipv4 ? "WAN address " + (A ? A.text(mm.wan_ipv4) : mm.wan_ipv4) : "";
      const w = n.wan, p = [];
      if (w.ipv4) p.push("WAN " + A.text(w.ipv4)); if (w.gateway_v4) p.push("gateway " + A.text(w.gateway_v4));
      if (w.dns_v4 && w.dns_v4.length) p.push("DNS " + w.dns_v4.map(A.text).join(", "));
      if (w.ipv6) p.push("IPv6 " + A.text(w.ipv6));
      return p.join(" · ");
    }
    const lost = (n, t) => (t ? t - n : 0);
    // provider
    const net = first ? "na" : m.internet_up === true ? "good" : m.internet_up === false ? "bad" : "na";
    const lastKnown = old ? " (last known)" : "";
    M.prov = { band: old ? "na" : net, line: first ? "no reading yet" : (m.internet_up === true ? "Internet active" : m.internet_up === false ? "Internet not active" : "Internet state unknown") + lastKnown,
      tip: ["Your provider's side of the cable", first ? "Nothing read yet." : "The modem reports: Internet " + (m.internet_status || "unknown") + (old ? " (last known)" : ""),
        addrLine(m), m.dhcp_lease_remaining_s ? "DHCP lease: " + R.dur(m.dhcp_lease_remaining_s) + " left" : ""] };
    // the two bundles
    const dsBad = lost(s.ds_locked, s.ds_total), usBad = lost(s.us_locked, s.us_total);
    const dsBand = first || old ? "na" : worst(ds.map((l) => l.band)), usBand = first || old ? "na" : worst(us.map((l) => l.band));
    const lk = (n, t) => (n ?? "?") + "/" + (t ?? "?");
    M.dsl = { band: dsBand, n: first ? "" : lk(s.ds_locked, s.ds_total) + " locked", more: first ? "" : old ? "last known" : dsBad ? dsBad + " not locked" : s.ds_snr_min != null ? "SNR ≥ " + f1(s.ds_snr_min) + " dB" : "",
      tip: ["Downstream: provider to modem", first ? "Nothing read yet." : lk(s.ds_locked, s.ds_total) + " channels locked" + (old ? " (last known)" : ""),
        first ? "" : "power " + f1(s.ds_power_min) + " .. " + f1(s.ds_power_max) + " dBmV · SNR " + f1(s.ds_snr_min) + " .. " + f1(s.ds_snr_max) + " dB", "One strand per channel; the thick ones are OFDM. Click for the table."] };
    M.usl = { band: usBand, n: first ? "" : lk(s.us_locked, s.us_total) + " locked", more: first ? "" : old ? "last known" : usBad ? usBad + " not locked" : s.us_power_min != null ? f1(s.us_power_min) + " .. " + f1(s.us_power_max) + " dBmV" : "",
      tip: ["Upstream: modem to provider", first ? "Nothing read yet." : lk(s.us_locked, s.us_total) + " channels locked" + (old ? " (last known)" : ""),
        first ? "" : "power " + f1(s.us_power_min) + " .. " + f1(s.us_power_max) + " dBmV", "One strand per channel; the thick one is OFDMA. Click for the table."] };
    // modem
    const reg = m.registration, steps = reg ? reg.steps : [];
    const next = steps.findIndex((x) => !x.complete);
    const lockLed = (n, t) => (first || old || !t ? "na" : n === t ? "good" : n ? "marginal" : "bad");
    const ports = c.extended && c.extended.lan && c.extended.lan.ports ? c.extended.lan.ports : null;
    const up = ports ? ports.filter((x) => x.up).length : 0;
    M.leds = [
      { t: "DS", s: lockLed(s.ds_locked, s.ds_total), say: "downstream " + lk(s.ds_locked, s.ds_total) + " locked" },
      { t: "US", s: lockLed(s.us_locked, s.us_total), say: "upstream " + lk(s.us_locked, s.us_total) + " locked" },
      { t: "NET", s: old ? "na" : net, say: "Internet " + (m.internet_status || "unknown") },
      { t: "LAN", s: first || old || !ports ? "na" : up ? "good" : "off", say: ports ? up + " of " + ports.length + " Ethernet ports linked" : "Ethernet ports not read" },
    ];
    M.steps = steps.map((x, i) => (old ? "na" : x.complete ? "good" : i === next ? "marginal" : "off"));
    const model = [m.vendor, m.model].filter(Boolean).join(" ") || m.product_type || "";
    M.modem = { band: first ? "na" : old ? (failing ? "bad" : "marginal") : reg ? (reg.registered ? "good" : "bad") : "na",
      l1: first ? "not read yet" : model || "model not reported",
      l2: failing && !first ? ["not answering · last seen " + R.stamp(c.ts), "not answering"] : first ? ["waiting for the first reading"] :
        [(reg ? "registered " + reg.complete + "/" + reg.total : "registration n/a") + (m.uptime_seconds != null ? " · up " + R.dur(m.uptime_seconds) : ""), reg ? "registered " + reg.complete + "/" + reg.total : "up " + R.dur(m.uptime_seconds)],
      regText: reg ? reg.complete + "/" + reg.total : "n/a",
      tip: ["Cable modem" + (model ? ": " + model : ""), m.firmware ? "firmware " + m.firmware : "",
        reg ? "Registration " + reg.complete + " of " + reg.total + " steps" + (next >= 0 ? " · now: " + steps[next].label + " (" + (steps[next].state || "not complete") + ")" : " complete") : "Registration steps not reported",
        m.uptime_seconds != null ? "up " + R.dur(m.uptime_seconds) : "", "The lights are drawn from the exporter's data, not copied from the device.", old ? "Showing the last good reading (" + R.stamp(c.ts) + ")." : ""] };
    // LAN
    const clients = c.extended && c.extended.connection_status ? c.extended.connection_status.lan_clients : null;
    M.ports = ports;
    M.mode = m.bridge_mode === true ? "bridge" : m.bridge_mode === false ? "router" : null;
    M.lan = { band: first || old || !ports ? "na" : up ? "good" : "marginal",
      line: [(ports ? up + " of " + ports.length + " ports linked" : "port status not read") + (clients != null ? " · " + R.plural(clients, "client") : "") + lastKnown, (ports ? up + " of " + ports.length + " ports linked" : "ports not read") + lastKnown, ports ? up + " of " + ports.length + " linked" : "ports not read"],
      tip: ["Your side: the Ethernet ports of the modem", ports ? ports.map((x) => "port " + x.port + ": " + (x.up ? (x.speed_bps ? speed(x.speed_bps) + "b/s" : "up") : "no link")).join(" · ") : "The LAN page is not read (extended stats off or not supported).",
        clients != null ? R.plural(clients, "client") + " connected" : "", lanLine(), M.mode === "bridge" ? "Bridge mode: the modem only passes traffic; your own router does the rest." : M.mode === "router" ? "Router mode: the gateway routes and serves Wi-Fi itself." : ""] };
    // exporter and its poll link
    const pband = first ? "na" : p.up === false || p.circuit_open ? "bad" : p.consecutive_failures ? (p.last_reason === "session_expired" ? "marginal" : "bad") : c.stale ? "marginal" : "good";
    M.poll = { band: pband, every: cfg.poll_interval,
      l1: failing ? "✖ " + R.failReason(p) : first ? "first read in progress" : "reads the status page every " + every(cfg.poll_interval),
      l1s: failing ? "✖ cannot read the modem" : first ? "first read in progress" : "read every " + every(cfg.poll_interval),
      l2: failing ? R.plural(p.consecutive_failures, "failed poll") + (p.failing_since ? " since " + R.stamp(p.failing_since) : "") : first ? "" : "last read " + agoTs(p.last_success) + (p.last_duration_s != null ? " · took " + f1(p.last_duration_s) + " s" : ""),
      tip: ["Exporter reads the modem's status page", failing ? "Failing: " + R.failReason(p) + (p.last_detail ? " (" + p.last_detail + ")" : "") : "last success " + agoTs(p.last_success),
        "every " + every(cfg.poll_interval) + (p.scrapes ? " · " + p.scrapes.success + " ok, " + p.scrapes.error + " failed since start" : ""), p.circuit_open ? "Paused: one try every few minutes until the modem answers." : ""] };
    M.exp = { band: first ? "na" : pband, line: ["v" + st.version + " · " + (failing ? "polling fails" : first ? "starting" : "polling ok"), "v" + st.version],
      tip: ["rdkb-modem-exporter v" + st.version, "session: " + cfg.session_mode, "last poll took " + f1(p.last_duration_s) + " s"] };
    // outputs
    const scraped = st.outputs && st.outputs.metrics_last_scrape, mq = st.mqtt || {};
    M.outs = [
      { k: "prom", ic: "chart-line", t: "Prometheus", band: scraped ? (now - scraped < 600 ? "good" : "marginal") : "na", s: scraped ? "scraped " + agoTs(scraped) : "not scraped yet", live: !!scraped && now - scraped < 600,
        tip: ["/metrics for Prometheus", scraped ? "last scrape " + agoTs(scraped) : "Nothing has scraped /metrics since the start.", cfg.web_auth_metrics ? "login required" : ""], go: () => { location.href = "metrics"; } },
      { k: "ha", ic: "home-automation", t: "Home Assistant", band: mq.enabled ? (mq.connected ? "good" : "bad") : "na", s: mq.enabled ? (mq.connected ? "MQTT connected" : "MQTT not connected") : "MQTT off", live: !!(mq.enabled && mq.connected),
        tip: ["Home Assistant through MQTT discovery", mq.enabled ? (mq.connected ? "connected to the broker" : "✖ not connected to the broker") + (mq.publish_errors ? " · " + mq.publish_errors + " publish errors" : "") : "Off: set MQTT_HOST to turn it on."], go: () => R.go("#system") },
      { k: "hist", ic: "database", t: "History", band: cfg.history_enabled ? "good" : "na", s: cfg.history_enabled ? cfg.retention_days + " d kept" + (st.db && st.db.size_bytes ? " · " + (st.db.size_bytes / 1048576).toFixed(1) + " MB" : "") : "off", live: !!cfg.history_enabled,
        tip: ["History in a local SQLite file", cfg.history_enabled ? "keeps " + cfg.retention_days + " days; charts and events come from it" : "Off (HISTORY_ENABLED=false): no charts, no events."], go: () => R.go("#history") },
      { k: "page", ic: "monitor-dashboard", t: "This page", band: "good", s: cfg.web_auth ? "login on" : "no login", live: true,
        tip: ["The web UI you are looking at", cfg.web_auth ? "Protected by a login." : "Open to anyone who can reach it (WEB_USERNAME / WEB_PASSWORD add a login)."], go: () => R.go("#about") },
    ];
    return M;
  }

  /* ---- the coax: one strand per channel, drawn along +x (rotated for the vertical scene) ---- */
  function drawCoax(root, M, x0, y0, L, vertical, spread) {
    const g = svg("g", { class: "coax", transform: "translate(" + x0 + "," + y0 + ")" + (vertical ? " rotate(90)" : "") }, root);
    const ghost = (n, dir) => Array.from({ length: n }, () => ({ dir, band: "na", wide: false, dead: false, ghost: true }));
    const ds = M.ds.length ? M.ds : ghost(8, "ds"), us = M.us.length ? M.us : ghost(3, "us");
    const lw = (l) => (l.wide ? 6 : l.dir === "us" ? 3.2 : 2.3), gapIn = 3, gapMid = 18;
    const total = ds.concat(us).reduce((a, l) => a + lw(l) + gapIn, 0) - 2 * gapIn + gapMid;
    const k = Math.min(1, spread / total);
    const j = Math.min(Math.max(L * 0.1, 16), 36), F = Math.min(Math.max(L * 0.22, 30), 90), q = 0.12;
    let cur = (-total * k) / 2;
    const lanes = [];
    for (const l of ds.concat(us)) {
      if (l === us[0]) cur += (gapMid - gapIn) * k;
      const wpx = lw(l) * k; l.s = cur + wpx / 2; l.w = Math.max(1.3, wpx); l.pitch = wpx + gapIn * k; cur += wpx + gapIn * k;
      lanes.push(l);
    }
    const n = (v) => Math.round(v * 10) / 10;
    const path = (s) => { const a = n(s * q); s = n(s); return "M0 " + a + "H" + n(j) + "C" + n(j + F / 2) + " " + a + " " + n(j + F / 2) + " " + s + " " + n(j + F) + " " + s + "H" + n(L - j - F) + "C" + n(L - j - F / 2) + " " + s + " " + n(L - j - F / 2) + " " + a + " " + n(L - j) + " " + a + "H" + n(L); };
    const half = (total * k) / 2 + 7;
    // the soft body of the bundle
    const top = path(-half), bot = "M" + n(L) + " " + n(half * q) + "H" + n(L - j) + "C" + n(L - j - F / 2) + " " + n(half * q) + " " + n(L - j - F / 2) + " " + n(half) + " " + n(L - j - F) + " " + n(half) + "H" + n(j + F) + "C" + n(j + F / 2) + " " + n(half) + " " + n(j + F / 2) + " " + n(half * q) + " " + n(j) + " " + n(half * q) + "H0";
    svg("path", { class: "tube", d: top + "L" + bot.slice(1) + "Z" }, g);
    const live = !M.old && !M.first;
    const lgr = svg("linearGradient", { id: "sp-lane", gradientUnits: "userSpaceOnUse", x1: 0, y1: 0, x2: n(L), y2: 0 }, root.querySelector("defs"));
    svg("stop", { offset: 0, class: "st-good-b" }, lgr); svg("stop", { offset: 0.5, class: "st-good-a" }, lgr); svg("stop", { offset: 1, class: "st-good-b" }, lgr);
    const gl = svg("g", { class: "lanes" }, g), gp = svg("g", { class: "pulses", "aria-hidden": "true" }, g), gm = svg("g", { class: "marks", "aria-hidden": "true" }, g), gh = svg("g", { class: "hits" }, g);
    let nb = 0;
    lanes.forEach((l, i) => {
      const d = path(l.s), cls = "lane " + l.band + (l.dead ? " dead" : "") + (l.wide ? " wide" : "") + (l.ghost ? " ghost" : "");
      const ln = svg("path", { class: cls, d, "stroke-width": n(l.w) }, gl);
      if (l.band === "good" && live) { ln.classList.add("gr"); ln.setAttribute("stroke", "url(#sp-lane)"); }
      if (live && !l.dead) svg("path", { class: "pulse " + (l.dir === "ds" ? "fwd" : "rev") + " d" + ((i * 3) % 7) + (l.band === "marginal" ? " slow" : ""), d, "stroke-width": n(Math.max(1.6, l.w)) }, gp);
      const mid = L / 2;
      const mark = (ch, cls2) => { const tx = n(mid - 30 + (nb++ % 5) * 15), t = svg("text", { class: "lm " + cls2, x: tx, y: n(l.s + 3), "text-anchor": "middle" }, gm, ch); if (vertical) t.setAttribute("transform", "rotate(-90 " + tx + " " + n(l.s) + ")"); };
      if (!l.ghost && (l.dead || (l.band === "bad" && live))) mark("✖", "bad"); else if (!l.ghost && l.band === "marginal" && live) mark("▲", "marginal");
      if (l.prim) {
        const tx = n(j + F + 8), ty = n(-half - 3);
        svg("path", { class: "pl", d: "M" + tx + " " + n(l.s) + "V" + n(ty + 3) }, gm);
        svg("circle", { class: "pd", cx: tx, cy: n(l.s), r: 2.2 }, gm);
        const t = svg("text", { class: "lm prim", x: tx, y: ty, "text-anchor": "middle" }, gm, "P");
        if (vertical) t.setAttribute("transform", "rotate(-90 " + tx + " " + n(ty - 3) + ")");
      }
      if (!l.ghost) {
        const h = svg("path", { class: "hit", d, "stroke-width": n(Math.max(4, l.pitch)) }, gh);
        hot(h, { k: l.dir + l.r.channel_id, tip: l.tip, quiet: true, go: () => R.go(l.dir === "ds" ? "#history?ch=" + l.r.channel_id : "#channels?ch=" + l.r.channel_id) });
      }
    });
    // cable jacket and F connectors at both ends
    const hh = half * q + 5;
    for (const end of [0, 1]) {
      const e = svg("g", { class: "end", transform: end ? "translate(" + n(L) + ",0) scale(-1,1)" : "" }, g);
      svg("rect", { class: "sheath", x: 9, y: n(-hh), width: n(j - 3), height: n(2 * hh), rx: 4, fill: "url(#sp-sheath)" }, e);
      svg("rect", { class: "metal", x: -2, y: n(-hh - 2.5), width: 12, height: n(2 * hh + 5), rx: 2.5, fill: "url(#sp-metal)" }, e);
      svg("path", { class: "nut", d: "M2 " + n(-hh - 2.5) + "V" + n(hh + 2.5) + "M6 " + n(-hh - 2.5) + "V" + n(hh + 2.5) }, e);
    }
    return { half: (total * k) / 2 };
  }

  function link(root, d, cls, live, rev) {
    const g = svg("g", { class: "lk " + cls, "aria-hidden": "true" }, root);
    svg("path", { class: "lk-b", d }, g);
    if (live) svg("path", { class: "pulse " + (rev ? "rev" : "fwd") + " lkp", d }, g);
    return g;
  }

  function stationProvider(root, M, x, y, w, h) {
    const g = tile(root, x, y, w, h, M.prov.band);
    badge(g, 12, (h - 44) / 2, 44, M.prov.band, "server-network");
    title(g, 66, h / 2 - 5, "Provider", M.prov.band);
    line(g, 66, h / 2 + 13, [M.prov.line, M.prov.line.replace("Internet ", ""), M.prov.line.replace(/ \(.*/, "")], w - 74);
    return hot(g, { k: "prov", tip: M.prov.tip, label: "Provider: " + M.prov.line + ", " + R.bandWord[M.prov.band], go: () => R.go("#system") });
  }
  function stationModem(root, M, x, y, w, h) {
    const g = tile(root, x, y, w, h, M.modem.band), mo = M.modem;
    badge(g, 12, 12, 44, mo.band, "router-network");
    title(g, 66, 30, "Modem", mo.band);
    line(g, 66, 48, [mo.l1], w - 74);
    const fx = 12, fy = 68, fw = w - 24, fh = 66;
    face(g, fx, fy, fw, fh);
    M.leds.forEach((l, i) => {
      const cx = fx + ((i + 0.5) * fw) / 4;
      led(g, cx, fy + 17, l.s, 5);
      svg("text", { class: "sp-f", x: cx, y: fy + 36, "text-anchor": "middle" }, g, l.t);
    });
    svg("path", { class: "face-div", d: "M" + (fx + 10) + " " + (fy + 43.5) + "H" + (fx + fw - 10) }, g);
    svg("text", { class: "sp-f", x: fx + 12, y: fy + 58 }, g, "REG");
    const n = M.steps.length || 7, gap = Math.min(15, (fw - 100) / n);
    for (let i = 0; i < n; i++) led(g, fx + 46 + i * gap, fy + 55, M.steps.length ? M.steps[i] : "na", 3.4).classList.add("step");
    svg("text", { class: "sp-f", x: fx + fw - 12, y: fy + 58, "text-anchor": "end" }, g, mo.regText);
    line(g, 14, h - 14, mo.l2, w - 28);
    const leds = M.leds.map((l) => l.t + ": " + l.say).join(", ");
    return hot(g, { k: "modem", tip: mo.tip.slice(0, 4).concat([M.leds.map((l) => l.t + " " + (l.s === "na" ? "?" : l.s === "off" ? "off" : R.bandWord[l.s])).join(" · ")], mo.tip.slice(4)),
      label: "Modem " + mo.l1 + ", " + R.bandWord[mo.band] + ". " + mo.l2[0] + ". Lights: " + leds + ".", go: () => R.go("#system") });
  }
  function stationLan(root, M, x, y, w, h) {
    const g = tile(root, x, y, w, h, M.lan.band);
    badge(g, 12, 12, 44, M.lan.band, "lan");
    title(g, 66, 30, "Your network", M.lan.band);
    line(g, 66, 48, M.lan.line, w - 74);
    const fx = 12, fy = 68, fw = w - 24, fh = h - 80;
    face(g, fx, fy, fw, fh);
    const ports = M.ports || [null, null, null, null], sw = fw / ports.length, is = Math.min(26, sw - 8);
    ports.forEach((pt, i) => {
      const cx = fx + (i + 0.5) * sw, st = !pt ? "na" : M.old ? "na" : pt.up ? "good" : "off";
      if (st === "good") svg("circle", { class: "led-glow", cx, cy: fy + 8 + is / 2, r: is * 0.95, fill: "url(#spg-good)" }, g);
      icon(g, "ethernet", cx - is / 2, fy + 8, is, "jack " + st);
      svg("text", { class: "sp-f" + (st === "good" ? " on" : ""), x: cx, y: fy + fh - 8, "text-anchor": "middle" }, g, !pt ? "?" : pt.up ? (pt.speed_bps ? speed(pt.speed_bps) : "up") : "off");
    });
    return hot(g, { k: "lan", tip: M.lan.tip, label: "Your network: " + M.lan.tip.slice(1).filter(Boolean).join(". "), go: () => R.go("#system") });
  }
  function stationExporter(root, M, x, y, w, h) {
    const g = tile(root, x, y, w, h, M.exp.band);
    badge(g, 12, (h - 44) / 2, 44, M.exp.band, "pulse");
    title(g, 66, h / 2 - 5, "Exporter", M.exp.band);
    line(g, 66, h / 2 + 13, M.exp.line, w - 74);
    return hot(g, { k: "exp", tip: M.exp.tip, label: "Exporter " + M.exp.line[0] + ", " + R.bandWord[M.exp.band], go: () => R.go("#system") });
  }
  function outPill(root, o, x, y, w, h) {
    const g = svg("g", { class: "tile pill-t " + o.band, transform: "translate(" + x + "," + y + ")" }, root);
    svg("rect", { class: "t-bg", x: 0, y: 0, width: w, height: h, rx: h / 2, fill: "url(#sp-tile)" }, g);
    svg("rect", { class: "t-hi", x: 0.5, y: 0.5, width: w - 1, height: h - 1, rx: h / 2 - 0.5 }, g);
    badge(g, 5, 5, h - 10, o.band, o.ic);
    const t = svg("text", { class: "sp-t low", x: h + 4, y: h / 2 + 4 }, g, o.t);
    const used = t.getComputedTextLength ? t.getComputedTextLength() : 90;
    const s = svg("text", { class: "sp-l", x: w - 14, y: h / 2 + 4, "text-anchor": "end" }, g, "");
    s.appendChild(document.createTextNode(""));
    fit(s, [o.s, o.s.replace(/^MQTT /, "").replace(/ · .*/, "")], w - h - used - 40, true);
    svg("tspan", { class: "gl " + o.band }, s, R.GLYPH[o.band]);
    return hot(g, { k: o.k, tip: o.tip, label: o.t + ": " + o.s + ", " + R.bandWord[o.band], go: o.go });
  }
  function bundleLabel(root, M, which, x, y, anchor, maxW, stacked) {
    const b = which === "ds" ? M.dsl : M.usl, arrow = which === "ds" ? "▼ " : "▲ ", name = which === "ds" ? "Downstream" : "Upstream";
    const g = svg("g", { class: "bl " + b.band }, root);
    if (stacked) {
      title(g, x, y, arrow + name, b.band, anchor);
      if (b.n) line(g, x, y + 16, [b.n], maxW, anchor);
      if (b.more) line(g, x, y + 32, [b.more], maxW, anchor);
    } else {
      const t = title(g, x, y, "", b.band, anchor);
      fit(t, [arrow + name + " " + b.n + (b.more ? " · " + b.more : ""), arrow + name + " " + b.n, arrow + b.n], maxW - 16, true);
    }
    const bb = g.getBBox ? g.getBBox() : { x, y: y - 12, width: 10, height: 16 };
    g.prepend(svg("rect", { class: "pad", x: bb.x - 6, y: bb.y - 3, width: bb.width + 12, height: bb.height + 6, rx: 6 }));
    return hot(g, { k: which, tip: b.tip, label: name + " " + b.n + ", " + R.bandWord[b.band] + (b.more ? ", " + b.more : ""), go: () => R.go("#channels") });
  }
  function modePill(root, M, cx, cy) {
    if (!M.mode) return;
    const g = svg("g", { class: "mode" }, root), txt = M.mode === "bridge" ? "BRIDGE MODE" : "ROUTER MODE";
    const r = svg("rect", { x: cx - 48, y: cy - 10, width: 96, height: 20, rx: 10 }, g);
    const t = svg("text", { class: "sp-f", x: cx, y: cy + 3.5, "text-anchor": "middle" }, g, txt);
    const tw = t.getComputedTextLength ? t.getComputedTextLength() + 22 : 96;
    r.setAttribute("x", cx - tw / 2); r.setAttribute("width", tw);
    hot(g, { k: "mode", tip: [M.mode === "bridge" ? "Bridge mode" : "Router mode", M.mode === "bridge" ? "The modem only passes traffic: your own router does routing and Wi-Fi." : "The gateway routes, hands out addresses and serves Wi-Fi itself."] });
  }
  function legend(root, x, y, w) {
    const g = svg("g", { class: "lg", "aria-hidden": "true" }, root);
    const items = [["lane good", "good"], ["lane marginal", "marginal ▲"], ["lane bad", "bad ✖"], ["lane bad dead", "not locked"], ["lane good wide", "OFDM / OFDMA"]];
    let cx = x, cy = y;
    for (const [cls, text] of items) {
      const t = svg("text", { class: "sp-s", x: cx + 26, y: cy + 3 }, g, text), tw = t.getComputedTextLength ? t.getComputedTextLength() : 60;
      if (cx > x && cx + 26 + tw > x + w) { cx = x; cy += 18; t.setAttribute("x", cx + 26); t.setAttribute("y", cy + 3); }
      svg("path", { class: cls, d: "M" + cx + " " + cy + "h20", "stroke-width": cls.includes("wide") ? 6 : 2.6 }, g);
      cx += 26 + tw + 16;
    }
    svg("text", { class: "sp-s", x, y: cy + 21 }, g, "P = primary channel · each strand is one channel");
    return cy + 26;
  }

  function renderFlow() {
    const box = $("flow"); if (!box) return;
    const c = R.state.current, st = R.state.status;
    if (!c || !st) { box.replaceChildren(el("p", "muted", "Waiting for the first reading.")); return; }
    const focused = document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.k : null;
    const M = spModel();
    const W = Math.max(Math.floor(box.clientWidth) || 320, 300), wide = W >= 960, Wd = wide ? W : Math.min(W, 460);
    box.replaceChildren(); sp.cur = { box, tip: null }; sp.M = M;
    const flowCx = sp.cur;
    const root = svg("svg", { class: "sp " + (wide ? "wide" : "tall") + (M.old ? " old" : "") + (M.first ? " first" : "") + (document.hidden ? " paused" : ""), width: Wd, height: 10, role: "group",
      "aria-label": "Signal path from the provider through the modem to your network, and from the exporter to its outputs. " + (R.state.assessed ? R.state.assessed.say : "") }, box);
    spDefs(root);
    const pollLive = !M.first && !M.failing, lanLive = !M.old && !M.first && M.lan.band === "good";
    let H;
    if (wide) {
      const yc = 110, pw = 176, mw = 224, mh = 174, lw = 224, lh = 142, free = W - 12 - pw - mw - lw, cl = Math.round(free * 0.6);
      const mx0 = 6 + pw + cl, mx = mx0 + mw / 2, lx0 = W - 6 - lw;
      const cx = drawCoax(root, M, 6 + pw + 1, yc, cl - 2, false, 136);
      link(root, "M" + (mx0 + mw) + " " + yc + "H" + lx0, "eth " + (lanLive ? "good" : "na"), lanLive, false);
      link(root, "M" + (mx0 + mw) + " " + (yc + 7) + "H" + lx0, "eth eth2 " + (lanLive ? "good" : "na"), lanLive, true);
      const ey = 258, eh = 72, ecy = ey + eh / 2;
      link(root, "M" + mx + " " + (yc + mh / 2) + "V" + ey, "poll " + M.poll.band, pollLive, false);
      const ox = mx0 + mw + 56, ow = Math.min(360, W - 6 - ox), oh = 34;
      M.outs.forEach((o, i) => { const oy = ecy - 77 + i * 40 + oh / 2; link(root, "M" + (mx0 + mw) + " " + ecy + "C" + (ox - 22) + " " + ecy + " " + (mx0 + mw + 22) + " " + oy + " " + ox + " " + oy, "out " + o.band, o.live && !M.first, false); });
      stationProvider(root, M, 6, yc - 38, pw, 76);
      stationModem(root, M, mx0, yc - mh / 2, mw, mh);
      stationLan(root, M, lx0, yc - lh / 2, lw, lh);
      stationExporter(root, M, mx0, ey, mw, eh);
      M.outs.forEach((o, i) => outPill(root, o, ox, ecy - 77 + i * 40, ow, oh));
      bundleLabel(root, M, "ds", 6 + pw + cl / 2, yc - cx.half - 14, "middle", cl + 60, false);
      bundleLabel(root, M, "us", 6 + pw + cl / 2, yc + cx.half + 24, "middle", cl + 60, false);
      modePill(root, M, (mx0 + mw + lx0) / 2, yc - 20);
      const pg = svg("g", { class: "pl-t " + M.poll.band }, root);
      line(pg, mx - 14, 226, [M.poll.l1, M.poll.l1s], mx - 30, "end", "sp-l strong");
      if (M.poll.l2) line(pg, mx - 14, 242, [M.poll.l2, M.poll.l2.replace(/ · .*/, "").replace(/ since .*/, "")], mx - 30, "end");
      hot(pg, { k: "poll", tip: M.poll.tip, label: M.poll.l1 + ". " + M.poll.l2, go: () => R.go("#system") });
      legend(root, 10, 304, mx0 - 40);
      H = 378;
    } else {
      const rail = 72, tw = Wd, cy0 = 78, cl = 160;
      const cx = drawCoax(root, M, rail, cy0, cl, true, 104);
      const my = cy0 + cl + 2, mh = 174, ly = my + mh + 46, lh = 142, ey = ly + lh + 58, eh = 72;
      link(root, "M" + (rail - 4) + " " + (my + mh) + "V" + ly, "eth " + (lanLive ? "good" : "na"), lanLive, false);
      link(root, "M" + (rail + 4) + " " + (my + mh) + "V" + ly, "eth eth2 " + (lanLive ? "good" : "na"), lanLive, true);
      link(root, "M" + rail + " " + (ly + lh) + "V" + ey, "poll " + M.poll.band, pollLive, false);
      const oy0 = ey + eh + 12;
      M.outs.forEach((o, i) => { const oy = oy0 + i * 40 + 17; link(root, "M24 " + (ey + eh) + "V" + (oy - 10) + "Q24 " + oy + " 34 " + oy + "H46", "out " + o.band, o.live && !M.first, false); });
      stationProvider(root, M, 0, 0, tw, 76);
      stationModem(root, M, 0, my, tw, mh);
      stationLan(root, M, 0, ly, tw, lh);
      stationExporter(root, M, 0, ey, tw, eh);
      M.outs.forEach((o, i) => outPill(root, o, 46, oy0 + i * 40, tw - 46, 34));
      const lx = rail + cx.half + 22, lwid = tw - lx - 4;
      bundleLabel(root, M, "ds", lx, cy0 + 40, "start", lwid, true);
      bundleLabel(root, M, "us", lx, cy0 + 104, "start", lwid, true);
      modePill(root, M, rail + 80, my + mh + 23);
      const pg = svg("g", { class: "pl-t " + M.poll.band }, root);
      line(pg, rail + 16, ly + lh + 25, [M.poll.l1, M.poll.l1s], tw - rail - 20, "start", "sp-l strong");
      if (M.poll.l2) line(pg, rail + 16, ly + lh + 41, [M.poll.l2, M.poll.l2.replace(/ · .*/, "").replace(/ since .*/, "")], tw - rail - 20, "start");
      hot(pg, { k: "poll", tip: M.poll.tip, label: M.poll.l1 + ". " + M.poll.l2, go: () => R.go("#system") });
      H = legend(root, 4, oy0 + 4 * 40 + 14, tw - 8) + 4;
    }
    root.setAttribute("height", H); root.setAttribute("viewBox", "0 0 " + Wd + " " + H);
    flowCx.tip = el("div", "sp-tip"); flowCx.tip.hidden = true; flowCx.tip.setAttribute("role", "tooltip"); box.appendChild(flowCx.tip);
    if (focused) { const f = box.querySelector('[data-k="' + focused + '"]'); if (f && f.focus) f.focus({ preventScroll: true }); }
  }
  R.renderFlow = renderFlow;
  /* ================= rear panel: the ports on the back, lit from the same data ================= */
  // Our own stylised drawing, not a picture of any device. The XB7 layout is confirmed (an upright
  // tower: pairing button, 2 phone jacks, 2 x 2 Ethernet with port 4 multi-gigabit, cable connector and
  // power jack); port states come from what the modem's pages report. Unknown models get a generic
  // horizontal panel built from the number of Ethernet ports the modem reports.
  const REAR_LAYOUTS = [
    { match: /XB7|CGM4331|TG4482/i, name: "XB7", eth: 4, mgig: [4], tel: 2, usb: 0, tower: true },
  ];
  function rearLayout(m, ports) {
    const id = [m.product_type, m.model].filter(Boolean).join(" ");
    const known = id && REAR_LAYOUTS.find((l) => l.match.test(id));
    if (known) return { ...known, eth: ports ? Math.max(ports.length, known.eth) : known.eth, generic: false };
    return { name: "", eth: ports ? ports.length : 4, mgig: [], tel: 0, usb: 0, generic: true };
  }
  function rearNote(L, M) {
    const note = $("rearnote");
    if (note) note.textContent = (M.mode === "bridge" ? "Bridge mode: the Ethernet ports pass the provider's connection straight through to your own router. " : M.mode === "router" ? "Router mode: the Ethernet ports are on the gateway's own network. " : "") +
      (L.generic ? "Generic drawing from the " + L.eth + " Ethernet ports " + (M.ports ? "the modem reports" : "most gateways have") + "; the real back may look different." : L.tower ? "Drawing of the " + L.name + " back as seen from behind (a tower: ports as on the real device). The lights come from the data, not from the real LEDs; the round button at the top is only drawn." : "Drawing for the " + L.name + ": the port order is approximate, the lights come from the data.") +
      (M.ports ? "" : " Ethernet link states are not read (extended stats off or not supported).");
  }
  // The XB7 is an upright tower: seen from behind, a tall panel (own vector drawing, not a picture of the
  // device): a pairing button (drawn only, never a control), two telephone jacks, a 2 x 2 block of Ethernet
  // ports (port 4 multi-gigabit), then the cable connector and the power jack side by side.
  function renderRearTower(box, c, M, L) {
    const PW = 300, H = 440, W = Math.max(Math.floor(box.clientWidth) || 300, 240), z = Math.min(W, 300) / PW;
    const root = svg("svg", { class: "sp rear tower", width: Math.floor(PW * z), height: Math.floor(H * z), viewBox: "0 0 " + PW + " " + H, role: "group",
      "aria-label": "Rear panel of the modem (" + L.name + "): the pairing button (a drawing only), " + L.tel + " telephone ports, " + L.eth + " Ethernet ports, the cable connector and the power jack." }, box);
    svg("rect", { class: "t-sh", x: 24, y: H - 24, width: PW - 48, height: 22, rx: 11, fill: "url(#sp-shadow)" }, root);
    svg("rect", { class: "plate", x: 20.5, y: 2.5, width: PW - 41, height: H - 16, rx: 34, fill: "url(#sp-face)" }, root);
    svg("rect", { class: "face-hi", x: 21.5, y: 3.5, width: PW - 43, height: H - 18, rx: 33 }, root);
    const cap = (g, x, y, t, on) => svg("text", { class: "sp-f" + (on ? " on" : ""), x, y, "text-anchor": "middle" }, g, t);
    const jack = (g, cx, cy, s, n) => {
      svg("rect", { class: "rj-bz", x: cx - 19 * s, y: cy - 16 * s, width: 38 * s, height: 32 * s, rx: 4 }, g);
      svg("path", { class: "rj-cv", d: "M" + (cx - 14 * s) + " " + (cy - 10 * s) + "h" + 28 * s + "v" + 14 * s + "h-" + 6 * s + "v" + 6 * s + "h-" + 16 * s + "v-" + 6 * s + "h-" + 6 * s + "z" }, g);
      for (let i = 0; i < n; i++) svg("path", { class: "rj-pin", d: "M" + (cx - ((n - 1) * 3 * s) / 2 + i * 3 * s) + " " + (cy - 10 * s) + "v" + 5 * s }, g);
    };
    // 1. the pairing button: a passive shape, not focusable, not described as something to press
    const pb = svg("g", { class: "decor pairbtn", "aria-hidden": "true" }, root);
    svg("circle", { class: "pairring", cx: 150, cy: 50, r: 27 }, pb); svg("circle", { class: "pairface", cx: 150, cy: 50, r: 20 }, pb);
    svg("path", { class: "pairglyph", d: "M141 47h14l-4-4M159 53h-14l4 4" }, pb);
    cap(root, 150, 96, L.name);
    // 2. telephone jacks (no state: the pages say nothing about them)
    svg("rect", { class: "tframe", x: 44, y: 112, width: 212, height: 58, rx: 8 }, root);
    svg("path", { class: "decor dia", d: "M150 135l7 7-7 7-7-7z" }, root);
    [0, 1].forEach((i) => {
      const cx = i ? 216 : 84, g = svg("g", { class: "port tel na" }, root);
      svg("rect", { class: "pad", x: cx - 30, y: 118, width: 60, height: 46, rx: 8 }, g);
      jack(g, cx, 141, 1.05, 4);
      cap(root, i ? 180 : 120, 146, String(i + 1));
      hot(g, { k: "tel" + (i + 1), tip: ["Telephone port " + (i + 1), "The modem's pages say nothing about this port, so it is drawn without a state."] });
    });
    // 3. Ethernet 2 x 2
    svg("rect", { class: "eframe", x: 44, y: 184, width: 212, height: 160, rx: 8 }, root);
    svg("path", { class: "decor tri", d: "M150 246l8 14h-16z" }, root);
    const es = 1.15;
    for (let i = 0; i < L.eth && i < 4; i++) {
      const pt = M.ports ? M.ports.find((q) => q.port === i + 1) || M.ports[i] : null, mg = L.mgig.includes(i + 1);
      const cx = i % 2 ? 216 : 84, cy = i < 2 ? 218 : 296;
      const state = !pt || M.old || M.first ? "na" : pt.up ? "good" : "off";
      const g = svg("g", { class: "port eth " + state + (mg ? " mg" : "") }, root);
      svg("rect", { class: "pad", x: cx - 31, y: cy - 25, width: 62, height: 62, rx: 8 }, g);
      if (state === "good") svg("circle", { class: "led-glow", cx, cy, r: 36, fill: "url(#spg-good)" }, g);
      jack(g, cx, cy, es, 8);
      svg("rect", { class: "rj-led a " + state, x: cx - 17 * es, y: cy - 15 * es, width: 7 * es, height: 3.2 * es, rx: 1 }, g);
      svg("rect", { class: "rj-led b " + (state === "good" && pt.speed_bps >= 2.5e9 ? "fast" : state), x: cx + 10 * es, y: cy - 15 * es, width: 7 * es, height: 3.2 * es, rx: 1 }, g);
      cap(g, cx, cy + 34, !pt ? "?" : pt.up ? (pt.speed_bps ? speed(pt.speed_bps) : "up") : "no link", state === "good");
      cap(g, i % 2 ? 180 : 120, cy + 4, String(i + 1));
      if (mg) svg("rect", { class: "mgbar", x: 190, y: cy - 14, width: 3.5, height: 28, rx: 1.5 }, g);
      const sayS = !pt ? "link state not read" : pt.up ? "linked" + (pt.speed_bps ? " at " + speed(pt.speed_bps) + "b/s" : "") : "no link";
      hot(g, { k: "eth" + (i + 1), tip: ["Ethernet port " + (i + 1) + (mg ? " (2.5 Gb/s capable)" : ""), sayS + (M.old && pt ? " (last known)" : ""),
        M.mode === "bridge" ? "Bridge mode: this port passes the provider's connection straight through." : M.mode === "router" ? "Router mode: this port is on the gateway's own LAN." : ""], go: () => R.go("#system") });
    }
    // 4. cable connector (left) and power jack (right)
    const band = M.first || M.old ? "na" : worst([M.dsl.band, M.usl.band]), s = c.summary || {};
    const cx = 84, cy = 388, g = svg("g", { class: "port coaxp " + band }, root);
    svg("rect", { class: "pad", x: cx - 32, y: cy - 38, width: 64, height: 64, rx: 8 }, g);
    svg("circle", { class: "led-glow", cx, cy, r: 38, fill: "url(#spg-" + band + ")" }, g);
    svg("circle", { class: "ring " + band, cx, cy, r: 23 }, g);
    svg("path", { class: "metal", fill: "url(#sp-metal)", d: "M" + [0, 1, 2, 3, 4, 5].map((i) => (cx + 17 * Math.cos((i * Math.PI) / 3)).toFixed(1) + " " + (cy + 17 * Math.sin((i * Math.PI) / 3)).toFixed(1)).join("L") + "Z" }, g);
    svg("circle", { class: "thread", cx, cy, r: 11 }, g); svg("circle", { class: "diel", cx, cy, r: 7.5 }, g); svg("circle", { class: "pin", cx, cy, r: 2 }, g);
    cap(g, cx, cy - 31, M.first ? "?" : (s.ds_locked ?? "?") + "↓ " + (s.us_locked ?? "?") + "↑", band === "good");
    svg("circle", { class: "decor mark", cx, cy: 424, r: 3.4 }, root); svg("circle", { class: "decor markdot", cx, cy: 424, r: 0.9 }, root);
    hot(g, { k: "coax", tip: ["Cable (coax) connector", M.first ? "Nothing read yet." : M.dsl.n + " downstream, " + M.usl.n + " upstream" + (M.old ? " (last known)" : ""), "The ring shows the worst signal band: " + (band === "na" ? "unknown" : R.bandWord[band]) + "."],
      label: "Cable connector: " + (M.first ? "nothing read yet" : M.dsl.n + " downstream, " + M.usl.n + " upstream, " + R.bandWord[band]), go: () => R.go("#channels") });
    const px = 216, pg = svg("g", { class: "port pwr" }, root);
    svg("rect", { class: "pad", x: px - 32, y: cy - 38, width: 64, height: 64, rx: 8 }, pg);
    svg("circle", { class: "pwrring", cx: px, cy, r: 21 }, pg); svg("circle", { class: "rj-cv", cx: px, cy, r: 12 }, pg); svg("circle", { class: "pin", cx: px, cy, r: 2.4 }, pg);
    svg("path", { class: "decor dc", d: "M209 424h14M209 427.5h3M214 427.5h3M219 427.5h3" }, root);
    hot(pg, { k: "pwr", tip: ["Power input", M.failing ? "The exporter gets no answer: check that the modem has power." : M.first ? "" : "The modem answers, so it has power."] });
  }
  function renderRear() {
    const box = $("rear"); if (!box) return;
    const c = R.state.current, st = R.state.status, M = sp.M;
    if (!c || !st || !M) { box.replaceChildren(el("p", "muted", "Waiting for the first reading.")); return; }
    const focused = document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.k : null;
    const m = c.modem || {}, L = rearLayout(m, M.ports), W = Math.max(Math.floor(box.clientWidth) || 300, 280);
    box.replaceChildren(); sp.cur = { box, tip: null };
    const card = box.closest(".rear-card"); if (card) card.classList.toggle("wide", !L.tower);
    if (L.tower) {
      renderRearTower(box, c, M, L);
      sp.cur.tip = el("div", "sp-tip"); sp.cur.tip.hidden = true; sp.cur.tip.setAttribute("role", "tooltip"); box.appendChild(sp.cur.tip);
      rearNote(L, M);
      if (focused) { const f = box.querySelector('[data-k="' + focused + '"]'); if (f && f.focus) f.focus({ preventScroll: true }); }
      return;
    }
    const ethP = Math.min(50, Math.max(34, (Math.min(W, 660) - 60) / Math.max(L.eth, 4))), es = ethP / 50;
    // groups left to right; on a narrow card the Ethernet block gets its own row
    const groups = [];
    if (L.tel) groups.push({ k: "tel", w: L.tel * 40 });
    groups.push({ k: "eth", w: L.eth * ethP });
    if (L.usb) groups.push({ k: "usb", w: L.usb * 40 });
    groups.push({ k: "coax", w: 64 }, { k: "pwr", w: 52 }, { k: "rst", w: 44 });
    const need = groups.reduce((a, g) => a + g.w, 0) + (groups.length - 1) * 14 + 44;
    const two = need > W, PW = two ? W : Math.min(W, Math.max(need, 520)), rowH = 104, H = (two ? 2 * rowH : rowH) + 34;
    const z = two ? 1 : Math.min(1.4, W / PW);  // room to spare on a wide card: draw the same panel larger
    const root = svg("svg", { class: "sp rear", width: Math.floor(PW * z), height: Math.floor(H * z), viewBox: "0 0 " + PW + " " + H, role: "group",
      "aria-label": "Rear panel of the modem" + (L.generic ? " (generic layout)" : " (" + L.name + ", approximate layout)") + ": " + L.eth + " Ethernet ports, cable connector" + (L.tel ? ", " + L.tel + " telephone ports" : "") + ", power, reset." }, box);
    svg("rect", { class: "t-sh", x: 14, y: H - 22, width: PW - 28, height: 22, rx: 11, fill: "url(#sp-shadow)" }, root);
    svg("rect", { class: "plate", x: 0.5, y: 0.5, width: PW - 1, height: H - 12, rx: 18, fill: "url(#sp-face)" }, root);
    svg("rect", { class: "face-hi", x: 1.5, y: 1.5, width: PW - 3, height: H - 14, rx: 17 }, root);
    for (const [sx, sy] of [[14, 14], [PW - 14, 14], [14, H - 26], [PW - 14, H - 26]]) { svg("circle", { class: "screw", cx: sx, cy: sy, r: 3.2 }, root); svg("path", { class: "screw-l", d: "M" + (sx - 2) + " " + sy + "h4" }, root); }
    for (let x = 40; x < PW - 44; x += 9) svg("path", { class: "vent", d: "M" + x + " 13v7" }, root);
    const rows = two ? [groups.filter((g) => g.k === "eth" || g.k === "usb"), groups.filter((g) => g.k !== "eth" && g.k !== "usb")] : [groups];
    const cap = (g, x, y, t, on) => svg("text", { class: "sp-f" + (on ? " on" : ""), x, y, "text-anchor": "middle" }, g, t);
    const jack = (g, cx, cy, s, n) => {  // a keyed socket: w 38, h 32 at scale 1
      svg("rect", { class: "rj-bz", x: cx - 19 * s, y: cy - 16 * s, width: 38 * s, height: 32 * s, rx: 4 }, g);
      svg("path", { class: "rj-cv", d: "M" + (cx - 14 * s) + " " + (cy - 10 * s) + "h" + 28 * s + "v" + 14 * s + "h-" + 6 * s + "v" + 6 * s + "h-" + 16 * s + "v-" + 6 * s + "h-" + 6 * s + "z" }, g);
      for (let i = 0; i < n; i++) svg("path", { class: "rj-pin", d: "M" + (cx - ((n - 1) * 3 * s) / 2 + i * 3 * s) + " " + (cy - 10 * s) + "v" + 5 * s }, g);
    };
    rows.forEach((row, ri) => {
      const rw = row.reduce((a, g) => a + g.w, 0), gap = Math.min(40, (PW - 44 - rw) / Math.max(row.length - 1, 1));
      let x = (PW - rw - gap * (row.length - 1)) / 2;
      const cy = 24 + ri * rowH + 46;
      for (const grp of row) {
        const gx = x; x += grp.w + gap;
        if (grp.k === "eth") {
          for (let i = 0; i < L.eth; i++) {
            const pt = M.ports ? M.ports.find((q) => q.port === i + 1) || M.ports[i] : null, cx = gx + (i + 0.5) * ethP, mg = L.mgig.includes(i + 1);
            const state = !pt || M.old || M.first ? "na" : pt.up ? "good" : "off";
            const g = svg("g", { class: "port eth " + state + (mg ? " mg" : "") }, root);
            svg("rect", { class: "pad", x: cx - ethP / 2, y: cy - 38, width: ethP, height: 84, rx: 8 }, g);
            if (state === "good") svg("circle", { class: "led-glow", cx, cy, r: 34 * es, fill: "url(#spg-good)" }, g);
            jack(g, cx, cy, es, 8);
            svg("rect", { class: "rj-led a " + state, x: cx - 17 * es, y: cy - 15 * es, width: 7 * es, height: 3.2 * es, rx: 1 }, g);
            svg("rect", { class: "rj-led b " + (state === "good" && pt.speed_bps >= 2.5e9 ? "fast" : state), x: cx + 10 * es, y: cy - 15 * es, width: 7 * es, height: 3.2 * es, rx: 1 }, g);
            cap(g, cx, cy - 26, !pt ? "?" : pt.up ? (pt.speed_bps ? speed(pt.speed_bps) : "up") : "no link", state === "good");
            cap(g, cx, cy + 34, "ETH " + (i + 1));
            const sayS = !pt ? "link state not read" : pt.up ? "linked" + (pt.speed_bps ? " at " + speed(pt.speed_bps) + "b/s" : "") : "no link";
            hot(g, { k: "eth" + (i + 1), tip: ["Ethernet port " + (i + 1) + (mg ? " (2.5 Gb/s capable)" : ""), sayS + (M.old && pt ? " (last known)" : ""),
              M.mode === "bridge" ? "Bridge mode: this port passes the provider's connection straight through." : M.mode === "router" ? "Router mode: this port is on the gateway's own LAN." : ""], go: () => R.go("#system") });
          }
        } else if (grp.k === "tel" || grp.k === "usb") {
          const n = grp.k === "tel" ? L.tel : L.usb;
          for (let i = 0; i < n; i++) {
            const cx = gx + (i + 0.5) * 40, g = svg("g", { class: "port " + grp.k + " na" }, root);
            svg("rect", { class: "pad", x: cx - 20, y: cy - 38, width: 40, height: 84, rx: 8 }, g);
            if (grp.k === "tel") jack(g, cx, cy, 0.72, 4);
            else { svg("rect", { class: "rj-bz", x: cx - 13, y: cy - 8, width: 26, height: 16, rx: 2.5 }, g); svg("rect", { class: "rj-cv", x: cx - 10, y: cy - 5, width: 20, height: 10, rx: 1 }, g); svg("rect", { class: "usb-t", x: cx - 8, y: cy - 3, width: 16, height: 3.5 }, g); }
            cap(g, cx, cy + 34, (grp.k === "tel" ? "TEL " : "USB ") + (i + 1));
            hot(g, { k: grp.k + (i + 1), tip: [(grp.k === "tel" ? "Telephone port " : "USB port ") + (i + 1), "The modem's pages say nothing about this port, so it is drawn without a state."] });
          }
        } else if (grp.k === "coax") {
          const cx = gx + 32, band = M.first || M.old ? "na" : worst([M.dsl.band, M.usl.band]), g = svg("g", { class: "port coaxp " + band }, root);
          svg("rect", { class: "pad", x: cx - 32, y: cy - 38, width: 64, height: 84, rx: 8 }, g);
          svg("circle", { class: "led-glow", cx, cy, r: 36, fill: "url(#spg-" + band + ")" }, g);
          svg("circle", { class: "ring " + band, cx, cy, r: 22 }, g);
          svg("path", { class: "metal", fill: "url(#sp-metal)", d: "M" + [0, 1, 2, 3, 4, 5].map((i) => (cx + 17 * Math.cos((i * Math.PI) / 3)).toFixed(1) + " " + (cy + 17 * Math.sin((i * Math.PI) / 3)).toFixed(1)).join("L") + "Z" }, g);
          svg("circle", { class: "thread", cx, cy, r: 11 }, g); svg("circle", { class: "diel", cx, cy, r: 7.5 }, g); svg("circle", { class: "pin", cx, cy, r: 2 }, g);
          const s = c.summary || {};
          cap(g, cx, cy - 30, M.first ? "?" : (s.ds_locked ?? "?") + "↓ " + (s.us_locked ?? "?") + "↑", band === "good");
          cap(g, cx, cy + 34, "CABLE");
          hot(g, { k: "coax", tip: ["Cable (coax) connector", M.first ? "Nothing read yet." : M.dsl.n + " downstream, " + M.usl.n + " upstream" + (M.old ? " (last known)" : ""), "The ring shows the worst signal band: " + (band === "na" ? "unknown" : R.bandWord[band]) + "."],
            label: "Cable connector: " + (M.first ? "nothing read yet" : M.dsl.n + " downstream, " + M.usl.n + " upstream, " + R.bandWord[band]), go: () => R.go("#channels") });
        } else if (grp.k === "pwr") {
          const cx = gx + 26, g = svg("g", { class: "port pwr" }, root);
          svg("rect", { class: "pad", x: cx - 26, y: cy - 38, width: 52, height: 84, rx: 8 }, g);
          svg("circle", { class: "rj-bz", cx, cy, r: 12 }, g); svg("circle", { class: "rj-cv", cx, cy, r: 7 }, g); svg("circle", { class: "pin", cx, cy, r: 1.8 }, g);
          cap(g, cx, cy + 34, "POWER");
          hot(g, { k: "pwr", tip: ["Power input", M.failing ? "The exporter gets no answer: check that the modem has power." : M.first ? "" : "The modem answers, so it has power."] });
        } else {
          const cx = gx + 22, g = svg("g", { class: "port rst" }, root);
          svg("rect", { class: "pad", x: cx - 22, y: cy - 38, width: 44, height: 84, rx: 8 }, g);
          svg("circle", { class: "rj-bz", cx, cy, r: 5.5 }, g); svg("circle", { class: "rj-cv", cx, cy, r: 2.6 }, g);
          cap(g, cx, cy + 34, "RESET");
          hot(g, { k: "rst", tip: ["Reset pinhole", "The exporter never resets or changes the modem: it only reads."] });
        }
      }
    });
    sp.cur.tip = el("div", "sp-tip"); sp.cur.tip.hidden = true; sp.cur.tip.setAttribute("role", "tooltip"); box.appendChild(sp.cur.tip);
    rearNote(L, M);
    if (focused) { const f = box.querySelector('[data-k="' + focused + '"]'); if (f && f.focus) f.focus({ preventScroll: true }); }
  }
  R.renderRear = renderRear;
  // no animation work while nobody looks: the tab is hidden or the scene is scrolled away
  const spPause = () => { const s = document.querySelector("#flow svg.sp"); if (s) s.classList.toggle("paused", document.hidden || sp.away === true); };
  document.addEventListener("visibilitychange", spPause);
  if (window.IntersectionObserver && $("flow")) new IntersectionObserver((es) => { sp.away = !es[es.length - 1].isIntersecting; spPause(); }).observe($("flow"));

  /* ================= 24 h timeline ================= */
  function renderTimeline() {
    const box = $("timeline"); if (!box) return;
    const ev = (R.state.events || []), now = Math.floor(Date.now() / 1000), t0 = now - 86400;
    box.replaceChildren();
    const W = Math.max(Math.floor(box.clientWidth) || 300, 220), H = 54;
    const x = (t) => 6 + ((t - t0) / 86400) * (W - 12);
    const s = svg("svg", { class: "tl", width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img" }, box);
    const recent = ev.filter((e) => e.ts >= t0);
    s.setAttribute("aria-label", "Events in the last 24 hours: " + recent.length);
    svg("line", { class: "axis", x1: 6, x2: W - 6, y1: 24, y2: 24 }, s);
    for (let h = 0; h <= 24; h += 6) svg("text", { class: "tk", x: x(t0 + h * 3600), y: 50, "text-anchor": h === 0 ? "start" : h === 24 ? "end" : "middle" }, s, h === 24 ? "now" : "-" + (24 - h) + " h");
    // one mark per incident, the worst severity wins; marks closer than 9 px merge into the worst
    const rank = { info: 0, warn: 1, crit: 2 }, byInc = new Map();
    for (const e of recent) { const k = e.incident || e.ts; const o = byInc.get(k); if (!o || rank[e.severity] > rank[o.severity]) byInc.set(k, e); }
    let lastX = -99;
    for (const e of [...byInc.values()].sort((a, b) => a.ts - b.ts)) {
      const px = x(e.ts), band = e.severity === "crit" ? "bad" : e.severity === "warn" ? "marginal" : "good";
      if (px - lastX < 9) continue;
      lastX = px;
      const g = svg("g", { class: "mark " + band }, s);
      svg("title", {}, g, R.stamp(e.ts) + " " + e.title);
      if (band === "bad") svg("rect", { x: px - 4, y: 17, width: 8, height: 14 }, g);
      else if (band === "marginal") svg("path", { d: "M" + px + " 16 l5 14 h-10 z" }, g);
      else svg("circle", { cx: px, cy: 24, r: 4 }, g);
    }
    $("tlnote").textContent = recent.length ? recent.length + (recent.length === 1 ? " event" : " events") + "; the Events tab has the details." : "No events in the last 24 hours.";
  }
  R.renderTimeline = renderTimeline;

  /* ================= wiring ================= */
  function renderAll() { syncSpecModes(); renderGauges(); drawSpectrum(); if (R.renderFlow) R.renderFlow(); if (R.renderRear) R.renderRear(); if (R.renderTimeline) R.renderTimeline(); }
  R.onLive = renderAll;
  R.onSlow = () => renderTimeline();
  R.onScheme = renderAll;
  R.renderOverview = renderAll;
  buildSpectrumControls();
  for (const h of document.querySelectorAll("[data-icon]")) {
    const i = svg("svg", { class: "hi", viewBox: "0 0 24 24", "aria-hidden": "true" });
    svg("path", { d: ICON[h.dataset.icon] || "" }, i);
    h.prepend(i);
  }
  let lastW = 0, pending = 0;
  const ro = new ResizeObserver(() => {
    const w = Math.floor($("p-overview").clientWidth);
    if (w && Math.abs(w - lastW) >= 4) { lastW = w; clearTimeout(pending); pending = setTimeout(() => { if (R.state.current) renderAll(); }, 60); }
  });
  ro.observe($("p-overview"));
})();
