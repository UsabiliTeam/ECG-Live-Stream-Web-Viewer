"""The hub: owns the straps, numbers their ECG and ACC samples, finds R peaks and breaths, and fans every change out to the connected browsers.

Interface (all on the asyncio loop)
    hub = Hub(names, settings, strap_factory=Strap, scan_fn=straps.scan)
    hub.start()                          start the background work: the bpm watch, and the auto-connect scans if the setting is on
    hub.subscribe(fn) -> unsubscribe()   fn(text) gets every message as a JSON string. A new subscriber first gets the current state:
                                         config, straps, known, scan, then per strap the last config.HISTORY_ECG_S of ECG,
                                         config.HISTORY_BEATS_S of beats, config.HISTORY_ACC_S of ACC and config.HISTORY_RESP_S
                                         of breathing, so a freshly opened view is full at once
    await hub.scan()                     scan for nearby straps; result goes out as a 'scan' message (and is returned)
    hub.connect(address, name)           add a strap and start connecting (idempotent per address); remembers real straps;
                                         Problem too_many_straps when config.MAX_STRAPS real straps are connected (or, with
                                         simulated straps, every colour is taken)
    await hub.disconnect(address)        stop and remove a strap; KeyError if unknown
    hub.set_alias(strap_id, alias)       name a strap (connected or remembered); KeyError if unknown, problems.Problem
    hub.set_color(strap_id, index)       colour of a connected strap (0..config.COLORS_N-1); a strap that had it gets the old one
                                         (swap), so connected straps never share a colour; KeyError / Problem
    hub.set_rmssd_window(seconds)        change the setting; recomputes the RMSSD of the stored beats and sends them again
                                         (beats message with replace=true); Problem
    hub.set_auto_connect(on)             change the setting (bool); on: scan in the background (config.SCAN_S, then a pause of
                                         config.AUTO_SCAN_PAUSE_S) and connect every Polar H10 found that is not connected yet,
                                         up to config.MAX_STRAPS.
                                         A strap disconnected by hand is left alone until it is connected by hand or the setting is
                                         switched on again. Problem
    hub.subscribe_bpm(fn) -> unsubscribe()   heart rate feed: fn(names, text), names = the lower-case strap ID and alias (to match
                                         an address against), text = {"id": alias or strap ID, "bpm": int | null} as JSON.
                                         One message per accepted beat (the bpm of hrv.Beat, rounded); bpm null once when the strap
                                         stops streaming, is disconnected, or has no accepted beat for config.BPM_STALE_S.
                                         A new subscriber first gets one message per connected strap (its last bpm, or null)
    hub.forget(strap_id)                 drop a remembered strap; KeyError if unknown
    hub.add_sim(n)                       add n simulated straps
    await hub.close()                    stop the background work and every strap

Messages (JSON objects, field 'type'):
    config  {rmssd_window_s, auto_connect, rmssd_window_min_s, rmssd_window_max_s, auto_scan_s}   settings (settings.py), the
                                         range of the window, and how often auto-connect scans (s); on subscribe and on change
    straps  {straps: [info ...]}        info = strap.info() + alias (str|null) + label (alias, else the device name)
                                         + color (palette index, unique among connected straps); on every change
    known   {known: [{id, alias, address, name, connected}]}    remembered real straps
    ecg     {id, i0, reset, fs, t, s: [microvolt ...]}         i0 = index of s[0] in this strap's continuous sample count;
                                         t = server time (s, epoch) when the frame arrived: lets a page put all straps on one time axis
    acc     {id, i0, reset, fs, t, s: [[x, y, z] milli-g ...]}  acceleration, numbered and timed like ecg (own count)
    resp    {id, i0, reset, fs, t, s: [mg | null ...], breaths: [index ...], state, rate}   breathing from the ACC (resp.py):
                                         s = breathing signal at fs (= ACC_FS / RESP_DECIMATE), null where it is not assessed;
                                         breaths = sample indices (same count as s) of breaths found now, possibly before i0;
                                         state motion | learning | none | rate, rate = breaths/min or null. t as in ecg (time of s[-1])
    beats   {id, beats: [{i, rr, ok, rmssd, bpm} ...], replace} R peaks (fractional sample index, same count as ecg); see hrv.Beat.
                                         replace=true: this is the strap's whole beat history (after a setting change), not new beats
    scan    {busy, scanned, seconds, found: [{name, address, rssi, alias}], error: null | {code, params}}
                                         scanned: a scan has finished at least once; seconds: length of one scan (progress bar)
    error   {id, code, params}           a strap problem worth showing (text: web/i18n.json problem.<code>); also a strap that
                                         auto-connect could not add because the hub is full (once, until a strap leaves)

Sample numbering (SampleTrack, one for ECG and one for ACC per strap): the H10 stamps each frame with the sensor time of its last sample. Consecutive frames continue the count.
A gap up to config.MAX_GAP_S advances the count by the missing samples (the display shows a blank stretch of the true length); a
longer gap, a clock jump backwards or the first frame sets reset=true (the display starts a fresh trace). R-peak detection and the
RR series restart at every gap or reset, so no RR ever spans missing data.

Test: .venv/bin/python -m unittest tests.test_hub
"""
import asyncio
import json
import logging
import time
from collections import deque

from . import config, straps
from .hrv import BeatSeries, rmssd_series
from .names import valid_color
from .problems import Problem
from .resp import RespDetector
from .rpeak import RPeakDetector

log = logging.getLogger("ecglive.hub")


class SampleTrack:
    """Continuous sample index for one stream of one strap from the sensor timestamps. Pure logic."""

    def __init__(self, fs=config.ECG_FS):
        self.fs = fs
        self.next_i = None          # index the next frame's first sample should get
        self.last_ns = None

    def push(self, last_ns, n):
        """-> (i0, reset) for a frame of n samples whose last sample has sensor time last_ns."""
        if n <= 0:
            raise ValueError("empty ECG frame")
        if self.last_ns is None:
            i0, reset = 0, True
        else:
            dt_s = (last_ns - self.last_ns) / 1e9           # sensor time from the previous frame's last sample to this one's
            missing_s = dt_s - n / self.fs                  # time not covered by this frame's samples
            if missing_s < -config.CLOCK_TOL_S or missing_s > config.MAX_GAP_S:
                i0, reset = 0, True
            elif missing_s > config.CLOCK_TOL_S:
                i0, reset = self.next_i + round(missing_s * self.fs), False
            else:
                i0, reset = self.next_i, False
        self.next_i, self.last_ns = i0 + n, last_ns
        return i0, reset


class _Stream:
    """Per-strap processing state and the history replayed to new subscribers."""

    def __init__(self, rmssd_window_s, fs=config.ECG_FS):
        self.fs = fs
        self.track = SampleTrack(fs)
        self.detector = RPeakDetector(fs)
        self.series = BeatSeries(fs, rmssd_window_s)
        self.frames = deque()       # ecg message dicts of the last HISTORY_ECG_S
        self.acc_track = SampleTrack(config.ACC_FS)
        self.acc_frames = deque()   # acc message dicts of the last HISTORY_ACC_S
        self.resp = RespDetector(config.ACC_FS)
        self.resp_frames = deque()  # resp message dicts of the last HISTORY_RESP_S
        self.resp_reset = True      # the next resp message starts a fresh trace
        self.beats = deque()        # beat dicts of the last HISTORY_BEATS_S

    def ecg(self, last_ns, samples, t):
        """-> (ecg message dict, [beat dicts]); t = arrival time (server clock)"""
        expected = self.track.next_i
        i0, reset = self.track.push(last_ns, len(samples))
        if reset or i0 != expected:
            self.series.restart()
        if reset:
            self.frames.clear()
            self.beats.clear()
        msg = {"i0": i0, "reset": reset, "fs": self.fs, "t": round(t, 3), "s": samples}
        self.frames.append(msg)
        new = [self.series.add(r)._asdict() for r in self.detector.push(i0, samples, reset)]
        self.beats.extend(new)
        end = i0 + len(samples)
        while self.frames and (end - self.frames[0]["i0"]) / self.fs > config.HISTORY_ECG_S:
            self.frames.popleft()
        while self.beats and (end - self.beats[0]["i"]) / self.fs > config.HISTORY_BEATS_S:
            self.beats.popleft()
        return msg, new

    def acc(self, last_ns, xyz, t):
        """-> (acc message dict, resp message dict or None: no new breathing sample); t = arrival time (server clock)"""
        i0, reset = self.acc_track.push(last_ns, len(xyz))
        if reset:
            self.acc_frames.clear()
            self.resp_frames.clear()
            self.resp_reset = True
        msg = {"i0": i0, "reset": reset, "fs": config.ACC_FS, "t": round(t, 3), "s": [list(v) for v in xyz]}
        self.acc_frames.append(msg)
        end = i0 + len(xyz)
        while (end - self.acc_frames[0]["i0"]) / config.ACC_FS > config.HISTORY_ACC_S:
            self.acc_frames.popleft()
        return msg, self._resp(i0, xyz, reset, t)

    def _resp(self, i0, xyz, reset, t):
        f = self.resp.push(i0, xyz, reset)
        if not f.s and not f.breaths:
            return None
        fs = self.resp.fs
        end = f.i0 + len(f.s)                          # breathing sample end; its last ACC sample is end * DECIMATE - 1
        t_last = t - (i0 + len(xyz) - end * config.RESP_DECIMATE) / config.ACC_FS
        msg = {"i0": f.i0, "reset": self.resp_reset, "fs": fs, "t": round(t_last, 3), "s": f.s, "breaths": f.breaths,
               "state": f.state, "rate": None if f.rate is None else round(f.rate, 2)}
        self.resp_reset = False
        self.resp_frames.append(msg)
        while (end - self.resp_frames[0]["i0"]) / fs > config.HISTORY_RESP_S:
            self.resp_frames.popleft()
        return msg

    def set_rmssd_window(self, seconds):
        self.series.rmssd_window_s = seconds
        for b, r in zip(self.beats, rmssd_series(self.beats, self.fs, seconds)):
            b["rmssd"] = r


class Hub:
    def __init__(self, names, settings, strap_factory=straps.Strap, scan_fn=straps.scan, sim_factory=straps.SimStrap):
        self.names, self.settings = names, settings
        self._strap_factory, self._scan_fn, self._sim_factory = strap_factory, scan_fn, sim_factory
        self.straps = {}            # address -> strap, in connect order
        self._streams = {}          # address -> _Stream
        self._subs = []
        self._scan_state = {"busy": False, "scanned": False, "seconds": config.SCAN_S, "found": [], "error": None}
        self._sim_count = 0
        self._bpm_subs = []
        self._bpm = {}              # address -> (monotonic time, bpm) of the last accepted beat, while the strap's bpm counts as live
        self._auto_task = None
        self._watch_task = None
        self._auto_skip = set()     # addresses disconnected by hand: auto-connect leaves them alone
        self._auto_full_told = False   # auto-connect has said that the hub is full (reset when a strap leaves)

    def start(self):
        if self._watch_task is None:
            self._watch_task = asyncio.get_running_loop().create_task(self._watch_bpm(), name="bpm-watch")
        self._apply_auto()

    # ---- subscribers ----
    def subscribe(self, fn):
        self._subs.append(fn)
        fn(self._config_msg())
        fn(self._msg("straps", straps=self.strap_list()))
        fn(self._msg("known", known=self.known_list()))
        fn(self._msg("scan", **self._scan_state))
        for address, st in self._streams.items():
            sid = self.straps[address].id
            for k, f in enumerate(st.frames):
                fn(self._msg("ecg", id=sid, **{**f, "reset": f["reset"] or k == 0}))
            if st.beats:
                fn(self._msg("beats", id=sid, beats=list(st.beats), replace=True))
            for k, f in enumerate(st.acc_frames):
                fn(self._msg("acc", id=sid, **{**f, "reset": f["reset"] or k == 0}))
            for k, f in enumerate(st.resp_frames):
                fn(self._msg("resp", id=sid, **{**f, "reset": f["reset"] or k == 0}))

        def unsubscribe():
            if fn in self._subs:
                self._subs.remove(fn)
        return unsubscribe

    def subscribe_bpm(self, fn):
        self._bpm_subs.append(fn)
        for address, strap in self.straps.items():
            live = self._bpm.get(address)
            names, text = self._bpm_msg(strap, live[1] if live else None)
            fn(names, text)

        def unsubscribe():
            if fn in self._bpm_subs:
                self._bpm_subs.remove(fn)
        return unsubscribe

    def _bpm_msg(self, strap, bpm):
        alias = self.names.alias(strap.id)
        names = {strap.id.lower()} | ({alias.lower()} if alias else set())
        return names, json.dumps({"id": alias or strap.id, "bpm": bpm}, separators=(",", ":"))

    def _send_bpm(self, strap, bpm):
        names, text = self._bpm_msg(strap, bpm)
        for fn in list(self._bpm_subs):
            try:
                fn(names, text)
            except Exception:                                  # one broken client must not stop the others
                log.exception("bpm subscriber")

    def _bpm_gone(self, strap):
        """The strap's heart rate is no longer current: say so once."""
        if self._bpm.pop(strap.address, None) is not None:
            self._send_bpm(strap, None)

    def check_bpm(self, now):
        """bpm null for every strap without an accepted beat for config.BPM_STALE_S (now = time.monotonic())."""
        for address, (t, _bpm) in list(self._bpm.items()):
            if now - t > config.BPM_STALE_S:
                self._bpm_gone(self.straps[address])

    async def _watch_bpm(self):
        while True:
            await asyncio.sleep(config.BPM_CHECK_S)
            self.check_bpm(time.monotonic())

    def _broadcast(self, text):
        for fn in list(self._subs):
            try:
                fn(text)
            except Exception:                                  # one broken client must not stop the others
                log.exception("subscriber")

    def _config_msg(self):
        return self._msg("config", **self.settings.as_dict(), rmssd_window_min_s=config.RMSSD_WINDOW_MIN_S,
                         rmssd_window_max_s=config.RMSSD_WINDOW_MAX_S, auto_scan_s=config.SCAN_S + config.AUTO_SCAN_PAUSE_S)

    @staticmethod
    def _msg(typ, **data):
        return json.dumps({"type": typ, **data}, separators=(",", ":"))

    def strap_list(self):
        out = []
        for s in self.straps.values():
            alias = self.names.alias(s.id)
            out.append({**s.info(), "alias": alias, "label": alias or s.name, "color": self.names.color(s.id)})
        return out

    def known_list(self):
        connected = {s.id for s in self.straps.values()}
        return [{**k, "connected": k["id"] in connected} for k in self.names.known()]

    def _straps_changed(self):
        self._broadcast(self._msg("straps", straps=self.strap_list()))

    def _known_changed(self):
        self._broadcast(self._msg("known", known=self.known_list()))

    # ---- commands ----
    async def scan(self):
        if self._scan_state["busy"]:
            return self._scan_state
        self._set_scan(busy=True, error=None)
        try:
            found = await self._scan_fn()
            self._set_scan(busy=False, scanned=True, found=self._annotate([f for f in found if f["address"] not in self.straps]))
        except asyncio.CancelledError:                         # auto-connect switched off or shutdown during its scan
            self._set_scan(busy=False)
            raise
        except Exception as e:
            log.warning("scan failed: %r", e)
            self._set_scan(busy=False, scanned=True, found=[], error=straps.describe_scan_error(e).as_dict())
        return self._scan_state

    def _annotate(self, found):
        return [{**f, "alias": self.names.alias(straps.short_id(f["name"], f["address"]))} for f in found]

    def _set_scan(self, **kw):
        self._scan_state = {**self._scan_state, **kw}
        self._broadcast(self._msg("scan", **self._scan_state))

    def connect(self, address, name):
        if not isinstance(address, str) or not address or len(address) > 64:
            raise ValueError("invalid address")
        if not isinstance(name, str) or len(name) > 64:
            raise ValueError("invalid name")
        self._auto_skip.discard(address)
        if address in self.straps:
            return self.straps[address]
        strap = self._strap_factory(address, name, self)
        self._add(strap)                                       # first: a strap refused (hub full) is not remembered
        if not strap.simulated:
            self.names.remember(strap.id, address, name)
        self._set_scan(found=[f for f in self._scan_state["found"] if f["address"] != address])
        self._known_changed()
        return strap

    def add_sim(self, n):
        for _ in range(n):
            self._add(self._sim_factory(str(self._sim_count + 1), self, bpm=config.SIM_BPM + config.SIM_BPM_STEP * self._sim_count))
            self._sim_count += 1

    def _add(self, strap):
        if not strap.simulated and sum(not s.simulated for s in self.straps.values()) >= config.MAX_STRAPS:
            raise Problem("too_many_straps", max=config.MAX_STRAPS)
        used = {self.names.color(s.id) for s in self.straps.values()}
        if len(used) >= config.COLORS_N:
            raise Problem("too_many_straps", max=config.COLORS_N)
        mine = self.names.color(strap.id)
        if mine is None or mine in used:
            self.names.set_color(strap.id, min(set(range(config.COLORS_N)) - used))
        self.straps[strap.address] = strap
        self._streams[strap.address] = _Stream(self.settings.rmssd_window_s)
        strap.start()
        self._straps_changed()

    async def disconnect(self, address):
        strap = self.straps[address]
        self._auto_skip.add(address)
        self._bpm_gone(strap)
        await strap.stop()
        del self.straps[address]
        del self._streams[address]
        self._auto_full_told = False
        self._straps_changed()
        self._known_changed()

    def set_alias(self, strap_id, alias):
        ids = {s.id for s in self.straps.values()} | {k["id"] for k in self.names.known()}
        if strap_id not in ids:
            raise KeyError(strap_id)
        if alias and alias.strip().lower() in {i.lower() for i in ids - {strap_id}}:
            raise Problem("alias_is_id", alias=alias.strip())
        self.names.set_alias(strap_id, alias)
        self._straps_changed()
        self._known_changed()
        self._set_scan(found=self._annotate(self._scan_state["found"]))

    def set_color(self, strap_id, index):
        by_id = {s.id: s for s in self.straps.values()}
        if strap_id not in by_id:
            raise KeyError(strap_id)
        if not valid_color(index):
            raise Problem("color_range", max=config.COLORS_N - 1)
        old = self.names.color(strap_id)
        for other in by_id:
            if other != strap_id and self.names.color(other) == index:
                self.names.set_color(other, old)              # swap: never two connected straps with one colour
        self.names.set_color(strap_id, index)
        self._straps_changed()

    def set_rmssd_window(self, seconds):
        self.settings.set_rmssd_window(seconds)
        self._broadcast(self._config_msg())
        for address, st in self._streams.items():
            st.set_rmssd_window(self.settings.rmssd_window_s)
            self._broadcast(self._msg("beats", id=self.straps[address].id, beats=list(st.beats), replace=True))

    def set_auto_connect(self, on):
        self.settings.set_auto_connect(on)
        if on:
            self._auto_skip.clear()
            self._auto_full_told = False
        self._broadcast(self._config_msg())
        self._apply_auto()

    def _apply_auto(self):
        running = self._auto_task is not None and not self._auto_task.done()
        if self.settings.auto_connect and not running:
            self._auto_task = asyncio.get_running_loop().create_task(self._auto_run(), name="auto-connect")
        elif not self.settings.auto_connect and running:
            self._auto_task.cancel()
            self._auto_task = None

    async def _auto_run(self):
        while True:
            try:
                await self.auto_round()
            except Exception:                                  # the background loop must keep running, and say why it stumbled
                log.exception("auto-connect")
            await asyncio.sleep(config.AUTO_SCAN_PAUSE_S)

    async def auto_round(self):
        """One auto-connect step: scan, then connect every strap found that is neither connected nor disconnected by hand."""
        res = await self.scan()
        if res["busy"] or res["error"]:                        # a scan started by hand is running / Bluetooth problem (shown)
            return
        for f in res["found"]:
            if f["address"] in self._auto_skip or f["address"] in self.straps:
                continue
            try:
                self.connect(f["address"], f["name"])
            except Problem as e:                               # hub full: the rest of the list cannot be added either
                if not self._auto_full_told:                   # said once, not for every strap in the lecture hall
                    self._auto_full_told = True
                    self._broadcast(self._msg("error", id=straps.short_id(f["name"], f["address"]), **e.as_dict()))
                    log.warning("auto-connect %s: %s", f["name"], e)
                return

    def forget(self, strap_id):
        self.names.forget(strap_id)
        self._known_changed()

    async def close(self):
        for task in (self._auto_task, self._watch_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._auto_task = self._watch_task = None
        for address in list(self.straps):
            await self.disconnect(address)

    # ---- strap sink ----
    def strap_changed(self, strap):
        if strap.address in self.straps:
            if strap.state != "streaming":
                self._bpm_gone(strap)
            self._straps_changed()

    def strap_ecg(self, strap, last_ns, samples):
        st = self._streams.get(strap.address)
        if st is None:
            return                                             # removed meanwhile
        msg, beats = st.ecg(last_ns, samples, time.time())
        self._broadcast(self._msg("ecg", id=strap.id, **msg))
        if beats:
            self._broadcast(self._msg("beats", id=strap.id, beats=beats, replace=False))
        for b in beats:
            if b["ok"] and b["bpm"] is not None:
                bpm = round(b["bpm"])
                self._bpm[strap.address] = (time.monotonic(), bpm)
                self._send_bpm(strap, bpm)

    def strap_acc(self, strap, last_ns, xyz):
        st = self._streams.get(strap.address)
        if st is None:
            return                                             # removed meanwhile
        acc, resp = st.acc(last_ns, xyz, time.time())
        self._broadcast(self._msg("acc", id=strap.id, **acc))
        if resp is not None:
            self._broadcast(self._msg("resp", id=strap.id, **resp))

    def strap_error(self, strap, problem):
        self._broadcast(self._msg("error", id=strap.id, **problem.as_dict()))
