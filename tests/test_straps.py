"""Strap connection logic against a fake bleak client, and the simulator's truthfulness."""
import asyncio
import struct
import unittest
from unittest import mock

from ecglive import config, pmd
from ecglive.straps import SimStrap, Strap, short_id


class Sink:
    def __init__(self):
        self.states, self.frames, self.errors, self.acc = [], [], [], []

    def strap_changed(self, s):
        if not self.states or self.states[-1] != s.state:
            self.states.append(s.state)

    def strap_ecg(self, s, last_ns, samples):
        self.frames.append((last_ns, samples))

    def strap_acc(self, s, last_ns, xyz):
        self.acc.append((last_ns, xyz))

    def strap_error(self, s, problem):
        self.errors.append(problem)


class FakeClient:
    """Answers the ECG start with `status`, the ACC start with `acc_status` (None: no reply); records commands.
    Instances are kept in FakeClient.made."""
    made = []

    def __init__(self, target, on_lost, connect_ok=True, status=0, acc_status=0):
        self.target, self.on_lost, self.connect_ok, self.status, self.acc_status = target, on_lost, connect_ok, status, acc_status
        self.notify, self.writes, self.disconnected = {}, [], False
        FakeClient.made.append(self)

    async def connect(self):
        if not self.connect_ok:
            raise OSError("no link")

    async def start_notify(self, char, fn):
        self.notify[char] = fn

    async def read_gatt_char(self, char):
        return bytearray([87])

    async def write_gatt_char(self, char, data, response=None):
        self.writes.append(bytes(data))
        if data == pmd.START_ECG:
            asyncio.get_running_loop().call_soon(self.notify[pmd.PMD_CTRL], None, bytearray([0xF0, 2, 0, self.status, 0]))
        elif data[:2] == bytes([2, pmd.ACC]) and self.acc_status is not None:
            asyncio.get_running_loop().call_soon(self.notify[pmd.PMD_CTRL], None, bytearray([0xF0, 2, pmd.ACC, self.acc_status, 0]))

    async def disconnect(self):
        self.disconnected = True

    def send_ecg(self, last_ns, samples):
        body = b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in samples)
        self.notify[pmd.PMD_DATA](None, bytearray(bytes([0]) + struct.pack("<Q", last_ns) + b"\x00" + body))

    def send_acc(self, last_ns, xyz):
        body = b"".join(v.to_bytes(2, "little", signed=True) for s in xyz for v in s)
        self.notify[pmd.PMD_DATA](None, bytearray(bytes([pmd.ACC]) + struct.pack("<Q", last_ns) + b"\x01" + body))

    def drop(self):
        self.on_lost(self)


async def until(cond, timeout=3.0):
    t = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t > timeout:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


class StrapTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeClient.made = []
        self.sink = Sink()

    def strap(self, **client_kw):
        async def rescan(_address):
            return "fresh-device"
        return Strap("ADDR", "Polar H10 1496B436", self.sink,
                     client_factory=lambda target, cb: FakeClient(target, cb, **client_kw), rescan=rescan)

    async def test_connect_stream_and_data(self):
        s = self.strap()
        s.start()
        await until(lambda: s.state == "streaming")
        c = FakeClient.made[0]
        await until(lambda: len(c.writes) == 2)
        self.assertEqual(c.writes, [pmd.START_ECG, pmd.start_acc(config.ACC_FS, config.ACC_RANGE_G)])
        self.assertEqual(s.battery, 87)
        c.send_ecg(42, [100, -100])
        self.assertEqual(self.sink.frames, [(42, [100, -100])])
        c.send_acc(43, [(1, -1000, 25), (-2, -998, 30)])
        self.assertEqual(self.sink.acc, [(43, [(1, -1000, 25), (-2, -998, 30)])])
        c.notify[pmd.HR_MEASUREMENT](None, bytearray([4 | 2, 61]))
        self.assertEqual((s.bpm, s.contact), (61, True))
        await s.stop()
        self.assertTrue(c.disconnected)
        self.assertEqual(s.state, "disconnected")

    async def test_bad_frame_is_reported_not_forwarded(self):
        s = self.strap()
        s.start()
        await until(lambda: s.state == "streaming")
        FakeClient.made[0].notify[pmd.PMD_DATA](None, bytearray(b"\x07" + b"\x00" * 12))       # unknown measurement type
        FakeClient.made[0].notify[pmd.PMD_DATA](None, bytearray(b"\x02" + b"\x00" * 8 + b"\x01" + b"\x00" * 5))  # ACC, 5 bytes
        self.assertEqual((self.sink.frames, self.sink.acc), ([], []))
        self.assertEqual({e.code for e in self.sink.errors}, {"bad_ecg_frame", "bad_acc_frame"})
        await s.stop()

    async def test_reconnects_after_drop(self):
        s = self.strap()
        s.start()
        await until(lambda: s.state == "streaming")
        FakeClient.made[0].drop()
        await until(lambda: len(FakeClient.made) == 2 and s.state == "streaming")
        self.assertIn("disconnected", self.sink.states)
        self.assertTrue(FakeClient.made[0].disconnected)
        await s.stop()

    async def test_failed_connect_uses_fresh_discovery(self):
        s = self.strap(connect_ok=False)
        s.start()
        await until(lambda: len(FakeClient.made) >= 2)
        self.assertEqual(FakeClient.made[0].target, "ADDR")
        self.assertEqual(FakeClient.made[1].target, "fresh-device")
        self.assertTrue(all(c.disconnected for c in FakeClient.made[:1]))   # half-open clients are closed
        await s.stop()

    async def test_refused_stream_is_no_data_and_retried(self):
        s = self.strap(status=1)
        with mock.patch.object(config, "STREAM_RETRY_S", 0.05):
            s.start()
            await until(lambda: len(FakeClient.made) == 1 and len(FakeClient.made[0].writes) >= 2)
        self.assertEqual(s.state, "noData")
        self.assertTrue(any(e.code == "ecg_refused" for e in self.sink.errors))
        await s.stop()

    async def test_refused_acc_keeps_ecg_and_is_told_once(self):
        s = self.strap(acc_status=1)
        with mock.patch.object(config, "STREAM_RETRY_S", 0.05):
            s.start()
            await until(lambda: len(FakeClient.made[0].writes) >= 4 if FakeClient.made else False)
        self.assertEqual(s.state, "streaming")
        FakeClient.made[0].send_ecg(5, [7])
        self.assertEqual(self.sink.frames, [(5, [7])])
        self.assertEqual([e.code for e in self.sink.errors], ["acc_refused"])
        await s.stop()

    async def test_no_samples_becomes_no_data(self):
        s = self.strap()
        with mock.patch.object(config, "NO_DATA_S", 0.1):
            s.start()
            await until(lambda: s.state == "streaming")
            await until(lambda: s.state == "noData")
            FakeClient.made[0].send_ecg(1, [1])
            self.assertEqual(s.state, "streaming")
        await s.stop()

    def test_short_id(self):
        self.assertEqual(short_id("Polar H10 1496B436", "X"), "1496B436")
        self.assertEqual(short_id("", "X"), "X")


class SimStrapTest(unittest.IsolatedAsyncioTestCase):
    def test_r_peaks_where_the_beats_are(self):
        sim = SimStrap("1", Sink(), seed=1)
        fs = config.ECG_FS
        x = sim.samples(0, fs * 20)
        # local maxima above half the R amplitude = R peaks
        peaks = [i for i in range(1, len(x) - 1) if x[i] > 500 and x[i] >= x[i - 1] and x[i] > x[i + 1] and 0.5 < i / fs < 19.5]
        beats = [b for b in sim.beats if 0.5 < b < 19.5]
        self.assertEqual(len(peaks), len(beats))
        for p, b in zip(peaks, beats):
            self.assertLessEqual(abs(p / fs - b), 1 / fs)
        rr = [b - a for a, b in zip(beats, beats[1:])]
        self.assertAlmostEqual(sum(rr) / len(rr), 60 / config.SIM_BPM, delta=0.02)
        self.assertGreater(max(rr) - min(rr), config.SIM_RSA_DEPTH_S)       # breathing modulates RR

    def test_cost_does_not_grow_with_running_time(self):
        """Regression: value_at used to scan every beat since the start (a 90-minute lecture slowed it down ~6000-fold)."""
        import time as _t
        sim = SimStrap("1", Sink(), seed=3)
        fs = config.ECG_FS

        def cost(n0):
            t0 = _t.perf_counter()
            sim.samples(n0, fs * 5)
            return _t.perf_counter() - t0
        early = cost(0)
        sim.value_at(3 * 3600)                       # beats for 3 hours exist now
        late = cost(3 * 3600 * fs)
        self.assertGreater(len(sim.beats), 10000)
        self.assertLess(late, early * 5 + 0.01)

    async def test_streams_frames_with_continuous_clock(self):
        sink = Sink()
        sim = SimStrap("1", sink, seed=2)
        sim.start()
        await until(lambda: len(sink.frames) >= 3, timeout=5)
        await sim.stop()
        self.assertTrue(sim.simulated)
        ns = [f[0] for f in sink.frames[:3]]
        step = config.SIM_FRAME_N * 1e9 / config.ECG_FS
        self.assertTrue(all(abs((b - a) - step) < 2 for a, b in zip(ns, ns[1:])))
        self.assertTrue(all(len(f[1]) == config.SIM_FRAME_N for f in sink.frames))
        acc_ns = [f[0] for f in sink.acc]
        self.assertGreaterEqual(len(acc_ns), 3)                          # ACC streams alongside, on its own continuous clock
        acc_step = config.SIM_ACC_FRAME_N * 1e9 / config.ACC_FS
        self.assertTrue(all(abs((b - a) - acc_step) < 2 for a, b in zip(acc_ns, acc_ns[1:])))
        n = len(sink.acc)
        await asyncio.sleep(0.5)
        self.assertEqual(len(sink.acc), n)                                # stop() ended the ACC task too

    def test_acc_breathes_at_the_simulated_rate_in_phase_with_rsa(self):
        sim = SimStrap("1", Sink(), seed=4)
        fs = config.ACC_FS
        z = [sim.acc_at(i / fs)[2] for i in range(60 * fs)]
        mean = sum(z) / len(z)
        smooth = [sum(z[k:k + 10]) / 10 - mean for k in range(len(z) - 10)]            # 0.2 s average against the noise
        ups = [k for k in range(1, len(smooth)) if smooth[k - 1] < 0 <= smooth[k]]
        ups = [k for i, k in enumerate(ups) if i == 0 or k - ups[i - 1] > fs]           # one per breath
        self.assertAlmostEqual(len(ups) / 60, config.SIM_RESP_HZ, delta=0.02)
        t = 2.0                                                                           # inspiration (z rising): shorter RR
        self.assertEqual(sim.rr_at(t) < sim._mean_rr, sim.breath_at(t) > 0)


if __name__ == "__main__":
    unittest.main()
