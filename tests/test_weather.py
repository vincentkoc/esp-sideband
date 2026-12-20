import unittest
from unittest.mock import patch

from wavedeck import weather


def row(word, extra=''):
    return [(500, 1000 if b == '0' else 2000) for b in f'{word:036b}' + extra] + [(500, 4000)]


def decode(pairs):
    return list(weather.decode_pairs(pairs))


class Weather(unittest.TestCase):
    def test_digoo_capture(self):
        # First three measured rows from rtl_433_tests Nexus/03/g027 (16 us bins).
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
        self.assertEqual(decode(zip(durations[::2], durations[1::2])), [
            {'model': 'Nexus-TH', 'id': 201, 'channel': 3, 'battery_ok': True,
             'temperature_C': 29.4, 'humidity': 30}])

    def test_temperature_only_and_signed(self):
        self.assertEqual(decode(row(0xB780F9F00, '0') * 12), [
            {'model': 'Nexus-T', 'id': 183, 'channel': 1, 'battery_ok': True,
             'temperature_C': 24.9}])
        self.assertEqual(decode(row(0x424F85F00) * 3), [
            {'model': 'Nexus-T', 'id': 66, 'channel': 1, 'battery_ok': False,
             'temperature_C': -12.3, 'test': True}])

    def test_burst_scope(self):
        a, b = row(0xB510BEF47), row(0xB780F9F00)
        self.assertFalse(decode(a + b + a))
        self.assertFalse(decode(a * 2 + [(500, 8000)] + a))
        self.assertEqual(decode(a + b + a * 2)[0]['humidity'], 71)

    def test_reject_ambiguous_rows(self):
        word = 0xB780F9F00
        for bad in (0xB780F9E00, 0xB7B0F9F00, 0xB780F9F65, 0xB780F9F25):
            self.assertFalse(decode(row(bad) * 3))  # marker, channel, humidity, Rubicson
        for invalid in (row(word, '1'), row(word, '00'), row(word)[1:],
                        [(50, 2000)] + row(word)[1:], [(500, 1450)] + row(word)[1:]):
            self.assertFalse(decode(invalid * 3))

    def test_rssi_to_weather(self):
        samples = [v for mark, gap in row(0xB780F9F00) * 3
                   for v in [8] * (mark // 100) + [204] * (gap // 100)] + [204] * 15
        clock = iter(range(0, 1000000000, 100000))
        stats = {'samples': 0, 'marks': 0}
        with patch.object(weather.time, 'monotonic_ns', side_effect=clock):
            pairs = weather._sample_pairs(samples.pop, 1, -85, stats, lambda: not samples)
            samples.reverse()
            self.assertEqual(decode(pairs)[0]['temperature_C'], 24.9)


class FakeSPI:
    mode = 0

    def __init__(self):
        self.regs = {0x31: 0x14, 0x35: 1}
        self.strobes = []

    def xfer2(self, data, speed):
        address = data[0]
        if len(data) == 1:
            self.strobes.append(address)
            self.regs[0x35] = {0x34: 13, 0x36: 1}[address]
            self.regs[0x24] = 42
        elif address & 128:
            return [0, self.regs.get(address & 63, 0)]
        else:
            self.regs[address] = data[1]


class Radio(unittest.TestCase):
    def test_restore_after_exception(self):
        spi = FakeSPI()
        with self.assertRaises(InterruptedError):
            with weather._receiver(spi):
                self.assertEqual([spi.regs[a] for a in (13, 14, 15)], [16, 176, 113])
                raise InterruptedError
        self.assertEqual(spi.strobes, [0x34, 0x36])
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
