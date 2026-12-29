# ESP-Sideband C6 Passive Wi-Fi CSI Firmware

Receive-only ESP-IDF v5.4.2 firmware for the **Seeed Studio XIAO ESP32-C6**.

- Selects the XIAO onboard ceramic antenna (`GPIO3=0`, `GPIO14=0`).
- Runs Wi-Fi in promiscuous receive-only mode (`WIFI_STORAGE_RAM`, `WIFI_PS_NONE`) — **no SSID/password required, never associates or transmits**.
- Streams 15-field `CSI_DATA,...` CSV over USB-Serial/JTAG directly compatible with `python3 -m esp_sideband.motion --auto-lock --graph`.
- Accepts newline ASCII commands over USB serial: `PING` (`SB/CSI PONG ch=N`) and `CH <1..13>` (`OK CH N`).
- Shows live motion on an optional 128 × 64 OLED.

## Optional OLED

![Quiet room and movement on the OLED, simulated signals](../docs/screens/oled-motion.png)

The picture is drawn from simulated signals by the same code the board runs.

The firmware looks for an SSD1306 128 × 64 I2C display at address `0x3C` when it
starts. The Seeed Studio Expansion Board for XIAO has one. To use your own
module, connect SDA to `D4`, SCL to `D5`, plus 3V3 and GND. Without a display,
the board streams CSI over USB as before.

The board picks the busiest station it hears, then asks you to keep the room
still for 10 seconds. After that it shows:

- `QUIET` or `MOTION` in letters you can read across the room
- how much moved, second by second. The middle line is the limit for this room
- how many movements it has seen, and how long ago the last one was

If the station goes silent for 10 seconds, the board looks for another one. The
display never shows a MAC address. It has no controls, so change the channel over
USB with `CH N`. If the picture is upside down on your module, turn the module
around or change `esp_lcd_panel_mirror` in `main/screen.c` to `true, true`.

## Build (Docker / ESP-IDF v5.4.2)

```sh
docker run --rm -v "$PWD:/project" -w /project/firmware-c6-csi espressif/idf:v5.4.2 \
  bash -c 'idf.py set-target esp32c6 && idf.py build && cd build && esptool.py --chip esp32c6 merge_bin -o esp-sideband-c6-csi-merged.bin --fill-flash-size 4MB @flash_args'
```

The merged image is `firmware-c6-csi/build/esp-sideband-c6-csi-merged.bin`.
Back up and verify the board's existing 4 MiB flash before flashing, and restore it afterward.

## Read the stream on macOS

From the project root, install `python -m pip install '.[usb]'` in your active
virtual environment. Run `esp-sideband probe` and verify the board. Set
`PORT`, `LOCATION` and `SERIAL_SHA256` from the matching serial entry. Keep that
inventory private. Close other serial clients before running one of these commands.

```sh
esp-sideband csi-live --port "$PORT" --location "$LOCATION" --serial-sha256 "$SERIAL_SHA256" --seconds 60
esp-sideband serve --csi-port "$PORT" --location "$LOCATION" --serial-sha256 "$SERIAL_SHA256" --channel 6
```

The host checks the firmware reply before tuning. A channel change starts a
new calibration. Leave the room still for the first 10 seconds after link
selection. The raw USB CSV includes MAC addresses. Use the motion summary
when sharing results.
