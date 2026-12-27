import io
import json
import struct
import subprocess
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from esp_sideband import __main__ as cli
from esp_sideband import console, nr


def frame(lo=2140):
    header = bytearray(52)
    header[:4] = b'FSB1'
    struct.pack_into('<HHBB', header, 32, 16380, lo, 6, 4)
    struct.pack_into('<I', header, 48, 16380)
    data = header + bytes(16380)
    return struct.pack('<cId', b'F', len(data) + 12, 0) + data + struct.pack('<I', zlib.crc32(data))


def response(mode, cells):
    return json.dumps(dict(mode=mode, snapshots=20, lo_mhz=2140, scs_khz=15, cells=cells)).encode()


class NRTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / '.git').mkdir()
        self.path = self.root / 'private capture.bin'
        self.path.write_bytes(frame() * 20)
        self.args = ['nr-replay', str(self.path), '--observatory', str(self.root), '--ppm', '2.5']

    def test_cli_uses_sync_carrier_and_only_reports_counts(self):
        sync = response(
            'nr',
            [
                dict(tier='PSS', pci=None),
                dict(tier='SSS', pci=123, fc_mhz=2141.05),
                dict(tier='SSS', pci=42, fc_mhz=2141.05),
            ],
        )
        decoded = response(
            'nr_mib',
            [
                dict(pci=123, mib_blocks=7, sib1={'hex': 'deadbeef', 'cells': ['private']}),
                dict(pci=42, mib_blocks=0),
            ],
        )
        buf = io.StringIO()
        with (
            patch.object(nr, '_run', side_effect=[nr.REVISION.encode(), sync, decoded]) as run,
            redirect_stdout(buf),
        ):
            cli.main([*self.args, '--broadcast'])
        self.assertEqual(run.call_args_list[1].args[0][1:], [self.path, '2140', '2.5', '15'])
        self.assertEqual(
            run.call_args_list[2].args[0][3:], [self.path, '2141.05', '15', '123', '42', '--ppm', '2.5']
        )
        summary = json.loads(buf.getvalue())
        self.assertEqual(
            summary,
            dict(
                mode='nr',
                snapshots=20,
                scs_khz=15,
                pss_only=1,
                sss=2,
                broadcast=dict(attempted=2, mib=1, sib1=1),
            ),
        )
        summary['raw'] = 'private'
        snap = console.ConsoleState(nr_summary=summary).snapshot()
        self.assertEqual(snap['feed'][0]['metric'], '2 SSS / 1 MIB / 1 SIB1')
        self.assertNotIn('private', json.dumps(snap))
        summary['sss'] = 'private'
        with self.assertRaises(ValueError):
            console.ConsoleState(nr_summary=summary)

    def test_no_sync_and_optional_broadcast(self):
        for broadcast in (True, False):
            with patch.object(nr, '_run', side_effect=[nr.REVISION.encode(), response('nr', [])]):
                data = nr.replay(self.path, self.root, 15, 0, broadcast)
                self.assertEqual(data['sss'], 0)
                self.assertEqual(data['broadcast'], dict(attempted=0, mib=0, sib1=0) if broadcast else None)

    def test_invalid_captures_and_settings_never_run_decoders(self):
        with patch.object(nr, '_run') as run:
            for data in (
                b'',
                frame() * 19,
                frame() * 20 + b'F',
                frame() * 20 + frame(2150),
                frame() * 20 + frame()[:-1] + b'!',
            ):
                self.path.write_bytes(data)
                with self.assertRaises(ValueError):
                    nr.replay(self.path, self.root, 15, 0)
            self.path.write_bytes(frame() * 20)
            with self.assertRaises(ValueError):
                nr.replay(self.path, self.root, 30, float('nan'))
            run.assert_not_called()

    def test_wrong_revision_and_invalid_decoder_results_fail_closed(self):
        for outputs in (
            [b'wrong'],
            [nr.REVISION.encode(), b'{}'],
            [nr.REVISION.encode(), response('nr', [dict(tier='SSS', pci=9999)])],
        ):
            with patch.object(nr, '_run', side_effect=outputs), self.assertRaises(ValueError):
                nr.replay(self.path, self.root, 15, 0)

    def test_decoder_timeout_hides_diagnostics(self):
        with (
            patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('private', 120)),
            self.assertRaisesRegex(ValueError, '^git timed out$'),
        ):
            nr.replay(self.path, self.root, 15, 0)
