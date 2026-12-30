import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from esp_sideband import lte
from tools import build_lte, make_lte_tdd


class DecoderBuild(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / 'new build'

    def test_source_mismatch_precedes_compile(self):
        sources = self.root / 'decoders'
        sources.mkdir()
        (sources / 'tower_sib1.c').write_bytes(b'changed')
        with patch.object(subprocess, 'run') as compiler, self.assertRaisesRegex(ValueError, 'SHA-256'):
            build_lte.build(self.root, self.output)
        compiler.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_reject_missing_or_ambiguous_edits(self):
        for edits in (build_lte.EDITS, build_lte.HEADER_EDITS):
            for count in (0, 2):
                with (
                    self.subTest(edit=edits[0][0], count=count),
                    self.assertRaisesRegex(ValueError, 'exactly one'),
                ):
                    build_lte.adapt(edits[0][0] * count, edits)

    @unittest.skipUnless(os.getenv('SIDEBAND_OBSERVATORY'), 'requires pinned Observatory and C compiler')
    def test_public_fdd_control(self):
        obs = Path(os.environ['SIDEBAND_OBSERVATORY']).resolve()
        command = [sys.executable, build_lte.__file__, obs, self.output]
        digest = subprocess.check_output(command, text=True).strip()
        decoder = self.output / 'tower_sib1'
        self.assertEqual(digest, hashlib.sha256(decoder.read_bytes()).hexdigest())
        with self.assertRaises(FileExistsError):
            build_lte.build(obs, self.output)
        for mode in (0, 1):
            with self.subTest(tdd=mode):
                result = subprocess.check_output(
                    [decoder, obs / 'samples/lte_2140.bin', '2140', '2.5'], env={'TDD': str(mode)}, timeout=30
                )
                decoded = [c['plmns'] for c in json.loads(result)['cells'] if c.get('raw_hex')]
                self.assertEqual(decoded, [] if mode else [['001-01']])
        summary = lte.replay(obs / 'samples/lte_2140.bin', decoder, digest, 2.5, mode='fdd')
        self.assertEqual(summary['mode'], 'lte-fdd')
        self.assertEqual(summary['networks'], [{'plmn': '001-01', 'band': 4}])

    def test_reject_modified_generator_or_existing_capture(self):
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            make_lte_tdd.generator(b'changed')
        self.output.write_bytes(b'preserve')
        with self.assertRaises(FileExistsError):
            make_lte_tdd.generate(self.root, self.output)
        self.assertEqual(self.output.read_bytes(), b'preserve')

    @unittest.skipUnless(os.getenv('SIDEBAND_OBSERVATORY'), 'requires pinned Observatory and C compiler')
    def test_synthetic_tdd_with_unaligned_grant(self):
        obs = Path(os.environ['SIDEBAND_OBSERVATORY']).resolve()
        digest = build_lte.build(obs, self.output)
        decoder = self.output / 'tower_sib1'
        fixture = self.root / 'synthetic TDD.bin'
        make_lte_tdd.generate(obs, fixture)
        summary = lte.replay(fixture, decoder, digest)
        self.assertEqual(summary['networks'], [{'plmn': '001-01', 'band': 40}])
        self.assertEqual(summary['snapshots'], 64)
        self.assertAlmostEqual(summary['ppm'], 2.5, delta=0.2)

        # Only the second record of each group touches even-frame subframe 5.
        # Drop all those windows without changing any remaining samples or timestamps.
        data = fixture.read_bytes()
        size, remainder = divmod(len(data), 64)
        self.assertEqual(remainder, 0)
        control = self.root / 'without-sib1.bin'
        control.write_bytes(b''.join(data[i * size : (i + 1) * size] for i in range(64) if i % 4 != 1))
        cells = lte._decode(control, decoder, digest, 2350, 48, 2.5)
        self.assertEqual(len(cells), 1)
        self.assertEqual(cells[0]['rb'], 50)
        self.assertEqual(cells[0]['sib1_subframes_touched'], 0)
        self.assertIsNone(cells[0]['raw_hex'])
