"""Read Espressif csi_recv_router C6 CSV from stdin; emit no network identifiers."""
import argparse
import csv
import json
import math
import re
import statistics
import sys
from collections import deque


def parse(line):
    if not line.startswith('CSI_DATA,'):
        return None
    if len(line) > 16384:
        raise ValueError('oversize CSI row')
    row = next(csv.reader([line], strict=True))
    if len(row) != 15 or not re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', row[2]):
        raise ValueError('expected esp-csi router C6 format')
    channel, ts, fmt, size, invalid = map(int, (row[8], row[9], row[11], row[12], row[13]))
    if not (1 <= channel <= 14 and 0 <= ts < 2**32 and invalid in (0, 1)):
        raise ValueError('bad channel, timestamp or first-word flag')
    data = json.loads(row[14])
    if (not isinstance(data, list) or not 64 <= size <= 2048 or size % 2 or len(data) != size
            or any(type(x) is not int or not -32768 <= x <= 32767 for x in data)):
        raise ValueError('invalid CSI payload')
    # Always discard the first four bytes so invalid first words do not change shape.
    amps = [math.hypot(data[i], data[i+1]) for i in range(4, size, 2)]
    norm = math.hypot(*amps)
    if not norm:
        raise ValueError('empty CSI vector')
    return (row[2].lower(), channel, fmt, size), ts, [x / norm for x in amps]


class Detector:
    """Compare normalized subcarrier shapes ~0.2 s apart on one stable link."""
    def __init__(self):
        self.link = None
        self.last = None
        self.history = deque(maxlen=256)
        self.baseline = []
        self.limit = None
        self.start = None
        self.clock = self.events = self.streak = self.hold_until = 0
        self.active = False
        self.scores = deque(maxlen=5)
        self.packets = 0
        self.event_times_ms = []
        self.calibrated_ms = None

    def feed(self, link, ts, vector):
        if self.link is None:
            self.link = link
        if link != self.link:
            raise ValueError('CSI link or format changed; recalibrate with one source')
        self.packets += 1
        if self.last is not None:
            dt = (ts - self.last) % 2**32
            if not dt or dt >= 2**31:
                raise ValueError('duplicate or out-of-order CSI timestamp')
            self.clock += dt
            if dt > 300000:
                self.history.clear()
                self.scores.clear()
                self.streak = 0
                self.active = False
                if self.limit is None:
                    self.baseline.clear()
                    self.start = None
        self.last = ts
        self.history.append((self.clock, vector))
        while len(self.history) > 1 and self.clock - self.history[1][0] >= 200000:
            self.history.popleft()
        t, prev = self.history[0]
        if self.clock - t < 200000:
            return None
        self.scores.append(math.dist(prev, vector))
        if len(self.scores) < 5:
            return None
        score = statistics.median(self.scores)
        if self.limit is None:
            if self.start is None:
                self.start = self.clock
            self.baseline.append(score)
            if self.clock - self.start < 10_000_000 or len(self.baseline) < 50:
                return None
            center = statistics.median(self.baseline)
            mad = statistics.median(abs(x-center) for x in self.baseline)
            self.limit = center + max(0.04, 8 * mad)
            self.calibrated_ms = self.clock // 1000
            self.baseline.clear()
        self.streak = self.streak + 1 if score > self.limit else 0
        # One short disturbance appears twice, when it enters and exits the
        # lagged comparison. Hold across both edges using elapsed time.
        if score > self.limit:
            self.hold_until = self.clock + 350000
        if not self.active and self.streak >= 3:
            self.events += 1
            self.active = True
            self.event_times_ms.append(self.clock // 1000)
        elif self.clock >= self.hold_until and score < self.limit * .8:
            self.active = False
        return dict(ms=self.clock // 1000, score=round(score, 4), threshold=round(self.limit, 4),
                    motion=self.active, events=self.events)

    def summary(self):
        if self.limit is None:
            raise ValueError('not enough continuous CSI for calibration')
        elapsed_ms = max(0, (self.clock // 1000) - (self.calibrated_ms or 0))
        hours = elapsed_ms / 3_600_000
        return dict(
            packets=self.packets,
            calibrated_ms=self.calibrated_ms,
            monitored_s=round(elapsed_ms / 1000, 2),
            threshold=round(self.limit, 4),
            events=self.events,
            events_per_hour=round(self.events / hours, 2) if hours > 0 else 0.0,
            event_times_ms=list(self.event_times_ms),
        )


def graph(result):
    length = round(12 * result['score'] / result['threshold'])
    state = 'movement' if result['motion'] else 'quiet'
    return f"{state:8} {result['events']:3} " + ''.join(
        '|' if x == 12 else '#' if x < length else '.' for x in range(24))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--graph', action='store_true', help='terminal bars instead of JSONL')
    mode.add_argument('--summary', action='store_true', help='emit one field-trial JSON summary at EOF')
    args = ap.parse_args()
    detector = Detector()
    next_ms = 0
    emitted = False
    try:
        for line in iter(lambda: sys.stdin.readline(16385), ''):
            packet = parse(line)
            if packet is None:
                continue
            result = detector.feed(*packet)
            if result is None:
                continue
            emitted = True
            if args.summary:
                continue
            if not args.graph or result['ms'] >= next_ms:
                print(graph(result) if args.graph else json.dumps(result), flush=True)
                next_ms = result['ms'] + 100
    except (ValueError, csv.Error, RecursionError):
        ap.error('bad CSI stream or changed link; restart with a stable router and format')
    if not emitted:
        ap.error('not enough continuous CSI for calibration')
    if args.summary:
        print(json.dumps(detector.summary()))


if __name__ == '__main__':
    main()
