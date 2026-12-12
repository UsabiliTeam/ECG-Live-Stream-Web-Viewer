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
