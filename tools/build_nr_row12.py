# SPDX-License-Identifier: GPL-3.0-only
"""Prepare a separate Observatory NR decoder with SIB1 default table A row 12.

Based on Keven Crick's pdsch.py (Copyright 2026 Keven Crick).
Sideband adaptation 2026-12-28. See COPYING.lte and docs/nr.md.
"""

import argparse
import hashlib
from pathlib import Path

SOURCE_SHA256 = 'ff004aa36440f872009d86a1218bd1663db6849630739ec43a0c16988d5b1f69'
# TS 38.214 table 5.1.2.1.1-2: index 11 is mapping type A, S=1, L=13.
# Both DMRS positions already use this entry in the pinned decoder's TA table.
OLD = 'if d["time"] >= 5 or d["mcs"] >= len(MCS):'
NEW = '''# Sideband 2026-12-28: additionally allow default row 12 for SIB1 only.
    row12 = d["time"] == 11 and d.get("si") == 0 and d.get("reserved") == 0
    if (d["time"] >= 5 and not row12) or d["mcs"] >= len(MCS):'''


def build(observatory: Path, output: Path):
    root = observatory / 'decoders' / 'nr'
    source = (root / 'pdsch.py').read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256 or source.count(OLD.encode()) != 1:
        raise ValueError('unexpected pdsch.py; see docs/nr.md')
    files = (
        'nr_decode.py',
        'nrmib.py',
        'type0.py',
        'tables38212.py',
        'sib1head.py',
        '5G_bg2.csv',
        'polar_scl.c',
        'polar_scl.so',
    )
    if not all((root / name).is_file() for name in files):
        raise ValueError('incomplete NR build; build polar_scl.so first (docs/nr.md)')
    output.mkdir(mode=0o700)
    for name in files:
        (output / name).write_bytes((root / name).read_bytes())
    (output / 'COPYING').write_bytes(Path(__file__).with_name('COPYING.lte').read_bytes())
    (output / 'pdsch.py').write_bytes(source.replace(OLD.encode(), NEW.encode()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('observatory', type=Path)
    parser.add_argument('output', type=Path, help='new directory for the external broadcast decoder')
    args = parser.parse_args()
    try:
        build(args.observatory, args.output)
    except (OSError, ValueError) as error:
        parser.error(str(error))
