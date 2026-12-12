"""RR intervals, artefact marking, RMSSD and heart rate from a stream of R peaks. Pure logic, no I/O.

Interface
    s = BeatSeries(fs, rmssd_window_s)
    s.add(r_index) -> Beat          one R peak (fractional sample index, increasing)
    s.restart()                     the trace restarted (gap/reset): the next beat has no RR
    s.rmssd_window_s                may be changed; applies from the next beat
    rmssd_series(beats, fs, window_s) -> [rmssd | None]
                                    RMSSD for a stored run of beats (dicts or Beats with i, rr, ok) with another window: exactly what
                                    BeatSeries would have produced (a beat without rr marks a restart)
    Beat(i, rr, ok, rmssd, bpm)
        i      R-peak sample index
        rr     ms since the previous R peak, None for the first beat after a (re)start
        ok     rr is accepted: within config.RR_MIN_MS..RR_MAX_MS, and within config.RR_ARTEFACT_FRAC of the median of the
               recent accepted RRs or within config.RR_SUCCESSIVE_FRAC of the directly preceding accepted RR (a smooth but fast
               change of heart rate, e.g. sitting down after exercise, is physiology). Missed or extra beats would otherwise
               dominate RMSSD.
        rmssd  ms, root mean square of successive differences of accepted, adjacent RRs within the last rmssd_window_s;
               None until config.RMSSD_MIN_DIFFS differences exist
        bpm    60000 / mean of the last config.BPM_BEATS accepted RRs (None before 3 exist)

Test: .venv/bin/python -m unittest tests.test_hrv
"""
import math
from collections import deque, namedtuple

from . import config

Beat = namedtuple("Beat", "i rr ok rmssd bpm")


def _rmssd_of(window):
    """RMSSD of the (i, rr, ok) entries of one window: successive differences of adjacent accepted RRs."""
    diffs = []
    prev = None
    for _i, rr, ok in window:
        if ok and prev is not None:
            diffs.append(rr - prev)
        prev = rr if ok else None
    if len(diffs) < config.RMSSD_MIN_DIFFS:
        return None
    return round(math.sqrt(sum(d * d for d in diffs) / len(diffs)), 1)


def _slide(window, entry, i, fs, window_s):
    if entry is not None:
        window.append(entry)
    while window and (i - window[0][0]) / fs > window_s:
        window.popleft()


def rmssd_series(beats, fs, window_s):
    out, window = [], deque()
    for b in beats:
        i, rr, ok = (b["i"], b["rr"], b["ok"]) if isinstance(b, dict) else (b.i, b.rr, b.ok)
        if rr is None:
            window.clear()                   # first beat after a restart
        _slide(window, None if rr is None else (i, rr, ok), i, fs, window_s)
        out.append(_rmssd_of(window))
    return out


class BeatSeries:
    def __init__(self, fs=config.ECG_FS, rmssd_window_s=config.RMSSD_WINDOW_S):
        self.fs = fs
        self.rmssd_window_s = rmssd_window_s
        self.restart()

    def restart(self):
        self.last_i = None
        self.accepted = deque(maxlen=max(config.RR_MEDIAN_N, config.BPM_BEATS))
        self.rejects = 0
        self.prev_ok_rr = None               # RR of the directly preceding beat, if it was accepted
        self.window = deque()                # (i, rr, ok) of the beats inside the RMSSD window

    def add(self, i):
        rr = None if self.last_i is None else (i - self.last_i) * 1000 / self.fs
        if rr is not None and rr <= 0:
            raise ValueError("R peaks must increase")
        self.last_i = i
        ok = rr is not None and self._accept(rr)
        rr = None if rr is None else round(rr, 1)
        _slide(self.window, None if rr is None else (i, rr, ok), i, self.fs, self.rmssd_window_s)
        return Beat(i, rr, ok, _rmssd_of(self.window), self._bpm())

    def _accept(self, rr):
        prev_ok, self.prev_ok_rr = self.prev_ok_rr, None
        if not config.RR_MIN_MS <= rr <= config.RR_MAX_MS:
            return False
        recent = list(self.accepted)[-config.RR_MEDIAN_N:]
        if len(recent) >= 3:
            med = sorted(recent)[len(recent) // 2]
            smooth = prev_ok is not None and abs(rr - prev_ok) <= config.RR_SUCCESSIVE_FRAC * prev_ok
            if abs(rr - med) > config.RR_ARTEFACT_FRAC * med and not smooth:
                self.rejects += 1
                if self.rejects >= config.RR_MAX_ARTEFACTS:      # sustained new rhythm: re-learn from here
                    self.accepted.clear()
                    self.rejects = 0
                return False
        self.rejects = 0
        self.accepted.append(rr)
        self.prev_ok_rr = rr
        return True

    def _bpm(self):
        last = list(self.accepted)[-config.BPM_BEATS:]
        return round(60000 * len(last) / sum(last), 1) if len(last) >= 3 else None
