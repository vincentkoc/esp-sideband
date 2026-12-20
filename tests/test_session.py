import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from esp_sideband import console, session


class SessionAndIngestTest(unittest.TestCase):
    def test_export_replays_reports_marks_and_counters(self):
        energy = {"channels": [{"channel": 11, "mhz": 2405, "elevated_pct": 3.0}]}
        subg = {"channels": [{"mhz": 433.92, "max": -75, "median": -86}], "band_median_dbm": -86}
        st = console.ConsoleState(
            energy_base=energy, energy_active=energy, subg_scan=subg, source_label="private-local-capture.csv"
        )
        st.add_mark("walk-1")
        st.ingest_airsea({"mode": "adsb", "accepted": 2, "types": {"1": 2}})
        with console.start_server(st, port=0) as srv, tempfile.TemporaryDirectory() as tmp:
            thread = threading.Thread(target=srv.handle_request)
            thread.start()
            path = Path(tmp) / "test.bundle.json"
            with urlopen(f"http://127.0.0.1:{srv.server_port}/api/bundle", timeout=3) as resp:
                path.write_bytes(resp.read())
            thread.join(3)
            self.assertNotIn("private-local", path.read_text())
            with patch.object(console, "start_server") as start, patch("builtins.print"):
                start.return_value.server_address = ("127.0.0.1", 8765)
                console.main(["--bundle", str(path)])
            replay = start.call_args.args[0]
            self.assertEqual(replay.bundle(), st.bundle())
            self.assertEqual(replay.snapshot()["airsea"]["frames"], 2)
            self.assertEqual(replay.snapshot()["marks"][0]["label"], "walk-1")

    def test_bundle_checks_decoded_fields_on_read_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.json"
            for update in (
                {"rx_only": False},
                {"ssid": "example"},
                {"energy_base": {"ssid": "example"}},
                {"subg_scan": {"channels": [{"mhz": 433, "max": -80, "serial": "example"}]}},
                {"airsea": {"aircraft": 1, "vessels": 0, "frames": 1, "icao": "example"}},
                {"marks": [{"ms": 0, "label": "02:00:00:00:00:01"}]},
                {"marks": [{"ms": float("nan"), "label": "test"}]},
            ):
                raw = json.dumps({**session.build_bundle(), **update})
                path.write_text(raw.replace("02:", "02\\u003a"))
                with self.subTest(fields=list(update)), self.assertRaises(ValueError):
                    session.load_bundle(path)
        with self.assertRaises(ValueError):
            session.build_bundle(energy_base={"channels": [], "ssid": "example"})

    def test_invalid_batches_leave_console_unchanged(self):
        st = console.ConsoleState()
        before = st.snapshot()
        with console.start_server(st, port=0) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                for endpoint, body in (
                    ("ingest/airsea", {"mode": "adsb", "accepted": 2, "types": {"1": 3}}),
                    ("ingest/airsea", {"mode": "ais", "accepted": 2, "types": {"1": "x"}}),
                    ("ingest/airsea", {"mode": "adsb", "accepted": 1, "types": {"id": 1}}),
                    ("ingest/airsea", []),
                    ("action", {"action": "channel", "channel": None}),
                    ("mark", {"label": "02-00-00-00-00-01"}),
                    ("mark", {"label": "x" * 5000}),
                ):
                    req = Request(
                        f"http://127.0.0.1:{srv.server_port}/api/{endpoint}",
                        data=json.dumps(body).encode(),
                        headers={"Content-Type": "application/json"},
                    )
                    with self.subTest(endpoint=endpoint), self.assertRaises(HTTPError) as ctx:
                        urlopen(req, timeout=3)
                    self.assertEqual(ctx.exception.code, 400)
                    ctx.exception.close()
            finally:
                srv.shutdown()
        self.assertEqual(st.snapshot(), before)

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
                req = Request(
                    f"http://127.0.0.1:{port}/api/ingest/airsea",
                    data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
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
