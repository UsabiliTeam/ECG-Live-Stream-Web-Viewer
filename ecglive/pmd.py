"""Polar H10 wire formats (Polar's public BLE SDK spec). Pure functions, no Bluetooth.

PMD control point: write [2, type, settings...] starts a stream, [3, type] stops it; the reply is an indication
[0xF0, opcode, type, status, ...]. Data frame: [type, 8 B timestamp of the LAST sample (ns, LE), frame type, samples...].
ECG samples are 3-byte signed little-endian microvolts. ACC samples are x, y, z signed little-endian milli-g, 1, 2 or 3 bytes
each (frame type 0, 1, 2).
"""
import struct

PMD_CTRL = "fb005c81-02e7-f387-1cad-8acd2d8df0c8"
PMD_DATA = "fb005c82-02e7-f387-1cad-8acd2d8df0c8"
HR_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"

ECG = 0
ACC = 2
START_ECG = bytes([2, ECG, 0, 1, 0x82, 0, 1, 1, 0x0E, 0])     # 130 Hz (0x0082), 14 bit resolution
ACC_RATES = (25, 50, 100, 200)                                 # what the H10 offers
ACC_RANGES = (2, 4, 8)                                         # g


def start_acc(rate_hz, range_g):
    """Start command for ACC: settings sample rate (0), resolution 16 bit (1), range (2), each [setting, 1, uint16 LE]."""
    if rate_hz not in ACC_RATES or range_g not in ACC_RANGES:
        raise ValueError(f"H10 ACC: rate {ACC_RATES} Hz, range {ACC_RANGES} g")
    return bytes([2, ACC, 0, 1, rate_hz, 0, 1, 1, 16, 0, 2, 1, range_g, 0])
STATUS_OK = (0, 6)                                             # 6 = already in that state
CTRL_REPLY = 0xF0


def parse_ecg(b: bytes):
    """-> (last_ns, [microvolt ints]). Raises ValueError on anything that is not an uncompressed ECG frame."""
    if len(b) < 10:
        raise ValueError(f"short PMD frame ({len(b)} bytes)")
    if b[0] != ECG:
        raise ValueError(f"not an ECG frame (type {b[0]})")
    if b[9] != 0:
        raise ValueError(f"unexpected ECG frame type {b[9]}")
    if (len(b) - 10) % 3:
        raise ValueError(f"ECG payload of {len(b) - 10} bytes is not a multiple of 3")
    (last_ns,) = struct.unpack_from("<Q", b, 1)
    out = []
    for i in range(10, len(b), 3):
        v = b[i] | b[i + 1] << 8 | b[i + 2] << 16
        out.append(v - 0x1000000 if v & 0x800000 else v)
    return last_ns, out


def parse_acc(b: bytes):
    """-> (last_ns, [(x, y, z) milli-g ...]). Raises ValueError on anything that is not an uncompressed ACC frame."""
    if len(b) < 10:
        raise ValueError(f"short PMD frame ({len(b)} bytes)")
    if b[0] != ACC:
        raise ValueError(f"not an ACC frame (type {b[0]})")
    if b[9] not in (0, 1, 2):
        raise ValueError(f"unexpected ACC frame type {b[9]}")
    size = b[9] + 1                                            # bytes per axis
    if (len(b) - 10) % (3 * size):
        raise ValueError(f"ACC payload of {len(b) - 10} bytes is not a multiple of {3 * size}")
    (last_ns,) = struct.unpack_from("<Q", b, 1)
    vals = [int.from_bytes(b[i:i + size], "little", signed=True) for i in range(10, len(b), size)]
    return last_ns, [tuple(vals[k:k + 3]) for k in range(0, len(vals), 3)]


def parse_ctrl(b: bytes):
    """Control point indication -> (opcode, type, status), or None if it is not a command reply."""
    if len(b) < 4 or b[0] != CTRL_REPLY:
        return None
    return b[1], b[2], b[3]


def parse_hr(b: bytes):
    """Standard Heart Rate Measurement -> (bpm, rr_ms list, contact True|False|None).
    RR comes in 1/1024 s; contact is only reported when the strap says it supports it."""
    if len(b) < 2:
        raise ValueError("short heart rate frame")
    f = b[0]
    i = 1
    if f & 1:
        (bpm,) = struct.unpack_from("<H", b, i)
        i += 2
    else:
        bpm = b[i]
        i += 1
    if f & 8:
        i += 2                                                 # energy expended
    rr = []
    if f & 16:
        while i + 2 <= len(b):
            rr.append(struct.unpack_from("<H", b, i)[0] * 1000 / 1024)
            i += 2
    contact = bool(f & 2) if f & 4 else None
    return bpm, rr, contact
