import json
import math
import threading
import unittest
from urllib.request import Request, urlopen

from esp_sideband import console
from tests.test_motion import packet


class ConsoleTest(unittest.TestCase):
    def test_cadence_spectrum_detects_walking_frequency(self):
        fs = 20.0
        scores = [0.03 + 0.025 * math.sin(2 * math.pi * 1.5 * i / fs) for i in range(64)]
        cad = console.cadence_spectrum(scores, fs)
        self.assertAlmostEqual(cad["peak_hz"], 1.5, delta=0.35)
        self.assertEqual(cad["band"], "walking/stride")

    def test_state_and_http_endpoints(self):
        st = console.ConsoleState(source_label="unit-test")
        for i in range(1350):
            st.push_csi_line(packet(i, shift=8 if 1260 <= i < 1272 else 0))
        snap = st.snapshot()
        self.assertTrue(snap["calibrated"])
        self.assertTrue(snap["rx_only"])
        self.assertEqual(snap["latest"]["events"], 1)
        self.assertGreater(len(snap["heatmap"]), 20)
        self.assertNotIn("02:00", json.dumps(snap))

        srv = console.start_server(st, "127.0.0.1", 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            html = urlopen(f"http://127.0.0.1:{port}/").read().decode()
            self.assertIn("ESP-SIDEBAND", html)
            api = json.loads(urlopen(f"http://127.0.0.1:{port}/api/state").read().decode())
            self.assertEqual(api["latest"]["events"], 1)
            req = Request(f"http://127.0.0.1:{port}/api/mark",
                          data=json.dumps({"label": "walk-1"}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
            marked = json.loads(urlopen(req).read().decode())
            self.assertEqual(marked["label"], "walk-1")
            api2 = json.loads(urlopen(f"http://127.0.0.1:{port}/api/state").read().decode())
            self.assertEqual(len(api2["marks"]), 1)
        finally:
            srv.shutdown()
            srv.server_close()
