"""Wire formats against hand-built frames (byte layouts from Polar's BLE SDK documentation)."""
import struct
import unittest

from ecglive import pmd


def ecg_frame(last_ns, samples, typ=0, frame_type=0):
    body = b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in samples)
    return bytes([typ]) + struct.pack("<Q", last_ns) + bytes([frame_type]) + body


class EcgTest(unittest.TestCase):
    def test_values_and_timestamp(self):
        last_ns, s = pmd.parse_ecg(ecg_frame(123456789012, [0, 1, -1, 8388607, -8388608, 1500, -320]))
        self.assertEqual(last_ns, 123456789012)
        self.assertEqual(s, [0, 1, -1, 8388607, -8388608, 1500, -320])

    def test_hex_layout(self):
        # hand-written hex in the H10 layout: type 0, 8-byte timestamp, frame type 0, three samples -36, -33, -30 uV
        raw = bytes.fromhex("00" + "ea3d0db53e2f0000" + "00" + "dcffff" + "dfffff" + "e2ffff")
        last_ns, s = pmd.parse_ecg(raw)
        self.assertEqual(s, [-36, -33, -30])
        self.assertEqual(last_ns, int.from_bytes(bytes.fromhex("ea3d0db53e2f0000"), "little"))

    def test_rejects_bad_frames(self):
        for bad in (b"\x00" * 5, ecg_frame(1, [1], typ=2), ecg_frame(1, [1], frame_type=0x80), ecg_frame(1, [1]) + b"\x00"):
            with self.assertRaises(ValueError):
                pmd.parse_ecg(bad)


class AccTest(unittest.TestCase):
    def test_start_command_matches_polar_example(self):
        # Polar BLE SDK example for the H10: 200 Hz, 16 bit, 8 g
        self.assertEqual(pmd.start_acc(200, 8).hex(" "), "02 02 00 01 c8 00 01 01 10 00 02 01 08 00")
        self.assertEqual(pmd.start_acc(50, 8)[4], 50)
        for bad in ((30, 8), (50, 16)):
            with self.assertRaises(ValueError):
                pmd.start_acc(*bad)

    def test_16_bit_samples(self):
        body = b"".join(v.to_bytes(2, "little", signed=True) for v in (12, -1003, 250, -7, -998, 260))
        frame = bytes([2]) + struct.pack("<Q", 123456789) + bytes([1]) + body
        self.assertEqual(pmd.parse_acc(frame), (123456789, [(12, -1003, 250), (-7, -998, 260)]))

    def test_8_and_24_bit_samples(self):
        f8 = bytes([2]) + struct.pack("<Q", 1) + bytes([0]) + bytes([5, 0xFB, 0x7F])
        self.assertEqual(pmd.parse_acc(f8)[1], [(5, -5, 127)])
        f24 = bytes([2]) + struct.pack("<Q", 1) + bytes([2]) + b"".join(v.to_bytes(3, "little", signed=True) for v in (1, -2, 300000))
        self.assertEqual(pmd.parse_acc(f24)[1], [(1, -2, 300000)])

    def test_rejects_bad_frames(self):
        head = bytes([2]) + struct.pack("<Q", 1)
        for bad in (b"\x02\x00", bytes([0]) + head[1:] + b"\x01" + bytes(6), head + b"\x81" + bytes(6), head + b"\x01" + bytes(5)):
            with self.assertRaises(ValueError):
                pmd.parse_acc(bad)


class CtrlTest(unittest.TestCase):
    def test_reply(self):
        self.assertEqual(pmd.parse_ctrl(bytes([0xF0, 2, 0, 0, 0])), (2, 0, 0))
        self.assertIsNone(pmd.parse_ctrl(bytes([0x0F, 2, 0, 0])))
        self.assertIsNone(pmd.parse_ctrl(bytes([0xF0, 2])))


class HrTest(unittest.TestCase):
    def test_uint8_with_rr_and_contact(self):
        # flags: rr present (16), contact supported (4) + detected (2)
        bpm, rr, contact = pmd.parse_hr(bytes([16 | 4 | 2, 72]) + struct.pack("<HH", 1024, 512))
        self.assertEqual((bpm, contact), (72, True))
        self.assertEqual(rr, [1000.0, 500.0])

    def test_uint16_no_contact_support(self):
        bpm, rr, contact = pmd.parse_hr(bytes([1]) + struct.pack("<H", 300))
        self.assertEqual((bpm, rr, contact), (300, [], None))

    def test_contact_lost(self):
        self.assertFalse(pmd.parse_hr(bytes([4, 60]))[2])

    def test_short(self):
        with self.assertRaises(ValueError):
            pmd.parse_hr(b"\x00")


if __name__ == "__main__":
    unittest.main()
