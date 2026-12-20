import unittest
from unittest.mock import patch

from esp_sideband import csi_live
from tests.test_motion import packet


class FakeSerial:
    def __init__(self, lines):
        self.lines = list(lines)
        self.writes = []

    def write(self, data):
        self.writes.append(data)

    def flush(self):
        pass

    def readline(self, n=16385):
        return self.lines.pop(0) if self.lines else b''


class CsiLiveTest(unittest.TestCase):
    def test_acknowledgement_must_match_whole_channel(self):
        ser = FakeSerial([b'OK CH 11\n'])
        with patch.object(csi_live.time, 'monotonic', side_effect=[0, 1, 4]):
            with self.assertRaisesRegex(ValueError, "OK CH 1"):
                csi_live.tune(ser, 1)
        self.assertEqual(ser.writes, [b'CH 1\n'])

    def test_handshake_reports_firmware_channel_without_tuning(self):
        ser = FakeSerial([b'boot\n', b'SB/CSI PONG ch=3\r\n'])
        self.assertEqual(csi_live.handshake(ser), ('SB/CSI PONG ch=3', 3))
        self.assertEqual(ser.writes, [b'PING\n'])

    def test_handshake_channel_and_motion_summary(self):
        lines = [b'SB/CSI PONG ch=11\n', b'OK CH 6\n']
        for i in range(1400):
            if i % 9 == 0:
                lines.append(packet(i, mac='02:00:00:00:00:99').encode())
            lines.append(packet(i, shift=8 if 1280 <= i < 1290 else 0).encode())
        ser = FakeSerial(lines)
        t = [0.0]
        def fake_mono():
            t[0] += 0.01
            return t[0]
        bars = []
        with patch.object(csi_live.time, 'monotonic', side_effect=fake_mono):
            det, rep = csi_live.stream_csi(ser, seconds=30.0, channel=6, lock_packets=20,
                                           graph=True, on_line=bars.append)
        self.assertEqual(ser.writes, [b'PING\n', b'CH 6\n'])
        self.assertEqual(rep['pong'], 'SB/CSI PONG ch=11')
        self.assertEqual(rep['bad_lines'], 0)
        self.assertGreater(rep['other_link_packets_ignored'], 100)
        self.assertEqual(rep['motion_summary']['events'], 1)
        self.assertGreater(len(bars), 5)
        self.assertIsNotNone(det.limit)

    def test_rejects_wrong_firmware(self):
        ser = FakeSerial([b'C6SDR 6 burst 16380\n'])
        t = [0.0]
        def fake_mono():
            t[0] += 2.0
            return t[0]
        with patch.object(csi_live.time, 'monotonic', side_effect=fake_mono):
            with self.assertRaisesRegex(ValueError, 'SB/CSI PONG'):
                csi_live.stream_csi(ser, seconds=5.0)
