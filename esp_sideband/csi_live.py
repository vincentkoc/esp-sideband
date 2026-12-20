"""Bound USB-serial runner for ESP-Sideband C6 passive Wi-Fi CSI motion monitoring."""

import argparse
import json
import re
import time
from pathlib import Path

from . import motion, sweep


def _exchange(stream, command, pattern):
    stream.write((command + '\n').encode('ascii'))
    stream.flush()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        raw = stream.readline(16385)
        if raw.endswith(b'\n'):
            line = raw.decode('ascii', errors='replace').rstrip('\r\n')
            if re.fullmatch(pattern, line):
                return line
    raise ValueError(f'firmware did not reply with {pattern!r} to {command!r}')


def tune(stream, channel):
    if type(channel) is not int or not 1 <= channel <= 13:
        raise ValueError('channel must be 1..13')
    _exchange(stream, f'CH {channel}', f'OK CH {channel}')


def handshake(stream, channel=None):
    pong = _exchange(stream, 'PING', r'SB/CSI PONG ch=([1-9]|1[0-3])')
    if channel is not None:
        tune(stream, channel)
    return pong, channel if channel is not None else int(pong.split('=')[1])


def stream_csi(
    serial_stream, seconds, channel=None, auto_lock=True, lock_packets=40, graph=False, on_line=None
):
    """Verify SB/CSI firmware, optionally set channel, and feed esp_sideband.motion."""
    pong, current_channel = handshake(serial_stream, channel)
    filt = motion.LinkFilter(lock_packets) if auto_lock else None
    det = motion.Detector()
    total_packets = 0
    bad_lines = 0
    next_ms = 0
    t0 = time.monotonic()
    deadline = t0 + seconds
    while time.monotonic() < deadline:
        raw = serial_stream.readline(16385)
        if not raw:
            continue
        line = raw.decode('ascii', errors='ignore').strip()
        if not line.startswith('CSI_DATA,'):
            continue
        try:
            pkt = motion.parse(line)
        except ValueError:
            bad_lines += 1
            continue
        if pkt is None or pkt[0][1] != current_channel:
            continue
        total_packets += 1
        items = filt.feed(*pkt) if filt is not None else [pkt]
        for item in items:
            res = det.feed(*item)
            if res is None:
                continue
            if on_line is not None and (not graph or res['ms'] >= next_ms):
                on_line(motion.graph(res) if graph else json.dumps(res))
                next_ms = res['ms'] + 100
    elapsed = round(time.monotonic() - t0, 2)
    summary = det.summary() if det.limit is not None else None
    return det, {
        'pong': pong,
        'channel': current_channel,
        'elapsed_s': elapsed,
        'total_csi_packets': total_packets,
        'rate_hz': round(total_packets / max(elapsed, 0.1), 2),
        'bad_lines': bad_lines,
        'auto_locked': auto_lock,
        'other_link_packets_ignored': filt.dropped if filt is not None else 0,
        'motion_summary': summary,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--port', required=True)
    ap.add_argument('--location', required=True)
    ap.add_argument('--serial-sha256', required=True)
    ap.add_argument('--seconds', type=float, default=60.0)
    ap.add_argument('--channel', type=int, help='Wi-Fi channel 1..13')
    ap.add_argument('--lock-packets', type=int, default=40)
    ap.add_argument('--graph', action='store_true', help='stream 24-col bars while capturing')
    ap.add_argument('--plot', type=Path, help='write timeline PNG to this new path')
    ap.add_argument('--title', help='optional chart title')
    args = ap.parse_args()
    if not 15.0 <= args.seconds <= 3600.0:
        ap.error('seconds must be 15..3600')
    if args.lock_packets < 5:
        ap.error('lock-packets must be at least 5')
    if args.channel is not None and not 1 <= args.channel <= 13:
        ap.error('channel must be 1..13')
    with sweep.bound_serial(ap, args.port, args.location, args.serial_sha256) as stream:
        det, report = stream_csi(
            stream,
            args.seconds,
            channel=args.channel,
            auto_lock=True,
            lock_packets=args.lock_packets,
            graph=args.graph,
            on_line=(lambda s: print(s, flush=True)) if args.graph else None,
        )
    if args.plot and det.limit is not None:
        motion.plot_trace(det, args.plot, title=args.title)
    print(json.dumps(report, allow_nan=False))


if __name__ == '__main__':
    main()
