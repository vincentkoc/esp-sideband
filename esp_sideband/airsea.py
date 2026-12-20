"""Count verified decoder records on stdin without retaining aircraft or ship data."""

import argparse
import json
import re
import sys
import time
from collections import Counter
from functools import reduce
from operator import xor
from urllib.request import Request, urlopen

from .adsb import inspect_frame

AVR = re.compile(rb'(?:\*|@[0-9a-fA-F]{12})([0-9a-fA-F]{28});')
AIVDM = re.compile(rb'!(AIVDM,1,1,[0-9]?,[AB],([0-W`-w]+),([0-5]))\*([0-9a-fA-F]{2})')
# Fixed-size AIS messages (ITU-R M.1371), excluding six-bit armoring fill.
AIS_BITS = {
    1: 168,
    2: 168,
    3: 168,
    4: 168,
    9: 168,
    10: 72,
    11: 168,
    18: 168,
    19: 312,
    22: 168,
    23: 160,
    27: 96,
}


def avr_type(line):
    match = AVR.fullmatch(line)
    if not match:
        raise ValueError('invalid AVR frame')
    frame = bytes.fromhex(match[1].decode('ascii'))
    return inspect_frame(frame)['type_code']


def sixbit(char):
    # NMEA armoring skips ASCII X through underscore.
    return char - (48 if char < 96 else 56)


def ais_type(line):
    match = AIVDM.fullmatch(line)
    if not match:
        raise ValueError('invalid single-fragment AIVDM')
    body, payload, fill, checksum = match.groups()
    if reduce(xor, body) != int(checksum, 16):
        raise ValueError('NMEA checksum mismatch')
    fill = int(fill)
    if sixbit(payload[-1]) & ((1 << fill) - 1):
        raise ValueError('nonzero fill bits')
    kind = sixbit(payload[0])
    expected = AIS_BITS.get(kind)
    if kind == 24 and len(payload) >= 7:
        # Part number occupies bits 38..39, inside the seventh symbol.
        part = (sixbit(payload[6]) >> 2) & 3
        expected = {0: 160, 1: 168}.get(part)
    if len(payload) * 6 - fill != expected:
        raise ValueError('unsupported AIS type or incorrect bit length')
    return kind


PARSERS = {'adsb': avr_type, 'ais': ais_type}


def summarize(stream, mode, limit=None, push=None):
    parse = PARSERS[mode]
    types = Counter()
    pending = Counter()
    next_push = 0.0
    records = 0

    def flush():
        if pending:
            push({'mode': mode, 'accepted': sum(pending.values()), 'types': dict(pending)})
            pending.clear()

    # NMEA permits 82 bytes including CRLF. Drain oversized lines in bounded
    # chunks so even a valid-looking suffix cannot start a fresh record.
    while limit is None or records < limit:
        line = stream.readline(83)
        if not line:
            break
        records += 1
        if len(line) > 82:
            while line and not line.endswith(b'\n'):
                line = stream.readline(83)
            continue
        if line.endswith(b'\n'):
            line = line[:-1].removesuffix(b'\r')
        if len(line) > 80:
            continue
        try:
            kind = parse(line)
        except ValueError:
            continue
        types[str(kind)] += 1
        if push is not None:
            # Decoder pipes may never reach EOF. Send deltas so the console counts each frame once.
            pending[str(kind)] += 1
            if time.monotonic() >= next_push:
                flush()
                next_push = time.monotonic() + 1
    flush()
    accepted = sum(types.values())
    return {'mode': mode, 'accepted': accepted, 'rejected': records - accepted, 'types': dict(types)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=PARSERS, help='adsb: AVR DF17; ais: single AIVDM')
    parser.add_argument('--limit', type=int, help='stop after this many input lines')
    parser.add_argument('--push', metavar='URL', help='post aggregate summary to console /api/ingest/airsea')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')

    def push(batch):
        req = Request(
            args.push.rstrip('/') + '/api/ingest/airsea',
            data=json.dumps(batch).encode(),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with urlopen(req, timeout=5):
            pass

    try:
        summary = summarize(sys.stdin.buffer, args.mode, args.limit, push if args.push else None)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary['accepted'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
