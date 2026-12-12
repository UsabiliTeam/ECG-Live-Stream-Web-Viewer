// Atem-Testparcours für EKG Live: führt mit exakten Zeiten durch Ruhe, vorgegebene Atemtempi, Luftanhalten, Haltungswechsel,
// Sprechen und Bewegung. Kreis und Klangschale nach MeTime (breath.js); jede Phase wird mit Uhrzeit (ms seit 1970, dieselbe Uhr
// wie die Aufnahme) protokolliert und am Ende als JSON heruntergeladen.
(function () {
  "use strict";

  // Ablauf. paced: [Phase, Sekunden] wiederholt `cycles`-mal; free: freie Atmung mit Anweisung.
  const COURSE = [
    { id: "sit_rest", title: "Sitzen, normal atmen", cue: "Ruhig sitzen, nicht bewusst steuern", free: 120 },
    { id: "sit_6", title: "Sitzen · 6 Atemzüge pro Minute", cue: "Langsam, dem Kreis folgen", paced: [["in", 5], ["out", 5]], cycles: 6 },
    { id: "sit_15", title: "Sitzen · 15 Atemzüge pro Minute", cue: "Zügig, dem Kreis folgen", paced: [["in", 2], ["out", 2]], cycles: 15 },
    { id: "sit_10_long_out", title: "Sitzen · länger ausatmen", cue: "4 s ein, 6 s aus", paced: [["in", 4], ["out", 6]], cycles: 6 },
    { id: "sit_hold", title: "Sitzen · Luft anhalten", cue: "Nach dem Ausatmen 20 s nicht atmen", paced: [["in", 4], ["out", 6], ["hold", 20]], cycles: 1 },
    { id: "sit_after_hold", title: "Sitzen, normal atmen", cue: "Wieder frei atmen", free: 30 },
    { id: "stand_up", title: "Aufstehen", cue: "Ruhig hinstellen", free: 10 },
    { id: "stand_12", title: "Stehen · 12 Atemzüge pro Minute", cue: "Dem Kreis folgen", paced: [["in", 2.5], ["out", 2.5]], cycles: 12 },
    { id: "stand_talk", title: "Stehen · laut sprechen", cue: "Vorlesen oder erzählen, durchgehend", free: 60 },
    { id: "stand_move", title: "Arme bewegen, Oberkörper drehen", cue: "Locker, aber deutlich", free: 60 },
    { id: "walk", title: "Gehen", cue: "Im Raum oder auf der Stelle", free: 60 },
    { id: "sit_down", title: "Hinsetzen", cue: "Ruhig hinsetzen", free: 10 },
    { id: "sit_8", title: "Sitzen · 8 Atemzüge pro Minute", cue: "Dem Kreis folgen", paced: [["in", 3], ["out", 4.5]], cycles: 8 },
    { id: "sit_rest_end", title: "Sitzen, normal atmen", cue: "Ruhig sitzen, nicht bewusst steuern", free: 60 },
  ];
  const LEAD_IN_S = 5;                       // Countdown vor dem Start
  const PHASE_TEXT = { in: "Einatmen", out: "Ausatmen", hold: "Luft anhalten", free: "Frei atmen" };
  const FROM_S = Number(new URLSearchParams(location.search).get("from")) || 0;   // nur zum Testen der Seite: später einsteigen
  const EMPTY = 0.5, FULL = 1.0;

  // Zeitplan: jede Phase mit Start (s ab Parcours-Beginn), Dauer, Art, Abschnitt.
  const plan = [];
  let at = 0;
  for (const seg of COURSE) {
    if (seg.free) {
      plan.push({ seg, kind: "free", start: at, seconds: seg.free });
      at += seg.free;
    } else {
      for (let c = 0; c < seg.cycles; c++) {
        for (const [kind, s] of seg.paced) {
          plan.push({ seg, kind, start: at, seconds: s, cycle: c });
          at += s;
        }
      }
    }
  }
  const TOTAL = at;

  // ---- Klangschale (wie MeTime BreathBowl) ----
  let audio = null, buffers = {};
  async function initSound() {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC || !window.BOWL_SOUNDS) return;
    audio = new AC();
    const decode = (b64) => {
      const bin = atob(b64), bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return new Promise((ok, fail) => audio.decodeAudioData(bytes.buffer, ok, fail));
    };
    buffers.in = await decode(window.BOWL_SOUNDS.inhale);
    buffers.out = await decode(window.BOWL_SOUNDS.exhale);
  }
  function ring(kind, volume) {
    if (!audio || audio.state !== "running" || !buffers[kind]) return;
    const src = audio.createBufferSource(), gain = audio.createGain();
    src.buffer = buffers[kind];
    gain.gain.value = volume;
    src.connect(gain).connect(audio.destination);
    src.start();
  }

  // ---- Kreis ----
  const NS = "http://www.w3.org/2000/svg";
  function svgEl(name, attrs) {
    const e = document.createElementNS(NS, name);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    return e;
  }
  function buildCircle(svg) {
    const defs = svgEl("defs", {});
    const grad = svgEl("radialGradient", { id: "breathFill", cx: "140", cy: "140", r: "140", gradientUnits: "userSpaceOnUse" });
    grad.append(svgEl("stop", { offset: String(10 / 140), class: "grad-inner" }), svgEl("stop", { offset: "1", class: "grad-outer" }));
    defs.append(grad);
    const group = svgEl("g", {});
    group.append(svgEl("circle", { cx: 140, cy: 140, r: 140, fill: "url(#breathFill)" }), svgEl("circle", { cx: 140, cy: 140, r: 139, class: "ring" }));
    svg.append(defs, svgEl("circle", { cx: 140, cy: 140, r: 140, class: "halo" }), group);
    return (s, faded) => {
      group.setAttribute("transform", `translate(140 140) scale(${s}) translate(-140 -140)`);
      svg.style.opacity = faded ? 0.25 : 1;
    };
  }
  function circleScale(p, progress) {
    const eased = (1 - Math.cos(Math.PI * progress)) / 2;
    if (p.kind === "in") return EMPTY + (FULL - EMPTY) * eased;
    if (p.kind === "out") return FULL - (FULL - EMPTY) * eased;
    if (p.kind === "hold") return EMPTY;
    return 0.75;
  }

  // ---- Protokoll ----
  const log = { course: COURSE, total_s: TOTAL, start_epoch_ms: null, phases: [], finished: false };
  window.parcoursLog = log;                  // zum Nachsehen in der Konsole
  function download() {
    const blob = new Blob([JSON.stringify(log, null, 1)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `atemparcours-${new Date(log.start_epoch_ms).toISOString().replace(/[:.]/g, "-")}.json`;
    a.click();
  }

  // ---- Ablauf ----
  const $ = (id) => document.getElementById(id);
  const fmt = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  let draw, fit, t0Perf = null, t0Epoch = null, current = -1;

  function phaseAt(t) {
    let lo = 0, hi = plan.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (plan[mid].start <= t) lo = mid; else hi = mid - 1;
    }
    return lo;
  }

  function nextSegmentTitle(k) {
    for (let j = k + 1; j < plan.length; j++) if (plan[j].seg !== plan[k].seg) return plan[j].seg.title;
    return "Ende";
  }

  function frame(now) {
    const t = (now - t0Perf) / 1000 - LEAD_IN_S + FROM_S;
    if (t < FROM_S) {
      $("seg").textContent = "Gleich geht es los";
      $("phase").textContent = String(Math.ceil(FROM_S - t));
      $("cue").textContent = `Zuerst: ${plan[0].seg.title}`;
      draw(EMPTY, true);
      requestAnimationFrame(frame);
      return;
    }
    if (log.start_epoch_ms === null) { log.start_epoch_ms = Math.round(t0Epoch + LEAD_IN_S * 1000); log.from_s = FROM_S; }
    if (t >= TOTAL) {
      log.finished = true;
      log.end_epoch_ms = Math.round(t0Epoch + (now - t0Perf));
      $("seg").textContent = "Fertig – danke!";
      $("phase").textContent = "";
      $("cue").textContent = "Das Protokoll wurde heruntergeladen.";
      $("count").textContent = "";
      $("next").textContent = "";
      $("bar").style.width = "100%";
      draw(0.75, true);
      download();
      $("again").hidden = false;
      return;
    }
    const k = phaseAt(t), p = plan[k];
    const progress = Math.min(1, (t - p.start) / p.seconds);
    if (k !== current) {
      current = k;
      const epoch = Math.round(t0Epoch + (now - t0Perf));
      log.phases.push({ segment: p.seg.id, kind: p.kind, planned_s: p.start, seconds: p.seconds, epoch_ms: epoch });
      $("seg").textContent = p.seg.title;
      $("phase").textContent = PHASE_TEXT[p.kind];
      $("cue").textContent = p.seg.cue;
      requestAnimationFrame(fit);                // the text block may have changed height
      if (p.kind === "in" || p.kind === "out") ring(p.kind, 0.8);
      else if (p.kind === "hold") ring("out", 0.3);
      else ring("in", 0.4);
    }
    const segEnd = plan.filter((q) => q.seg === p.seg).reduce((m, q) => Math.max(m, q.start + q.seconds), 0);
    $("count").textContent = p.kind === "free" || p.kind === "hold"
      ? `noch ${Math.ceil((p.kind === "hold" ? p.start + p.seconds : segEnd) - t)} s`
      : String(Math.max(1, Math.ceil(p.seconds - (t - p.start))));
    $("next").textContent = `Abschnitt noch ${Math.ceil(segEnd - t)} s · danach: ${nextSegmentTitle(k)}`;
    $("elapsed").textContent = `${fmt(t)} / ${fmt(TOTAL)}`;
    $("bar").style.width = `${(100 * t) / TOTAL}%`;
    draw(circleScale(p, progress), p.kind === "free");
    requestAnimationFrame(frame);
  }

  function begin() {
    $("start").hidden = true;
    if (audio) audio.resume();
    t0Perf = performance.now();
    t0Epoch = Date.now();
    requestAnimationFrame(frame);
  }

  document.addEventListener("DOMContentLoaded", () => {
    draw = buildCircle($("shape"));
    draw(EMPTY, true);
    $("seg").textContent = "Atem-Testparcours";
    $("phase").textContent = "";
    $("cue").textContent = `${COURSE.length} Abschnitte, ${fmt(TOTAL)} Minuten. Gurt anlegen, Ton an.`;
    initSound().catch(() => {});
    $("start").addEventListener("click", begin);
    $("again").addEventListener("click", download);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && t0Perf !== null && !log.finished) { log.aborted_at_s = (performance.now() - t0Perf) / 1000 - LEAD_IN_S; download(); location.reload(); } });
    const stage = $("stage");
    fit = () => {
      const s = Math.min(window.innerWidth / stage.offsetWidth, window.innerHeight / stage.offsetHeight);
      stage.style.transform = `translate(-50%, -50%) scale(${s})`;
      document.documentElement.style.setProperty("--s", s);
    };
    window.addEventListener("resize", fit);
    fit();
  });
})();
