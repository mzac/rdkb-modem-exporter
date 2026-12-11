"use strict";
/* Addresses (Overview "Network" card, the Internet key figure, the signal-path tooltips and the
   System tab table). Everything public comes from modem.network of /api/v1/current, which the server
   already empties when EXPOSE_WAN_IP=false. Addresses are MASKED by default (203.0.•••.••): a click or
   Enter/Space on one reveals it, the "Hide addresses" switch is remembered in localStorage. Copy
   buttons copy the real value. No inline style, no inline script (CSP). */
(function () {
  const R = window.RDKB, el = R.el, $ = (id) => document.getElementById(id);
  const ICON = window.RDKB_ICONS || {};
  const SVGNS = "http://www.w3.org/2000/svg";
  const KEY = "rdkb.hideaddr";
  const A = { hide: localStorage.getItem(KEY) !== "0", shown: new Set() };

  function icon(name, cls) {
    const s = document.createElementNS(SVGNS, "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); s.setAttribute("class", cls || "hi");
    const p = document.createElementNS(SVGNS, "path"); p.setAttribute("d", ICON[name] || ""); s.appendChild(p);
    return s;
  }
  // 203.0.113.42 -> 203.0.•••.••   2001:db8:100::42/56 -> 2001:db8:••••:••••/56
  function mask(v) {
    v = String(v);
    const m = v.match(/\/\d+$/), suf = m ? m[0] : "", b = m ? v.slice(0, -suf.length) : v;
    if (b.includes(":")) {
      const keep = [];
      for (const p of b.split(":")) { if (!p) break; keep.push(p); if (keep.length === 2) break; }
      return keep.join(":") + ":••••:••••" + suf;
    }
    const o = b.split(".");
    return o.length === 4 ? o[0] + "." + o[1] + ".•••.••" + suf : "•••" + suf;
  }
  const masked = (v) => A.hide && !A.shown.has(v);
  const text = (v) => (v === null || v === undefined || v === "" ? "n/a" : masked(v) ? mask(v) : String(v));
  function paint(e) {
    const v = e.dataset.v, hid = masked(v);
    e.textContent = hid ? mask(v) : v;
    if (A.hide) {
      e.setAttribute("role", "button"); e.tabIndex = 0;
      e.setAttribute("aria-label", hid ? "address hidden, press to show" : "address shown, press to hide");
      e.title = hid ? "Click to show this address" : "Click to hide this address";
    } else { e.removeAttribute("role"); e.removeAttribute("tabindex"); e.removeAttribute("aria-label"); e.removeAttribute("title"); }
    e.classList.toggle("hid", hid);
  }
  function paintAll() { for (const e of document.querySelectorAll(".addr")) paint(e); }
  function span(v) {
    if (v === null || v === undefined || v === "") return el("span", "muted", "n/a");
    if (/^255\.\d+\.\d+\.\d+$/.test(String(v))) return el("span", "addr plain", String(v)); // a netmask is not an address
    const e = el("span", "addr"); e.dataset.v = String(v); paint(e);
    const flip = () => { if (!A.hide) return; if (A.shown.has(e.dataset.v)) A.shown.delete(e.dataset.v); else A.shown.add(e.dataset.v); paintAll(); };
    e.addEventListener("click", flip);
    e.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); flip(); } });
    return e;
  }
  async function copy(v) {
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(v); return true; } } catch (e) { /* fall back */ }
    const t = document.createElement("textarea"); t.value = v; t.setAttribute("readonly", ""); t.className = "sr";
    document.body.appendChild(t); t.select(); let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    t.remove(); return ok;
  }
  function copyBtn(v, what) {
    const b = el("button", "cp"); b.type = "button"; b.appendChild(icon("content-copy", "bi"));
    const s = el("span", "sr", "Copy " + what); b.appendChild(s); b.title = "Copy " + what;
    b.addEventListener("click", async () => {
      const ok = await copy(v);
      b.replaceChildren(icon(ok ? "check" : "alert-outline", "bi"), el("span", "sr", ok ? "Copied" : "Could not copy"));
      b.classList.toggle("ok", ok);
      setTimeout(() => { b.classList.remove("ok"); b.replaceChildren(icon("content-copy", "bi"), el("span", "sr", "Copy " + what)); }, 1600);
    });
    return b;
  }
  function toggleBtn() {
    const b = el("button", "dg-btn hide-btn"); b.type = "button";
    const sync = () => {
      b.replaceChildren(icon(A.hide ? "eye-off-outline" : "eye-outline", "bi"), document.createTextNode(A.hide ? "Addresses hidden" : "Addresses shown"));
      b.setAttribute("aria-pressed", A.hide ? "true" : "false");
      b.title = A.hide ? "Show all addresses" : "Hide all addresses (for screenshots)";
    };
    sync();
    b.addEventListener("click", () => {
      A.hide = !A.hide; A.shown.clear(); localStorage.setItem(KEY, A.hide ? "1" : "0");
      paintAll(); for (const x of document.querySelectorAll(".hide-btn")) x.replaceWith(toggleBtn());
      if (R.onLive && R.state.current) R.onLive(R.state); // tooltips and cards use the same switch
    });
    return b;
  }

  /* ---- data ---- */
  const net = () => { const c = R.state.current; return c && c.modem ? c.modem.network : null; };
  const left = (s) => { const c = R.state.current; if (s === null || s === undefined) return null; return Math.max(0, s - Math.max(0, Date.now() / 1000 - (c && c.ts ? c.ts : Date.now() / 1000))); };
  const lease = (s) => { const v = left(s); return v === null ? null : R.dur(v) + " left"; };
  function line(label, val, copyVal) { // val: node or string
    const row = el("div", "nrow"); row.appendChild(el("span", "nl", label));
    const d = el("span", "nv");
    if (val instanceof Node) d.appendChild(val); else d.textContent = val;
    row.appendChild(d);
    if (copyVal) row.appendChild(copyBtn(copyVal, label.toLowerCase()));
    return row;
  }
  const ipLine = (label, v) => (v ? line(label, span(v), v) : null);
  const ipsLine = (label, list) => (list && list.length ? line(label, listNode(list), list.join(", ")) : null);
  function listNode(list) { const f = el("span", "nlist"); list.forEach((x) => f.appendChild(span(x))); return f; }
  const stateLine = (label, d) => (d && (d.state || d.lease_remaining_s !== null && d.lease_remaining_s !== undefined)
    ? line(label, [d.state, d.lease_remaining_s !== null && d.lease_remaining_s !== undefined ? "lease " + lease(d.lease_remaining_s) : null].filter(Boolean).join(" · ")) : null);
  function sectionBox(title, ic, rows, empty) {
    const s = el("div", "nsec"); const h = el("h3"); h.appendChild(icon(ic, "hi")); h.appendChild(document.createTextNode(title)); s.appendChild(h);
    const have = rows.filter(Boolean);
    if (have.length) for (const r of have) s.appendChild(r); else s.appendChild(el("p", "muted", empty));
    return s;
  }
  function sections(n) {
    const w = n.wan || {}, out = [];
    const shown = n.addresses_shown;
    out.push(sectionBox("IPv4", "ip-network-outline", [
      ipLine("WAN address", w.ipv4), ipLine("Gateway", w.gateway_v4), ipLine("Subnet mask", w.subnet_mask), ipsLine("DNS", w.dns_v4), stateLine("DHCPv4", w.dhcp_v4),
    ], shown ? "No IPv4 address reported." : "Addresses are not shown (EXPOSE_WAN_IP=false)."));
    out.push(sectionBox("IPv6", "ip", [
      ipLine("Address", w.ipv6), ipLine("Delegated prefix", w.delegated_prefix), ipLine("Gateway", w.gateway_v6), ipLine("Link-local", w.link_local), ipsLine("DNS", w.dns_v6), stateLine("DHCPv6", w.dhcp_v6),
    ], shown ? "No IPv6 reported by the modem." : "Addresses are not shown (EXPOSE_WAN_IP=false)."));
    if (n.lan) {
      const l = n.lan;
      out.push(sectionBox("Your side (router mode)", "lan", [
        l.ipv4 ? line("Gateway", span(l.cidr || l.ipv4), l.cidr || l.ipv4) : null, l.mask && !l.cidr ? ipLine("Subnet mask", l.mask) : null,
        l.dhcp_server ? line("DHCP server", /^[\d.]+$/.test(l.dhcp_server) ? span(l.dhcp_server) : l.dhcp_server) : null,
        l.dhcp_lease_s ? line("DHCP lease time", R.dur(l.dhcp_lease_s)) : null,
        l.dhcp_pool ? line("DHCP pool", l.dhcp_pool) : null,
        ipLine("IPv6 gateway", l.gateway_v6), ipLine("IPv6 link-local", l.gateway_ll_v6), ipLine("IPv6 prefix", l.delegated_prefix), ipsLine("IPv6 DNS", l.dns_v6),
      ], "Nothing read."));
    }
    const cm = n.cm, mta = n.mta;
    if (cm || mta) {
      const rows = [];
      if (cm) rows.push(ipLine("Modem (CM) address", cm.ip), ipLine("CM gateway", cm.gateway), ipLine("CM subnet mask", cm.mask), cm.lease_s != null ? line("CM lease", R.dur(cm.lease_s) + " left") : null);
      if (mta) rows.push(ipLine("Phone adapter (MTA)", mta.ip), ipLine("MTA gateway", mta.gateway), ipsLine("MTA DNS", mta.dns), mta.lease_s != null ? line("MTA lease", R.dur(mta.lease_s) + " left") : null);
      out.push(sectionBox("Provider management", "dns-outline", rows, "Nothing read."));
    }
    return out;
  }

  /* ---- the Overview card ---- */
  function render() {
    const box = $("netbody"); if (!box) return;
    if (document.activeElement && box.contains(document.activeElement) && box.dataset.built) return; // do not steal focus
    const n = net(), head = $("nethead");
    box.replaceChildren(); head.replaceChildren(); box.dataset.built = "1";
    if (!n) { box.appendChild(el("p", "muted", R.state.current ? "The modem's addressing pages were not read (yet)." : "Waiting for the first reading.")); return; }
    if (n.mode) head.appendChild(el("span", "nmode " + n.mode, n.mode === "bridge" ? "Bridge mode" : "Router mode"));
    head.appendChild(toggleBtn());
    if (!n.addresses_shown) box.appendChild(el("p", "muted", "Public addresses are not shown: this exporter runs with EXPOSE_WAN_IP=false."));
    const grid = el("div", "ngrid"); for (const s of sections(n)) grid.appendChild(s); box.appendChild(grid);
    box.appendChild(el("p", "muted nnote", "Addresses stay hidden until you click them (the switch above is remembered in this browser); the copy buttons copy the real value. " +
      (n.mode === "bridge" ? "In bridge mode your own router holds the connection to the provider." : "")));
  }

  /* ---- the System tab table ---- */
  function systemTable() {
    const n = net(), d = el("div", "sys"); const h = el("h2", "", "Network"); d.appendChild(h);
    if (!n) { d.appendChild(el("p", "muted", "No addressing information read.")); return d; }
    const bar = el("div", "dg-acts"); bar.appendChild(toggleBtn()); if (n.mode) bar.appendChild(el("span", "nmode " + n.mode, n.mode === "bridge" ? "Bridge mode" : "Router mode")); d.appendChild(bar);
    const t = el("table", "data nettable"), tb = el("tbody");
    const add = (group, label, v) => { if (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) return; const tr = el("tr"); tr.appendChild(el("th", "", group + " " + label)); const td = el("td");
      const raw = Array.isArray(v) ? v : [v];
      if (raw.every((x) => typeof x === "string" && /[.:]/.test(x) && /^[0-9a-fA-F.:/]+$/.test(x))) { raw.forEach((x) => td.appendChild(span(x))); const c = el("td"); c.appendChild(copyBtn(raw.join(", "), (group + " " + label).toLowerCase())); tr.appendChild(td); tr.appendChild(c); }
      else { td.textContent = String(raw.join(", ")); tr.appendChild(td); tr.appendChild(el("td")); }
      tb.appendChild(tr); };
    const w = n.wan || {};
    add("WAN", "IPv4", w.ipv4); add("WAN", "gateway", w.gateway_v4); add("WAN", "DNS (IPv4)", w.dns_v4);
    add("WAN", "IPv6", w.ipv6); add("WAN", "IPv6 gateway", w.gateway_v6); add("WAN", "delegated prefix", w.delegated_prefix); add("WAN", "IPv6 DNS", w.dns_v6); add("WAN", "link-local", w.link_local);
    for (const [k, lab] of [["dhcp_v4", "DHCPv4"], ["dhcp_v6", "DHCPv6"]]) { const x = w[k]; if (x) { add("WAN", lab + " client", x.state); add("WAN", lab + " lease", x.lease_remaining_s != null ? lease(x.lease_remaining_s) : null); } }
    if (n.lan) { const l = n.lan; add("LAN", "gateway", l.cidr || l.ipv4); add("LAN", "DHCP server", l.dhcp_server); add("LAN", "DHCP lease time", l.dhcp_lease_s ? R.dur(l.dhcp_lease_s) : null);
      add("LAN", "IPv6 gateway", l.gateway_v6); add("LAN", "IPv6 prefix", l.delegated_prefix); add("LAN", "IPv6 DNS", l.dns_v6); }
    if (n.cm) { const c = n.cm; add("CM", "address", c.ip); add("CM", "subnet mask", c.mask); add("CM", "gateway", c.gateway); add("CM", "lease", c.lease_s != null ? R.dur(c.lease_s) : null); add("CM", "renew in", c.renew_s != null ? R.dur(c.renew_s) : null); add("CM", "rebind in", c.rebind_s != null ? R.dur(c.rebind_s) : null); }
    if (n.mta) { const c = n.mta; add("MTA", "address", c.ip); add("MTA", "gateway", c.gateway); add("MTA", "DNS", c.dns); add("MTA", "lease", c.lease_s != null ? R.dur(c.lease_s) : null); }
    if (!tb.children.length) d.appendChild(el("p", "muted", n.addresses_shown ? "The modem showed no address information." : "Public addresses are not shown (EXPOSE_WAN_IP=false)."));
    else { t.appendChild(tb); const sc = el("div", "scroll"); sc.appendChild(t); d.appendChild(sc); }
    return d;
  }

  /* ---- jump from the Internet key figure ---- */
  function jump() {
    const c = $("network"); if (!c) return;
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    c.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    const h = c.querySelector("h2"); if (h) { h.tabIndex = -1; h.focus({ preventScroll: true }); }
  }
  // the one-line summary used by the Internet key figure and the tooltips
  function brief() {
    const n = net(); if (!n || !n.wan) return null;
    return n.wan.ipv4 || n.wan.ipv6 || null;
  }

  R.addr = { mask, text, span, copyBtn, systemTable, jump, brief, net, icon, hidden: () => A.hide };
  const live = R.onLive;
  R.onLive = function (s) { if (live) live(s); render(); };
  render();
})();
