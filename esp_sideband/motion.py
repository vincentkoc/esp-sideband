"""Read Espressif csi_recv_router / passive C6 CSV from stdin; emit no network identifiers."""

import argparse
import csv
import json
import math
import re
import statistics
import sys
from collections import Counter, deque
from pathlib import Path


def parse(line):
    if not line.startswith('CSI_DATA,'):
        return None
    if len(line) > 16384:
        raise ValueError('oversize CSI row')
    try:
        row = next(csv.reader([line], strict=True))
    except csv.Error as exc:
        raise ValueError('malformed CSI row') from exc
    if len(row) != 15 or not re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', row[2]):
        raise ValueError('expected esp-csi router C6 format')
    channel, ts, fmt, size, invalid = map(int, (row[8], row[9], row[11], row[12], row[13]))
    if not (1 <= channel <= 14 and 0 <= ts < 2**32 and invalid in (0, 1)):
        raise ValueError('bad channel, timestamp or first-word flag')
    try:
        data = json.loads(row[14])
    except RecursionError as exc:
        raise ValueError('invalid CSI payload') from exc
    if (
        not isinstance(data, list)
        or not 64 <= size <= 2048
        or size % 2
        or len(data) != size
        or any(type(x) is not int or not -32768 <= x <= 32767 for x in data)
    ):
        raise ValueError('invalid CSI payload')
    # Always discard the first four bytes so invalid first words do not change shape.
    amps = [math.hypot(data[i], data[i + 1]) for i in range(4, size, 2)]
    norm = math.hypot(*amps)
    if not norm:
        raise ValueError('empty CSI vector')
    return (row[2].lower(), channel, fmt, size), ts, [x / norm for x in amps]


CALIBRATION_US = 10_000_000


class LinkFilter:
    """Select the highest-rate stable CSI link from a promiscuous stream without exposing MACs."""

    def __init__(self, lock_packets=40):
        if lock_packets < 5:
            raise ValueError('lock_packets must be >= 5')
        self.lock_packets = lock_packets
        self.counts = Counter()
        self.buffer = []
        self.locked = None
        self.dropped = 0

    def feed(self, link, ts, vector):
        if self.locked is not None:
            if link == self.locked:
                return [(link, ts, vector)]
            self.dropped += 1
            return []
        self.counts[link] += 1
        self.buffer.append((link, ts, vector))
        if len(self.buffer) >= self.lock_packets:
            self.locked = self.counts.most_common(1)[0][0]
            kept = [item for item in self.buffer if item[0] == self.locked]
            self.dropped += len(self.buffer) - len(kept)
            self.buffer.clear()
            return kept
        return []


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
        self.trace = []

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
            if self.clock - self.start < CALIBRATION_US or len(self.baseline) < 50:
                return None
            center = statistics.median(self.baseline)
            mad = statistics.median(abs(x - center) for x in self.baseline)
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
        elif self.clock >= self.hold_until and score < self.limit * 0.8:
            self.active = False
        result = dict(
            ms=self.clock // 1000,
            score=round(score, 4),
            threshold=round(self.limit, 4),
            motion=self.active,
            events=self.events,
        )
        if len(self.trace) < 20000:
            self.trace.append((result['ms'], result['score'], result['motion']))
        return result

    def calibration_pct(self):
        if self.limit is not None:
            return 100
        if self.start is None:
            return 0
        return min(99, (self.clock - self.start) * 100 // CALIBRATION_US)

    def summary(self):
        if self.limit is None:
            raise ValueError('not enough continuous CSI for calibration')
        elapsed_ms = max(0, (self.clock // 1000) - (self.calibrated_ms or 0))
        hours = elapsed_ms / 3_600_000
        scores = [s for _, s, _ in self.trace]
        return dict(
            packets=self.packets,
            calibrated_ms=self.calibrated_ms,
            monitored_s=round(elapsed_ms / 1000, 2),
            threshold=round(self.limit, 4),
            score_median=round(statistics.median(scores), 4) if scores else None,
            score_max=round(max(scores), 4) if scores else None,
            events=self.events,
            events_per_hour=round(self.events / hours, 2) if hours > 0 else 0.0,
            event_times_ms=list(self.event_times_ms),
        )


def plot_trace(detector, output, title=None):
    """Render live/replayed CSI motion score and threshold timeline to a new PNG."""
    out = Path(output)
    if out.exists():
        raise FileExistsError(f'output already exists: {out}')
    if not detector.trace or detector.limit is None:
        raise ValueError('no calibrated CSI trace to plot')
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    t0 = detector.trace[0][0]
    ts = [(ms - t0) / 1000.0 for ms, _, _ in detector.trace]
    sc = [s for _, s, _ in detector.trace]
    ev_t = [(ms - t0) / 1000.0 for ms in detector.event_times_ms]

    fig, ax = plt.subplots(figsize=(9.5, 4.0), dpi=130)
    ax.plot(ts, sc, '-', color='#1d4ed8', linewidth=1.3, label='CSI shape distance (median-5)')
    ax.axhline(
        detector.limit,
        color='#dc2626',
        linestyle='--',
        linewidth=1.4,
        label=f'Adaptive threshold ({detector.limit:.4f})',
    )
    for et in ev_t:
        ax.axvline(et, color='#f97316', alpha=0.55, linewidth=1.2)
    ax.set_xlabel('Elapsed time since calibration (s)')
    ax.set_ylabel('Normalized CSI distance')
    ax.set_title(
        title
        or f'ESP-Sideband Wi-Fi CSI Motion Monitor ({detector.events} events · {detector.packets} packets)'
    )
    ax.grid(True, linestyle='--', alpha=0.35)
    ax.legend(loc='upper right', fontsize=8.5)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return out


def graph(result):
    length = round(12 * result['score'] / result['threshold'])
    state = 'movement' if result['motion'] else 'quiet'
    return f"{state:8} {result['events']:3} " + ''.join(
        '|' if x == 12 else '#' if x < length else '.' for x in range(24)
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--graph', action='store_true', help='terminal bars instead of JSONL')
    mode.add_argument('--summary', action='store_true', help='emit one field-trial JSON summary at EOF')
    ap.add_argument(
        '--auto-lock',
        action='store_true',
        help='lock onto highest-rate CSI link in promiscuous multi-device streams',
    )
    ap.add_argument(
        '--lock-packets', type=int, default=40, help='packets to observe before locking link (default 40)'
    )
    ap.add_argument('--plot', type=Path, help='write motion score timeline PNG to this new path')
    ap.add_argument('--title', help='optional chart title')
    args = ap.parse_args()
    detector = Detector()
    filt = LinkFilter(args.lock_packets) if args.auto_lock else None
    next_ms = 0
    emitted = False
    try:
        for line in iter(lambda: sys.stdin.readline(16385), ''):
            packet = parse(line)
            if packet is None:
                continue
            items = filt.feed(*packet) if filt is not None else [packet]
            for item in items:
                result = detector.feed(*item)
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
    if args.plot:
        plot_trace(detector, args.plot, title=args.title)
    if args.summary:
        out = detector.summary()
        if filt is not None:
            out['auto_locked'] = True
            out['other_link_packets_ignored'] = filt.dropped
        print(json.dumps(out))


if __name__ == '__main__':
    main()
