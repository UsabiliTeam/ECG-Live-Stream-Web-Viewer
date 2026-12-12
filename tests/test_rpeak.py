"""R-peak detection against synthetic ECG with known beat times (the simulator), including the failure modes seen in real data."""
import math
import random
import unittest

from ecglive import config
from ecglive.rpeak import RPeakDetector
from ecglive.straps import SimStrap

FS = config.ECG_FS


class _Sink:
    def strap_changed(self, s): pass


def sim_signal(seconds, bpm=64.0, seed=1):
    sim = SimStrap("1", _Sink(), bpm=bpm, seed=seed)
    x = sim.samples(0, round(seconds * FS))
    return x, sim.beats


def detect(x, frame=73, start=0):
    det, out = RPeakDetector(FS), []
    for k in range(0, len(x), frame):
        out += det.push(start + k, x[k:k + frame], reset=(k == 0))
    return out


def match(found, truth_s, lo_s, hi_s, tol_s=0.02):
    """-> (missed, extra, max error s) for beats inside [lo_s, hi_s]."""
    truth = [t for t in truth_s if lo_s <= t <= hi_s]
    got = [i / FS for i in found if lo_s <= i / FS <= hi_s]
    errs, used = [], set()
    for t in truth:
        best = min(range(len(got)), key=lambda k: abs(got[k] - t), default=None)
        if best is not None and abs(got[best] - t) <= tol_s and best not in used:
            used.add(best)
            errs.append(abs(got[best] - t))
    return len(truth) - len(errs), len(got) - len(used), max(errs, default=0.0)


class RPeakTest(unittest.TestCase):
    def test_clean_signal_every_beat_precisely(self):
        x, beats = sim_signal(60)
        missed, extra, err = match(detect(x), beats, config.RPEAK_LEARN_S + 0.5, 59)
        self.assertEqual((missed, extra), (0, 0))
        self.assertLess(err, 0.5 / FS + 0.002)            # sub-sample: parabolic interpolation

    def test_learning_phase_has_no_detections(self):
        x, _ = sim_signal(10)
        self.assertTrue(all(i / FS >= config.RPEAK_LEARN_S for i in detect(x)))

    def test_inverted_polarity(self):
        x, beats = sim_signal(40)
        missed, extra, err = match(detect([-v for v in x]), beats, 3, 39)
        self.assertEqual((missed, extra), (0, 0))
        self.assertLess(err, 0.01)

    def test_fast_and_slow_rates(self):
        for bpm in (45, 120, 180):
            x, beats = sim_signal(40, bpm=bpm)
            self.assertEqual(match(detect(x), beats, 3, 39)[:2], (0, 0), bpm)

    def test_noise(self):
        x, beats = sim_signal(60)
        rng = random.Random(4)
        noisy = [v + rng.gauss(0, 40) + 60 * math.sin(2 * math.pi * 50 * k / FS) for k, v in enumerate(x)]   # + mains hum
        self.assertEqual(match(detect(noisy), beats, 3, 59)[:2], (0, 0))

    def test_regression_amplitude_drop(self):
        """Real recording: a strap's signal fell to ~40 % for seconds; squared energy then missed beats."""
        x, beats = sim_signal(60)
        dropped = [v * (0.4 if 20 * FS <= k < 40 * FS else 1.0) for k, v in enumerate(x)]
        self.assertEqual(match(detect(dropped), beats, 3, 59)[:2], (0, 0))

    def test_regression_tall_t_wave_not_counted(self):
        """Real recording: with a small QRS the T wave ~250 ms later was detected as a second beat."""
        x, beats = sim_signal(60)
        t_extra = []
        for k in range(len(x)):
            t = k / FS
            v = 0.0
            for tb in beats:
                if abs(t - tb - 0.25) < 0.3:
                    v += 300 * math.exp(-((t - tb - 0.25) ** 2) / (2 * 0.02 ** 2))    # a sharp T wave ...
            t_extra.append(x[k] * 0.5 + v)                                            # ... and half the QRS
        self.assertEqual(match(detect(t_extra), beats, 3, 59)[:2], (0, 0))

    def test_artefacts_do_not_blind(self):
        """Movement artefacts as in the real recording (up to 12 mV): normal beats are found again right after them."""
        x, beats = sim_signal(60)
        rng = random.Random(7)
        noise = [v + (rng.gauss(0, 12000) if 20 * FS <= k < 21 * FS else 0) for k, v in enumerate(x)]
        self.assertEqual(match(detect(noise), beats, 21.5, 59)[:2], (0, 0))
        pop = [v + 12000 * (math.exp(-((k / FS - 20.5) ** 2) / 2e-4) - math.exp(-((k / FS - 20.52) ** 2) / 2e-4)) for k, v in enumerate(x)]
        self.assertEqual(match(detect(pop), beats, 21, 59)[:2], (0, 0))

    def test_regression_recovers_after_long_bad_contact(self):
        # Real case (loose strap on a very slim person): QRS lost for a while, only small noise. The lost-signal decay halved the hump
        # level below the noise floor; the integrator then never fell below the threshold, so detection never re-armed and stayed
        # silent for good, although the ECG was clean again.
        x, beats = sim_signal(90)
        rnd = random.Random(3)
        for k in range(round(20 * FS), round(50 * FS)):          # 30 s of bad contact: no ECG, 30 µV noise
            x[k] = rnd.gauss(0, 30)
        missed, extra, _ = match(detect(x), beats, 55, 89)
        self.assertEqual((missed, extra), (0, 0))

    def test_gap_restarts_with_learning(self):
        x, _ = sim_signal(30)
        det = RPeakDetector(FS)
        first = det.push(0, x[:15 * FS], reset=True)
        after = det.push(20 * FS, x[15 * FS:], reset=False)            # 5 s jump in the index = gap
        self.assertTrue(first)
        self.assertTrue(all(i >= 20 * FS + config.RPEAK_LEARN_S * FS for i in after))
        self.assertTrue(after)

    def test_flat_signal_finds_nothing(self):
        self.assertEqual(detect([0] * (20 * FS)), [])


if __name__ == "__main__":
    unittest.main()
