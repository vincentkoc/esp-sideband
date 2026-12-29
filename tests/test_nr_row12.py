import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from esp_sideband import nr
from tools import build_nr_row12


class Row12Test(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / 'external'

    def test_requires_broadcast(self):
        with self.assertRaisesRegex(ValueError, '--broadcast'):
            nr.replay(self.root / 'absent', self.root, 15, 0, row12_dir=self.output)

    def test_unpinned_input_and_changed_output_rejected(self):
        stock = self.root / 'decoders' / 'nr'
        stock.mkdir(parents=True)
        (stock / 'pdsch.py').write_text(build_nr_row12.OLD)
        with self.assertRaisesRegex(ValueError, 'unexpected pdsch'):
            build_nr_row12.build(self.root, self.output)
        self.assertFalse(self.output.exists())
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            nr._row12_build(stock, stock)

    @unittest.skipUnless(os.getenv('SIDEBAND_OBSERVATORY'), 'requires pinned Observatory')
    def test_allocation_table_and_dependencies(self):
        obs = Path(os.environ['SIDEBAND_OBSERVATORY']).resolve()
        stock = obs / 'decoders' / 'nr'
        source = (stock / 'pdsch.py').read_bytes()
        build_nr_row12.build(obs, self.output)
        self.assertEqual(source, (stock / 'pdsch.py').read_bytes())
        with self.assertRaises(FileExistsError):
            build_nr_row12.build(obs, self.output)
        self.assertEqual(nr._row12_build(self.output, stock), self.output.resolve())
        # Exercise the actual external allocation function, not a local copy of the table.
        subprocess.run(
            [
                sys.executable,
                '-B',
                '-c',
                '''
import unittest
from pdsch import alloc
case = unittest.TestCase()
grant = dict(time=11, si=0, reserved=0, mcs=0, rbs=30, interleaved=0)
for pos in (2, 3):
    a = alloc(grant, pos)
    case.assertEqual(a['dmrs'], [pos, 7, 11])
    case.assertEqual(a['data'], [i for i in range(1, 14) if i not in (pos, 7, 11)])
    case.assertEqual((a['tbs'], a['E']), (848, 7200))
    for change in [dict(si=1), dict(reserved=1), dict(interleaved=1), dict(mcs=10)]:
        case.assertRaises(ValueError, alloc, grant | change, pos)
    for index in range(16):
        if index < 5:
            alloc(grant | dict(time=index), pos)
        elif index != 11:
            case.assertRaises(ValueError, alloc, grant | dict(time=index), pos)
''',
            ],
            cwd=self.output,
            check=True,
            timeout=20,
        )
        (self.output / 'type0.py').write_text('')
        with self.assertRaisesRegex(ValueError, 'type0.py'):
            nr._row12_build(self.output, stock)
