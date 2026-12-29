"""Compare the C6 board's motion meter with the Python detector and draw its screen. Run with make test-c6."""

import math
import random
import unittest

from esp_sideband import motion
from tools.c6_board import Board

IGNORED, ACCEPTED, SCORED = range(3)
SEARCHING, CALIBRATING, WATCHING = range(3)
LOCK_PACKETS = 25


def packet(rng, values, moving, phase):
    iq = [rng.randrange(-128, 128) for _ in range(4)]
    for i in range(values):
        size = 40 + 20 * math.sin(i / 9) + rng.gauss(0, 0.8) + moving * 14 * math.sin(phase + i / 7)
        iq += [round(size), round(size / 3)]
    return iq


def vector(iq):
    amps = [math.hypot(iq[i], iq[i + 1]) for i in range(4, len(iq), 2)]
    norm = math.hypot(*amps)
    return [amp / norm for amp in amps]


def lock(board, rng, values, ts=0):
    for _ in range(LOCK_PACKETS):
        ts += 50_000
        board.feed(ts, packet(rng, values, 0, 0))
    assert board.c.host_phase() == CALIBRATING
    return ts


class MotionTest(unittest.TestCase):
    def test_board_agrees_with_the_python_detector(self):
        compared = events = 0
        for seed in range(12):
            with self.subTest(seed=seed):
                rng = random.Random(seed)
                values = rng.choice((62, 126, 254))
                spacing = rng.choice((12_000, 25_000, 50_000, 100_000))
                board, detector = Board(), motion.Detector()
                base = ts = lock(board, rng, values, rng.choice((0, 2**32 - 6_000_000)))
                while ts - base < 32_000_000:
                    ts += round(spacing * rng.uniform(0.9, 1.4))
                    if rng.random() < 0.002:
                        ts += 400_000
                    elapsed = ts - base
                    moving = elapsed > 15_000_000 and elapsed % 6_000_000 < 2_000_000
                    iq = packet(rng, values, moving, elapsed / 200_000)
                    got = board.feed(ts, iq)
                    shape = vector(iq)
                    want = detector.feed("link", ts % 2**32, shape)
                    self.assertEqual(got, ACCEPTED if want is None else SCORED)
                    self.assertEqual(board.c.host_percent(), detector.calibration_pct())
                    if want:
                        compared += 1
                        self.assertAlmostEqual(board.c.host_score(), want["score"], delta=1e-4)
                        self.assertAlmostEqual(board.c.host_limit(), want["threshold"], delta=1e-4)
                        self.assertEqual(bool(board.c.host_active()), want["motion"])
                        self.assertEqual(board.c.host_events(), want["events"])
                events += detector.events
        self.assertGreater(compared, 3000)
        self.assertGreater(events, 12)

    def test_board_follows_the_busiest_station_and_moves_on_after_silence(self):
        board, rng = Board(), random.Random(3)
        ts = 0
        for i in range(LOCK_PACKETS):
            ts += 20_000
            board.feed(ts, packet(rng, 62, 0, 0), station=9 if i % 3 else 4)
        self.assertEqual(board.c.host_locked(), 9)
        self.assertEqual(board.feed(ts + 20_000, packet(rng, 62, 0, 0), station=4), IGNORED)
        self.assertEqual(board.feed(ts + 40_000, packet(rng, 62, 0, 0), station=9), ACCEPTED)
        board.c.host_tick(ts + 9_000_000)
        self.assertEqual(board.c.host_phase(), CALIBRATING)
        board.c.host_tick(ts + 10_100_000)
        self.assertEqual(board.c.host_phase(), SEARCHING)
        ts += 11_000_000
        for _ in range(LOCK_PACKETS):
            ts += 20_000
            board.feed(ts, packet(rng, 62, 0, 0), station=4)
        self.assertEqual(board.c.host_locked(), 4)

    def test_board_ignores_packets_it_cannot_use(self):
        board, rng = Board(), random.Random(5)
        ts = lock(board, rng, 62)
        good = packet(rng, 62, 0, 0)
        self.assertEqual(board.feed(ts + 50_000, good), ACCEPTED)
        for size in (0, 2, 62, 65, 514):
            self.assertEqual(board.feed(ts + 100_000, [1] * size), IGNORED)
        for when in (ts + 50_000, ts + 55_000, ts + 10_000):
            self.assertEqual(board.feed(when, good), IGNORED)
        self.assertEqual(board.feed(ts + 100_000, [7] * 4 + [0] * 124), IGNORED)
        self.assertEqual(board.feed(ts + 100_000, good), ACCEPTED)

    def test_more_stations_than_the_table_holds(self):
        board, rng = Board(), random.Random(6)
        for i in range(LOCK_PACKETS):
            board.feed(20_000 * i + 20_000, packet(rng, 62, 0, 0), station=i)
        self.assertEqual(board.c.host_phase(), CALIBRATING)


class ScreenTest(unittest.TestCase):
    def test_every_stage_has_its_own_picture(self):
        board, rng = Board(), random.Random(8)
        frames = [board.draw(0)]
        ts = lock(board, rng, 62)
        for elapsed in range(50_000, 24_000_000, 50_000):
            moving = elapsed > 16_000_000
            board.feed(ts + elapsed, packet(rng, 62, moving, elapsed / 200_000))
            if elapsed % 200_000 == 0:
                frame = board.draw(ts + elapsed)
            if elapsed in (5_000_000, 14_000_000, 22_000_000):
                frames.append(frame)
        self.assertEqual(board.c.host_phase(), WATCHING)
        self.assertGreater(board.c.host_events(), 0)
        self.assertEqual(len(set(frames)), 4)
        for frame in frames:
            lit = sum(byte.bit_count() for byte in frame)
            self.assertTrue(200 < lit < 5000, lit)

    def test_a_new_station_starts_with_an_empty_graph(self):
        board, rng = Board(), random.Random(9)
        ts = lock(board, rng, 62)
        for _ in range(300):
            ts += 50_000
            board.feed(ts, packet(rng, 62, 0, 0))
        board.draw(ts)
        self.assertGreater(board.c.host_points(), 2)
        board.feed(ts + 9_990_000, packet(rng, 62, 0, 0), station=4)
        self.assertGreater(board.c.host_points(), 2)
        board.feed(ts + 10_010_000, packet(rng, 62, 0, 0), station=4)
        self.assertEqual(board.c.host_phase(), SEARCHING)
        self.assertEqual(board.c.host_points(), 0)

    def test_a_room_that_stays_still_for_weeks_never_reads_as_now(self):
        board, rng = Board(), random.Random(8)
        ts = lock(board, rng, 62)
        for elapsed in range(50_000, 20_000_000, 50_000):
            board.feed(ts + elapsed, packet(rng, 62, elapsed > 16_000_000, elapsed / 200_000))
        self.assertGreater(board.c.host_events(), 0)
        self.assertEqual(board.c.host_quiet(5000), 5000)
        self.assertEqual(board.c.host_quiet(2**31 + 9), 2**31 - 1)


if __name__ == "__main__":
    unittest.main()
