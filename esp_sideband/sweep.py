"""Receive-only XIAO ESP32-C6 sweep. Requires ESP-SDR already running."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
import zlib
from contextlib import closing, contextmanager

from .cap20 import HEADER
from .energy import CENTERS, measure, summarize

REVISION = '3ab3b65bb62f2d9427ee33c2c3b627427e729294'


def require_serial(parser):
    try:
        import serial
    except ImportError:
        parser.error("live C6 commands require PySerial. Install 'esp-sideband[usb]'")
    return serial


def check_binding(port, location, serial_hash):
    from serial.tools.list_ports import comports

    matches = [p for p in comports() if p.device == port]
    if len(matches) != 1:
        raise ValueError('ambiguous or missing port')
    p = matches[0]
    if (
        sys.platform != 'darwin'
        or not port.startswith('/dev/cu.usbmodem')
        or (p.vid, p.pid, p.location) != (0x303A, 0x1001, location)
        or not p.serial_number
        or hashlib.sha256(p.serial_number.encode()).hexdigest() != serial_hash
    ):
        raise ValueError('not the allocated C6')


@contextmanager
def bound_serial(parser, port, location, serial_hash, *, baudrate=115200, timeout=1):
    serial = require_serial(parser)
    check_binding(port, location, serial_hash)
    busy = subprocess.run(
        ['/usr/sbin/lsof', '-nP', '-t', port, port.replace('/cu.', '/tty.')],
        capture_output=True,
        timeout=5,
        check=False,
    )
    if busy.returncode != 1 or busy.stdout or busy.stderr:
        parser.error('port busy or unavailable')
    with serial.Serial(port, baudrate, timeout=timeout, write_timeout=timeout, exclusive=True) as stream:
        check_binding(port, location, serial_hash)
        yield stream


def capture(stream, rounds, settings, gain=None, auto_gain=False):
    def reply(text):
        stream.write((text + '\n').encode('ascii'))
        line = stream.readline(1024)
        if not line.endswith(b'\n') or line.startswith(b'ERR'):
            raise ValueError('ESP-SDR rejected ' + text.split()[0])
        return line

    def set_value(text):
        if reply(text).split()[:1] != [b'OK']:
            raise ValueError('unexpected settings response')

    def grab_burst(mhz, seen):
        set_value(f'FREQ {mhz}')
        time.sleep(0.02)
        m = HEADER.fullmatch(reply('CAP20 16380 6'))
        if not m or int(m[1]) != 16380:
            raise ValueError('bad capture header')
        raw = stream.read(40950)
        if len(raw) != 40950 or zlib.crc32(raw) != int(m[2], 16):
            raise ValueError('damaged burst')
        digest = hashlib.sha256(raw).digest()
        if digest in seen:
            raise ValueError('duplicate burst')
        seen.add(digest)
        return raw

    nonce = f'SYNC {time.monotonic_ns()}'
    stream.reset_input_buffer()
    if reply(nonce).strip() != nonce.encode():
        raise ValueError('sync failed')
    try:
        if reply('INFO').strip() != b'C6SDR 6 burst 16380' or REVISION.encode() not in reply('VERSION?'):
            raise ValueError('requires qualified C6 burst firmware')
        limits = json.loads(reply('LIMITS?').removeprefix(b'LIMITS '))
        lo, hi, step = limits['gain']
        if not (0 <= lo <= hi <= 127 and step >= 1):
            raise ValueError('bad receiver limits')
        if gain is None:
            chosen = lo + (3 * (hi - lo) // (4 * step)) * step
        else:
            if not (lo <= gain <= hi and (gain - lo) % step == 0):
                raise ValueError(f'gain {gain} outside receiver limits [{lo}, {hi}] step {step}')
            chosen = gain
        for pin in (3, 14):
            set_value(f'GPIO {pin} 0')
            time.sleep(0.1)
        set_value('BANDWIDTH 12')
        seen = set()
        probe_history = []
        if auto_gain:
            backoff = max(step, ((hi - lo) // (10 * step)) * step)
            while True:
                set_value(f'GAIN MANUAL {chosen}')
                clipped_total = 0
                for mhz in CENTERS:
                    raw = grab_burst(mhz, seen)
                    _, c = measure(raw)
                    clipped_total += c
                probe_history.append({'gain_index': chosen, 'clipped': clipped_total})
                if clipped_total == 0 or chosen <= lo:
                    break
                chosen = max(lo, chosen - backoff)
            settings['auto_gain'] = True
            settings['probe_history'] = probe_history
        else:
            set_value(f'GAIN MANUAL {chosen}')
        settings.update(gain_index=chosen, rounds=rounds, sample_rate=16000000)
        for i in range(rounds):
            for mhz in CENTERS[:: 1 if i % 2 == 0 else -1]:
                yield mhz, grab_burst(mhz, seen)
    finally:
        reply('RELEASE')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port', required=True)
    p.add_argument('--location', required=True)
    p.add_argument('--serial-sha256', required=True)
    p.add_argument('--rounds', type=int, default=12)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--gain', type=int, help='fixed manual gain index')
    g.add_argument(
        '--auto-gain', action='store_true', help='probe channels and step gain down until unclipped'
    )
    args = p.parse_args()
    if not 1 <= args.rounds <= 32:
        p.error('rounds must be 1..32')
    settings = {}
    with bound_serial(p, args.port, args.location, args.serial_sha256, baudrate=2000000, timeout=3) as stream:
        with closing(
            capture(stream, args.rounds, settings, gain=args.gain, auto_gain=args.auto_gain)
        ) as bursts:
            result = summarize(bursts)
    print(json.dumps({**settings, **result}, allow_nan=False))


if __name__ == '__main__':
    main()
