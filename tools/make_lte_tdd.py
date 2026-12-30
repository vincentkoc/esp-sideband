# SPDX-License-Identifier: GPL-3.0-only
"""Generate a local synthetic LTE TDD FSB1 recording; no radio or real inputs.

Adapted from Keven Crick's make_samples.py (Copyright 2026 Keven Crick).
Sideband changes, 2026-12-28: terrestrial TDD 2/7, deterministic timed windows.
See COPYING.lte and docs/lte.md for license and pinned Observatory revision.
"""

import argparse
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE_SHA256 = '6072e4ec069dac87acf6907d04de0fc1df60515923ef7767a92b161418a172cc'

# TS 36.211/212. Limit the encoder to the schedule used here, with no uplink samples.
EDITS = (
    ('; sys.path[:0] = [HERE + "/../decoders/nr"]', ''),
    ('g = (rb + 47) // 48', 'g = 0'),  # No PHICH groups in subframe 5 for configuration 2.
    ('n = 15 + r;', 'n = 18 + r;'),  # DCI 1A: extra HARQ bit, two zero DAI bits.
    ('b[11 + r:13 + r]', 'b[12 + r:14 + r]'),
    ('l in (5, 6) and s.n', 'l == 13 and s.n'),  # Reserve SSS in the SIB1 allocation.
    (
        'if sf in (0, 5): p, z = s.sync(); m = slice(s.n // 2 - 31, s.n // 2 + 31); G[6, m] = p; G[5, m] = z[sf == 5]',
        '''if sf in (2, 7): G[:] = 0
        if sf in (1, 6): G[10:] = 0
        if sf in (0, 1, 5, 6):
            p, z = s.sync()
            m = slice(s.n // 2 - 31, s.n // 2 + 31)
            if sf in (0, 5): G[13, m] = z[sf == 5]
            else: G[2, m] = p''',
    ),
)

# Canonical UPER: 001-01, area and cell zero, Band 40, SA2/SSP7. The encoder
# pads to 176 bits, adds the transport CRC, codes and maps it onto the grid.
SCENARIO = '''
sib = np.unpackbits(np.frombuffer(bytes.fromhex('5040040300000000000c0270002700'), dtype=np.uint8)).tolist()
cell = LTE(2350, 50, 150, 512, sib, start_rb=22, cfi=2, amp=3.2)
# Alternate PBCH, SIB1, and windows spanning the subframe boundary for SSS/PSS.
# Advance 26 frames per group so the SIB1 redundancy version rotates.
starts = [0.02 + group * 0.26 + offset for group in range(16)
          for offset in (0.00031, 0.06499, 0.13552, 0.20012)]
write('synthetic.bin', 2350, starts, lambda t: cell(t, 2350), 42)
'''


def generator(source: bytes) -> str:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError('make_samples.py: SHA-256 mismatch; use the revision in docs/lte.md')
    # Only the recording helpers and LTE encoder, never the other demo scenarios.
    text, marker, _ = source.decode().partition('# the sky of the demo:')
    if not marker:
        raise ValueError('missing LTE encoder boundary')
    for before, after in EDITS:
        if text.count(before) != 1:
            raise ValueError(f'expected one match for {before!r}')
        text = text.replace(before, after)
    return '# Sideband 2026-12-28: synthetic TDD test network\n' + text + SCENARIO


def generate(observatory: Path, output: Path) -> None:
    if output.exists():
        raise FileExistsError(output)
    program = generator((observatory / 'samples' / 'make_samples.py').read_bytes())
    with tempfile.TemporaryDirectory() as work:
        script = Path(work) / 'scenario.py'
        script.write_text(program)
        subprocess.run([sys.executable, '-I', script], cwd=work, check=True, timeout=180, stdout=sys.stderr)
        recording = (Path(work) / 'synthetic.bin').read_bytes()
    with output.open('xb') as stream:
        stream.write(recording)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('observatory', type=Path)
    parser.add_argument('output', type=Path, help='new synthetic recording file')
    args = parser.parse_args()
    try:
        generate(args.observatory, args.output)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
