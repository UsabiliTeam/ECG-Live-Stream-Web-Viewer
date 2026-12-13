// Shared by both pages: the live connection, strap colours, state texts, the JSON POST helper and copyable addresses.
import { problemText, t } from "./i18n.js";

const STATES = ["connecting", "streaming", "noData", "disconnected"];

// 'ok' | 'warn' | 'bad' for the status dot / text
export function stateLevel(strap) {
  if (strap.state === "streaming") return strap.contact === false ? "warn" : "ok";
  if (strap.state === "disconnected") return "bad";
  return "warn";
}

export function stateText(strap) {
  if (!STATES.includes(strap.state)) throw new Error(`unknown strap state ${strap.state}`);
  if (strap.state === "streaming" && strap.contact === false) return t("state.noContact");
  return t(`state.${strap.state}`);
}

// CSS variable of a strap's colour (the server keeps a palette index per strap, unique among connected straps).
export const COLORS_N = 16;
export function colorVar(index) {
  if (!Number.isInteger(index) || index < 0 || index >= COLORS_N) throw new Error(`invalid strap colour ${index}`);
  return `--c${index}`;
}

// A CSS colour variable resolved to rgb() for <canvas> (light-dark() is only resolved on real properties).
const probe = document.createElement("span");
probe.style.display = "none";
document.documentElement.append(probe);
export function resolveColor(varName) {
  probe.style.color = `var(${varName})`;
  return getComputedStyle(probe).color;
}

// One WebSocket to /ws, reopened after a drop. onMessage(obj); onStatus(true|false) when it opens / closes.
export function liveConnection(onMessage, onStatus) {
  let ws;
  function open() {
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    ws.onopen = () => onStatus(true);
    ws.onmessage = (ev) => onMessage(JSON.parse(ev.data));
    ws.onclose = () => { onStatus(false); setTimeout(open, 1000); };
  }
  open();
}

// A copyable address: <div class="address"><code>text</code><span class="actions"><button>Copy</button></span></div>; more buttons
// may be appended to .actions (they wrap together on narrow screens). Without clipboard access (e.g. plain HTTP from another
// computer) the text is selected instead, for Cmd+C.
export function addressBox(text, id) {
  const code = document.createElement("code");
  code.textContent = text;
  if (id) code.id = id;
  const copy = document.createElement("button");
  copy.type = "button";
  copy.textContent = t("settings.copy");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(code.textContent);
      copy.textContent = t("settings.copied");
    } catch {
      getSelection().selectAllChildren(code);
      copy.textContent = t("settings.selected");
    }
    setTimeout(() => { copy.textContent = t("settings.copy"); }, 1500);
  });
  const actions = document.createElement("span");
  actions.className = "actions";
  actions.append(copy);
  const box = document.createElement("div");
  box.className = "address";
  box.append(code, actions);
  return box;
}

// POST JSON; -> the reply. A failure throws an Error whose message is the problem's text in the page language
// (server problems.py {code, params}; a reply that is not one of those, or no reply, is reported as such).
export async function post(path, body = {}) {
  let r;
  try {
    r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    throw new Error(problemText({ code: "network" }));
  }
  if (r.ok) return r.json();
  const text = await r.text();
  let problem = null;
  try { problem = JSON.parse(text); } catch { /* not JSON: reported below */ }
  if (problem && typeof problem.code === "string") throw new Error(problemText(problem));
  throw new Error(problemText({ code: "bad_request", params: { detail: `${path}: ${r.status} ${text.slice(0, 120)}` } }));
}
