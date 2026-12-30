# Offline LTE TDD replay

`lte-replay` identifies networks from public SystemInformationBlockType1 (SIB1)
broadcasts in a local C6 FSB1 recording. It does not open a device or tune a radio.
This is LTE, not a 5G NR detection. For 5G use [nr-replay](nr.md).

## Requirements

- Install the optional parser and operator directory with `pip install '.[lte]'`.
- Supply a trusted **TDD-capable** external `tower_sib1` executable and its
  independently recorded SHA-256 digest. Build it below; the stock
  Observatory decoder at this revision is FDD-only and is not a substitute.
  A matching digest checks file identity, not whether a program is trustworthy.
- Use 20–400 CRC-valid snapshots from one LO (16 MS/s, 16,380 packed samples
  each). Automatic calibration needs distinct snapshots spanning 2–20 s with
  increasing board timestamps and a consistent OFDM clock. Use `--ppm NUMBER`
  for a known correction. Do not carry a correction across cold starts.

## Build the external decoder once

From a Sideband checkout or unpacked source distribution, with Python 3.12+
and a native C compiler (`cc`, or set `CC` to a compiler path):

```sh
mkdir -p build
git clone --no-checkout https://github.com/Keven-Crick/esp32-space-observatory.git build/observatory
git -C build/observatory checkout --detach 80c5b529b0a52c72a9b749146e37232a93584604
EXPECTED_SHA256=$(python3 tools/build_lte.py build/observatory build/lte) || exit 1
DECODER="$PWD/build/lte/tower_sib1"
printf '%s  %s\n' "$EXPECTED_SHA256" "$DECODER"
```

Keep that digest separately for later replays. The offline builder checks both C
files by SHA-256, writes modified source, license and executable to a **new**
directory and prints only the executable digest to stdout. Build on the replay
machine: CPU and toolchain can change the binary. No decoder is bundled in the
wheel. The recipe and external decoder are GPL-3.0-only (see `tools/COPYING.lte`),
based on Keven Crick’s [terrestrial decoder](https://github.com/Keven-Crick/esp32-space-observatory/tree/80c5b529b0a52c72a9b749146e37232a93584604/decoders).
Only `tower_sib1.c` and `ltedec.c` are used. The upstream tree stays untouched.

## Reproduce a positive decode without hardware

With the same checkout and Python environment (including NumPy and the LTE extra):

```sh
python3 tools/make_lte_tdd.py build/observatory build/synthetic-tdd.bin &&
  esp-sideband lte-replay build/synthetic-tdd.bin --decoder "$DECODER" --sha256 "$EXPECTED_SHA256" > build/synthetic.json &&
  esp-sideband serve --lte-json build/synthetic.json
```

Expect **001-01 · Band 40 · REPLAY**. This is a test network, not reception.
The GPL-3.0-only helper checks the pinned `samples/make_samples.py` digest,
adapts only its recording and LTE code in a temporary directory, and refuses
to replace an existing recording. It generates 64 seeded, noisy snapshots at
2350 MHz (10 MHz channel, one port, configuration 2/7, +2.5 ppm). No RF input,
transmission, real identifiers, or private recordings are involved.

The six-block assignment starts at block 22, deliberately between group
boundaries and overlapping the central synchronization region. The TDD 1A
search first tries group-aligned starts to preserve weak-signal recovery.
Only after a miss does it try every localized start with the original length
limits. This second pass costs more CPU and memory. It is not a
complete decoder for every possible LTE grant.

Run the optional compiler and end-to-end tests from the checkout:

```sh
SIDEBAND_OBSERVATORY=build/observatory python3 -m unittest discover -s tests -p test_build_lte.py
```

The tests also use the public FDD control and omit every even-frame subframe 5
window in the TDD fixture. This leaves the master broadcast but no SIB1. Random
shuffles are not a reliable negative here: complete valid blocks can survive.

## Replay

```sh
# Use DECODER and EXPECTED_SHA256 from the trusted build, not a fresh hash at replay time.
umask 077
esp-sideband lte-replay capture.bin --decoder "$DECODER" --sha256 "$EXPECTED_SHA256" > lte.json &&
  esp-sideband serve --lte-json lte.json
```

Open <http://127.0.0.1:8765/>. The feed shows **LTE TDD**, band, network code
and **REPLAY**. The name is a local directory lookup, not broadcast text; the
numeric PLMN is authoritative. A console without the extra shows codes only.
This is a startup event, not a live receiver or a session-bundle field.

## Decoder contract and limits

The CLI invokes `DECODER CAPTURE LO_MHZ PPM` with `TDD=1`, not inherited test
flags. The decoder must handle TDD synchronization, control assignments and
reserved symbols, check CRC24A and emit `tower_sib1` JSON with `lo_mhz`,
`snapshots` and `cells`. Each decoded `raw_hex` needs `fc_mhz`, `tbs` in bits
and `plmns`. Sideband independently checks the message type, canonical UPER
encoding, zero padding, TDD configuration and network codes. The tested build
uses subframe 5 PHICH multiplier zero. Other schedules may not decode.

Unconfirmed cells do not identify a network. An empty `networks` list means no
confirmed SIB1, not an empty band. Invalid input or a malformed result fails
with exit status 2. The summary retains snapshot count, ppm and unique network
code/band pairs, not cell identifiers, tracking areas, raw bytes or timestamps.
Treat even the summary as private: network codes identify countries and operators.

Pass `--mode fdd` to replay public FDD broadcasts (bands `1–32` and `65–88`) using the same
`tower_sib1` build with `TDD=0`. The default remains `--mode tdd`.
