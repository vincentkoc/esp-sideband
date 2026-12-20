import json
import math
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from esp_sideband import console, tui
from tests.test_motion import packet


class ConsoleTest(unittest.TestCase):
    def test_cadence_spectrum_detects_walking_frequency(self):
        fs = 20.0
        scores = [0.03 + 0.025 * math.sin(2 * math.pi * 1.5 * i / fs) for i in range(64)]
        cad = console.cadence_spectrum(scores, fs)
        self.assertAlmostEqual(cad["peak_hz"], 1.5, delta=0.35)
        self.assertEqual(cad["band"], "walk")

    def test_state_sse_pwa_and_actions(self):
        fake_scan = {
            "start_mhz": 433.0, "stop_mhz": 434.0, "band_median_dbm": -92.0,
            "top_peaks": [{"mhz": 433.05, "max": -71.0}],
            "channels": [{"mhz": 433.05, "median": -78.0, "p95": -74.0, "max": -71.0}],
        }
        tuned = []
        st = console.ConsoleState(source_label="unit-test", actions={
            "scan-subg": lambda: fake_scan,
            "channel": tuned.append,
        })
        for i in range(1350):
            st.push_csi_line(packet(i, shift=8 if 1260 <= i < 1272 else 0))
        snap = st.snapshot()
        self.assertTrue(snap["calibrated"])
        self.assertTrue(snap["rx_only"])
        self.assertEqual(snap["latest"]["events"], 1)
        self.assertNotIn("02:00", json.dumps(snap))

        srv = console.start_server(st, "127.0.0.1", 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            html = urlopen(f"http://127.0.0.1:{port}/").read().decode()
            self.assertIn("ESP-SIDEBAND", html)
            self.assertIn("/manifest.json", html)
            manifest = json.loads(urlopen(f"http://127.0.0.1:{port}/manifest.json").read().decode())
            self.assertEqual(manifest["display"], "standalone")
            svg = urlopen(f"http://127.0.0.1:{port}/icon.svg").read().decode()
            self.assertIn("<svg", svg)

            # Open live SSE stream, read initial frame + pushed action update.
            sse = urlopen(f"http://127.0.0.1:{port}/events", timeout=5)
            first = sse.readline().decode().strip()
            self.assertTrue(first.startswith("data: "))
            sse.readline()  # blank delimiter

            req = Request(f"http://127.0.0.1:{port}/api/action",
                          data=json.dumps({"action": "scan-subg"}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
            started = json.loads(urlopen(req).read().decode())
            self.assertEqual(started["started"], "scan-subg")

            # Wait up to 1s for SSE frame containing updated subg_scan.
            got_subg = False
            for _ in range(5):
                line = sse.readline().decode().strip()
                if line.startswith("data: "):
                    payload = json.loads(line[6:])
                    if payload.get("subg_scan") and payload["subg_scan"]["top_peaks"][0]["mhz"] == 433.05:
                        got_subg = True
                        break
            sse.close()
            self.assertTrue(got_subg)

            # Channel tune action.
            req_ch = Request(f"http://127.0.0.1:{port}/api/action",
                             data=json.dumps({"action": "channel", "channel": 6}).encode(),
                             headers={"Content-Type": "application/json"}, method="POST")
            ch_res = json.loads(urlopen(req_ch).read().decode())
            self.assertEqual(ch_res["channel"], 6)
            self.assertEqual(tuned, [6])

            # Unknown action rejected cleanly.
            bad = Request(f"http://127.0.0.1:{port}/api/action",
                          data=json.dumps({"action": "transmit"}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(HTTPError) as ctx:
                urlopen(bad)
            self.assertEqual(ctx.exception.code, 400)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_pocket_tui_card(self):
        out = tui.render_card("menu", width=40)
        self.assertIn("ESP-SIDEBAND", out)
        self.assertTrue(all(len(line) <= 40 for line in out.splitlines()))
