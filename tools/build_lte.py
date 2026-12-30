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

# Keven-Crick/esp32-space-observatory v1.6.10 (80c5b529b0a52c72a9b749146e37232a93584604)
SOURCES = {
    'tower_sib1.c': 'e821ba32a4da13d9cdc945f61d37ae4ad27ee70c32b95b2951ce97f0da89f71a',
    'ltedec.c': '44b59d967ed025ba0469e3effde34f7314ac56fd0f2bcdf66b709cfe4ac15889',
    'ltedec.h': '8848328a021e3fe2021edc126b00d304316169b1601b9f747b2f202b58387864',
    'lte_cells.h': '4161f3b3ec4bb41fd56b36f76ba17391dc5144d4a3cab495d572ec335974bba5',
    'snapshots.h': '898e66cd7d9c97f708a49f82e1eb51cff09ad299dc8153340522411896638341',
}

# Match small expressions, not whole minified C lines. Preserve FDD for the upstream control.
EDITS = (
    ('static int nout, attempts;', 'static int nout, attempts, wide;'),
    ('load(v[1], C.lo);', 'tdd = getenv("TDD") && atoi(getenv("TDD")) == 1; load(v[1], C.lo);'),
    ('if ((s == 5 || s == 6) && k >=', 'if ((tdd ? s == 13 : (s == 5 || s == 6)) && k >='),
    # SF5 only, PHICH multiplier m_i = 0; not a search over all TDD configurations.
    ('const int g = (NG[', 'const int g = tdd ? 0 : (NG['),
    # Type 2 localized grants need not start at a resource block group boundary.
    # Aligned pass uses upstream lengths 2..9 (PR #15). Unaligned TDD fallback steps
    # lengths by P (3/6/9 for 50 RB, 4/8 for 75/100 RB) to stay within MAXO=300.
    # Reset per cell and never expand the FDD control.
    (
        'for (int s = 0; s < rb; s += P) for (int q = 2; q <= 9 && s + q <= rb && nal < MAXO; q++)',
        'for (int s = 0; s < rb; s += (wide ? 1 : P)) '
        'for (int q = (wide ? P : 2); q <= 9 && s + q <= rb && nal < MAXO; q += (wide ? P : 1))',
    ),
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

HEADER_EDITS = (
    # TS 36.211: PSS in symbol 2 of SF1/6, SSS in the last symbol of SF0/5.
    ('static int S, gain;', 'static int S, gain, tdd;'),
    ('a - OFF(6) + OFF(5)', 'a - (tdd ? 500.0 + OFF(2) - OFF(6) : OFF(6) - OFF(5))'),
    ('ph - OFF(6) + (hf', 'ph - (tdd ? 1000.0 + OFF(2) : OFF(6)) + (hf'),
)


def adapt(text: str, edits=EDITS) -> str:
    for old, new in edits:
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
    sources['lte_cells.h'] = adapt(sources['lte_cells.h'].decode(), HEADER_EDITS).encode()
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
            *(name for name in SOURCES if name.endswith('.c')),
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
