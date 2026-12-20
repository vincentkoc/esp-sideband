import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from esp_sideband import cap20, energy, sweep


def tone(bin_number, dc=0, amp_hi=128):
    t = np.arange(512)
    y = np.where(t < 256, 8, amp_hi) * np.exp(2j * np.pi * t * bin_number / 256)
    return cap20.encode(np.round(y) + dc)


def burst(seed, clipped=False):
    rng = np.random.default_rng(seed)
    if clipped:
        iq = rng.integers(-511, 512, 16380) + 1j * rng.integers(-511, 512, 16380)
        iq[10] = 511 + 0j
    else:
        iq = rng.integers(-80, 81, 16380) + 1j * rng.integers(-80, 81, 16380)
    return cap20.encode(iq)


class EnergyTest(unittest.TestCase):
    def test_comparison_aligns_reordered_channels_and_rejects_grid_drift(self):
        base = energy.summarize((mhz, tone(8)) for mhz in energy.CENTERS)
        active = {"channels": list(reversed(base["channels"]))}
        self.assertEqual(energy._aligned_channels(base, active), base["channels"])
        for bad in ({"channel": 11}, {"mhz": 2405}):
            invalid = {"channels": [{**active["channels"][0], **bad}, *active["channels"][1:]]}
            with self.assertRaisesRegex(ValueError, "channel grids"):
                energy.compare(base, invalid)
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "map.png"
                with self.assertRaisesRegex(ValueError, "channel grids"):
                    energy.plot(base, out, compare_report=invalid)
                self.assertFalse(out.exists())

    def test_level_and_offset(self):
        for b in (8, -8):
            levels, clipped = energy.measure(tone(b, 60))
            self.assertEqual(clipped, 0)
            self.assertAlmostEqual(levels[1], -12.04, delta=0.1)
            self.assertLess(max(energy.measure(tone(b * 4))[0]), -55)

    def test_grid(self):
        r = energy.summarize((mhz, tone(8)) for mhz in energy.CENTERS)
        self.assertEqual(len(list(energy.bars(r))), 16)
        self.assertEqual(r['channels'][-1]['channel'], 26)
        self.assertEqual(r['channels'][0]['elevated_pct'], 50)
        self.assertEqual(r['channels'][0]['wifi'], 'WiFi 1')
        self.assertEqual(r['channels'][0]['clipped_pct'], 0.0)

    def test_compare_and_plot(self):
        base = {'gain_index': 43, **energy.summarize((mhz, tone(8, amp_hi=64)) for mhz in energy.CENTERS)}
        active = {
            'gain_index': 43,
            **energy.summarize((mhz, tone(8, amp_hi=256 if mhz == 2465 else 64)) for mhz in energy.CENTERS),
        }
        diff = energy.compare(base, active)
        self.assertTrue(diff['gain_match'])
        ch23 = [r for r in diff['channels'] if r['channel'] == 23][0]
        self.assertGreater(ch23['delta_p95_db'], 10.0)
        self.assertEqual(len(list(energy.compare_bars(diff))), 16)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'map.png'
            energy.plot(base, out, compare_report=active)
            self.assertTrue(out.read_bytes().startswith(b'\x89PNG'))
            with self.assertRaises(FileExistsError):
                energy.plot(base, out)

    def test_bad_data(self):
        with self.assertRaises(ValueError):
            energy.measure(bytes(640))
        with self.assertRaises(ValueError):
            energy.summarize([(2405, tone(8))])
        flat = cap20.encode([511, -511] * 128)
        self.assertEqual(energy.measure(flat), ([], 1))


class SweepProtocol(unittest.TestCase):
    def test_bad_crc_releases(self):
        s = Mock()
        replies = []
        gen = sweep.capture(s, 1, {})
        s.readline.side_effect = lambda n: (
            s.write.call_args.args[0] if s.write.call_args.args[0].startswith(b'SYNC') else replies.pop(0)
        )
        replies.extend(
            [b'C6SDR 6 burst 16380\n', sweep.REVISION.encode() + b'\n', b'LIMITS {"gain":[0,80,1]}\n']
            + [b'OK\n'] * 5
            + [b'DATA 16380 0 15\n', b'OK\n']
        )
        s.read.return_value = bytes(40950)
        with self.assertRaisesRegex(ValueError, 'damaged burst'):
            next(gen)
        s.write.assert_called_with(b'RELEASE\n')

    def test_auto_gain_steps_down_until_unclipped(self):
        s = Mock()
        state = {'gain': None, 'seq': 0, 'last_raw': None}

        def write(cmd):
            if cmd.startswith(b'GAIN MANUAL '):
                state['gain'] = int(cmd.split()[2])

        def readline(n):
            cmd = s.write.call_args.args[0]
            if cmd.startswith(b'SYNC'):
                return cmd
            if cmd == b'INFO\n':
                return b'C6SDR 6 burst 16380\n'
            if cmd == b'VERSION?\n':
                return sweep.REVISION.encode() + b'\n'
            if cmd == b'LIMITS?\n':
                return b'LIMITS {"gain":[0,80,1]}\n'
            if cmd.startswith(b'CAP20'):
                state['seq'] += 1
                raw = burst(state['seq'], clipped=(state['gain'] > 55))
                state['last_raw'] = raw
                return f'DATA 16380 {zlib.crc32(raw):08x} 1\n'.encode()
            return b'OK\n'

        s.write.side_effect = write
        s.readline.side_effect = readline
        s.read.side_effect = lambda n: state['last_raw']
        settings = {}
        out = list(sweep.capture(s, 1, settings, auto_gain=True))
        self.assertEqual(len(out), 16)
        self.assertTrue(settings['auto_gain'])
        self.assertEqual(settings['gain_index'], 52)
        self.assertEqual([h['gain_index'] for h in settings['probe_history']], [60, 52])
        self.assertGreater(settings['probe_history'][0]['clipped'], 0)
        self.assertEqual(settings['probe_history'][1]['clipped'], 0)

    def test_explicit_gain_bounds(self):
        s = Mock()
        replies = [
            b'C6SDR 6 burst 16380\n',
            sweep.REVISION.encode() + b'\n',
            b'LIMITS {"gain":[10,70,2]}\n',
            b'OK\n',
        ]
        s.readline.side_effect = lambda n: (
            s.write.call_args.args[0] if s.write.call_args.args[0].startswith(b'SYNC') else replies.pop(0)
        )
        with self.assertRaisesRegex(ValueError, 'outside receiver limits'):
            next(sweep.capture(s, 1, {}, gain=11))
        s.write.assert_called_with(b'RELEASE\n')
