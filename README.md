# ESP-Sideband

A modular, receive-only multi-band RF workbench for cheap microcontrollers, pocket Linux handhelds (Cardputer Zero), and external SDR feeds. Heavy DSP and visualization run on the host; microcontrollers stay thin, passive, and strictly bound by USB identity.

| Band / Mode | Front-end | Capabilities |
| --- | --- | --- |
| **2.4 GHz Spectrum** | Seeed XIAO ESP32-C6 (`esp-sdr`) | Zero-clip auto-gain sweep across Zigbee 11–26, Wi-Fi 1/6/11 overlay, A/B diff, PNG plots |
| **Wi-Fi CSI Motion** | Seeed XIAO ESP32-C6 (`firmware-c6-csi/`) | Passive receive-only ~37 Hz CSI (zero Wi-Fi creds/TX), auto-link lock, adaptive threshold, cadence FFT |
| **433 MHz Sub-GHz** | Cardputer Zero CC1101 (`/dev/spidev0.1`) | Band RSSI survey, CW/spur vs OOK classifier, Nexus / Rubicson CRC-8 / Prologue / EV1527 decoders |
| **915 MHz LoRa** | XIAO nRF52840 Sense + SX1262 (`firmware/`) | Rust Cortex-M4F RX-only profile (`SF7`, `125 kHz`, `CR 4/5`, sync `0x1424`, marker `SIDEBAND`) |
| **1090 / 162 MHz Air & Sea** | External RTL-SDR (`dump1090`, `rtl_ais`) | Verified Mode S DF17 & single-fragment AIVDM aggregate feeds into the radar console |

## Quickstart

Requires Python 3.12+ (`numpy`, `matplotlib`; `pyserial` only for live USB commands; `spidev` only on Cardputer Zero).

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# Discover connected USB/SPI RF front-ends (read-only, never opens ports)
.venv/bin/python -m esp_sideband probe

# Launch the frameless dark-OLED desktop app (or --pocket for 480x270)
.venv/bin/python -m esp_sideband app --demo
.venv/bin/python -m esp_sideband app --demo --pocket

# Or run the local SSE server (PWA-ready: Add to Dock / Home Screen)
.venv/bin/python -m esp_sideband serve --demo --port 8765

# Live 40-column pocket terminal tuner (Cardputer Zero / SSH)
.venv/bin/python -m esp_sideband tui --url http://127.0.0.1:8765 --band csi
```

Console hotkeys: `1`–`5` switch band (`2.4G`, `SUB-G`, `CSI`, `LORA`, `AIR·SEA`), `←`/`→` move frequency cursor, `R` trigger live RX scan, `M` drop a ground-truth mark, `T` cycle palettes (`OLED` / `AMBER` / `FLIPPER` / `DMG` / `PAPER`), `S` toggle 8-bit square-wave SFX, `0` or `ESC` open Menu.

## CLI & Field Lab Modules

Every tool works both via `python3 -m esp_sideband <cmd>` and directly as `python3 -m esp_sideband.<module>`:

- `probe`: read-only USB/SPI hardware inventory (hashes USB serials, never opens ports).
- `serve` / `app` / `tui`: unified dark-OLED console (`/events` SSE push, `/api/action` RX-only triggers, `/manifest.json` PWA, `--bundle` session replay).
- `sweep` & `energy`: 2.4 GHz C6 burst energy map (`--auto-gain`, `--compare`, `--plot`). See [docs/field.md](docs/field.md).
- `motion`, `csi-live`, & `wifi-csi`: passive 802.11g/n LTF CSI extraction & continuous C6 CSI motion scoring. See [firmware-c6-csi/README.md](firmware-c6-csi/README.md).
- `weather` & `subg`: CC1101 433 MHz band survey, carrier/spur classifier, and OOK weather/remote decoders. See [docs/weather.md](docs/weather.md).
- `airsea`: verified Mode S DF17 and AIVDM counters (`--push http://127.0.0.1:8765` for live radar). See [docs/airsea.md](docs/airsea.md).
- `tone`, `spectrum`, `adsb-frame`, `adsb-demo`, `adsb-iq`, `capabilities`, `device`: offline IQ/Mode S replay and bound XIAO nRF52840 USB/SX1262 control.

## Build & Test

```sh
make test          # Python host suite + Rust firmware unit tests
make usb-helper    # macOS IOKit USB identity verifier (-Wall -Wextra -Werror)
make firmware      # Cortex-M4F XIAO nRF52840 USB image + ELF memory-map check
make firmware-lora # Cortex-M4F XIAO nRF52840 + SX1262 RX-only image
```

Build the receive-only ESP32-C6 passive CSI image via Docker (`espressif/idf:v5.4`) using [firmware-c6-csi/README.md](firmware-c6-csi/README.md). Always back up and byte-verify a board's 4 MiB flash before temporary lab images and restore afterward.

## Safety & Privacy Defaults

- **Receive-only by design:** no firmware or host module transmits RF frames, deauths, or injects packets.
- **Strict USB binding:** hardware commands verify exact VID/PID, physical USB location, hashed serial, and `lsof` exclusivity before opening a port.
- **Zero identifier retention:** CSI motion, air/sea summaries, and exported bundles scrub MAC addresses, SSIDs, and raw aircraft/vessel identifiers.
