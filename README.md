# ESP-Sideband

ESP-Sideband replays radio lab signals from files. A separate USB application for the Seeed Studio XIAO nRF52840 Sense reports its capabilities and optionally checks for one lab packet through a wired SX1262. Both firmware profiles boot with RF idle.

| Operation | Input | Output |
| --- | --- | --- |
| Spectrum and waterfall | One ESP-SDR CAP20 burst and its sample rate | PNG with mean power, frequency offset and time |
| 1090 MHz ADS-B replay | DF17 hex or sample-aligned 2 MS/s baseband IQ | CRC-checked frame type and sample offset |
| USB capabilities | Explicitly selected XIAO running ESP-Sideband | Firmware protocol and compiled radio profile |
| LoRa lab receive | External SX1262 and a matching lab packet | Match, miss, timeout or radio error |

## Run an offline lab

Use Python 3.12+ and these commands from the repository root. Output paths must be new.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
mkdir -p build/demo
.venv/bin/python -m esp_sideband capabilities
.venv/bin/python -m esp_sideband tone build/demo/tone.cap20
.venv/bin/python -m esp_sideband spectrum build/demo/tone.cap20 \
  --rate 8192000 --fft 256 --output build/demo/tone.png
.venv/bin/python -m esp_sideband adsb-frame 8d000000085c15851050cbb850ba
.venv/bin/python -m esp_sideband adsb-demo build/demo/df17.cap20
.venv/bin/python -m esp_sideband adsb-iq build/demo/df17.cap20
```

The tone moves from +1.024 MHz to −2.048 MHz halfway through the waterfall. Enter the actual sample rate in Hz for other files. CAP20 packs consecutive signed 10-bit I and −Q fields least-significant bit first. ESP-Sideband restores the sign of Q before the complex FFT. For a saved ESP-SDR `DATA` reply including its line header, add `--framed` to validate its count and CRC32. Raw payloads carry neither. See the [ESP-SDR wire format](https://github.com/ESPARGOS/esp-sdr/blob/main/docs/protocol.md).

The plot uses consecutive Hann windows. Spectrum power is averaged in linear units and scaled to dBFS per bin. One waterfall row represents one complete window. An incomplete last window is omitted. Each invocation accepts at most 1,048,576 samples.

The synthetic ADS-B fixture has one DF17 identification frame at sample 11, type code 1. The decoder checks the four preamble pulses, half-bit pulse positions and the 24-bit Mode S remainder. A malformed hex vector exits with an error. IQ with no valid frames returns an empty list. For an existing **lab fixture** from an external 1090 MHz receiver, use `adsb-iq FILE --format cu8` for interleaved unsigned I,Q bytes at 2 MS/s. The MVP assumes sample-aligned pulses. It does not perform timing recovery, decode other downlink formats, track aircraft or control a live receiver. [Mode S framing](https://mode-s.org/1090mhz/content/introduction.html) · [CRC polynomial](https://mode-s.org/1090mhz/content/ads-b/8-error-control.html)

## Build and test

Install the prerequisites through your existing development environment. The build needs Python 3, rustup, Cargo, Make and a host linker. The USB selector also needs macOS and its command-line developer tools. Use the Python environment above for the plot and tests.

```sh
make toolchain
make firmware
make firmware-lora
make usb-helper    # macOS only
make test
```

Make keeps the Rust toolchain and Cargo dependencies in this checkout and builds against the committed lockfile. The target is `thumbv7em-none-eabihf`. The two application ELFs are `build/firmware/esp-sideband-usb.elf` and `build/firmware/esp-sideband-sx1262-rx.elf`. Both use the Seeed S140 v7 application slot at `0x27000`. They contain neither a bootloader nor SoftDevice. Each build checks the ELF load segments, reset vector and initial stack against the application memory map. Flashing requires a separately verified restorable backup. [Seeed board definitions](https://github.com/Seeed-Studio/Adafruit_nRF52_Arduino/blob/master/boards.txt) · [Application memory map](https://github.com/Seeed-Studio/Adafruit_nRF52_Arduino/blob/master/cores/nRF5/linker/nrf52840_s140_v7.ld)

## Select a board

`capabilities` runs offline. For a qualified USB bench, keep the allocation in a mode-600 JSON file outside the checkout, owned by the operator. Its four string fields are `vid` (`2886`), `pid` (`8045`), `location` (the allocated eight-digit lowercase hex location with a `0x` prefix) and `port` (the full allocated macOS callout path). Supply the exact port independently to each device command.

```sh
.venv/bin/python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
.venv/bin/python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

Selection matches the callout in IOKit, checks its dial-in alias and nearest physical USB parent, then checks both device nodes and their open holders with lsof. Selection leaves the port closed. The capability query additionally requires the ESP-Sideband product descriptor, takes an exclusive tty, and checks the registry entry, both nodes and open holders again before exchanging a command. A mismatch, ambiguous ownership or unknown protocol response fails the operation. The firmware accepts newline-terminated ASCII at USB CDC DTR assertion. `PING` returns `SB/1 PONG`. `CAPS?` reports the **compiled** profile. Physical module presence is checked by the receiver on request.

## External LoRa profile

Use a 3.3 V SX1262 module for 915 MHz with a 32 MHz crystal and DIO2-controlled RF switch, common ground and a supply suitable for the module. The profile requires all seven assigned signals. The XIAO pin types fix ownership at build time.

| SX1262 signal | XIAO header | nRF52840 pin |
| --- | --- | --- |
| NSS | D0 | P0.02 |
| BUSY | D1 | P0.03 |
| NRESET | D2 | P0.28 |
| DIO1 | D3 | P0.29 |
| SCK | D8 | P1.13 |
| MISO | D9 | P1.14 |
| MOSI | D10 | P1.15 |

The profile uses SPI mode 0 at 1 MHz. It holds the module in reset until an explicit `device lora-rx --binding "$BINDING" --port "$PORT"` request. On an isolated own-beacon bench it checks one 250 ms receive window at 915 MHz, SF7, 125 kHz, coding rate 4/5, eight-symbol preamble, explicit header, CRC on, standard IQ and private sync word `0x1424`. A match requires the eight ASCII bytes `SIDEBAND`. Every outcome returns the module to reset. Payloads stay on the device. TCXO and host-controlled RF-switch modules require different wiring and firmware. The USB-only firmware leaves expansion pins unused. [Seeed pin map](https://github.com/Seeed-Studio/Adafruit_nRF52_Arduino/blob/master/variants/Seeed_XIAO_nRF52840_Sense/variant.cpp) · [Semtech SX126x command reference implementation](https://github.com/Lora-net/sx126x_driver)

## Verification and limits

The Python suite exercises packed IQ, FFT orientation and level, malformed inputs, Mode S CRC and pulse decoding, safe selection, and USB protocol negotiation on an owned pseudo-terminal. Native Rust tests exercise the same parser and receiver logic used in the application, including reset after failed transfers and unexpected interrupts. Both firmware profiles were cross-linked for Cortex-M4F and the macOS selector compiled. Physical USB enumeration, boot and SX1262 reception remain untested. All replay verification used generated signals. Transmission, BLE advertising, live 1090 MHz reception and arbitrary Nordic raw-IQ capture are outside this build.

Host DSP uses NumPy and Matplotlib. Firmware uses nrf52840-hal, nrf-usbd, usb-device, usbd-serial, embedded-hal and Cortex-M support crates. Upstream dependencies are resolved by the package managers under their respective licenses. The application includes its own fixed SX1262 receive sequence, replay codecs and synthetic fixtures.

## Field lab

Separate Python entry points, no automatic device selection or flashing:

- [2.4 GHz burst map and router motion](docs/field.md): `esp_sideband.sweep` → `esp_sideband.energy` on ESP-SDR; `esp_sideband.motion` consumes Espressif CSI CSV instead.
- [433.92 MHz Nexus thermometer](docs/weather.md): `esp_sideband.weather` accepts pulse replay or bounded CC1101 reception on Cardputer Zero.
- [Aircraft and marine counts](docs/airsea.md): `esp_sideband.airsea` checks AVR DF17 or single-fragment AIVDM from an external decoder. A live feed needs separate RF hardware.

- [Passive C6 Wi-Fi CSI firmware](firmware-c6-csi/README.md): receive-only ESP-IDF v5.4 XIAO ESP32-C6 CSI streamer paired with `esp_sideband.csi_live` and `esp_sideband.motion --auto-lock`.
- [Sub-GHz spectrum & OOK analyzer](esp_sideband/subg.py): CC1101 carrier classifier, band plots, and EV1527/Prologue/Nexus/Rubicson pulse decoding.
- [Live RF Console](esp_sideband/console.py): browser Through-Wall Wi-Fi CSI Radar (52-subcarrier heatmap + cadence FFT + ground-truth walk marks), 2.4 GHz map, and 433 MHz band view (`python3 -m esp_sideband.console --demo`).
- [Pocket TUI](esp_sideband/tui.py): 40-column single-screen terminal tuner for Cardputer Zero and small screens (`python3 -m esp_sideband.tui --band 24g --energy-json map.json`).
- [Frameless desktop app](esp_sideband/app.py): launches the dark-OLED SSE console in a frameless `--app` window (`python3 -m esp_sideband app --demo` or `--pocket`).
