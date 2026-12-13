// Control page: connected straps (name, colour), remembered straps, scan + connect, settings, the address builder (views and heart-rate WebSocket), messages.
import { addressBox, COLORS_N, colorVar, liveConnection, post, stateLevel, stateText } from "./common.js";
import { applyI18n, problemText, t } from "./i18n.js";

const $ = (id) => document.getElementById(id);
const MAX_ERRORS = 8;
const PANELS = ["ecg", "tacho", "rmssd", "bpm", "acc", "resp"];   // view panels, in the order they are stacked (web/view.js)
let straps = [];
let known = [];
let scan = { busy: false, scanned: false, found: [], error: null, seconds: 0 };
let scanStarted = 0;
let picking = null;          // id of the strap whose colour palette is open
let config = null;           // server settings (config message)
const ourBpm = new Map();  // strap id -> latest bpm from our R peaks
const errors = [];
const addr = { who: "all", panels: new Set() };   // the address builder's choice
let targetsKey = "";           // the strap choices last rendered: the list is rebuilt only when they change

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  e.append(...children);
  return e;
}

async function run(action, who = t("control.sourceControl")) {
  try {
    await action();
    return true;
  } catch (e) {
    addError(who, e.message);
    return false;
  }
}

function addError(who, msg) {
  errors.unshift({ who, msg, at: new Date().toLocaleTimeString(document.documentElement.lang) });
  errors.length = Math.min(errors.length, MAX_ERRORS);
  $("errors").replaceChildren(...errors.map((e) => el("div", { class: "row" },
    el("div", { class: "main" }, el("div", { class: "title" }, e.msg), el("div", { class: "sub" }, `${e.who} · ${e.at}`)))));
}

// Text field for a strap's name; saves on Enter or when leaving the field.
function aliasField(id, alias) {
  const input = el("input", { type: "text", class: "alias", placeholder: t("control.aliasPlaceholder"), maxlength: "16", value: alias || "",
    "aria-label": t("control.aliasLabel", { id }), spellcheck: "false", autocomplete: "off" });
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") input.blur();
    if (ev.key === "Escape") { input.value = alias || ""; input.blur(); }
  });
  input.addEventListener("change", async () => {
    const v = input.value.trim();
    if (v === (alias || "")) return;
    if (!(await run(() => post("/api/alias", { id, alias: v }), t("control.sourceStrap", { label: id })))) input.value = alias || "";
  });
  return input;
}

// true while the user types in a name field inside box `id`: the box is then not re-rendered (it would eat the input)
function editing(id) {
  const a = document.activeElement;
  return Boolean(a && a.classList.contains("alias") && $(id).contains(a));
}

function renderStraps() {
  if (editing("straps")) return;
  const box = $("straps");
  if (!straps.length) {
    box.replaceChildren(el("div", { class: "empty" }, t("control.noStraps")));
    return;
  }
  box.replaceChildren(...straps.map((s) => {
    const bpm = s.state === "streaming" ? ourBpm.get(s.id) : undefined;
    const bpmText = bpm != null || s.bpm != null ? `${bpm != null ? Math.round(bpm) : "–"} bpm${s.bpm != null ? ` (${s.bpm})` : ""}` : null;
    const facts = [stateText(s), bpmText, s.battery != null ? t("control.battery", { percent: s.battery }) : null].filter(Boolean).join(" · ");
    const row = el("div", { class: "row" },
      el("button", { class: "swatch", style: `background: var(${colorVar(s.color)})`, "aria-label": t("control.colorOf", { label: s.label }),
        "aria-expanded": String(picking === s.id), title: t("control.changeColor"),
        onclick: () => { picking = picking === s.id ? null : s.id; renderStraps(); } }),
      aliasField(s.id, s.alias),
      el("div", { class: "main" },
        el("div", { class: "title" }, s.name, ...(s.simulated ? [el("span", { class: "badge sim" }, t("control.simulated"))] : [])),
        el("div", { class: "sub" }, el("span", { class: `dot small-dot ${stateLevel(s)}` }), facts)),
      el("button", { onclick: () => run(() => post("/api/disconnect", { address: s.address })) }, t("control.disconnect")));
    return picking === s.id ? [row, palette(s)] : [row];
  }).flat());
}

// The 16 colours; a colour another strap uses is marked, choosing it swaps the two straps' colours (the server keeps them unique).
function palette(s) {
  const owner = new Map(straps.map((x) => [x.color, x]));
  return el("div", { class: "palette", role: "group", "aria-label": t("control.paletteOf", { label: s.label }) }, ...Array.from({ length: COLORS_N }, (_, c) => {
    const other = owner.get(c);
    const title = other === s ? t("control.colorCurrent") : other ? t("control.colorSwap", { label: other.label }) : t("control.colorN", { n: c + 1 });
    return el("button", { class: `swatch${other === s ? " current" : other ? " taken" : ""}`, style: `background: var(${colorVar(c)})`,
      title, "aria-label": title, onclick: () => {
        picking = null;
        if (other === s) renderStraps();
        else run(() => post("/api/color", { id: s.id, color: c }), t("control.sourceStrap", { label: s.label })).then(renderStraps);
      } });
  }));
}

// RMSSD window (server-wide: it changes the computed values, not just the picture) and auto-connect.
function renderSettings() {
  const input = $("rmssd-window");
  if (!config) return;
  $("auto-connect").checked = config.auto_connect;
  $("auto-connect-note").textContent = t("control.autoConnectNote", { seconds: config.auto_scan_s });
  Object.assign(input, { min: config.rmssd_window_min_s, max: config.rmssd_window_max_s });
  $("rmssd-window-note").textContent = t("control.rmssdWindowNote", { min: config.rmssd_window_min_s, max: config.rmssd_window_max_s });
  if (document.activeElement !== input) input.value = config.rmssd_window_s;
}

function renderKnown() {
  const rest = known.filter((k) => !k.connected);
  $("known-section").classList.toggle("hidden", !rest.length);
  if (editing("known")) return;
  $("known").replaceChildren(...rest.map((k) => el("div", { class: "row" },
    aliasField(k.id, k.alias),
    el("div", { class: "main" }, el("div", { class: "title" }, k.name || k.id)),
    el("button", { onclick: () => run(() => post("/api/forget", { id: k.id })) }, t("control.forget")),
    el("button", { class: "primary", onclick: () => run(() => post("/api/connect", { address: k.address, name: k.name || k.id })) }, t("control.connect")))));
}

function renderScan() {
  $("scan").disabled = scan.busy;
  $("scan-progress").classList.toggle("hidden", !scan.busy);
  let text;
  if (scan.busy) text = t("control.scanning");
  else if (scan.error) text = problemText(scan.error);
  else if (!scan.scanned) text = t("control.notScanned");
  else if (!scan.found.length) text = t("control.foundNone");
  else text = scan.found.length === 1 ? t("control.found1") : t("control.foundN", { n: scan.found.length });
  $("scan-text").textContent = text;
  $("scan-text").style.color = scan.error ? "var(--bad)" : "";
  $("scan-auto").classList.toggle("hidden", !config?.auto_connect);
  $("connect-all").classList.toggle("hidden", scan.found.length < 2);
  $("found").replaceChildren(...scan.found.map((f) => el("div", { class: "row" },
    el("div", { class: "main" }, el("div", { class: "title" }, f.alias ? `${f.alias} · ${f.name}` : f.name),
      el("div", { class: "sub" }, f.rssi != null ? t("control.signal", { rssi: f.rssi }) : "")),
    el("button", { onclick: () => run(() => post("/api/connect", { address: f.address, name: f.name })) }, t("control.connect")))));
}

function tickProgress() {
  if (scan.busy && scan.seconds > 0) {
    const frac = Math.min(1, (performance.now() - scanStarted) / 1000 / scan.seconds);
    $("scan-progress").firstElementChild.style.width = `${frac * 100}%`;
  }
  requestAnimationFrame(tickProgress);
}

// Address builder: choose a target (all straps, every named strap, unnamed connected straps by ID) and panels; shows the view's
// address and the heart-rate WebSocket's, each with a copy button.
function renderTargets() {
  const targets = [["all", t("control.allStraps")]];
  const seen = new Set(["all"]);
  const add = (who, label) => { if (!seen.has(who)) { seen.add(who); targets.push([who, label]); } };
  for (const s of straps) if (s.alias) add(s.alias.toLowerCase(), t("control.whoConnected", { who: s.alias }));
  for (const k of known) if (k.alias) add(k.alias.toLowerCase(), t("control.whoNotConnected", { who: k.alias }));
  for (const s of straps) if (!s.alias) add(s.id.toLowerCase(), t("control.whoNoAlias", { who: s.id }));
  const key = JSON.stringify(targets);
  if (key === targetsKey) return;              // straps messages come every second: keep the open list and the copy feedback
  targetsKey = key;
  if (!seen.has(addr.who)) addr.who = "all";   // the chosen strap was renamed or forgotten
  $("addr-who").replaceChildren(...targets.map(([who, label]) => el("option", { value: who }, label)));
  $("addr-who").value = addr.who;
  renderAddress();
}

function renderAddress() {
  const panels = PANELS.filter((p) => addr.panels.has(p));
  const view = `${location.origin}/${addr.who}/${panels.length ? panels.join("+") : "all"}`;
  const socket = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/${addr.who}/bpm`;
  $("addr-panels").replaceChildren(...PANELS.map((p) => el("button", { type: "button", class: "chip", "aria-pressed": String(addr.panels.has(p)),
    onclick: () => { if (!addr.panels.delete(p)) addr.panels.add(p); renderAddress(); } }, t(`panel.${p}`))));
  const open = el("a", { class: "button", href: view, target: "_blank", rel: "noopener" }, t("control.addrOpen"));
  const viewBox = addressBox(view);
  viewBox.querySelector(".actions").append(open);
  $("addr-view").replaceChildren(viewBox);
  $("addr-socket").replaceChildren(addressBox(socket));
}

// Module scripts run after the page is parsed (and after i18n.js has loaded the texts).
{
  applyI18n();
  document.title = t("control.title");
  renderScan();
  $("scan").addEventListener("click", () => run(() => post("/api/scan")));
  $("connect-all").addEventListener("click", () => run(async () => {
    for (const f of [...scan.found]) await post("/api/connect", { address: f.address, name: f.name });
  }));
  const rw = $("rmssd-window");
  rw.addEventListener("keydown", (ev) => { if (ev.key === "Enter") rw.blur(); });
  rw.addEventListener("change", async () => {
    const v = Number(rw.value);
    if (!(await run(() => post("/api/settings", { rmssd_window_s: v }), t("control.sourceSettings")))) renderSettings();
  });
  const ac = $("auto-connect");
  ac.addEventListener("change", async () => {
    if (!(await run(() => post("/api/settings", { auto_connect: ac.checked }), t("control.sourceSettings")))) renderSettings();
  });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && picking) { picking = null; renderStraps(); } });
  $("addr-who").addEventListener("change", (ev) => { addr.who = ev.target.value; renderAddress(); });
  renderStraps();
  renderTargets();
  requestAnimationFrame(tickProgress);

  liveConnection((m) => {
    if (m.type === "straps") {
      straps = m.straps;
      if (picking && !straps.some((x) => x.id === picking)) picking = null;
      renderStraps(); renderTargets();
    }
    else if (m.type === "config") { config = m; renderSettings(); renderScan(); }
    else if (m.type === "known") { known = m.known; renderKnown(); renderTargets(); }
    else if (m.type === "scan") {
      if (m.busy && !scan.busy) scanStarted = performance.now();
      scan = m;
      renderScan();
    } else if (m.type === "beats") {
      const b = [...m.beats].reverse().find((x) => x.bpm !== null);
      if (b && Math.round(ourBpm.get(m.id) ?? -1) !== Math.round(b.bpm)) { ourBpm.set(m.id, b.bpm); renderStraps(); }
    } else if (m.type === "error") addError(m.id, problemText(m));
  }, (up) => {
    $("conn-dot").className = `dot ${up ? "ok" : "bad"}`;
    $("conn-text").textContent = t(up ? "control.serverUp" : "control.serverDown");
  });
}
