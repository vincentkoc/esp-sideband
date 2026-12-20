import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from esp_sideband import subg, weather
from tests.test_weather import FakeSPI
from tests.test_weather import row as nexus_row


def ev1527_frame(word, unit=350):
    pairs = []
    for b in f'{word:024b}':
        pairs.append((unit * 3, unit) if b == '1' else (unit, unit * 3))
    pairs.append((unit, unit * 31))
    return pairs


def prologue_frame(word):
    return [(500, 4000 if b == '1' else 2000) for b in f'{word:036b}'] + [(500, 9000)]


class SubgTest(unittest.TestCase):
    def test_ev1527_decode(self):
        frame = ev1527_frame(0xA5C309)
        self.assertEqual(list(subg.decode_ev1527(frame)), [])
        self.assertEqual(
            list(subg.decode_ev1527(frame * 3)),
            [
                {
                    'model': 'EV1527',
                    'code_hex': 'a5c309',
                    'address': 0xA5C30,
                    'data': 9,
                }
            ],
        )

    def test_prologue_decode(self):
        # Type 9, id 0x42, batt ok (1), ch 2 (01), temp +23.5 C (0x0EB), hum 55 (0x37).
        word = (9 << 32) | (0x42 << 24) | (1 << 23) | (1 << 20) | (235 << 8) | 55
        frame = prologue_frame(word)
        self.assertEqual(
            list(subg.decode_prologue(frame * 2)),
            [
                {
                    'model': 'Prologue-TH',
                    'id': 0x42,
                    'channel': 2,
                    'battery_ok': True,
                    'temperature_C': 23.5,
                    'humidity': 55,
                }
            ],
        )

    def test_decode_all_combines_protocols(self):
        pairs = nexus_row(0xB780F9F25) * 3 + [(500, 26000)] + ev1527_frame(0x12345A) * 2
        res = subg.decode_all(pairs)
        models = [r['model'] for r in res]
        self.assertIn('Rubicson-Temperature', models)
        self.assertIn('EV1527', models)

    def test_classify_carrier_cw_vs_ook(self):
        # Steady -74 dBm carrier (raw RSSI = 0)
        spi_cw = FakeSPI(rssi_fn=lambda _: 0)
        t = [0]

        def tick():
            t[0] += 5_000_000
            return t[0]

        with (
            patch.object(subg.time, 'monotonic_ns', side_effect=tick),
            patch.object(weather.time, 'sleep', return_value=None),
        ):
            res_cw = subg.classify_carrier(433.05, seconds=0.25, spi=spi_cw)
        self.assertEqual(res_cw['classification'], 'steady_cw_or_spur')
        self.assertEqual({k: v for k, v in spi_cw.regs.items() if v}, {0x31: 20, 0x35: 1})

        # Pulsed OOK (-64 dBm vs -104 dBm)
        seq = iter(([20, 20, 196, 196] * 50))
        spi_ook = FakeSPI(rssi_fn=lambda _: next(seq))
        t2 = [0]

        def tick2():
            t2[0] += 2_000_000
            return t2[0]

        with (
            patch.object(subg.time, 'monotonic_ns', side_effect=tick2),
            patch.object(weather.time, 'sleep', return_value=None),
        ):
            res_ook = subg.classify_carrier(433.92, seconds=0.25, spi=spi_ook)
        self.assertEqual(res_ook['classification'], 'ook_or_pulsed')

    def test_plot_band(self):
        report = {
            'start_mhz': 433.0,
            'stop_mhz': 434.0,
            'band_median_dbm': -92.0,
            'channels': [
                {
                    'mhz': 433.0 + i * 0.1,
                    'median': -92.0 + (15.0 if i == 1 else 0.0),
                    'p95': -90.0 + (18.0 if i == 1 else 0.0),
                    'max': -89.0 + (20.0 if i == 1 else 0.0),
                }
                for i in range(11)
            ],
        }
        self.assertEqual(len(list(subg.bars(report))), 11)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'subg.png'
            subg.plot_band(report, out)
            self.assertTrue(out.read_bytes().startswith(b'\x89PNG'))
            with self.assertRaises(FileExistsError):
                subg.plot_band(report, out)
