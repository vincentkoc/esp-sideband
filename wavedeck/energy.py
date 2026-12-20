"""Map 2.4 GHz energy, not packets. Input: 16 MS/s ESP-SDR CAP20 bursts."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

from . import cap20, sdr

CENTERS = tuple(range(2405, 2481, 5))


def measure(raw):
    """Central 2 MHz. Suppress LO leakage and discard clipped windows."""
    samples = np.array(cap20.decode(raw))
    if len(samples) < 256 or not np.any(samples != samples[0]):
        raise ValueError('short or flat burst')
    frames = samples[:len(samples) // 256 * 256].reshape(-1, 256)
    clipped = (np.maximum(abs(frames.real), abs(frames.imag)) >= 510).any(axis=1)
    baseband = frames - frames.mean(axis=1, keepdims=True)
    hz, power = sdr.spectra(baseband.ravel(), 16_000_000, 256)
    band = (abs(hz) >= 125_000) & (abs(hz) <= 1_000_000)
    # Undo the Hann window's equivalent noise bandwidth, in FFT bins.
    win = np.hanning(256)
    enbw = len(win) * np.sum(win**2) / win.sum()**2
    levels = power[~clipped][:, band].sum(axis=1) / enbw
    return (10 * np.log10(np.maximum(levels, 1e-12))).tolist(), int(clipped.sum())


def summarize(bursts, margin=10):
    buckets = {mhz: [] for mhz in CENTERS}
    clips = dict.fromkeys(CENTERS, 0)
    for mhz, raw in bursts:
        if mhz not in buckets:
            raise ValueError('unexpected center')
        values, rejected = measure(raw)
        buckets[mhz].extend(values)
        clips[mhz] += rejected
    rows = []
    for ch, (mhz, samples) in enumerate(buckets.items(), 11):
        if not samples:
            raise ValueError(f'no usable windows at {mhz} MHz')
        floor, peak = np.percentile(samples, [10, 95])
        count = np.count_nonzero(np.asarray(samples) >= floor + margin)
        rows.append(dict(channel=ch, mhz=mhz, windows=len(samples), clipped=clips[mhz],
                         p10_dbfs=round(float(floor), 2), p95_dbfs=round(float(peak), 2),
                         elevated_pct=round(100 * int(count) / len(samples), 2)))
    return {'margin_db': margin, 'window_us': 16, 'channels': rows}


def bars(report):
    for r in report['channels']:
        warning = f"  ! {r['clipped']} clipped" if r['clipped'] else ''
        yield (f"{r['channel']:2} {r['mhz']} MHz {r['p95_dbfs']:6.1f} dBFS "
               f"{r['elevated_pct']:5.1f}% " + '▮' * round(r['elevated_pct'] / 4) + warning)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path, nargs='?')
    args = parser.parse_args()
    print('ch  center     p95         elevated windows')
    data = json.loads(args.report.read_text() if args.report else sys.stdin.read())
    print(*bars(data), sep='\n')


if __name__ == '__main__':
    main()
