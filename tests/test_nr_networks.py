import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_nr import frame, response

from esp_sideband import __main__ as cli
from esp_sideband import console, nr, nr_networks

# Minimal synthetic SIB1: shared test PLMNs, second MCC inherited; no band advertised.
RAW = '400000600201008000000002'
CODES = ['001-01', '001-02']
SIB = {'hex': RAW, 'tbs': len(RAW) * 4, 'cells': [{'plmn': CODES, 'cellIdentity': 'private'}]}


def summary():
    return dict(
        mode='nr',
        scs_khz=15,
        pss_only=0,
        sss=1,
        broadcast=dict(attempted=1, mib=1, sib1=1),
        networks=[dict(plmns=['525-03', '525-05'], bands=[1], name='private')],
    )


class NRNetworksTest(unittest.TestCase):
    def test_strict_transport_and_identity(self):
        self.assertEqual(nr_networks.parse(SIB | dict(hex=RAW + '00', tbs=104)), dict(plmns=CODES, bands=[]))
        for changes in [
            dict(hex=RAW + '01', tbs=104),
            dict(tbs=8),
            dict(hex='xx', tbs=8),
            dict(hex='00', tbs=8),
            dict(cells=[{'plmn': CODES[::-1]}]),
            dict(cells=[]),
            dict(hex=''),
        ]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, '^invalid'):
                nr_networks.parse(SIB | changes)

    def test_cli_deduplicates_and_exports_no_raw_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '.git').mkdir()
            path = root / 'capture.bin'
            path.write_bytes(frame() * 20)
            sync = response('nr', [dict(tier='SSS', pci=i, fc_mhz=2140.55) for i in (1, 2)])
            decoded = response('nr_mib', [dict(pci=i, mib_blocks=2, sib1=SIB) for i in (1, 2)])
            buf = io.StringIO()
            with (
                patch.object(nr, '_run', side_effect=[nr.REVISION.encode(), sync, decoded]),
                redirect_stdout(buf),
            ):
                cli.main(['nr-replay', str(path), '--observatory', str(root), '--broadcast', '--networks'])
            result = json.loads(buf.getvalue())
            self.assertEqual(result['networks'], [dict(plmns=CODES, bands=[])])
            self.assertEqual(result['broadcast']['sib1'], 2)
            self.assertNotIn('private', buf.getvalue())
            self.assertNotIn(RAW, buf.getvalue())
            self.assertEqual(nr.feed_events(result)[0], ('5G NR', 'No band', '001-01 + 001-02', 'REPLAY'))
            with self.assertRaisesRegex(ValueError, '--broadcast'):
                nr.replay(path, root, 15, 0, networks=True)

    def test_shared_network_and_multiple_bands(self):
        data = summary()
        events = console.ConsoleState(nr_summary=data).snapshot()['feed']
        self.assertEqual(events[0]['metric'], 'M1 525-03 + StarHub 525-05')
        self.assertEqual(events[0]['freq'], 'n1')
        self.assertEqual(events[0]['tag'], 'REPLAY')
        self.assertNotIn('private', json.dumps(events))
        self.assertEqual(events[1]['metric'], '1 SSS / 1 MIB / 1 SIB1')
        data['networks'] = [dict(plmns=['525-01'], bands=[1, 65])]
        self.assertEqual(nr.feed_events(data)[0], ('5G NR', 'n1/n65', 'Singtel 525-01', 'REPLAY'))

    def test_bad_summaries_rejected(self):
        for rows in [
            [],
            None,
            [{}],
            [dict(plmns=['525-03'], bands=[True])],
            [dict(plmns=['private'], bands=[1])],
            summary()['networks'] * 2,
        ]:
            with self.assertRaises(ValueError):
                nr.feed_events(summary() | dict(networks=rows))
        with self.assertRaises(ValueError):
            nr.feed_events(summary() | dict(broadcast=None))

    def test_no_network_without_sib1(self):
        data = summary()
        data['broadcast']['sib1'] = 0
        with self.assertRaises(ValueError):
            nr.feed_events(data)
        data['networks'] = []
        self.assertEqual(nr.feed_events(data), [nr.feed_event(data)])
