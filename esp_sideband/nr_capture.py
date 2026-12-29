"""Collect one terrestrial NR dwell on a bound C6 with Observatory firmware."""

import argparse
import json
import os
import re
import struct
import tempfile
import time
from pathlib import Path

from . import nr, sweep


def capture(stream, output, lo, antenna, frames):
    def command(text, pattern):
        stream.write((text + '\n').encode('ascii'))
        line = stream.readline(512)
        if not line.endswith(b'\n') or not re.fullmatch(pattern, line.strip()):
            raise ValueError('unexpected C6 reply: ' + text.split()[0])
        return line.strip()

    def audit():
        return command('TXAUDIT', rb'TXAUDIT rx_only=1 boot_cal_tones=\d+ after_boot_blocked=0 slots=\d+')

    stream.reset_input_buffer()
    nonce = f'SYNC {time.monotonic_ns() % 1000000000}'
    command(nonce, nonce.encode())
    command('FSID', rb'FSID chip=esp32c6 cpu_mhz=160 .*')
    before = audit()
    if float(command('TEMP', rb'TEMP -?\d+(?:\.\d+)?').split()[1]) >= 53:
        raise ValueError('C6 too warm')
    try:
        for setting in (f'ANT {antenna}', 'BANDWIDTH 14', 'FREQ 2437', 'GAIN MANUAL 75', f'FREQ {lo}'):
            command(setting, rb'OK(?: .*)?')
        stream.write(f'TB {frames} 16380 6 4 15 800000 0 0 197920\n'.encode())
        size = 52 + 16380 + 4
        for _ in range(frames):
            raw = stream.read(size)
            if len(raw) != size or raw[:4] != b'FSB1':
                raise ValueError('incomplete C6 burst')
            output.write(struct.pack('<cId', b'F', size + 8, time.time()) + raw)
        if stream.readline(8) not in (b'\n', b'\r\n') or not re.fullmatch(
            rb'TBEND done sent=%d bad=0 temp=-?\d+(?:\.\d+)? tones_after=0' % frames,
            stream.readline(256).strip(),
        ):
            raise ValueError('incomplete burst or failed tone audit')
        if audit() != before:
            raise ValueError('C6 audit changed')
    finally:
        stream.write(b'ANT 0\n')
        stream.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--port', required=True)
    parser.add_argument('--location', required=True)
    parser.add_argument('--serial-sha256', required=True)
    parser.add_argument('--lo-mhz', required=True, type=int)
    parser.add_argument('--antenna', required=True, choices=(0, 1), type=int)
    parser.add_argument('--frames', type=int, default=170)
    args = parser.parse_args()
    if not 20 <= args.frames <= 600 or not 1777 <= args.lo_mhz <= 2929:
        parser.error('expected 20..600 frames and a C6 LO in 1777..2929 MHz')
    if os.path.lexists(args.output):
        parser.error('output already exists')
    try:
        with tempfile.NamedTemporaryFile(dir=args.output.parent) as tmp:
            with sweep.bound_serial(
                parser, args.port, args.location, args.serial_sha256, baudrate=921600, timeout=2
            ) as stream:
                capture(stream, tmp, args.lo_mhz, args.antenna, args.frames)
            tmp.flush()
            if nr.capture_info(Path(tmp.name)) != (args.lo_mhz, args.frames):
                raise ValueError('unexpected capture tuning or length')
            os.link(tmp.name, args.output)
        print(json.dumps({'mode': 'nr-capture', 'snapshots': args.frames}))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
