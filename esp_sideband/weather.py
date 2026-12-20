"""433 MHz outdoor weather sensors and CC1101 sub-GHz RX / band survey."""

import argparse
import json
import math
import signal
import statistics
import time
from collections import Counter
from contextlib import closing, contextmanager


def _rubicson_crc(word):
    crc = 0x6C
    for byte in (word >> 12).to_bytes(3, 'big') + b'\xf0':
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x31 if crc & 128 else 0)) & 255
    return crc


def _weather(word, include_rubicson=False):
    sensor, flags = word >> 28, (word >> 24) & 15
    raw, humidity = (word >> 12) & 4095, word & 255
    if (word >> 8) & 15 != 15 or flags & 3 == 3:
        return None
    temp = (raw - 4096 if raw & 2048 else raw) / 10
    if humidity == _rubicson_crc(word):
        if not include_rubicson:
            return None
        report = {
            'model': 'Rubicson-Temperature',
            'id': sensor,
            'channel': (flags & 3) + 1,
            'battery_ok': bool(flags & 8),
            'temperature_C': temp,
        }
        if flags & 4:
            report['test'] = True
        return report
    if humidity > 100:
        return None
    report = {
        'model': 'Nexus-TH' if humidity else 'Nexus-T',
        'id': sensor,
        'channel': (flags & 3) + 1,
        'battery_ok': bool(flags & 8),
        'temperature_C': temp,
    }
    if flags & 4:
        report['test'] = True
    if humidity:
        report['humidity'] = humidity
    return report


def decode_pairs(pairs, include_rubicson=False):
    """Yield once on the third identical row per burst (mark, space in us)."""
    counts = Counter()
    bits = ''
    rows = 0
    for mark, gap in pairs:
        if gap >= 3000:
            if bits and 200 <= mark <= 850 and len(bits) in (36, 37):
                word = int(bits[:36], 2)
                counts[word] += 1
                if counts[word] == 3:
                    report = _weather(word, include_rubicson=include_rubicson)
                    if report:
                        yield report
            rows += 1
            bits = ''
            if gap >= 5000 or rows >= 13:  # initial sync + 12 repeats
                counts.clear()
                rows = 0
        elif bits is not None:
            if not 200 <= mark <= 850 or len(bits) >= 37:
                bits = None
            elif 550 <= gap <= 1400:
                bits += '0'
            elif 1550 <= gap <= 2500 and len(bits) < 36:
                bits += '1'
            else:
                bits = None


def _freq_regs(mhz):
    """CC1101 FREQ2..0 for a 26 MHz crystal."""
    if not (300.0 <= mhz <= 928.0):
        raise ValueError(f'frequency {mhz} MHz outside CC1101 range')
    word = round(mhz / 26.0 * 65536)
    return (word >> 16) & 0xFF, (word >> 8) & 0xFF, word & 0xFF


def _rssi_dbm(raw):
    return (raw if raw < 128 else raw - 256) / 2 - 74


# 26 MHz crystal, 433.92 MHz, 162.5 kHz RX bandwidth, async OOK, no sync
# detection (RSSI must keep updating). No GPIO, PATABLE or FIFO accesses.
_RX = {
    0x08: 0x30,
    0x0A: 0,
    0x0B: 0x06,
    0x0C: 0,  # PKTCTRL0, channel, IF, offset
    0x0D: 0x10,
    0x0E: 0xB0,
    0x0F: 0x71,  # FREQ2..0
    0x10: 0x97,
    0x11: 0x32,
    0x12: 0x30,  # MDMCFG4..2: 3.8 kbaud
    0x16: 0x07,
    0x17: 0x0C,
    0x18: 0x18,  # MCSM2..0: stay RX, autocal
    0x1B: 0x04,
    0x1C: 0,
    0x1D: 0x91,  # AGCCTRL2..0, TI DN022
    0x21: 0x56,
    0x2C: 0x81,
    0x2D: 0x35,  # FREND1, TEST2, TEST1
}


@contextmanager
def _receiver(spi, freq_mhz=433.92, bw_reg=None):
    def read(addr):
        # Status registers require burst-read addressing even for one byte.
        return spi.xfer2([addr | (0xC0 if addr >= 0x30 else 0x80), 0], 1000000)[1]

    def configure(settings):
        for addr, value in settings.items():
            spi.xfer2([addr, value], 1000000)
        if any(read(addr) != value for addr, value in settings.items()):
            raise RuntimeError('CC1101 register verification failed')

    def check_state(expected):
        for _ in range(20):
            if read(0x35) & 31 == expected and read(0x35) & 31 == expected:
                return
            time.sleep(0.001)
        raise RuntimeError('CC1101 state change failed')

    if spi.mode != 0 or read(0x30) != 0 or read(0x31) not in (4, 0x14):
        raise RuntimeError('expected mode-0 CC1101 on SPI0.1')
    if read(0x35) & 31 != 1 or read(0x35) & 31 != 1:
        raise RuntimeError('CC1101 not idle')
    cfg = dict(_RX)
    f2, f1, f0 = _freq_regs(freq_mhz)
    cfg[0x0D], cfg[0x0E], cfg[0x0F] = f2, f1, f0
    if bw_reg is not None:
        cfg[0x10] = bw_reg
    # Autocal also changes FSCAL3..0, independently of explicit writes.
    saved = {a: read(a) for a in (*cfg, *range(0x23, 0x27))}
    try:
        configure(cfg)
        spi.xfer2([0x34], 1000000)  # SRX
        check_state(13)
        time.sleep(0.003)
        yield lambda: read(0x34)  # RSSI
    finally:
        spi.xfer2([0x36], 1000000)  # SIDLE
        check_state(1)
        configure(saved)


def _rssi_summary(hist):
    total = sum(hist.values())
    if not total:
        return None
    items = sorted(hist.items())

    def pct(p):
        target = max(1, int(round(p * total)))
        seen = 0
        for val, cnt in items:
            seen += cnt
            if seen >= target:
                return round(val, 1)
        return round(items[-1][0], 1)

    return {
        'min': round(items[0][0], 1),
        'median': pct(0.50),
        'p95': pct(0.95),
        'max': round(items[-1][0], 1),
    }


def _sample_pairs(read, seconds, threshold, stats, stopped, rssi_hist=None, pulse_summary=None):
    deadline = time.monotonic_ns() + seconds * 1000000000
    start = end = None
    high = False
    marks = []
    gaps = []
    while not stopped():
        value = read()
        now = time.monotonic_ns()
        if now >= deadline:
            break
        stats['samples'] += 1
        dbm = _rssi_dbm(value)
        if rssi_hist is not None:
            rssi_hist[dbm] += 1
        level = dbm >= (threshold - 3 if high else threshold)
        if level and not high:
            if end is not None:
                m_us, g_us = (end - start) // 1000, (now - end) // 1000
                if pulse_summary is not None and len(marks) < 4096:
                    marks.append(m_us)
                    gaps.append(g_us)
                yield m_us, g_us
            start, end = now, None
            stats['marks'] += 1
        elif high and not level:
            end = now
        elif end is not None and now - end >= 5000000:
            m_us = (end - start) // 1000
            if pulse_summary is not None and len(marks) < 4096:
                marks.append(m_us)
                gaps.append(5000)
            yield m_us, 5000
            start = end = None
        high = level
    if pulse_summary is not None:
        pulse_summary['pairs'] = len(marks)
        if marks:
            pulse_summary['mark_median_us'] = int(round(statistics.median(marks)))
            pulse_summary['gap_median_us'] = int(round(statistics.median(gaps)))


def _measure_floor(read, duration_s, stopped):
    deadline = time.monotonic_ns() + int(duration_s * 1_000_000_000)
    hist = Counter()
    while not stopped():
        val = read()
        if time.monotonic_ns() >= deadline:
            break
        hist[_rssi_dbm(val)] += 1
    summary = _rssi_summary(hist)
    return summary['median'] if summary else -100.0


def scan_band(start_mhz=433.05, stop_mhz=434.79, step_mhz=0.05, dwell_ms=40, spi=None):
    """Receive-only CC1101 RSSI survey across a sub-GHz band."""
    if (
        not 300.0 <= start_mhz < stop_mhz <= 928.0
        or not math.isfinite(step_mhz)
        or step_mhz < 0.001
        or not 5 <= dwell_ms <= 500
    ):
        raise ValueError('invalid band scan parameters')
    # Count whole intervals only. Rounding the ratio can tune past the requested stop.
    steps = math.floor((stop_mhz - start_mhz) / step_mhz + 1e-9) + 1
    if steps > 200:
        raise ValueError('too many frequency steps (max 200)')

    def run_with_spi(dev):
        # 58 kHz RX bandwidth (MDMCFG4=0xF7) gives sharper frequency resolution.
        rows = []
        for idx in range(steps):
            mhz = min(stop_mhz, max(start_mhz, round(start_mhz + idx * step_mhz, 3)))
            hist = Counter()
            with _receiver(dev, freq_mhz=mhz, bw_reg=0xF7) as read:
                deadline = time.monotonic_ns() + dwell_ms * 1_000_000
                while True:
                    val = read()
                    if time.monotonic_ns() >= deadline:
                        break
                    hist[_rssi_dbm(val)] += 1
            summary = _rssi_summary(hist) or {'min': -128.0, 'median': -128.0, 'p95': -128.0, 'max': -128.0}
            rows.append({'mhz': mhz, 'samples': sum(hist.values()), **summary})
        medians = [r['median'] for r in rows]
        floor = round(statistics.median(medians), 1)
        peaks = sorted(rows, key=lambda r: (r['max'], r['p95']), reverse=True)[:5]
        return {
            'start_mhz': start_mhz,
            'stop_mhz': stop_mhz,
            'step_mhz': step_mhz,
            'dwell_ms': dwell_ms,
            'band_median_dbm': floor,
            'top_peaks': peaks,
            'channels': rows,
        }

    if spi is not None:
        return run_with_spi(spi)

    import fcntl

    import spidev

    with closing(spidev.SpiDev()) as dev:
        dev.open(0, 1)
        fcntl.flock(dev.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run_with_spi(dev)


def listen(
    seconds, threshold=-85, auto_threshold=False, margin_db=12, freq_mhz=433.92, include_rubicson=False
):
    import fcntl

    import spidev

    if not 1 <= seconds <= 120 or not -110 <= threshold <= -35:
        raise ValueError('expected 1..120 seconds and -110..-35 dBm')
    stats = {'samples': 0, 'marks': 0, 'freq_mhz': freq_mhz}
    rssi_hist = Counter()
    pulse_summary = {}
    stopped = False

    def stop(*args):
        nonlocal stopped
        stopped = True

    with closing(spidev.SpiDev()) as spi:
        spi.open(0, 1)
        fcntl.flock(spi.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        handlers = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        try:
            with _receiver(spi, freq_mhz=freq_mhz) as read:
                if auto_threshold:
                    floor = _measure_floor(read, 1.0, lambda: stopped)
                    threshold = max(-110, min(-35, int(round(floor + margin_db))))
                    stats['ambient_floor_dbm'] = round(floor, 1)
                stats['threshold_dbm'] = threshold
                pairs = _sample_pairs(
                    read,
                    seconds,
                    threshold,
                    stats,
                    lambda: stopped,
                    rssi_hist=rssi_hist,
                    pulse_summary=pulse_summary,
                )
                stats['weather'] = list(decode_pairs(pairs, include_rubicson=include_rubicson))
        finally:
            for sig, previous in handlers.items():
                signal.signal(sig, previous)
    stats['rssi_dbm'] = _rssi_summary(rssi_hist)
    stats['pulses'] = pulse_summary
    return stats


def _file_pairs(stream):
    for n, line in enumerate(stream, 1):
        if n > 100000 or len(line) > 64:
            raise ValueError('pulse file too large')
        mark, gap = map(int, line.split())
        if min(mark, gap) <= 0:
            raise ValueError('expected positive durations in microseconds')
        yield mark, gap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--pulses', metavar='FILE', help='mark_us gap_us per line')
    source.add_argument('--listen', type=int, metavar='SECONDS', help='SPI0.1 RX for 1..120 seconds')
    source.add_argument('--scan-band', action='store_true', help='survey 433.05..434.79 MHz RSSI on SPI0.1')
    parser.add_argument('--threshold-dbm', type=int, default=-85, help='RSSI gate (default -85)')
    parser.add_argument(
        '--auto-threshold', action='store_true', help='calibrate gate to 1 s noise floor + margin'
    )
    parser.add_argument('--margin-db', type=int, default=12, help='auto-threshold margin above floor')
    parser.add_argument('--freq-mhz', type=float, default=433.92, help='center frequency in MHz')
    parser.add_argument(
        '--include-rubicson', action='store_true', help='also decode CRC-8 validated Rubicson/TE44 frames'
    )
    parser.add_argument('--start-mhz', type=float, default=433.05)
    parser.add_argument('--stop-mhz', type=float, default=434.79)
    parser.add_argument('--step-mhz', type=float, default=0.05)
    parser.add_argument('--dwell-ms', type=int, default=40)
    args = parser.parse_args()
    try:
        if args.pulses is not None:
            with open(args.pulses, encoding='ascii') as stream:
                result = {
                    'weather': list(decode_pairs(_file_pairs(stream), include_rubicson=args.include_rubicson))
                }
        elif args.scan_band:
            result = scan_band(args.start_mhz, args.stop_mhz, args.step_mhz, args.dwell_ms)
        else:
            result = listen(
                args.listen,
                args.threshold_dbm,
                auto_threshold=args.auto_threshold,
                margin_db=args.margin_db,
                freq_mhz=args.freq_mhz,
                include_rubicson=args.include_rubicson,
            )
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        parser.error(str(exc))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
