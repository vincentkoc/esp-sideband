"""Replay public LTE TDD broadcasts using an explicit external tower_sib1 build."""

import hashlib
import json
import math
import re
import subprocess

from .nr import capture_info


def _decode(path, decoder, sha256, lo, count, ppm):
    binary = decoder.resolve()
    with binary.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != sha256.lower():
            raise ValueError('LTE decoder digest mismatch')
    try:
        # No inherited FORCE, debug output, test controls or tuning overrides.
        proc = subprocess.run(
            [binary, path.resolve(), str(lo), str(ppm)],
            env={'TDD': '1'},
            capture_output=True,
            check=True,
            timeout=120,
        )
        data = json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError('LTE decoder failed; check the trusted build (docs/lte.md)') from None
    if not isinstance(data, dict) or (data.get('mode'), data.get('lo_mhz'), data.get('snapshots')) != (
        'tower_sib1',
        lo,
        count,
    ):
        raise ValueError('unexpected LTE decoder metadata')
    cells = data.get('cells')
    if not isinstance(cells, list) or len(cells) > 8 or not all(isinstance(c, dict) for c in cells):
        raise ValueError('invalid LTE decoder cells')
    return cells


def _parse(raw):
    try:
        from pycrate_asn1dir import RRCLTE
    except ImportError:
        raise ValueError('install esp-sideband[lte] to parse SIB1') from None
    # The trusted decoder checks CRC24A. Independently require canonical UPER
    # encoding, zero transport padding and an actual TDD configuration.
    msg = RRCLTE.EUTRA_RRC_Definitions.BCCH_DL_SCH_Message
    try:
        payload = bytes.fromhex(raw)
        msg.from_uper(payload)
        outer, (kind, sib) = msg.get_val()['message']
        encoded = msg.to_uper()
        if (outer, kind) != ('c1', 'systemInformationBlockType1') or not sib.get('tdd-Config'):
            raise ValueError
        if not payload.startswith(encoded) or any(payload[len(encoded) :]):
            raise ValueError
        networks = []
        mcc = ''
        for item in sib['cellAccessRelatedInfo']['plmn-IdentityList']:
            identity = item['plmn-Identity']
            if 'mcc' in identity:
                mcc = ''.join(map(str, identity['mcc']))
            networks.append(mcc + '-' + ''.join(map(str, identity['mnc'])))
        return sib['freqBandIndicator'], networks
    except Exception:
        # ASN.1 exceptions can include the raw bits or cell identity.
        raise ValueError('invalid or incomplete TDD SIB1') from None
    finally:
        msg.reset_val()


def _network(plmn, band):
    if not isinstance(plmn, str) or not re.fullmatch(r'[0-9]{3}-[0-9]{2,3}', plmn):
        raise ValueError('invalid LTE network code')
    if type(band) is not int or not (33 <= band <= 53):
        raise ValueError('unsupported LTE TDD band')
    return {'plmn': plmn, 'band': band}


def replay(path, decoder, sha256, ppm='auto'):
    snapshots = []
    lo, count = capture_info(path, snapshots=snapshots)
    if count > 400:
        raise ValueError('LTE replay supports at most 400 snapshots')
    if ppm == 'auto':
        from .nr_clock import estimate_ppm

        ppm = estimate_ppm(snapshots)
    if not math.isfinite(ppm) or abs(ppm) > 1000:
        raise ValueError('expected a finite correction within ±1000 ppm')
    networks = []
    for cell in _decode(path, decoder, sha256, lo, count, ppm):
        raw = cell.get('raw_hex')
        if raw is None:
            continue
        fc = cell.get('fc_mhz')
        if type(fc) not in (int, float) or not abs(fc - lo) < 8:
            raise ValueError('invalid LTE carrier')
        if (
            not isinstance(raw, str)
            or not re.fullmatch('[0-9a-fA-F]{2,272}', raw)
            or cell.get('tbs') != len(raw) * 4
        ):
            raise ValueError('invalid LTE transport block')
        band, plmns = _parse(raw)
        if cell.get('plmns') != plmns:
            raise ValueError('LTE network codes disagree')
        for plmn in plmns:
            network = _network(plmn, band)
            if network not in networks:
                networks.append(network)
    return {'mode': 'lte-tdd', 'snapshots': count, 'ppm': ppm, 'networks': networks}


def feed_events(summary):
    """Only locally looked-up names and validated codes enter the feed."""
    if not isinstance(summary, dict) or summary.get('mode') != 'lte-tdd':
        raise ValueError('expected an lte-replay summary')
    rows = summary.get('networks')
    if not isinstance(rows, list) or len(rows) > 48 or not all(isinstance(x, dict) for x in rows):
        raise ValueError('invalid LTE networks')
    if not rows:
        return [('LTE TDD', 'No SIB1', 'No network confirmed', 'REPLAY')]
    try:
        from pycrate_mobile.MCC_MNC import MNC_dict
    except ImportError:
        MNC_dict = {}
    events = []
    for row in rows:
        plmn, band = row.get('plmn'), row.get('band')
        _network(plmn, band)
        entry = MNC_dict.get(plmn.replace('-', ''))
        name = entry[-1] if entry else None
        label = f'{name} · {plmn}' if name else plmn
        events.append(('LTE TDD', f'Band {band}', label, 'REPLAY'))
    return events
