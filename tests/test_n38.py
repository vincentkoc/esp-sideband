import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from test_nr import frame

from esp_sideband import nr
from tools import build_n38


def synthetic_sync(offset_khz, *, primary_only=False):
    """TS 38.211 7.4.2: only PSS/SSS for test PCI 0, no PBCH or data."""

    def sequence(seed, tap):
        for i in range(120):
            seed.append(seed[i] ^ seed[i + tap])
        return 1 - 2 * np.array(seed)

    pss = sequence([0, 1, 1, 0, 1, 1, 1], 4)
    sss = sequence([1] + [0] * 6, 4) * sequence([1] + [0] * 6, 1)
    times = np.arange(16380) / 16e6
    signal = np.zeros(len(times), dtype=complex)
    for symbol, seq in [(0, pss), (2, sss)]:
        if primary_only and symbol == 2:
            continue
        t = times - 0.0002 - symbol * (1 + 144 / 2048) / 30000
        active = (t >= -144 / 2048 / 30000) & (t < 1 / 30000)
        phase = 30000 * np.outer(t[active], np.arange(-64, 63))
        signal[active] = np.exp(2j * np.pi * phase) @ seq / np.sqrt(127)
        # TS 38.211 5.4: compensate carrier phase at each useful symbol start.
        start = 0.0002 + symbol * (1 + 144 / 2048) / 30000
        signal[active] *= np.exp(-2j * np.pi * (2590e6 + offset_khz * 1000) * start)
    signal *= 4 * np.exp(2j * np.pi * offset_khz * 1000 * times)
    rng = np.random.default_rng(38)

    def nibble(x):
        return np.rint(x + rng.normal(size=len(x))).clip(-8, 7).astype(np.int8) & 15

    for i in range(20):
        packed = nibble(signal.real) | (nibble(-signal.imag) << 4)
        yield frame(2590, i * 3200000, packed.tobytes())


class N38Test(unittest.TestCase):
    def test_raster(self):
        raster = nr._n38_raster(2590)
        self.assertEqual((len(raster), raster[0], raster[-1]), (26, 2584.95, 2594.65))
        self.assertEqual(nr._n38_raster(2140), [])
        self.assertEqual(len({f for lo in range(2570, 2621) for f in nr._n38_raster(lo)}), 102)

    def test_reject_incomplete_or_wrong_raster(self):
        for points, cells in [(9, []), (26, [{'fc_mhz': 2590.0}])]:
            response = dict(
                mode='nr', lo_mhz=2590, snapshots=20, scs_khz=30, raster_points=points, cells=cells
            )
            with (
                patch.object(nr, '_run', return_value=json.dumps(response)),
                self.assertRaisesRegex(ValueError, 'raster'),
            ):
                nr._cells([], 'nr', 2590, 20, 30, raster=nr._n38_raster(2590))

    def test_invalid_options_never_run_decoder(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(nr, '_run') as run:
            root = Path(temp)
            path = root / 'sync.bin'
            path.write_bytes(frame(2590) * 20)
            for scs, binary, digest in [
                (15, path, 'bad'),
                (30, None, 'bad'),
                (30, path, None),
                (30, path, 'bad'),
            ]:
                with self.assertRaises(ValueError):
                    nr.replay(path, root, scs, 0, n38_sync=binary, sha256=digest)
            run.assert_not_called()

    @unittest.skipUnless(os.getenv('SIDEBAND_OBSERVATORY'), 'requires pinned Observatory and C compiler')
    def test_extra_positions(self):
        obs = Path(os.environ['SIDEBAND_OBSERVATORY']).resolve()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            digest = build_n38.build(obs, root / 'decoder')
            binary = root / 'decoder/nr_sync_n38'
            for offset in (-350, -150):
                with self.subTest(offset=offset):
                    path = root / f'{offset}.bin'
                    path.write_bytes(b''.join(synthetic_sync(offset)))
                    result = nr.replay(path, obs, 30, 0, n38_sync=binary, sha256=digest)
                    self.assertEqual((result['raster_points'], result['sss']), (26, 1))
                    wrong = subprocess.check_output([binary, path, '2590', '0', '30'], env={'NR_CTL': '1'})
                    self.assertEqual(json.loads(wrong)['cells'], [])

            # A real PSS without a usable SSS must remain distinguishable from no sync.
            primary = root / 'primary.bin'
            primary.write_bytes(b''.join(synthetic_sync(-250, primary_only=True)))
            result = nr.replay(primary, obs, 30, 0, n38_sync=binary, sha256=digest)
            self.assertEqual((result['pss_only'], result['sss']), (1, 0))
