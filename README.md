![A listener with a handheld radio looks up at a tower above the city at dusk](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/esp-sideband.jpg)

# ESP-Sideband

Turn a laptop or pocket Linux terminal into a radio lab, starting with a simulated Wi-Fi signal.

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](https://github.com/vincentkoc/esp-sideband/blob/main/pyproject.toml) [![Check](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml) [![Sponsor vincentkoc](https://img.shields.io/badge/Sponsor-vincentkoc-b03b70)](https://github.com/sponsors/vincentkoc)

**English** · [简体中文](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.zh-CN.md) · [日本語](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ja.md) · [한국어](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ko.md) · [Español](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.es.md) · [Français](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.fr.md) · [Deutsch](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.de.md) · [Русский](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ru.md)

What does a footstep look like on a Wi-Fi link? The demo simulates someone walking through the signal every eight seconds. The console plots how the link changes across individual frequencies and flags bursts of activity. With a receiver connected, you can compare 2.4 GHz channels, inspect 433 MHz signals or read weather sensors.

## Try it without a radio

Use Python 3.12 or newer. The first install downloads the Python dependencies. The demo runs locally without opening a radio.

```sh
git clone https://github.com/vincentkoc/esp-sideband.git
cd esp-sideband
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

Open the [Wi-Fi channel state information (CSI) view](http://127.0.0.1:8765/?band=csi). Allow about 11 seconds for calibration. Watch for the curve to cross the middle dotted line and turn orange as the display switches from **QUIET** to **MOTION**. Press **M** to mark a burst.

![Simulated Wi-Fi activity: the curve rises above the middle line and turns orange as the heatmap below it lights up](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-csi.png)

Stop the server with **Ctrl-C**. If port `8765` is busy, choose another with `--port` and change the URL to match.

### Other views

For a terminal view, leave the server running and use a second terminal in the same directory.

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

For a separate browser window, run `esp-sideband app --demo`. It opens on the start page, which gives one answer per receiver. Add `--band csi` to go straight to Wi-Fi motion. Add `--pocket` for 480 × 270. The launcher keeps the server running until Ctrl-C, even when an existing browser takes the window.

![Start page with simulated signals: the quietest 2.4 GHz channel, the strongest 433 MHz signal and whether anything is moving](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-all.png)

### Make a test signal

Use a fresh `build/` directory for these files. The first two commands after `mkdir` generate a two-tone recording and plot its spectrum in `build/tone.png`. The last two generate and decode a synthetic Mode S frame. Look for `"crc": "ok"` in the result.

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

Run `esp-sideband capabilities` to list the supported modes. It does no hardware checks. Use `esp-sideband <command> --help` for arguments. From a source checkout, `python -m esp_sideband` runs the same CLI.

## Choose a receiver

Choose the measurement first. The Python tools handle analysis and plotting. Each firmware image supports one receiver profile.

| Task | Hardware and software | Start here |
| --- | --- | --- |
| Compare energy at 16 centers across 2.4 GHz | XIAO ESP32-C6 running the separate ESP-SDR burst image | [Sweep, compare and plot](https://github.com/vincentkoc/esp-sideband/blob/main/docs/field.md) |
| Measure changes in a Wi-Fi link | XIAO ESP32-C6 running the passive CSI image | [Build and stream CSI](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) |
| Survey 433 MHz or read weather sensors | Linux handheld with a CC1101 on SPI0.1 | [Band scans and pulse replay](https://github.com/vincentkoc/esp-sideband/blob/main/docs/weather.md) |
| Identify LTE TDD networks from public broadcasts | Offline FSB1 recording and a separate TDD decoder | [Replay LTE](docs/lte.md) |
| Replay terrestrial 5G NR synchronization and broadcast signals | Offline FSB1 recording and external Observatory decoders | [Try the synthetic 5G sample](https://github.com/vincentkoc/esp-sideband/blob/main/docs/nr.md) |
| Count ADS-B and AIS messages | Text from an external decoder such as dump1090 or rtl_ais | [Air and sea feeds](https://github.com/vincentkoc/esp-sideband/blob/main/docs/airsea.md) |
| Check for a fixed 915 MHz lab packet | XIAO nRF52840 Sense with an external SX1262 | [Nordic firmware](#nordic-firmware) |

The passive CSI image can also show **QUIET** or **MOTION** on a [small OLED display](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md#optional-oled), without a computer. The two C6 images use different protocols. Choose one image at a time. For serial discovery and live C6 commands on macOS, install `python -m pip install '.[usb]'` and run `esp-sideband probe`. The inventory lists candidate serial ports and SPI device paths without opening them. Verify the physical board before selecting it. For local CC1101 access on Linux, install `python -m pip install '.[spi]'`.

## Save a session

In the console, press **H** for the start page, **1–5** to switch bands, **R** to request a configured scan, **M** to add a mark and **0** to open the menu. Choose **SAVE SESSION**, then stop the demo. In the activated environment, run this from the directory containing the download to reopen the summary:

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

A bundle is a summary, not a recording of the waveform. It can include baseline and active energy reports, the latest sub-GHz scan, air and sea message counts, and marks. The Air-Sea page counts messages by type. It does not track aircraft or ships. Raw CSI, USB identity data and the full event feed stay out of the bundle. Mark labels are included, so keep them anonymous.

**Keep the console on localhost.** The server defaults to loopback. Anyone with access to the console can view its state and trigger configured actions. Keep raw CSI CSV, device bindings, USB inventory, receiver logs and flash backups private. The C6 CSV includes link MAC addresses.

## Nordic firmware

`make firmware` builds the USB control image. `make firmware-lora` adds the fixed SX1262 receive profile for a 32 MHz crystal module with DIO2 RF switching. The [pin assignments](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/sx1262_board.rs) and [receive profile](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/lora.rs) are compiled into the image. Both targets check the ARM application slot before copying the ELF to `build/firmware/`.

The LoRa image can also show results on a 128 × 64 SSD1306 display at address `0x3C`, with SDA on D4 and SCL on D5, as on the Seeed XIAO Expansion Board. It looks for the display once, at power-up. Without one, the image works as before. Building it needs an Arm C compiler (`arm-none-eabi-gcc` with newlib).

![LoRa receiver display after a match, drawn by the firmware's own code from a test result](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/oled-lora.png)

### Verify the board on macOS

Use a source checkout on macOS for the native USB helper. Run `make usb-helper`, then use an owner-only JSON file outside the checkout with exactly four string fields. Set `vid` to `2886`, `pid` to `8045`, `port` to the verified callout path and `location` to the physical USB location ID as `0x` followed by eight lowercase hexadecimal digits. The location ID must be nonzero. Set `BINDING` to the file path and `PORT` to the same verified port.

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select` checks ownership and identity without opening the serial device. `caps` opens the verified device and queries its running firmware. With the external radio profile, `device lora-rx` checks for the eight-byte marker `SIDEBAND` during one receive window.

## Build and test

Start in a clean checkout with the virtual environment active. The install and toolchain steps download dependencies. The Rust targets need rustup, and `firmware-lora` also needs an Arm C compiler. The screen tests need Node.js and a C compiler. The ESP32-C6 build uses [ESP-IDF in Docker](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md).

```sh
python -m pip install '.[dev]'
make check-python test-host test-ui test-c6
make toolchain
make test-firmware firmware firmware-lora
make dist
```

The console and both displays are drawn with [Halfpane](https://github.com/vincentkoc/halfpane). `make ui` rebuilds the console's screens and needs clang with WebAssembly support. `make screenshots` redraws the pictures in `docs/screens/` from simulated signals.

`make dist` builds the source archive and Python wheel in `dist/`. The source archive includes the firmware projects, tests, guides and macOS helper source. The wheel contains the Python tools. These commands do not publish packages or flash hardware.
