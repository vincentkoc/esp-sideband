import json
import tempfile
import threading
from pathlib import Path
import unittest
from urllib.request import Request, urlopen

from esp_sideband import console, session


class SessionAndIngestTest(unittest.TestCase):
    def test_bundle_roundtrip_and_mac_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "lab.json"
            session.save_bundle(p, marks=[{"ms": 1000, "label": "walk-1"}])
            loaded = session.load_bundle(p)
            self.assertEqual(loaded["schema"], session.SCHEMA)
            self.assertEqual(loaded["marks"][0]["label"], "walk-1")
            with self.assertRaises(FileExistsError):
                session.save_bundle(p)
            with self.assertRaises(ValueError):
                session.build_bundle(marks=[{"label": "aa:bb:cc:dd:ee:ff"}])

    def test_console_airsea_ingest_updates_radar_and_feed(self):
        st = console.ConsoleState(source_label="ingest-test")
        srv = console.start_server(st, "127.0.0.1", 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            for body in (
                {"mode": "adsb", "accepted": 12, "types": {"1": 4, "11": 8}},
                {"mode": "ais", "accepted": 5, "types": {"1": 5}},
            ):
                req = Request(f"http://127.0.0.1:{port}/api/ingest/airsea",
                              data=json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"}, method="POST")
                res = json.loads(urlopen(req).read().decode())
                self.assertEqual(res["ok"], True)
            snap = json.loads(urlopen(f"http://127.0.0.1:{port}/api/state").read().decode())
            self.assertEqual(snap["airsea"]["aircraft"], 12)
            self.assertEqual(snap["airsea"]["vessels"], 5)
            self.assertEqual(snap["airsea"]["frames"], 17)
            self.assertGreaterEqual(len(snap["airsea"]["targets"]), 3)
        finally:
            srv.shutdown()
            srv.server_close()
