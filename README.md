# ESP-Sideband

Explore radio signals from a laptop or a pocket Linux terminal. Start with the simulated Wi-Fi channel, replay a recording, or connect a receiver. The Python host does the analysis and plotting. Each firmware image serves one receiver profile.

## Try it without a radio

From the project root, use Python 3.12 or newer.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

Open [the local console](http://127.0.0.1:8765/?band=csi). Give the synthetic stream about 11 seconds to calibrate. You'll see activity in bursts as the simulated link changes. Press **M** to mark an event and **0** to open the menu. Stop the server with Ctrl-C.

For a terminal view, leave the server running and use a second terminal in the same directory.

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

For a separate browser window, run `esp-sideband app --demo --band csi`. Add `--pocket` for 480 × 270. The launcher keeps the server running until Ctrl-C, even when an existing browser takes the window.

### Make a test signal

These commands write new files. The first pair generates a two-tone recording and plots the spectrum. The last pair checks a synthetic Mode S frame. Look for `"crc": "ok"` in the result.

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

Run `esp-sideband capabilities` to list the supported modes. It does no hardware checks. Use `esp-sideband <command> --help` for arguments. From a source checkout, `python -m esp_sideband` runs the same CLI.

## Choose a receiver

| Task | Hardware and software | Start here |
| --- | --- | --- |
| Compare energy at 16 centers across 2.4 GHz | XIAO ESP32-C6 running the separate ESP-SDR burst image | [Sweep, compare and plot](docs/field.md) |
| Measure changes in a Wi-Fi link | XIAO ESP32-C6 running the passive CSI image | [Build and stream CSI](firmware-c6-csi/README.md) |
| Survey 433 MHz or read weather sensors | Linux handheld with a CC1101 on SPI0.1 | [Band scans and pulse replay](docs/weather.md) |
| Count ADS-B and AIS messages | Text from an external decoder such as dump1090 or rtl_ais | [Air and sea feeds](docs/airsea.md) |
| Check for a fixed 915 MHz lab packet | XIAO nRF52840 Sense with an external SX1262 | [Nordic firmware](#nordic-firmware) |

The two C6 images use different protocols. Choose one image at a time. For serial discovery and live C6 commands on macOS, install `python -m pip install '.[usb]'` and run `esp-sideband probe`. The inventory lists candidate serial ports and SPI device paths without opening them. Verify the physical board before selecting it. For local CC1101 access on Linux, install `python -m pip install '.[spi]'`.

## Save a session

In the console, press **1–5** to switch bands, **R** to request a configured scan, **M** to add a mark and **0** to open the menu. Choose **Export session**. Replay the downloaded file with the following command.

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

A bundle contains baseline and active energy reports, the latest sub-GHz scan, air and sea message counts, and marks. The radar groups message types into illustrative positions. It does not track aircraft or ships. Raw CSI, USB identity data and the full event feed stay out of the bundle. Mark labels are included, so keep them anonymous.

The server defaults to loopback. Keep it there. Anyone with access to the console can view its state and trigger configured actions. Keep raw CSI CSV, device bindings, USB inventory, receiver logs and flash backups private. The C6 CSV includes link MAC addresses.

## Nordic firmware

`make firmware` builds the USB control image. `make firmware-lora` adds the fixed SX1262 receive profile for a 32 MHz crystal module with DIO2 RF switching. The [pin assignments](firmware/src/sx1262_board.rs) and [receive profile](firmware/src/lora.rs) are compiled into the image. Both targets check the ARM application slot before copying the ELF to `build/firmware/`.

Use a source checkout on macOS for the native USB helper. Run `make usb-helper`, then use an owner-only JSON file outside the checkout with exactly four string fields. Set `vid` to `2886`, `pid` to `8045`, `port` to the verified callout path and `location` to the physical USB location ID as `0x` followed by eight lowercase hexadecimal digits.

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select` checks ownership and identity without opening the serial device. `caps` opens the verified device and queries its running firmware. With the external radio profile, `device lora-rx` checks for the eight-byte marker `SIDEBAND` during one receive window.

## Build and test

Start in a clean checkout with the virtual environment active. The Rust targets need rustup. The ESP32-C6 build uses [ESP-IDF in Docker](firmware-c6-csi/README.md).

```sh
python -m pip install '.[dev]'
make check-python test-host
make toolchain
make test-firmware firmware firmware-lora
make dist
```

`make dist` builds the source archive and Python wheel in `dist/`. The source archive includes the firmware projects, tests, guides and macOS helper source. The wheel contains the Python tools. These commands do not publish packages or flash hardware.
