"""Map 2.4 GHz energy, not packets. Input: 16 MS/s ESP-SDR CAP20 bursts."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from . import cap20, sdr

CENTERS = tuple(range(2405, 2481, 5))

WIFI_OVERLAP = {
    11: 'WiFi 1',
    12: 'WiFi 1',
    13: 'WiFi 1',
    14: 'WiFi 1',
    15: 'gap',
    16: 'WiFi 6',
    17: 'WiFi 6',
    18: 'WiFi 6',
    19: 'WiFi 6',
    20: 'gap',
    21: 'WiFi 11',
    22: 'WiFi 11',
    23: 'WiFi 11',
    24: 'WiFi 11',
    25: 'edge',
    26: 'edge',
}


def measure(raw):
    """Central 2 MHz. Suppress LO leakage and discard clipped windows."""
    samples = np.array(cap20.decode(raw))
    if len(samples) < 256 or not np.any(samples != samples[0]):
        raise ValueError('short or flat burst')
    frames = samples[: len(samples) // 256 * 256].reshape(-1, 256)
    clipped = (np.maximum(abs(frames.real), abs(frames.imag)) >= 510).any(axis=1)
    baseband = frames - frames.mean(axis=1, keepdims=True)
    hz, power = sdr.spectra(baseband.ravel(), 16_000_000, 256)
    band = (abs(hz) >= 125_000) & (abs(hz) <= 1_000_000)
    # Undo the Hann window's equivalent noise bandwidth, in FFT bins.
    win = np.hanning(256)
    enbw = len(win) * np.sum(win**2) / win.sum() ** 2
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
        total = len(samples) + clips[mhz]
        rows.append(
            dict(
                channel=ch,
                mhz=mhz,
                wifi=WIFI_OVERLAP.get(ch, ''),
                windows=len(samples),
                clipped=clips[mhz],
                clipped_pct=round(100 * clips[mhz] / total, 2),
                p10_dbfs=round(float(floor), 2),
                p95_dbfs=round(float(peak), 2),
                elevated_pct=round(100 * int(count) / len(samples), 2),
            )
        )
    return {'margin_db': margin, 'window_us': 16, 'channels': rows}


def _aligned_channels(baseline, active):
    """Use the same (channel, center) pairs for numeric and plotted comparisons."""
    base = baseline['channels']
    act_by_ch = {r['channel']: r for r in active['channels']}
    if (
        len(act_by_ch) != len(active['channels'])
        or len(base) != len(act_by_ch)
        or {r['channel'] for r in base} != act_by_ch.keys()
        or any(act_by_ch[r['channel']]['mhz'] != r['mhz'] for r in base)
    ):
        raise ValueError('reports have different channel grids')
    return [act_by_ch[r['channel']] for r in base]


def compare(baseline, active):
    """Diff two 2.4 GHz energy reports channel-by-channel."""
    pairs = zip(baseline['channels'], _aligned_channels(baseline, active))
    rows = []
    for b, a in sorted(pairs, key=lambda pair: pair[0]['channel']):
        ch = b['channel']
        rows.append(
            dict(
                channel=ch,
                mhz=b['mhz'],
                wifi=WIFI_OVERLAP.get(ch, ''),
                base_p95_dbfs=b['p95_dbfs'],
                active_p95_dbfs=a['p95_dbfs'],
                delta_p95_db=round(a['p95_dbfs'] - b['p95_dbfs'], 2),
                delta_p10_db=round(a['p10_dbfs'] - b['p10_dbfs'], 2),
                base_elevated_pct=b['elevated_pct'],
                active_elevated_pct=a['elevated_pct'],
                delta_elevated_pct=round(a['elevated_pct'] - b['elevated_pct'], 2),
                clipped=b.get('clipped', 0) + a.get('clipped', 0),
            )
        )
    return {
        'gain_match': baseline.get('gain_index') == active.get('gain_index'),
        'baseline_gain': baseline.get('gain_index'),
        'active_gain': active.get('gain_index'),
        'channels': rows,
    }


def bars(report):
    for r in report['channels']:
        wifi = r.get('wifi') or WIFI_OVERLAP.get(r['channel'], '')
        warning = f"  ! {r['clipped']} clipped" if r['clipped'] else ''
        yield (
            f"{r['channel']:2} {r['mhz']} MHz ({wifi:7}) {r['p95_dbfs']:6.1f} dBFS "
            f"{r['elevated_pct']:5.1f}% " + '▮' * round(r['elevated_pct'] / 4) + warning
        )


def compare_bars(diff):
    for r in diff['channels']:
        warn = f"  ! {r['clipped']} clipped" if r['clipped'] else ''
        yield (
            f"{r['channel']:2} {r['mhz']} MHz ({r['wifi']:7}) "
            f"dP95 {r['delta_p95_db']:+5.1f} dB  "
            f"elev {r['base_elevated_pct']:5.1f}% -> {r['active_elevated_pct']:5.1f}% "
            f"({r['delta_elevated_pct']:+5.1f}%){warn}"
        )


def plot(report, output, compare_report=None, title=None):
    """Render a 2.4 GHz channel energy and occupancy chart to a new PNG."""
    out = Path(output)
    if out.exists():
        raise FileExistsError(f'output already exists: {out}')
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    active = _aligned_channels(report, compare_report) if compare_report is not None else []
    chs = [r['channel'] for r in report['channels']]
    p10 = [r['p10_dbfs'] for r in report['channels']]
    p95 = [r['p95_dbfs'] for r in report['channels']]
    elev = [r['elevated_pct'] for r in report['channels']]
    clips = [r.get('clipped', 0) for r in report['channels']]

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6.2), sharex=True, dpi=140)
    wifi_bands = [
        (10.6, 14.4, 'Wi-Fi Ch 1', '#dbeafe'),
        (15.6, 19.4, 'Wi-Fi Ch 6', '#dcfce7'),
        (20.6, 24.4, 'Wi-Fi Ch 11', '#fee2e2'),
    ]
    for ax in (ax1, ax2):
        for lo, hi, label, color in wifi_bands:
            ax.axvspan(lo, hi, color=color, alpha=0.45, zorder=0)
        ax.grid(axis='y', linestyle='--', alpha=0.4)

    for lo, hi, label, _ in wifi_bands:
        ax1.text(
            (lo + hi) / 2,
            0.96,
            label,
            transform=ax1.get_xaxis_transform(),
            ha='center',
            va='top',
            fontsize=8.5,
            fontweight='bold',
            color='#334155',
        )

    ax1.plot(chs, p10, 'o--', color='#64748b', label='P10 floor (baseline)', linewidth=1.5)
    ax1.plot(chs, p95, 's-', color='#1d4ed8', label='P95 peak (baseline)', linewidth=2.0)
    if compare_report is not None:
        cp95 = [r['p95_dbfs'] for r in active]
        ax1.plot(chs, cp95, '^-', color='#dc2626', label='P95 peak (active)', linewidth=2.0)
    ax1.set_ylabel('Central 2 MHz power (dBFS)')
    gain_note = f"gain={report['gain_index']}" if 'gain_index' in report else 'fixed gain'
    total_clip = sum(clips) + sum(r.get('clipped', 0) for r in active)
    clip_note = f"{total_clip} clipped" if total_clip else '0 clipped'
    ax1.set_title(title or f"ESP-Sideband 2.4 GHz Energy Map (XIAO ESP32-C6 · {gain_note} · {clip_note})")
    ax1.legend(loc='lower left', fontsize=8.5)

    x = np.array(chs, dtype=float)
    if compare_report is not None:
        celev = [r['elevated_pct'] for r in active]
        ax2.bar(x - 0.18, elev, width=0.35, color='#2563eb', label='Baseline elevated %', zorder=2)
        ax2.bar(x + 0.18, celev, width=0.35, color='#dc2626', label='Active elevated %', zorder=2)
        ax2.legend(loc='upper left', fontsize=8.5)
    else:
        colors = ['#f97316' if c > 0 else '#2563eb' for c in clips]
        ax2.bar(x, elev, width=0.62, color=colors, zorder=2)
        for xi, ei, ci in zip(x, elev, clips):
            if ci > 0:
                ax2.text(xi, ei + 1.0, f'!{ci}', ha='center', va='bottom', fontsize=7.5, color='#c2410c')

    ax2.set_ylabel(f"Windows >= P10+{report.get('margin_db', 10)} dB (%)")
    ax2.set_xlabel('IEEE 802.15.4 / Zigbee Channel (center MHz)')
    ax2.set_xticks(chs)
    ax2.set_xticklabels([f"{r['channel']}\n{r['mhz']}" for r in report['channels']], fontsize=8)
    top = max(elev + [r['elevated_pct'] for r in active])
    ax2.set_ylim(0, max(30, top * 1.25))

    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path, nargs='?')
    parser.add_argument('--compare', type=Path, help='active sweep JSON to compare against report')
    parser.add_argument('--plot', type=Path, help='write PNG chart to this new path')
    parser.add_argument('--title', help='optional chart title')
    args = parser.parse_args()
    data = json.loads(args.report.read_text() if args.report else sys.stdin.read())
    other = json.loads(args.compare.read_text()) if args.compare else None
    if args.plot:
        plot(data, args.plot, compare_report=other, title=args.title)
    if other is not None:
        diff = compare(data, other)
        if not diff['gain_match']:
            print(
                f"warning: gain mismatch ({diff['baseline_gain']} vs {diff['active_gain']})", file=sys.stderr
            )
        print('ch  center    band       dP95      elevated windows')
        print(*compare_bars(diff), sep='\n')
    else:
        print('ch  center    band        p95        elevated windows')
        print(*bars(data), sep='\n')


if __name__ == '__main__':
    main()
