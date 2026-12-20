# Field measurements

These modes share **one XIAO ESP32-C6**, but require different firmware. Never
run both at once. Nothing here flashes a board. Keep backups and binding records
outside the repo. Do not use the separate Nordic `device` selector for a C6.

## Burst energy, not a network survey

With the [qualified ESP-SDR burst image](https://github.com/ESPARGOS/esp-sdr/tree/3ab3b65bb62f2d9427ee33c2c3b627427e729294)
already loaded on a XIAO ESP32-C6, close other serial clients. Install PySerial
with `python -m pip install '.[usb]'`. Supply the independently verified macOS callout
port, USB location from PySerial and lowercase SHA-256 of the UTF-8 USB serial
(no newline). Use the built-in antenna. The XIAO GPIO sequence is board-specific.

```sh
mkdir -p build
(set -C; .venv/bin/python -m esp_sideband.sweep --port "$PORT" --location "$LOCATION" \
  --serial-sha256 "$SERIAL_SHA256" --rounds 16 --auto-gain >build/baseline.json) && \
  .venv/bin/python -m esp_sideband.energy build/baseline.json --plot build/map.png
```

Use `--auto-gain` to probe all 16 centers and step gain downward until zero
windows clip, then lock that single gain index for the full sweep. Pass
`--gain INDEX` to lock an explicit gain across two comparable A/B runs, then
diff them with `esp_sideband.energy baseline.json --compare active.json --plot diff.png`.

Each round alternates sweep direction. At each 802.15.4 center, sample 16,380
complex values at 16 MS/s, fixed gain, nominal 12 MHz filter. Verify CRC and
reject duplicate bursts. Split into 63 complete 16 µs Hann windows; omit the
partial tail. Sum the bins 125 kHz to 1 MHz either side of center to suppress
DC leakage. No IQ is saved. P95 measures stronger signals, not absolute dBm.
Elevated = fraction of usable windows at least 10 dB above that center's own
10th percentile. Always inspect the floor too: continuous energy raises it.
Clipping anywhere in a window excludes it; **do not rate a clipped channel as
quiet**. The bandwidth is narrower than a Wi-Fi channel. This neither identifies
a protocol nor measures true airtime: 16 rounds represent only 16.128 ms of
analyzed windows per center, spread over a much longer interval. Compare repeated
runs with one household device on vs off, keeping antenna and settings fixed.

## Passive 802.11g/n LTF CSI from 40 MS/s ESP-SDR bursts

`esp_sideband.wifi_csi` decimates 40 MS/s CAP20 bursts (ESP-SDR rate code `1`) to
20 MS/s, detects the IEEE 802.11a/g/n Long Training Field via 64-sample
delay-and-correlate, estimates carrier frequency offset, checks active-to-null
subcarrier power and channel-impulse compactness, and extracts the 52-subcarrier
normalized amplitude profile. This validates live Wi-Fi CSI extraction without
associating to an AP or requiring credentials; continuous 10+ Hz walk-through
motion tracking still requires continuous CSI streaming firmware such as
`csi_recv_router`.

## Wi-Fi motion via router CSI

Use Espressif's [csi_recv_router](https://github.com/espressif/esp-csi/tree/master/examples/get-started/csi_recv_router)
for ESP32-C6 with your own 2.4 GHz router. Unlike the spectrum mode, the example
associates and pings the router. Use a private build configured locally; keep
credentials, firmware images and raw logs out of Git. Follow the board's
[antenna selection](https://wiki.seeedstudio.com/xiao_esp32c6_getting_started/).
Feed the unprefixed 15-field `CSI_DATA,seq,mac,...` C6 CSV to stdin via your
existing serial reader, or replay a local file:

```sh
python3 -m esp_sideband.motion --graph < /path/to/c6-router.csv
python3 -m esp_sideband.motion --summary < /path/to/c6-router.csv
```

Use `--graph` on a small terminal, `--summary` for one field-trial JSON report
at EOF (duration, threshold, event count, events/hour, timestamps), or omit both
for streaming JSON. Keep the room still for initial calibration (10 seconds
after warmup, at least 50 scores). The marker is the threshold. The distance
between normalized amplitude profiles about 200 ms apart is smoothed over five
observations. Three consecutive high scores open an event, with a 350 ms hold
to avoid counting the trailing edge. Samples must come from a single stable
router, channel and CSI format. A gap over 300 ms clears comparison history.
Restart after moving either endpoint. No MACs or raw CSI in output. This
measures channel changes, **not presence or identity**.

For a field test, compare 20 separated walk-throughs with independent event times
against 30 minutes in a vacant room with the fan running. Record misses and
false events per hour. A synthetic trace cannot establish those figures.
