// Live view at a fixed address:  /<who>/<view>?options       (the gear top left edits the options and writes them into the address)
//   who    all (every connected strap, in connect order) | a strap's name (Kennung, e.g. p1) | a strap ID (e.g. 1496B436); any case.
//          A name that is not connected yet shows a waiting box and fills as soon as a strap with that name streams.
//   view   panels joined by '+', drawn top to bottom:  ecg  tacho  rmssd  bpm  acc  resp,  or 'all' (= ecg+tacho+rmssd with R peaks)
//   options  peaks=1|0 (R peaks in the ECG)   overlay=1 (all straps in one plot per panel; default: one box per strap)
//            ecg=8 (s, 2..60)  tacho=60 (s, 10..900)  rmssd=300 (s, 30..1800)  acc=30 (s, 5..60)  resp=60 (s, 20..300)   layout=columns (boxes side by side)
//            head=0|1 (title line)  theme=light|dark  bg=none (transparent)  gear=0 (hide the gear)  lang=de|en (else the browser's)
//            pause=1 (a pause button beside the gear; Space toggles it too)
// Pause: the plots stop being redrawn and keep the picture of that moment (redrawn at that moment only when the size or colours
// change); data keeps arriving. Resume fast-forwards to the live moment in CATCHUP_S and goes on as if it had never stopped.
// Time axis: every ECG frame carries the server's arrival time; each strap's sample index is mapped to server time (sliding minimum
// of arrival - index/fs = lowest-latency estimate) and the page shows server time minus DELAY_S. So all straps and panels share one
// time axis: R peaks of two straps on one body line up, and the right edge of every panel is the same moment.
import { addressBox, colorVar, liveConnection, resolveColor, stateLevel, stateText } from "./common.js";
import { applyI18n, browserLang, fmt, LANG_NAMES, LANGS, lang, t } from "./i18n.js";

const BUFFER_S = 90;          // ECG samples kept per strap (longest ECG window + delay + margin)
const BEATS_KEEP_S = 2000;    // beats kept per strap (longest trend window + margin)
const DELAY_S = 1.0;          // shown moment = server now - this: a frame (0.56 s of samples) plus Bluetooth jitter has arrived by then
const CLOCK_SPAN_S = 20;      // sliding window of the clock estimates (follows drift between strap, server and browser clocks)
const CLOCK_JUMP_S = 0.3;     // a clock estimate further off than this is taken at once, smaller changes are eased in
const MAX_DT_S = 0.25;        // longest step of one animation frame
const CATCHUP_S = 0.8;        // resume after a pause: fast-forward to the live moment in this time
const MIN_GRID_PX = 6;        // narrowest spacing (CSS px) of the fine ECG grid
const MIN_SPAN_UV = 1200;     // ECG autoscale never zooms in further than this (keeps noise from filling the panel)
const MIN_SPAN_RR_MS = 150;   // tachogram autoscale minimum span
const MIN_SPAN_ACC_MG = 30;   // acceleration lanes never zoom in further than this (keeps sensor noise small)
const ACC_AXES = ["X", "Y", "Z"];
const EASE_PER_S = 3;         // autoscale follow speed
const STALE_S = 4;            // no beat for this long: current values (bpm, RR, RMSSD) are not shown
const RESP_BUFFER_S = 320;    // breathing samples kept per strap (longest breathing window + delay + margin)
const MIN_SPAN_RESP_MG = 6;   // breathing autoscale minimum span (a calm breath moves the chest strap by a few mg)
const PANEL_NAMES = ["ecg", "tacho", "rmssd", "bpm", "acc", "resp"];
const PRESET_ALL = ["ecg", "tacho", "rmssd"];       // /<who>/all, with R peaks
const WINDOWS = {             // option: [default, min, max] in seconds (label: i18n window.<option>)
  ecg: [8, 2, 60], tacho: [60, 10, 900], rmssd: [300, 30, 1800], acc: [30, 5, 60], resp: [60, 20, 300],
};

const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------------------------------------------------------------------
// Ring buffer of one strap's samples, addressed by the server's continuous sample index. Missing samples read as NaN.
// channels > 1: each sample is an array of that many values (ACC: x, y, z); get(i, c) reads channel c.
class SampleBuffer {
  constructor(fs, channels = 1, seconds = BUFFER_S) {
    this.fs = fs;
    this.ch = channels;
    this.size = Math.ceil(fs * seconds);
    this.v = new Float32Array(this.size * channels);
    this.clear();
  }
  clear() {
    this.v.fill(NaN);
    this.newest = -1;      // highest index held
    this.oldest = 0;       // lowest index still held
    this.empty = true;
  }
  push(i0, s) {
    if (this.empty) { this.oldest = i0; this.newest = i0 - 1; this.empty = false; }
    const ch = this.ch;
    for (let i = Math.max(this.newest + 1, i0 - this.size); i < i0; i++) this.v.fill(NaN, (i % this.size) * ch, (i % this.size) * ch + ch);  // gap
    for (let k = 0; k < s.length; k++) {
      const at = ((i0 + k) % this.size) * ch;
      if (ch === 1) this.v[at] = s[k]; else for (let c = 0; c < ch; c++) this.v[at + c] = s[k][c];
    }
    this.newest = Math.max(this.newest, i0 + s.length - 1);
    this.oldest = Math.max(this.oldest, this.newest - this.size + 1);
  }
  get(i, c = 0) {
    return i < this.oldest || i > this.newest ? NaN : this.v[(i % this.size) * this.ch + c];
  }
}

// Minimum of the values added during the last `span` seconds (monotonic deque).
class SlidingMin {
  constructor(span) { this.span = span; this.q = []; }
  add(t, v) {
    while (this.q.length && this.q[this.q.length - 1][1] >= v) this.q.pop();
    this.q.push([t, v]);
    while (this.q[0][0] < t - this.span) this.q.shift();
  }
  get value() { return this.q.length ? this.q[0][1] : null; }
  clear() { this.q = []; }
}

// A clock offset: estimated by a SlidingMin, shown eased so the picture never jumps for a few milliseconds.
class Offset {
  constructor() { this.est = new SlidingMin(CLOCK_SPAN_S); this.value = null; }
  add(t, v) { this.est.add(t, v); }
  step(dt) {
    const target = this.est.value;
    if (target === null) { this.value = null; return; }
    if (this.value === null || Math.abs(target - this.value) > CLOCK_JUMP_S) this.value = target;
    else this.value += (target - this.value) * Math.min(1, dt);
  }
  clear() { this.est.clear(); this.value = null; }
}

// Last beat at or before index p (beats sorted by i) that satisfies pred, or null.
function lastBeat(beats, p, pred = () => true) {
  for (let k = beats.length - 1; k >= 0; k--) if (beats[k].i <= p && pred(beats[k])) return beats[k];
  return null;
}

// The strap's last beat on screen that satisfies pred, if it is recent (STALE_S) and the strap streams; else null.
function currentBeat(st, pred) {
  if (st.p === null || !st.info || st.info.state !== "streaming") return null;
  const b = lastBeat(st.beats, st.p, pred);
  return b && (st.p - b.i) / st.buf.fs < STALE_S ? b : null;
}

// Heart rate to show for a strap now ('' when there is none).
function bpmNow(st) {
  const b = currentBeat(st, (x) => x.bpm !== null);
  return b ? String(Math.round(b.bpm)) : "";
}

const dim = (st) => (st.info && st.info.state === "streaming" ? 1 : 0.35);

// ---------------------------------------------------------------------------------------------------------------------------
// Canvas helper: keeps the backing store at device pixels.
class Canvas {
  constructor(parent) {
    this.el = document.createElement("canvas");
    parent.append(this.el);
    this.ctx = this.el.getContext("2d");
    new ResizeObserver(() => this.fit()).observe(this.el);
    this.fit();
  }
  fit() {
    this.dpr = window.devicePixelRatio || 1;
    this.w = Math.max(1, Math.round(this.el.clientWidth * this.dpr));
    this.h = Math.max(1, Math.round(this.el.clientHeight * this.dpr));
    if (this.el.width !== this.w || this.el.height !== this.h) { this.el.width = this.w; this.el.height = this.h; redraw = true; }
  }
  font(px, weight = 400) {
    this.ctx.font = `${weight} ${Math.round(px * this.dpr)}px -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif`;
  }
}

// A nice tick step (1, 2, 5 x 10^n) giving about `count` ticks over `span`.
function tickStep(span, count) {
  const raw = span / count, mag = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 5, 10]) if (m * mag >= raw) return m * mag;
  return 10 * mag;
}

// Value range that eases toward its target, so axes do not jump.
class EasedRange {
  constructor() { this.lo = null; this.hi = null; }
  follow(lo, hi, dt) {
    if (this.lo === null) { this.lo = lo; this.hi = hi; return; }
    const k = Math.min(1, dt * EASE_PER_S);
    this.lo += (lo - this.lo) * k;
    this.hi += (hi - this.hi) * k;
  }
}

function dot(ctx, x, y, r, fill, stroke, lineWidth) {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, 2 * Math.PI);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lineWidth; ctx.stroke(); }
}

// ---------------------------------------------------------------------------------------------------------------------------
// Panels. draw(sts, dt, col, cfg, T): sts = the straps of this plot (one, or all with overlay), T = shown moment (server time).
// Each st has buf, beats, off (server time of sample 0), p (sample index at T, or null), color (resolved).

// Raw ECG (microvolts), autoscaled over all its straps, on a paper-like grid (0.2 s, 0.5 mV) that scrolls with time; optionally the
// detected R peaks as dots (a hollow ring: the RR interval ending there is an artefact).
class EcgPanel {
  constructor(holder) {
    this.c = new Canvas(holder);
    this.range = new EasedRange();
  }
  draw(sts, dt, col, cfg, T) {
    const { ctx, w, h, dpr } = this.c;
    ctx.clearRect(0, 0, w, h);
    const live = sts.filter((st) => st.p !== null);
    if (!live.length) return;
    const W = cfg.ecg;
    const x = (t) => w - ((T - t) / W) * w;
    const span = (st) => [Math.max(st.buf.oldest, Math.ceil((T - W - st.off) * st.buf.fs)), Math.floor(st.p)];

    let mn = Infinity, mx = -Infinity;
    for (const st of live) {
      const [i0, i1] = span(st);
      for (let i = i0; i <= i1; i++) {
        const v = st.buf.get(i);
        if (v < mn) mn = v;
        if (v > mx) mx = v;
      }
    }
    if (mn <= mx) {
      const c = (mn + mx) / 2, s = Math.max(MIN_SPAN_UV, (mx - mn) * 1.3);
      this.range.follow(c - s / 2, c + s / 2, dt);
    }
    if (this.range.lo === null) return;
    const { lo, hi } = this.range;
    const y = (v) => h * (hi - v) / (hi - lo);

    ctx.lineWidth = dpr;
    const fine = (w / W) * 0.2 >= MIN_GRID_PX * dpr;                    // 0.2 s lines only while they are not a grey blur
    for (let k = Math.ceil((T - W) * 5); k <= T * 5; k++) {            // every 0.2 s of server time, stronger every second
      if (!fine && k % 5) continue;
      const xx = Math.round(x(k / 5)) + 0.5;
      ctx.strokeStyle = k % 5 === 0 ? col.gridMajor : col.gridMinor;
      ctx.beginPath(); ctx.moveTo(xx, 0); ctx.lineTo(xx, h); ctx.stroke();
    }
    ctx.strokeStyle = col.gridMinor;
    for (let v = Math.ceil(lo / 500) * 500; v <= hi; v += 500) {
      ctx.beginPath(); ctx.moveTo(0, Math.round(y(v)) + 0.5); ctx.lineTo(w, Math.round(y(v)) + 0.5); ctx.stroke();
    }

    ctx.lineJoin = "round";
    for (const st of live) {
      const [i0, i1] = span(st), fs = st.buf.fs;
      ctx.globalAlpha = dim(st);
      ctx.strokeStyle = st.color;
      ctx.lineWidth = 2 * dpr;
      ctx.beginPath();
      let pen = false;
      for (let i = i0; i <= i1; i++) {
        const v = st.buf.get(i);
        if (Number.isNaN(v)) { pen = false; continue; }
        const px = x(st.off + i / fs), py = y(v);
        if (pen) ctx.lineTo(px, py); else { ctx.moveTo(px, py); pen = true; }
      }
      ctx.stroke();
      if (cfg.peaks) {
        for (const b of st.beats) {
          if (b.i < i0 || b.i > st.p) continue;
          const v = st.buf.get(Math.round(b.i));
          if (Number.isNaN(v)) continue;
          const artefact = b.rr !== null && !b.ok;
          dot(ctx, x(st.off + b.i / fs), y(v), 5 * dpr, artefact ? col.surface : st.color, artefact ? col.label2 : col.surface, 2 * dpr);
        }
      }
    }
    ctx.globalAlpha = 1;
    this.c.font(11);
    ctx.fillStyle = col.label3;
    ctx.fillText(t(cfg.peaks ? "ecg.captionPeaks" : "ecg.caption", { grid: fine ? 0.2 : 1 }), 16 * dpr, h - 6 * dpr);
  }
}

// Shared frame of the trend panels (tachogram, RMSSD): fixed relative time grid, value axis with labels, title, current values.
class TrendPanel {
  constructor(holder) {
    this.c = new Canvas(holder);
    this.range = new EasedRange();
  }
  // Draws the frame; -> plotting helpers (call done() after drawing the data).
  frame(col, windowS, T, title, values, range) {
    const { ctx, w, h, dpr } = this.c;
    ctx.clearRect(0, 0, w, h);
    const L = 48 * dpr, R = 16 * dpr, Tp = 30 * dpr, B = 22 * dpr;
    const pw = Math.max(1, w - L - R), ph = Math.max(1, h - Tp - B);
    const x = (t) => L + pw - ((T - t) / windowS) * pw;
    const { lo, hi } = range;
    const y = (v) => Tp + ph * (hi - v) / (hi - lo);

    this.c.font(11);
    ctx.lineWidth = dpr;
    ctx.fillStyle = col.label3;
    ctx.strokeStyle = col.gridMinor;
    ctx.textAlign = "center";
    const tstep = tickStep(windowS, Math.max(2, Math.min(6, Math.floor(pw / (70 * dpr)))));
    const paused = pause.at !== null;                                // the right edge is then not 'now'
    for (let s = 0; s <= windowS + 1e-9; s += tstep) {
      const xx = Math.round(x(T - s)) + 0.5;
      ctx.beginPath(); ctx.moveTo(xx, Tp); ctx.lineTo(xx, Tp + ph); ctx.stroke();
      ctx.textAlign = s === 0 ? "right" : "center";                 // the right edge's label ends there: never cut off
      ctx.fillText(s === 0 ? t(paused ? "axis.paused" : "axis.now") : t("axis.ago", { s }), s === 0 ? xx : Math.max(L, xx), h - 6 * dpr);
    }
    ctx.textAlign = "right";
    const vstep = tickStep(hi - lo, Math.max(2, Math.min(8, Math.floor(ph / (28 * dpr)))));
    for (let v = Math.ceil(lo / vstep) * vstep; v <= hi; v += vstep) {
      const yy = Math.round(y(v)) + 0.5;
      ctx.beginPath(); ctx.moveTo(L, yy); ctx.lineTo(L + pw, yy); ctx.stroke();
      ctx.fillText(String(Math.round(v)), L - 6 * dpr, yy + 4 * dpr);
    }
    ctx.textAlign = "left";
    this.c.font(13, 600);
    ctx.fillStyle = col.label2;
    ctx.fillText(title, L, 19 * dpr);
    this.c.font(17, 700);
    let xr = L + pw;                                                    // current values, right-aligned, one per strap
    ctx.textAlign = "right";
    for (let k = values.length - 1; k >= 0; k--) {
      ctx.fillStyle = values[k].color;
      ctx.fillText(values[k].text, xr, 20 * dpr);
      xr -= ctx.measureText(values[k].text).width + 14 * dpr;
    }
    ctx.textAlign = "left";
    ctx.save();
    ctx.beginPath(); ctx.rect(L, Tp - 8 * dpr, pw, ph + 16 * dpr); ctx.clip();
    return { ctx, dpr, x, y, lo, hi, done: () => ctx.restore() };
  }
  // beats of one strap inside the time window ending at T (and already on screen), as [server time, beat]
  visible(st, windowS, T, keep) {
    if (st.p === null) return [];
    const fs = st.buf.fs;
    return st.beats.filter((b) => b.i <= st.p && keep(b)).map((b) => [st.off + b.i / fs, b]).filter(([t]) => t >= T - windowS);
  }
  message(col, text) {
    const { ctx, w, h } = this.c;
    ctx.textAlign = "center";
    this.c.font(15);
    ctx.fillStyle = col.label2;
    ctx.fillText(text, w / 2, h / 2);
    ctx.textAlign = "left";
  }
}

// Tachogram: each beat's RR interval (ms) at the time of the beat. Accepted beats as dots joined by a line; artefacts (missed, extra
// or shifted beats, see hrv.py) as hollow grey rings, not joined.
class TachoPanel extends TrendPanel {
  draw(sts, dt, col, cfg, T) {
    const vis = sts.map((st) => [st, this.visible(st, cfg.tacho, T, (b) => b.rr !== null)]);
    const ok = vis.flatMap(([, v]) => v.filter(([, b]) => b.ok).map(([, b]) => b.rr));
    if (ok.length) {
      const lo = Math.min(...ok), hi = Math.max(...ok);
      const pad = Math.max(MIN_SPAN_RR_MS - (hi - lo), 0) / 2 + (hi - lo) * 0.1;
      this.range.follow(lo - pad, hi + pad, dt);
    }
    const values = [];
    for (const st of sts) {
      const last = currentBeat(st, (b) => b.ok);
      if (last) values.push({ text: `${fmt(Math.round(last.rr))} ms`, color: st.color });
    }
    const f = this.frame(col, cfg.tacho, T, t("tacho.title"), values, this.range.lo === null ? { lo: 600, hi: 1000 } : this.range);
    const { ctx, dpr, x, y, lo, hi } = f;
    for (const [st, beats] of vis) {
      ctx.globalAlpha = dim(st);
      ctx.strokeStyle = st.color;
      ctx.lineWidth = 2 * dpr;
      ctx.lineJoin = "round";
      ctx.beginPath();
      let prevOk = false;
      for (const [t, b] of beats) {
        if (b.ok) { if (prevOk) ctx.lineTo(x(t), y(b.rr)); else ctx.moveTo(x(t), y(b.rr)); }
        prevOk = b.ok;
      }
      ctx.stroke();
      for (const [t, b] of beats) {
        if (b.ok) dot(ctx, x(t), y(b.rr), 3.5 * dpr, st.color);
        else dot(ctx, x(t), y(Math.min(hi, Math.max(lo, b.rr))), 4 * dpr, null, col.label2, 2 * dpr);
      }
    }
    ctx.globalAlpha = 1;
    f.done();
    if (!ok.length) this.message(col, t("tacho.empty"));
  }
}

// RMSSD (ms) over the server's sliding window (config message), plotted at every beat.
class RmssdPanel extends TrendPanel {
  draw(sts, dt, col, cfg, T) {
    const vis = sts.map((st) => [st, this.visible(st, cfg.rmssd, T, (b) => b.rmssd !== null)]);
    const all = vis.flatMap(([, v]) => v.map(([, b]) => b.rmssd));
    if (all.length) this.range.follow(0, Math.max(40, Math.max(...all) * 1.2), dt);
    const values = [];
    for (const st of sts) {
      const last = currentBeat(st, (b) => b.rmssd !== null);
      if (last) values.push({ text: `${fmt(Math.round(last.rmssd))} ms`, color: st.color });
    }
    const f = this.frame(col, cfg.rmssd, T, serverConfig ? t("rmssd.title", { window: serverConfig.rmssd_window_s }) : "RMSSD (ms)", values, this.range.lo === null ? { lo: 0, hi: 100 } : this.range);
    const { ctx, dpr, x, y } = f;
    for (const [st, beats] of vis) {
      ctx.globalAlpha = dim(st);
      ctx.strokeStyle = st.color;
      ctx.lineWidth = 2.5 * dpr;
      ctx.lineJoin = "round";
      ctx.beginPath();
      beats.forEach(([t, b], k) => (k ? ctx.lineTo(x(t), y(b.rmssd)) : ctx.moveTo(x(t), y(b.rmssd))));
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    f.done();
    if (!all.length && serverConfig) this.message(col, t("rmssd.empty", { window: serverConfig.rmssd_window_s }));
  }
}

// Large heart rate (from the detected R peaks), one block per strap, with a heart that beats with each R peak.
class BpmPanel {
  constructor(holder) {
    this.holder = holder;
    holder.classList.add("bpm-panel");
    this.blocks = new Map();     // strap id -> {label, heart, num, lastI}
  }
  block(st) {
    if (!this.blocks.has(st.id)) {
      const one = el("div", "bpm-one");
      const label = el("div", "bpm-label"), heart = el("span", "bpm-heart", "♥"), num = el("span", "bpm-num", "–");
      const value = el("div", "bpm-value");
      value.append(heart, num, el("span", "bpm-unit", "bpm"));
      one.append(label, value);
      this.holder.insertBefore(one, this.holder.querySelector(".overlay"));
      this.blocks.set(st.id, { one, label, heart, num, lastI: null });
    }
    return this.blocks.get(st.id);
  }
  draw(sts, _dt, col, cfg) {
    const ids = new Set(sts.map((s) => s.id));
    for (const [id, b] of this.blocks) if (!ids.has(id)) { b.one.remove(); this.blocks.delete(id); }
    this.holder.style.setProperty("--n", String(Math.max(1, sts.length)));
    for (const st of sts) {
      const b = this.block(st);
      const label = cfg.head && sts.length === 1 ? "" : st.info ? st.info.label : "";
      if (b.label.textContent !== label) b.label.textContent = label;
      b.heart.style.color = st.color;
      const text = bpmNow(st) || "–";
      if (b.num.textContent !== text) b.num.textContent = text;
      const beat = st.p === null ? null : lastBeat(st.beats, st.p);
      if (beat && beat.i !== b.lastI) {
        if (b.lastI !== null) {
          b.heart.classList.remove("pulse");
          void b.heart.offsetWidth;                  // restart the CSS animation
          b.heart.classList.add("pulse");
        }
        b.lastI = beat.i;
      }
    }
  }
}

// Acceleration: one lane per axis (X, Y, Z), each strap's trace centred on its own mean over the window, so the small movements
// (breathing: a few to some tens of milli-g) show despite gravity (about 1000 mg); the lane label gives the mean and the scale.
class AccPanel {
  constructor(holder) {
    this.c = new Canvas(holder);
    this.ranges = ACC_AXES.map(() => new EasedRange());
  }
  draw(sts, dt, col, cfg, T) {
    const { ctx, w, h, dpr } = this.c;
    ctx.clearRect(0, 0, w, h);
    const live = sts.filter((st) => st.acc.p !== null);
    if (!live.length) {
      ctx.textAlign = "center";
      this.c.font(15);
      ctx.fillStyle = col.label2;
      ctx.fillText(t("acc.none"), w / 2, h / 2);
      ctx.textAlign = "left";
      return;
    }
    const W = cfg.acc, laneH = h / 3, L = 16 * dpr;
    const x = (tt) => w - ((T - tt) / W) * w;
    for (let a = 0; a < 3; a++) {
      const top = a * laneH, mid = top + laneH / 2;
      const stats = live.map((st) => {
        const A = st.acc, fs = A.buf.fs;
        const i0 = Math.max(A.buf.oldest, Math.ceil((T - W - A.off) * fs)), i1 = Math.floor(A.p);
        let sum = 0, n = 0, mn = Infinity, mx = -Infinity;
        for (let i = i0; i <= i1; i++) {
          const v = A.buf.get(i, a);
          if (Number.isNaN(v)) continue;
          sum += v; n++;
          if (v < mn) mn = v;
          if (v > mx) mx = v;
        }
        return { st, i0, i1, mean: n ? sum / n : null, dev: n ? Math.max(mx - sum / n, sum / n - mn) : 0 };
      });
      const dev = Math.max(MIN_SPAN_ACC_MG / 2, ...stats.map((s) => s.dev * 1.15));
      this.ranges[a].follow(-dev, dev, dt);
      const half = this.ranges[a].hi;
      const y = (v) => mid - (v / half) * (laneH / 2 - 4 * dpr);
      ctx.strokeStyle = a ? col.gridMajor : col.gridMinor;
      ctx.lineWidth = dpr;
      if (a) { ctx.beginPath(); ctx.moveTo(0, Math.round(top) + 0.5); ctx.lineTo(w, Math.round(top) + 0.5); ctx.stroke(); }
      ctx.strokeStyle = col.gridMinor;
      ctx.beginPath(); ctx.moveTo(0, Math.round(mid) + 0.5); ctx.lineTo(w, Math.round(mid) + 0.5); ctx.stroke();
      for (const s of stats) {
        if (s.mean === null) continue;
        const A = s.st.acc, fs = A.buf.fs;
        ctx.globalAlpha = dim(s.st);
        ctx.strokeStyle = s.st.color;
        ctx.lineWidth = 1.5 * dpr;
        ctx.lineJoin = "round";
        ctx.beginPath();
        let pen = false;
        for (let i = s.i0; i <= s.i1; i++) {
          const v = A.buf.get(i, a);
          if (Number.isNaN(v)) { pen = false; continue; }
          const px = x(A.off + i / fs), py = y(v - s.mean);
          if (pen) ctx.lineTo(px, py); else { ctx.moveTo(px, py); pen = true; }
        }
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
      this.c.font(12, 600);
      ctx.fillStyle = col.label2;
      const means = stats.filter((s) => s.mean !== null).map((s) => `${fmt(Math.round(s.mean))}`).join(" / ");
      ctx.fillText(t("acc.lane", { axis: ACC_AXES[a], mean: means }), L, top + 16 * dpr);
      ctx.textAlign = "right";
      this.c.font(11);
      ctx.fillStyle = col.label3;
      ctx.fillText(t("acc.scale", { mg: Math.round(half) }), w - 8 * dpr, top + 14 * dpr);
      ctx.textAlign = "left";
    }
  }
}

// Breathing (server: resp.py, from the acceleration): the chest's breathing movement (mg along the direction that carries it),
// one dot per breath, and the rate per minute, or why there is none: movement (no reading possible), still learning, or no
// breathing movement (breath held, or too shallow to see). Which end of a breath gets the dot depends on how the strap sits.
class RespPanel extends TrendPanel {
  draw(sts, dt, col, cfg, T) {
    const W = cfg.resp;
    const vis = sts.map((st) => {
      const R = st.resp;
      if (R.p === null) return { st, i0: 0, i1: -1 };
      return { st, i0: Math.max(R.buf.oldest, Math.ceil((T - W - R.off) * R.buf.fs)), i1: Math.floor(R.p) };
    });
    let dev = 0;
    for (const v of vis) for (let i = v.i0; i <= v.i1; i++) {
      const x = v.st.resp.buf.get(i);
      if (!Number.isNaN(x)) dev = Math.max(dev, Math.abs(x));
    }
    if (dev) this.range.follow(-Math.max(MIN_SPAN_RESP_MG / 2, dev * 1.15), Math.max(MIN_SPAN_RESP_MG / 2, dev * 1.15), dt);
    // one strap without a rate: its state goes across the plot instead of next to the title (no room for both on a phone)
    const wide = sts.length === 1 && RESP_STATE[sts[0].resp.state] && respText(sts[0], T) ? RESP_STATE[sts[0].resp.state][1] : null;
    const values = wide ? [] : sts.map((st) => ({ text: respText(st, T), color: st.color })).filter((v) => v.text);
    const f = this.frame(col, W, T, t("resp.title"), values, this.range.lo === null ? { lo: -10, hi: 10 } : this.range);
    const { ctx, dpr, x, y, lo, hi } = f;
    for (const v of vis) {
      const R = v.st.resp, fs = R.buf ? R.buf.fs : 1;
      ctx.globalAlpha = dim(v.st);
      ctx.strokeStyle = v.st.color;
      ctx.lineWidth = 2 * dpr;
      ctx.lineJoin = "round";
      ctx.beginPath();
      let pen = false;
      for (let i = v.i0; i <= v.i1; i++) {
        const val = R.buf.get(i);
        if (Number.isNaN(val)) { pen = false; continue; }
        const px = x(R.off + i / fs), py = y(val);
        if (pen) ctx.lineTo(px, py); else { ctx.moveTo(px, py); pen = true; }
      }
      ctx.stroke();
      for (const b of R.breaths) {
        if (b < v.i0 || b > v.i1) continue;
        const val = R.buf.get(b);
        if (!Number.isNaN(val)) dot(ctx, x(R.off + b / fs), y(Math.min(hi, Math.max(lo, val))), 4 * dpr, v.st.color, col.surface, 1.5 * dpr);
      }
    }
    ctx.globalAlpha = 1;
    f.done();
    const hasAcc = sts.some((st) => st.acc.p !== null);
    if (!vis.some((v) => v.i1 >= v.i0)) this.message(col, t(hasAcc ? "resp.wait" : "acc.none"));
    else if (wide) this.message(col, t(wide));
  }
}

// What the breathing panel shows for a strap at shown time T: '12 /min', the reason there is no rate, or '' (not streaming, or no
// breathing data for STALE_S, e.g. the ACC stopped while the ECG goes on).
function respText(st, T) {
  const R = st.resp;
  if (R.p === null || !st.info || st.info.state !== "streaming" || T - (R.off + R.buf.newest / R.buf.fs) > STALE_S) return "";
  if (R.state === "rate") return t("resp.rate", { rate: fmt(Math.round(R.rate)) });
  return RESP_STATE[R.state] ? t(RESP_STATE[R.state][0]) : "";
}
const RESP_STATE = {          // breathing state without a rate -> [short text next to the title, long text across the plot]
  motion: ["resp.short.motion", "resp.state.motion"],
  learning: ["resp.short.learning", "resp.state.learning"],
  none: ["resp.short.none", "resp.state.none"],
};

const PANELS = { ecg: EcgPanel, tacho: TachoPanel, rmssd: RmssdPanel, bpm: BpmPanel, acc: AccPanel, resp: RespPanel };

// ---------------------------------------------------------------------------------------------------------------------------
// The view's configuration <-> its address.
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function readConfig() {
  const problems = [];
  const parts = location.pathname.split("/").filter(Boolean).map(decodeURIComponent);
  const who = (parts[0] || "all").toLowerCase();
  const viewName = parts[1] || "all";
  const preset = viewName === "all";
  const panels = [];
  for (const name of preset ? PRESET_ALL : viewName.split("+")) {
    if (!PANEL_NAMES.includes(name)) problems.push(t("problem.view.unknownPanel", { name, list: [...PANEL_NAMES, "all"].join(", ") }));
    else if (!panels.includes(name)) panels.push(name);
  }
  if (!panels.length) problems.push(t("problem.view.noPanel"));
  const q = new URLSearchParams(location.search);
  const choice = (key, allowed) => {
    const v = q.get(key);
    if (v === null) return null;
    if (allowed.includes(v)) return v;
    problems.push(t("problem.view.badChoice", { key, value: v, list: allowed.join(", ") }));
    return null;
  };
  const cfg = { who, panels, problems };
  for (const [name, [def, min, max]] of Object.entries(WINDOWS)) {
    cfg[name] = def;
    if (q.has(name)) {
      const v = Number(q.get(name));
      if (Number.isFinite(v) && v >= min && v <= max) cfg[name] = v;
      else problems.push(t("problem.view.badWindow", { key: name, value: q.get(name), min, max, def }));
    }
  }
  const peaks = choice("peaks", ["0", "1"]);
  cfg.peaks = peaks === null ? preset : peaks === "1";
  cfg.overlay = choice("overlay", ["0", "1"]) === "1";
  cfg.layout = choice("layout", ["rows", "columns"]) || "rows";
  const head = choice("head", ["0", "1"]);
  cfg.head = head === null ? !(panels.length === 1 && panels[0] === "bpm") : head === "1";
  cfg.theme = choice("theme", ["light", "dark"]) || "";
  cfg.bg = choice("bg", ["none"]) || "";
  cfg.gear = choice("gear", ["0", "1"]) !== "0";
  cfg.lang = choice("lang", LANGS) || "";           // i18n.js has already applied it; read here to report a bad value and keep it
  cfg.pause = choice("pause", ["0", "1"]) === "1";
  return cfg;
}

// The address that reproduces cfg (only what differs from the defaults).
function addressOf(c) {
  const preset = PRESET_ALL.every((p, k) => c.panels[k] === p) && c.panels.length === PRESET_ALL.length;
  const q = new URLSearchParams();
  if (c.peaks !== preset) q.set("peaks", c.peaks ? "1" : "0");
  if (c.overlay) q.set("overlay", "1");
  for (const [name, [def]] of Object.entries(WINDOWS)) if (c[name] !== def) q.set(name, String(c[name]));
  if (c.layout !== "rows") q.set("layout", c.layout);
  const headDefault = !(c.panels.length === 1 && c.panels[0] === "bpm");
  if (c.head !== headDefault) q.set("head", c.head ? "1" : "0");
  if (c.theme) q.set("theme", c.theme);
  if (c.bg) q.set("bg", c.bg);
  if (!c.gear) q.set("gear", "0");
  if (c.lang) q.set("lang", c.lang);
  if (c.pause) q.set("pause", "1");
  const qs = q.toString();
  return `/${c.who}/${preset ? "all" : c.panels.join("+")}${qs ? `?${qs}` : ""}`;
}

function applyPageOptions() {
  if (cfg.theme) document.documentElement.dataset.theme = cfg.theme; else delete document.documentElement.dataset.theme;
  document.documentElement.classList.toggle("bare", cfg.bg === "none");
  document.body.classList.toggle("has-gear", cfg.gear);
  document.body.classList.toggle("has-pause", cfg.pause);
  $("gear").classList.toggle("hidden", !cfg.gear);
  $("pause").classList.toggle("hidden", !cfg.pause);
  if (!cfg.pause && pause.at !== null) setPaused(false);    // the button went away: nothing may stay frozen without a way back
  document.title = t("view.title", { who: cfg.who, panels: cfg.panels.map((p) => t(`panel.${p}`)).join(" + ") });
  resolveColors();
}

// ---------------------------------------------------------------------------------------------------------------------------
// Live settings (gear). Every change is applied at once and written into the address (history.replaceState).
function buildSettings() {
  const f = $("settings");
  const check = (name, label, checked, cls = "") => {
    const l = el("label", cls);
    const i = el("input");
    Object.assign(i, { type: "checkbox", name, checked });
    l.append(i, label);
    return l;
  };
  const radio = (name, value, label, checked) => {
    const l = el("label", "inline");
    const i = el("input");
    Object.assign(i, { type: "radio", name, value, checked });
    l.append(i, label);
    return l;
  };
  const group = (legend, ...children) => {
    const fs = el("fieldset");
    fs.append(el("legend", "", legend), ...children);
    return fs;
  };
  const number = (name, [, min, max]) => {
    const l = el("label");
    const i = el("input");
    Object.assign(i, { type: "number", name, min, max, step: 1, value: cfg[name] });
    l.append(t(`window.${name}`), i, "s");
    return l;
  };
  const select = el("select");
  select.name = "theme";
  const options = (name, label, current, pairs) => {
    const s = el("select");
    s.name = name;
    for (const [v, text] of pairs) {
      const o = el("option", "", text);
      o.value = v;
      o.selected = current === v;
      s.append(o);
    }
    const l = el("label");
    l.append(label, s);
    return l;
  };
  const themeLabel = options("theme", t("settings.theme"), cfg.theme,
    [["", t("settings.themeSystem")], ["light", t("settings.themeLight")], ["dark", t("settings.themeDark")]]);
  const langLabel = options("lang", t("settings.lang"), cfg.lang,
    [["", `${t("settings.langBrowser")}`], ...LANGS.map((l) => [l, LANG_NAMES[l]])]);
  const address = addressBox(location.origin + addressOf(cfg), "settings-address");
  const reset = el("button", "", t("settings.reset"));
  reset.type = "button";
  reset.addEventListener("click", () => { history.replaceState(null, "", `/${cfg.who}/${cfg.panels.join("+")}`); reconfigure(readConfig()); buildSettings(); });
  const done = el("button", "primary", t("settings.done"));
  done.type = "button";
  done.addEventListener("click", () => toggleSettings(false));
  const actions = el("div", "actions");
  actions.append(reset, done);
  const note = el("p", "note", serverConfig ? t("settings.rmssdNote", { window: serverConfig.rmssd_window_s }) : "");
  note.id = "settings-rmssd";

  f.replaceChildren(
    group(t("settings.panels"), ...PANEL_NAMES.map((p) => check(`panel-${p}`, t(`panel.${p}`), cfg.panels.includes(p), "inline"))),
    group(t("settings.ecg"), check("peaks", t("settings.peaks"), cfg.peaks)),
    group(t("settings.straps"), radio("overlay", "0", t("settings.perStrap"), !cfg.overlay),
      radio("overlay", "1", t("settings.overlay"), cfg.overlay)),
    group(t("settings.layout"), radio("layout", "rows", t("settings.rows"), cfg.layout === "rows"),
      radio("layout", "columns", t("settings.columns"), cfg.layout === "columns")),
    group(t("settings.windows"), ...Object.entries(WINDOWS).map(([n, w]) => number(n, w)), note),
    group(t("settings.page"), check("head", t("settings.head"), cfg.head), check("bg", t("settings.transparent"), cfg.bg === "none"),
      check("pause", t("settings.pauseButton"), cfg.pause), themeLabel, langLabel),
    group(t("settings.address"), address),
    actions,
  );
  syncSettingsState();
}

function syncSettingsState() {
  const f = $("settings");
  for (const i of f.querySelectorAll("input[name=layout]")) {
    i.disabled = cfg.overlay;
    i.parentElement.classList.toggle("disabled", cfg.overlay);
  }
  f.elements.peaks.disabled = !cfg.panels.includes("ecg");
  f.elements.peaks.parentElement.classList.toggle("disabled", !cfg.panels.includes("ecg"));
}

function readSettings() {
  const f = $("settings").elements;
  const panels = PANEL_NAMES.filter((p) => f[`panel-${p}`].checked);
  const next = { ...cfg, problems: [], panels: panels.length ? panels : cfg.panels };
  next.peaks = f.peaks.checked;
  next.overlay = f.overlay.value === "1";
  next.layout = f.layout.value;
  for (const [name, [def, min, max]] of Object.entries(WINDOWS)) {
    const v = Number(f[name].value);
    next[name] = Number.isFinite(v) && v >= min && v <= max ? v : cfg[name] ?? def;
  }
  next.head = f.head.checked;
  next.bg = f.bg.checked ? "none" : "";
  next.pause = f.pause.checked;
  next.theme = f.theme.value;
  next.lang = f.lang.value;
  return next;
}

function toggleSettings(open) {
  $("settings").classList.toggle("hidden", !open);
  $("gear").setAttribute("aria-expanded", String(open));
  if (open) buildSettings();
}

function reconfigure(next) {
  cfg = next;
  history.replaceState(null, "", addressOf(cfg));
  if ((cfg.lang || browserLang) !== lang) { location.reload(); return; }     // texts are fixed per page load (i18n.js)
  applyPageOptions();
  showProblems();
  shownKey = "";
  onStraps(serverList);
  const code = $("settings-address");
  if (code) code.textContent = location.origin + addressOf(cfg);
}

function showProblems() {
  $("notice").textContent = cfg.problems.join(" ");
  $("notice").classList.toggle("hidden", !cfg.problems.length);
}

// ---------------------------------------------------------------------------------------------------------------------------
// Straps and boxes.
let cfg = readConfig();
const straps = new Map();     // strap id -> {id, info, buf, beats, clock: Offset, off, p, color}
const serverClock = new Offset();   // browser time - server time
let serverList = [];
let serverConfig = null;
let shownKey = "";
let colors = null;
let boxes = [];               // [{ids, box, head, panels: [{panel, overlay}]}]
const pause = { at: null, lag: 0, catchup: 0 };   // at: shown moment while paused (server time); lag: seconds behind live while
                                                  // fast-forwarding after a resume, shrinking to 0 over catchup seconds
let redraw = true;            // while paused: draw once more (a canvas was resized, colours or panels changed)

// Pause (true) or resume (false). Resuming fast-forwards from the paused moment to live (pause.lag -> 0 in CATCHUP_S).
function setPaused(on) {
  const live = liveMoment();
  if (on && pause.at === null && live !== null) {
    pause.at = live - pause.lag;                      // also mid fast-forward: stop at the moment shown
    pause.lag = 0;
  } else if (!on && pause.at !== null) {
    pause.lag = live === null ? 0 : Math.max(0, live - pause.at);
    pause.catchup = pause.lag;
    pause.at = null;
  }
  const paused = pause.at !== null;
  redraw = true;                                      // once more: the time axis then says 'paused'
  const b = $("pause");
  b.setAttribute("aria-pressed", String(paused));
  b.textContent = paused ? "▶︎" : "⏸︎";
  const label = t(paused ? "view.resume" : "view.pause");
  b.title = label;
  b.setAttribute("aria-label", label);
}

// The live shown moment (server time), or null before the server clock is known.
function liveMoment() {
  return serverClock.value === null ? null : Date.now() / 1000 - serverClock.value - DELAY_S;
}

function resolveColors() {
  colors = {
    gridMinor: resolveColor("--grid-minor"), gridMajor: resolveColor("--grid-major"), surface: resolveColor("--surface"),
    label2: resolveColor("--label-2"), label3: resolveColor("--label-3"), noStrap: resolveColor("--label-3"),
  };
  redraw = true;
  for (const st of straps.values()) st.color = st.info ? resolveColor(colorVar(st.info.color)) : colors.noStrap;
}

function strapState(id) {
  if (!straps.has(id)) {
    straps.set(id, { id, info: null, buf: null, beats: [], clock: new Offset(), off: null, p: null, color: null,
      acc: { buf: null, clock: new Offset(), off: null, p: null },
      resp: { buf: null, clock: new Offset(), off: null, p: null, breaths: [], state: null, rate: null } });
  }
  return straps.get(id);
}

// ids of the straps this page shows; a name that is not connected gives the placeholder '?<name>'
function shownIds() {
  if (cfg.who === "all") return serverList.map((s) => s.id);
  const m = serverList.find((s) => (s.alias || "").toLowerCase() === cfg.who)
    || serverList.find((s) => s.id.toLowerCase() === cfg.who);
  return [m ? m.id : `?${cfg.who}`];
}

function messageBox(text) {
  const box = el("section", "strap");
  const holder = el("div", "panel");
  holder.append(el("div", "overlay", text));
  box.append(holder);
  return box;
}

function makeBox(ids) {
  const box = el("section", "strap");
  const head = el("div", `strap-head${ids.length === 1 ? " single" : ""}`);
  head.classList.toggle("hidden", !cfg.head);
  for (const _ of ids) {
    const chip = el("span", "chip");
    chip.append(el("span", "dot"), el("span", "name"), el("span", "sub"), el("span", "state"), el("span", "bpm"));
    head.append(chip);
  }
  box.append(head);
  const panels = cfg.panels.map((name) => {
    const holder = el("div", `panel panel-${name}`);
    box.append(holder);
    const overlay = el("div", "overlay");
    const panel = new PANELS[name](holder);
    holder.append(overlay);
    return { panel, overlay };
  });
  return { ids, box, head, panels };
}

function rebuild() {
  const ids = shownIds();
  const container = $("straps");
  container.classList.toggle("columns", cfg.layout === "columns" && !cfg.overlay);
  const real = ids.filter((id) => !id.startsWith("?"));
  boxes = [];
  const elems = [];
  if (!cfg.panels.length) {                        // nothing valid to draw: the notice above says why
    container.replaceChildren();
    return;
  }
  if (cfg.overlay && real.length) {
    boxes.push(makeBox(real));
  } else {
    for (const id of real) boxes.push(makeBox([id]));
  }
  for (const b of boxes) elems.push(b.box);
  if (ids.some((id) => id.startsWith("?"))) {
    elems.push(messageBox(t("view.waitWho", { who: cfg.who })));
  } else if (!ids.length) {
    elems.push(messageBox(t("view.noStraps")));
  }
  container.replaceChildren(...elems);
  redraw = true;
  updateHeads();
}

function updateHeads() {
  for (const b of boxes) {
    b.ids.forEach((id, k) => {
      const st = straps.get(id);
      if (!st || !st.info) return;
      const [dotEl, name, sub, state] = b.head.children[k].children;
      dotEl.style.background = `var(${colorVar(st.info.color)})`;
      name.textContent = st.info.label;
      sub.textContent = st.info.simulated ? t("view.simulated") : st.info.alias ? st.info.id : "";
      const showState = b.ids.length === 1 || st.info.state !== "streaming" || st.info.contact === false;
      state.textContent = showState ? stateText(st.info) : "";
      state.className = `state ${stateLevel(st.info)}`;
    });
    let overlay = "";
    if (b.ids.length === 1) {
      const st = straps.get(b.ids[0]);
      if (st && st.info && st.info.state !== "streaming") overlay = stateText(st.info);
      else if (st && (!st.buf || st.buf.empty)) overlay = t("view.waitData");
    } else if (b.ids.every((id) => { const st = straps.get(id); return !st || !st.buf || st.buf.empty; })) {
      overlay = t("view.waitData");
    }
    for (const p of b.panels) p.overlay.textContent = overlay;
  }
}

function forgetEcg(st) {
  if (st.buf) st.buf.clear();
  st.beats = [];
  st.clock.clear();
  st.off = null;
  st.p = null;
}

function forgetAcc(st) {
  if (st.acc.buf) st.acc.buf.clear();
  st.acc.clock.clear();
  st.acc.off = null;
  st.acc.p = null;
}

function forgetResp(st) {
  const R = st.resp;
  if (R.buf) R.buf.clear();
  R.clock.clear();
  R.off = null;
  R.p = null;
  R.breaths = [];
  R.state = R.rate = null;
}

function forgetData(st) {
  forgetEcg(st);
  forgetAcc(st);
  forgetResp(st);
}

function onStraps(list) {
  serverList = list;
  const present = new Set(list.map((s) => s.id));
  for (const s of list) strapState(s.id).info = s;
  for (const [id, st] of straps) if (!present.has(id)) { st.info = null; forgetData(st); }
  resolveColors();
  const key = shownIds().join(",");
  if (key !== shownKey) { shownKey = key; rebuild(); } else updateHeads();
}

function onEcg(m) {
  const st = strapState(m.id);
  if (!st.buf || st.buf.fs !== m.fs) st.buf = new SampleBuffer(m.fs);
  if (m.reset) forgetEcg(st);
  const wasEmpty = st.buf.empty;
  st.buf.push(m.i0, m.s);
  st.clock.add(m.t, m.t - (m.i0 + m.s.length - 1) / m.fs);      // server time of sample 0 + this frame's latency
  serverClock.add(Date.now() / 1000, Date.now() / 1000 - m.t);  // browser - server + network latency
  if (wasEmpty) updateHeads();
}

function onAcc(m) {
  const A = strapState(m.id).acc;
  if (!A.buf || A.buf.fs !== m.fs) A.buf = new SampleBuffer(m.fs, 3);
  if (m.reset) forgetAcc(strapState(m.id));
  A.buf.push(m.i0, m.s);
  A.clock.add(m.t, m.t - (m.i0 + m.s.length - 1) / m.fs);
}

function onResp(m) {
  const st = strapState(m.id), R = st.resp;
  if (!R.buf || R.buf.fs !== m.fs) R.buf = new SampleBuffer(m.fs, 1, RESP_BUFFER_S);
  if (m.reset) forgetResp(st);
  if (m.s.length) {
    R.buf.push(m.i0, m.s.map((v) => (v === null ? NaN : v)));
    R.clock.add(m.t, m.t - (m.i0 + m.s.length - 1) / m.fs);
  }
  R.breaths.push(...m.breaths);
  const keep = R.buf.oldest;
  let k = 0;
  while (k < R.breaths.length && R.breaths[k] < keep) k++;
  if (k) R.breaths.splice(0, k);
  R.state = m.state;
  R.rate = m.rate;
}

function onBeats(m) {
  const st = strapState(m.id);
  if (m.replace) st.beats = m.beats.slice(); else st.beats.push(...m.beats);
  if (st.buf && st.beats.length) {
    const keep = st.beats[st.beats.length - 1].i - BEATS_KEEP_S * st.buf.fs;
    let k = 0;
    while (k < st.beats.length && st.beats[k].i < keep) k++;
    if (k) st.beats.splice(0, k);
  }
}

let last = performance.now();
function frame(now) {
  const dt = Math.min(MAX_DT_S, (now - last) / 1000);
  last = now;
  serverClock.step(dt);
  if (pause.lag > 0) pause.lag = Math.max(0, pause.lag - dt * pause.catchup / CATCHUP_S);
  const live = liveMoment();
  if (live !== null && (pause.at === null || redraw)) {
    redraw = false;
    const T = pause.at ?? live - pause.lag;
    for (const st of straps.values()) {
      st.clock.step(dt);
      st.off = st.clock.value;
      st.p = st.off === null || !st.buf || st.buf.empty ? null : Math.min(st.buf.newest + 1, (T - st.off) * st.buf.fs);
      const A = st.acc;
      A.clock.step(dt);
      A.off = A.clock.value;
      A.p = A.off === null || !A.buf || A.buf.empty ? null : Math.min(A.buf.newest, (T - A.off) * A.buf.fs);
      const R = st.resp;
      R.clock.step(dt);
      R.off = R.clock.value;
      R.p = R.off === null || !R.buf || R.buf.empty ? null : Math.min(R.buf.newest, (T - R.off) * R.buf.fs);
    }
    for (const b of boxes) {
      const sts = b.ids.map((id) => straps.get(id)).filter((st) => st && st.info);
      for (const { panel } of b.panels) panel.draw(sts, dt, colors, cfg, T);
      if (cfg.head) {
        b.ids.forEach((id, k) => {
          const st = straps.get(id);
          const bpmEl = b.head.children[k].lastChild;
          const text = st && !cfg.panels.includes("bpm") ? bpmNow(st) : "";
          if (bpmEl.dataset.v !== text) {
            bpmEl.dataset.v = text;
            bpmEl.replaceChildren(...(text ? [text, el("small", "", "bpm")] : []));
          }
        });
      }
    }
  }
  requestAnimationFrame(frame);
}

// Module scripts run after the page is parsed (and after i18n.js has loaded the texts).
{
  applyI18n();
  applyPageOptions();
  showProblems();
  $("gear").addEventListener("click", () => toggleSettings($("settings").classList.contains("hidden")));
  setPaused(false);                                   // label and icon
  $("pause").addEventListener("click", () => setPaused(pause.at === null));
  document.addEventListener("keydown", (ev) => {
    const typing = ev.target instanceof HTMLInputElement || ev.target instanceof HTMLSelectElement || ev.target instanceof HTMLButtonElement;
    if (ev.key === " " && cfg.pause && !typing && !ev.repeat) { ev.preventDefault(); setPaused(pause.at === null); }
  });
  $("settings").addEventListener("input", () => {
    const f = $("settings").elements;
    const none = !PANEL_NAMES.some((p) => f[`panel-${p}`].checked);
    reconfigure(readSettings());
    if (none) buildSettings();            // at least one panel stays: show its tick again
    else syncSettingsState();
  });
  $("settings").addEventListener("submit", (ev) => ev.preventDefault());
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") toggleSettings(false); });
  document.addEventListener("pointerdown", (ev) => {
    if (!$("settings").classList.contains("hidden") && !$("settings").contains(ev.target) && ev.target !== $("gear")) toggleSettings(false);
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", resolveColors);
  rebuild();
  requestAnimationFrame(frame);
  liveConnection((m) => {
    if (m.type === "straps") onStraps(m.straps);
    else if (m.type === "ecg") onEcg(m);
    else if (m.type === "beats") onBeats(m);
    else if (m.type === "acc") onAcc(m);
    else if (m.type === "resp") onResp(m);
    else if (m.type === "config") {
      serverConfig = m;
      const note = $("settings-rmssd");
      if (note) note.textContent = t("settings.rmssdNote", { window: m.rmssd_window_s });
    }
  }, (up) => {
    $("offline").classList.toggle("hidden", up);
    if (up) { serverClock.clear(); for (const st of straps.values()) forgetData(st); }
  });
}
