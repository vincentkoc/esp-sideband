import json
import math
import threading
import unittest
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

    def test_state_unified_feed_and_http(self):
        st = console.ConsoleState(source_label="unit-test")
        for i in range(1350):
            st.push_csi_line(packet(i, shift=8 if 1260 <= i < 1272 else 0))
        snap = st.snapshot()
        self.assertTrue(snap["calibrated"])
        self.assertTrue(snap["rx_only"])
        self.assertEqual(snap["latest"]["events"], 1)
        self.assertGreaterEqual(len(snap["feed"]), 1)
        self.assertNotIn("02:00", json.dumps(snap))

        srv = console.start_server(st, "127.0.0.1", 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            html = urlopen(f"http://127.0.0.1:{port}/").read().decode()
            self.assertIn("ESP-SIDEBAND", html)
            self.assertIn("data-theme=\"oled\"", html)
            api = json.loads(urlopen(f"http://127.0.0.1:{port}/api/state").read().decode())
            self.assertEqual(api["latest"]["events"], 1)
            req = Request(f"http://127.0.0.1:{port}/api/mark",
                          data=json.dumps({"label": "m1"}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
            marked = json.loads(urlopen(req).read().decode())
            self.assertEqual(marked["label"], "m1")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_pocket_tui_card(self):
        out = tui.render_card("csi", csi_summary={"events": 2, "threshold": 0.06, "score_median": 0.02, "score_max": 0.09, "events_per_hour": 3.5, "packets": 500}, width=40)
        self.assertIn("ESP-SIDEBAND", out)
        self.assertTrue(all(len(line) <= 40 for line in out.splitlines()))
