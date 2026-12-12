"""RR, artefact marking, RMSSD and bpm against hand-computed values."""
import math
import unittest

from ecglive import config
from ecglive.hrv import BeatSeries, rmssd_series

FS = 1000          # 1 sample = 1 ms keeps the numbers readable


def feed(rrs, start=0.0):
    s, i, out = BeatSeries(FS), start, []
    out.append(s.add(i))
    for rr in rrs:
        i += rr
        out.append(s.add(i))
    return s, out


class HrvTest(unittest.TestCase):
    def test_rr_and_first_beat(self):
        _, b = feed([800, 810])
        self.assertEqual([x.rr for x in b], [None, 800, 810])
        self.assertFalse(b[0].ok)
        self.assertTrue(b[1].ok and b[2].ok)

    def test_rmssd_matches_definition(self):
        rrs = [800, 820, 790, 830, 800, 810, 790, 820, 800, 830, 810, 800]
        _, b = feed(rrs)
        d = [y - x for x, y in zip(rrs, rrs[1:])]
        self.assertAlmostEqual(b[-1].rmssd, round(math.sqrt(sum(v * v for v in d) / len(d)), 1))

    def test_rmssd_needs_enough_differences(self):
        _, b = feed([800] * config.RMSSD_MIN_DIFFS)
        self.assertIsNone(b[-1].rmssd)
        _, b = feed([800] * (config.RMSSD_MIN_DIFFS + 1))
        self.assertEqual(b[-1].rmssd, 0.0)

    def test_missed_beat_is_artefact_and_excluded(self):
        rrs = [800, 810, 790, 800, 1600, 800, 810, 790, 800, 810, 800, 790, 800, 810]
        _, b = feed(rrs)
        flagged = [x.rr for x in b if x.rr is not None and not x.ok]
        self.assertEqual(flagged, [1600])
        good = [800, 810, 790, 800]                                    # differences around the artefact are not used
        after = [800, 810, 790, 800, 810, 800, 790, 800, 810]
        d = [y - x for x, y in zip(good, good[1:])] + [y - x for x, y in zip(after, after[1:])]
        self.assertAlmostEqual(b[-1].rmssd, round(math.sqrt(sum(v * v for v in d) / len(d)), 1))

    def test_regression_fast_real_slowdown_is_not_artefact(self):
        """Real recording, sitting down after exercise; both straps measured exactly this: it is physiology, not an artefact."""
        _, b = feed([646, 636, 649, 663, 756, 964, 913, 832, 768, 782, 812])
        self.assertTrue(all(x.ok for x in b[1:]))

    def test_mislocated_peak_pair_still_artefact(self):
        """Real recording: one R peak found 175 ms late gives a long-short pair (724, 369) around 550 ms beats."""
        _, b = feed([553, 542, 552, 553, 538, 724, 369, 556, 550])
        self.assertEqual([x.rr for x in b if x.rr and not x.ok], [724, 369])

    def test_out_of_range_is_artefact(self):
        _, b = feed([250, 800, 2500])
        self.assertEqual([x.ok for x in b[1:]], [False, True, False])

    def test_sustained_new_rhythm_is_learned(self):
        _, b = feed([1000] * 6 + [600] * 12)
        oks = [x.ok for x in b[7:]]
        self.assertFalse(oks[0])
        self.assertTrue(all(oks[config.RR_MAX_ARTEFACTS:]))

    def test_bpm(self):
        _, b = feed([800, 800])
        self.assertIsNone(b[-1].bpm)                                    # fewer than 3 accepted RRs
        _, b = feed([750] * 6)
        self.assertEqual(b[-1].bpm, 80.0)
        _, b = feed([800, 900, 1000, 900, 800, 1000, 1100])
        self.assertEqual(b[-1].bpm, round(60000 * 5 / (1000 + 900 + 800 + 1000 + 1100), 1))   # mean of the last 5

    def test_window_drops_old_beats(self):
        n = int(config.RMSSD_WINDOW_S * 1000 / 500) + 40
        _, b = feed([500, 520] * (n // 2) + [500] * n)
        self.assertEqual(b[-1].rmssd, 0.0)                              # only the constant tail is inside the window

    def test_restart(self):
        s, _ = feed([800, 800])
        s.restart()
        self.assertIsNone(s.add(10_000).rr)

    def test_non_increasing_rejected(self):
        s = BeatSeries(FS)
        s.add(100)
        with self.assertRaises(ValueError):
            s.add(100)


class RmssdSeriesTest(unittest.TestCase):
    def test_equals_online_computation_for_any_window(self):
        import random
        rng = random.Random(3)
        rrs = [800 + rng.gauss(0, 40) for _ in range(300)]
        rrs[50] = 1600                                                   # an artefact
        for window in (10, 30, 120):
            s = BeatSeries(FS, window)
            beats, i = [s.add(0)], 0
            for k, rr in enumerate(rrs):
                if k == 150:
                    s.restart()                                          # a gap
                    i += 5000
                i += rr
                beats.append(s.add(i))
            self.assertEqual(rmssd_series(beats, FS, window), [b.rmssd for b in beats], window)
            self.assertEqual(rmssd_series([b._asdict() for b in beats], FS, window), [b.rmssd for b in beats])

    def test_window_change_applies_from_next_beat(self):
        s, _ = feed([800, 900] * 30)
        s.rmssd_window_s = 5
        b = s.add(s.last_i + 800)
        self.assertEqual(b.rmssd, None)                                  # 5 s hold fewer than RMSSD_MIN_DIFFS differences


if __name__ == "__main__":
    unittest.main()
