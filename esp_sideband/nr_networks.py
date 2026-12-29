"""Optional public network labels for NR replay. Never return raw SIB1 fields."""

import re

# Display aliases, not proof of a subscriber's provider. See docs/nr.md.
_NAMES = {'525-01': 'Singtel', '525-03': 'M1', '525-05': 'StarHub', '525-10': 'SIMBA'}


def _checked(plmns, bands):
    if (
        not isinstance(plmns, list)
        or not 1 <= len(plmns) <= 12
        or not all(isinstance(code, str) and re.fullmatch(r'[0-9]{3}-[0-9]{2,3}', code) for code in plmns)
        or not isinstance(bands, list)
        or len(bands) > 8
        or not all(type(band) is int and 1 <= band <= 1024 for band in bands)
    ):
        raise ValueError('invalid NR network or band list')
    return {'plmns': list(dict.fromkeys(plmns)), 'bands': list(dict.fromkeys(bands))}


def parse(sib):
    """The external decoder checked transport CRC; verify type, encoding and identities."""
    try:
        from pycrate_asn1dir import RRCNR
    except ImportError:
        raise ValueError('install esp-sideband[nr] to parse SIB1') from None
    raw = sib.get('hex')
    if (
        not isinstance(raw, str)
        or not re.fullmatch(r'(?:[0-9a-fA-F]{2}){1,372}', raw)
        or type(sib.get('tbs')) is not int
        or sib['tbs'] != len(raw) * 4
    ):
        raise ValueError('invalid NR transport block')
    msg = RRCNR.NR_RRC_Definitions.BCCH_DL_SCH_Message
    try:
        payload = bytes.fromhex(raw)
        msg.from_uper(payload)
        outer, (kind, data) = msg.get_val()['message']
        if (outer, kind) != ('c1', 'systemInformationBlockType1'):
            raise ValueError
        if msg.to_uper().ljust(len(payload), b'\0') != payload:
            raise ValueError
        groups = []
        mcc = ''
        for info in data['cellAccessRelatedInfo']['plmn-IdentityInfoList']:
            codes = []
            for identity in info['plmn-IdentityList']:
                if 'mcc' in identity:
                    mcc = ''.join(map(str, identity['mcc']))
                codes.append(mcc + '-' + ''.join(map(str, identity['mnc'])))
            groups.append(codes)
        if groups != [cell['plmn'] for cell in sib['cells']]:
            raise ValueError
        bands = []
        if 'servingCellConfigCommon' in data:
            dl = data['servingCellConfigCommon']['downlinkConfigCommon']['frequencyInfoDL']
            bands = [b['freqBandIndicatorNR'] for b in dl['frequencyBandList'] if 'freqBandIndicatorNR' in b]
        return _checked([code for group in groups for code in group], bands)
    except Exception:
        # pycrate diagnostics can include cell identity and raw bits.
        raise ValueError('invalid or inconsistent NR SIB1') from None
    finally:
        msg.reset_val()


def events(rows, count):
    if not isinstance(rows, list) or len(rows) > count or bool(rows) != bool(count):
        raise ValueError('inconsistent NR networks')
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('invalid NR network')
        data = _checked(row.get('plmns'), row.get('bands'))
        bands = '/'.join(f'n{band}' for band in data['bands']) or 'No band'
        labels = [f'{_NAMES[code]} {code}' if code in _NAMES else code for code in data['plmns']]
        result.append(('5G NR', bands, ' + '.join(labels), 'REPLAY'))
    return result
