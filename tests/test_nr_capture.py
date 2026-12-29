import io
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from test_nr import frame

from esp_sideband import __main__ as cli
from esp_sideband import nr_capture


class CaptureTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / 'rx.bin'
        self.args = [
            'nr-capture',
            str(self.out),
            '--port',
            'a',
            '--location',
            'b',
            '--serial-sha256',
            'c',
            '--lo-mhz',
            '2140',
            '--antenna',
            '1',
            '--frames',
            '20',
        ]
        self.stream = Mock()
        self.audit = b'TXAUDIT rx_only=1 boot_cal_tones=55 after_boot_blocked=0 slots=1\n'
        self.stream.read.return_value = frame()[13:]

    def run_capture(self, audit, end, final):
        self.stream.readline.side_effect = [
            b'SYNC 42\n',
            b'FSID chip=esp32c6 cpu_mhz=160 gain_max=79\n',
            audit,
            b'TEMP 42.0\n',
            *([b'OK\n'] * 5),
            b'\n',
            end,
            final,
        ]
        with (
            patch.object(nr_capture.sweep, 'bound_serial', return_value=nullcontext(self.stream)),
            patch.object(nr_capture.time, 'monotonic_ns', return_value=42),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            cli.main(self.args)

    def test_success_no_overwrite(self):
        self.run_capture(self.audit, b'TBEND done sent=20 bad=0 temp=43.0 tones_after=0\n', self.audit)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(nr_capture.nr.capture_info(self.out), (2140, 20))
        self.stream.reset_mock()
        with self.assertRaises(SystemExit):
            self.run_capture(None, None, None)
        self.stream.write.assert_not_called()

    def test_audit_and_completion_fail_closed(self):
        bad = self.audit.replace(b'blocked=0', b'blocked=1')
        done = b'TBEND done sent=20 bad=0 temp=43.0 tones_after=0\n'
        for args in (
            (bad, done, self.audit),
            (self.audit, done, bad),
            (self.audit, done.replace(b'after=0', b'after=1'), self.audit),
        ):
            with self.assertRaises(SystemExit):
                self.run_capture(*args)
            self.assertFalse(self.out.exists())

    def test_wrong_tuning_or_damage_not_retained(self):
        for raw in (frame(2120)[13:], frame()[13:-1] + b'\x00', b''):
            self.stream.read.return_value = raw
            with self.assertRaises(SystemExit):
                self.run_capture(
                    self.audit, b'TBEND done sent=20 bad=0 temp=43.0 tones_after=0\n', self.audit
                )
            self.assertEqual(list(self.out.parent.iterdir()), [])
