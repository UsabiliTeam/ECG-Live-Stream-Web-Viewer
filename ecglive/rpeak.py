"""Online R-peak detection for one ECG stream (130 Hz). Pure logic, no I/O.

Interface
    det = RPeakDetector(fs)
    det.push(i0, samples, reset) -> [r_index, ...]
        i0, reset as in the hub's ecg message (continuous sample index; reset = new trace). A jump in i0 (gap) restarts detection too.
        Returns the R peaks found so far, as fractional sample indices (parabolic interpolation around the maximum), in order.
        A peak is reported once, at most config.RPEAK_SEARCH_AFTER_S after its QRS complex arrived.

Method (Pan-Tompkins family, simplified):
    1. band-pass around config.RPEAK_BAND_HZ (two biquads) -> QRS energy; removes baseline wander and most of the T wave
    2. absolute first difference, moving-window integration over config.RPEAK_MWI_S -> one hump per QRS
    3. a hump that crosses an adaptive threshold (config.RPEAK_THRESHOLD x running hump height) after the refractory time
       is a QRS; the threshold halves while a beat is overdue (missed small beat). After config.RPEAK_LOST_S without any QRS
       the hump height is corrected: if the integrator never fell below the threshold in that time, the level has sunk under the
       signal (e.g. halved through a stretch of bad contact) and detection could never re-arm: it is set to the largest hump of
       that time; otherwise it is halved (level spoilt by an artefact, or a weaker signal); a hump within
       config.RPEAK_TWAVE_S of the last QRS and flatter than config.RPEAK_TWAVE_FRAC of it is a T wave, not a QRS
    4. the R peak is the extreme of the raw signal near the crossing, in the polarity the R waves have in this recording
       (learned in the first config.RPEAK_LEARN_S; chest straps worn upside down give negative R waves)
Each restart begins with a learning phase of config.RPEAK_LEARN_S without detections.

Test: .venv/bin/python -m unittest tests.test_rpeak
"""
import math
from collections import deque

from . import config


class _Biquad:
    """RBJ band-pass (constant 0 dB peak gain), direct form I."""

    def __init__(self, fs, f0, q):
        w0 = 2 * math.pi * f0 / fs
        alpha = math.sin(w0) / (2 * q)
        a0 = 1 + alpha
        self.b0, self.b2 = alpha / a0, -alpha / a0
        self.a1, self.a2 = -2 * math.cos(w0) / a0, (1 - alpha) / a0
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0

    def step(self, x):
        y = self.b0 * x + self.b2 * self.x2 - self.a1 * self.y1 - self.a2 * self.y2
        self.x2, self.x1 = self.x1, x
        self.y2, self.y1 = self.y1, y
        return y


class RPeakDetector:
    def __init__(self, fs=config.ECG_FS):
        self.fs = fs
        self.refractory = round(config.RPEAK_REFRACTORY_S * fs)
        self.before = round(config.RPEAK_SEARCH_BEFORE_S * fs)
        self.after = round(config.RPEAK_SEARCH_AFTER_S * fs)
        self.mwi_n = max(1, round(config.RPEAK_MWI_S * fs))
        self.learn_n = round(config.RPEAK_LEARN_S * fs)
        self.twave_n = round(config.RPEAK_TWAVE_S * fs)
        self.lost_n = round(config.RPEAK_LOST_S * fs)
        self._restart(0)

    def _restart(self, i0):
        self.start = i0                      # index of the first sample since the restart
        self.next_i = i0
        self.bp = [_Biquad(self.fs, config.RPEAK_BAND_HZ, config.RPEAK_BAND_Q), _Biquad(self.fs, config.RPEAK_BAND_HZ, config.RPEAK_BAND_Q)]
        self.prev_bp = 0.0
        self.energy = deque(maxlen=self.mwi_n)
        self.energy_sum = 0.0
        keep = max(self.before + self.after + self.learn_n, self.lost_n) + 4
        self.raw = deque(maxlen=keep)        # (index, raw value)
        self.mwi = deque(maxlen=keep)        # (index, mwi value)
        self.level = None                    # running height of QRS humps
        self.polarity = 1
        self.armed = True                    # mwi has fallen below the threshold since the last QRS
        self.pending = None                  # index where the current hump crossed the threshold
        self.last_r = None                   # index (int) of the last R peak
        self.last_hump = None                # hump height of the last QRS (T-wave check)
        self.rr_avg = None                   # samples
        self.last_event = i0 + self.learn_n  # last detection, or the end of learning; for the lost-signal decay

    def push(self, i0, samples, reset):
        if reset or i0 != self.next_i:
            self._restart(i0)
        out = []
        for k, v in enumerate(samples):
            r = self._step(i0 + k, float(v))
            if r is not None:
                out.append(r)
        self.next_i = i0 + len(samples)
        return out

    # ---- per sample ----
    def _step(self, n, x):
        y = x
        for f in self.bp:
            y = f.step(y)
        e = abs(y - self.prev_bp)                      # linear in amplitude: a strap losing half its signal keeps detecting
        self.prev_bp = y
        if len(self.energy) == self.mwi_n:
            self.energy_sum -= self.energy[0]
        self.energy.append(e)
        self.energy_sum += e
        m = self.energy_sum / len(self.energy)
        self.raw.append((n, x))
        self.mwi.append((n, m))

        if n - self.start < self.learn_n:
            return None
        if self.level is None:
            self._learn()
        if n - self.last_event > self.lost_n:          # nothing found for a while: correct the level (see Method, step 3)
            if self.armed or self.pending is not None:
                self.level *= 0.5
            else:                                      # stuck above the threshold the whole time
                self.level = max(v for i, v in self.mwi if i > n - self.lost_n)
            self.last_event = n
        thr = config.RPEAK_THRESHOLD * self.level
        if self.last_r is not None and self.rr_avg is not None and n - self.last_r > config.RPEAK_OVERDUE * self.rr_avg:
            thr *= 0.5
        if self.pending is None:
            if m < thr:
                self.armed = True
            elif self.armed and (self.last_r is None or n - self.last_r > self.refractory):
                self.pending = n
            return None
        if n < self.pending + self.after:
            return None
        return self._locate(n)

    def _learn(self):
        """End of the learning phase: hump height and R polarity from what was seen (skipping the filters' start-up)."""
        skip = round(config.RPEAK_SETTLE_S * self.fs)
        mw = [v for i, v in self.mwi if i - self.start >= skip]
        raw = [v for i, v in self.raw if i - self.start >= skip]
        self.level = max(mw) if mw else 0.0
        if raw:
            med = sorted(raw)[len(raw) // 2]
            self.polarity = 1 if max(raw) - med >= med - min(raw) else -1
        self.armed = False                   # wait for the current hump (if any) to end

    def _locate(self, n):
        lo = self.pending - self.before
        if self.last_r is not None:
            lo = max(lo, self.last_r + self.refractory)
        window = [(i, v) for i, v in self.raw if lo - 1 <= i <= n]
        hump = max(v for i, v in self.mwi if self.pending <= i <= n)
        pending, self.pending, self.armed = self.pending, None, False
        if (self.last_r is not None and pending - self.last_r < self.twave_n
                and hump < config.RPEAK_TWAVE_FRAC * self.last_hump):
            return None                                 # shortly after a QRS and much flatter: a T wave
        self.last_hump = hump
        self.level = (1 - config.RPEAK_LEVEL_ADAPT) * self.level + config.RPEAK_LEVEL_ADAPT * hump
        core = window[1:-1]
        if not core:
            return None
        k = max(range(1, len(window) - 1), key=lambda j: self.polarity * window[j][1])
        i_peak = window[k][0]
        a, b, c = (self.polarity * window[k + d][1] for d in (-1, 0, 1))
        den = a - 2 * b + c
        frac = 0.5 * (a - c) / den if den < 0 else 0.0
        if self.last_r is not None:
            rr = i_peak - self.last_r
            self.rr_avg = rr if self.rr_avg is None else 0.8 * self.rr_avg + 0.2 * rr
        self.last_r = self.last_event = i_peak
        return i_peak + max(-0.5, min(0.5, frac))
