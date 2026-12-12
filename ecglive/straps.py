"""Polar H10 straps: a real one over Bluetooth (bleak) and a simulated one, with the same interface.

Both run as tasks on the app's asyncio loop (the same loop as the web server). Each strap has its own connection and reconnect loop;
one dropping touches no other. A connected strap streams ECG (130 Hz), heart rate and, if the strap accepts it, acceleration
(config.ACC_FS; a refused ACC stream never stops the ECG).

Interface
    strap = Strap(address, name, sink)  or  SimStrap(name, sink)
    strap.start()            start connecting (returns at once; reconnects by itself until stop())
    await strap.stop()       disconnect and end the task
    strap.address, .id, .name, .simulated, .state, .bpm, .contact, .battery

    state: 'connecting' | 'streaming' | 'noData' | 'disconnected'
           noData = connected, but no ECG for config.NO_DATA_S (stream refused or samples stopped)

    sink (the hub) gets, on the loop:
        sink.strap_changed(strap)                    state, bpm, contact or battery changed
        sink.strap_ecg(strap, last_ns, samples)      one frame: microvolt ints; last_ns = sensor clock of the LAST sample
        sink.strap_acc(strap, last_ns, samples)      one frame: [(x, y, z) milli-g ...]; same sensor clock as ECG
        sink.strap_error(strap, problem)             a problems.Problem worth showing

Test: .venv/bin/python -m unittest tests.test_straps
"""
import asyncio
import bisect
import logging
import math
import random
import time

from . import config, pmd
from .problems import Problem

log = logging.getLogger("ecglive.straps")


def short_id(name, address):
    """'Polar H10 1496B436' -> '1496B436' (the ID printed on the strap); the address if the name has no ID."""
    parts = (name or "").split()
    return parts[-1] if len(parts) > 2 else address


class _Base:
    simulated = False

    def __init__(self, address, name, sink):
        if not address:
            raise ValueError("a strap needs an address")
        self.address, self.name, self._sink = address, name or address, sink
        self.id = short_id(name, address)
        self.state = "disconnected"
        self.bpm = None
        self.contact = None
        self.battery = None
        self._task = None

    def info(self):
        return {"address": self.address, "id": self.id, "name": self.name, "simulated": self.simulated, "state": self.state,
                "bpm": self.bpm, "contact": self.contact, "battery": self.battery}

    def start(self):
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run(), name=f"strap-{self.id}")

    async def stop(self):
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._set(state="disconnected", bpm=None, contact=None)

    def _set(self, **kw):
        changed = False
        for k, v in kw.items():
            if getattr(self, k) != v:
                setattr(self, k, v)
                changed = True
        if changed:
            self._sink.strap_changed(self)

    async def _run(self):
        raise NotImplementedError


# ---------------------------------------------------------------------------------------------------------------------------------
class Strap(_Base):
    def __init__(self, address, name, sink, client_factory=None, rescan=None):
        super().__init__(address, name, sink)
        self._factory = client_factory           # (target, disconnected_callback) -> client; default bleak.BleakClient
        self._rescan = rescan or _find_device    # async (address) -> BLEDevice | None
        self._ctrl_wait = None                   # (measurement type, future) for the reply to the running PMD command
        self._last_ecg = 0.0

    async def _run(self):
        if self._factory is None:
            from bleak import BleakClient
            self._factory = lambda target, cb: BleakClient(target, disconnected_callback=cb)
        backoff, target, fails = 0.5, self.address, 0
        loop = asyncio.get_running_loop()
        while True:
            lost = asyncio.Event()
            client, link_up = None, False
            try:
                self._set(state="connecting")
                client = self._factory(target, lambda _c: loop.call_soon_threadsafe(lost.set))
                try:
                    await asyncio.wait_for(client.connect(), config.CONNECT_TIMEOUT_S)
                except asyncio.TimeoutError:
                    raise Problem("connect_timeout", seconds=config.CONNECT_TIMEOUT_S) from None
                link_up, fails, backoff = True, 0, 0.5
                await self._stream(client, lost)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("strap %s: %r", self.id, e)
                self._sink.strap_error(self, e if isinstance(e, Problem) else Problem("connect_error", detail=str(e) or type(e).__name__))
            finally:
                if client is not None:                   # also a half-open client whose connect() failed
                    await _disconnect(client)
                self._ctrl_wait = None
                self._set(state="disconnected", bpm=None, contact=None)
            if not link_up:                              # connect failed: next client from a fresh discovery
                fails += 1
                if fails < config.FRESH_ATTEMPTS:
                    target = await self._fresh_target()
                    continue
                self._sink.strap_error(self, Problem("connect_failing", id=self.id, attempts=fails))
                fails, target = 0, self.address
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, config.MAX_BACKOFF_S)

    async def _fresh_target(self):
        try:
            dev = await self._rescan(self.address)
        except Exception as e:
            log.warning("strap %s rescan: %r", self.id, e)
            return self.address
        return dev if dev is not None else self.address

    async def _stream(self, client, lost):
        await client.start_notify(pmd.HR_MEASUREMENT, self._on_hr)
        try:
            self._set(battery=(await client.read_gatt_char(pmd.BATTERY_LEVEL))[0])
        except Exception as e:                           # optional information
            log.info("strap %s battery: %r", self.id, e)
        await client.start_notify(pmd.PMD_CTRL, self._on_ctrl)
        await client.start_notify(pmd.PMD_DATA, self._on_data)
        self._set(state="noData")
        started, last_try = False, -math.inf
        acc_started, acc_try, acc_told = False, -math.inf, False
        while not lost.is_set():
            now = time.monotonic()
            if not started and now - last_try >= config.STREAM_RETRY_S:
                last_try = now
                status = await self._command(client, pmd.ECG, pmd.START_ECG)
                started = status in pmd.STATUS_OK
                if started:
                    self._last_ecg = time.monotonic()
                    self._set(state="streaming")
                else:
                    self._sink.strap_error(self, Problem("ecg_no_reply") if status is None else Problem("ecg_refused", status=status))
            elif started and self.state == "streaming" and now - self._last_ecg > config.NO_DATA_S:
                self._set(state="noData")
            elif started and not acc_started and now - acc_try >= config.STREAM_RETRY_S:
                acc_try = now                            # after the ECG runs: ACC is the extra, never in its way
                status = await self._command(client, pmd.ACC, pmd.start_acc(config.ACC_FS, config.ACC_RANGE_G))
                acc_started = status in pmd.STATUS_OK
                if not acc_started and not acc_told:     # told once per connection; tried again quietly
                    acc_told = True
                    self._sink.strap_error(self, Problem("acc_no_reply") if status is None else Problem("acc_refused", status=status))
            try:
                await asyncio.wait_for(lost.wait(), 0.5)
            except asyncio.TimeoutError:
                pass

    async def _command(self, client, kind, command):
        """Write a PMD command for measurement type `kind`; -> the strap's status code, or None without a reply in time."""
        fut = asyncio.get_running_loop().create_future()
        self._ctrl_wait = (kind, fut)
        try:
            await client.write_gatt_char(pmd.PMD_CTRL, command, response=True)
            return await asyncio.wait_for(fut, config.CTRL_TIMEOUT_S)
        except asyncio.TimeoutError:
            return None
        finally:
            self._ctrl_wait = None

    # ---- notifications (bleak calls them on the loop) ----
    def _on_ctrl(self, _char, data):
        r = pmd.parse_ctrl(bytes(data))
        wait = self._ctrl_wait
        if r is not None and wait is not None and r[1] == wait[0] and not wait[1].done():
            wait[1].set_result(r[2])

    def _on_data(self, _char, data):
        b = bytes(data)
        if b[:1] == bytes([pmd.ACC]):
            try:
                last_ns, xyz = pmd.parse_acc(b)
            except ValueError as e:
                self._sink.strap_error(self, Problem("bad_acc_frame", detail=str(e)))
                return
            self._sink.strap_acc(self, last_ns, xyz)
            return
        try:
            last_ns, samples = pmd.parse_ecg(b)
        except ValueError as e:
            self._sink.strap_error(self, Problem("bad_ecg_frame", detail=str(e)))
            return
        self._last_ecg = time.monotonic()
        if self.state == "noData":
            self._set(state="streaming")
        self._sink.strap_ecg(self, last_ns, samples)

    def _on_hr(self, _char, data):
        try:
            bpm, _rr, contact = pmd.parse_hr(bytes(data))
        except ValueError as e:
            self._sink.strap_error(self, Problem("bad_hr_frame", detail=str(e)))
            return
        self._set(bpm=bpm, contact=contact)


async def _disconnect(client):
    try:
        await asyncio.wait_for(asyncio.shield(client.disconnect()), config.DISCONNECT_TIMEOUT_S)
    except Exception as e:                               # the link is gone either way
        log.info("disconnect: %r", e)


async def _find_device(address):
    from bleak import BleakScanner
    return await BleakScanner.find_device_by_address(address, timeout=config.RESCAN_S)


async def scan(timeout=config.SCAN_S):
    """[{name, address, rssi}] of the Polar H10 straps in range. Raises on Bluetooth problems (see describe_scan_error)."""
    from bleak import BleakScanner
    found = await asyncio.wait_for(BleakScanner.discover(timeout=timeout, return_adv=True), timeout + config.SCAN_GRACE_S)
    out = []
    for dev, adv in found.values():
        name = dev.name or adv.local_name or ""
        if name.startswith(config.H10_NAME_PREFIX):
            out.append({"name": name, "address": dev.address, "rssi": adv.rssi})
    return sorted(out, key=lambda d: d["name"])


def describe_scan_error(exc):
    """problems.Problem for a failed scan (never the raw exception)."""
    try:
        from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason as R
    except ImportError:
        return Problem("scan_failed")
    if isinstance(exc, BleakBluetoothNotAvailableError):
        if exc.reason == R.POWERED_OFF:
            return Problem("bluetooth_off")
        if exc.reason in (R.DENIED_BY_USER, R.DENIED_BY_SYSTEM, R.DENIED_BY_UNKNOWN):
            return Problem("bluetooth_denied")
        return Problem("bluetooth_unavailable")
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return Problem("bluetooth_timeout")
    return Problem("scan_failed")


# ---------------------------------------------------------------------------------------------------------------------------------
class SimStrap(_Base):
    """Synthetic H10 for trying the app without hardware: a P-QRS-T ECG whose RR intervals vary with breathing (respiratory sinus
    arrhythmia), sent in H10-sized frames in real time. Always marked simulated in the UI."""
    simulated = True
    # (offset from the R peak in s, amplitude in microvolt, width in s): P, Q, R, S, T
    WAVES = ((-0.16, 110, 0.022), (-0.035, -130, 0.010), (0.0, 1100, 0.011), (0.035, -280, 0.011), (0.26, 280, 0.045))

    def __init__(self, name, sink, bpm=config.SIM_BPM, seed=None):
        super().__init__("SIM-" + name, f"Simulation {name}", sink)
        self.id = f"SIM{name}"
        self._mean_rr = 60.0 / bpm
        self._rng = random.Random(seed)
        self._phase = self._rng.random() * 2 * math.pi             # straps do not breathe in sync
        self.beats = [0.3]                                          # R-peak times (s) since the start; tests read them

    GRAVITY_MG = (-980.0, 60.0, 170.0)                             # strap upright on the chest (axis directions as assumed here)

    def breath_at(self, t):
        """Breathing phase signal in -1..1 (inspiration = rising); drives both the RSA and the chest movement."""
        return math.sin(2 * math.pi * config.SIM_RESP_HZ * t + self._phase)

    def rr_at(self, t):
        return self._mean_rr - config.SIM_RSA_DEPTH_S * self.breath_at(t)       # heart rate rises during inspiration

    def acc_at(self, t):
        """(x, y, z) milli-g at time t: gravity, the chest tilting with each breath, sensor noise."""
        b = config.SIM_ACC_BREATH_MG * self.breath_at(t)
        n = config.SIM_ACC_NOISE_MG
        g = self.GRAVITY_MG
        return (round(g[0] + 0.2 * b + self._rng.gauss(0, n)), round(g[1] + 0.4 * b + self._rng.gauss(0, n)),
                round(g[2] + b + self._rng.gauss(0, n)))

    def value_at(self, t):
        """Microvolts at time t (s since the start). Extends self.beats as needed."""
        while self.beats[-1] < t + 1.0:
            self.beats.append(self.beats[-1] + self.rr_at(self.beats[-1]))
        v = 0.0
        for k in range(bisect.bisect_left(self.beats, t - 0.6), bisect.bisect_right(self.beats, t + 0.6)):   # only beats near t
            tb = self.beats[k]
            for off, amp, w in self.WAVES:
                v += amp * math.exp(-((t - tb - off) ** 2) / (2 * w * w))
        return round(v + 15 * math.sin(2 * math.pi * 0.3 * t))     # slight baseline wander

    def samples(self, n0, n):
        return [self.value_at((n0 + i) / config.ECG_FS) for i in range(n)]

    async def _run(self):
        loop = asyncio.get_running_loop()
        self._set(state="connecting", battery=100)
        await asyncio.sleep(0.3)
        self._set(state="streaming", contact=True)
        ns0 = self._rng.randrange(10 ** 12, 10 ** 13)              # sensor clock, like the H10's, unrelated to wall time
        acc = asyncio.create_task(self._run_acc(ns0, loop.time()))
        try:
            await self._run_ecg(ns0)
        finally:
            acc.cancel()

    async def _run_acc(self, ns0, start):
        loop = asyncio.get_running_loop()
        n, frame_s, next_t = 0, config.SIM_ACC_FRAME_N / config.ACC_FS, start
        while True:
            next_t += frame_s
            await asyncio.sleep(max(0.0, next_t - loop.time()))
            xyz = [self.acc_at((n + i) / config.ACC_FS) for i in range(config.SIM_ACC_FRAME_N)]
            n += config.SIM_ACC_FRAME_N
            self._sink.strap_acc(self, ns0 + round((n - 1) * 1e9 / config.ACC_FS), xyz)

    async def _run_ecg(self, ns0):
        loop = asyncio.get_running_loop()
        n, frame_s, next_t, next_hr = 0, config.SIM_FRAME_N / config.ECG_FS, loop.time(), 1.0
        while True:
            next_t += frame_s
            await asyncio.sleep(max(0.0, next_t - loop.time()))
            s = self.samples(n, config.SIM_FRAME_N)
            n += config.SIM_FRAME_N
            self._sink.strap_ecg(self, ns0 + round((n - 1) * 1e9 / config.ECG_FS), s)
            t = n / config.ECG_FS
            if t >= next_hr:                                        # like the H10: about once a second
                next_hr += 1.0
                recent = [b - a for a, b in zip(self.beats, self.beats[1:]) if t - 5 <= b <= t]
                if recent:
                    self._set(bpm=round(60 / (sum(recent) / len(recent))))
