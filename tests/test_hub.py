"""Sample numbering, gaps, and the hub's messages and commands."""
import json
import tempfile
import unittest
from pathlib import Path

from ecglive import config
from ecglive.hub import SampleTrack, Hub
from ecglive.names import Names
from ecglive.settings import Settings

FS = config.ECG_FS
NS = 1e9 / FS          # sensor ns per sample


class SampleTrackTest(unittest.TestCase):
    def setUp(self):
        self.t = SampleTrack(FS)
        self.last = 5_000_000_000

    def frame(self, n=73, skip_samples=0):
        self.last += round((n + skip_samples) * NS)
        return self.t.push(self.last, n)

    def test_first_frame_resets(self):
        self.assertEqual(self.frame(), (0, True))

    def test_continuous(self):
        self.frame()
        self.assertEqual(self.frame(), (73, False))
        self.assertEqual(self.frame(10), (146, False))

    def test_jitter_within_tolerance_is_continuous(self):
        self.frame()
        self.last += round(0.02e9)                      # timestamp 20 ms late, below CLOCK_TOL_S
        self.assertEqual(self.frame(), (73, False))

    def test_gap_advances_index_by_missing_samples(self):
        self.frame()
        i0, reset = self.frame(skip_samples=260)        # 2 s lost
        self.assertEqual((i0, reset), (73 + 260, False))
        self.assertEqual(self.frame(), (73 + 260 + 73, False))

    def test_long_gap_resets(self):
        self.frame()
        self.assertEqual(self.frame(skip_samples=round((config.MAX_GAP_S + 1) * FS)), (0, True))

    def test_clock_backwards_resets(self):
        self.frame()
        self.last -= round(2e9)
        self.assertEqual(self.frame(), (0, True))

    def test_empty_frame_rejected(self):
        with self.assertRaises(ValueError):
            self.t.push(1, 0)


class FakeStrap:
    simulated = False

    def __init__(self, address, name, sink, bpm=None):
        self.address, self.name, self.id, self.sink = address, name, name.split()[-1], sink
        self.state, self.started, self.stopped = "disconnected", False, False

    def info(self):
        return {"address": self.address, "id": self.id, "state": self.state}

    def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True


class FakeSim(FakeStrap):
    simulated = True

    def __init__(self, n, sink, bpm=None):
        super().__init__(f"SIM-{n}", f"Simulation SIM{n}", sink)


class _HubBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.found = [{"name": "Polar H10 AAAA0001", "address": "A1", "rssi": -50}]

        async def scan():
            return list(self.found)
        self.tmp = tempfile.TemporaryDirectory()
        self.names = Names(Path(self.tmp.name) / "names.json")
        self.settings = Settings(Path(self.tmp.name) / "settings.json")
        self.hub = Hub(self.names, self.settings, strap_factory=FakeStrap, scan_fn=scan, sim_factory=FakeSim)
        self.msgs = []
        self.unsub = self.hub.subscribe(lambda t: self.msgs.append(json.loads(t)))

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def of(self, typ):
        return [m for m in self.msgs if m["type"] == typ]


class HubTest(_HubBase):
    async def test_subscribe_gets_current_state(self):
        self.assertEqual([m["type"] for m in self.msgs], ["config", "straps", "known", "scan"])
        self.assertEqual(self.msgs[0]["rmssd_window_s"], config.RMSSD_WINDOW_S)
        self.assertFalse(self.msgs[3]["scanned"])

    async def test_scan_connect_disconnect(self):
        res = await self.hub.scan()
        self.assertEqual(res["found"], [{**self.found[0], "alias": None}])
        self.assertTrue(res["scanned"])
        self.assertEqual([m["busy"] for m in self.of("scan")[1:]], [True, False])
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.assertTrue(strap.started)
        self.assertIs(self.hub.connect("A1", "Polar H10 AAAA0001"), strap)     # idempotent
        self.assertEqual(self.of("scan")[-1]["found"], [])                        # connected strap leaves the nearby list
        self.assertEqual(self.of("straps")[-1]["straps"][0]["id"], "AAAA0001")
        self.assertEqual((await self.hub.scan())["found"], [])                    # and is not listed again
        await self.hub.disconnect("A1")
        self.assertTrue(strap.stopped)
        self.assertEqual(self.of("straps")[-1]["straps"], [])
        with self.assertRaises(KeyError):
            await self.hub.disconnect("A1")

    async def test_scan_error_is_a_code_not_the_raw_exception(self):
        async def broken():
            raise TimeoutError("raw detail")
        self.hub._scan_fn = broken
        res = await self.hub.scan()
        self.assertFalse(res["busy"])
        self.assertEqual(res["error"], {"code": "bluetooth_timeout", "params": {}})
        async def fine():
            return []
        self.hub._scan_fn = fine
        self.assertIsNone((await self.hub.scan())["error"])           # a new scan clears the old problem

    async def test_ecg_message(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.hub.strap_ecg(strap, 10_000_000_000, [1, 2, 3])
        self.hub.strap_ecg(strap, 10_000_000_000 + round(3 * NS), [4, 5, 6])
        e = self.of("ecg")
        self.assertEqual([(m["id"], m["i0"], m["reset"], m["s"]) for m in e],
                         [("AAAA0001", 0, True, [1, 2, 3]), ("AAAA0001", 3, False, [4, 5, 6])])
        self.assertEqual(e[0]["fs"], FS)

    async def test_acc_message_numbered_on_its_own_and_replayed(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        ns = 1e9 / config.ACC_FS
        self.hub.strap_ecg(strap, 10_000_000_000, [1, 2, 3])
        self.hub.strap_acc(strap, 10_000_000_000, [(1, -1000, 20), (2, -999, 21)])
        self.hub.strap_acc(strap, 10_000_000_000 + round(2 * ns), [(3, -998, 22), (4, -997, 23)])
        a = self.of("acc")
        self.assertEqual([(m["id"], m["i0"], m["reset"], m["fs"]) for m in a],
                         [("AAAA0001", 0, True, config.ACC_FS), ("AAAA0001", 2, False, config.ACC_FS)])
        self.assertEqual(a[1]["s"], [[3, -998, 22], [4, -997, 23]])
        late = []
        self.hub.subscribe(lambda text: late.append(json.loads(text)))
        replayed = [m for m in late if m["type"] == "acc"]
        self.assertEqual([(m["i0"], m["reset"]) for m in replayed], [(0, True), (2, False)])
        await self.hub.disconnect("A1")
        self.hub.strap_acc(strap, 1, [(0, 0, 0)])                       # after removal: dropped
        self.assertEqual(len(self.of("acc")), 2)

    async def test_breathing_from_acc_numbered_timed_and_replayed(self):
        import math
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        ns, n, dec = 1e9 / config.ACC_FS, 36, config.RESP_DECIMATE
        last = 10_000_000_000
        frames = 84                                          # about 60 s breathing at 12/min, 10 mg along Z
        for k in range(0, frames * n, n):
            xyz = [(-980, 60, 170 + 5 * math.sin(2 * math.pi * 0.2 * (k + j) / config.ACC_FS)) for j in range(n)]
            last += round(n * ns)
            self.hub.strap_acc(strap, last, xyz)
        r = self.of("resp")
        self.assertTrue(r[0]["reset"])
        self.assertFalse(any(m["reset"] for m in r[1:]))
        i = r[0]["i0"]
        for m in r:                                          # continuous breathing-sample count at ACC_FS / RESP_DECIMATE
            self.assertEqual((m["i0"], m["fs"]), (i, config.ACC_FS / dec))
            i += len(m["s"])
        self.assertEqual(i, frames * n // dec)
        self.assertEqual((r[-1]["state"], round(r[-1]["rate"])), ("rate", 12))
        acc = self.of("acc")[-1]                             # t = time of the last breathing sample = of its last ACC sample
        behind = acc["i0"] + len(acc["s"]) - i * dec         # ACC samples after it (not yet a whole breathing sample)
        self.assertEqual(behind, 4)
        self.assertAlmostEqual(r[-1]["t"], acc["t"] - behind / config.ACC_FS, places=3)
        breaths = [b for m in r for b in m["breaths"]]
        self.assertGreaterEqual(len(breaths), 9)
        late = []
        self.hub.subscribe(lambda text: late.append(json.loads(text)))
        replayed = [m for m in late if m["type"] == "resp"]
        self.assertEqual([m["i0"] for m in replayed], [m["i0"] for m in r])
        self.assertEqual([m["reset"] for m in replayed], [True] + [False] * (len(r) - 1))

    async def test_ecg_after_removal_is_dropped(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        await self.hub.disconnect("A1")
        self.hub.strap_ecg(strap, 1, [1])
        self.assertEqual(self.of("ecg"), [])

    async def test_invalid_connect(self):
        for addr, name in (("", "x"), (None, "x"), ("A" * 65, "x"), ("A1", None)):
            with self.assertRaises(ValueError):
                self.hub.connect(addr, name)

    async def test_broken_subscriber_does_not_stop_others(self):
        armed = []

        def broken(_t):
            if armed:
                raise RuntimeError("boom")
        self.hub.subscribe(broken)
        armed.append(True)
        n = len(self.msgs)
        self.hub.connect("A1", "Polar H10 AAAA0001")
        self.assertGreater(len(self.msgs), n)

    async def test_unsubscribe(self):
        self.unsub()
        n = len(self.msgs)
        self.hub.connect("A1", "Polar H10 AAAA0001")
        self.assertEqual(len(self.msgs), n)


class HubAutoConnectTest(_HubBase):
    """Auto-connect, driven round by round (hub.auto_round) and through the background task."""

    def connected(self):
        return sorted(self.hub.straps)

    async def test_round_connects_every_new_strap(self):
        self.found.append({"name": "Polar H10 BBBB0002", "address": "B2", "rssi": -70})
        await self.hub.auto_round()
        self.assertEqual(self.connected(), ["A1", "B2"])
        self.assertTrue(all(s.started for s in self.hub.straps.values()))
        await self.hub.auto_round()                                          # nothing new: nothing changes
        self.assertEqual(self.connected(), ["A1", "B2"])

    async def test_strap_disconnected_by_hand_stays_disconnected(self):
        await self.hub.auto_round()
        await self.hub.disconnect("A1")
        await self.hub.auto_round()
        self.assertEqual(self.connected(), [])
        self.assertEqual(self.of("scan")[-1]["found"][0]["address"], "A1")  # still offered for connecting by hand
        self.hub.set_auto_connect(True)                                     # switching it on again: connect all
        self.hub.set_auto_connect(False)
        await self.hub.auto_round()
        self.assertEqual(self.connected(), ["A1"])

    async def test_connect_by_hand_lifts_the_skip(self):
        await self.hub.auto_round()
        await self.hub.disconnect("A1")
        self.hub.connect("A1", "Polar H10 AAAA0001")
        await self.hub.disconnect("A1")                                     # by hand again: skipped again
        await self.hub.auto_round()
        self.assertEqual(self.connected(), [])

    async def test_scan_error_connects_nothing(self):
        async def broken():
            raise TimeoutError("x")
        self.hub._scan_fn = broken
        await self.hub.auto_round()
        self.assertEqual(self.connected(), [])
        self.assertEqual(self.of("scan")[-1]["error"]["code"], "bluetooth_timeout")

    async def test_at_most_max_straps_and_said_once(self):
        self.found[:] = [{"name": f"Polar H10 CCCC000{k}", "address": f"C{k}", "rssi": -60} for k in range(config.MAX_STRAPS + 3)]
        self.hub.add_sim(2)                                                 # simulated straps do not count
        await self.hub.auto_round()
        await self.hub.auto_round()
        real = [a for a, s in self.hub.straps.items() if not s.simulated]
        self.assertEqual(len(real), config.MAX_STRAPS)
        errs = self.of("error")
        self.assertEqual([(e["code"], e["params"]) for e in errs], [("too_many_straps", {"max": config.MAX_STRAPS})])
        await self.hub.disconnect(real[0])                                  # a place is free again ...
        await self.hub.auto_round()
        self.assertEqual(sum(not s.simulated for s in self.hub.straps.values()), config.MAX_STRAPS)   # ... and taken
        self.assertEqual(len(self.of("error")), 2)                          # full again: said again, once

    async def test_setting_runs_and_stops_the_background_scans(self):
        import asyncio
        from unittest import mock
        scans = []

        async def scan():
            scans.append(1)
            await asyncio.sleep(0.05)
            return list(self.found)
        self.hub._scan_fn = scan
        with mock.patch.object(config, "AUTO_SCAN_PAUSE_S", 0.01):
            self.hub.start()
            self.assertFalse(self.settings.auto_connect)
            await asyncio.sleep(0.1)
            self.assertEqual(scans, [])                                      # off by default
            self.hub.set_auto_connect(True)
            self.assertTrue(self.of("config")[-1]["auto_connect"])
            await asyncio.sleep(0.2)
            self.assertEqual(self.connected(), ["A1"])
            self.assertGreaterEqual(len(scans), 2)                           # keeps scanning
            self.hub.set_auto_connect(False)
            await asyncio.sleep(0.1)
            n = len(scans)
            await asyncio.sleep(0.1)
            self.assertEqual(len(scans), n)                                  # stopped
        self.assertFalse(Settings(self.settings.path).auto_connect)          # saved
        await self.hub.close()

    async def test_switching_off_during_a_scan_ends_it(self):
        import asyncio
        started = asyncio.Event()

        async def endless():
            started.set()
            await asyncio.Event().wait()
        self.hub._scan_fn = endless
        self.hub.set_auto_connect(True)
        await started.wait()
        self.assertTrue(self.of("scan")[-1]["busy"])
        self.hub.set_auto_connect(False)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertFalse(self.of("scan")[-1]["busy"])                        # not left 'busy': the scan button works again

    async def test_setting_on_at_start_scans_at_once(self):
        import asyncio
        self.settings.set_auto_connect(True)
        self.hub.start()
        await asyncio.sleep(0.05)
        self.assertEqual(self.connected(), ["A1"])
        await self.hub.close()
        self.assertEqual(self.connected(), [])

    async def test_validation(self):
        for bad in (1, "true", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.hub.set_auto_connect(bad)


class HubBpmFeedTest(_HubBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.feed = []
        self.hub.subscribe_bpm(lambda names, text: self.feed.append((names, json.loads(text))))

    def stream(self, strap, seconds, bpm=70.0):
        strap.state = "streaming"
        for last_ns, s in sim_frames(seconds, bpm):
            self.hub.strap_ecg(strap, last_ns, s)

    async def test_one_message_per_accepted_beat(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.stream(strap, 20)
        beats = [b for m in self.of("beats") for b in m["beats"]]
        expect = [round(b["bpm"]) for b in beats if b["ok"] and b["bpm"] is not None]
        self.assertGreater(len(expect), 15)
        self.assertEqual([m for _n, m in self.feed], [{"id": "AAAA0001", "bpm": v} for v in expect])
        self.assertTrue(all(abs(v - 70) <= 3 for v in expect))
        self.assertEqual(self.feed[0][0], {"aaaa0001"})

    async def test_alias_is_the_id_and_matches(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.hub.set_alias("AAAA0001", "Robert")
        self.stream(strap, 6)
        names, msg = self.feed[-1]
        self.assertEqual(msg["id"], "Robert")
        self.assertEqual(names, {"aaaa0001", "robert"})

    async def test_null_when_the_strap_stops(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.stream(strap, 6)
        strap.state = "noData"
        self.hub.strap_changed(strap)
        self.hub.strap_changed(strap)                                       # said once only
        self.assertEqual([m["bpm"] for _n, m in self.feed].count(None), 1)
        self.assertIsNone(self.feed[-1][1]["bpm"])

    async def test_null_when_disconnected(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.stream(strap, 6)
        await self.hub.disconnect("A1")
        self.assertEqual(self.feed[-1][1], {"id": "AAAA0001", "bpm": None})

    async def test_null_when_beats_stop(self):
        import time
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.stream(strap, 6)
        n = len(self.feed)
        self.hub.check_bpm(time.monotonic())
        self.assertEqual(len(self.feed), n)                                  # current: nothing to say
        self.hub.check_bpm(time.monotonic() + config.BPM_STALE_S + 0.1)
        self.assertEqual(self.feed[-1][1]["bpm"], None)
        self.hub.check_bpm(time.monotonic() + 2 * config.BPM_STALE_S)
        self.assertEqual(len(self.feed), n + 1)                              # once

    async def test_new_subscriber_gets_current_values(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.hub.connect("B2", "Polar H10 BBBB0002")
        self.stream(strap, 6)
        late = []
        self.hub.subscribe_bpm(lambda names, text: late.append(json.loads(text)))
        self.assertEqual(late, [{"id": "AAAA0001", "bpm": self.feed[-1][1]["bpm"]}, {"id": "BBBB0002", "bpm": None}])

    async def test_broken_subscriber_does_not_stop_others(self):
        def broken(_n, _t):
            raise RuntimeError("boom")
        self.hub.subscribe_bpm(broken)
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.stream(strap, 6)
        self.assertTrue(self.feed)


if __name__ == "__main__":
    unittest.main()


def sim_frames(seconds, bpm=70.0):
    """(last_ns, samples) frames of the simulator's ECG, as a strap would deliver them."""
    from ecglive.straps import SimStrap

    class S:
        def strap_changed(self, s): pass
    sim = SimStrap("x", S(), bpm=bpm, seed=5)
    out, n = [], 0
    while n < seconds * FS:
        s = sim.samples(n, 73)
        n += 73
        out.append((10_000_000_000 + round((n - 1) * NS), s))
    return out


class HubBeatsTest(_HubBase):
    async def test_beats_follow_ecg(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        for last_ns, s in sim_frames(20):
            self.hub.strap_ecg(strap, last_ns, s)
        beats = [b for m in self.of("beats") for b in m["beats"]]
        self.assertGreater(len(beats), 15)
        self.assertTrue(all(abs(b["rr"] - 60000 / 70) < 80 for b in beats if b["rr"] is not None))
        self.assertTrue(all(0 <= b["i"] <= 20 * FS for b in beats))

    async def test_new_subscriber_gets_history(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        for last_ns, s in sim_frames(config.HISTORY_ECG_S + 20):
            self.hub.strap_ecg(strap, last_ns, s)
        late = []
        self.hub.subscribe(lambda t: late.append(json.loads(t)))
        ecg = [m for m in late if m["type"] == "ecg"]
        span = (ecg[-1]["i0"] + len(ecg[-1]["s"]) - ecg[0]["i0"]) / FS
        self.assertTrue(config.HISTORY_ECG_S - 1 <= span <= config.HISTORY_ECG_S + 1)
        self.assertTrue(ecg[0]["reset"])
        self.assertFalse(any(m["reset"] for m in ecg[1:]))
        beats = [m for m in late if m["type"] == "beats"]
        self.assertEqual(len(beats), 1)
        self.assertGreater(len(beats[0]["beats"]), 30)

    async def test_gap_restarts_rr(self):
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        frames = sim_frames(30)
        for last_ns, s in frames[:30]:
            self.hub.strap_ecg(strap, last_ns, s)
        for last_ns, s in frames[38:]:                                       # ~4.5 s missing
            self.hub.strap_ecg(strap, last_ns, s)
        beats = [b for m in self.of("beats") for b in m["beats"]]
        first_after = next(b for b in beats if b["i"] > 30 * 73 + 4 * FS)
        self.assertIsNone(first_after["rr"])                                 # no RR across the gap

    async def test_alias(self):
        self.hub.connect("A1", "Polar H10 AAAA0001")
        self.hub.set_alias("AAAA0001", "P1")
        self.assertEqual(self.of("straps")[-1]["straps"][0]["label"], "P1")
        self.assertEqual(self.of("known")[-1]["known"][0]["alias"], "P1")
        with self.assertRaises(KeyError):
            self.hub.set_alias("NOPE", "x")
        self.hub.add_sim(1)
        with self.assertRaises(ValueError):
            self.hub.set_alias("SIM1", "aaaa0001")                           # another strap's ID
        self.hub.set_alias("SIM1", "demo")
        self.assertEqual(self.of("straps")[-1]["straps"][1]["alias"], "demo")

    async def test_connect_remembers_real_straps_only(self):
        self.hub.connect("A1", "Polar H10 AAAA0001")
        self.hub.add_sim(1)
        known = self.of("known")[-1]["known"]
        self.assertEqual([(k["id"], k["connected"]) for k in known], [("AAAA0001", True)])
        await self.hub.disconnect("A1")
        self.assertFalse(self.of("known")[-1]["known"][0]["connected"])
        self.hub.forget("AAAA0001")
        self.assertEqual(self.of("known")[-1]["known"], [])


class HubColorTest(_HubBase):
    def colors(self):
        return {s["id"]: s["color"] for s in self.of("straps")[-1]["straps"]}

    async def test_distinct_automatic_colors(self):
        self.hub.add_sim(4)
        c = self.colors()
        self.assertEqual(sorted(c.values()), [0, 1, 2, 3])

    async def test_choosing_a_taken_color_swaps(self):
        self.hub.add_sim(2)
        self.hub.set_color("SIM1", 7)
        self.hub.set_color("SIM2", 7)
        self.assertEqual(self.colors(), {"SIM1": 1, "SIM2": 7})            # SIM1 took SIM2's old colour
        self.assertEqual(len(set(self.colors().values())), 2)

    async def test_stored_color_kept_unless_taken(self):
        self.names.set_color("AAAA0001", 9)
        self.hub.connect("A1", "Polar H10 AAAA0001")
        self.assertEqual(self.colors()["AAAA0001"], 9)
        self.names.set_color("BBBB0002", 9)                                # stored, but 9 is in use now
        self.hub.connect("B2", "Polar H10 BBBB0002")
        c = self.colors()
        self.assertEqual(c["AAAA0001"], 9)
        self.assertNotEqual(c["BBBB0002"], 9)

    async def test_color_validation(self):
        self.hub.add_sim(1)
        for bad in (-1, 16, 1.5, "3", True, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.hub.set_color("SIM1", bad)
        with self.assertRaises(KeyError):
            self.hub.set_color("NOPE", 1)

    async def test_at_most_16(self):
        self.hub.add_sim(config.COLORS_N)
        with self.assertRaises(ValueError):
            self.hub.add_sim(1)

    async def test_at_most_max_real_straps_by_hand(self):
        for k in range(config.MAX_STRAPS):
            self.hub.connect(f"C{k}", f"Polar H10 CCCC000{k}")
        with self.assertRaises(ValueError) as cm:
            self.hub.connect("D1", "Polar H10 DDDD0001")
        self.assertEqual((cm.exception.code, cm.exception.params), ("too_many_straps", {"max": config.MAX_STRAPS}))
        self.assertNotIn("DDDD0001", {k["id"] for k in self.names.known()})   # regression: a refused strap was remembered
        self.assertIs(self.hub.connect("C0", "Polar H10 CCCC0000"), self.hub.straps["C0"])   # already connected: still fine
        self.hub.add_sim(1)                                                 # simulated: no Bluetooth link, allowed


class HubSettingsTest(_HubBase):
    async def test_rmssd_window_change_recomputes_history(self):
        from ecglive.hrv import BeatSeries
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        frames = sim_frames(60)
        for last_ns, s in frames:
            self.hub.strap_ecg(strap, last_ns, s)
        live = [b for m in self.of("beats") for b in m["beats"]]
        self.hub.set_rmssd_window(10)
        self.assertEqual(self.of("config")[-1]["rmssd_window_s"], 10)
        replaced = self.of("beats")[-1]
        self.assertTrue(replaced["replace"])
        # what a series with a 10 s window would have computed from the start
        fresh = BeatSeries(FS, 10)
        expect = [fresh.add(b["i"]).rmssd for b in live]
        self.assertEqual([b["rmssd"] for b in replaced["beats"]], expect)
        self.assertNotEqual(expect, [b["rmssd"] for b in live])
        self.assertEqual(Settings(self.settings.path).rmssd_window_s, 10)   # saved

    async def test_rmssd_window_validation(self):
        for bad in (5, 301, "30", None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.hub.set_rmssd_window(bad)

    async def test_ecg_has_server_time(self):
        import time
        strap = self.hub.connect("A1", "Polar H10 AAAA0001")
        self.hub.strap_ecg(strap, 10_000_000_000, [1, 2, 3])
        self.assertLess(abs(self.of("ecg")[-1]["t"] - time.time()), 2)
