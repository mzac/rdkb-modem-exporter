"use strict";
/* Diagnosis card (Overview): GET api/v1/diagnosis. Findings with possible causes, what to check and
   the evidence; the "If you call your ISP" checklist with a Copy button; a finding can ring the
   related parts of the signal-path scene. No inline style, no inline script (CSP). */
(function () {
  const R = window.RDKB, el = R.el, $ = (id) => document.getElementById(id);
  const ICON = window.RDKB_ICONS || {};
  const SVGNS = "http://www.w3.org/2000/svg";
  const SEV = { info: { band: "good", icon: "information-outline", word: "Note" }, warn: { band: "marginal", icon: "alert-outline", word: "Warning" }, crit: { band: "bad", icon: "alert-octagon-outline", word: "Critical" } };
  const dg = { doc: null, focus: null, open: new Set(), seen: false };

  function icon(name, cls) {
    const s = document.createElementNS(SVGNS, "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); s.setAttribute("class", cls || "hi");
    const p = document.createElementNS(SVGNS, "path"); p.setAttribute("d", ICON[name] || ""); s.appendChild(p);
    return s;
  }
  function button(label, ic, fn) {
    const b = el("button", "dg-btn"); b.type = "button"; if (ic) b.appendChild(icon(ic, "bi")); b.appendChild(document.createTextNode(label));
    b.addEventListener("click", fn); return b;
  }

  /* ---- point at the scene ---- */
  function clearRings() { for (const r of document.querySelectorAll("#flow .diag-ring")) r.remove(); for (const g of document.querySelectorAll("#flow .diag-on")) g.classList.remove("diag-on"); }
  function applyRings() {
    clearRings();
    const f = dg.doc && dg.focus && dg.doc.findings.find((x) => x.id === dg.focus);
    if (!f) return 0;
    let n = 0;
    for (const key of f.focus.scene || []) {
      const g = document.querySelector('#flow [data-k="' + key + '"]'); if (!g || !g.getBBox) continue;
      let b; try { b = g.getBBox(); } catch (e) { continue; }
      if (!b.width || !b.height) continue;
      const r = document.createElementNS(SVGNS, "rect");
      r.setAttribute("class", "diag-ring"); r.setAttribute("x", b.x - 4); r.setAttribute("y", b.y - 4); r.setAttribute("width", b.width + 8); r.setAttribute("height", b.height + 8); r.setAttribute("rx", 8);
      r.setAttribute("aria-hidden", "true"); (g.tagName === "g" ? g : g.parentNode).appendChild(r); // a path cannot hold children g.classList.add("diag-on"); n++;
    }
    return n;
  }
  function setFocus(id) { dg.focus = id; applyRings(); for (const a of document.querySelectorAll(".dg-find")) a.classList.toggle("focus", a.dataset.id === id); }

  /* ---- copy ---- */
  async function copyText(text, note) {
    let ok = false;
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); ok = true; } } catch (e) { /* fall back */ }
    if (!ok) {
      const t = document.createElement("textarea"); t.value = text; t.setAttribute("readonly", ""); t.className = "sr";
      document.body.appendChild(t); t.select();
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      t.remove();
    }
    note.textContent = ok ? "Copied to the clipboard." : "Could not copy: select the text above and copy it by hand.";
    note.classList.toggle("err", !ok);
    setTimeout(() => { note.textContent = ""; }, 5000);
  }

  /* ---- rendering ---- */
  function finding(f) {
    const sv = SEV[f.severity] || SEV.info;
    const d = el("details", "dg-find " + sv.band); d.dataset.id = f.id;
    if (dg.open.has(f.id) || (!dg.seen && f.severity !== "info")) d.open = true;
    const s = el("summary"); s.appendChild(icon(sv.icon, "hi sev"));
    const t = el("span", "dg-t"); t.appendChild(el("strong", "", f.title)); t.appendChild(el("span", "dg-sum", f.summary)); s.appendChild(t);
    s.appendChild(el("span", "dg-chip " + sv.band, sv.word));
    d.appendChild(s);
    const body = el("div", "dg-body");
    if (f.evidence.length) {
      const kv = el("dl", "kv dg-ev");
      for (const e of f.evidence) { kv.appendChild(el("dt", "", e.label)); kv.appendChild(el("dd", "", e.value)); }
      body.appendChild(kv);
    }
    const cols = el("div", "dg-cols");
    const c1 = el("div"); c1.appendChild(el("h3", "", "Possible causes, most likely first"));
    const ol = el("ol"); for (const c of f.causes) ol.appendChild(el("li", "", c)); c1.appendChild(ol); cols.appendChild(c1);
    const c2 = el("div"); c2.appendChild(el("h3", "", "What to check"));
    const ul = el("ul"); for (const c of f.checks) ul.appendChild(el("li", "", c)); c2.appendChild(ul); cols.appendChild(c2);
    body.appendChild(cols);
    const acts = el("div", "dg-acts");
    if ((f.focus.scene || []).length) acts.appendChild(button("Show in the signal path", "crosshairs-gps", () => {
      setFocus(f.id); const fl = $("flow"); if (fl && fl.scrollIntoView) fl.scrollIntoView({ block: "center", behavior: "smooth" });
    }));
    if (f.focus.tab) {
      const q = f.focus.channels && f.focus.channels.length && f.focus.tab === "channels" ? "?ch=" + f.focus.channels[0] : "";
      acts.appendChild(button("Open " + { channels: "Channels", events: "Events", history: "History", system: "System" }[f.focus.tab], null, () => R.go("#" + f.focus.tab + q)));
    }
    body.appendChild(acts); d.appendChild(body);
    d.addEventListener("toggle", () => {
      if (d.open) { dg.open.add(f.id); setFocus(f.id); } else { dg.open.delete(f.id); if (dg.focus === f.id) setFocus(null); }
    });
    return d;
  }
  function isp(doc) {
    const box = el("div", "dg-isp"); const h = el("h3", ""); h.appendChild(icon("clipboard-text-outline", "bi")); h.appendChild(document.createTextNode(doc.isp.intro)); box.appendChild(h);
    const ul = el("ul", "dg-lines"); for (const l of doc.isp.lines) ul.appendChild(el("li", l.startsWith("- ") ? "item" : "", l.replace(/^- /, ""))); box.appendChild(ul);
    const note = el("span", "muted dg-copied"); note.setAttribute("role", "status");
    const row = el("div", "dg-acts"); row.appendChild(button("Copy for the ISP", "content-copy", () => copyText(doc.isp.text, note))); row.appendChild(note);
    box.appendChild(row); return box;
  }
  function render() {
    const box = $("diag"), doc = dg.doc; if (!box || !doc) return;
    const scrollY = window.scrollY;
    box.replaceChildren();
    const sev = doc.status === "crit" ? "bad" : doc.status === "warn" ? "marginal" : "good";
    if (doc.status === "unknown") {
      const c = el("div", "dg-calm na"); c.appendChild(icon("information-outline", "hi big")); const t = el("div"); t.appendChild(el("strong", "", "Waiting for the first reading")); t.appendChild(el("p", "muted", "Nothing to look at yet.")); c.appendChild(t); box.appendChild(c);
    } else if (!doc.findings.length) {
      const c = el("div", "dg-calm good"); c.appendChild(icon("check-circle-outline", "hi big")); const t = el("div");
      t.appendChild(el("strong", "", "No problems found"));
      t.appendChild(el("p", "muted", "Checked " + doc.checked + " rules against the current readings" + (doc.history ? " and the last 7 days of events" : " (history is off, so the rules that need events are skipped)") + "."));
      c.appendChild(t); box.appendChild(c);
    } else {
      box.dataset.sev = sev;
      const n = doc.findings.length;
      box.appendChild(el("p", "dg-head", n + (n === 1 ? " thing" : " things") + " worth a look. These are possible causes, not certainties."));
      const list = el("div", "dg-list"); for (const f of doc.findings) list.appendChild(finding(f)); box.appendChild(list);
      if (doc.isp) box.appendChild(isp(doc));
      dg.seen = true;
    }
    box.appendChild(el("p", "muted dg-note", doc.note));
    if (dg.focus && !doc.findings.some((f) => f.id === dg.focus)) dg.focus = null;
    for (const a of box.querySelectorAll(".dg-find")) a.classList.toggle("focus", a.dataset.id === dg.focus);
    applyRings();
    if (Math.abs(window.scrollY - scrollY) > 1) window.scrollTo(0, scrollY);
  }
  let busy = false;
  async function load() {
    if (busy) return; busy = true;
    try { dg.doc = await R.get("api/v1/diagnosis"); render(); }
    catch (e) { const b = $("diag"); if (b && !dg.doc) b.replaceChildren(el("p", "err muted", "Could not load the diagnosis (" + e.message + ").")); }
    finally { busy = false; }
  }
  // the scene is redrawn on every refresh: draw the rings again
  const flow = R.renderFlow;
  if (flow) R.renderFlow = function () { const r = flow.apply(this, arguments); applyRings(); return r; };
  const live = R.onLive;
  R.onLive = function (s) { if (live) live(s); load(); };
  R.renderDiagnosis = render;
  if (R.state.current) load();
})();
