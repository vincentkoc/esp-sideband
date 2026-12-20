import unittest
from collections import Counter
from unittest.mock import patch

from esp_sideband import weather


def row(word, extra=''):
    return [(500, 1000 if b == '0' else 2000) for b in f'{word:036b}' + extra] + [(500, 4000)]


def decode(pairs, include_rubicson=False):
    return list(weather.decode_pairs(pairs, include_rubicson=include_rubicson))


class Weather(unittest.TestCase):
    def test_digoo_capture(self):
        # First three measured rows from rtl_433_tests Nexus/03/g027 (16 us bins).
        # fmt: off
        durations = [
            480,1952,480,1952,480,944,496,944,480,1952,480,960,480,960,480,1952,480,1936,
            496,944,480,1952,480,960,480,960,480,960,480,944,496,1936,496,944,480,960,
            480,1952,480,960,480,944,496,1936,480,1952,480,960,480,1952,480,1952,480,1936,
            496,1936,480,960,480,960,480,960,480,1952,480,1936,496,1936,480,1952,480,960,480,3904,
            480,1952,480,1952,480,960,480,944,496,1936,480,960,480,960,480,1952,480,1952,
            480,944,480,1952,480,960,480,960,480,960,480,944,496,1952,480,944,480,960,
            480,1952,480,960,480,960,480,1936,496,1936,480,960,480,1952,480,1952,480,1952,
            480,1936,480,960,480,960,480,960,480,1952,480,1952,480,1936,496,1936,480,960,480,3904,
            480,1952,480,1952,480,960,480,944,496,1936,480,960,480,960,480,1952,480,1952,
            480,960,480,1936,496,944,480,960,480,960,480,960,480,1952,480,960,480,944,
            496,1936,480,960,480,960,480,1952,480,1936,496,944,496,1936,480,1952,480,1952,
            480,1952,480,944,496,944,480,960,480,1952,480,1952,480,1952,480,1936,496,960,480,3904,
        ]
        # fmt: on
        self.assertEqual(
            decode(zip(durations[::2], durations[1::2])),
            [
                {
                    'model': 'Nexus-TH',
                    'id': 201,
                    'channel': 3,
                    'battery_ok': True,
                    'temperature_C': 29.4,
                    'humidity': 30,
                }
            ],
        )

    def test_temperature_only_and_signed(self):
        self.assertEqual(
            decode(row(0xB780F9F00, '0') * 12),
            [{'model': 'Nexus-T', 'id': 183, 'channel': 1, 'battery_ok': True, 'temperature_C': 24.9}],
        )
        self.assertEqual(
            decode(row(0x424F85F00) * 3),
            [
                {
                    'model': 'Nexus-T',
                    'id': 66,
                    'channel': 1,
                    'battery_ok': False,
                    'temperature_C': -12.3,
                    'test': True,
                }
            ],
        )

    def test_rubicson_opt_in(self):
        # 0xB780F9F25 has valid Rubicson CRC-8 = 0x25.
        self.assertFalse(decode(row(0xB780F9F25) * 3))
        self.assertEqual(
            decode(row(0xB780F9F25) * 3, include_rubicson=True),
            [
                {
                    'model': 'Rubicson-Temperature',
                    'id': 183,
                    'channel': 1,
                    'battery_ok': True,
                    'temperature_C': 24.9,
                }
            ],
        )

    def test_burst_scope(self):
        a, b = row(0xB510BEF47), row(0xB780F9F00)
        self.assertFalse(decode(a + b + a))
        self.assertFalse(decode(a * 2 + [(500, 8000)] + a))
        self.assertEqual(decode(a + b + a * 2)[0]['humidity'], 71)

    def test_reject_ambiguous_rows(self):
        word = 0xB780F9F00
        for bad in (0xB780F9E00, 0xB7B0F9F00, 0xB780F9F65, 0xB780F9F25):
            self.assertFalse(decode(row(bad) * 3))  # marker, channel, humidity, Rubicson
        for invalid in (
            row(word, '1'),
            row(word, '00'),
            row(word)[1:],
            [(50, 2000)] + row(word)[1:],
            [(500, 1450)] + row(word)[1:],
        ):
            self.assertFalse(decode(invalid * 3))

    def test_rssi_to_weather(self):
        samples = [
            v for mark, gap in row(0xB780F9F00) * 3 for v in [8] * (mark // 100) + [204] * (gap // 100)
        ] + [204] * 15
        clock = iter(range(0, 1000000000, 100000))
        stats = {'samples': 0, 'marks': 0}
        hist = Counter()
        ps = {}
        with patch.object(weather.time, 'monotonic_ns', side_effect=clock):
            pairs = weather._sample_pairs(
                samples.pop, 1, -85, stats, lambda: not samples, rssi_hist=hist, pulse_summary=ps
            )
            samples.reverse()
            self.assertEqual(decode(pairs)[0]['temperature_C'], 24.9)
        summary = weather._rssi_summary(hist)
        self.assertEqual(summary['max'], -70.0)
        self.assertEqual(summary['min'], -100.0)
        self.assertGreater(ps['pairs'], 100)


class FakeSPI:
    mode = 0

    def __init__(self, rssi_fn=None):
        self.regs = {0x31: 0x14, 0x35: 1}
        self.strobes = []
        self.rssi_fn = rssi_fn

    def xfer2(self, data, speed):
        address = data[0]
        if len(data) == 1:
            self.strobes.append(address)
            self.regs[0x35] = {0x34: 13, 0x36: 1}[address]
            self.regs[0x24] = 42
        elif address & 128:
            reg = address & 63
            if reg == 0x34 and self.rssi_fn is not None:
                return [0, self.rssi_fn(self.regs)]
            return [0, self.regs.get(reg, 0)]
        else:
            self.regs[address] = data[1]


class Radio(unittest.TestCase):
    def test_scan_never_rounds_up_past_stop(self):
        with (
            patch.object(weather.time, "monotonic_ns", side_effect=range(0, 10**10, 10**7)),
            patch.object(weather.time, "sleep", return_value=None),
        ):
            report = weather.scan_band(433.05, 434.79, 0.05, dwell_ms=20, spi=FakeSPI())
        self.assertEqual(report["channels"][-1]["mhz"], 434.75)
        for step in (float("inf"), float("nan"), 0, 0.0001):
            with self.assertRaises(ValueError):
                weather.scan_band(step_mhz=step, spi=FakeSPI())

    def test_freq_regs(self):
        self.assertEqual(weather._freq_regs(433.92), (0x10, 0xB0, 0x71))
        with self.assertRaises(ValueError):
            weather._freq_regs(100.0)

    def test_restore_after_exception(self):
        spi = FakeSPI()
        with self.assertRaises(InterruptedError):
            with weather._receiver(spi):
                self.assertEqual([spi.regs[a] for a in (13, 14, 15)], [16, 176, 113])
                raise InterruptedError
        self.assertEqual(spi.strobes, [0x34, 0x36])
        self.assertEqual({k: v for k, v in spi.regs.items() if v}, {0x31: 20, 0x35: 1})

    def test_scan_band_restores_and_finds_peak(self):
        target = weather._freq_regs(433.90)
        spi = FakeSPI(rssi_fn=lambda r: 20 if (r.get(13), r.get(14), r.get(15)) == target else 200)
        t = [0]

        def fake_ns():
            t[0] += 5_000_000
            return t[0]

        with (
            patch.object(weather.time, 'monotonic_ns', side_effect=fake_ns),
            patch.object(weather.time, 'sleep', return_value=None),
        ):
            res = weather.scan_band(433.80, 434.00, 0.05, dwell_ms=20, spi=spi)
        self.assertEqual(len(res['channels']), 5)
        self.assertEqual(res['top_peaks'][0]['mhz'], 433.9)
        self.assertEqual(res['top_peaks'][0]['max'], -64.0)
        self.assertEqual({k: v for k, v in spi.regs.items() if v}, {0x31: 20, 0x35: 1})

    def test_refuse_busy_or_wrong_chip(self):
        for address, value in ((0x35, 13), (0x31, 255)):
            spi = FakeSPI()
            spi.regs[address] = value
            before = spi.regs.copy()
            with self.assertRaises(RuntimeError), weather._receiver(spi):
                self.fail('entered RX')
            self.assertEqual(spi.regs, before)
            self.assertFalse(spi.strobes)
