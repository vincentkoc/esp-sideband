import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from esp_sideband import probe


class ProbeTest(unittest.TestCase):
    def test_classifies_c6_nordic_and_ignores_unknown(self):
        ports = [
            SimpleNamespace(
                device="/dev/cu.usbmodemLABC6",
                vid=0x303A,
                pid=0x1001,
                location="LAB-C6",
                serial_number="C6-SER-1",
            ),
            SimpleNamespace(
                device="/dev/cu.usbmodemLABNRF",
                vid=0x2886,
                pid=0x8045,
                location="LAB-NRF",
                serial_number="NRF-SER-1",
            ),
            SimpleNamespace(
                device="/dev/cu.usbmodemOTHER", vid=0x1234, pid=0x5678, location="1-1", serial_number="OTHER"
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            spi = Path(tmp) / "spidev0.1"
            spi.write_text("")
            res = probe.discover(ports=ports, spidev_path=str(spi))
        self.assertTrue(res["rx_only"])
        ids = [d["id"] for d in res["devices"]]
        self.assertEqual(ids, ["xiao-esp32c6", "xiao-nrf52840", "cc1101-spi"])
        c6 = res["devices"][0]
        self.assertEqual(c6["serial_sha256"], hashlib.sha256(b"C6-SER-1").hexdigest())
        self.assertNotIn("C6-SER-1", str(res))
