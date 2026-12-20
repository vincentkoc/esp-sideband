import math
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from esp_sideband import cap20, sdr


class Cap20(unittest.TestCase):
    def test_published_bit_layout(self):
        # 0x7fe00 = I:-512, -Q:511; 0x801ff = I:511, -Q:-512.
        expected = [-512 - 511j, 511 + 512j]
        raw = bytes.fromhex("00 fe f7 1f 80")
        self.assertEqual(cap20.decode(raw), expected)
        self.assertEqual(cap20.encode(expected), raw)
        self.assertEqual(cap20.decode(bytes.fromhex("00 fe 07")), expected[:1])

    def test_reject_bad_lengths_and_codes(self):
        for raw in (b"", b"x", b"xx", b"xxxx", b"x" * 6):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                cap20.decode(raw)
        for sample in (512, -513, -512j, 513j, 0.25j):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                cap20.encode([sample])

    def test_framed_crc_length_and_header(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "demo.cap20")
            payload = b"\x01\x00\x00"
            header = f"DATA 1 {zlib.crc32(payload):08x} 42\r\n".encode()
            path.write_bytes(header + payload)
            self.assertEqual(cap20.read_burst(path, True), [1])
            for invalid in (
                header + b"bad",
                header.replace(b"DATA 1", b"DATA 2") + payload,
                header.lower() + payload,
                header + payload + b"\0",
            ):
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    cap20.read_burst(path, True)

    def test_waterfall_frequency_time_and_level(self):
        rate, size = 8192, 128
        samples = cap20.decode(cap20.encode(cap20.demo_tone()))
        freq, power = sdr.spectra(samples, rate, size)
        np.testing.assert_equal(freq[power.argmax(axis=1)], [1024] * 16 + [-2048] * 16)
        self.assertAlmostEqual(10 * math.log10(power[0].max()), 20 * math.log10(320 / 512), places=1)

    def test_invalid_plot(self):
        for rate, size in ((0, 8), (math.nan, 8), (10, 3), (10, 32)):
            with self.assertRaises(ValueError):
                sdr.spectra([0] * 16, rate, size)
