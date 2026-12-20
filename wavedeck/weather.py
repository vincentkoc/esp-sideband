"""433.92 MHz Nexus outdoor weather sensors: OOK pulse replay or CC1101 RX."""

import argparse
from collections import Counter
from contextlib import closing, contextmanager
import json
import signal
import time


def _weather(word):
    sensor, flags = word >> 28, (word >> 24) & 15
    raw, humidity = (word >> 12) & 4095, word & 255
    if (word >> 8) & 15 != 15 or flags & 3 == 3 or humidity > 100:
        return None

    # Reject Rubicson/TE44 frames: same header, but the final byte is a CRC.
    crc = 0x6C
    for byte in (word >> 12).to_bytes(3, 'big') + b'\xf0':
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x31 if crc & 128 else 0)) & 255
    if humidity == crc:
        return None

    report = {'model': 'Nexus-TH' if humidity else 'Nexus-T', 'id': sensor,
              'channel': (flags & 3) + 1, 'battery_ok': bool(flags & 8),
              'temperature_C': (raw - 4096 if raw & 2048 else raw) / 10}
    if flags & 4:
        report['test'] = True
    if humidity:
        report['humidity'] = humidity
    return report


def decode_pairs(pairs):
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
                    report = _weather(word)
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


# 26 MHz crystal, 433.92 MHz, 162.5 kHz RX bandwidth, async OOK, no sync
# detection (RSSI must keep updating). No GPIO, PATABLE or FIFO accesses.
_RX = {
    0x08: 0x30, 0x0A: 0, 0x0B: 0x06, 0x0C: 0,  # PKTCTRL0, channel, IF, offset
    0x0D: 0x10, 0x0E: 0xB0, 0x0F: 0x71,  # FREQ2..0
    0x10: 0x97, 0x11: 0x32, 0x12: 0x30,  # MDMCFG4..2: 3.8 kbaud
    0x16: 0x07, 0x17: 0x0C, 0x18: 0x18,  # MCSM2..0: stay RX, autocal
    0x1B: 0x04, 0x1C: 0, 0x1D: 0x91,  # AGCCTRL2..0, TI DN022
    0x21: 0x56, 0x2C: 0x81, 0x2D: 0x35,  # FREND1, TEST2, TEST1
}


@contextmanager
def _receiver(spi):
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
    # Autocal also changes FSCAL3..0, independently of explicit writes.
    saved = {a: read(a) for a in (*_RX, *range(0x23, 0x27))}
    try:
        configure(_RX)
        spi.xfer2([0x34], 1000000)  # SRX
        check_state(13)
        time.sleep(0.003)
        yield lambda: read(0x34)  # RSSI
    finally:
        spi.xfer2([0x36], 1000000)  # SIDLE
        check_state(1)
        configure(saved)


def _sample_pairs(read, seconds, threshold, stats, stopped):
    deadline = time.monotonic_ns() + seconds * 1000000000
    start = end = None
    high = False
    while not stopped():
        value = read()
        now = time.monotonic_ns()
        if now >= deadline:
            break
        stats['samples'] += 1
        dbm = (value if value < 128 else value - 256) / 2 - 74
        level = dbm >= (threshold - 3 if high else threshold)
        if level and not high:
            if end is not None:
                yield (end - start) // 1000, (now - end) // 1000
            start, end = now, None
            stats['marks'] += 1
        elif high and not level:
            end = now
        elif end is not None and now - end >= 5000000:
            yield (end - start) // 1000, 5000
            start = end = None
        high = level


def listen(seconds, threshold=-85):
    import fcntl
    import spidev

    if not 1 <= seconds <= 120 or not -110 <= threshold <= -35:
        raise ValueError('expected 1..120 seconds and -110..-35 dBm')
    stats = {'samples': 0, 'marks': 0}
    stopped = False

    def stop(*args):
        nonlocal stopped
        stopped = True

    with closing(spidev.SpiDev()) as spi:
        spi.open(0, 1)
        fcntl.flock(spi.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        handlers = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        try:
            with _receiver(spi) as read:
                pairs = _sample_pairs(read, seconds, threshold, stats, lambda: stopped)
                stats['weather'] = list(decode_pairs(pairs))
        finally:
            for sig, previous in handlers.items():
                signal.signal(sig, previous)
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
    parser.add_argument('--threshold-dbm', type=int, default=-85, help='RSSI gate (default -85)')
    args = parser.parse_args()
    try:
        if args.pulses is not None:
            with open(args.pulses, encoding='ascii') as stream:
                result = {'weather': list(decode_pairs(_file_pairs(stream)))}
        else:
            result = listen(args.listen, args.threshold_dbm)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        parser.error(str(exc))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
