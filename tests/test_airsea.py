import io
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from esp_sideband import adsb, airsea

HEX = adsb.LAB_FRAME.hex().encode()
AVR = b'*' + HEX + b';'
AIS = b'!AIVDM,1,1,,A,1000000000000000000000000000,0*27'


def sentence(payload, fill=0, header=b'AIVDM,1,1,,A'):
    body = header + b',' + payload + b',' + str(fill).encode()
    checksum = 0
    for byte in body:
        checksum ^= byte
    return b'!' + body + b'*%02X' % checksum


class AirSea(unittest.TestCase):
    def test_stream_pushes_before_eof_and_flushes_only_remaining_counts(self):
        stream = io.BytesIO((AVR + b'\n') * 4)
        sent = []

        def send(batch):
            sent.append((stream.tell(), batch))

        with patch.object(airsea.time, 'monotonic', return_value=10):
            result = airsea.summarize(stream, 'adsb', push=send)
        self.assertEqual(sent[0][0], len(AVR) + 1)
        self.assertEqual(
            [batch for _, batch in sent], [{'mode': 'adsb', 'accepted': n, 'types': {'1': n}} for n in (1, 3)]
        )
        self.assertEqual(result['accepted'], 4)

    def test_unified_cli_propagates_decoder_status(self):
        for data, status in ((AVR, 0), (b'', 1), (b'invalid\n', 1)):
            result = subprocess.run(
                [sys.executable, '-B', '-S', '-m', 'esp_sideband', 'airsea', 'adsb'],
                input=data,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, status, result.stderr)
            self.assertEqual(json.loads(result.stdout)['accepted'], int(status == 0))

    def test_avr(self):
        stream = io.BytesIO(AVR + b'\r\n@0123456789AB' + HEX.upper() + b';')
        self.assertEqual(
            airsea.summarize(stream, 'adsb'),
            {'mode': 'adsb', 'accepted': 2, 'rejected': 0, 'types': {'1': 2}},
        )

    def test_avr_framing_and_crc(self):
        for line in (
            AVR[:-1],
            AVR[1:],
            b' ' + AVR,
            AVR + b' ',
            b'*' + HEX[:14] + b';',
            b'@123' + HEX + b';',
            b'*' + b'0' * 28 + b';',
            AVR[:-2] + b'0;',
            AVR[:4] + b'  ' + AVR[4:],
            AIS,
        ):
            with self.subTest(line=line), self.assertRaises(ValueError):
                airsea.avr_type(line)

    def test_ais_lengths_and_parts(self):
        self.assertEqual(airsea.ais_type(AIS), 1)
        for symbol, bits in [(b'B', 168), (b'C', 312), (b':', 72), (b'K', 96), (b'G', 160)]:
            payload = symbol + b'w' * (bits // 6 - 2) + b'0' * (1 + bool(bits % 6))
            line = sentence(payload, -bits % 6, b'AIVDM,1,1,7,B')
            self.assertEqual(airsea.ais_type(line), symbol[0] - 48)
        a = b'H' + b'0' * 26
        b = b'H000004' + b'0' * 21
        self.assertEqual(airsea.ais_type(sentence(a, 2)), 24)
        self.assertEqual(airsea.ais_type(sentence(b)), 24)
        for line in (
            sentence(a + b'0'),
            sentence(b[:-1], 2),
            sentence(a[:-1] + b'1', 2),
            sentence(b'H000008' + b'0' * 21),
            sentence(b'H'),
        ):
            with self.assertRaises(ValueError):
                airsea.ais_type(line)

    def test_ais_rejections_even_with_recomputed_checksums(self):
        p = b'1' + b'0' * 27
        bad = [
            AIS[:-1] + b'8',
            AIS[:-3],
            AIS[1:],
            AIS + b' ',
            AVR,
            sentence(p, 1),
            sentence(p, 6),
            sentence(p[:-1]),
            sentence(p + b'0'),
            sentence(b'5' + p[1:]),
            sentence(p[:-1] + b'X'),
            sentence(p[:-1] + b'_'),
            sentence(p[:-1] + b'x'),
            sentence(p[:-1] + b'\xff'),
        ]
        for prefix in (
            b'AIVDM,2,1,0,A',
            b'AIVDM,1,2,,B',
            b'AIVDO,1,1,,A',
            b'AIVDM,1,1,,C',
            b'AIVDM,1,1,42,B',
        ):
            bad.append(sentence(p, header=prefix))
        for line in bad:
            with self.subTest(line=line), self.assertRaises(ValueError):
                airsea.ais_type(line)

    def test_limit_and_oversize_resynchronization(self):
        stream = io.BytesIO(b'x' * 8300 + AIS + b'\n' + AIS + b'\n' + AIS)
        self.assertEqual(
            airsea.summarize(stream, 'ais', 2),
            {'mode': 'ais', 'accepted': 1, 'rejected': 1, 'types': {'1': 1}},
        )
        self.assertEqual(stream.read(), AIS)

    def test_cli_only_emits_aggregates(self):
        for mode, data, status, accepted in [('adsb', AVR, 0, 1), ('ais', AIS, 0, 1), ('ais', b'', 1, 0)]:
            result = subprocess.run(
                [sys.executable, '-B', '-S', '-m', 'esp_sideband.airsea', mode],
                input=b'private input\xff\n' + data,
                capture_output=True,
            )
            self.assertEqual(result.returncode, status, result.stderr)
            self.assertEqual(result.stderr, b'')
            self.assertEqual(
                json.loads(result.stdout),
                {'mode': mode, 'accepted': accepted, 'rejected': 1, 'types': {'1': 1} if accepted else {}},
            )
