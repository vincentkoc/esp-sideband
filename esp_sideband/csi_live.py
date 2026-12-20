"""Bound USB-serial runner for ESP-Sideband C6 passive Wi-Fi CSI motion monitoring."""
import argparse
import json
from pathlib import Path
import subprocess
import time

from . import motion, sweep


def stream_csi(serial_stream, seconds, channel=None, auto_lock=True, lock_packets=40,
               graph=False, on_line=None):
    """Verify SB/CSI firmware, optionally set channel, and feed esp_sideband.motion."""
    def send_expect(cmd, prefix):
        serial_stream.write((cmd + '\n').encode('ascii'))
        serial_stream.flush()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            raw = serial_stream.readline(16385)
            if not raw:
                continue
            line = raw.decode('ascii', errors='ignore').strip()
            if line.startswith(prefix):
                return line
        raise ValueError(f'firmware did not reply with {prefix!r} to {cmd!r}')

    pong = send_expect('PING', 'SB/CSI PONG')
    if channel is not None:
        if not 1 <= channel <= 13:
            raise ValueError('channel must be 1..13')
        send_expect(f'CH {channel}', f'OK CH {channel}')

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
        if pkt is None:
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
    serial = sweep.require_serial(ap)
    binding = (args.port, args.location, args.serial_sha256)
    sweep.check_binding(*binding)
    busy = subprocess.run(['/usr/sbin/lsof', '-nP', '-t', args.port,
                           args.port.replace('/cu.', '/tty.')], capture_output=True, timeout=5)
    if busy.returncode != 1 or busy.stdout or busy.stderr:
        ap.error('port busy or unavailable')
    with serial.Serial(args.port, 115200, timeout=1.0, write_timeout=1.0, exclusive=True) as stream:
        sweep.check_binding(*binding)
        det, report = stream_csi(
            stream, args.seconds, channel=args.channel, auto_lock=True,
            lock_packets=args.lock_packets, graph=args.graph,
            on_line=(lambda s: print(s, flush=True)) if args.graph else None,
        )
    if args.plot and det.limit is not None:
        motion.plot_trace(det, args.plot, title=args.title)
    print(json.dumps(report, allow_nan=False))


if __name__ == '__main__':
    main()
