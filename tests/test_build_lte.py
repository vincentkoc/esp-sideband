import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import build_lte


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
        for count in (0, 2):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, 'exactly one'):
                build_lte.adapt(build_lte.EDITS[0][0] * count)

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
