"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const RANGES = [["1 h", 3600], ["6 h", 21600], ["24 h", 86400], ["7 d", 604800], ["30 d", 2592000]];
  const state = { range: 86400, current: null, status: null, charts: [], sort: { ds: ["freq", 1], us: ["freq", 1] }, thresholds: null, lastOk: 0, focusLabel: null, tab: null, mode: localStorage.getItem("rdkb.hmode") === "all" ? "all" : "summary", hl: {}, chartsBuilt: false };

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  async function get(path) {
    const r = await fetch(path, { cache: "no-store" });
    if (!r.ok) {
      let msg = r.status;
      try { msg = (await r.json()).error || msg; } catch (e) { /* ignore */ }
      if (r.status === 401 && !sessionStorage.getItem("rdkb401")) {
        // credentials were dropped or changed: reload once so the browser asks again
        sessionStorage.setItem("rdkb401", "1"); location.reload();
      }
      const err = new Error(String(msg)); err.status = r.status; throw err;
    }
    sessionStorage.removeItem("rdkb401");
    return r.json();
  }
  const num = (v, d) => (v === null || v === undefined ? "n/a" : Number(v).toFixed(d === undefined ? 1 : d));
  const mhz = (v) => (v ? String(Math.round(v / 1e5) / 10) : "n/a");
  const int = (v) => (v === null || v === undefined ? "n/a" : Number(v).toLocaleString());
  function ago(s) {
    if (s === null || s === undefined) return "never";
    if (s < 90) return Math.round(s) + " s ago";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    return (s / 3600).toFixed(1) + " h ago";
  }
  function dur(s) {
    if (s === null || s === undefined) return "n/a";
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    return (d ? d + " d " : "") + h + " h " + m + " min";
  }
  const stamp = (t) => (t ? new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "n/a");
  const bandTitle = (b, lab) => b + (lab ? ": " + lab : "");

  /* ---------- status assessment: one result for the pill, the sentence and the diagram ---------- */
  const GLYPH = { good: "✓", marginal: "▲", bad: "✖", na: "?" };
  const bandWord = { good: "good", marginal: "marginal", bad: "bad", na: "unknown" };
  function glyph(band) {
    const g = el("span", "g", GLYPH[band] || "?"); g.setAttribute("aria-hidden", "true");
    return g;
  }
  function sr(text) { return el("span", "sr", " " + text); }
  const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
  // the facts behind a band: "downstream power -11.2 dBmV on ch 14"
  function bandFacts(c, band) {
    const out = [];
    for (const r of c.downstream || []) {
      if (r.power_band === band) out.push("downstream power " + num(r.power_dbmv) + " dBmV on ch " + r.channel_id);
      if (r.snr_band === band) out.push("downstream " + (r.kind === "ofdm" ? "MER " : "SNR ") + num(r.snr_db) + " dB on ch " + r.channel_id);
    }
    for (const r of c.upstream || []) if (r.power_band === band) out.push("upstream power " + num(r.power_dbmv) + " dBmV on ch " + r.channel_id);
    const e = c.summary && c.summary.errors;
    if (e && e["1h"].band === band) out.push(plural(e["1h"].uncorrectable, "uncorrectable codeword") + " in the last hour");
    return out;
  }
  function failReason(p) {
    return { unreachable: "the modem does not answer", timeout: "the modem does not answer in time", http_error: "the modem answers with an error",
      login_rejected: "the modem rejected the login", session_expired: "the login session ended", unexpected_page: "the page looks different (parser)",
      parse_error: "the page could not be parsed" }[p.last_reason] || "an internal error";
  }
  function assess() {
    const c = state.current, s = state.status, p = s.poller;
    const r = { text: "OK", cls: "good", say: "" };
    if (c.ts === null) return { text: "WAITING FOR FIRST POLL", cls: "na", say: "Waiting for the first reading from the modem.", reason: "" };
    const m = c.modem || {}, u = c.summary || {};
    const since = p.failing_since ? " since " + stamp(p.failing_since) : "";
    if (p.circuit_open) { r.text = "PAUSED: MODEM NOT ANSWERING"; r.cls = "bad"; r.say = "The exporter cannot read the modem (" + failReason(p) + ")" + since + "; polling is paused to one try every few minutes."; }
    else if (p.consecutive_failures > 0) {
      if (p.last_reason === "login_rejected") r.text = "LOGIN REJECTED";
      else if (p.last_reason === "session_expired") r.text = "SESSION ENDED: WAITING TO LOG IN";
      else if (["unreachable", "timeout", "http_error"].includes(p.last_reason)) r.text = "MODEM UNREACHABLE";
      else r.text = "POLL FAILING";
      r.cls = p.last_reason === "session_expired" ? "marginal" : "bad";
      r.say = "The exporter cannot read the modem: " + failReason(p) + since + ". Showing data from " + stamp(c.ts) + ".";
    } else if (c.stale) { r.text = "STALE"; r.cls = "marginal"; r.say = "The data is old (last reading " + stamp(c.ts) + ")."; }
    else if (m.internet_up === false) { r.text = "INTERNET DOWN"; r.cls = "bad"; r.say = "The modem reports no internet connection (" + (m.internet_status || "status unknown") + ")."; }
    else if (m.registration && m.registration.registered === false) {
      const st = (m.registration.steps || []).find((x) => !x.complete);
      r.text = "NOT REGISTERED"; r.cls = "bad";
      r.say = "The modem is not fully registered with the provider" + (st ? ": " + st.label.toLowerCase() + " is " + (st.state || "not complete").toLowerCase() : "") + ".";
    } else if (u.ds_total && u.ds_locked < u.ds_total) {
      r.text = "SIGNAL PROBLEM"; r.cls = "bad"; r.say = (u.ds_total - u.ds_locked) + " of " + u.ds_total + " downstream channels are not locked.";
    } else if (u.us_total && u.us_locked < u.us_total) {
      r.text = "SIGNAL PROBLEM"; r.cls = "bad"; r.say = (u.us_total - u.us_locked) + " of " + u.us_total + " upstream channels are not locked.";
    } else if (u.worst_band === "bad" || u.worst_band === "marginal") {
      const f = bandFacts(c, u.worst_band);
      r.cls = u.worst_band; r.text = u.worst_band === "bad" ? "SIGNAL PROBLEM" : "CHECK SIGNAL";
      r.say = (f[0] ? f[0].charAt(0).toUpperCase() + f[0].slice(1) : "A signal measure") + " is " + (u.worst_band === "bad" ? "out of range" : "marginal") + (f.length > 1 ? " (and " + (f.length - 1) + " more)" : "") + ".";
    } else {
      const e = u.errors && u.errors["1h"];
      let err = "";
      if (e && e.uncorrectable !== null) err = e.uncorrectable ? ", " + plural(e.uncorrectable, "uncorrectable codeword") + " in the last hour (far too few to matter)" : ", no uncorrectable errors in the last hour";
      r.say = "Everything looks good: " + u.ds_locked + " of " + u.ds_total + " downstream and " + u.us_locked + " of " + u.us_total + " upstream channels are locked" + err +
        (m.uptime_seconds !== null && m.uptime_seconds !== undefined ? ", modem up " + dur(m.uptime_seconds) : "") + ".";
    }
    r.reason = r.cls === "good" || r.cls === "na" ? "" : r.say;
    return r;
  }

  /* ---------- header, banner, cards ---------- */
  function renderHeader() {
    const c = state.current, s = state.status;
    if (!c || !s) return;
    $("version").textContent = "v" + s.version;
    const m = c.modem || {};
    const model = [m.vendor, m.model, m.product_type && m.model && m.product_type !== m.model ? "(" + m.product_type + ")" : m.product_type && !m.model ? m.product_type : null]
      .filter(Boolean).join(" ");
    $("modem").textContent = [model, m.firmware].filter(Boolean).join(", ");
    const p = s.poller, a = assess();
    state.assessed = a;
    const pill = $("pill"); pill.textContent = ""; pill.appendChild(glyph(a.cls)); pill.appendChild(document.createTextNode(a.text)); pill.className = "pill " + a.cls;
    $("reason").textContent = a.reason; $("reason").hidden = !a.reason;
    document.title = (GLYPH[a.cls] || "") + " " + a.text + " - " + (model || "Cable modem");
    const b = $("banner");
    if (p.consecutive_failures > 0) {
      let msg = "Last poll failed: " + p.last_reason + (p.last_detail ? " (" + p.last_detail + ")" : "") +
        ", " + p.consecutive_failures + " in a row" + (p.failing_since ? " since " + stamp(p.failing_since) : "") + ".";
      const left = p.next_poll ? Math.max(0, Math.round(p.next_poll - Date.now() / 1000)) : null;
      if (p.backoff_seconds && left !== null) msg += " Next poll in about " + left + " s (backing off).";
      if (p.backoff_until) msg += " Login paused until " + stamp(p.backoff_until) + ".";
      if (c.ts) msg += " Showing data from " + stamp(c.ts) + ".";
      b.textContent = msg; b.hidden = false;
    } else if (p.backoff_until) {
      b.textContent = "Login paused until " + stamp(p.backoff_until) + ".";
      b.hidden = false;
    } else { b.hidden = true; }
    document.body.classList.toggle("stale", !!(c.ts !== null && (c.stale || p.consecutive_failures > 0)));
    // parser notes: on untested firmware the most useful line on the page
    const notes = $("notes"), w = c.warnings || [];
    notes.replaceChildren();
    if (w.length) {
      notes.appendChild(el("strong", "", "Parser notes: "));
      notes.appendChild(document.createTextNode(w.join("; ")));
    }
    notes.hidden = !w.length;
    tickAge();
  }
  function tickAge() {
    const c = state.current, st = state.status;
    if (!c || c.ts === null) { $("updated").textContent = ""; return; }
    let t = "updated " + ago(Date.now() / 1000 - c.ts);
    const np = st && st.poller && st.poller.next_poll;
    if (np) {
      const left = Math.max(0, Math.round(np - Date.now() / 1000));
      t += " · next poll in " + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
    }
    $("updated").textContent = t;
  }
  function card(title, value, sub, band) {
    band = band || "na";
    const d = el("div", "card " + band);
    const t = el("div", "t"); t.appendChild(document.createTextNode(title + " ")); t.appendChild(glyph(band)); t.appendChild(sr(bandWord[band]));
    d.appendChild(t);
    d.appendChild(el("div", "v", value));
    d.appendChild(sub instanceof Node ? sub : el("div", "s", sub || " "));
    return d;
  }
  function renderCards() {
    const c = state.current, s = state.status, box = $("cards");
    box.replaceChildren();
    if (!c || !c.summary) return;
    const m = c.modem, u = c.summary, ds = c.downstream, us = c.upstream;
    const worst = (arr, key) => {
      const order = { na: -1, good: 0, marginal: 1, bad: 2 };
      let w = "na"; for (const x of arr) if (order[x[key]] > order[w]) w = x[key]; return w;
    };
    const nq = ds.filter((x) => x.kind === "sc-qam").length, no = ds.filter((x) => x.kind === "ofdm").length;
    const kinds = [nq ? nq + " SC-QAM" : "", no ? no + " OFDM" : ""].filter(Boolean).join(" + ");
    const A = window.RDKB && window.RDKB.addr, ip = A && A.brief();
    let isub = m.wan_ipv4 || "";
    if (ip) {
      isub = el("div", "s ip"); isub.appendChild(A.span(ip));
      const more = el("button", "linkbtn", "details"); more.type = "button"; more.addEventListener("click", A.jump);
      isub.appendChild(document.createTextNode(" · ")); isub.appendChild(more);
    }
    box.appendChild(card("Internet", m.internet_status || "n/a", isub, m.internet_up === null ? "na" : (m.internet_up ? "good" : "bad")));
    box.appendChild(card("Uptime", dur(m.uptime_seconds), m.uptime_seconds != null && c.ts ? "since " + new Date((c.ts - m.uptime_seconds) * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "", "na"));
    const e = u.errors;
    if (e) {
      box.appendChild(card("Corrected codewords", int(e["1h"].corrected) + " (1 h)", int(e["24h"].corrected) + " (24 h)", "na"));
      const r = e["1h"].uncorrectable_ratio;
      box.appendChild(card("Uncorrectable codewords", int(e["1h"].uncorrectable) + " (1 h)",
        int(e["24h"].uncorrectable) + " (24 h), ratio " + (r === null ? "n/a" : r.toExponential(1)), e["1h"].band));
    } else {
      box.appendChild(card("Codewords (total)", int(u.total_corrected) + " corrected", int(u.total_uncorrectable) + " uncorrectable", "na"));
    }
    const mem = c.extended && c.extended.hardware && c.extended.hardware.memory;
    if (mem && mem.dram_total && mem.dram_used != null)
      box.appendChild(card("Modem memory", Math.round((100 * mem.dram_used) / mem.dram_total) + " % used", Math.round(mem.dram_used / 1048576) + " of " + Math.round(mem.dram_total / 1048576) + " MB", "na"));
    if (m.dhcp_lease_remaining_s) box.appendChild(card("WAN lease", dur(m.dhcp_lease_remaining_s), "left on the DHCP lease", "na"));
    const p = s.poller;
    box.appendChild(card("Poller", num(p.last_duration_s) + " s", "scrapes ok " + p.scrapes.success + ", failed " + p.scrapes.error, p.consecutive_failures ? "bad" : "good"));
  }

  /* ---------- tables ---------- */
  function renderTable(id, cols, rows, key) {
    const t = $(id); t.replaceChildren();
    const [sk, dir] = state.sort[key];
    const col = cols.find((c) => c.k === sk) || cols[0];
    rows = rows.slice().sort((a, b) => {
      const x = col.v(a), y = col.v(b);
      if (x === null || x === undefined) return 1;
      if (y === null || y === undefined) return -1;
      return (x < y ? -1 : x > y ? 1 : 0) * dir;
    });
    const tr = el("tr");
    for (const c of cols) {
      const th = el("th", "", c.t + (c.k === sk ? (dir > 0 ? " ▲" : " ▼") : ""));
      const sortBy = () => { state.sort[key] = [c.k, c.k === sk ? -dir : 1]; renderTables(); };
      th.tabIndex = 0;
      th.setAttribute("aria-sort", c.k === sk ? (dir > 0 ? "ascending" : "descending") : "none");
      th.addEventListener("click", sortBy);
      th.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); sortBy(); } });
      tr.appendChild(th);
    }
    const thead = el("thead"); thead.appendChild(tr); t.appendChild(thead);
    const tb = el("tbody");
    for (const r of rows) {
      const row = el("tr"); row.dataset.ch = r.channel_id;
      for (const c of cols) {
        const td = el("td", c.band ? r[c.band] || "na" : "");
        if (c.band) {
          const b = r[c.band] || "na";
          td.appendChild(glyph(b)); td.appendChild(document.createTextNode(c.f(r))); td.appendChild(sr(bandWord[b]));
          td.title = bandTitle(b);
        } else td.textContent = c.f(r);
        row.appendChild(td);
      }
      tb.appendChild(row);
    }
    t.appendChild(tb);
    applyHighlights();
  }
  const lock = (r) => (r.locked === null ? "?" : r.locked ? "Locked" : "Not locked");
  function renderTables() {
    const c = state.current; if (!c) return;
    const d = (r, w, f) => (r[w] ? int(r[w][f]) : "n/a");
    renderTable("ds", [
      { k: "ch", t: "Ch", v: (r) => r.channel_id, f: (r) => r.channel_id },
      { k: "lock", t: "Lock", v: (r) => r.locked, f: lock },
      { k: "freq", t: "Freq (MHz)", v: (r) => r.frequency_hz, f: (r) => mhz(r.frequency_hz) },
      { k: "mod", t: "Modulation", v: (r) => r.modulation, f: (r) => r.modulation || "n/a" },
      { k: "pw", t: "Power (dBmV)", v: (r) => r.power_dbmv, f: (r) => num(r.power_dbmv), band: "power_band" },
      { k: "snr", t: "SNR (dB)", v: (r) => r.snr_db, f: (r) => num(r.snr_db), band: "snr_band" },
      { k: "cor", t: "Corrected", v: (r) => r.corrected, f: (r) => int(r.corrected) },
      { k: "unc", t: "Uncorrectable", v: (r) => r.uncorrectable, f: (r) => int(r.uncorrectable) },
      { k: "c1", t: "Δ corr 1 h", v: (r) => r.d1h && r.d1h.corrected, f: (r) => d(r, "d1h", "corrected") },
      { k: "c24", t: "Δ corr 24 h", v: (r) => r.d24h && r.d24h.corrected, f: (r) => d(r, "d24h", "corrected") },
      { k: "u1", t: "Δ uncorr 1 h", v: (r) => r.d1h && r.d1h.uncorrectable, f: (r) => d(r, "d1h", "uncorrectable") },
      { k: "u24", t: "Δ uncorr 24 h", v: (r) => r.d24h && r.d24h.uncorrectable, f: (r) => d(r, "d24h", "uncorrectable") },
    ], c.downstream, "ds");
    renderTable("us", [
      { k: "ch", t: "Ch", v: (r) => r.channel_id, f: (r) => r.channel_id },
      { k: "lock", t: "Lock", v: (r) => r.locked, f: lock },
      { k: "freq", t: "Freq (MHz)", v: (r) => r.frequency_hz, f: (r) => mhz(r.frequency_hz) },
      { k: "sym", t: "Symbol rate", v: (r) => r.symbol_rate, f: (r) => int(r.symbol_rate) },
      { k: "mod", t: "Modulation", v: (r) => r.modulation, f: (r) => r.modulation || "n/a" },
      { k: "type", t: "Type", v: (r) => r.channel_type, f: (r) => r.channel_type || "n/a" },
      { k: "pw", t: "Power (dBmV)", v: (r) => r.power_dbmv, f: (r) => num(r.power_dbmv), band: "power_band" },
    ], c.upstream, "us");
  }

  /* ---------- history charts ---------- */
  // reference lines come from /api/v1/thresholds (bands), never a copy in the page
  function refLines() {
    const b = state.thresholds && state.thresholds.bands;
    if (!b) return { ds_snr: null, ds_power: null, us_power: null };
    return {
      ds_snr: [b.ds_snr_qam.marginal_min, b.ds_snr_qam.good_min, b.ds_snr_ofdm.marginal_min, b.ds_snr_ofdm.good_min],
      ds_power: [b.ds_power.marginal[0], b.ds_power.good[0], b.ds_power.good[1], b.ds_power.marginal[1]],
      us_power: [b.us_power.marginal[0], b.us_power.good[0], b.us_power.good[1], b.us_power.marginal[1]],
    };
  }
  const isDark = () => window.matchMedia("(prefers-color-scheme: dark)").matches;
  // downstream channels: hue by position in FREQUENCY order, skipping red/magenta (which mean "bad")
  function chanColor(rank, n) {
    const hue = n > 1 ? 250 - (230 * rank) / (n - 1) : 250;
    return "hsl(" + Math.round(hue) + " 70% " + (isDark() ? 62 : 45) + "%)";
  }
  const US_COLORS = ["#0969da", "#8250df", "#bc4c00", "#0a8a74", "#6e7781"];
  const NAMED = { Corrected: "#1f6feb", Uncorrectable: "#cf222e", "Downstream locked": "#1f6feb", "Upstream locked": "#8250df" };
  const freqOf = (label) => { const m = /\(([\d.]+) MHz\)/.exec(label); return m ? Number(m[1]) : Infinity; };
  // y axis wide enough for its longest tick label (a fixed width clipped "4,000,000")
  function axisSize(self, values, axisIdx, cycleNum) {
    const axis = self.axes[axisIdx];
    if (cycleNum > 1) return axis._size;
    let size = axis.ticks.size + axis.gap + (axis.label ? 22 : 0);
    const longest = (values || []).reduce((a, v) => (String(v).length > a.length ? String(v) : a), "");
    if (longest) { self.ctx.font = axis.font[0]; size += self.ctx.measureText(longest).width / devicePixelRatio; }
    return Math.ceil(size);
  }
  // x ticks that fit the range: clock times inside a day, dates beyond; the date shows at midnight
  function timeTicks(u, splits) {
    const step = splits.length > 1 ? splits[1] - splits[0] : 3600;
    const day = { month: "short", day: "numeric" };
    const clock = { hour: "2-digit", minute: "2-digit", hour12: false };
    return splits.map((v, i) => {
      const d = new Date(v * 1000);
      if (step >= 20 * 3600) return d.toLocaleDateString([], day);
      const midnight = d.getHours() === 0 && d.getMinutes() === 0;
      if (midnight || i === 0) return d.toLocaleDateString([], day) + (midnight ? "" : " " + d.toLocaleTimeString([], clock));
      return d.toLocaleTimeString([], clock);
    });
  }
  function destroyCharts() {
    for (const c of state.charts) { if (c._ro) c._ro.disconnect(); c.destroy(); }
    state.charts = []; $("charts").replaceChildren();
  }
  const vals = (s) => s.values.filter((v) => v !== null && v !== undefined);
  // the one-line summary of a chart; "pooled" would be nonsense for unrelated series
  function summaryText(series, opts) {
    const unit = opts.unit ? " " + opts.unit : "";
    if (opts.summary === "per-series") {
      return series.map((s) => {
        const v = vals(s); if (!v.length) return null;
        const lo = Math.min(...v), hi = Math.max(...v);
        return opts.perMax ? s.label.toLowerCase() + " max " + int(Math.round(hi)) + unit : s.label.toLowerCase() + " " + (lo === hi ? int(lo) : int(lo) + ".." + int(hi));
      }).filter(Boolean).join(", ");
    }
    const use = opts.summary === "first" ? series.slice(0, 1) : series;
    let lo = Infinity, hi = -Infinity, sum = 0, n = 0;
    for (const s of use) for (const v of vals(s)) { lo = Math.min(lo, v); hi = Math.max(hi, v); sum += v; n++; }
    return n ? "min " + num(lo, 2) + " / avg " + num(sum / n, 2) + " / max " + num(hi, 2) + unit : "";
  }
  // the channel highlighted from the shared legend (matched by label across charts)
  function applyFocus() {
    for (const u of state.charts) {
      // setSeries(i, {focus}) focuses series i whatever the value; null clears the focus
      const idx = state.focusLabel === null ? -1 : u.series.findIndex((x, i) => i && x.label === state.focusLabel);
      u.setSeries(idx > 0 ? idx : null, { focus: true }, false);
    }
    for (const chip of $("chanlegend").children) chip.setAttribute("aria-pressed", chip.dataset.label === state.focusLabel ? "true" : "false");
  }
  function buildChannelLegend(series, colors) {
    const box = $("chanlegend"); box.replaceChildren();
    box.hidden = !series.length;
    if (!series.length) return;
    box.appendChild(el("span", "muted", "Channels (click to highlight one in the downstream charts):"));
    series.forEach((s, i) => {
      const chip = el("button", "chip", s.label.replace(/ \(.*$/, "") + " " + (s.label.match(/\((.*)\)/) || ["", ""])[1]);
      chip.type = "button"; chip.dataset.label = s.label; chip.dataset.key = s.key; chip.setAttribute("aria-pressed", "false");
      chip.style.setProperty("--c", colors[i]);
      chip.addEventListener("click", () => {
        state.focusLabel = state.focusLabel === s.label ? null : s.label;
        if (state.focusLabel !== null && state.mode === "summary") { setMode("all"); return; }
        applyFocus();
      });
      box.appendChild(chip);
    });
  }
  const ASINH_TICKS = [0, 1, 10, 100, 1e3, 1e4, 1e5, 1e6, 1e7];
  function addChart(title, t, series, opts) {
    const box = el("div", "chart"); box.appendChild(el("h3", "", title));
    const st = t.length ? summaryText(series, opts) : "";
    box.appendChild(el("div", "muted sum", st || " "));
    const plot = el("div", "plot"); box.appendChild(plot);
    $("charts").appendChild(box);
    plot.setAttribute("role", "img"); plot.setAttribute("aria-label", title + (st ? ". " + st : ""));
    if (!t.length) { plot.appendChild(el("p", "muted", "no data in this range yet")); return; }
    const n = series.length;
    const many = n > 6;
    if (!many) {  // own legend (static): the uPlot one made cards unequal in height
      const lg = el("div", "lg");
      for (const s of series) { const k = el("span", "", s.label); const sw = el("i"); sw.style.setProperty("--c", s.color); k.prepend(sw); lg.appendChild(k); }
      box.insertBefore(lg, plot);
    }
    const dark = isDark();
    const axis = dark ? "#8b949e" : "#59636e", grid = dark ? "#30363d" : "#e6e8eb";
    const tip = el("div", "tip"); box.appendChild(tip);
    const o = {
      width: Math.max(plot.clientWidth || 300, 200), height: opts.height || (window.innerWidth <= 480 ? 160 : 220),
      cursor: { sync: { key: "rdkb" }, focus: { prox: 30 } },
      focus: { alpha: 0.15 },
      legend: { show: false },
      bands: opts.bands,
      scales: { x: { time: true }, y: opts.asinh ? { distr: 4, asinh: 1, range: (u, lo, hi) => [0, Math.max(hi, 10)] } : {} },
      axes: [{ stroke: axis, grid: { stroke: grid }, space: 70, values: timeTicks },
        Object.assign({ stroke: axis, grid: { stroke: grid }, label: opts.unit || "", size: axisSize },
          opts.asinh ? { splits: (u, ai, lo, hi) => ASINH_TICKS.filter((v) => v >= lo && v <= hi), values: (u, sp) => sp.map((v) => int(v)) } : {})],
      series: [{}].concat(series.map((s, i) => Object.assign({
        label: s.label, stroke: s.color, width: s.width || (many ? 1 : 1.5), spanGaps: false, dash: s.dash,
      }, s.extra || {}))),
      hooks: {
        setCursor: [(u) => {
          const idx = u.cursor.idx;
          if (idx === null || idx === undefined || u.cursor.top < 0) { tip.textContent = ""; return; }
          const when = new Date(u.data[0][idx] * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
          if (many) {
            let best = -1, bd = Infinity;
            for (let i = 1; i < u.series.length; i++) {
              const v = u.data[i][idx]; if (v === null || v === undefined) continue;
              const d = Math.abs(u.valToPos(v, "y") - u.cursor.top);
              if (d < bd) { bd = d; best = i; }
            }
            tip.textContent = best < 0 ? when : when + "  " + u.series[best].label + ": " + num(u.data[best][idx], 2);
          } else {
            tip.textContent = when + "  " + u.series.slice(1).map((x, i) => x.label + ": " + (u.data[i + 1][idx] === null ? "n/a" : num(u.data[i + 1][idx], opts.dec === undefined ? 2 : opts.dec))).join("  ");
          }
        }],
        draw: opts.lines ? [(u) => {
          const ctx = u.ctx; ctx.save(); ctx.strokeStyle = "rgba(128,128,128,0.5)"; ctx.setLineDash([4, 4]);
          for (const v of opts.lines) {
            const y = Math.round(u.valToPos(v, "y", true));
            if (y < u.bbox.top || y > u.bbox.top + u.bbox.height) continue;
            ctx.beginPath(); ctx.moveTo(u.bbox.left, y); ctx.lineTo(u.bbox.left + u.bbox.width, y); ctx.stroke();
          }
          ctx.restore();
        }] : [],
      },
    };
    const u = new uPlot(o, [t].concat(series.map((s) => s.values)), plot);
    // each chart follows its OWN container (never the window or its legend)
    let lastW = o.width;
    u._ro = new ResizeObserver(() => {
      const w = Math.floor(plot.clientWidth);
      if (w >= 120 && Math.abs(w - lastW) >= 2) { lastW = w; u.setSize({ width: w, height: o.height }); }
    });
    u._ro.observe(plot);
    state.charts.push(u);
    return u;
  }
  function fromHistory(h) { return h.series.map((s) => ({ key: s.key, label: s.label, values: s.values })); }
  function chartNote(msg) { const n = $("chartsnote"); n.textContent = msg || ""; n.hidden = !msg; }
  async function loadCharts() {
    if (state.tab !== "history") { state.chartsBuilt = false; return; }
    state.chartsAt = Date.now();
    if (state.status && !state.status.config.history_enabled) { $("nohistory").hidden = false; $("ranges").hidden = true; return; }
    const end = Math.floor(Date.now() / 1000), rng = state.range;
    let data;
    try {
      const metrics = state.mode === "summary" ? ["summary_snr", "summary_ds_power", "summary_us_power", "errors_rate", "locked"] : ["ds_snr", "ds_power", "us_power", "errors_rate", "locked"];
      data = await Promise.all(metrics.map((m) => get("api/v1/history?metric=" + m + "&range=" + rng + "&end=" + end)));
      data.push(await get("api/v1/polls?range=" + rng));
      if (state.mode === "summary") data.push(await get("api/v1/history?metric=ds_snr&range=" + rng + "&end=" + end));
    } catch (e) {
      if (e.status === 404) { $("nohistory").hidden = false; $("ranges").hidden = true; }
      else chartNote("Could not refresh the charts (" + e.message + "), showing the previous ones; retrying.");
      return;
    }
    chartNote("");
    destroyCharts();
    const L = refLines();
    const kindOf = {};
    for (const r of (state.current && state.current.downstream) || []) kindOf[r.channel_id] = r.kind;
    const dsSeries = fromHistory(state.mode === "summary" ? data[6] : data[0]);
    const order = dsSeries.map((s, i) => [freqOf(s.label), i]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const rank = {}; order.forEach(([, i], r) => { rank[i] = r; });
    const colors = dsSeries.map((s, i) => chanColor(rank[i], dsSeries.length));
    buildChannelLegend(dsSeries, colors);
    const dsLines = (h) => fromHistory(h).map((s, i) => Object.assign(s, { color: colors[i] || chanColor(i, h.series.length), dash: kindOf[s.key] === "ofdm" ? [6, 3] : undefined }));
    const band = (h, color) => {
      const [lo, av, hi] = fromHistory(h);
      const rgba = isDark() ? "rgba(88,166,255," : "rgba(9,105,218,";
      return [Object.assign(lo, { label: "Min", color: rgba + "0.45)", width: 1 }), Object.assign(av, { label: "Average", color, width: 2 }),
        Object.assign(hi, { label: "Max", color: rgba + "0.45)", width: 1 })];
    };
    const summary = state.mode === "summary";
    const fill = [{ series: [3, 1], fill: (isDark() ? "rgba(88,166,255," : "rgba(9,105,218,") + "0.16)" }];
    const main = isDark() ? "#58a6ff" : "#0969da";
    const us = fromHistory(data[2]).map((s, i) => Object.assign(s, { color: US_COLORS[i % US_COLORS.length] }));
    if (summary) {
      addChart("Downstream SNR / MER (dB)", data[0].t, band(data[0], main), { unit: "dB", lines: L.ds_snr, summary: "pooled", bands: fill, kind: "summary" });
      addChart("Downstream power (dBmV)", data[1].t, band(data[1], main), { unit: "dBmV", lines: L.ds_power, summary: "pooled", bands: fill, kind: "summary" });
      addChart("Upstream power (dBmV)", data[2].t, band(data[2], main), { unit: "dBmV", lines: L.us_power, summary: "pooled", bands: fill, kind: "summary" });
    } else {
      addChart("Downstream SNR / MER (dB)", data[0].t, dsLines(data[0]), { unit: "dB", lines: L.ds_snr, summary: "pooled" });
      addChart("Downstream power (dBmV)", data[1].t, dsLines(data[1]), { unit: "dBmV", lines: L.ds_power, summary: "pooled" });
      addChart("Upstream power (dBmV)", data[2].t, us, { unit: "dBmV", lines: L.us_power, summary: "pooled" });
    }
    addChart("Codeword errors per minute", data[3].t, fromHistory(data[3]).map((s) => Object.assign(s, { color: NAMED[s.label],
      extra: s.label === "Uncorrectable" ? { points: { show: true, size: 6, fill: NAMED[s.label] } } : {} })), { unit: "per min", asinh: true, summary: "per-series", perMax: true, dec: 0 });
    addChart("Locked channels", data[4].t, fromHistory(data[4]).map((s) => Object.assign(s, { color: NAMED[s.label], extra: { paths: uPlot.paths.stepped({ align: 1 }) } })), { unit: "channels", summary: "per-series", dec: 0 });
    const p = data[5];
    addChart("Poll duration (s) and failed polls", p.t, [
      { label: "duration (s)", values: p.duration_s, color: "#1f6feb" },
      { label: "failed poll", values: p.ok.map((v, i) => (v === 0 ? p.duration_s[i] : null)), color: "#cf222e", extra: { width: 0, points: { show: true, size: 9, fill: "#cf222e" } } },
    ], { unit: "s", summary: "first" });
    applyPending(); applyFocus();
  }
  async function loadEvents() {
    const t = $("events"), note = $("eventsnote");
    let ev;
    try { ev = (await get("api/v1/events?limit=200")).events; } catch (e) { note.textContent = "Could not refresh the events (" + e.message + "), retrying."; note.hidden = false; return; }
    note.hidden = true; state.events = ev; t.replaceChildren();
    const head = el("tr"); for (const h of ["Time", "Kind", "Detail"]) head.appendChild(el("th", "", h));
    const thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
    const tb = el("tbody");
    for (const e of ev) { const r = el("tr"); r.dataset.t = e.ts; r.appendChild(el("td", "", stamp(e.ts))); r.appendChild(el("td", "", e.kind)); r.appendChild(el("td", "", e.detail)); tb.appendChild(r); }
    t.appendChild(tb);
    applyHighlights();
  }
  async function loadLegend() {
    try { state.thresholds = await get("api/v1/thresholds"); } catch (e) { return; }
    const t = $("legend"); t.replaceChildren();
    const head = el("tr"); for (const h of ["Measure", "Good", "Marginal", "Bad", "Notes"]) head.appendChild(el("th", "", h));
    const thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
    const tb = el("tbody");
    for (const r of state.thresholds.rows) {
      const row = el("tr"); row.appendChild(el("td", "", r.measure));
      row.appendChild(el("td", "good", r.good)); row.appendChild(el("td", "marginal", r.marginal));
      row.appendChild(el("td", "bad", r.bad)); row.appendChild(el("td", "", r.notes)); tb.appendChild(row);
    }
    t.appendChild(tb); $("legendnote").textContent = state.thresholds.note;
  }

  /* ---------- system and about ---------- */
  function dl(rows) {
    const d = el("dl", "kv");
    for (const [k, v] of rows) { if (v === null || v === undefined || v === "") continue; d.appendChild(el("dt", "", k)); d.appendChild(el("dd", "", v)); }
    return d;
  }
  function renderSystem() {
    const c = state.current, s = state.status, box = $("system");
    box.replaceChildren();
    if (!c || !s) return;
    const m = c.modem || {}, p = s.poller, cfg = s.config, rq = p.requests || {};
    const sec = (title, rows) => { const d = el("div", "sys"); d.appendChild(el("h2", "", title)); d.appendChild(dl(rows)); box.appendChild(d); };
    sec("Modem", [["Vendor", m.vendor], ["Model", m.model], ["Product type", m.product_type], ["Firmware", m.firmware],
      ["Internet", m.internet_status], ["Uptime", m.uptime_seconds != null ? dur(m.uptime_seconds) : null]]);
    if (window.RDKB && window.RDKB.addr) box.appendChild(window.RDKB.addr.systemTable());
    const reqs = Object.entries(rq).filter(([, r]) => r.count).map(([k, r]) => k + " " + num(r.avg_s) + " s (" + r.count + ")").join(", ");
    sec("Exporter", [["Version", "v" + s.version], ["Poll interval", cfg.poll_interval + " s"], ["Session", cfg.session_mode],
      ["Last poll took", num(p.last_duration_s) + " s"], ["Polls ok / failed", p.scrapes.success + " / " + p.scrapes.error],
      ["Logins", Object.entries(p.logins || {}).map(([k, v]) => k + " " + v).join(", ")], ["Requests (avg, count)", reqs],
      ["Home Assistant (MQTT)", s.mqtt.enabled ? (s.mqtt.connected ? "connected" : "not connected") : "off"],
      ["History", cfg.history_enabled ? "on, " + cfg.retention_days + " days" + (s.db && s.db.size_bytes ? ", " + (s.db.size_bytes / 1048576).toFixed(1) + " MB" : "") : "off"],
      ["Web login", cfg.web_auth ? "on" : "off"]]);
  }

  /* ---------- tabs and hash routing ---------- */
  const TABS = ["overview", "channels", "history", "events", "system", "about"];
  function parseHash() {
    const raw = location.hash.replace(/^#/, ""), [t, q] = raw.split("?");
    return { tab: TABS.includes(t) ? t : "overview", params: new URLSearchParams(q || "") };
  }
  function applyHighlights() {
    const h = state.hl || {};
    for (const [id, attr, val] of [["ds", "ch", h.ch], ["us", "ch", h.ch], ["events", "t", h.t]])
      for (const row of $(id).querySelectorAll("tbody tr")) row.classList.toggle("hl", val !== undefined && row.dataset[attr] === String(val));
  }
  function scrollHl() { const r = document.querySelector("tr.hl"); if (r && r.scrollIntoView) r.scrollIntoView({ block: "center" }); }
  function chipForChannel(ch) { return [...$("chanlegend").children].find((x) => x.dataset && x.dataset.key === String(ch)); }
  function showTab(tab, params) {
    state.tab = tab;
    for (const t of TABS) {
      $("p-" + t).hidden = t !== tab;
      const b = $("tab-" + t); b.setAttribute("aria-selected", t === tab ? "true" : "false"); b.tabIndex = t === tab ? 0 : -1;
    }
    state.hl = {};
    if (params.get("ch")) state.hl.ch = params.get("ch");
    if (params.get("t")) state.hl.t = params.get("t");
    if (tab === "history") {
      const r = Number(params.get("range"));
      if (r && RANGES.some((x) => x[1] === r) && r !== state.range) setRange(r, false);
      const ch = params.get("ch");
      if (ch) {
        if (state.mode !== "all") { state.mode = "all"; syncMode(); state.chartsBuilt = false; }
        state.pendingCh = ch;
      }
      if (!state.chartsBuilt || Date.now() - (state.chartsAt || 0) > 60000) { state.chartsBuilt = true; loadCharts(); } else applyPending();
    }
    applyHighlights();
    if (tab === "channels" || tab === "events") scrollHl();
    if (tab === "system") renderSystem();
  }
  function applyPending() {
    if (!state.pendingCh) return;
    const chip = chipForChannel(state.pendingCh);
    if (chip) { state.focusLabel = chip.dataset.label; applyFocus(); }
    state.pendingCh = null;
  }
  function route() { const h = parseHash(); showTab(h.tab, h.params); }
  function go(hash) { if (location.hash === hash) route(); else location.hash = hash; }
  function buildTabs() {
    const tabs = [...$("tabs").children];
    tabs.forEach((b, i) => {
      b.addEventListener("click", () => go("#" + b.dataset.tab));
      b.addEventListener("keydown", (ev) => {
        const k = { ArrowRight: 1, ArrowLeft: -1 }[ev.key];
        let j = k ? (i + k + tabs.length) % tabs.length : ev.key === "Home" ? 0 : ev.key === "End" ? tabs.length - 1 : -1;
        if (j < 0) return;
        ev.preventDefault(); tabs[j].focus(); go("#" + tabs[j].dataset.tab);
      });
    });
    window.addEventListener("hashchange", route);
  }
  function syncMode() {
    for (const b of $("hmode").children) b.setAttribute("aria-pressed", b.dataset.mode === state.mode ? "true" : "false");
    for (const b of $("hmode").children) b.className = b.dataset.mode === state.mode ? "on" : "";
  }
  function setMode(m) {
    state.mode = m; localStorage.setItem("rdkb.hmode", m); syncMode();
    if (m === "summary") state.focusLabel = null;
    loadCharts();
  }

  /* ---------- refresh ---------- */
  async function refreshLive() {
    try {
      const [c, s] = await Promise.all([get("api/v1/current"), get("api/v1/status")]);
      state.current = c; state.status = s; $("appdown").hidden = true;
      renderHeader(); renderCards(); renderTables(); $("say").textContent = state.assessed ? state.assessed.say : "";
      if (state.tab === "system") renderSystem();
      $("aboutver").textContent = "rdkb-modem-exporter v" + s.version;
      if (window.RDKB && window.RDKB.onLive) window.RDKB.onLive(state);
    } catch (e) { $("appdown").hidden = false; }
  }
  async function refreshSlow() { await Promise.all([loadCharts(), loadEvents()]); if (window.RDKB && window.RDKB.onSlow) window.RDKB.onSlow(state); }
  function setRange(secs, reload) {
    state.range = secs;
    const box = $("ranges");
    for (const x of box.children) { const on = Number(x.dataset.secs) === secs; x.className = on ? "on" : ""; x.setAttribute("aria-pressed", on ? "true" : "false"); }
    if (reload !== false) loadCharts();
  }
  function buildRanges() {
    const box = $("ranges");
    for (const [label, secs] of RANGES) {
      const b = el("button", "", label); b.dataset.secs = secs;
      b.type = "button";
      b.addEventListener("click", () => setRange(secs));
      box.appendChild(b);
    }
    setRange(state.range, false);
    for (const b of $("hmode").children) b.addEventListener("click", () => { if (state.mode !== b.dataset.mode) setMode(b.dataset.mode); });
    syncMode();
  }
  function limitRanges() {
    const keep = state.status ? state.status.config.retention_days * 86400 : 2592000;
    for (const b of $("ranges").children) b.hidden = Number(b.dataset.secs) > keep;
  }
  async function init() {
    buildRanges(); buildTabs();
    const legend = loadLegend();
    await refreshLive(); await legend; limitRanges();
    route();
    await refreshSlow();
    setInterval(() => { if (!document.hidden) tickAge(); }, 1000);
    setInterval(() => { if (!document.hidden) refreshLive(); }, 30000);
    setInterval(() => { if (!document.hidden) refreshSlow(); }, 300000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshLive(); });
  }
  window.RDKB = { state, go, get, el, num, int, mhz, dur, ago, stamp, glyph, sr, plural, bandWord, GLYPH, assess, isDark, failReason };
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (state.chartsBuilt) loadCharts(); if (window.RDKB.onScheme) window.RDKB.onScheme(); });
  init();
})();
