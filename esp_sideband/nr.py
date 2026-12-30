"""Offline 5G NR replay via an explicitly selected external Observatory build."""

import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import zlib
from collections import defaultdict

REVISION = '80c5b529b0a52c72a9b749146e37232a93584604'
RECORD = struct.Struct('<cI')
# Host timestamp, FSB1 magic, timing metadata, samples, LO, rate, format, gain/DC/clip, bytes.
FRAME = struct.Struct('<8x4s28xHHBB10xI')


def capture_info(path, *, snapshots=None):
    """Reject incomplete or mixed captures rather than decoding just a valid prefix."""
    lo = None
    count = 0
    if not path.is_file():
        raise ValueError('expected a local FSB1 recording')
    with path.open('rb') as stream:
        while record := stream.read(RECORD.size):
            if len(record) != RECORD.size:
                raise ValueError('truncated record header')
            tag, length = RECORD.unpack(record)
            if length > 131072:
                raise ValueError('oversized record')
            payload = stream.read(length)
            if len(payload) != length:
                raise ValueError('truncated record')
            if tag != b'F':
                continue
            if length != FRAME.size + 16380 + 4:
                raise ValueError('unexpected FSB1 frame length')
            if zlib.crc32(payload[8:-4]) != int.from_bytes(payload[-4:], 'little'):
                raise ValueError('FSB1 checksum mismatch')
            magic, samples, mhz, rate, fmt, size = FRAME.unpack_from(payload)
            if (magic, samples, rate, fmt, size) != (b'FSB1', 16380, 6, 4, 16380):
                raise ValueError('expected 16 MS/s, 4-bit FSB1 snapshots')
            if not mhz or lo not in (None, mhz):
                raise ValueError('expected a single nonzero LO')
            lo = mhz
            count += 1
            if snapshots is not None and count <= 600:
                # FSB1 board start tick follows the host timestamp, magic and sequence.
                snapshots.append((struct.unpack_from('<Q', payload, 16)[0], payload[FRAME.size : -4]))
    if not 20 <= count <= 600:
        raise ValueError('expected 20–600 FSB1 snapshots per replay')
    return lo, count


def _run(command, stage):
    # Do not forward decoder diagnostics, which can contain capture data and paths.
    env = os.environ.copy()
    for key in ('NR_CTL', 'NR_SHUFFLE'):
        env.pop(key, None)
    try:
        return subprocess.run(command, check=True, capture_output=True, timeout=120, env=env).stdout
    except subprocess.TimeoutExpired:
        raise ValueError(f'{stage} timed out') from None
    except (OSError, subprocess.CalledProcessError):
        raise ValueError(f'{stage} failed; check the external checkout and build (docs/nr.md)') from None


def _cells(command, mode, lo, count, scs, *, raster=None):
    data = json.loads(_run(command, mode))
    if not isinstance(data, dict) or (
        data.get('mode'),
        data.get('lo_mhz'),
        data.get('snapshots'),
        data.get('scs_khz'),
    ) != (mode, lo, count, scs):
        raise ValueError('unexpected NR decoder metadata')
    rows = data.get('cells')
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError('invalid NR decoder cells')
    if raster is not None:
        if data.get('raster_points') != len(raster) or any(row.get('fc_mhz') not in raster for row in rows):
            raise ValueError('unexpected n38 synchronization raster')
    return rows


def _n38_raster(lo):
    # TS 38.104 5.4.3, n38 Case C, limited to the sync decoder's ±5.08 MHz.
    frequencies = []
    for gscn in range(6437, 6539):
        n, offset = divmod(gscn + 1, 3)
        khz = 1200 * n + 50 + 100 * offset
        if abs(khz - lo * 1000) <= 5080:
            frequencies.append(khz / 1000)
    return frequencies


def _row12_build(directory, stock):
    # Only pdsch.py differs. The other runtime files must match the trusted local build.
    directory = directory.resolve()
    expected = 'cc49134df2d159d00b8e4e60a384b7a0d09f740dc4d11e9a749ced76c5a03faa'
    with (directory / 'pdsch.py').open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError('row 12 decoder digest mismatch')
    for name in (
        'nr_decode.py',
        'nrmib.py',
        'type0.py',
        'tables38212.py',
        'sib1head.py',
        '5G_bg2.csv',
        'polar_scl.so',
    ):
        if (directory / name).read_bytes() != (stock / name).read_bytes():
            raise ValueError(f'row 12 build differs from Observatory: {name}')
    return directory


def replay(
    path,
    observatory,
    scs,
    ppm,
    broadcast=False,
    *,
    n38_sync=None,
    sha256=None,
    row12_dir=None,
    networks=False,
):
    if networks and not broadcast:
        raise ValueError('supply --broadcast with --networks')
    if row12_dir is not None and not broadcast:
        raise ValueError('supply --broadcast with --row12-dir')
    auto = ppm == 'auto'
    if scs not in (15, 30) or (not auto and (not math.isfinite(ppm) or abs(ppm) > 1000)):
        raise ValueError('expected 15 or 30 kHz spacing and a finite correction within ±1000 ppm')
    snapshots = [] if auto else None
    lo, count = capture_info(path, snapshots=snapshots)
    if (n38_sync is None) != (sha256 is None):
        raise ValueError('supply --n38-sync and --sha256 together')
    raster = None
    if n38_sync is not None:
        raster = _n38_raster(lo)
        if scs != 30 or not raster:
            raise ValueError('expected --scs-khz 30 and a recording overlapping the n38 raster')
        n38_sync = n38_sync.resolve()
        with n38_sync.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != sha256.lower():
                raise ValueError('n38 sync decoder digest mismatch')
    if auto:
        from .nr_clock import estimate_ppm

        ppm = estimate_ppm(snapshots)
    root = observatory.resolve()
    if (
        not (root / '.git').exists()
        or _run(['git', '-C', root, 'rev-parse', 'HEAD'], 'git').strip() != REVISION.encode()
    ):
        raise ValueError(f'expected an Observatory checkout at {REVISION}')
    decoders = root / 'decoders'
    broadcast_dir = decoders / 'nr'
    if row12_dir is not None:
        broadcast_dir = _row12_build(row12_dir, broadcast_dir)
    capture = path.resolve()
    sync = [n38_sync or decoders / 'nr_sync', capture, str(lo), str(ppm), str(scs)]
    rows = _cells(sync, 'nr', lo, count, scs, raster=raster)
    groups = defaultdict(list)
    pss_only = 0
    for row in rows:
        pci, fc = row.get('pci'), row.get('fc_mhz')
        if row.get('tier') == 'PSS' and pci is None:
            pss_only += 1
            continue
        if row.get('tier') != 'SSS' or type(pci) is not int or not 0 <= pci <= 1007:
            raise ValueError('invalid NR synchronization result')
        if type(fc) not in (float, int) or not abs(fc - lo) < 8:
            raise ValueError('invalid NR carrier frequency')
        groups[fc].append(pci)
    result = {
        'mode': 'nr',
        'snapshots': count,
        'scs_khz': scs,
        'pss_only': pss_only,
        'sss': len(rows) - pss_only,
        'broadcast': None,
    }
    if raster is not None:
        result.update(sync_raster='n38', raster_points=len(raster))
    if auto:
        result['estimated_ppm'] = ppm
    if broadcast:
        counts = {'attempted': 0, 'mib': 0, 'sib1': 0}
        if networks:
            result['networks'] = []
        for fc, pcis in groups.items():
            # A sync block near the edge can fall outside the recorded bandwidth.
            if abs(fc * (1 - ppm * 1e-6) - lo) + 0.120 * scs > 8:
                continue
            cmd = [
                sys.executable,
                '-B',
                broadcast_dir / 'nr_decode.py',
                capture,
                str(fc),
                str(scs),
                *map(str, pcis),
                '--ppm',
                str(ppm),
            ]
            cells = _cells(cmd, 'nr_mib', lo, count, scs)
            if [cell.get('pci') for cell in cells] != pcis:
                raise ValueError('unexpected NR broadcast results')
            for cell in cells:
                blocks = cell.get('mib_blocks')
                if type(blocks) is not int or blocks < 0:
                    raise ValueError('invalid MIB count')
                counts['attempted'] += 1
                if blocks:
                    counts['mib'] += 1
                    sib = cell.get('sib1')
                    if not isinstance(sib, dict) or 'hex' not in sib:
                        raise ValueError('missing SIB1 result')
                    counts['sib1'] += bool(sib['hex'])
                    if networks and sib['hex'] is not None:
                        from .nr_networks import parse

                        network = parse(sib)
                        if network not in result['networks']:
                            result['networks'].append(network)
        result['broadcast'] = counts
    return result


def feed_event(summary):
    """Convert only bounded numeric counts to console text; never relay decoder JSON."""

    def number(obj, key):
        value = obj.get(key) if isinstance(obj, dict) else None
        if type(value) is not int or not 0 <= value <= 24:
            raise ValueError('invalid NR replay count')
        return value

    if not isinstance(summary, dict) or summary.get('mode') != 'nr' or summary.get('scs_khz') not in (15, 30):
        raise ValueError('expected an nr-replay summary')
    pss, sss = number(summary, 'pss_only'), number(summary, 'sss')
    metric = f'{pss} PSS-only / {sss} SSS'
    counts = summary.get('broadcast')
    if counts is not None:
        mib, sib = number(counts, 'mib'), number(counts, 'sib1')
        if not sib <= mib <= number(counts, 'attempted') <= sss:
            raise ValueError('inconsistent NR broadcast counts')
        metric = f'{sss} SSS / {mib} MIB / {sib} SIB1'
    return '5G NR', f"{summary['scs_khz']} kHz SCS", metric, 'REPLAY'


def feed_events(summary):
    counts = feed_event(summary)
    if 'networks' not in summary:
        return [counts]
    if summary.get('broadcast') is None:
        raise ValueError('NR networks require broadcast counts')
    from .nr_networks import events

    return [*events(summary['networks'], summary['broadcast']['sib1']), counts]
