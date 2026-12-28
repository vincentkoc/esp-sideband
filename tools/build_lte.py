# SPDX-License-Identifier: GPL-3.0-only
"""Build an external terrestrial LTE decoder from pinned Observatory sources.

Adapted from Keven Crick's tower_sib1.c (Copyright 2026 Keven Crick).
Sideband changes, 2026-12-28: optional TDD mode for public SIB1 replay.
See COPYING.lte and docs/lte.md. No download or radio access.
"""

import argparse
import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path

# Keven-Crick/esp32-space-observatory bd1f9871c1e4f23151cc8d7ccdb3da90beadf0ba
SOURCES = {
    'tower_sib1.c': '94134c16e594b981c008c09d558fa13eee028bbd0b0b88948a59c198287940fa',
    'ltedec.c': '6897c5d3c59dc7b6e5dea9a052286b0b88fda0e910ea931a410101390a9c76c4',
}

# Match small expressions, not whole minified C lines. Preserve FDD for the upstream control.
EDITS = (
    ('static int S, gain;', 'static int S, gain, tdd, wide;'),
    ('load(v[1], lo);', 'tdd = env("TDD", 0) == 1; load(v[1], lo);'),
    # TS 36.211: PSS in symbol 2 of SF1/6, SSS in the last symbol of SF0/5.
    ('a - OFF(6) + OFF(5)', 'a - (tdd ? 500.0 + OFF(2) - OFF(6) : OFF(6) - OFF(5))'),
    ('ph - OFF(6) + (hf', 'ph - (tdd ? 1000.0 + OFF(2) : OFF(6)) + (hf'),
    ('if ((s == 5 || s == 6) && k >=', 'if ((tdd ? s == 13 : (s == 5 || s == 6)) && k >='),
    # SF5 only, PHICH multiplier m_i = 0; not a search over all TDD configurations.
    ('const int g = (NG[', 'const int g = tdd ? 0 : (NG['),
    # Type 2 localized grants need not start at a resource block group boundary.
    # Keep upstream lengths: <= 3 per start for 50 RB, <= 2 for 75/100 RB (MAXO=300).
    # Try aligned grants first for weak signals. Only expand after all four channel
    # estimates miss. Reset per cell and never expand the FDD control.
    ('for (int s = 0; s < rb; s += P)', 'for (int s = 0; s < rb; s += (wide ? 1 : P))'),
    (
        'for (int k = 0; k < 4 && !hit; k++) { channel(MEM[k]);',
        'for (int pass = 0; pass <= tdd && !hit; pass++) '
        'for (int k = 0; k < 4 && !hit; k++) { wide = pass; channel(MEM[k]);',
    ),
    # TS 36.212 DCI 1A: one extra HARQ bit shifts RV and TPC, plus two trailing DAI bits (zero).
    ('int a = 15 + bitsfor', 'int a = (tdd ? 18 : 15) + bitsfor'),
    (
        'put(b, 11 + r, 2, RVK[k]); b[14 + r] = h->tp;',
        'put(b, 11 + r + tdd, 2, RVK[k]); b[14 + r + tdd] = h->tp;',
    ),
)


def adapt(text: str) -> str:
    for old, new in EDITS:
        if text.count(old) != 1:
            raise ValueError(f'expected exactly one source match for {old!r}')
        text = text.replace(old, new)
    return '/* Sideband 2026-12-28: TDD=1 selects TDD SF5 with m_i=0. */\n' + text


def build(observatory: Path, output: Path) -> str:
    sources = {}
    for name, expected in SOURCES.items():
        data = (observatory / 'decoders' / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f'{name}: SHA-256 mismatch; use the revision in docs/lte.md')
        sources[name] = data
    sources['tower_sib1.c'] = adapt(sources['tower_sib1.c'].decode()).encode()
    output.mkdir(mode=0o700)
    for name, data in sources.items():
        (output / name).write_bytes(data)
    (output / 'COPYING').write_bytes(Path(__file__).with_name('COPYING.lte').read_bytes())
    native = '-mcpu=native' if platform.machine() in ('arm64', 'aarch64') else '-march=native'
    subprocess.run(
        [
            os.environ.get('CC', 'cc'),
            '-O3',
            '-std=gnu11',
            native,
            '-ffast-math',
            '-o',
            'tower_sib1',
            *SOURCES,
            '-lm',
        ],
        cwd=output,
        stdout=sys.stderr,
        check=True,
    )
    return hashlib.sha256((output / 'tower_sib1').read_bytes()).hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('observatory', type=Path, help='pinned Observatory source directory')
    parser.add_argument('output', type=Path, help='new build directory (must not exist)')
    args = parser.parse_args()
    try:
        print(build(args.observatory, args.output))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
