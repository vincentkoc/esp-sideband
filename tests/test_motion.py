import unittest
from wavedeck import motion


def packet(index, shift=0, gain=1):
    iq = [index % 127, 3, 0, 0] + [gain*8, 0, 0, gain*(8+shift)] * 31
    return f'CSI_DATA,{index},02:00:00:00:00:01,-45,1,-91,0,0,6,{(2**32-20000+index*10000)%2**32},96,1,128,1,"{iq}"\n'


class MotionTest(unittest.TestCase):
    def test_synthetic_walks(self):
        d = motion.Detector()
        for i in range(3300):
            r = d.feed(*motion.parse(packet(i, 8 if i >= 1300 and i%100 < 10 else 0, 1+i%3)))
            if i == 1200:
                self.assertEqual(r['events'], 0)
        self.assertEqual(r['events'], 20)
        self.assertNotIn(':', motion.graph(r))

    def test_dropout_and_source_change(self):
        d = motion.Detector()
        for i in range(1200):
            d.feed(*motion.parse(packet(i)))
        self.assertIsNone(d.feed(*motion.parse(packet(1400, 6))))
        with self.assertRaises(ValueError):
            d.feed(*motion.parse(packet(1401).replace('00:01', '00:02')))
        with self.assertRaises(ValueError):
            d.feed(*motion.parse(packet(1400)))

    def test_malformed(self):
        self.assertIsNone(motion.parse('boot'))
        for line in [packet(1).replace(',128,', ',64,'), packet(1, gain=0), 'CSI_DATA,0']:
            with self.assertRaises(ValueError):
                motion.parse(line)
