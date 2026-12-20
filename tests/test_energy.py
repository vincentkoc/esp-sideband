import unittest
import numpy as np
from wavedeck import cap20, energy


def tone(bin_number, dc=0):
    t = np.arange(512)
    y = np.where(t < 256, 8, 128) * np.exp(2j*np.pi*t*bin_number/256)
    return cap20.encode(np.round(y) + dc)


class EnergyTest(unittest.TestCase):
    def test_level_and_offset(self):
        for b in (8, -8):
            levels, clipped = energy.measure(tone(b, 60))
            self.assertEqual(clipped, 0)
            self.assertAlmostEqual(levels[1], -12.04, delta=.1)
            self.assertLess(max(energy.measure(tone(b * 4))[0]), -55)

    def test_grid(self):
        r = energy.summarize((mhz, tone(8)) for mhz in energy.CENTERS)
        self.assertEqual(len(list(energy.bars(r))), 16)
        self.assertEqual(r['channels'][-1]['channel'], 26)
        self.assertEqual(r['channels'][0]['elevated_pct'], 50)

    def test_bad_data(self):
        with self.assertRaises(ValueError):
            energy.measure(bytes(640))
        with self.assertRaises(ValueError):
            energy.summarize([(2405, tone(8))])
        flat = cap20.encode([511, -511] * 128)
        self.assertEqual(energy.measure(flat), ([], 1))


class SweepProtocol(unittest.TestCase):
    def test_bad_crc_releases(self):
        from unittest.mock import Mock
        from wavedeck import sweep
        s = Mock()
        replies = []
        gen = sweep.capture(s, 1, {})
        s.readline.side_effect = lambda n: (s.write.call_args.args[0] if s.write.call_args.args[0].startswith(b'SYNC') else replies.pop(0))
        replies.extend([b'C6SDR 6 burst 16380\n', sweep.REVISION.encode()+b'\n',
                        b'LIMITS {"gain":[0,80,1]}\n'] + [b'OK\n'] * 5 +
                       [b'DATA 16380 0 15\n', b'OK\n'])
        s.read.return_value = bytes(40950)
        with self.assertRaisesRegex(ValueError, 'damaged burst'):
            next(gen)
        s.write.assert_called_with(b'RELEASE\n')
