# SPDX-License-Identifier: GPL-3.0-only
"""Build an external n38-specific 30 kHz sync decoder from pinned Observatory.

Based on Keven Crick's nr_sync.c (Copyright 2026 Keven Crick).
Sideband adaptation 2026-12-28. See COPYING.lte and docs/nr.md.
"""

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

SOURCE_SHA256 = '80ebe0136f4ffc46b484fb5cdba7173bfa7cd98ac2df85dc1b2a93aa9cbcdbda'
SNAPSHOTS_SHA256 = '898e66cd7d9c97f708a49f82e1eb51cff09ad299dc8153340522411896638341'
# TS 38.104 tables 5.4.3.1-1 and 5.4.3.3-1. Upstream 30 kHz assumes n41, M=3.
OLD = 'for (int m = scs == 30 ? 3 : 1; m <= (scs == 30 ? 3 : 5); m += 2) {'
NEW = '''for (int m = 1; m <= 5; m += 2) {
        const int gscn = 3 * n + (m - 3) / 2;
        if (gscn < 6437 || gscn > 6538) continue;
        '''


# Shifted PSS sequences can correlate on just the overlapping carriers at a
# different raster point. Compare the outer quarters after delay compensation.
# Only veto strongly one-sided PSS-only hits; never remove a resolved SSS.
EDITS = (
    (OLD, NEW),
    ('if (scs != 15 && scs != 30) die("SCS 15 or 30");', 'if (scs != 30) die("n38 requires SCS 30");'),
    ('double Q[336] = {0}, v = 0;', 'double Q[336] = {0}, v = 0, edge[2] = {0};'),
    (
        '        float w[127];',
        '''        for (int side = 0; side < 2; side++) {
            cf sum = 0;
            for (int j = 0; j < 32; j++) {
                const int n = j + side * 95;
                sum += p[n] * PS[c->u][n];
            }
            edge[side] += n2(sum);
        }
        float w[127];''',
    ),
    (
        '? 3 * b + c->u : -1;',
        '''? 3 * b + c->u : -1;
    if (c->pci < 0 && c->looks >= 3 && 8 * fmin(edge[0], edge[1]) < fmax(edge[0], edge[1]))
        c->n = 0;''',
    ),
    ('if (c.pci < 0 && (n < 3', 'if (c.pci < 0 && (c.n < 3'),
)


def build(observatory: Path, output: Path) -> str:
    source = (observatory / 'decoders' / 'nr_sync.c').read_bytes()
    header = (observatory / 'decoders' / 'snapshots.h').read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError('nr_sync.c: SHA-256 mismatch; see docs/nr.md')
    if hashlib.sha256(header).hexdigest() != SNAPSHOTS_SHA256:
        raise ValueError('snapshots.h: SHA-256 mismatch; see docs/nr.md')
    code = source.decode()
    for before, after in EDITS:
        if code.count(before) != 1:
            raise ValueError(f'unexpected nr_sync.c: expected one match for {before!r}')
        code = code.replace(before, after)
    output.mkdir(mode=0o700)
    name = 'nr_sync_n38'
    (output / 'snapshots.h').write_bytes(header)
    (output / f'{name}.c').write_text('/* Sideband 2026-12-28: n38 30 kHz only. */\n' + code)
    (output / 'COPYING').write_bytes(Path(__file__).with_name('COPYING.lte').read_bytes())
    subprocess.run(
        [os.environ.get('CC', 'cc'), '-O3', '-std=gnu11', '-ffast-math', '-o', name, f'{name}.c', '-lm'],
        cwd=output,
        stdout=sys.stderr,
        check=True,
    )
    return hashlib.sha256((output / name).read_bytes()).hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('observatory', type=Path)
    parser.add_argument('output', type=Path, help='new directory for the external decoder')
    args = parser.parse_args()
    try:
        print(build(args.observatory, args.output))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
