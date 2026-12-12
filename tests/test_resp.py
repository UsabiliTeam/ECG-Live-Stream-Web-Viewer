"""Breathing detector (resp.py) on synthetic chest-strap acceleration that mimics the cases seen in a real guided recording:
paced breathing, posture-dependent breathing direction, movement, breath hold with slow drift, a deep sigh before shallow breaths."""
import math
import random
import unittest

from ecglive import config
from ecglive.resp import RespDetector

FS = config.ACC_FS
FRAME = 36                                  # samples per pushed frame (an H10 ACC frame at 50 Hz is of this order)
GRAVITY = (-980.0, 60.0, 170.0)             # strap upright on the chest


def unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


class Signal:
    """Builds an acceleration trace piece by piece; breathing is a sine along `direction`."""

    def __init__(self, direction=(0.2, 0.5, 1.0), noise=0.4, seed=1):
        self.d = unit(direction)
        self.noise = noise
        self.rng = random.Random(seed)
        self.xyz = []
        self.phase = 0.0

    def _add(self, breath_mg, extra=lambda k: (0.0, 0.0, 0.0)):
        for k, b in enumerate(breath_mg):
            e = extra(k)
            self.xyz.append(tuple(GRAVITY[a] + b * self.d[a] + e[a] + self.rng.gauss(0, self.noise) for a in range(3)))

    def breathe(self, seconds, per_min, mg):
        n = round(seconds * FS)
        out = []
        for _ in range(n):
            self.phase += 2 * math.pi * per_min / 60 / FS
            out.append(mg / 2 * math.sin(self.phase))
        self._add(out)
        return self

    def hold(self, seconds, drift_mg=0.0):
        n = round(seconds * FS)
        last = self._last_breath()
        self._add([last + drift_mg * k / n for k in range(n)])
        return self

    def shake(self, seconds, mg=100.0, hz=2.0):
        n = round(seconds * FS)
        self._add([0.0] * n, lambda k: (mg * math.sin(2 * math.pi * hz * k / FS), mg * math.cos(2 * math.pi * hz * k / FS), 0.0))
        return self

    def _last_breath(self):
        if not self.xyz:
            return 0.0
        return sum((self.xyz[-1][a] - GRAVITY[a]) * self.d[a] for a in range(3))


def run(xyz, start=0, det=None):
    """-> (detector, frames, {second: state}, [breath times in s])"""
    det = det or RespDetector(FS)
    frames, states, breaths = [], {}, []
    for k in range(0, len(xyz), FRAME):
        f = det.push(start + k, xyz[k:k + FRAME], k == 0 and start == 0)
        frames.append(f)
        states[(start + k + FRAME) // FS] = (f.state, f.rate)
        breaths += [b * config.RESP_DECIMATE / FS for b in f.breaths]
    return det, frames, states, breaths


def between(values, a, b):
    return [v for v in values if a <= v < b]


class RespTest(unittest.TestCase):
    def test_paced_rates(self):
        for per_min, direction in ((6, (0.2, 0.5, 1.0)), (12, (1.0, -0.3, 0.2)), (15, (0.0, 1.0, -0.4))):
            with self.subTest(per_min=per_min):
                _, _, states, breaths = run(Signal(direction).breathe(120, per_min, 12).xyz)
                state, rate = states[119]
                self.assertEqual(state, "rate")
                self.assertAlmostEqual(rate, per_min, delta=0.6)
                self.assertAlmostEqual(len(between(breaths, 60, 120)), per_min, delta=1)       # one dot per breath

    def test_starts_learning_not_motion(self):
        _, frames, states, _ = run(Signal().breathe(40, 12, 12).xyz)
        self.assertEqual(frames[0].state, "learning")
        self.assertTrue(all(s == "learning" for s, _ in (states[k] for k in range(10))))
        self.assertTrue(all(v is None for v in frames[0].s))                               # not assessed yet: no signal shown
        self.assertEqual(states[39][0], "rate")

    def test_movement_gives_no_reading_then_recovers(self):
        sig = Signal().breathe(60, 12, 12).shake(15).breathe(60, 12, 12)
        _, frames, states, breaths = run(sig.xyz)
        for sec in range(61, 75 + int(config.RESP_CALM_S)):
            self.assertEqual(states[sec][0], "motion", sec)
            self.assertEqual(states[sec][1], None)
        self.assertEqual(between(breaths, 60, 75), [])                                    # nothing counted during movement
        self.assertEqual(states[134][0], "rate")
        self.assertAlmostEqual(states[134][1], 12, delta=0.6)

    def test_signal_is_null_during_movement(self):
        sig = Signal().breathe(40, 12, 12).shake(10)
        _, frames, _, _ = run(sig.xyz)
        tail = [v for f in frames[-5:] for v in f.s]
        self.assertTrue(tail and all(v is None for v in tail))

    def test_breath_hold_gives_none_and_no_false_breath_from_drift(self):
        # after breathing out the chest slowly relaxes: a slow drift must not count as a breath
        # (58.5 s at 10/min ends breathed out, as in the recorded hold; the chest sinks a little further, and the band-pass lets the
        # held level creep back up)
        sig = Signal(noise=0.4).breathe(58.5, 10, 12).hold(30, drift_mg=-4.0).breathe(60, 10, 12)
        _, _, states, breaths = run(sig.xyz)
        self.assertEqual(between(breaths, 60, 88.5), [])
        self.assertEqual(states[85][0], "none")
        self.assertEqual(states[147][0], "rate")
        self.assertAlmostEqual(states[147][1], 10, delta=0.6)

    def test_shallow_breaths_after_a_deep_sigh(self):
        sig = Signal(noise=0.3).breathe(40, 12, 10).breathe(5, 12, 40).breathe(60, 12, 4)
        _, _, states, breaths = run(sig.xyz)
        self.assertGreaterEqual(len(between(breaths, 65, 105)), 7)                          # 8 shallow breaths there
        self.assertEqual(states[104][0], "rate")
        self.assertAlmostEqual(states[104][1], 12, delta=0.6)

    def test_noise_alone_is_not_breathing(self):
        _, _, states, breaths = run(Signal(noise=0.4).hold(60).xyz)
        self.assertEqual(breaths, [])
        self.assertEqual(states[59][0], "none")

    def test_breathing_exactly_along_one_sensor_axis(self):
        # regression: the axis search started from X and never left it when X carried no movement at all
        for direction in ((0, 0, 1), (0, 1, 0), (1, 0, 0)):
            with self.subTest(direction=direction):
                _, _, states, _ = run(Signal(direction, noise=0.0).breathe(60, 12, 10).xyz)
                self.assertEqual(states[59][0], "rate")
                self.assertAlmostEqual(states[59][1], 12, delta=0.6)

    def test_gap_restarts(self):
        xyz = Signal().breathe(80, 12, 12).xyz
        det, _, states, _ = run(xyz[:60 * FS])
        self.assertEqual(states[59][0], "rate")
        f = det.push(65 * FS, xyz[60 * FS:60 * FS + FRAME], False)                         # 5 s missing
        self.assertEqual(f.state, "learning")
        self.assertEqual(f.rate, None)

    def test_reset_restarts(self):
        xyz = Signal().breathe(80, 12, 12).xyz
        det, _, _, _ = run(xyz[:60 * FS])
        f = det.push(0, xyz[:FRAME], True)
        self.assertEqual(f.state, "learning")

    def test_output_indices_are_decimated_and_continuous(self):
        _, frames, _, _ = run(Signal().breathe(30, 12, 12).xyz)
        i = frames[0].i0
        self.assertEqual(i, 0)
        for f in frames:
            self.assertEqual(f.i0, i)
            i += len(f.s)
        self.assertEqual(i, 30 * FS // config.RESP_DECIMATE)


if __name__ == "__main__":
    unittest.main()
