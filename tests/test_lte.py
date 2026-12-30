import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_nr import frame

from esp_sideband import __main__ as cli
from esp_sideband import console, lte

# Synthetic UPER message: test PLMN 001-01, band 40, TDD 2/7, no real area or cell.
SIB = '5040040300000000000c0270002700000000'
CELL = dict(fc_mhz=2350.0, plmns=['001-01'], tbs=144, raw_hex=SIB, tac=1234, cell_id_hex='private')


class LTEReplay(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.path = root / 'private capture.bin'
        self.path.write_bytes(b''.join(frame(lo=2350, tick=i * 32000000) for i in range(20)))
        self.binary = root / 'decoder'
        self.binary.write_bytes(b'test')
        self.sha = hashlib.sha256(b'test').hexdigest()
        self.response = dict(
            mode='tower_sib1', lo_mhz=2350, snapshots=20, cells=[CELL, CELL, {'raw_hex': None}]
        )
        mock = patch.object(lte.subprocess, 'run')
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def replay(self):
        self.run.return_value.stdout = json.dumps(self.response).encode()
        return lte.replay(self.path, self.binary, self.sha, -1.0)

    def test_cli_auto_and_console_only_keep_public_network(self):
        self.run.return_value.stdout = json.dumps(self.response).encode()
        output = io.StringIO()
        with patch('esp_sideband.nr_clock.estimate_ppm', return_value=-2.3), redirect_stdout(output):
            cli.main(['lte-replay', str(self.path), '--decoder', str(self.binary), '--sha256', self.sha])
        self.assertEqual(self.run.call_args.args[0], [self.binary, self.path, '2350', '-2.3'])
        self.assertEqual(self.run.call_args.kwargs['env'], {'TDD': '1'})
        result = json.loads(output.getvalue())
        self.assertEqual(
            result, dict(mode='lte-tdd', snapshots=20, ppm=-2.3, networks=[dict(plmn='001-01', band=40)])
        )
        result['networks'][0]['name'] = 'private'
        event = console.ConsoleState(lte_summary=result).snapshot()['feed'][0]
        self.assertEqual((event['band'], event['freq'], event['tag']), ('LTE TDD', 'Band 40', 'REPLAY'))
        self.assertIn('001-01', event['metric'])
        self.assertNotIn('private', str(event))

    def test_no_sib_is_not_a_network(self):
        self.response['cells'] = [{'raw_hex': None}, {'sib1': 'unsupported'}]
        self.assertIn('No SIB1', lte.feed_events(self.replay())[0])

    def test_reject_invalid_or_disagreeing_results(self):
        for fields in [
            dict(tbs=16),
            dict(raw_hex=SIB[:-1] + '1'),
            dict(raw_hex='ff' * 18),
            dict(plmns=['001-02']),
            dict(fc_mhz=2359),
            dict(raw_hex='not hex'),
        ]:
            self.response['cells'] = [CELL | fields]
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.replay()
        self.response['cells'] = []
        self.response['snapshots'] = 19
        with self.assertRaises(ValueError):
            self.replay()

    def test_reject_bad_capture_or_decoder_before_execution(self):
        with self.assertRaises(ValueError):
            lte.replay(self.path, self.binary, '0' * 64, 0)
        self.path.write_bytes(frame() * 401)
        with self.assertRaises(ValueError):
            self.replay()
        self.path.write_bytes(frame() * 20 + b'F')
        with self.assertRaises(ValueError):
            self.replay()
        self.run.assert_not_called()

    def test_hide_diagnostics_and_reject_spoofed_labels(self):
        self.run.side_effect = subprocess.CalledProcessError(1, 'private', stderr=b'private')
        with self.assertRaisesRegex(ValueError, '^LTE decoder failed; check the trusted build') as err:
            self.replay()
        self.assertNotIn('private', str(err.exception))
        for plmn, band in [('001-01', True), ('001-01', 1), ('inject', 40), ('001-01\n', 40)]:
            with self.assertRaises(ValueError):
                console.ConsoleState(lte_summary=dict(mode='lte-tdd', networks=[dict(plmn=plmn, band=band)]))

    def test_fdd_mode_uses_tdd0_and_rejects_tdd_sib1_or_bands(self):
        with self.assertRaisesRegex(ValueError, 'invalid or incomplete FDD SIB1'):
            lte._parse(SIB, mode='fdd')
        for bad_mode in ('nr', ''):
            with self.assertRaises(ValueError):
                lte.replay(self.path, self.binary, self.sha, 0, mode=bad_mode)
        for plmn, band in [('001-01', 40), ('001-01', 0), ('001-01', 89)]:
            with self.assertRaises(ValueError):
                console.ConsoleState(lte_summary=dict(mode='lte-fdd', networks=[dict(plmn=plmn, band=band)]))
        event = console.ConsoleState(
            lte_summary=dict(mode='lte-fdd', networks=[dict(plmn='001-01', band=1)])
        ).snapshot()['feed'][0]
        self.assertEqual((event['band'], event['freq'], event['tag']), ('LTE FDD', 'Band 1', 'REPLAY'))
