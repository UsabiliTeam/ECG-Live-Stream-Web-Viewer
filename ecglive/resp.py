"""Breathing from the chest strap's acceleration, with an honest verdict whether it can be read at all. Pure logic, no I/O.

Interface
    det = RespDetector(acc_fs)
    det.push(i0, xyz, reset) -> RespFrame(i0, s, breaths, state, rate)
        i0, reset as in the hub's acc message (continuous ACC sample index; a jump in i0 = gap: restart too); xyz = [(x, y, z) mg].
        The output runs at acc_fs / config.RESP_DECIMATE ("respiration samples"; sample k averages ACC samples 5k .. 5k+4):
        i0       index of s[0] (respiration samples)
        s        breathing signal (mg along the breathing direction), None where it is not assessed (movement, learning)
        breaths  respiration-sample index of each breath found in this push (the top of the breath; reported up to
                 config.RESP_STALE_S late)
        state    at the end of the push: 'motion'   movement: no reading possible
                                         'learning' calm (or just started), but not enough breaths yet
                                         'none'     calm and no breathing movement for a while (breath held, or too shallow to see)
                                         'rate'     rate = breaths per minute
        rate     float or None

Method (tuned on a guided breathing course recorded with a Polar H10: paced 6-15 / min sitting and standing, breath hold,
talking, arm movement, walking):
    1. movement: RMS over 1 s of the acceleration above config.RESP_MOTION_HZ (all axes). Above config.RESP_MOTION_MG the reading
       stops and everything below restarts after config.RESP_CALM_S of calm (talking and walking are 3-20x the threshold; the
       heartbeat's chest tremor stays well below it)
    2. average to 10 Hz, band-pass config.RESP_BAND_HZ per axis
    3. breathing direction: principal axis of the band-passed 3-D signal over config.RESP_AXIS_S (its sign kept continuous).
       Which axis carries the breathing, and in which sense, changes with posture, so it is learned, not assumed
    4. breaths: turning points with hysteresis: config.RESP_HYST_FRAC of the signal's range in the last
       config.RESP_HYST_WINDOW_S, at least config.RESP_HYST_MIN_MG (above the noise while the breath is held). One breath = one
       top. A top older than config.RESP_STALE_S is dropped (slow drift, e.g. the chest relaxing while the breath is held)
    5. rate: median interval of the last config.RESP_RATE_BREATHS breaths; 'none' when no breath came for config.RESP_NONE_S
       and config.RESP_NONE_FACTOR x the usual interval

Test: .venv/bin/python -m unittest tests.test_resp
"""
import math
from collections import deque, namedtuple

from . import config

RespFrame = namedtuple("RespFrame", "i0 s breaths state rate")


class _Biquad:
    """RBJ low- or high-pass (Butterworth Q), direct form I; starts settled at its first input (no start-up transient)."""

    def __init__(self, kind, fs, f0):
        w = 2 * math.pi * f0 / fs
        alpha, c = math.sin(w) / math.sqrt(2), math.cos(w)
        b = [(1 - c) / 2, 1 - c, (1 - c) / 2] if kind == "lp" else [(1 + c) / 2, -(1 + c), (1 + c) / 2]
        a0 = 1 + alpha
        self.b = [v / a0 for v in b]
        self.a1, self.a2 = -2 * c / a0, (1 - alpha) / a0
        self.x1 = None

    def step(self, x):
        if self.x1 is None:
            self.x1 = self.x2 = x
            self.y1 = self.y2 = x * sum(self.b) / (1 + self.a1 + self.a2)       # steady-state output for a constant input
        y = self.b[0] * x + self.b[1] * self.x1 + self.b[2] * self.x2 - self.a1 * self.y1 - self.a2 * self.y2
        self.x2, self.x1, self.y2, self.y1 = self.x1, x, self.y1, y
        return y


def _principal(cov, prev):
    """Unit principal axis of a 3x3 covariance (power iteration), sign continuous with prev; prev itself if there is no variance.
    Starts from prev, or from the column of the axis with the most variance when prev is (nearly) orthogonal to the answer: that
    column is never orthogonal to the principal axis, so a breathing movement exactly along one sensor axis is found too."""
    j = max(range(3), key=lambda i: cov[i][i])
    if cov[j][j] < 1e-12:
        return list(prev) if prev else [1.0, 0.0, 0.0]
    v = list(prev) if prev else [cov[i][j] for i in range(3)]
    for _ in range(20):
        w = [sum(cov[i][k] * v[k] for k in range(3)) for i in range(3)]
        n = math.sqrt(sum(x * x for x in w))
        if n < 1e-9 * cov[j][j]:                                 # start orthogonal to the answer: restart from the column
            w = [cov[i][j] for i in range(3)]
            n = math.sqrt(sum(x * x for x in w))
        v = [x / n for x in w]
    if prev and sum(a * b for a, b in zip(v, prev)) < 0:
        v = [-x for x in v]
    return v


class RespDetector:
    def __init__(self, acc_fs=config.ACC_FS):
        self.acc_fs = acc_fs
        self.dec = config.RESP_DECIMATE
        self.fs = acc_fs / self.dec
        self.next_i = None
        self._restart()

    # ---- state ----
    def _restart(self):
        """New trace (first frame, reset, gap): everything from scratch."""
        self.motion_hp = [_Biquad("hp", self.acc_fs, config.RESP_MOTION_HZ) for _ in range(3)]
        self.motion_e = deque(maxlen=max(1, round(self.acc_fs)))
        self.motion_sum = 0.0
        self.calm_from = None                  # ACC index since which there is no movement (None: movement right now)
        self.moved = False                     # movement seen since the restart (else the wait for calm is just 'learning')
        self.block = []
        self.state, self.rate = "learning", None
        self._restart_breathing()

    def _restart_breathing(self):
        """After movement: filters, breathing direction and breath search from scratch."""
        self.band = [[_Biquad("hp", self.fs, config.RESP_BAND_HZ[0]), _Biquad("lp", self.fs, config.RESP_BAND_HZ[1])] for _ in range(3)]
        self.axis_n = round(config.RESP_AXIS_S * self.fs)
        self.axis_q = deque()
        self.s1 = [0.0] * 3
        self.s2 = [[0.0] * 3 for _ in range(3)]
        self.axis = None
        self.k_axis = 0
        self.start = None                      # respiration index of the first assessed sample
        self.hyst = deque(maxlen=round(config.RESP_HYST_WINDOW_S * self.fs))
        self.turn = None                       # None until the first trough; 'up' looks for a top, 'down' for a trough
        self.top = self.bottom = None          # (value, index)
        self.tops = deque(maxlen=config.RESP_RATE_BREATHS + 1)

    # ---- input ----
    def push(self, i0, xyz, reset):
        if reset or i0 != self.next_i:
            self._restart()
        self.next_i = i0 + len(xyz)
        out_i0, s, breaths = None, [], []
        for k, v in enumerate(xyz):
            i = i0 + k
            self._motion(i, v)
            if i % self.dec == 0:
                self.block = []
            self.block.append(v)
            if i % self.dec == self.dec - 1 and len(self.block) == self.dec:
                n = i // self.dec
                if out_i0 is None:
                    out_i0 = n
                s.append(self._sample(n, [sum(b[a] for b in self.block) / self.dec for a in range(3)], breaths))
        if out_i0 is None:
            out_i0 = (i0 + len(xyz)) // self.dec
        return RespFrame(out_i0, s, breaths, self.state, self.rate)

    def _motion(self, i, v):
        e = 0.0
        for a in range(3):
            y = self.motion_hp[a].step(v[a])
            e += y * y
        if len(self.motion_e) == self.motion_e.maxlen:
            self.motion_sum -= self.motion_e[0]
        self.motion_e.append(e)
        self.motion_sum += e
        moving = math.sqrt(max(0.0, self.motion_sum) / len(self.motion_e)) > config.RESP_MOTION_MG
        if moving:
            self.calm_from, self.moved = None, True
        elif self.calm_from is None:
            self.calm_from = i

    # ---- one respiration sample ----
    def _sample(self, n, m, breaths):
        """-> breathing signal value or None; appends found breaths."""
        calm = self.calm_from is not None and (n * self.dec - self.calm_from) / self.acc_fs >= config.RESP_CALM_S
        if not calm:
            if self.start is not None or self.axis_q:
                self._restart_breathing()
            self.state, self.rate = ("motion" if self.moved else "learning"), None
            return None
        if self.start is None:
            self.start = n
        x = [self.band[a][1].step(self.band[a][0].step(m[a])) for a in range(3)]
        r = self._project(x)
        if (n - self.start) / self.fs < config.RESP_LEARN_S:
            self.state, self.rate = "learning", None
            self.top = self.bottom = (r, n)
            self.hyst.append(r)
            return None
        self.hyst.append(r)
        h = max(config.RESP_HYST_MIN_MG, config.RESP_HYST_FRAC * (max(self.hyst) - min(self.hyst)))
        stale = config.RESP_STALE_S * self.fs
        if self.turn in (None, "up"):
            if r > self.top[0] or n - self.top[1] > stale:
                self.top = (r, n)
            if r < self.top[0] - h:
                if self.turn == "up" and (not self.tops or (self.top[1] - self.tops[-1]) / self.fs >= config.RESP_MIN_BREATH_S):
                    self.tops.append(self.top[1])
                    breaths.append(self.top[1])
                self.turn, self.bottom = "down", (r, n)
        if self.turn in (None, "down"):
            if r < self.bottom[0] or n - self.bottom[1] > stale:
                self.bottom = (r, n)
            if r > self.bottom[0] + h:
                self.turn, self.top = "up", (r, n)
        self._verdict(n)
        return round(r, 2)

    def _project(self, x):
        q = self.axis_q
        q.append(x)
        for i in range(3):
            self.s1[i] += x[i]
            for j in range(3):
                self.s2[i][j] += x[i] * x[j]
        if len(q) > self.axis_n:
            o = q.popleft()
            for i in range(3):
                self.s1[i] -= o[i]
                for j in range(3):
                    self.s2[i][j] -= o[i] * o[j]
        if self.axis is None or self.k_axis % self.dec == 0:      # twice a second is plenty for a direction
            k = len(q)
            cov = [[self.s2[i][j] / k - self.s1[i] * self.s1[j] / (k * k) for j in range(3)] for i in range(3)]
            self.axis = _principal(cov, self.axis)
        self.k_axis += 1
        return sum(a * b for a, b in zip(x, self.axis))

    def _verdict(self, n):
        tops = list(self.tops)
        gaps = sorted(b - a for a, b in zip(tops, tops[1:]))
        usual = gaps[len(gaps) // 2] / self.fs if gaps else None
        last = tops[-1] if tops else self.start + config.RESP_LEARN_S * self.fs
        if (n - last) / self.fs > max(config.RESP_NONE_S, config.RESP_NONE_FACTOR * (usual or 0)):
            self.state, self.rate = "none", None
        elif len(gaps) >= 2:
            self.state, self.rate = "rate", 60.0 / usual
        else:
            self.state, self.rate = "learning", None
