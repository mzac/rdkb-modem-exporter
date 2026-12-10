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
        for (const t of ticks) { const ty = y(t); if (last - ty < 11) continue; last = ty; svg("text", { class: "tk", x: p.x0 - 3, y: ty + 3, "text-anchor": "end" }, g, String(t)); }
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
        if (ofdm) { fill.classList.add("hatch"); svg("line", { class: "topdash", x1: bx, x2: bx + bw, y1: y0 + plotH - h, y2: y0 + plotH - h }, bar); }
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


  /* ================= flow diagram (HTML/CSS grid, one box per hop) ================= */
  function renderFlow() {
    const box = $("flow"); if (!box) return;
    const c = R.state.current, st = R.state.status;
    box.replaceChildren();
    if (!c || !st) { box.appendChild(el("p", "muted", "Waiting for the first reading.")); return; }
    const m = c.modem || {}, s = c.summary || {}, p = st.poller || {};
    const cable = worst([...(c.downstream || []).map(chBand), ...(c.upstream || []).filter((r) => r.kind !== "ofdma").map((r) => r.power_band)]);
    const now = st.now || Math.floor(Date.now() / 1000), agoTs = (t) => (t ? R.ago(now - t) : "never");
    const reg = m.registration;
    const nodes = [
      { t: "Cable network", band: cable, lines: ["down " + (s.ds_locked ?? "?") + "/" + (s.ds_total ?? "?") + " locked", "up " + (s.us_locked ?? "?") + "/" + (s.us_total ?? "?") + " locked"] },
      { t: "Modem", band: reg ? (reg.registered ? "good" : "bad") : "na", lines: [reg ? "registered " + reg.complete + "/" + reg.total : "registration n/a", m.bridge_mode === true ? "bridge mode" : m.bridge_mode === false ? "router mode" : "mode n/a", "up " + R.dur(m.uptime_seconds)] },
      { t: "Internet", band: m.internet_up === true ? "good" : m.internet_up === false ? "bad" : "na", lines: [m.internet_up === true ? "active" : m.internet_up === false ? "not active" : "unknown"] },
      { t: "Exporter", band: p.up === false || p.circuit_open ? "bad" : p.consecutive_failures ? "marginal" : "good", lines: ["last poll " + agoTs(p.last_success), p.consecutive_failures ? p.consecutive_failures + " failures" : "polling ok"] },
      { t: "Outputs", band: "na", lines: ["metrics " + (st.outputs && st.outputs.metrics_last_scrape ? "scraped " + agoTs(st.outputs.metrics_last_scrape) : "not scraped yet"), "MQTT " + (st.mqtt && st.mqtt.enabled ? (st.mqtt.connected ? "connected" : "disconnected") : "off")] },
    ];
    nodes.forEach((n, i) => {
      if (i) box.appendChild(el("span", "arrow", "→"));
      const d = el("div", "node " + n.band);
      const h = el("div", "nt", n.t + " "); h.appendChild(R.glyph(n.band)); h.appendChild(R.sr(R.bandWord[n.band]));
      d.appendChild(h);
      for (const l of n.lines) d.appendChild(el("div", "nl", l));
      box.appendChild(d);
    });
  }
  R.renderFlow = renderFlow;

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
  function renderAll() { syncSpecModes(); renderGauges(); drawSpectrum(); if (R.renderFlow) R.renderFlow(); if (R.renderTimeline) R.renderTimeline(); }
  R.onLive = renderAll;
  R.onSlow = () => renderTimeline();
  R.onScheme = renderAll;
  R.renderOverview = renderAll;
  buildSpectrumControls();
  let lastW = 0, pending = 0;
  const ro = new ResizeObserver(() => {
    const w = Math.floor($("p-overview").clientWidth);
    if (w && Math.abs(w - lastW) >= 4) { lastW = w; clearTimeout(pending); pending = setTimeout(() => { if (R.state.current) renderAll(); }, 60); }
  });
  ro.observe($("p-overview"));
})();
