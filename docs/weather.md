# 433 MHz weather sensors and CC1101 band survey

Run from the repository root. Replay uses only the Python standard library.

```sh
python3 -m esp_sideband.weather --pulses nexus.txt
python3 -m esp_sideband.weather --pulses rubicson.txt --include-rubicson
python3 -m unittest discover -s tests -p test_weather.py
```

One positive `mark_us gap_us` pair per line, whitespace separated, up to
100,000 pairs (64 characters per line). Include the separator pulse after each
row: for example `500 1000` is zero, `500 2000` is one, `500 4000` closes a
row and `500 5000` closes a burst. Incomplete rows are discarded. To try the
thermometer-only example without a file:

```sh
python3 -c 'for _ in range(3):
    for bit in format(0xb780f9f00, "036b"): print(500, 1000 + 1000 * int(bit))
    print(500, 4000)' | python3 -m esp_sideband.weather --pulses /dev/stdin
```

Expect one Nexus-T reading: ID 183, channel 1, battery OK, 24.9 °C. Humidity
zero denotes no hygrometer. A sensor ID can change after battery replacement.
Pass `--include-rubicson` to also decode CRC-8 validated Rubicson/TE44 frames.

## Live RX and band survey on Cardputer Zero

Use only with your own nearby sensor and an **idle, exclusively available**
CC1101 (26 MHz crystal, mode 0, `/dev/spidev0.1`). The existing `spidev`
Python binding is required only here. Do not run alongside another radio app;
the advisory lock only protects cooperating clients.

```sh
python3 -m esp_sideband.weather --scan-band --start-mhz 433.05 --stop-mhz 434.79 --step-mhz 0.05
python3 -m esp_sideband.weather --listen 70 --auto-threshold --margin-db 12 --include-rubicson
```

`--scan-band` sweeps the selected sub-GHz range with a 58 kHz RX filter and
reports per-frequency min/median/P95/max RSSI plus overall band noise floor and
top peaks. `--listen` runs for 1–120 seconds, optionally auto-calibrating the
RSSI gate from a 1-second ambient floor measurement (`--auto-threshold`), and
returns RSSI summary stats, structural pulse counts, and `weather`. No raw
samples or traffic are saved. Polling occupies CPU and Linux scheduling may miss
edges. Allow a complete reporting interval; for example, the DG-R8H sends about
once a minute.

Only RX and IDLE strobes are used. SPI RSSI polling needs no GPIO wiring or
pin changes. The receiver verifies the chip and IDLE state, saves the affected
registers including calibration, and checks restoration on normal exit,
exceptions and handled INT/TERM/HUP. Hard kills or SPI failure can prevent
restoration. No reset, transmission, power or display controls.

## Validation and limits

The [rtl_433 Nexus protocol](https://github.com/merbanan/rtl_433/blob/master/src/devices/nexus.c)
uses 36 MSB-first bits: ID, battery/test/channel, signed 12-bit tenths °C,
`F` marker and humidity. We allow a trailing zero and require three matching
payloads in a burst. Channel 4, implausible humidity and Rubicson CRC matches
are rejected by default (Rubicson/TE44 frames are decoded when
`--include-rubicson` is passed). Nexus has **no checksum**: repeats reduce
false reports but do not authenticate readings, and the overlap filter can
reject a genuine sensor.

Tests use three measured rows from [rtl_433_tests Nexus 03](https://github.com/merbanan/rtl_433_tests/tree/master/tests/nexus/03)
(`g027_433.92M_250k.cu8`: four-sample bins, mean squared magnitude around
127 above 13640, 16 µs per bin), checked against the companion JSON, plus a
[Technoline](https://github.com/merbanan/rtl_433_tests/tree/master/tests/nexus/02)
thermometer vector. For radio settings see the [TI CC1101 datasheet](https://www.ti.com/lit/ds/symlink/cc1101.pdf)
(RSSI, frequency programming, register map) and [TI DN022](https://www.ti.com/lit/an/swra215e/swra215e.pdf)
(OOK gain control). `round(433.92 / 26 * 65536) = 0x10b071`. Disabling sync
detection keeps RSSI updating rather than freezing it on a packet.
