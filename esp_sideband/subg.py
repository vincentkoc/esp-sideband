"""Sub-GHz CC1101 spectrum analysis, carrier classification, and multi-protocol OOK decoding."""

import argparse
import json
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from . import weather


def decode_ev1527(pairs):
    """Decode EV1527 / PT2262 24-bit fixed-code OOK frames (requires 2 matching frames)."""
    counts = Counter()
    emitted = set()
    bits = ''
    for mark, gap in pairs:
        if gap >= 5000:
            if bits and len(bits) == 24:
                word = int(bits, 2)
                counts[word] += 1
                if counts[word] == 2 and word not in emitted:
                    emitted.add(word)
                    yield {
                        'model': 'EV1527',
                        'code_hex': f'{word:06x}',
                        'address': word >> 4,
                        'data': word & 0xF,
                    }
            bits = ''
            if gap >= 25000:
                counts.clear()
                emitted.clear()
        elif bits is not None:
            if not (120 <= mark <= 2200 and 120 <= gap <= 2500) or len(bits) >= 24:
                bits = None
                continue
            ratio = mark / gap
            if 0.18 <= ratio <= 0.55:
                bits += '0'
            elif 1.8 <= ratio <= 5.5:
                bits += '1'
            else:
                bits = None


def decode_prologue(pairs):
    """Decode 36-bit Prologue/Alecto weather sensor frames (type 0x5 or 0x9, 2 matching rows)."""
    counts = Counter()
    emitted = set()
    bits = ''
    for mark, gap in pairs:
        if gap >= 6000:
            if bits and len(bits) == 36 and 250 <= mark <= 850:
                word = int(bits, 2)
                msg_type = (word >> 32) & 0xF
                if msg_type in (5, 9):
                    counts[word] += 1
                    if counts[word] == 2 and word not in emitted:
                        ch = ((word >> 20) & 3) + 1
                        raw_t = (word >> 8) & 0xFFF
                        hum = word & 0xFF
                        if ch <= 3 and (hum == 0 or hum <= 100 or hum == 0xCC):
                            emitted.add(word)
                            temp = (raw_t - 4096 if raw_t & 0x800 else raw_t) / 10.0
                            rep = {
                                'model': 'Prologue-TH' if (0 < hum <= 100) else 'Prologue-T',
                                'id': (word >> 24) & 0xFF,
                                'channel': ch,
                                'battery_ok': bool((word >> 23) & 1),
                                'temperature_C': temp,
                            }
                            if 0 < hum <= 100:
                                rep['humidity'] = hum
                            yield rep
            bits = ''
            if gap >= 20000:
                counts.clear()
                emitted.clear()
        elif bits is not None:
            if not (250 <= mark <= 850) or len(bits) >= 36:
                bits = None
            elif 1400 <= gap <= 2600:
                bits += '0'
            elif 3200 <= gap <= 4800:
                bits += '1'
            else:
                bits = None


def decode_all(pairs):
    """Run Nexus, Rubicson (CRC-8), Prologue, and EV1527 decoders over one pulse sequence."""
    seq = list(pairs)
    out = []
    out.extend(weather.decode_pairs(seq, include_rubicson=True))
    out.extend(decode_prologue(seq))
    out.extend(decode_ev1527(seq))
    return out


def _hist_percentile(hist, p):
    total = sum(hist.values())
    if not total:
        return -128.0
    target = max(1, int(round(p * total)))
    seen = 0
    for val, cnt in sorted(hist.items()):
        seen += cnt
        if seen >= target:
            return round(val, 1)
    return round(max(hist), 1)


def classify_carrier(freq_mhz, seconds=3.0, bw_reg=0xF7, spi=None):
    """Sample RSSI at one sub-GHz frequency and classify CW/spur vs OOK burst vs noise."""
    if not (0.2 <= seconds <= 30.0):
        raise ValueError('seconds must be 0.2..30.0')

    def run_with_spi(dev):
        hist = Counter()
        transitions = 0
        prev_hi = None
        # Short warmup then measure.
        with weather._receiver(dev, freq_mhz=freq_mhz, bw_reg=bw_reg) as read:
            deadline = time.monotonic_ns() + int(seconds * 1_000_000_000)
            vals = []
            while True:
                raw = read()
                if time.monotonic_ns() >= deadline:
                    break
                dbm = weather._rssi_dbm(raw)
                hist[dbm] += 1
                if len(vals) < 4096:
                    vals.append(dbm)
        summary = weather._rssi_summary(hist) or {
            'min': -128.0,
            'median': -128.0,
            'p95': -128.0,
            'max': -128.0,
        }
        p25 = _hist_percentile(hist, 0.25)
        p75 = _hist_percentile(hist, 0.75)
        iqr = round(p75 - p25, 1)
        dyn = round(summary['max'] - summary['min'], 1)
        mid = 0.5 * (summary['min'] + summary['max'])
        for v in vals:
            hi = v >= mid
            if prev_hi is not None and hi != prev_hi:
                transitions += 1
            prev_hi = hi
        if summary['max'] < -86.0 and dyn < 8.0:
            kind = 'noise_floor'
        elif dyn >= 12.0 and transitions >= 10:
            kind = 'ook_or_pulsed'
        elif iqr <= 4.5 and summary['median'] >= -85.0:
            kind = 'steady_cw_or_spur'
        else:
            kind = 'varying_narrowband'
        return {
            'freq_mhz': freq_mhz,
            'seconds': seconds,
            'samples': sum(hist.values()),
            'rssi_dbm': summary,
            'iqr_db': iqr,
            'dynamic_range_db': dyn,
            'mid_transitions': transitions,
            'classification': kind,
        }

    if spi is not None:
        return run_with_spi(spi)

    import fcntl

    import spidev

    with closing(spidev.SpiDev()) as dev:
        dev.open(0, 1)
        fcntl.flock(dev.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run_with_spi(dev)


def bars(report):
    floor = report['band_median_dbm']
    for r in report['channels']:
        above = max(0.0, r['max'] - floor)
        bar = '▮' * min(24, round(above))
        yield f"{r['mhz']:7.3f} MHz  med {r['median']:6.1f}  max {r['max']:6.1f} dBm  {bar}"


def plot_band(report, output, title=None):
    out = Path(output)
    if out.exists():
        raise FileExistsError(f'output already exists: {out}')
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    freqs = [r['mhz'] for r in report['channels']]
    med = [r['median'] for r in report['channels']]
    p95 = [r['p95'] for r in report['channels']]
    mx = [r['max'] for r in report['channels']]

    fig, ax = plt.subplots(figsize=(9.5, 4.4), dpi=130)
    ax.fill_between(freqs, med, mx, color='#93c5fd', alpha=0.4, label='Median to Max')
    ax.plot(freqs, med, '-', color='#475569', linewidth=1.4, label='Median RSSI')
    ax.plot(freqs, p95, '--', color='#2563eb', linewidth=1.4, label='P95 RSSI')
    ax.plot(freqs, mx, 'o-', color='#dc2626', markersize=3.0, linewidth=1.6, label='Peak RSSI')
    ax.axhline(
        report['band_median_dbm'],
        color='#94a3b8',
        linestyle=':',
        linewidth=1.1,
        label=f"Band floor ({report['band_median_dbm']:.1f} dBm)",
    )
    if report['start_mhz'] <= 433.92 <= report['stop_mhz']:
        ax.axvline(433.92, color='#16a34a', linestyle='--', linewidth=1.2, alpha=0.8, label='433.92 MHz ISM')
    ax.set_xlabel('Frequency (MHz)')
    ax.set_ylabel('CC1101 RSSI (dBm)')
    ax.set_title(
        title or f"ESP-Sideband Sub-GHz Band Survey ({report['start_mhz']}–{report['stop_mhz']} MHz · CC1101)"
    )
    ax.grid(True, linestyle='--', alpha=0.35)
    ax.legend(loc='upper right', fontsize=8.5)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--pulses', type=Path, help='decode mark_us gap_us pulse file across all OOK protocols')
    mode.add_argument(
        '--classify', type=float, metavar='MHZ', help='classify carrier vs OOK at one MHz on SPI0.1'
    )
    mode.add_argument('--scan', action='store_true', help='run CC1101 band survey on SPI0.1')
    mode.add_argument('--plot-json', type=Path, help='render saved band survey JSON to PNG')
    ap.add_argument('--seconds', type=float, default=3.0)
    ap.add_argument('--start-mhz', type=float, default=432.80)
    ap.add_argument('--stop-mhz', type=float, default=434.80)
    ap.add_argument('--step-mhz', type=float, default=0.05)
    ap.add_argument('--dwell-ms', type=int, default=40)
    ap.add_argument('--plot', type=Path, help='write PNG chart to this new path')
    ap.add_argument('--graph', action='store_true', help='compact terminal bars for --scan')
    args = ap.parse_args()
    try:
        if args.pulses:
            with args.pulses.open(encoding='ascii') as stream:
                res = {'decoded': decode_all(weather._file_pairs(stream))}
            print(json.dumps(res))
        elif args.classify is not None:
            print(json.dumps(classify_carrier(args.classify, seconds=args.seconds)))
        elif args.plot_json:
            if not args.plot:
                ap.error('--plot-json requires --plot PNG')
            rep = json.loads(args.plot_json.read_text())
            plot_band(rep, args.plot)
            print(json.dumps({'plotted': str(args.plot), 'channels': len(rep['channels'])}))
        else:
            rep = weather.scan_band(args.start_mhz, args.stop_mhz, args.step_mhz, args.dwell_ms)
            if args.plot:
                plot_band(rep, args.plot)
            if args.graph:
                print(*bars(rep), sep='\n')
            else:
                print(json.dumps(rep))
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        ap.error(str(exc))


if __name__ == '__main__':
    main()
