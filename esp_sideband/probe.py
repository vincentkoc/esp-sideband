"""Read-only hardware discovery for ESP-Sideband front-ends (never opens serial or SPI ports)."""

import argparse
import hashlib
import json
import shutil
from pathlib import Path

KNOWN_USB = {
    (0x303A, 0x1001): ("xiao-esp32c6", "XIAO ESP32-C6", "2.4G / CSI"),
    (0x2886, 0x8045): ("xiao-nrf52840", "XIAO NRF52840", "915M SX1262"),
    (0x0BDA, 0x2838): ("rtlsdr", "RTL-SDR", "162/1090M"),
    (0x0BDA, 0x2832): ("rtlsdr", "RTL-SDR", "162/1090M"),
}


def classify_usb_port(port):
    """Classify one PySerial ListPortInfo entry without opening the device."""
    key = (getattr(port, "vid", None), getattr(port, "pid", None))
    if key not in KNOWN_USB:
        return None
    slug, name, band = KNOWN_USB[key]
    sn = getattr(port, "serial_number", None) or ""
    sn_hash = hashlib.sha256(sn.encode("utf-8")).hexdigest() if sn else None
    return {
        "id": slug,
        "name": name,
        "band": band,
        "transport": "usb-serial",
        "port": getattr(port, "device", None),
        "vid": f"{key[0]:04x}",
        "pid": f"{key[1]:04x}",
        "location": getattr(port, "location", None),
        "serial_sha256": sn_hash,
        "status": "READY",
    }


def discover(ports=None, spidev_path="/dev/spidev0.1"):
    """Return read-only inventory of connected ESP-Sideband RF front-ends."""
    found = []
    if ports is None:
        try:
            from serial.tools.list_ports import comports

            ports = list(comports())
        except ImportError:
            ports = []
    for p in ports:
        item = classify_usb_port(p)
        if item is not None:
            found.append(item)
    spi = Path(spidev_path)
    if spi.exists():
        found.append(
            {
                "id": "cc1101-spi",
                "name": "CARDPUTER CC1101",
                "band": "300-928M",
                "transport": "spi",
                "port": str(spi),
                "status": "READY",
            }
        )
    tools = {t: bool(shutil.which(t)) for t in ("dump1090", "rtl_ais", "rtl_433", "esptool")}
    return {"rx_only": True, "devices": found, "external_tools": tools}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spidev", default="/dev/spidev0.1")
    args = ap.parse_args(argv)
    print(json.dumps(discover(spidev_path=args.spidev), indent=2))


if __name__ == "__main__":
    main()
