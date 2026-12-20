import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from esp_sideband import adsb


class ADSB(unittest.TestCase):
    def test_synthetic_vector_and_polynomial(self):
        # Independent bit-at-a-time LFSR over the eleven data bytes.
        crc = 0
        for byte in adsb.LAB_FRAME[:-3]:
            crc ^= byte << 16
            for _ in range(8):
                crc = ((crc << 1) ^ (0xFFF409 if crc & 0x800000 else 0)) & 0xFFFFFF
        self.assertEqual(adsb.LAB_FRAME[-3:], crc.to_bytes(3, "big"))
        self.assertEqual(adsb.inspect_frame(adsb.LAB_FRAME), {"df": 17, "type_code": 1, "crc": "ok"})

    def test_crc_df_and_length(self):
        for bit in range(112):
            damaged = int.from_bytes(adsb.LAB_FRAME, "big") ^ (1 << bit)
            with self.assertRaises(ValueError):
                adsb.inspect_frame(damaged.to_bytes(14, "big"))
        for frame in (bytes(14), adsb.LAB_FRAME[:7]):
            with self.assertRaises(ValueError):
                adsb.inspect_frame(frame)

    def test_noisy_multiframe_and_last_possible_offset(self):
        samples = adsb.lab_iq() * 2
        noisy = [s * 1j + complex(i % 3 - 1, i % 5 - 2) for i, s in enumerate(samples[:-8])]
        self.assertEqual([f["sample"] for f in adsb.decode_iq(noisy)], [11, 270])

    def test_iq_rejections(self):
        valid = adsb.lab_iq()[11:-8]
        for index in (0, 1, 16):
            bad = valid[:]
            bad[index] = 0 if bad[index] else 70 + 40j
            self.assertFalse(adsb.decode_iq(bad))
        bad_crc = valid[:]
        bad_crc[-2:] = reversed(bad_crc[-2:])
        for bad in (bad_crc, valid[:-1], [0j] * 300):
            self.assertFalse(adsb.decode_iq(bad))

    def test_external_unsigned_iq_file(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "demo.cu8")
            raw = bytearray()
            for sample in adsb.lab_iq():
                raw.extend((128 + int(sample.real), 128 + int(sample.imag)))
            path.write_bytes(raw)
            self.assertEqual(adsb.decode_iq(adsb.read_cu8(path))[0]["sample"], 11)
            path.write_bytes(raw[:-1])
            with self.assertRaises(ValueError):
                adsb.read_cu8(path)
