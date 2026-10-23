/* SightWatch console — single-file SPA (no build step). */
(() => {
"use strict";

// ------------------------------------------------------------------ helpers
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const app = $("#app");

let TOKEN = localStorage.getItem("sw_token") || "";
let ME = null;
let BRAND = { platform_name: "SightWatch", logo: "", accent: "" };

async function api(path, opts = {}) {
  const headers = opts.headers || {};
  if (!(opts.body instanceof FormData)) headers["Content-Type"] = "application/json";
  if (TOKEN) headers["Authorization"] = "Bearer " + TOKEN;
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401 && ME) { logout(); throw new Error("Session expired — sign in again"); }
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(typeof msg === "string" ? msg : "Request failed");
  }
  return res.status === 204 ? null : res.json();
}

function toast(text, err = false) {
  const el = document.createElement("div");
  el.className = "msg" + (err ? " err" : "");
  el.textContent = text;
  $("#toast").appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

const fmtTime = iso => new Date(iso).toLocaleString("en-US", { timeZone: "America/New_York", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
const nyNow = () => new Date().toLocaleString("en-US", { timeZone: "America/New_York", weekday: "long", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) + " — New York (ET)";
let CLOCK_TIMER = null;
function startClock() {
  clearInterval(CLOCK_TIMER);
  CLOCK_TIMER = setInterval(() => {
    const el = $("#nyclock");
    if (!el) return clearInterval(CLOCK_TIMER);
    el.textContent = nyNow();
  }, 1000);
}
const SOURCES = { smtp: "SMTP", ftp: "FTP", actuate: "Actuate", frigate: "Frigate", deepstream: "Fall AI" };
const ROLES = [["operator", "Operator"], ["manager", "Manager"], ["it", "IT"], ["admin", "Admin"]];
const canSeeKeys = () => ME && (ME.role === "admin" || ME.role === "it");
const STATUS_LABEL = { new: "New", not_a_threat: "Not a threat", incident: "Incident", out_of_zone: "Out of zone", false_alert: "False alert" };
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const callto = p => `<a href="callto:${esc(String(p).replace(/[^+\d]/g, ""))}">${esc(p)}</a>`;

// ---- site connectivity (Hyperping uptime monitors) ----
const UPTIME = { up: "Online", down: "Offline", paused: "Paused",
                 unknown: "Unknown", unmonitored: "Not monitored" };
// cache so every view can paint a status without waiting on a request
let SITE_UP = { configured: false, enabled: false, byId: {}, counts: {}, sites: [] };
const upDot = st => `<span class="sdot ${st}"></span>`;
const upChip = st => `<span class="chip up-${st}" title="${UPTIME[st]}">${upDot(st)}${UPTIME[st]}</span>`;
// live placeholder: refreshSiteStatus() repaints every one of these in place
const upSlot = siteId => `<span data-sitestat="${siteId}">${upSlotHTML(siteId)}</span>`;
function upSlotHTML(siteId) {
  const row = SITE_UP.byId[siteId];
  return row && row.status !== "unmonitored" ? upChip(row.status) : "";
}

function logoHTML() {
  const src = BRAND.logo ? `/api/settings/logo?v=${encodeURIComponent(BRAND.logo)}` : "/assets/sightwatch-logo.png";
  return `<img src="${src}" alt="${esc(BRAND.platform_name)}" class="logoimg">`;
}

function applyBrand() {
  document.title = BRAND.platform_name;
  if (BRAND.accent) document.documentElement.style.setProperty("--brand", BRAND.accent);
  const src = BRAND.logo ? `/api/settings/logo?v=${encodeURIComponent(BRAND.logo)}` : "/assets/sightwatch-logo.png";
  let fav = document.querySelector("link[rel='icon']");
  if (!fav) { fav = document.createElement("link"); fav.rel = "icon"; document.head.appendChild(fav); }
  fav.href = src;
}

function modal(title, bodyHTML, wide = false) {
  const ov = document.createElement("div");
  ov.className = "overlay";
  ov.innerHTML = `<div class="modal${wide ? " wide" : ""}">
    <div class="mh"><h2>${esc(title)}</h2><button class="x" aria-label="Close">×</button></div>
    <div class="mb">${bodyHTML}</div></div>`;
  document.body.appendChild(ov);
  const close = () => ov.remove();
  ov.onclick = e => { if (e.target === ov) close(); };
  $(".x", ov).onclick = close;
  makeDraggable($(".modal", ov));
  return { el: ov, close };
}

function makeDraggable(box) {
  // grab any empty spot on the box (not fields, buttons, links or grids) and drag
  let drag = null;
  box.addEventListener("mousedown", e => {
    if (e.target.closest("input,select,textarea,button,a,pre,video,img,.sch,.checks,label")) return;
    const r = box.getBoundingClientRect();
    if (box.style.position !== "fixed") {
      box.style.position = "fixed";
      box.style.left = r.left + "px";
      box.style.top = r.top + "px";
      box.style.margin = "0";
      box.style.width = r.width + "px";
      box.style.zIndex = 50;
    }
    drag = { dx: e.clientX - r.left, dy: e.clientY - r.top };
    box.style.cursor = "grabbing";
    e.preventDefault();
  });
  window.addEventListener("mousemove", e => {
    if (!drag) return;
    box.style.left = Math.max(0, Math.min(innerWidth - 80, e.clientX - drag.dx)) + "px";
    box.style.top = Math.max(0, Math.min(innerHeight - 60, e.clientY - drag.dy)) + "px";
  });
  window.addEventListener("mouseup", () => { drag = null; box.style.cursor = ""; });
}

// searchable multi-select: chips for selected + search box with a dropdown
// of matches. wireSitePicker(container, options[{id,name}], selectedIds)
function sitePickerHTML(pid, label = "Monitored sites") {
  return `<div class="f"><span style="display:block;font-size:12px;font-weight:600;color:var(--muted);margin-bottom:4px">${esc(label)}</span>
    <div class="picker" id="${pid}">
      <div class="picker-chips"></div>
      <input type="text" class="picker-q" placeholder="Type to search…" autocomplete="off">
      <div class="picker-drop" hidden></div>
    </div></div>`;
}

function wirePicker(root, options, selectedIds) {
  const sel = new Set(selectedIds || []);
  const chips = $(".picker-chips", root);
  const q = $(".picker-q", root);
  const drop = $(".picker-drop", root);
  const drawChips = () => {
    chips.innerHTML = [...sel].map(id => {
      const o = options.find(x => x.id === id);
      return o ? `<span class="chip pickchip">${esc(o.name)} <button data-un="${id}" aria-label="Remove">×</button></span>` : "";
    }).join("") || '<span class="hint">Nothing selected yet.</span>';
    $$("[data-un]", chips).forEach(b => b.onclick = () => { sel.delete(+b.dataset.un); drawChips(); drawDrop(); });
  };
  const drawDrop = () => {
    const term = q.value.toLowerCase().trim();
    const hits = options.filter(o => !sel.has(o.id) && (!term || o.name.toLowerCase().includes(term))).slice(0, 30);
    drop.innerHTML = hits.map(o => `<button class="picker-item" data-add="${o.id}">${esc(o.name)}</button>`).join("")
      || '<div class="picker-item hint" style="cursor:default">No matches.</div>';
    $$("[data-add]", drop).forEach(b => b.onclick = () => {
      sel.add(+b.dataset.add); q.value = ""; drawChips(); drawDrop(); q.focus();
    });
  };
  q.onfocus = () => { drawDrop(); drop.hidden = false; };
  q.oninput = drawDrop;
  document.addEventListener("mousedown", e => { if (!root.contains(e.target)) drop.hidden = true; });
  drawChips();
  return { get: () => [...sel] };
}

// non-blocking floating window: the page behind stays clickable;
// closes only via the X or the Close button
function floatBox(title, bodyHTML, { width = 620 } = {}) {
  const prev = $("#floatwin");
  if (prev) prev.remove();
  const box = document.createElement("div");
  box.className = "modal floatwin";
  box.id = "floatwin";
  const w = Math.min(width, innerWidth - 32);
  box.style.width = w + "px";
  box.style.left = Math.max(16, (innerWidth - w) / 2 + 120) + "px";
  box.style.top = "70px";
  box.innerHTML = `
    <div class="mh"><h2>${esc(title)}</h2><button class="x" aria-label="Close">×</button></div>
    <div class="mb">${bodyHTML}
      <div class="modal-actions"><button class="btn" data-fw-close>Close</button></div>
    </div>`;
  document.body.appendChild(box);
  const close = () => box.remove();
  $(".x", box).onclick = close;
  box.querySelector("[data-fw-close]").onclick = close;
  makeDraggable(box);
  return { el: box, close };
}

// in-page replacements for browser confirm()/prompt()
function confirmBox(message, { title = "Please confirm", okLabel = "Confirm", danger = true } = {}) {
  return new Promise(resolve => {
    const m = modal(title, `<p style="margin-top:0">${esc(message)}</p>
      <div class="modal-actions">
        <button class="btn" id="cb-no">Cancel</button>
        <button class="btn ${danger ? "danger" : "primary"}" id="cb-yes">${esc(okLabel)}</button>
      </div>`);
    $("#cb-no", m.el).onclick = () => { m.close(); resolve(false); };
    $("#cb-yes", m.el).onclick = () => { m.close(); resolve(true); };
  });
}

function inputBox(title, label, { placeholder = "", value = "", type = "text", okLabel = "Save" } = {}) {
  return new Promise(resolve => {
    const m = modal(title, `<form id="ib-f">
      <label class="f"><span>${esc(label)}</span>
        <input type="${type}" id="ib-v" value="${esc(value)}" placeholder="${esc(placeholder)}" autofocus></label>
      <div class="modal-actions">
        <button type="button" class="btn" id="ib-no">Cancel</button>
        <button class="btn primary">${esc(okLabel)}</button>
      </div></form>`);
    $("#ib-no", m.el).onclick = () => { m.close(); resolve(null); };
    $("#ib-f", m.el).onsubmit = e => { e.preventDefault(); const v = $("#ib-v", m.el).value; m.close(); resolve(v); };
  });
}

// ------------------------------------------------------------------ schedule grid component
// 7 days x 96 quarter-hour slots (15-minute resolution)
const SLOTS = 96;
const fullGrid = (fill = false) => Array.from({ length: 7 }, () => Array(SLOTS).fill(fill));

function norm96(grid) {
  // accepts legacy 7x24 hourly grids and expands them to 7x96
  if (!grid || grid.length !== 7) return null;
  return grid.map(r => r.length === SLOTS
    ? r.map(Boolean)
    : Array.from({ length: SLOTS }, (_, i) => !!r[Math.floor(i / 4)]));
}

function schGridHTML(grid, { editable = false, mini = false } = {}) {
  const g = norm96(grid) || fullGrid(true);
  if (mini) {
    // hourly preview: an hour lights up if any of its quarters is on
    let html = `<table class="sch mini readonly"><tr><th class="day"></th>${
      Array.from({ length: 24 }, (_, h) => `<th>${h}</th>`).join("")}</tr>`;
    for (let d = 0; d < 7; d++) {
      html += `<tr><td class="day">${DAYS[d]}</td>`;
      for (let h = 0; h < 24; h++) {
        const on = g[d][h * 4] || g[d][h * 4 + 1] || g[d][h * 4 + 2] || g[d][h * 4 + 3];
        html += `<td class="c ${on ? "on" : ""}" title="${DAYS[d]} ${h}:00"></td>`;
      }
      html += "</tr>";
    }
    return html + "</table>";
  }
  const cls = "sch" + (editable ? "" : " readonly");
  let html = `<table class="${cls}"><tr><th></th>${Array.from({ length: 24 }, (_, h) => `<th colspan="4">${h}</th>`).join("")}</tr>`;
  for (let d = 0; d < 7; d++) {
    html += `<tr><td class="day">${DAYS[d]}</td>`;
    for (let q = 0; q < SLOTS; q++)
      html += `<td class="c${q % 4 === 0 ? " hb" : ""}${g[d][q] ? " on" : ""}" data-d="${d}" data-q="${q}"></td>`;
    html += "</tr>";
  }
  return html + "</table>";
}

function wireSchGrid(container, grid) {
  // rectangle selection: press on a cell, drag — everything inside the
  // rectangle between the start cell and the cursor is painted/cleared
  let g = norm96(grid) || fullGrid(true);
  let anchor = null, base = null, val = false;
  const cells = () => container.querySelectorAll("td.c");
  const repaint = () => cells().forEach(td => td.classList.toggle("on", g[+td.dataset.d][+td.dataset.q]));
  const applyRect = (a, b) => {
    g = base.map(r => [...r]);
    for (let d = Math.min(a.d, b.d); d <= Math.max(a.d, b.d); d++)
      for (let q = Math.min(a.q, b.q); q <= Math.max(a.q, b.q); q++)
        g[d][q] = val;
    repaint();
  };
  container.addEventListener("mousedown", e => {
    const td = e.target.closest("td.c");
    if (!td) return;
    e.preventDefault();
    anchor = { d: +td.dataset.d, q: +td.dataset.q };
    base = g.map(r => [...r]);
    val = !g[anchor.d][anchor.q];
    applyRect(anchor, anchor);
  });
  container.addEventListener("mouseover", e => {
    if (!anchor) return;
    const td = e.target.closest("td.c");
    if (td) applyRect(anchor, { d: +td.dataset.d, q: +td.dataset.q });
  });
  document.addEventListener("mouseup", () => { anchor = null; base = null; });
  return {
    get: () => g.map(r => [...r]),
    set: ng => { g = norm96(ng) || fullGrid(false); repaint(); },
  };
}

// ------------------------------------------------------------------ dynamic forms
function fieldInputHTML(f, val, disabled = false) {
  const dis = disabled ? "disabled" : "";
  const v = val ?? "";
  switch (f.type) {
    case "textarea":
      return `<label class="f"><span>${esc(f.label)}</span><textarea data-fk="${esc(f.key)}" ${dis}>${esc(v)}</textarea></label>`;
    case "select":
      return `<label class="f"><span>${esc(f.label)}</span><select data-fk="${esc(f.key)}" ${dis}>
        <option value="">— select —</option>
        ${(f.options || []).map(o => `<option ${o === v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></label>`;
    case "yesno":
      return `<label class="f"><span>${esc(f.label)}</span><div class="radios" data-fk="${esc(f.key)}">
        <label><input type="radio" name="yn_${esc(f.key)}" value="Yes" ${v === "Yes" ? "checked" : ""} ${dis}> Yes</label>
        <label><input type="radio" name="yn_${esc(f.key)}" value="No" ${v === "No" || !v ? "checked" : ""} ${dis}> No</label>
      </div></label>`;
    case "poc": {
      const p = (v && typeof v === "object") ? v : { label: "", phone: "" };
      return `<label class="f"><span>${esc(f.label)}</span><div class="pocrow" data-fk="${esc(f.key)}" data-ft="poc">
        <input type="text" placeholder="Label" data-p="label" value="${esc(p.label)}" ${dis}>
        <input type="text" placeholder="Enter phone" data-p="phone" value="${esc(p.phone)}" ${dis}>
      </div></label>`;
    }
    case "url":
      return `<label class="f"><span>${esc(f.label)}</span><input type="url" data-fk="${esc(f.key)}" value="${esc(v)}" ${dis}></label>`;
    default: // text, phone
      return `<label class="f"><span>${esc(f.label)}</span><input type="text" data-fk="${esc(f.key)}" value="${esc(v)}" ${dis}></label>`;
  }
}

function collectFormData(fields, container) {
  const data = {};
  fields.forEach(f => {
    const el = container.querySelector(`[data-fk="${CSS.escape(f.key)}"]`);
    if (!el) return;
    if (f.type === "yesno") {
      const r = el.querySelector("input:checked");
      data[f.key] = r ? r.value : "";
    } else if (f.type === "poc") {
      data[f.key] = { label: el.querySelector('[data-p="label"]').value, phone: el.querySelector('[data-p="phone"]').value };
    } else {
      data[f.key] = el.value;
    }
  });
  return data;
}

function fieldValueHTML(f, v) {
  if (v == null || v === "" || (typeof v === "object" && !v.label && !v.phone)) return "";
  if (f.type === "poc") return `${esc(v.label)}${v.label && v.phone ? " · " : ""}${v.phone ? callto(v.phone) : ""}`;
  if (f.type === "phone") return callto(v);
  if (f.type === "url") return `<a href="${esc(v)}" target="_blank" rel="noopener">${esc(v)}</a>`;
  return esc(v);
}

// ------------------------------------------------------------------ auth + boot
function logout() {
  stopAlertStream();
  TOKEN = ""; ME = null;
  localStorage.removeItem("sw_token");
  location.hash = "";
  render();
}

async function boot() {
  try { BRAND = await api("/api/settings/branding"); applyBrand(); } catch {}
  if (TOKEN) { try { ME = await api("/api/auth/me"); } catch { TOKEN = ""; localStorage.removeItem("sw_token"); } }
  render();
}

async function loginView() {
  document.body.classList.remove("mini");
  let setupNeeded = false;
  try { setupNeeded = (await api("/api/auth/setup-needed")).setup_needed; } catch {}

  if (setupNeeded) {
    // very first launch: create the admin account (stored in the database)
    app.innerHTML = `
    <div class="login">
      <div class="card">
        <div class="logo">${logoHTML()}</div>
        <div class="k">First launch — create the administrator account</div>
        <form id="sf">
          <div class="grid2">
            <label class="f"><span>First name</span><input type="text" name="first_name"></label>
            <label class="f"><span>Last name</span><input type="text" name="last_name"></label>
          </div>
          <label class="f"><span>Email</span><input type="email" name="email" required autocomplete="username"></label>
          <label class="f"><span>Password</span><input type="password" name="password" required
            placeholder="Min 8 chars — upper, lower, number, special" autocomplete="new-password"></label>
          <button class="btn primary" style="width:100%;justify-content:center">Create admin & sign in</button>
        </form>
      </div>
    </div>`;
    $("#sf").onsubmit = async e => {
      e.preventDefault();
      const f = new FormData(e.target);
      try {
        const t = await api("/api/auth/setup", { method: "POST", body: JSON.stringify({
          email: f.get("email"), first_name: f.get("first_name"),
          last_name: f.get("last_name"), password: f.get("password") }) });
        TOKEN = t.access_token; localStorage.setItem("sw_token", TOKEN);
        ME = await api("/api/auth/me");
        toast("Administrator account created");
        location.hash = "#/dashboard";
        render();
      } catch (err) { toast(err.message, true); }
    };
    return;
  }

  app.innerHTML = `
  <div class="login">
    <div class="card">
      <div class="logo">${logoHTML()}</div>
      <div class="k">Monitoring console — sign in</div>
      <form id="lf">
        <label class="f"><span>Email</span><input type="email" name="email" required autocomplete="username"></label>
        <label class="f"><span>Password</span><input type="password" name="password" required autocomplete="current-password"></label>
        <button class="btn primary" style="width:100%;justify-content:center">Sign in</button>
      </form>
    </div>
  </div>`;
  $("#lf").onsubmit = async e => {
    e.preventDefault();
    const f = new FormData(e.target);
    try {
      const t = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ email: f.get("email"), password: f.get("password") }) });
      TOKEN = t.access_token; localStorage.setItem("sw_token", TOKEN);
      ME = await api("/api/auth/me");
      location.hash = "#/dashboard";
      render();
    } catch (err) { toast(err.message, true); }
  };
}

// ------------------------------------------------------------------ shell
const ICONS = {
  health: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 12h4l2-5 4 10 2-5h6"/></svg>',
  dash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>',
  sites: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 21s7-5.1 7-11a7 7 0 1 0-14 0c0 5.9 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/></svg>',
  tpl: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>',
  teams: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="8" r="3.2"/><path d="M2.5 20c.8-3.4 3.4-5 6.5-5s5.7 1.6 6.5 5"/><circle cx="17.5" cy="9" r="2.4"/><path d="M16.5 15.2c2.5.3 4.3 1.7 5 4.8"/></svg>',
  users: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="3.5"/><path d="M4.5 20c.9-3.7 3.9-5.5 7.5-5.5s6.6 1.8 7.5 5.5"/></svg>',
  cog: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6a7 7 0 0 0 0 2.4l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.06-.4.1-.8.1-1.2z"/></svg>',
  eye: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
  pen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/></svg>',
  bin: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M8 6V4h8v2M6 6l1 15h10l1-15M10 11v6M14 11v6"/></svg>',
  side: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 6l-5 6 5 6M18 6l-5 6 5 6"/></svg>',
  swap: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 4L3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7"/></svg>',
  play: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 4l13 8-13 8z"/></svg>',
  cam: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2"/></svg>',
  pause: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>',
};

if (localStorage.getItem("sw_mini") === "1") document.body.classList.add("mini");

// ---------------- incidents bell (topbar, every page) ----------------
let BELL_TIMER = null, BELL_DATA = null;

async function refreshBell() {
  try {
    BELL_DATA = await api("/api/alerts?status=new&page=1");
    const badge = $("#bellbadge");
    if (!badge) return;
    const n = BELL_DATA.counts.new;
    badge.hidden = !n;
    badge.textContent = n > 99 ? "99+" : n;
    const drop = $("#belldrop");
    if (drop && !drop.hidden) drop.innerHTML = bellListHTML();
  } catch {}
}

function bellListHTML() {
  const items = (BELL_DATA ? BELL_DATA.items : []).slice(0, 6);
  if (!items.length) return '<div class="bellitem hint" style="cursor:default">No live alerts — all clear.</div>';
  return items.map(a => `
    <button class="bellitem" data-goto="${a.id}">
      <b>${esc(a.site ? a.site.name : a.site_name_raw)}${a.camera ? " — " + esc(a.camera) : ""}</b>
      <span class="hint mono">${SOURCES[a.source]} · ${fmtTime(a.created_at)}</span>
    </button>`).join("");
}

function wireBell() {
  const bell = $("#bell"), drop = $("#belldrop");
  if (!bell) return;
  bell.onclick = e => {
    e.stopPropagation();
    drop.hidden = !drop.hidden;
    if (!drop.hidden) drop.innerHTML = bellListHTML();
  };
  drop.onclick = e => {
    const b = e.target.closest("[data-goto]");
    if (!b) return;
    drop.hidden = true;
    location.hash = `#/alerts/${b.dataset.goto}`;
  };
  document.addEventListener("click", () => { if (drop && !drop.hidden) drop.hidden = true; }, { once: true, capture: false });
  clearInterval(BELL_TIMER);
  refreshBell();
  BELL_TIMER = setInterval(() => { if (ME) refreshBell(); else clearInterval(BELL_TIMER); }, 15000);
}

// ------------- site connectivity pill (topbar, every page) -------------
// Backed by /api/monitors, which is scoped exactly like the Sites page: an
// operator only ever gets the sites their teams cover.
let STAT_TIMER = null;

async function refreshSiteStatus() {
  try {
    const d = await api("/api/monitors");
    SITE_UP = { configured: d.configured, enabled: d.enabled, counts: d.counts || {},
                sites: d.sites || [], last_sync: d.last_sync, byId: {} };
    SITE_UP.sites.forEach(r => { SITE_UP.byId[r.site_id] = r; });
  } catch { return; }
  paintSiteStatus();
}

// repaints the pill plus every status placeholder currently on screen
function paintSiteStatus() {
  $$("[data-sitestat]").forEach(el => { el.innerHTML = upSlotHTML(+el.dataset.sitestat); });
  const wrap = $("#statwrap");
  if (!wrap) return;
  const monitored = SITE_UP.sites.filter(r => r.status !== "unmonitored");
  if (!SITE_UP.configured || !monitored.length) { wrap.hidden = true; return; }
  wrap.hidden = false;
  const down = monitored.filter(r => r.status === "down").length;
  const up = monitored.filter(r => r.status === "up").length;
  const worst = down ? "down" : (up === monitored.length ? "up" : "paused");
  $("#statdot").className = `sdot ${worst}`;
  $("#statlabel").textContent = down ? `${down} site${down > 1 ? "s" : ""} offline`
                                     : `${up}/${monitored.length} online`;
  const drop = $("#statdrop");
  if (drop && !drop.hidden) drop.innerHTML = statListHTML();
}

function statListHTML() {
  const rows = SITE_UP.sites.filter(r => r.status !== "unmonitored")
    .sort((a, b) => (a.status === "down" ? -1 : b.status === "down" ? 1 : a.site_name.localeCompare(b.site_name)));
  if (!rows.length) return '<div class="statitem hint" style="cursor:default">No site monitors yet.</div>';
  const list = rows.map(r => `
    <button class="statitem" data-statsite="${r.site_id}">
      ${upDot(r.status)}<b>${esc(r.site_name)}</b>
      <span class="hint mono">${UPTIME[r.status]}</span>
    </button>`).join("");
  const sync = SITE_UP.last_sync
    ? `<div class="statitem hint" style="cursor:default;font-size:11px">Checked ${fmtTime(SITE_UP.last_sync)} ET</div>` : "";
  return list + sync;
}

function wireSiteStatus() {
  paintSiteStatus();
  const btn = $("#statbtn"), drop = $("#statdrop");
  if (btn) {
    btn.onclick = e => {
      e.stopPropagation();
      const bd = $("#belldrop");
      if (bd) bd.hidden = true;
      drop.hidden = !drop.hidden;
      if (!drop.hidden) {
        drop.innerHTML = statListHTML();
        document.addEventListener("click", () => { drop.hidden = true; }, { once: true });
      }
    };
    drop.onclick = e => {
      e.stopPropagation();
      const b = e.target.closest("[data-statsite]");
      if (!b) return;
      drop.hidden = true;
      openSiteModal(+b.dataset.statsite);
    };
  }
  clearInterval(STAT_TIMER);
  refreshSiteStatus();
  STAT_TIMER = setInterval(() => { if (ME) refreshSiteStatus(); else clearInterval(STAT_TIMER); }, 30000);
}

function shell(active, contentHTML) {
  const admin = ME.role === "admin";
  const links = [
    ["dashboard", "Dashboard", ICONS.dash, true],
    ["sites", "Sites", ICONS.sites, true],
    ["templates", "Templates", ICONS.tpl, true],
    ["teams", "Teams", ICONS.teams, true],
    ["fleet", "Fleet", ICONS.dash, ["admin", "it", "manager"].includes(ME.role)],
    ["health", "Camera health", ICONS.health, ["admin", "it", "manager"].includes(ME.role)],
    ["users", "Users", ICONS.users, admin],
    ["settings", "Settings", ICONS.cog, admin],
  ].filter(l => l[3]);
  app.innerHTML = `
  <aside class="rail">
    <a class="logo" href="#/dashboard" title="${esc(BRAND.platform_name)}" style="justify-content:center">${logoHTML()}</a>
    <button class="collapse" id="collapse" title="Toggle sidebar">${ICONS.side}</button>
    <nav>${links.map(([id, label, icon]) =>
      `<a href="#/${id}" class="${active === id ? "on" : ""}" title="${label}">${icon}<span>${label}</span></a>`).join("")}
    </nav>
    <div class="spacer"></div>
  </aside>
  <main>
    <div class="topbar">
      <div class="clock mono" id="nyclock">${nyNow()}</div>
      <div class="topbar-right">
        <div class="statwrap" id="hwrap" hidden>
          <button class="btn sm hbtn" id="hbtn" title="Camera health (Sight Watch VMS)">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2"/></svg>
            <span id="hlabel">Cameras</span>
          </button>
          <div class="statdrop" id="hdrop" hidden></div>
        </div>
        <div class="statwrap" id="statwrap" hidden>
          <button class="btn sm" id="statbtn" title="Site connectivity">
            <span class="sdot" id="statdot"></span><span id="statlabel">Sites</span>
          </button>
          <div class="statdrop" id="statdrop" hidden></div>
        </div>
        <div class="bellwrap">
          <button class="btn sm" id="bell" title="Latest incidents">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/></svg>
            Incidents<span class="badge" id="bellbadge" hidden></span>
          </button>
          <div class="belldrop" id="belldrop" hidden></div>
        </div>
        <div class="userwrap">
          <button class="btn sm" id="userbtn" title="Account">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="3.5"/><path d="M4.5 20c.9-3.7 3.9-5.5 7.5-5.5s6.6 1.8 7.5 5.5"/></svg>
            ${esc((ME.first_name || ME.full_name || ME.email).split(" ")[0])}
          </button>
          <div class="userdrop" id="userdrop" hidden>
            <div class="userinfo">
              <b>${esc(ME.full_name || ME.email)}</b>
              <span class="hint">${esc(ME.email)}</span>
              <div class="userchips">
                <span class="chip role-${esc(ME.role)}">${esc(ME.role)}</span>
                ${(ME.teams || []).map(t => `<span class="chip">${esc(t.name)}</span>`).join("")}
              </div>
            </div>
            ${admin ? '<button class="useritem" id="gosettings">Settings</button>' : ""}
            <button class="useritem" id="logout">Sign out</button>
          </div>
        </div>
      </div>
    </div>
    ${contentHTML}</main>`;
  wireBell();
  wireSiteStatus();
  wireHealth();
  wireUserMenu();
  startClock();
  $("#collapse").onclick = () => {
    document.body.classList.toggle("mini");
    localStorage.setItem("sw_mini", document.body.classList.contains("mini") ? "1" : "0");
  };
}

function wireUserMenu() {
  const btn = $("#userbtn"), drop = $("#userdrop");
  if (!btn) return;
  btn.onclick = e => {
    e.stopPropagation();
    drop.hidden = !drop.hidden;
    const bd = $("#belldrop");
    if (bd) bd.hidden = true;
    if (!drop.hidden)
      document.addEventListener("click", () => { drop.hidden = true; }, { once: true });
  };
  drop.onclick = e => e.stopPropagation();
  const gs = $("#gosettings");
  if (gs) gs.onclick = () => { drop.hidden = true; location.hash = "#/settings"; };
  $("#logout").onclick = logout;
}

// ---- skeleton screens: shimmering placeholders while a page loads ----
const skelBox = (w, h, extra = "") => `<div class="skel" style="width:${w};height:${h};${extra}"></div>`;

function skelTableHTML(rows = 6) {
  return `
    <div class="pagehead"><div>${skelBox("180px", "26px")}${skelBox("260px", "13px", "margin-top:8px")}</div>${skelBox("110px", "36px")}</div>
    <div class="card"><div class="bd">
      ${Array.from({ length: rows }, () => `<div style="display:flex;gap:16px;align-items:center;margin-bottom:18px">
        ${skelBox("22%", "16px")}${skelBox("18%", "14px")}${skelBox("12%", "14px")}${skelBox("20%", "14px")}${skelBox("10%", "14px")}
      </div>`).join("")}
    </div></div>`;
}

function skelDashHTML() {
  const qrows = Array.from({ length: 7 }, () => `<div style="display:flex;gap:11px;padding:11px 13px;border-bottom:1px solid var(--line)">
      ${skelBox("62px", "42px", "flex:0 0 auto")}
      <div style="flex:1">${skelBox("70%", "14px")}${skelBox("45%", "11px", "margin-top:8px")}</div>
    </div>`).join("");
  return `<div class="dash">
    <div><div class="card"><div class="qsearch">${skelBox("100%", "34px")}</div>${qrows}</div></div>
    <div class="dashright">
      <div style="display:flex;gap:8px">${skelBox("70px", "30px")}${skelBox("95px", "30px")}${skelBox("85px", "30px")}${skelBox("110px", "30px")}</div>
      <div class="card">${skelBox("85%", "400px", "margin:14px auto 0")}<div class="bd">
        ${skelBox("40%", "18px")}${skelBox("70%", "13px", "margin-top:10px")}${skelBox("55%", "13px", "margin-top:8px")}
      </div></div>
    </div>
  </div>`;
}

// ------------------------------------------------------------------ site view modal (read-only)
async function openSiteModal(siteId) {
  let s;
  try { s = await api(`/api/sites/${siteId}`); } catch (e) { return toast(e.message, true); }
  const fields = (s.form_template && s.form_template.fields) || [];
  const rows = fields.map(f => {
    const html = fieldValueHTML(f, s.form_data[f.key]);
    return html ? `<dt>${esc(f.label)}</dt><dd>${html}</dd>` : "";
  }).join("");
  const canEdit = ME.role === "admin" || ME.role === "it" || ME.role === "manager";
  const m = floatBox(s.name, `
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:14px">
      ${canSeeKeys() ? `<span class="chip">Key: ${esc(s.slug.replace(/ /g, "_"))}</span>` : ""}
      ${s.teams.map(t => `<span class="chip">${esc(t.name)}</span>`).join("")}
    </div>
    <dl class="kv">${rows || '<dd class="hint">No details filled in yet.</dd>'}</dl>
    <div class="k" style="margin:18px 0 8px">Connectivity</div>
    <div id="siteuptime"><span class="hint">Checking…</span></div>
    <div class="k" style="margin:18px 0 8px">Monitoring schedule (New York time)</div>
    ${s.schedule_grid ? `<div class="schwrap">${schGridHTML(s.schedule_grid, { mini: true })}</div>`
                      : '<p class="hint" style="margin:0">Monitored around the clock.</p>'}
    ${canEdit ? `<div style="margin-top:18px"><a class="btn primary" href="#/sites/${s.id}/edit">Edit site</a></div>` : ""}
  `, { width: 780 });
  drawSiteUptime(s.id, m.el);
  const editLink = m.el.querySelector("a.btn");
  if (editLink) editLink.onclick = () => m.close();
}

// Per-site Hyperping detail for the site modal. Operators see the status of
// their own sites; the monitor's endpoint stays admin/IT only.
async function drawSiteUptime(siteId, root) {
  const box = $("#siteuptime", root);
  if (!box) return;
  let d;
  try { d = await api(`/api/monitors/sites/${siteId}`); }
  catch { box.innerHTML = '<p class="hint" style="margin:0">Connectivity is unavailable.</p>'; return; }
  if (!d.monitors.length) {
    box.innerHTML = `<p class="hint" style="margin:0">No uptime monitor is linked to this site.${
      canSeeKeys() ? " Name a Hyperping monitor \u201c" + esc(d.site_name) + "\u201d \u2014 or link one in Settings \u2192 Hyperping." : ""}</p>`;
    return;
  }
  box.innerHTML = `
    <div style="margin-bottom:10px">${upChip(d.status)}</div>
    ${d.monitors.map(m => `
      <div class="camrow">
        <span class="mname">${upDot(m.status)}<span>${esc(m.name)}</span></span>
        ${canSeeKeys() && m.url ? `<code class="ep">${esc(m.url)}</code>` : "<span></span>"}
        <span class="hint mono">${UPTIME[m.status]}</span>
        <span class="hint mono">${m.changed_at ? "since " + fmtTime(m.changed_at) : ""}</span>
      </div>`).join("")}`;
}

// ------------------------------------------------------------------ dashboard
const emptyFilters = () => ({ source: "", camera: "", date_from: "", date_to: "", hour_start: "", hour_end: "", site_id: "" });
const dash = { tab: "new", page: 1, pages: 1, counts: {}, items: [], selected: null,
               timer: null, loading: false, media: { mode: null, idx: 0, timer: null },
               q: "", filters: emptyFilters(), filtersOpen: false, sites: null, searchTimer: null };

let PENDING_ALERT = null;   // alert id from a #/alerts/<id> deep link
let LIVE_CAMS = {};         // alert camera name -> {id, name} when live view is configured

// turns the active search box + filter panel into a query-string tail
function filterParams() {
  const f = dash.filters;
  const p = new URLSearchParams();
  if (dash.q.trim()) p.set("q", dash.q.trim());
  if (f.site_id) p.set("site_id", f.site_id);
  if (f.source) p.set("source", f.source);
  if (f.camera.trim()) p.set("camera", f.camera.trim());
  if (f.date_from) p.set("date_from", f.date_from);
  if (f.date_to) p.set("date_to", f.date_to);
  if (f.hour_start !== "") p.set("hour_start", f.hour_start);
  if (f.hour_end !== "") p.set("hour_end", f.hour_end);
  const s = p.toString();
  return s ? "&" + s : "";
}

// true when any filter beyond the status tab is narrowing the queue
function filtersActive() {
  return !!(dash.q.trim() || Object.values(dash.filters).some(v => v !== ""));
}

function mergeSelected() {
  if (!dash.selected) { dash.selected = dash.items[0] || null; return; }
  const fresh = dash.items.find(a => a.id === dash.selected.id);
  if (fresh) dash.selected = fresh;
}

async function loadAlerts(reset = true) {
  if (reset) dash.page = 1;
  const d = await api(`/api/alerts?status=${dash.tab}&page=${dash.page}${filterParams()}`);
  dash.pages = d.pages;
  dash.counts = d.counts;
  if (reset) dash.items = d.items;
  else {
    const seen = new Set(dash.items.map(a => a.id));
    dash.items = dash.items.concat(d.items.filter(a => !seen.has(a.id)));
  }
  mergeSelected();
}

async function pollAlerts() {
  // refresh the newest page and update anything we already show
  const d = await api(`/api/alerts?status=${dash.tab}&page=1${filterParams()}`);
  dash.pages = d.pages;
  dash.counts = d.counts;
  const firstIds = new Set(d.items.map(a => a.id));
  dash.items = d.items.concat(dash.items.filter(a => !firstIds.has(a.id)));
  mergeSelected();
}

function thumbHTML(a) {
  if (a.images && a.images.length) return `<img class="thumb" src="${esc(a.images[0])}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`;
  return `<span class="thumb ph"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2"/></svg></span>`;
}

// status tabs — relocated to the top of the right-hand panel, with the
// Filters toggle sitting alongside them
function tabsHTML() {
  const c = dash.counts;
  const tabs = [
    ["new", "Live", c.new], ["resolved", "Resolved", c.resolved],
    ["incident", "Incident", c.incident], ["out_of_zone", "Out of zone", c.out_of_zone],
    ["false_alert", "False", c.false_alert], ["all", "All", ""],
  ];
  return `<div class="tabsbar">
    <div class="tabs">${tabs.map(([id, label, n]) =>
      `<button data-tab="${id}" class="${dash.tab === id ? "on" : ""}">${label}${n !== "" && n != null ? `<span class="n">${n}</span>` : ""}</button>`).join("")}</div>
    <button class="btn sm ${dash.filtersOpen || filtersActive() ? "primary" : ""}" id="togglefilters">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 5h18M6 12h12M10 19h4"/></svg>
      Filters${filtersActive() ? " ·" : ""}
    </button>
  </div>`;
}

function filterPanelHTML() {
  const f = dash.filters;
  const sites = dash.sites || [];
  const srcOpts = Object.entries(SOURCES).map(([v, label]) =>
    `<option value="${v}" ${f.source === v ? "selected" : ""}>${label}</option>`).join("");
  const siteOpts = sites.map(s =>
    `<option value="${s.id}" ${String(f.site_id) === String(s.id) ? "selected" : ""}>${esc(s.name)}</option>`).join("");
  return `<div class="card filterpanel"><div class="bd">
    <div class="fphead"><span class="k">Search alerts</span>
      <button class="x" id="closefilters" aria-label="Close">×</button></div>
    <div class="grid2">
      <label class="f"><span>Date from (ET)</span><input type="date" id="f_from" value="${esc(f.date_from)}"></label>
      <label class="f"><span>Date to (ET)</span><input type="date" id="f_to" value="${esc(f.date_to)}"></label>
      <label class="f"><span>Start hour (0–23 ET)</span><input type="number" min="0" max="23" id="f_hs" value="${esc(f.hour_start)}" placeholder="Any"></label>
      <label class="f"><span>End hour (0–23 ET)</span><input type="number" min="0" max="23" id="f_he" value="${esc(f.hour_end)}" placeholder="Any"></label>
      <label class="f"><span>Site</span><select id="f_site"><option value="">All sites</option>${siteOpts}</select></label>
      <label class="f"><span>Source</span><select id="f_source"><option value="">All sources</option>${srcOpts}</select></label>
    </div>
    <label class="f"><span>Camera</span><select id="f_camera" ${f.site_id ? "" : "disabled"}>
      <option value="">${f.site_id ? "All cameras" : "Pick a site first"}</option>
      ${f.camera ? `<option selected>${esc(f.camera)}</option>` : ""}
    </select></label>
    <div class="modal-actions">
      <button class="btn" id="f_clear">Clear</button>
      <button class="btn primary" id="f_search">Search</button>
    </div>
  </div></div>`;
}

function queueListHTML() {
  const items = dash.items.map(a => `
    <button class="qitem ${dash.selected && dash.selected.id === a.id ? "on" : ""}" data-id="${a.id}">
      ${thumbHTML(a)}
      <span class="body">
        <span class="t1"><b>${esc(a.site ? a.site.name : a.site_name_raw)}</b>
          ${a.status === "new" ? '<span class="pulse" title="awaiting review"></span>' : `<span class="chip st-${a.status}">${STATUS_LABEL[a.status]}</span>`}</span>
        <span class="t2">
          <span class="chip src-${a.source}">${SOURCES[a.source]}</span>
          ${a.camera ? `<span class="chip">${esc(a.camera)}</span>` : ""}
          <span class="time">${fmtTime(a.created_at)}</span>
        </span>
      </span>
    </button>`).join("");
  const more = dash.page < dash.pages
    ? '<div class="loadmore hint" id="loadmore">Scroll for more…</div>' : "";
  const empty = filtersActive()
    ? '<div class="empty-state">No alerts match these filters.<br><span class="hint">Adjust or clear the filters to see more.</span></div>'
    : '<div class="empty-state">No alerts in this view.<br><span class="hint">New alerts appear here as cameras report in.</span></div>';
  return `<div class="queue" id="queuescroll">${items || empty}${more}</div>`;
}

function queueHTML() {
  return `<div class="card">
    <div class="qsearch">
      <input type="search" id="qsearch" placeholder="Search within alert queue…" value="${esc(dash.q)}" autocomplete="off">
    </div>
    <div id="queuelist">${queueListHTML()}</div>
  </div>`;
}

function videoPlayerHTML(clip) {
  return `<div class="player rounded"><video src="${esc(clip)}" controls autoplay muted loop playsinline></video></div>`;
}

// Actuate alerts keep the frame that TRIGGERED the alert as images[0] and the
// scraped burst after it — the slideshow runs over the burst only, with the
// trigger frame shown as its own pane (like the source platform does).
const isActuateBurst = a => a && a.source === "actuate" && (a.images || []).length > 1;
function carFrames(a) {
  const imgs = (a && a.images) || [];
  return isActuateBurst(a) ? imgs.slice(1) : imgs;
}

function snapsHTML(a) {
  if (!isActuateBurst(a)) return snapPlayerHTML(carFrames(a));
  return `<div class="mediasplit">
    <div class="player rounded">
      <img id="trigimg" src="${esc(a.images[0])}" alt="trigger frame" title="Frame that triggered the alert — click to enlarge">
      <span class="trigtag">Trigger</span>
    </div>
    ${snapPlayerHTML(carFrames(a))}
  </div>`;
}

function snapPlayerHTML(imgs) {
  const i = Math.min(dash.media.idx, imgs.length - 1);
  let inner = `<img id="carimg" src="${esc(imgs[i])}" alt="alert snapshot" title="Click to enlarge">`;
  if (imgs.length > 1) {
    inner += `
    <button class="car-arrow l" data-car="-1" aria-label="Previous">‹</button>
    <button class="car-arrow r" data-car="1" aria-label="Next">›</button>
    <div class="carbar">
      <button class="carplay" id="carplay" title="Play / pause">${dash.media.paused ? ICONS.play : ICONS.pause}</button>
      <input type="range" id="carscrub" min="0" max="${imgs.length - 1}" step="1" value="${i}" title="Select frame">
      <span class="carcount" id="carcount">${i + 1} / ${imgs.length}</span>
    </div>`;
  }
  return `<div class="player rounded">${inner}</div>`;
}

// keeps every visible control (inline player + lightbox) on the same frame
function syncCarUI() {
  const a = dash.selected;
  const imgs = carFrames(a);
  if (!imgs.length) return;
  const i = Math.min(dash.media.idx, imgs.length - 1);
  const label = `${i + 1} / ${imgs.length}`;
  const set = (sel, fn) => { const el = $(sel); if (el) fn(el); };
  set("#carimg", el => { el.src = imgs[i]; });
  set("#carscrub", el => { el.value = i; });
  set("#carcount", el => { el.textContent = label; });
  set("#carplay", el => { el.innerHTML = dash.media.paused ? ICONS.play : ICONS.pause; });
  set("#lbimg", el => { el.src = imgs[i]; });
  set("#lbscrub", el => { el.value = i; });
  set("#lbcount", el => { el.textContent = label; });
  set("#lbplay", el => { el.innerHTML = dash.media.paused ? ICONS.play : ICONS.pause; });
}

// manual frame step — selecting a frame pauses the slideshow
function stepFrame(d) {
  const n = carFrames(dash.selected).length;
  if (!n) return;
  dash.media.paused = true;
  dash.media.idx = (Math.min(dash.media.idx, n - 1) + d + n) % n;
  syncCarUI();
}

function togglePlay() {
  dash.media.paused = !dash.media.paused;
  syncCarUI();
}

// ---- lightbox: enlarged snapshot view with the same slideshow controls ----
function lbKeys(e) {
  if (e.key === "Escape") closeLightbox();
  else if (e.key === "ArrowLeft") stepFrame(-1);
  else if (e.key === "ArrowRight") stepFrame(1);
  else if (e.key === " ") { e.preventDefault(); togglePlay(); }
}

function closeLightbox() {
  const ov = $("#lightbox");
  if (ov) ov.remove();
  document.removeEventListener("keydown", lbKeys);
}

function openLightbox(staticSrc) {
  // openLightbox("url") -> enlarged single frame (e.g. the trigger frame);
  // openLightbox()      -> enlarged slideshow over the current frame set
  const single = typeof staticSrc === "string";
  const frames = carFrames(dash.selected);
  const i = Math.min(dash.media.idx, frames.length - 1);
  const src = single ? staticSrc : frames[i];
  if (!src) return;
  closeLightbox();
  const multi = !single && frames.length > 1;
  const ov = document.createElement("div");
  ov.className = "lightbox";
  ov.id = "lightbox";
  ov.innerHTML = `
    <button class="lb-x" aria-label="Close">×</button>
    <img ${single ? "" : 'id="lbimg"'} src="${esc(src)}" alt="alert snapshot" draggable="false">
    ${multi ? `
    <button class="car-arrow l" data-lbcar="-1" aria-label="Previous">‹</button>
    <button class="car-arrow r" data-lbcar="1" aria-label="Next">›</button>
    <div class="carbar lbbar">
      <button class="carplay" id="lbplay" title="Play / pause">${dash.media.paused ? ICONS.play : ICONS.pause}</button>
      <input type="range" id="lbscrub" min="0" max="${frames.length - 1}" step="1" value="${i}" title="Select frame">
      <span class="carcount" id="lbcount">${i + 1} / ${frames.length}</span>
    </div>` : ""}`;
  document.body.appendChild(ov);
  ov.onclick = e => { if (e.target === ov) closeLightbox(); };
  $(".lb-x", ov).onclick = closeLightbox;
  $$("[data-lbcar]", ov).forEach(b => b.onclick = () => stepFrame(+b.dataset.lbcar));
  const sc = $("#lbscrub", ov);
  if (sc) sc.oninput = () => { dash.media.paused = true; dash.media.idx = +sc.value; syncCarUI(); };
  const pb = $("#lbplay", ov);
  if (pb) pb.onclick = togglePlay;
  document.addEventListener("keydown", lbKeys);

  // mouse-wheel zoom + drag-to-pan (double-click resets)
  const im = ov.querySelector("img");
  const Z = { s: 1, x: 0, y: 0 };
  const apply = () => { im.style.transform = `translate(${Z.x}px, ${Z.y}px) scale(${Z.s})`; };
  ov.addEventListener("wheel", e => {
    e.preventDefault();
    Z.s = Math.max(1, Math.min(8, Z.s * (e.deltaY < 0 ? 1.15 : 1 / 1.15)));
    if (Z.s === 1) { Z.x = 0; Z.y = 0; }
    apply();
  }, { passive: false });
  let drag = null;
  im.addEventListener("pointerdown", e => {
    e.preventDefault();
    drag = { x: e.clientX - Z.x, y: e.clientY - Z.y };
    im.setPointerCapture(e.pointerId);
    im.style.cursor = "grabbing";
  });
  im.addEventListener("pointermove", e => {
    if (!drag) return;
    Z.x = e.clientX - drag.x;
    Z.y = e.clientY - drag.y;
    apply();
  });
  im.addEventListener("pointerup", () => { drag = null; im.style.cursor = "grab"; });
  im.addEventListener("dblclick", () => { Z.s = 1; Z.x = 0; Z.y = 0; apply(); });
}

function mediaHTML(a) {
  const clip = a.clip_path || a.clip_url;
  const imgs = a.images || [];
  if (!clip && !imgs.length) return "";          // nothing to show — hide the whole block
  const hasBoth = clip && imgs.length;
  // when the alert has both, side-by-side is the DEFAULT; "Change view"
  // flips to the single chooser (clip / snapshots) and back
  if (dash.media.both === undefined) dash.media.both = true;
  const showBoth = hasBoth && dash.media.both;
  // the clip/snapshots chooser picks which single view is shown
  let mode = dash.media.mode === "images" ? "images" : "video";
  if (!clip) mode = "images";
  if (!imgs.length) mode = "video";
  dash.media.mode = mode;

  let controls = "";
  if (hasBoth) {
    controls = `<div class="mediatoggle">
      <button id="changeview" class="${showBoth ? "on" : ""}">${ICONS.swap} ${showBoth ? "Single view" : "Show both"}</button>
    </div>`;
    if (!showBoth) controls += `<div class="mediatoggle">
      <button data-m="video" class="${mode === "video" ? "on" : ""}">Video clip</button>
      <button data-m="images" class="${mode === "images" ? "on" : ""}">Snapshots (${imgs.length})</button>
    </div>`;
  }

  let inner;
  if (showBoth) inner = `<div class="mediasplit">${videoPlayerHTML(clip)}${snapPlayerHTML(carFrames(a))}</div>`;
  else if (mode === "video") inner = videoPlayerHTML(clip);
  else inner = snapsHTML(a);
  return `${controls}${inner}`;
}

// ---- live view: MSE video over the platform's authenticated WS proxy ----
let LIVE_WS = null;

function closeLiveView() {
  if (LIVE_WS) { try { LIVE_WS.close(); } catch {} LIVE_WS = null; }
  const ov = $("#liveview");
  if (ov) ov.remove();
  document.removeEventListener("keydown", liveKeys);
}

function liveKeys(e) { if (e.key === "Escape") closeLiveView(); }

function openLiveView(cam) {
  closeLightbox();
  closeLiveView();
  const ov = document.createElement("div");
  ov.className = "lightbox";
  ov.id = "liveview";
  ov.innerHTML = `
    <button class="lb-x" aria-label="Close">×</button>
    <div class="livewrap">
      <div class="livehdr mono"><span class="livedot"></span>LIVE — ${esc(cam.name)}<span class="hint" id="livestate" style="margin-left:10px">connecting…</span></div>
      <video id="livevid" autoplay muted playsinline></video>
    </div>`;
  document.body.appendChild(ov);
  ov.onclick = e => { if (e.target === ov) closeLiveView(); };
  $(".lb-x", ov).onclick = closeLiveView;
  document.addEventListener("keydown", liveKeys);

  const video = $("#livevid", ov);
  const state = $("#livestate", ov);
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/api/live/ws?cam=${cam.id}&token=${encodeURIComponent(TOKEN)}`);
  LIVE_WS = ws;
  ws.binaryType = "arraybuffer";
  let ms = null, sb = null;
  const queue = [];

  const feed = () => {
    if (!sb || sb.updating || !queue.length) return;
    try { sb.appendBuffer(queue.shift()); } catch {}
    // stay near the live edge if we drift behind
    if (video.buffered.length) {
      const end = video.buffered.end(video.buffered.length - 1);
      if (end - video.currentTime > 3) video.currentTime = end - 0.5;
    }
  };

  ws.onopen = () => {
    // go2rtc MSE handshake: we announce the codecs the browser can play
    ws.send(JSON.stringify({ type: "mse",
      value: "avc1.640029,avc1.64002A,avc1.640033,hvc1.1.6.L153.B0,mp4a.40.2,mp4a.40.5,opus" }));
    state.textContent = "starting stream…";
  };
  ws.onmessage = e => {
    if (typeof e.data === "string") {
      let m; try { m = JSON.parse(e.data); } catch { return; }
      if (m.type === "mse" && m.value) {
        ms = new MediaSource();
        video.src = URL.createObjectURL(ms);
        ms.addEventListener("sourceopen", () => {
          sb = ms.addSourceBuffer(m.value);
          sb.mode = "segments";
          sb.addEventListener("updateend", feed);
          state.textContent = "";
        });
      } else if (m.type === "error") {
        state.textContent = "stream error — check the camera's RTSP source";
      }
    } else {
      queue.push(e.data);
      feed();
    }
  };
  ws.onerror = () => { state.textContent = "connection failed"; };
  ws.onclose = () => { if ($("#liveview")) state.textContent = state.textContent || "disconnected"; };
}

function detailHTML() {
  const a = dash.selected;
  if (!a) return `<div class="card"><div class="empty-state">Select an alert from the queue to review it.</div></div>`;
  const acts = ["not_a_threat", "incident", "out_of_zone", "false_alert"].map(s =>
    `<button class="btn ${a.status === s ? "primary" : ""}" data-act="${s}">${STATUS_LABEL[s]}</button>`).join("");
  return `<div class="card detail">
    <div id="media">${mediaHTML(a)}</div>
    <div class="bd">
      <div class="meta">
        ${a.site ? `<button class="site" data-site="${a.site.id}">${esc(a.site.name)}</button>`
                 : `<span class="site" style="text-decoration:none;color:var(--muted);cursor:default">${esc(a.site_name_raw)}</span>`}
        ${a.site ? upSlot(a.site.id) : ""}
        ${a.camera ? `<span class="mono">${esc(a.camera)}</span>` : ""}
        <span class="chip src-${a.source}">${SOURCES[a.source]}</span>
        <span class="time mono" style="color:var(--muted)">${fmtTime(a.created_at)} ET</span>
      </div>
      ${a.message ? `<p style="margin:12px 0 0">${esc(a.message)}</p>` : ""}
      ${a.label ? `<p class="k" style="margin:10px 0 0">Detected: ${esc(a.label)}</p>` : ""}
      <div class="actions">${acts}
        <button class="btn" data-act="new" ${a.status === "new" ? "disabled" : ""}>Reopen</button>
        ${LIVE_CAMS[a.camera] ? '<button class="btn dark" id="livebtn">● Live view</button>' : ""}
        ${a.external_url ? `<a class="btn" href="${esc(a.external_url)}" target="_blank" rel="noopener">Open in source</a>` : ""}
        <button class="btn" id="copylink">Copy link</button>
      </div>
      ${a.handled_by ? `<p class="hint" style="margin-top:12px">Handled by ${esc(a.handled_by.full_name || a.handled_by.email)} · ${a.handled_at ? fmtTime(a.handled_at) : ""}</p>` : ""}
    </div>
  </div>`;
}

function startCarousel() {
  clearInterval(dash.media.timer);
  const a = dash.selected;
  if (!a || !(dash.media.both || dash.media.mode === "images")) return;
  const frames = carFrames(a);
  if (frames.length < 2) return;
  // no clip but a burst of scraped frames -> play them fast so the sequence
  // reads like a video; otherwise keep the relaxed slideshow pace
  const videoLike = !(a.clip_path || a.clip_url) && frames.length > 3;
  dash.media.timer = setInterval(() => {
    if (!location.hash.startsWith("#/dashboard") && location.hash !== "") return clearInterval(dash.media.timer);
    if (!$("#carimg") && !$("#lbimg")) return clearInterval(dash.media.timer);
    if (dash.media.paused) return;        // user paused / is picking a frame
    dash.media.idx = (dash.media.idx + 1) % frames.length;
    syncCarUI();
  }, videoLike ? 250 : 2200);
}

function redrawQueue() {
  const list = $("#queuelist");
  if (!list) return;
  const scroller = $("#queuescroll");
  const pos = scroller ? scroller.scrollTop : 0;
  list.innerHTML = queueListHTML();      // only the list — leaves the search box (and its focus) alone
  const ns = $("#queuescroll");
  if (ns) ns.scrollTop = pos;
  wireDash(true);
}

function redrawTabs() {
  const bar = $("#tabsbar");
  if (!bar) return;
  bar.innerHTML = tabsHTML();
  wireTabs();
}

async function dashboardView() {
  if (PENDING_ALERT) {
    const id = PENDING_ALERT; PENDING_ALERT = null;
    try {
      dash.selected = await api(`/api/alerts/${id}`);
      dash.tab = "all";
      dash.media = { mode: null, idx: 0, timer: null };
      await loadAlerts(true);
      const fresh = dash.items.find(a => a.id === +id);
      if (fresh) dash.selected = fresh;
    } catch (e) { toast("Alert not found or not visible to you", true); }
  }
  if (!dash.items.length && !dash.counts.new) {
    shell("dashboard", skelDashHTML());
    await loadAlerts(true);
  }
  if (dash.sites === null) {
    try { dash.sites = await api("/api/sites"); } catch { dash.sites = []; }
  }
  try {
    const cams = await api("/api/live/cameras");
    LIVE_CAMS = {};
    cams.forEach(c => { if (c.enabled) LIVE_CAMS[c.name] = c; });
  } catch {}
  shell("dashboard", `
    <div class="dash">
      <div id="queue">${queueHTML()}</div>
      <div class="dashright">
        <div id="tabsbar">${tabsHTML()}</div>
        ${dash.filtersOpen ? `<div class="fpanchor"><div id="filterpanel">${filterPanelHTML()}</div></div>` : ""}
        <div id="detail">${detailHTML()}</div>
      </div>
    </div>`);
  wireDash();
  startCarousel();
  startAlertStream();
  clearInterval(dash.timer);
  dash.timer = setInterval(() => {
    if (!location.hash.startsWith("#/dashboard")) return clearInterval(dash.timer);
    refreshDash();          // slow fallback; the SSE stream does the fast path
  }, 8000);
}

const mediaSig = a => a ? `${a.id}|${(a.images || []).length}|${a.clip_path || a.clip_url || ""}|${a.media_at || ""}` : "";
let REFRESHING = false;

async function refreshDash() {
  if (REFRESHING) return;
  if (!location.hash.startsWith("#/dashboard") && location.hash !== "") return;
  REFRESHING = true;
  try {
    const before = mediaSig(dash.selected);
    await pollAlerts(); redrawQueue(); redrawTabs();
    // scraped frames/clip arrive in the background — refresh the player
    // when the selected alert's media set grows (stops once scraping ends)
    if (mediaSig(dash.selected) !== before) {
      $("#detail").innerHTML = detailHTML();
      wireDash(); startCarousel();
    }
  } catch {} finally { REFRESHING = false; }
}

// SSE push: the server pings the moment an alert lands or media is scraped,
// so the queue updates instantly instead of waiting out the poll interval
let ALERT_STREAM = null;
function startAlertStream() {
  if (ALERT_STREAM || !TOKEN) return;
  try {
    ALERT_STREAM = new EventSource(`/api/alerts/stream?token=${encodeURIComponent(TOKEN)}`);
    ALERT_STREAM.onmessage = () => refreshDash();
    // on error EventSource reconnects by itself (retry: 3000 from the server)
  } catch {}
}

function stopAlertStream() {
  if (ALERT_STREAM) { ALERT_STREAM.close(); ALERT_STREAM = null; }
}

// tab bar + Filters toggle — wired on their own so redrawTabs() can reuse it
function wireTabs() {
  $$("[data-tab]").forEach(b => b.onclick = async () => {
    dash.tab = b.dataset.tab;
    dash.filters = emptyFilters();   // filters belong to the tab they were set on
    dash.filtersOpen = false;
    dash.page = 1;
    await loadAlerts(true); dashboardView();
  });
  const tf = $("#togglefilters");
  if (tf) tf.onclick = () => { dash.filtersOpen = !dash.filtersOpen; dashboardView(); };
}

function readFilterInputs() {
  const g = id => { const el = $("#" + id); return el ? el.value.trim() : ""; };
  dash.filters = {
    date_from: g("f_from"), date_to: g("f_to"),
    hour_start: g("f_hs"), hour_end: g("f_he"),
    site_id: g("f_site"), source: g("f_source"), camera: g("f_camera"),
  };
}

function wireDash(queueOnly = false) {
  wireTabs();
  $$(".qitem").forEach(b => b.onclick = () => {
    closeLightbox();
    closeLiveView();
    dash.selected = dash.items.find(a => a.id === +b.dataset.id);
    dash.media = { mode: null, idx: 0, timer: dash.media.timer, paused: false };
    $("#detail").innerHTML = detailHTML();
    wireDash(); startCarousel(); redrawQueue();
  });
  // infinite scroll: load the next page when close to the bottom
  const scroller = $("#queuescroll");
  if (scroller && !scroller.dataset.wired) {
    scroller.dataset.wired = "1";
    scroller.addEventListener("scroll", async () => {
      if (dash.loading || dash.page >= dash.pages) return;
      if (scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 120) return;
      dash.loading = true;
      try { dash.page += 1; await loadAlerts(false); redrawQueue(); }
      catch {} finally { dash.loading = false; }
    });
  }
  // left-hand quick search — debounced; redraws only the list so focus is kept
  const qs = $("#qsearch");
  if (qs && !queueOnly) qs.oninput = () => {
    dash.q = qs.value;
    clearTimeout(dash.searchTimer);
    dash.searchTimer = setTimeout(async () => {
      dash.page = 1;
      try { await loadAlerts(true); } catch {}
      redrawQueue(); redrawTabs();
    }, 350);
  };
  if (queueOnly) return;
  // filter panel controls
  const fsite = $("#f_site");
  if (fsite) {
    const fillCams = async () => {
      const sel = $("#f_camera");
      if (!sel) return;
      if (!fsite.value) {
        sel.innerHTML = '<option value="">Pick a site first</option>';
        sel.disabled = true;
        return;
      }
      sel.disabled = false;
      const keep = dash.filters.camera;
      sel.innerHTML = '<option value="">All cameras</option>';
      try {
        const cams = await api(`/api/alerts/cameras?site_id=${fsite.value}`);
        sel.innerHTML = '<option value="">All cameras</option>'
          + cams.map(c => `<option ${c === keep ? "selected" : ""}>${esc(c)}</option>`).join("");
      } catch {}
    };
    fsite.onchange = fillCams;
    if (fsite.value) fillCams();   // site already selected when the panel opened
  }
  const fsearch = $("#f_search");
  if (fsearch) fsearch.onclick = async () => {
    readFilterInputs();
    dash.page = 1;
    dash.filtersOpen = false;   // panel closes on search; the Filters button stays highlighted
    try { await loadAlerts(true); } catch (e) { return toast(e.message, true); }
    dashboardView();
  };
  const fclear = $("#f_clear");
  if (fclear) fclear.onclick = async () => {
    dash.filters = emptyFilters();
    dash.page = 1;
    try { await loadAlerts(true); } catch {}
    dashboardView();
  };
  const fclose = $("#closefilters");
  if (fclose) fclose.onclick = () => { dash.filtersOpen = false; dashboardView(); };
  $$("[data-act]").forEach(b => b.onclick = async () => {
    try {
      const resolving = b.dataset.act !== "new";
      const idx = dash.items.findIndex(x => x.id === dash.selected.id);
      const updated = await api(`/api/alerts/${dash.selected.id}/status`, { method: "POST", body: JSON.stringify({ status: b.dataset.act }) });
      toast(b.dataset.act === "new" ? "Alert reopened" : `Marked as ${STATUS_LABEL[b.dataset.act].toLowerCase()}`);
      await loadAlerts(true);
      if (resolving) {
        const fresh = dash.items;
        const stillHere = fresh.find(x => x.id === updated.id);
        dash.selected = (!stillHere && (fresh[idx] || fresh[idx - 1])) ||
                        (stillHere && (fresh[idx + 1] || stillHere)) || fresh[0] || null;
        dash.media = { mode: null, idx: 0, timer: dash.media.timer, paused: false };
      } else {
        dash.selected = updated;
      }
      dashboardView();
    } catch (e) { toast(e.message, true); }
  });
  const cv = $("#changeview");
  if (cv) cv.onclick = () => {
    dash.media.both = !dash.media.both;   // flip between single chooser and side-by-side
    dash.media.idx = 0;
    $("#media").innerHTML = mediaHTML(dash.selected);
    wireDash(); startCarousel();
  };
  $$("[data-m]").forEach(b => b.onclick = () => {
    dash.media.mode = b.dataset.m; dash.media.idx = 0;
    $("#media").innerHTML = mediaHTML(dash.selected);
    wireDash(); startCarousel();
  });
  $$("[data-car]").forEach(b => b.onclick = () => stepFrame(+b.dataset.car));
  const scrub = $("#carscrub");
  if (scrub) scrub.oninput = () => { dash.media.paused = true; dash.media.idx = +scrub.value; syncCarUI(); };
  const playbtn = $("#carplay");
  if (playbtn) playbtn.onclick = togglePlay;
  const carimg = $("#carimg");
  if (carimg) carimg.onclick = () => openLightbox();   // click a snapshot -> enlarged slideshow
  const trigimg = $("#trigimg");
  if (trigimg) trigimg.onclick = () => openLightbox(dash.selected.images[0]);
  const lv = $("#livebtn");
  if (lv) lv.onclick = () => openLiveView(LIVE_CAMS[dash.selected.camera]);
  const cl = $("#copylink");
  if (cl) cl.onclick = () => {
    navigator.clipboard.writeText(`${location.origin}/#/alerts/${dash.selected.id}`);
    toast("Alert link copied");
  };
  const sbtn = document.querySelector("[data-site]");
  if (sbtn) sbtn.onclick = () => openSiteModal(+sbtn.dataset.site);
}

// ------------------------------------------------------------------ sites
async function sitesView() {
  shell("sites", skelTableHTML());
  const [sites] = await Promise.all([api("/api/sites"), refreshSiteStatus()]);
  const admin = ME.role === "admin";
  const canEdit = admin || ME.role === "manager";
  shell("sites", `
    <div class="pagehead">
      <div><h1>Sites</h1><div class="sub">${sites.length} monitored ${sites.length === 1 ? "property" : "properties"} — click a row for details</div></div>
      ${admin ? '<a class="btn primary" href="#/sites/new">+ New site</a>' : ""}
    </div>
    <div class="card"><table class="tbl"><thead><tr>
      <th>Site</th><th style="width:130px">Status</th>${canSeeKeys() ? "<th>Webhook match key</th>" : ""}<th>Form</th><th>Schedule</th><th>Teams</th><th style="width:110px">Action</th></tr></thead>
      <tbody>${sites.map(s => `<tr class="click" data-view="${s.id}">
        <td><b>${esc(s.name)}</b></td>
        <td>${upSlot(s.id)}</td>
        ${canSeeKeys() ? `<td><code class="ep">${esc(s.slug.replace(/ /g, "_"))}</code></td>` : ""}
        <td>${s.form_template ? esc(s.form_template.name) : '<span class="hint">—</span>'}</td>
        <td>${s.schedule_grid ? '<span class="chip">Custom</span>' : '<span class="chip st-not_a_threat">24/7</span>'}</td>
        <td>${s.teams.map(t => `<span class="chip">${esc(t.name)}</span>`).join(" ")}</td>
        <td>
          <button class="iconbtn" data-view2="${s.id}" title="View">${ICONS.eye}</button>
          <button class="iconbtn" data-cams="${s.id}" data-cname="${esc(s.name)}" title="Cameras">${ICONS.cam}</button>
          ${canEdit ? `<a class="iconbtn" href="#/sites/${s.id}/edit" title="Edit" onclick="event.stopPropagation()">${ICONS.pen}</a>` : ""}
          ${admin ? `<button class="iconbtn" data-del="${s.id}" title="Delete">${ICONS.bin}</button>` : ""}
        </td>
      </tr>`).join("") || '<tr><td colspan="7"><div class="empty-state">No sites yet.</div></td></tr>'}</tbody></table></div>
    ${canSeeKeys() ? '<p class="hint" style="margin-top:12px">Incoming payloads match a site case-insensitively, with underscores read as spaces — <code class="ep">10th_street</code> matches “10th Street”.</p>' : ""}`);
  // live-camera registry so the camera list can offer "Live" buttons
  try {
    const lc = await api("/api/live/cameras");
    LIVE_CAMS = {};
    lc.forEach(c => { if (c.enabled) LIVE_CAMS[c.name] = c; });
  } catch {}
  paintSiteStatus();
  $$("[data-view]").forEach(r => r.onclick = () => openSiteModal(+r.dataset.view));
  $$("[data-view2]").forEach(b => b.onclick = e => { e.stopPropagation(); openSiteModal(+b.dataset.view2); });
  $$("[data-cams]").forEach(b => b.onclick = async e => {
    e.stopPropagation();
    let cams = [];
    try { cams = await api(`/api/alerts/cameras?site_id=${b.dataset.cams}`); }
    catch (err) { return toast(err.message, true); }
    const rows = cams.map(c => `
      <div class="camrow">
        <span>${esc(c)}</span>
        ${LIVE_CAMS[c] ? `<button class="btn sm dark" data-golive="${esc(c)}">● Live</button>`
                       : '<span class="hint">no live stream</span>'}
      </div>`).join("");
    const m = floatBox(`Cameras — ${b.dataset.cname}`, `
      ${rows || '<div class="empty-state">No cameras have alerted for this site yet.</div>'}
      <p class="hint" style="margin:12px 0 0">Cameras appear here once they've sent at least one alert. Live streams are configured in Settings → Live cameras.</p>
    `, { width: 560 });
    $$("[data-golive]", m.el).forEach(lb => lb.onclick = () => openLiveView(LIVE_CAMS[lb.dataset.golive]));
  });
  $$("[data-del]").forEach(b => b.onclick = async e => {
    e.stopPropagation();
    if (!await confirmBox("Delete this site? Its alerts are kept but unlinked.", { okLabel: "Delete site" })) return;
    await api(`/api/sites/${b.dataset.del}`, { method: "DELETE" });
    toast("Site deleted"); sitesView();
  });
}

async function siteEditView(id) {
  const isNew = id === "new";
  const [site, formTpls, schTpls] = await Promise.all([
    isNew ? null : api(`/api/sites/${id}`),
    api("/api/templates/forms"),
    api("/api/templates/schedules"),
  ]);
  const canEdit = ME.role === "admin" || ME.role === "manager";
  if (!canEdit) { location.hash = "#/sites"; return; }
  let tplId = site ? site.form_template_id : (formTpls.find(t => t.is_default) || formTpls[0] || {}).id || null;
  const data = site ? site.form_data : {};

  shell("sites", `
    <div class="pagehead">
      <div><h1>${isNew ? "New site" : "Edit — " + esc(site.name)}</h1>
        ${site && canSeeKeys() ? `<div class="sub">Webhook key: <code class="ep">${esc(site.slug.replace(/ /g, "_"))}</code></div>` : ""}</div>
      <a class="btn" href="#/sites">Back to sites</a>
    </div>
    <div class="card" style="margin-bottom:16px"><div class="hd"><span class="k">Site details</span></div>
      <div class="bd">
        <div class="grid2">
          <label class="f"><span>Site name</span><input type="text" id="sname" value="${esc(site ? site.name : "")}" required></label>
          <label class="f"><span>Dynamic form</span><select id="stpl">
            ${formTpls.map(t => `<option value="${t.id}" ${t.id === tplId ? "selected" : ""}>${esc(t.name)}</option>`).join("")}
          </select></label>
        </div>
        <div class="grid2" id="dynform"></div>
      </div></div>
    <div class="card"><div class="hd"><span class="k">Monitoring schedule — New York time (ET, follows daylight saving)</span></div>
      <div class="bd">
        <div class="schbar">
          <select id="applytpl" style="max-width:260px">
            <option value="">Apply a schedule template…</option>
            ${schTpls.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}
          </select>
          <button class="btn sm" id="fillall">Fill all (24/7)</button>
          <button class="btn sm" id="clearall">Clear all</button>
          <button class="btn sm" id="saveastpl">Save as template</button>
        </div>
        <p class="hint" style="margin-top:0">Click and drag to select a block of 15-minute slots. Alerts arriving outside painted slots are dropped automatically. A fully painted grid counts as 24/7.</p>
        <div class="schwrap" id="schwrap">${schGridHTML(site && site.schedule_grid ? site.schedule_grid : fullGrid(true), { editable: true })}</div>
        <button class="btn primary" id="savesite" style="margin-top:14px">Save site & schedule</button>
      </div></div>`);

  const drawForm = () => {
    const tpl = formTpls.find(t => t.id === +($("#stpl").value || 0));
    tplId = tpl ? tpl.id : null;
    $("#dynform").innerHTML = tpl ? tpl.fields.map(f => fieldInputHTML(f, data[f.key])).join("")
                                  : '<p class="hint">No form template selected.</p>';
  };
  drawForm();
  $("#stpl").onchange = drawForm;

  $("#savesite").onclick = async () => {
    const tpl = formTpls.find(t => t.id === tplId);
    const body = {
      name: $("#sname").value.trim(),
      form_template_id: tplId,
      form_data: tpl ? collectFormData(tpl.fields, $("#dynform")) : {},
    };
    if (!body.name) return toast("Site name is required", true);
    try {
      const saved = await api(isNew ? "/api/sites" : `/api/sites/${id}`,
        { method: isNew ? "POST" : "PATCH", body: JSON.stringify(body) });
      // schedule is saved in the same action
      await api(`/api/sites/${saved.id}/schedule`, { method: "PUT", body: JSON.stringify({ grid: grid.get() }) });
      if (!isNew) return toast("Site & schedule saved");
      const m = modal("Site created", `
        <p style="margin-top:0"><b>${esc(saved.name)}</b> was created with its schedule. What next?</p>
        <div class="modal-actions">
          <button class="btn" id="ps-back">Back to sites</button>
          <button class="btn primary" id="ps-another">Create another site</button>
        </div>`);
      $("#ps-back", m.el).onclick = () => { m.close(); location.hash = "#/sites"; };
      $("#ps-another", m.el).onclick = () => { m.close(); location.hash = "#/sites/new"; siteEditView("new"); };
    } catch (e) { toast(e.message, true); }
  };

  const grid = wireSchGrid($("#schwrap"), site && site.schedule_grid ? site.schedule_grid : fullGrid(true));
  $("#applytpl").onchange = () => {
    const t = schTpls.find(x => x.id === +$("#applytpl").value);
    if (t) { grid.set(t.grid); toast(`Applied “${t.name}”`); }
    $("#applytpl").value = "";
  };
  $("#fillall").onclick = () => grid.set(fullGrid(true));
  $("#clearall").onclick = () => grid.set(fullGrid(false));
  $("#saveastpl").onclick = async () => {
    const name = await inputBox("Save schedule as template", "Template name", { okLabel: "Save template" });
    if (!name) return;
    try {
      await api("/api/templates/schedules", { method: "POST", body: JSON.stringify({ name, description: "", grid: grid.get() }) });
      toast("Schedule template saved — find it on the Templates page");
    } catch (e) { toast(e.message, true); }
  };

}

// ------------------------------------------------------------------ templates page
async function templatesView() {
  shell("templates", skelTableHTML(4));
  const [schTpls, formTpls, sites] = await Promise.all([
    api("/api/templates/schedules"), api("/api/templates/forms"), api("/api/sites"),
  ]);
  const canEdit = ME.role === "admin" || ME.role === "manager";
  shell("templates", `
    <div class="pagehead">
      <div><h1>Templates</h1><div class="sub">Reusable schedules and dynamic site forms</div></div>
    </div>
    <div class="tpl2">
      <div class="card"><div class="hd"><span class="k">Schedule templates</span>
          ${canEdit ? '<button class="btn sm primary" id="newsch">+ New schedule</button>' : ""}</div>
        <div class="bd" id="schlist">
          ${schTpls.map(t => `<div class="tplcard">
            <div class="tt"><div><b>${esc(t.name)}</b>${t.description ? `<div class="hint">${esc(t.description)}</div>` : ""}</div>
              <div style="display:flex;gap:4px">
                ${canEdit ? `<button class="iconbtn" data-esch="${t.id}" title="Edit">${ICONS.pen}</button>
                <button class="iconbtn" data-dsch="${t.id}" title="Delete">${ICONS.bin}</button>` : ""}
                <button class="btn sm" data-apply="${t.id}">Apply to sites</button>
              </div></div>
            <div class="schwrap">${schGridHTML(t.grid, { mini: true })}</div>
          </div>`).join("") || '<div class="empty-state">No schedule templates yet.</div>'}
        </div></div>
      <div class="card"><div class="hd"><span class="k">Dynamic form templates</span>
          ${canEdit ? '<button class="btn sm primary" id="newform">+ New form</button>' : ""}</div>
        <div class="bd">
          ${formTpls.map(t => `<div class="tplcard">
            <div class="tt"><div><b>${esc(t.name)}</b> ${t.is_default ? '<span class="chip">Default</span>' : ""}
                ${t.description ? `<div class="hint">${esc(t.description)}</div>` : ""}</div>
              <div style="display:flex;gap:4px">
                <button class="iconbtn" data-vform="${t.id}" title="View fields">${ICONS.eye}</button>
                ${canEdit ? `<button class="iconbtn" data-eform="${t.id}" title="Edit">${ICONS.pen}</button>` : ""}
                ${canEdit && !t.is_default ? `<button class="iconbtn" data-dform="${t.id}" title="Delete">${ICONS.bin}</button>` : ""}
              </div></div>
            <div style="display:flex;gap:5px;flex-wrap:wrap">${t.fields.slice(0, 8).map(f => `<span class="chip">${esc(f.label)}</span>`).join("")}${t.fields.length > 8 ? `<span class="chip">+${t.fields.length - 8} more</span>` : ""}</div>
          </div>`).join("") || '<div class="empty-state">No form templates yet.</div>'}
        </div></div>
    </div>`);

  const schEditor = (tpl) => {
    const m = modal(tpl ? "Edit schedule template" : "New schedule template", `
      <label class="f"><span>Name</span><input type="text" id="tn" value="${esc(tpl ? tpl.name : "")}"></label>
      <label class="f"><span>Description</span><input type="text" id="td" value="${esc(tpl ? tpl.description : "")}"></label>
      <div class="schbar">
        <button class="btn sm" id="mfill">Fill all</button>
        <button class="btn sm" id="mclear">Clear all</button>
      </div>
      <div class="schwrap" id="mgrid">${schGridHTML(tpl ? tpl.grid : fullGrid(false), { editable: true })}</div>
      <div style="margin-top:14px;display:flex;gap:8px">
        <button class="btn primary" id="msave">Save template</button>
      </div>`, true);
    const g = wireSchGrid($("#mgrid", m.el), tpl ? tpl.grid : fullGrid(false));
    $("#mfill", m.el).onclick = () => g.set(fullGrid(true));
    $("#mclear", m.el).onclick = () => g.set(fullGrid(false));
    $("#msave", m.el).onclick = async () => {
      const body = { name: $("#tn", m.el).value.trim(), description: $("#td", m.el).value, grid: g.get() };
      if (!body.name) return toast("Name is required", true);
      try {
        await api(tpl ? `/api/templates/schedules/${tpl.id}` : "/api/templates/schedules",
          { method: tpl ? "PATCH" : "POST", body: JSON.stringify(body) });
        m.close(); toast("Template saved"); templatesView();
      } catch (e) { toast(e.message, true); }
    };
  };

  const TYPES = [["text", "Text"], ["textarea", "Text area"], ["select", "Dropdown"],
                 ["yesno", "Yes / No"], ["phone", "Phone"], ["url", "Link"], ["poc", "POC (label + phone)"]];
  const formEditor = (tpl, readonly = false) => {
    let fields = tpl ? tpl.fields.map(f => ({ ...f })) : [];
    const m = modal(readonly ? tpl.name : (tpl ? "Edit form template" : "New form template"), `
      ${readonly ? "" : `
      <label class="f"><span>Name</span><input type="text" id="fn" value="${esc(tpl ? tpl.name : "")}"></label>
      <label class="f"><span>Description</span><input type="text" id="fd" value="${esc(tpl ? tpl.description : "")}"></label>`}
      <div class="k" style="margin-bottom:8px">Fields ${readonly ? "" : "— options apply to Dropdown fields (comma separated)"}</div>
      <div id="frows"></div>
      ${readonly ? "" : `<div style="display:flex;gap:8px;margin-top:12px">
        <button class="btn sm" id="addf">+ Add field</button>
        <button class="btn primary" id="fsave">Save template</button></div>`}`, true);
    const draw = () => {
      $("#frows", m.el).innerHTML = fields.map((f, i) => readonly
        ? `<div class="fieldrow"><b>${esc(f.label)}</b><span class="chip">${(TYPES.find(t => t[0] === f.type) || ["", f.type])[1]}</span>
           <span class="hint">${esc((f.options || []).join(", "))}</span><span></span></div>`
        : `<div class="fieldrow">
            <input type="text" placeholder="Label" value="${esc(f.label)}" data-i="${i}" data-k="label">
            <select data-i="${i}" data-k="type">${TYPES.map(([v, l]) => `<option value="${v}" ${f.type === v ? "selected" : ""}>${l}</option>`).join("")}</select>
            <input type="text" placeholder="Options (comma separated)" value="${esc((f.options || []).join(", "))}" data-i="${i}" data-k="options" ${f.type === "select" ? "" : "disabled"}>
            <button class="iconbtn" data-rm="${i}" title="Remove">${ICONS.bin}</button>
          </div>`).join("") || '<p class="hint">No fields yet.</p>';
      if (readonly) return;
      $$("#frows [data-k]", m.el).forEach(el => el.onchange = () => {
        const f = fields[+el.dataset.i];
        if (el.dataset.k === "options") f.options = el.value.split(",").map(s => s.trim()).filter(Boolean);
        else f[el.dataset.k] = el.value;
        if (el.dataset.k === "type") draw();
      });
      $$("#frows [data-rm]", m.el).forEach(b => b.onclick = () => { fields.splice(+b.dataset.rm, 1); draw(); });
    };
    draw();
    if (readonly) return;
    $("#addf", m.el).onclick = () => { fields.push({ key: "", label: "", type: "text", options: [] }); draw(); };
    $("#fsave", m.el).onclick = async () => {
      fields.forEach(f => {
        if (!f.key) f.key = f.label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || ("field_" + Math.random().toString(36).slice(2, 7));
      });
      const body = { name: $("#fn", m.el).value.trim(), description: $("#fd", m.el).value, fields };
      if (!body.name) return toast("Name is required", true);
      try {
        await api(tpl ? `/api/templates/forms/${tpl.id}` : "/api/templates/forms",
          { method: tpl ? "PATCH" : "POST", body: JSON.stringify(body) });
        m.close(); toast("Form template saved"); templatesView();
      } catch (e) { toast(e.message, true); }
    };
  };

  if (canEdit) {
    $("#newsch").onclick = () => schEditor(null);
    $("#newform").onclick = () => formEditor(null);
  }
  $$("[data-esch]").forEach(b => b.onclick = () => schEditor(schTpls.find(t => t.id === +b.dataset.esch)));
  $$("[data-dsch]").forEach(b => b.onclick = async () => {
    if (!await confirmBox("Delete this schedule template? Sites keep their current schedules.", { okLabel: "Delete template" })) return;
    await api(`/api/templates/schedules/${b.dataset.dsch}`, { method: "DELETE" });
    toast("Template deleted"); templatesView();
  });
  $$("[data-apply]").forEach(b => b.onclick = () => {
    const t = schTpls.find(x => x.id === +b.dataset.apply);
    const m = modal(`Apply “${t.name}” to sites`, `
      ${sitePickerHTML("appsites", "Sites that get this schedule")}
      <p class="hint" style="margin:4px 0 0">Each selected site's current schedule is replaced by this template.</p>
      <div class="modal-actions">
        <button class="btn" id="selall">Select all sites</button>
        <button class="btn primary" id="go">Apply schedule</button>
      </div>`);
    let picker = wirePicker($("#appsites", m.el), sites, []);
    $("#selall", m.el).onclick = () => {
      picker = wirePicker($("#appsites", m.el), sites, sites.map(s => s.id));
    };
    $("#go", m.el).onclick = async () => {
      const ids = picker.get();
      if (!ids.length) return toast("Pick at least one site", true);
      const btn = $("#go", m.el);
      btn.disabled = true;
      let ok = 0, failed = [];
      for (const id of ids) {
        try {
          await api(`/api/sites/${id}/schedule`, { method: "PUT", body: JSON.stringify({ grid: t.grid }) });
          ok++;
        } catch {
          const s = sites.find(x => x.id === id);
          failed.push(s ? s.name : id);
        }
      }
      m.close();
      if (failed.length) toast(`Applied to ${ok} site(s) — failed for: ${failed.join(", ")}`, true);
      else toast(`Schedule applied to ${ok} site${ok === 1 ? "" : "s"}`);
    };
  });
  $$("[data-vform]").forEach(b => b.onclick = () => formEditor(formTpls.find(t => t.id === +b.dataset.vform), true));
  $$("[data-eform]").forEach(b => b.onclick = () => formEditor(formTpls.find(t => t.id === +b.dataset.eform)));
  $$("[data-dform]").forEach(b => b.onclick = async () => {
    if (!await confirmBox("Delete this form template?", { okLabel: "Delete template" })) return;
    try {
      await api(`/api/templates/forms/${b.dataset.dform}`, { method: "DELETE" });
      toast("Template deleted"); templatesView();
    } catch (e) { toast(e.message, true); }
  });
}

// ------------------------------------------------------------------ teams
async function teamsView() {
  shell("teams", skelTableHTML(4));
  const admin = ME.role === "admin";
  const [teams, sites, users] = await Promise.all([
    api("/api/teams"),
    api("/api/sites"),
    admin ? api("/api/users") : Promise.resolve([]),
  ]);

  shell("teams", `
    <div class="pagehead">
      <div><h1>Teams</h1><div class="sub">Each team monitors the sites assigned to it</div></div>
      ${admin ? '<button class="btn primary" id="newteam">+ Add team</button>' : ""}
    </div>
    <div id="teamlist">${teams.map(t => teamCardHTML(t, sites)).join("") || '<div class="card"><div class="empty-state">No teams yet.</div></div>'}</div>`);

  if (admin) $("#newteam").onclick = () => openNewTeamModal(users, sites);
  teams.forEach(t => wireTeamCard(t));
}

function openNewTeamModal(users, sites) {
  const m = modal("Add team", `
    <form id="teamcreate">
      <label class="f">
        <span>Team name</span>
        <input type="text" name="name" required autofocus>
      </label>

      <label class="f">
        <span>Manager</span>
        <select name="manager_id">
          <option value="">— no manager —</option>
          ${users.filter(u => u.role === "manager").map(u => `<option value="${u.id}">${esc(u.full_name || u.email)}</option>`).join("")}
        </select>
      </label>

      <label class="f">
        <span>Assign user</span>
        <select name="user_id">
          <option value="">-- no user --</option>
          ${users.map(u => `<option value="${u.id}">${esc(u.full_name || u.email)} · ${esc(u.role)}</option>`).join("")}
        </select>
      </label>

      ${sitePickerHTML("nt-picker", "Assign sites")}

      <div class="modal-actions">
        <button type="button" class="btn" id="cancelteam">Cancel</button>
        <button class="btn primary">Create team</button>
      </div>
    </form>`);

  const ntPicker = wirePicker($("#nt-picker", m.el), sites.map(s => ({ id: s.id, name: s.name })), []);
  $("#cancelteam", m.el).onclick = m.close;

  $("#teamcreate", m.el).onsubmit = async e => {
    e.preventDefault();

    const f = new FormData(e.target);
    const name = String(f.get("name") || "").trim();
    const userId = f.get("user_id") ? +f.get("user_id") : null;
    const siteIds = ntPicker.get();
    const managerId = f.get("manager_id") ? +f.get("manager_id") : null;

    if (!name) return;

    try {
      const team = await api("/api/teams", {
        method: "POST",
        body: JSON.stringify({ name, manager_id: managerId })
      });

      if (siteIds.length) {
        await api(`/api/teams/${team.id}`, {
          method: "PATCH",
          body: JSON.stringify({ site_ids: siteIds })
        });
      }

      if (userId) {
        await api(`/api/users/${userId}`, {
          method: "PATCH",
          body: JSON.stringify({ team_id: team.id })
        });
      }

      m.close();
      toast("Team created");
      teamsView();
    } catch (err) {
      toast(err.message, true);
    }
  };
}

function teamCardHTML(t, sites) {
  const admin = ME.role === "admin";
  const canEdit = admin || (ME.teams || []).some(x => x.id === t.id);
  const assigned = new Set(t.sites.map(s => s.id));

  return `<div class="card" style="margin-bottom:14px">
    <div class="hd teamhd" data-toggle-team="${t.id}" title="Click to expand">
      <span style="display:flex;align-items:center;gap:10px">
        <span class="caret" data-caret="${t.id}">▸</span>
        <b>${esc(t.name)}</b>
        <span class="hint">${t.users.length} member${t.users.length === 1 ? "" : "s"} · ${t.sites.length} site${t.sites.length === 1 ? "" : "s"}</span>
      </span>
      ${admin ? `<button class="btn danger sm" data-delteam="${t.id}">Delete</button>` : ""}
    </div>
    <div class="bd" data-teambody="${t.id}" hidden>
      <div class="k" style="margin-bottom:8px">Manager</div>
      <div style="margin-bottom:14px">${t.manager ? `<span class="chip role-manager">${esc(t.manager.full_name || t.manager.email)}</span>` : '<span class="hint">No manager assigned.</span>'}</div>
      <div class="k" style="margin-bottom:8px">Members</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:14px">
        ${t.users.map(u => `<span class="chip">${esc(u.full_name || u.email)} · ${esc(u.role)}</span>`).join("") || '<span class="hint">No members assigned.</span>'}
      </div>

      <div class="k" style="margin-bottom:8px">Monitored sites</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        ${t.sites.map(s => `<span class="chip">${esc(s.name)}</span>`).join("") || '<span class="hint">No sites assigned.</span>'}
      </div>
      ${canEdit ? `<button class="btn primary sm" style="margin-top:14px" data-editteam="${t.id}">Edit Team</button>` : ""}
    </div>
  </div>`;
}

function wireTeamCard(t) {
  const hd = document.querySelector(`[data-toggle-team="${t.id}"]`);
  if (hd) hd.onclick = e => {
    if (e.target.closest("button")) return;      // don't toggle when hitting Delete
    const body = document.querySelector(`[data-teambody="${t.id}"]`);
    const caret = document.querySelector(`[data-caret="${t.id}"]`);
    body.hidden = !body.hidden;
    if (caret) caret.textContent = body.hidden ? "▸" : "▾";
  };
  const del = document.querySelector(`[data-delteam="${t.id}"]`);
  if (del) del.onclick = async e => {
    e.stopPropagation();
    if (!await confirmBox("Delete this team? Users will become unassigned.", { okLabel: "Delete team" })) return;
    try {
      await api(`/api/teams/${t.id}`, { method: "DELETE" });
      toast("Team deleted");
      teamsView();
    } catch (e) {
      toast(e.message, true);
    }
  };

  const edit = document.querySelector(`[data-editteam="${t.id}"]`);
  if (edit) edit.onclick = async () => {
    const [sites, users] = await Promise.all([api("/api/sites"),
      ME.role === "admin" ? api("/api/users") : Promise.resolve([])]);
    const managers = users.filter(u => u.role === "manager");
    const m = modal(`Edit Team — ${t.name}`, `
      <label class="f"><span>Team name</span><input type="text" id="et-name" value="${esc(t.name)}"></label>
      ${ME.role === "admin" ? `<label class="f"><span>Manager</span><select id="et-manager">
        <option value="0">— no manager —</option>
        ${managers.map(u => `<option value="${u.id}" ${t.manager && t.manager.id === u.id ? "selected" : ""}>${esc(u.full_name || u.email)}</option>`).join("")}
      </select></label>` : ""}
      ${sitePickerHTML("et-picker")}
      <div class="modal-actions">
        <button class="btn" id="et-cancel">Discard</button>
        <button class="btn dark" id="et-save">Save team</button>
      </div>`);
    const picker = wirePicker($("#et-picker", m.el), sites.map(s => ({ id: s.id, name: s.name })), t.sites.map(s => s.id));
    $("#et-cancel", m.el).onclick = m.close;
    $("#et-save", m.el).onclick = async () => {
      const body = { name: $("#et-name", m.el).value.trim(), site_ids: picker.get() };
      const mg = $("#et-manager", m.el);
      if (mg) body.manager_id = +mg.value;
      if (!body.name) return toast("Team name is required", true);
      try {
        await api(`/api/teams/${t.id}`, { method: "PATCH", body: JSON.stringify(body) });
        m.close(); toast("Team saved"); teamsView();
      } catch (e) { toast(e.message, true); }
    };
  };
}

// ------------------------------------------------------------------ users (admin)
const UFILTER = { q: "", role: "all" };

async function usersView() {
  shell("users", skelTableHTML(8));
  const [users, teams] = await Promise.all([api("/api/users"), api("/api/teams")]);
  const counts = { all: users.length };
  ROLES.forEach(([v]) => counts[v] = users.filter(u => u.role === v).length);

  shell("users", `
    <div class="pagehead">
      <div><h1>Users</h1><div class="sub">${users.length} total — admin (everything) · IT (technical, sees webhook keys) · manager (their teams) · operator (handles alerts)</div></div>
      <button class="btn dark" id="adduser">+ Add New User</button>
    </div>
    <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:14px">
      <input type="text" id="usearch" placeholder="Search by name or email…" value="${esc(UFILTER.q)}" style="max-width:300px">
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        ${[["all", "All"], ...ROLES].map(([v, l]) =>
          `<button class="btn sm rolechip ${UFILTER.role === v ? "primary" : ""}" data-rf="${v}">${l} <span class="n">${counts[v] ?? ""}</span></button>`).join("")}
      </div>
    </div>
    <div class="urow uhead">
      <span></span><span class="k">User</span><span class="k">Role</span><span class="k">Teams</span><span class="k">Status</span><span class="k" style="text-align:right">Actions</span>
    </div>
    <div id="ulist"></div>`);

  const matches = u => {
    if (UFILTER.role !== "all" && u.role !== UFILTER.role) return false;
    const q = UFILTER.q.toLowerCase();
    return !q || (u.full_name + " " + u.email).toLowerCase().includes(q);
  };

  const drawList = () => {
    const rows = users.filter(matches).map(u => {
      const initials = ((u.first_name[0] || u.email[0] || "?") + (u.last_name[0] || "")).toUpperCase();
      return `<div class="urow card">
        <span class="uavatar">${esc(initials)}</span>
        <span class="uid"><b>${esc(u.full_name || "—")}</b><span class="hint">${esc(u.email)}</span></span>
        <span class="chip role-${u.role}">${esc((ROLES.find(r => r[0] === u.role) || ["", u.role])[1])}</span>
        <span class="uteams">${u.teams.map(t => `<span class="chip">${esc(t.name)}</span>`).join(" ") || '<span class="hint">—</span>'}</span>
        <span class="chip ${u.is_active ? "st-not_a_threat" : ""}">${u.is_active ? "Active" : "Disabled"}</span>
        <span class="uacts">
          <button class="iconbtn" data-key="${u.id}" title="Reset password"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="7.5" cy="15.5" r="4.5"/><path d="M10.7 12.3 21 2M15 8l3 3M18 5l3 3"/></svg></button>
          <button class="iconbtn" data-edit="${u.id}" title="Edit">${ICONS.pen}</button>
          <button class="iconbtn" data-toggle="${u.id}" data-next="${!u.is_active}" title="${u.is_active ? "Disable" : "Enable"}">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">${u.is_active ? '<path d="M18.4 5.6a9 9 0 1 1-12.8 0M12 2v10"/>' : '<circle cx="12" cy="12" r="9"/><path d="M9 12l2 2 4-4"/>'}</svg></button>
          ${u.id !== ME.id ? `<button class="iconbtn" data-del="${u.id}" title="Delete">${ICONS.bin}</button>` : ""}
        </span>
      </div>`;
    }).join("");
    $("#ulist").innerHTML = rows || '<div class="card"><div class="empty-state">No users match.</div></div>';
    wireRows();
  };

  const patch = (id, body) => api(`/api/users/${id}`, { method: "PATCH", body: JSON.stringify(body) });

  function userForm(u, teams) {
    const tset = new Set(u ? u.teams.map(t => t.id) : []);
    return `
      <div class="grid2">
        <label class="f"><span>First Name</span><input type="text" id="uf-first" value="${esc(u ? u.first_name : "")}"></label>
        <label class="f"><span>Last Name</span><input type="text" id="uf-last" value="${esc(u ? u.last_name : "")}"></label>
      </div>
      <label class="f"><span>Role</span><select id="uf-role">
        ${ROLES.map(([v, l]) => `<option value="${v}" ${u && u.role === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label class="f"><span>Email</span><input type="email" id="uf-email" value="${esc(u ? u.email : "")}"></label>
      ${u ? "" : `<label class="f"><span>Password</span><input type="password" id="uf-pass"
        placeholder="Min 8 chars — upper, lower, number, special"></label>`}
      <div class="f"><span style="display:block;font-size:12px;font-weight:600;color:var(--muted);margin-bottom:4px">Teams</span>
        <div class="checks" id="uf-teams">
          ${teams.map(t => `<label><input type="checkbox" value="${t.id}" ${tset.has(t.id) ? "checked" : ""}> ${esc(t.name)}</label>`).join("") || '<span class="hint">No teams yet.</span>'}
        </div>
      </div>`;
  }

  const readForm = el => ({
    first_name: $("#uf-first", el).value.trim(),
    last_name: $("#uf-last", el).value.trim(),
    role: $("#uf-role", el).value,
    email: $("#uf-email", el).value.trim(),
    team_ids: $$("#uf-teams input:checked", el).map(i => +i.value),
  });

  $("#adduser").onclick = () => {
    const m = modal("Add New User", userForm(null, teams) + `
      <div class="modal-actions">
        <button class="btn" id="uf-cancel">Discard</button>
        <button class="btn dark" id="uf-save">Create user</button>
      </div>`);
    $("#uf-cancel", m.el).onclick = m.close;
    $("#uf-save", m.el).onclick = async () => {
      const body = { ...readForm(m.el), password: $("#uf-pass", m.el).value };
      if (!body.email) return toast("Email is required", true);
      try {
        await api("/api/users", { method: "POST", body: JSON.stringify(body) });
        m.close(); toast("User created"); usersView();
      } catch (e) { toast(e.message, true); }
    };
  };

  function wireRows() {
    $$("[data-edit]").forEach(b => b.onclick = () => {
      const u = users.find(x => x.id === +b.dataset.edit);
      const m = modal("Update User", userForm(u, teams) + `
        <div class="modal-actions">
          <button class="btn" id="uf-cancel">Discard</button>
          <button class="btn dark" id="uf-save">Update</button>
        </div>`);
      $("#uf-cancel", m.el).onclick = m.close;
      $("#uf-save", m.el).onclick = async () => {
        try {
          await patch(u.id, readForm(m.el));
          m.close(); toast("User updated"); usersView();
        } catch (e) { toast(e.message, true); }
      };
    });
    $$("[data-key]").forEach(b => b.onclick = async () => {
      const p = await inputBox("Reset password", "New password (min 8 chars, upper + lower + number + special)", { type: "password", okLabel: "Set password" });
      if (!p) return;
      try { await patch(+b.dataset.key, { password: p }); toast("Password updated"); }
      catch (e) { toast(e.message, true); }
    });
    $$("[data-toggle]").forEach(b => b.onclick = async () => {
      try { await patch(+b.dataset.toggle, { is_active: b.dataset.next === "true" }); usersView(); }
      catch (e) { toast(e.message, true); }
    });
    $$("[data-del]").forEach(b => b.onclick = async () => {
      if (!await confirmBox("Delete this user?", { okLabel: "Delete user" })) return;
      await api(`/api/users/${b.dataset.del}`, { method: "DELETE" }); usersView();
    });
  }

  $("#usearch").oninput = e => { UFILTER.q = e.target.value; drawList(); };
  $$("[data-rf]").forEach(b => b.onclick = () => {
    UFILTER.role = b.dataset.rf;
    $$(".rolechip").forEach(c => c.classList.toggle("primary", c.dataset.rf === UFILTER.role));
    drawList();
  });
  drawList();
}

// ------------------------------------------------------------------ settings (admin)
async function settingsView() {
  shell("settings", `
    <div class="pagehead"><div><h1>Settings</h1><div class="sub">Branding and integration endpoints</div></div></div>
    <div class="card" style="margin-bottom:16px"><div class="hd"><span class="k">Branding</span></div>
      <div class="bd">
        <div class="grid2">
          <label class="f"><span>Platform name</span><input type="text" id="pname" value="${esc(BRAND.platform_name)}"></label>
          <label class="f"><span>Accent color (hex, optional)</span><input type="text" id="accent" value="${esc(BRAND.accent)}" placeholder="#E4472E"></label>
        </div>
        <button class="btn primary" id="savebrand">Save branding</button>
      </div></div>
    <div class="card" style="margin-bottom:16px"><div class="hd"><span class="k">Logo</span></div>
      <div class="bd">
        <div class="k" style="margin-bottom:8px">Currently active</div>
        <div class="logopreview">${logoHTML()}</div>
        <div class="k" style="margin:18px 0 8px">Saved logos — click one to use it</div>
        <div class="logogrid" id="logogrid"><span class="hint">Loading…</span></div>
        <hr style="border:none;border-top:1px solid var(--line);margin:18px 0">
        <div class="k" style="margin-bottom:8px">Upload a new logo from this computer</div>
        <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
          <input type="file" id="logofile" accept=".png,.svg,.jpg,.jpeg,.webp" style="max-width:320px">
          <button class="btn primary" id="uplogo">Upload & use</button>
        </div>
        <p class="hint" style="margin-top:10px">PNG, SVG, JPG or WebP. Every upload is kept, so you can switch back anytime.</p>
      </div></div>
    <div class="card" style="margin-bottom:16px"><div class="hd"><span class="k">Live cameras (go2rtc)</span></div>
      <div class="bd">
        <p class="hint" style="margin-top:0">Map an alert's camera name to an RTSP source and a <b>● Live view</b> button appears on its alerts.
        The name must match the alert's camera <b>exactly</b> (start typing to pick from cameras seen in the last 7 days).
        For Frigate cameras use its restream: <code class="ep">rtsp://&lt;frigate-host&gt;:8554/&lt;camera_config_name&gt;</code> — no camera credentials needed.</p>
        <datalist id="camnames"></datalist>
        <div id="camlist"><span class="hint">Loading…</span></div>
        <div class="camrow camadd">
          <input type="text" id="nc_name" list="camnames" placeholder="Camera name (exact match)">
          <input type="text" id="nc_url" placeholder="rtsp://…">
          <span></span>
          <button class="btn sm primary" id="nc_add">Add</button>
        </div>
      </div></div>
    <div class="card" style="margin-bottom:16px"><div class="hd"><span class="k">Hyperping — site connectivity</span></div>
      <div class="bd">
        <p class="hint" style="margin-top:0">Pull the uptime monitors from your Hyperping project so every site shows
        <b>Online / Offline</b> across the platform. A monitor is linked to a site by <b>name</b>, matched the same way
        webhooks are — case-insensitive, underscores read as spaces — so a monitor called <code class="ep">10th_street</code>
        lands on the site “10th Street”. Anything that doesn't match can be pointed at a site by hand below.
        Users only ever see the sites their teams are assigned to.</p>
        <div id="hpstate" class="hint">Loading…</div>
        <div class="grid2" style="margin-top:12px">
          <label class="f"><span>API key (Hyperping → project settings → Developers)</span>
            <input type="password" id="hpkey" placeholder="paste to set / replace" autocomplete="off"></label>
          <label class="f"><span>Check interval (seconds, min 30)</span>
            <input type="number" id="hppoll" min="30" step="10" value="60"></label>
        </div>
        <label class="hint" style="display:flex;align-items:center;gap:6px;margin-bottom:12px">
          <input type="checkbox" id="hpon" checked> Keep monitors in sync
        </label>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn primary" id="hpsave">Save & test connection</button>
          <button class="btn" id="hpsync">Sync now</button>
          <button class="btn" id="hpforget">Forget key</button>
        </div>
        <div class="k" style="margin:20px 0 8px">Monitors → sites</div>
        <div id="hplist"><span class="hint">Loading…</span></div>
      </div></div>
    <div class="card"><div class="hd"><span class="k">Webhook endpoints</span></div>
      <div class="bd">
        <p style="margin-top:0">The site name in each payload is matched case-insensitively, with underscores read as spaces. Field mappings per source live in <code class="ep">backend/app/routers/webhooks.py</code> (parse_actuate / parse_frigate / parse_smtp / parse_ftp).</p>
        <dl class="kv">
          <dt>Actuate</dt><dd><code class="ep">POST ${location.origin}/api/webhooks/actuate</code></dd>
          <dt>Frigate</dt><dd><code class="ep">POST ${location.origin}/api/webhooks/frigate</code></dd>
          <dt>SMTP relay</dt><dd><code class="ep">POST ${location.origin}/api/webhooks/smtp</code></dd>
          <dt>FTP watcher</dt><dd><code class="ep">POST ${location.origin}/api/webhooks/ftp</code></dd>
        </dl>
        <div class="k" style="margin:16px 0 6px">Actuate payload (as configured in Actuate)</div>
        <pre style="background:var(--panel-2);border:1px solid var(--line);border-radius:8px;padding:12px;overflow:auto;font:12px var(--mono)">{
  "site_name": "{display_name}",
  "camera_name": "{camera_name}",
  "label": "{label}",
  "scrapping_url": "{alert_url}",
  "time": "{time}",
  "timestamp": "{event_timestamp}",
  "actuate_images": "{alert_image}"
}</pre>
        <p class="hint">Multiple images (comma-separated or a list) become a looping snapshot carousel. Optional <code class="ep">clip_url</code> / <code class="ep">video_url</code> or an uploaded <code class="ep">clip</code> file adds a video next to the snapshots. Set <code class="ep">WEBHOOK_TOKEN</code> in the environment to require a shared secret.</p>
        <div class="k" style="margin:16px 0 6px">Frigate notifier template (point it at this server)</div>
        <pre style="background:var(--panel-2);border:1px solid var(--line);border-radius:8px;padding:12px;overflow:auto;font:12px var(--mono)">webhook:
- enabled: true
  server: ${location.origin}/api/webhooks/frigate
  ignoressl: true
  method: POST
  headers:
    Content-Type: "application/json"
  template:
    {
      "time": "{{ .Extra.FormattedTime }}",
      "id": "{{ .ID }}",
      "site": "{{ .Extra.ZoneList }}",
      "url": "${location.origin}",
      "camera": "{{ .Extra.CameraName }}",
      "type": "{{ .Label }}",
      "score": "{{ .Extra.TopScorePercent }}",
      "zone": "{{ .Extra.ZoneList }}",
      "has_clip": "{{ .HasClip }}",
      "has_snapshot": "{{ .HasSnapshot }}",
      "links": {
        "clip": "{{ .Extra.EventLink }}",
        "snapshot": "{{ .Extra.PublicURL }}/api/events/{{ .ID }}/snapshot.jpg"
      }
    }</pre>
        <p class="hint">The <b>site</b> comes from the Frigate zone — name each zone after the site (underscores are fine).</p>
        <p class="hint"><b>Frigate login-walled media:</b> set <code class="ep">FRIGATE_URL</code>, <code class="ep">FRIGATE_USER</code> and <code class="ep">FRIGATE_PASSWORD</code> in the environment and the backend logs into Frigate itself, downloads the snapshot and clip for every event and serves local copies — operators never need Frigate credentials and nothing asks for a login.</p>
      </div></div>`);
  $("#savebrand").onclick = async () => {
    try {
      BRAND = await api(`/api/settings/branding?platform_name=${encodeURIComponent($("#pname").value)}&accent=${encodeURIComponent($("#accent").value)}`, { method: "POST" });
      applyBrand(); toast("Branding saved"); render();
    } catch (e) { toast(e.message, true); }
  };

  const drawLogos = async () => {
    try {
      const d = await api("/api/settings/logos");
      const cards = [`
        <button class="logocard ${!d.active ? "on" : ""}" data-uselogo="">
          <img src="/assets/sightwatch-logo.png" alt="default">
          <span class="k">Bundled default</span>
        </button>`,
        ...d.logos.map(f => `
        <button class="logocard ${d.active === f ? "on" : ""}" data-uselogo="${esc(f)}">
          <img src="/api/settings/logo?file=${encodeURIComponent(f)}" alt="">
          <span class="k">${esc(f.replace(/^logo_/, "").replace(/\.[a-z]+$/, ""))}</span>
        </button>`)];
      $("#logogrid").innerHTML = cards.join("");
      $$("[data-uselogo]").forEach(b => b.onclick = async () => {
        try {
          await api("/api/settings/logo/select", { method: "POST", body: JSON.stringify({ file: b.dataset.uselogo }) });
          BRAND = await api("/api/settings/branding");
          toast("Logo switched");
          render();   // refresh everything so the sidebar picks it up
        } catch (e) { toast(e.message, true); }
      });
    } catch { $("#logogrid").innerHTML = '<span class="hint">Could not load saved logos.</span>'; }
  };
  drawLogos();

  $("#uplogo").onclick = async () => {
    const f = $("#logofile").files[0];
    if (!f) return toast("Choose a logo file first", true);
    const fd = new FormData(); fd.append("file", f);
    try {
      await api("/api/settings/logo", { method: "POST", body: fd });
      BRAND = await api("/api/settings/branding");
      toast("Logo uploaded & active");
      render();   // full refresh so it shows everywhere at once
    } catch (e) { toast(e.message, true); }
  };

  // ---- live cameras admin ----
  const drawCams = async () => {
    try {
      const [cams, names] = await Promise.all([api("/api/live/cameras"), api("/api/live/camera-names")]);
      $("#camnames").innerHTML = names.map(n => `<option value="${esc(n)}">`).join("");
      $("#camlist").innerHTML = cams.map(c => `
        <div class="camrow" data-cid="${c.id}">
          <input type="text" class="c_name" value="${esc(c.name)}" list="camnames">
          <input type="text" class="c_url" value="${esc(c.stream_url || "")}">
          <label class="hint" style="display:flex;align-items:center;gap:5px"><input type="checkbox" class="c_en" ${c.enabled ? "checked" : ""}>on</label>
          <span style="display:flex;gap:4px">
            <button class="btn sm" data-csave="${c.id}">Save</button>
            <button class="iconbtn" data-cdel="${c.id}" title="Delete">${ICONS.bin}</button>
          </span>
        </div>`).join("") || '<p class="hint">No cameras mapped yet.</p>';
      $$("[data-csave]").forEach(b => b.onclick = async () => {
        const row = b.closest(".camrow");
        try {
          await api(`/api/live/cameras/${row.dataset.cid}`, { method: "PUT", body: JSON.stringify({
            name: $(".c_name", row).value, stream_url: $(".c_url", row).value,
            enabled: $(".c_en", row).checked }) });
          toast("Camera saved"); drawCams();
        } catch (e) { toast(e.message, true); }
      });
      $$("[data-cdel]").forEach(b => b.onclick = async () => {
        if (!await confirmBox("Remove this live camera mapping?", { okLabel: "Remove" })) return;
        try { await api(`/api/live/cameras/${b.dataset.cdel}`, { method: "DELETE" }); drawCams(); }
        catch (e) { toast(e.message, true); }
      });
    } catch { $("#camlist").innerHTML = '<span class="hint">Could not load cameras.</span>'; }
  };
  drawCams();
  $("#nc_add").onclick = async () => {
    try {
      await api("/api/live/cameras", { method: "POST", body: JSON.stringify({
        name: $("#nc_name").value, stream_url: $("#nc_url").value }) });
      $("#nc_name").value = ""; $("#nc_url").value = "";
      toast("Camera added"); drawCams();
    } catch (e) { toast(e.message, true); }
  };

  // ---- hyperping admin ----
  const drawHpState = cfg => {
    const bits = [];
    bits.push(cfg.configured
      ? `<span class="chip up-up">${upDot("up")}Connected</span> <span class="hint mono">key ${esc(cfg.key_hint)}${cfg.from_env ? " (from environment)" : ""}</span>`
      : '<span class="chip up-unknown">Not connected</span> <span class="hint">Paste an API key to link Hyperping.</span>');
    if (cfg.configured)
      bits.push(`<span class="hint">${cfg.monitors} monitor(s) · ${cfg.matched} matched to sites · ${cfg.unmatched} unmatched${
        cfg.last_sync ? " · last checked " + fmtTime(cfg.last_sync) + " ET" : ""}</span>`);
    if (cfg.last_error) bits.push(`<span class="hint" style="color:var(--alert)">Last error: ${esc(cfg.last_error)}</span>`);
    if (!cfg.enabled && cfg.configured) bits.push('<span class="chip up-paused">Sync paused</span>');
    $("#hpstate").innerHTML = bits.join("<br>");
    $("#hppoll").value = cfg.poll_seconds;
    $("#hpon").checked = cfg.enabled;
  };

  const drawHp = async () => {
    try {
      const [cfg, mons, sites] = await Promise.all([
        api("/api/monitors/config"), api("/api/monitors/list"), api("/api/sites")]);
      drawHpState(cfg);
      const opts = sid => ['<option value="">— not linked —</option>'].concat(
        sites.map(x => `<option value="${x.id}" ${x.id === sid ? "selected" : ""}>${esc(x.name)}</option>`)).join("");
      $("#hplist").innerHTML = mons.map(m => `
        <div class="monrow" data-mid="${m.id}">
          <span class="mname">${upDot(m.status)}<span title="${esc(m.url || "")}">${esc(m.name)}</span></span>
          <select class="m_site">${opts(m.site_id)}</select>
          <span class="hint mono">${m.pinned ? "pinned" : (m.site_id ? "by name" : "no match: " + esc(m.match_key))}</span>
          ${m.pinned ? `<button class="btn sm" data-mauto="${m.id}">Auto</button>` : "<span></span>"}
        </div>`).join("") || '<p class="hint">No monitors yet — connect Hyperping, then press “Sync now”.</p>';
      $$(".m_site").forEach(sel => sel.onchange = async () => {
        const id = sel.closest(".monrow").dataset.mid;
        try {
          await api(`/api/monitors/${id}/link`, { method: "PUT",
            body: JSON.stringify({ site_id: sel.value ? +sel.value : null }) });
          toast("Monitor linked"); drawHp(); refreshSiteStatus();
        } catch (e) { toast(e.message, true); }
      });
      $$("[data-mauto]").forEach(b => b.onclick = async () => {
        try {
          await api(`/api/monitors/${b.dataset.mauto}/link`, { method: "PUT", body: JSON.stringify({ auto: true }) });
          toast("Back to name matching"); drawHp(); refreshSiteStatus();
        } catch (e) { toast(e.message, true); }
      });
    } catch (e) { $("#hplist").innerHTML = `<span class="hint">${esc(e.message)}</span>`; }
  };
  drawHp();

  const saveHp = async body => {
    try {
      const cfg = await api("/api/monitors/config", { method: "PUT", body: JSON.stringify(body) });
      $("#hpkey").value = "";
      toast(cfg.sync ? `Connected — ${cfg.sync.matched} of ${cfg.sync.monitors} monitor(s) matched a site`
                     : "Hyperping settings saved");
      drawHp(); refreshSiteStatus();
    } catch (e) { toast(e.message, true); }
  };
  $("#hpsave").onclick = () => {
    const body = { enabled: $("#hpon").checked, poll_seconds: +$("#hppoll").value || 60 };
    if ($("#hpkey").value.trim()) body.api_key = $("#hpkey").value.trim();
    saveHp(body);
  };
  $("#hpforget").onclick = async () => {
    if (!await confirmBox("Remove the stored Hyperping API key? Site status stops updating.", { okLabel: "Forget key" })) return;
    saveHp({ api_key: "" });
  };
  $("#hpsync").onclick = async () => {
    try {
      const r = await api("/api/monitors/sync", { method: "POST" });
      toast(`${r.monitors} monitor(s) · ${r.matched} matched · ${r.unmatched} unmatched`);
      drawHp(); refreshSiteStatus();
    } catch (e) { toast(e.message, true); }
  };
}

// ------------------------------------------------------------------ fleet (Sight Watch VMS)
const HEALTH_LABEL = { offline: "Frozen / no frames", blocked: "Blocked", blurred: "Blurred", moved: "Moved", partial: "Partly blocked" };
const agoTxt = t => { if (!t) return ""; const m = Math.round((Date.now() / 1000 - t) / 60); return m < 60 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`; };
async function fleetView() {
  shell("fleet", skelTableHTML(5));
  let d;
  try { d = await api("/api/fleet"); }
  catch (e) { shell("fleet", `<div class="pagehead"><div><h1>Fleet</h1></div></div><div class="card"><div class="bd">${esc(e.message)}</div></div>`); return; }
  if (!d.configured) {
    shell("fleet", `<div class="pagehead"><div><h1>Fleet</h1><div class="sub">Mini PCs from Sight Watch VMS</div></div></div>
      <div class="card"><div class="bd">Not connected. Set <code class="ep">WATCHER_URL</code> and <code class="ep">WATCHER_TOKEN</code> on the server.</div></div>`);
    return;
  }
  const up = d.boxes.filter(b => b.ok).length, down = d.boxes.reduce((n, b) => n + (b.cameras_down || []).length, 0);
  shell("fleet", `
    <div class="pagehead">
      <div><h1>Fleet</h1><div class="sub">Mini PCs and cameras from Sight Watch VMS · ${up}/${d.boxes.length} boxes up · ${down} cameras without frames · ${d.problems.length} camera picture problems</div></div>
      <button class="btn sm" id="fleetrefresh">Refresh</button>
    </div>
    <div class="card"><div class="hd"><span class="k">Boxes</span></div><div class="bd" style="padding:0;overflow:auto">
      <table class="tbl"><thead><tr><th>Box</th><th>Site</th><th>Status</th><th>Frigate</th><th>CPU</th><th>Cameras</th><th>Without frames</th></tr></thead>
      <tbody>${d.boxes.map(b => `<tr>
        <td><b>${esc(b.box)}</b></td><td>${esc(b.site || "")}</td>
        <td>${b.ok ? '<span class="chip up-up"><span class="sdot up"></span>Online</span>' : `<span class="chip up-down" title="${esc(b.error || "")}"><span class="sdot down"></span>Offline</span>`}</td>
        <td>${esc(b.frigate_version || "")}</td><td>${b.cpu == null ? "" : b.cpu + " %"}</td><td>${b.ok ? b.cameras : ""}</td>
        <td>${esc((b.cameras_down || []).join(", "))}</td></tr>`).join("")}</tbody></table></div></div>
    <div class="card" style="margin-top:14px"><div class="hd"><span class="k">Camera picture problems</span></div><div class="bd" style="padding:0;overflow:auto">
      ${d.problems.length ? `<table class="tbl"><thead><tr><th>Site</th><th>Camera</th><th>Problem</th><th>Since</th></tr></thead>
      <tbody>${d.problems.map(p => `<tr><td>${esc(p.site)}</td><td><b>${esc(p.camera)}</b></td>
        <td title="${esc(p.reason)}">${esc(HEALTH_LABEL[p.status] || p.status)}</td><td>${agoTxt(p.since)}</td></tr>`).join("")}</tbody></table>`
        : '<div class="empty-state">Every camera picture looks healthy.</div>'}
    </div></div>`);
  $("#fleetrefresh").onclick = () => fleetView();
}

// ------------------------------------------------------------------ camera health (Sight Watch VMS)
const HEALTH_BAD = Object.keys(HEALTH_LABEL);
async function healthImg(img, c, what) {  // pictures go through the platform server (bearer token, no Watcher key in the browser)
  try {
    const r = await fetch(`/api/fleet/health/${encodeURIComponent(c.box)}/${encodeURIComponent(c.camera)}/${what}.jpg`,
                          { headers: { Authorization: "Bearer " + TOKEN } });
    if (!r.ok) throw 0;
    img.src = URL.createObjectURL(await r.blob());
  } catch { img.replaceWith(Object.assign(document.createElement("div"), { className: "empty-state", textContent: "No picture" })); }
}
async function healthView() {
  shell("health", skelTableHTML(8));
  let d;
  try { d = await api("/api/fleet/health"); }
  catch (e) { shell("health", `<div class="pagehead"><div><h1>Camera health</h1></div></div><div class="card"><div class="bd">${esc(e.message)}</div></div>`); return; }
  if (!d.configured) {
    shell("health", `<div class="pagehead"><div><h1>Camera health</h1></div></div>
      <div class="card"><div class="bd">Not connected. Set <code class="ep">WATCHER_URL</code> and <code class="ep">WATCHER_TOKEN</code> on the server.</div></div>`);
    return;
  }
  const cams = d.cameras, bad = c => HEALTH_BAD.includes(c.status);
  cams.sort((a, b) => bad(b) - bad(a) || a.site.localeCompare(b.site) || a.camera.localeCompare(b.camera));
  const nBad = cams.filter(bad).length, nLearn = cams.filter(c => c.status === "learning").length;
  const sites = [...new Set(cams.map(c => c.site))].sort();
  shell("health", `
    <div class="pagehead">
      <div><h1>Camera health</h1><div class="sub">Picture checks from Sight Watch VMS · ${cams.length} cameras · ${nBad} with a problem · ${nLearn} still learning</div></div>
      <div style="display:flex;gap:8px">
        <a class="btn sm" href="${esc(d.watcher_url)}/health" target="_blank" rel="noopener">Open in Sight Watch VMS</a>
        <button class="btn sm" id="hrefresh">Refresh</button>
      </div>
    </div>
    <div class="card"><div class="hd" style="gap:8px;flex-wrap:wrap">
      <select id="hstatus"><option value="bad">Problems</option><option value="">All cameras</option><option value="ok">Healthy</option><option value="learning">Learning</option></select>
      <select id="hsite"><option value="">All sites</option>${sites.map(s => `<option>${esc(s)}</option>`).join("")}</select>
      <input id="hq" placeholder="Search camera" style="max-width:220px">
    </div><div class="bd" style="padding:0;overflow:auto" id="hlist"></div></div>`);
  const draw = () => {
    const st = $("#hstatus").value, site = $("#hsite").value, q = $("#hq").value.trim().toLowerCase();
    const rows = cams.filter(c => (!st || (st === "bad" ? bad(c) : c.status === st)) && (!site || c.site === site) && (!q || c.camera.toLowerCase().includes(q)));
    $("#hlist").innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Site</th><th>Camera</th><th>Status</th><th>Since</th><th>Details</th></tr></thead>
      <tbody>${rows.map((c, i) => `<tr class="click" data-i="${cams.indexOf(c)}"><td>${esc(c.site)}</td><td><b>${esc(c.camera)}</b></td>
        <td><span class="sdot ${bad(c) ? "down" : c.status === "ok" ? "up" : "unknown"}"></span> ${esc(HEALTH_LABEL[c.status] || (c.status === "ok" ? "Healthy" : c.status === "learning" ? "Learning" : c.status || ""))}</td>
        <td>${bad(c) ? agoTxt(c.since) : ""}</td><td style="color:var(--muted)">${esc(bad(c) ? c.reason : "")}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty-state">${st === "bad" && !site && !q ? "Every camera picture looks healthy." : "No cameras match."}</div>`;
    $("#hlist").querySelectorAll("tr[data-i]").forEach(tr => tr.onclick = () => healthModal(cams[+tr.dataset.i]));
  };
  ["#hstatus", "#hsite"].forEach(s => $(s).onchange = draw);
  $("#hq").oninput = draw;
  $("#hrefresh").onclick = () => healthView();
  draw();
}
// Top bar button: blinks red with the number of cameras whose picture has a problem; a pop-up names each new one.
let HEALTH = { cams: [], known: null, configured: false }, HEALTH_TIMER = null;
const hkey = c => `${c.box}/${c.camera}`;
async function refreshHealth() {
  let d;
  try { d = await api("/api/fleet/health"); } catch { return; }
  HEALTH.configured = !!d.configured;
  HEALTH.cams = (d.cameras || []).filter(c => HEALTH_BAD.includes(c.status)).sort((a, b) => (b.since || 0) - (a.since || 0));
  const now = new Set(HEALTH.cams.map(hkey));
  if (HEALTH.known) HEALTH.cams.filter(c => !HEALTH.known.has(hkey(c))).forEach(healthPopup);  // not on the first load
  HEALTH.known = now;
  paintHealth();
}
function paintHealth() {
  const wrap = $("#hwrap");
  if (!wrap) return;
  wrap.hidden = !HEALTH.configured;
  const n = HEALTH.cams.length;
  $("#hbtn").classList.toggle("bad", n > 0);
  $("#hlabel").textContent = n ? `${n} camera${n > 1 ? "s" : ""}` : "Cameras OK";
  const drop = $("#hdrop");
  if (!drop.hidden) drop.innerHTML = healthListHTML();
}
function healthListHTML() {
  const rows = HEALTH.cams.map((c, i) => `
    <button class="statitem" data-hi="${i}"><span class="sdot down"></span>
      <span style="flex:1;min-width:0;text-align:left"><b>${esc(c.camera)}</b><br><span class="hint">${esc(c.site)}</span></span>
      <span class="hint mono" style="text-align:right">${esc(HEALTH_LABEL[c.status] || c.status)}<br>${agoTxt(c.since)}</span>
    </button>`).join("");
  const page = ["admin", "it", "manager"].includes(ME.role) ? '<a class="statitem hint" href="#/health" style="font-size:12px">All cameras…</a>' : "";
  return (rows || '<div class="statitem hint" style="cursor:default">Every camera picture looks healthy.</div>') + page;
}
function healthPopup(c) {
  let box = $("#hpops");
  if (!box) document.body.append(box = Object.assign(document.createElement("div"), { id: "hpops", className: "hpops" }));
  const el = Object.assign(document.createElement("div"), { className: "hpop" });
  el.innerHTML = `<button class="x" aria-label="Close">×</button><b>${esc(HEALTH_LABEL[c.status] || c.status)}</b><div>${esc(c.camera)}</div><div class="hint">${esc(c.site)}</div>`;
  el.onclick = e => { el.remove(); if (!e.target.closest(".x")) healthModal(c); };
  box.append(el);
  setTimeout(() => el.remove(), 20000);
}
function wireHealth() {
  paintHealth();
  const btn = $("#hbtn"), drop = $("#hdrop");
  btn.onclick = e => {
    e.stopPropagation();
    drop.hidden = !drop.hidden;
    if (!drop.hidden) {
      drop.innerHTML = healthListHTML();
      document.addEventListener("click", () => { drop.hidden = true; }, { once: true });
    }
  };
  drop.onclick = e => {
    const b = e.target.closest("[data-hi]");
    if (!b) return;
    e.stopPropagation();
    drop.hidden = true;
    healthModal(HEALTH.cams[+b.dataset.hi]);
  };
  if (!HEALTH_TIMER) {
    refreshHealth();
    HEALTH_TIMER = setInterval(() => { if (ME) refreshHealth(); else { clearInterval(HEALTH_TIMER); HEALTH_TIMER = null; HEALTH.known = null; } }, 30000);
  }
}

function healthModal(c) {
  const bad = HEALTH_BAD.includes(c.status);
  const pics = [["now", "Now"], ["ref", "Normal view"], ...(bad ? [["evidence", "When the problem began"]] : [])];
  const m = modal(`${c.site} · ${c.camera}`, `
    <p>${esc(HEALTH_LABEL[c.status] || c.status)}${bad ? ` · since ${agoTxt(c.since)}<br><span style="color:var(--muted)">${esc(c.reason)}</span>` : ""}</p>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px">
      ${pics.map(([w, t]) => `<figure style="margin:0"><img data-w="${w}" style="width:100%;border-radius:6px;background:var(--panel-2)" alt="${t}"><figcaption style="font-size:12px;color:var(--muted)">${t}</figcaption></figure>`).join("")}
    </div>`, true);
  m.el.querySelectorAll("img[data-w]").forEach(img => healthImg(img, c, img.dataset.w));
}

// ------------------------------------------------------------------ router
async function render() {
  if (!ME) return loginView();
  const h = location.hash || "#/dashboard";
  try {
    const am = h.match(/^#\/alerts\/(\d+)/);
    if (am) { PENDING_ALERT = am[1]; return await dashboardView(); }
    if (h === "#/sites/new") return await siteEditView("new");
    const em = h.match(/^#\/sites\/(\d+)\/edit/);
    if (em) return await siteEditView(em[1]);
    if (h.startsWith("#/sites")) return await sitesView();
    if (h.startsWith("#/templates")) return await templatesView();
    if (h.startsWith("#/teams")) return await teamsView();
    if (h.startsWith("#/fleet")) return ["admin", "it", "manager"].includes(ME.role) ? await fleetView() : await dashboardView();
    if (h.startsWith("#/health")) return ["admin", "it", "manager"].includes(ME.role) ? await healthView() : await dashboardView();
    if (h.startsWith("#/users")) return ME.role === "admin" ? await usersView() : await dashboardView();
    if (h.startsWith("#/settings")) return ME.role === "admin" ? await settingsView() : await dashboardView();
    return await dashboardView();
  } catch (e) { toast(e.message, true); }
}

window.addEventListener("hashchange", render);
boot();
})();
