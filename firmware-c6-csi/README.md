# ESP-Sideband C6 Passive Wi-Fi CSI Firmware

Receive-only ESP-IDF v5.4 firmware for the **Seeed Studio XIAO ESP32-C6**.

- Selects the XIAO onboard ceramic antenna (`GPIO3=0`, `GPIO14=0`).
- Runs Wi-Fi in promiscuous receive-only mode (`WIFI_STORAGE_RAM`, `WIFI_PS_NONE`) — **no SSID/password required, never associates or transmits**.
- Streams 15-field `CSI_DATA,...` CSV over USB-Serial/JTAG directly compatible with `python3 -m esp_sideband.motion --auto-lock --graph`.
- Accepts newline ASCII commands over USB serial: `PING` (`SB/CSI PONG ch=N`) and `CH <1..13>` (`OK CH N`).

## Build (Docker / ESP-IDF v5.4)

```sh
docker run --rm -v "$PWD/firmware-c6-csi:/project" -w /project espressif/idf:v5.4 \
  bash -c 'idf.py set-target esp32c6 && idf.py build && cd build && esptool.py --chip esp32c6 merge_bin -o esp-sideband-c6-csi-merged.bin --fill-flash-size 4MB @flash_args'
```

Back up and verify the board's existing 4 MiB flash before flashing, and restore it afterward.
