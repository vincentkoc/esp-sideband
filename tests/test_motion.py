import tempfile
import unittest
from pathlib import Path

import numpy as np

from esp_sideband import cap20, motion, wifi_csi


def packet(index, shift=0, gain=1, mac='02:00:00:00:00:01'):
    iq = [index % 127, 3, 0, 0] + [gain * 8, 0, 0, gain * (8 + shift)] * 31
    return f'CSI_DATA,{index},{mac},-45,1,-91,0,0,6,{(2**32 - 20000 + index * 10000) % 2**32},96,1,128,1,"{iq}"\n'


class MotionTest(unittest.TestCase):
    def test_synthetic_walks(self):
        d = motion.Detector()
        for i in range(3300):
            r = d.feed(*motion.parse(packet(i, 8 if i >= 1300 and i % 100 < 10 else 0, 1 + i % 3)))
            if i == 1200:
                self.assertEqual(r['events'], 0)
        self.assertEqual(r['events'], 20)
        self.assertNotIn(':', motion.graph(r))
        s = d.summary()
        self.assertEqual(s['events'], 20)
        self.assertEqual(len(s['event_times_ms']), 20)
        self.assertGreater(s['monitored_s'], 20.0)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'motion.png'
            motion.plot_trace(d, out)
            self.assertTrue(out.read_bytes().startswith(b'\x89PNG'))
            with self.assertRaises(FileExistsError):
                motion.plot_trace(d, out)

    def test_auto_lock_ignores_other_macs(self):
        filt = motion.LinkFilter(lock_packets=20)
        d = motion.Detector()
        last = None
        for i in range(1500):
            # Interleave an occasional stray AP packet with the dominant link.
            if i % 7 == 0:
                for item in filt.feed(*motion.parse(packet(i, mac='02:00:00:00:00:99'))):
                    last = d.feed(*item) or last
            for item in filt.feed(*motion.parse(packet(i, shift=8 if 1300 <= i < 1310 else 0))):
                last = d.feed(*item) or last
        self.assertIsNotNone(last)
        self.assertEqual(last['events'], 1)
        self.assertGreater(filt.dropped, 100)
        # Summary never exposes MAC addresses.
        self.assertNotIn('02:00', str(d.summary()))

    def test_dropout_and_source_change(self):
        d = motion.Detector()
        for i in range(1200):
            d.feed(*motion.parse(packet(i)))
        self.assertIsNone(d.feed(*motion.parse(packet(1400, 6))))
        with self.assertRaises(ValueError):
            d.feed(*motion.parse(packet(1401).replace('00:01', '00:02')))
        with self.assertRaises(ValueError):
            d.feed(*motion.parse(packet(1400)))

    def test_malformed(self):
        self.assertIsNone(motion.parse('boot'))
        for line in [packet(1).replace(',128,', ',64,'), packet(1, gain=0), 'CSI_DATA,0']:
            with self.assertRaises(ValueError):
                motion.parse(line)


class WifiCsiTest(unittest.TestCase):
    def test_extracts_multipath_csi_and_cfo(self):
        taps = np.array([1.0, 0.35 - 0.25j, -0.2 + 0.15j, 0.1j])
        raw = wifi_csi.synthesize_ltf_burst(taps, cfo_hz=12_500.0, snr_db=22.0, offset_20m=420, seed=7)
        res = wifi_csi.extract_ltf_csi(raw, sample_rate=40_000_000)
        self.assertIsNotNone(res)
        self.assertAlmostEqual(res['cfo_hz'], 12_500.0, delta=600.0)
        self.assertGreater(res['snr_db'], 14.0)
        self.assertGreater(res['cir_peak_ratio'], 10.0)
        h_true = np.fft.fft(taps, 64)[wifi_csi.ACTIVE_BINS]
        amp_true = np.abs(h_true) / np.linalg.norm(np.abs(h_true))
        corr = float(np.dot(amp_true, np.array(res['amplitudes'])))
        self.assertGreater(corr, 0.985)

    def test_rejects_noise_bursts(self):
        rng = np.random.default_rng(42)
        for _ in range(25):
            iq = rng.integers(-120, 121, 16380) + 1j * rng.integers(-120, 121, 16380)
            self.assertIsNone(wifi_csi.extract_ltf_csi(cap20.encode(iq), sample_rate=40_000_000))
