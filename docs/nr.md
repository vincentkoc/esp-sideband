# Replay a terrestrial 5G NR recording

`esp-sideband nr-replay` reads a local FSB1 recording. It does not tune a radio,
open a serial port, transmit, or download anything. This is a host-side replay,
not a change to the Wi-Fi CSI or Nordic firmware. No radio is needed for the example.

## Prepare the external decoders once

Activate the Python environment used to install ESP-Sideband. In a separate
working directory, build [Keven Crick's Observatory](https://github.com/Keven-Crick/esp32-space-observatory/tree/80c5b529b0a52c72a9b749146e37232a93584604/decoders)
with Git, Make and GCC. On macOS set `CC` to the versioned Homebrew GCC executable
(e.g. `export CC=gcc-15`), not Apple's `gcc` alias. NumPy is already an ESP-Sideband
dependency. The GPL-3.0-only NR decoders and synthetic recording stay in that
checkout; ESP-Sideband does not package them. Use a trusted build: the CLI verifies
Git HEAD for compatibility, not local changes or the compiled binaries.

```sh
git clone https://github.com/Keven-Crick/esp32-space-observatory.git observatory
OBS="$PWD/observatory"
git -C "$OBS" checkout --detach 80c5b529b0a52c72a9b749146e37232a93584604
make -C "$OBS/decoders" CC="${CC:-gcc}" nr_sync nr/polar_scl.so
```

## Run the synthetic example

```sh
esp-sideband nr-replay "$OBS/samples/nr_2140.bin" --observatory "$OBS" \
  --scs-khz 15 --ppm 2.5 --broadcast
```

Expected summary:

```json
{"mode":"nr","snapshots":40,"scs_khz":15,"pss_only":0,"sss":1,"broadcast":{"attempted":1,"mib":1,"sib1":1}}
```

- `pss_only` counts primary synchronization candidates without a resolved physical
  cell ID. `sss` counts candidates resolved by secondary synchronization. Neither
  proves the identity of a network or counts unique towers.
- Without `--broadcast`, only `nr_sync` runs and `broadcast` is `null`. With it,
  the public broadcast decoder gets the resolved candidates grouped by carrier.
  `attempted` excludes blocks outside the sampled bandwidth. `mib` and `sib1`
  count candidates with a decoded Master Information Block or System Information
  Block 1, respectively, not the number of repeated blocks. A zero can reflect
  insufficient timing or bandwidth. No detections is a valid result; bad input
  or a decoder failure exits with status 2.
- To see the result in the console, redirect the JSON to a fresh file with
  `> nr-summary.json` and run `esp-sideband serve --nr-json nr-summary.json`.
  Open <http://127.0.0.1:8765/>. Look for **5G NR · REPLAY** in the event feed.
  This is a startup event, not a live band or a session-bundle field.

For other authorized recordings, use 20–600 CRC-valid FSB1 snapshots at one LO,
16 MS/s, 16,380 packed 4+4-bit samples each. The LO is read from the frames.
Choose `--scs-khz 15` (default) or `30` for the upstream search raster and supply
your receiver's clock correction in `--ppm` (default 0). CAP20 and CSI files are
not FSB1. Raw recordings and decoder results may identify the location or network;
keep them private. By default the summary reports counts and spacing (plus `estimated_ppm` only in auto mode),
not frequencies, cell IDs, network identifiers, payloads or capture timestamps.

## Show public networks and advertised bands

Counts stay the default. Install the `nr` extra (`python -m pip install '.[nr]'`
from source) to opt in to independent SIB1 parsing. The `lte` extra supplies the
same dependency. Use a private directory for the summary:

```sh
esp-sideband nr-replay "$PRIVATE/new.bin" --observatory "$OBS" --ppm auto \
  --broadcast --networks > "$PRIVATE/nr.json" &&
  esp-sideband serve --nr-json "$PRIVATE/nr.json"
```

Add `--row12-dir` as described below when needed. The optional `networks`
list contains distinct combinations of `plmns` (public network codes) and
`bands` (advertised NR band numbers). One shared broadcast can name several
operators. Multiple bands do not imply separate transmitters. Missing band
information stays empty: the synthetic example advertises `001-01` and no band.
No decoded SIB1 gives `[]`. With a decoded block, a noncanonical encoding,
nonzero trailing padding or disagreement with the decoder's network codes
stops replay. No raw bits, tracking area, location or cell identity are exported.

The console labels known Singapore codes locally (Singtel, M1, StarHub and
SIMBA; [ITU E.212](https://www.itu.int/rec/T-REC-E.212/en) and
[SIMBA update](https://www.itu.int/dms_pub/itu-t/opb/sp/T-SP-OB.1295-2024-OAS-PDF-E.pdf)).
Other networks retain their numeric codes. Names are display hints, not a
subscriber or tower lookup. The feed shows network rows before the counts;
small screens show only the newest row. Use the JSON for the complete list.

## Replay SIB1 with default allocation row 12

If a recording yields a MIB but no SIB1, one possible reason is a scheduling
row the pinned decoder skips. From the Sideband source distribution, after
building Observatory as above, run:

```sh
mkdir -p build
python tools/build_nr_row12.py "$OBS" build/nr-row12
esp-sideband nr-replay "$PRIVATE/new.bin" --observatory "$OBS" --ppm auto \
  --scs-khz 15 --broadcast --row12-dir build/nr-row12
```

Use a new private output directory on the same host. The helper checks the
pinned `pdsch.py`, copies the NR dependencies and changes only the allocation
guard. Default table A row 12 (zero-based time index 11, mapping type A,
start symbol 1, length 13; TS 38.214 table 5.1.2.1.1-2) is allowed for SIB1
with zero reserved bits. Interleaving, modulation limits and CRC checks are
unchanged. Stock rows and the default counts-only summary are unchanged too.

The CLI verifies the adapted module digest and compares its runtime dependencies
against the selected trusted checkout. Use only trusted directories. Rebuild in
a fresh directory if the native library changes. The helper and generated
decoder are GPL-3.0-only (Keven Crick's Observatory, `tools/COPYING.lte`);
neither goes in the wheel. Omit `--row12-dir` for stock replay. This option
cannot recover symbols that were never captured.

## Estimate the clock for a recording

```sh
esp-sideband nr-replay "$PRIVATE/new.bin" --observatory "$OBS" --ppm auto --scs-khz 30 --broadcast
```

`--ppm auto` estimates one constant correction from this file before starting
any decoder. It uses the C6's 160 MHz board ticks, not host arrival times.
It measures repeated OFDM symbol tails (normal cyclic prefix) at 15 and 30 kHz
and searches for timing drift that aligns their harmonics across snapshots.
The reference can be LTE even when searching for NR. The requested `--scs-khz`
still selects the **NR** search. The same correction goes to sync and broadcast.
A clock estimate is not evidence of an NR cell.

Use distinct snapshots with increasing board timestamps spanning 2–20 seconds
and a strong, stable OFDM signal. The search covers ±25 ppm in 0.1 ppm steps; grid spacing is not
an accuracy guarantee. Weak signals, ambiguous peaks, boundary maxima, or
conflicting estimates stop replay with status 2, never a silent zero correction.
Use a measured numeric `--ppm` for short recordings, including the synthetic
example above, or if auto cannot lock. A numeric correction or the default
zero skips estimation and keeps the original summary format.

## Capture one dwell on a bound Mac USB device

Use only where authorized, on a dedicated XIAO C6 with the pinned Observatory
receive-only firmware (not the CSI or original ESP-SDR image). No automatic
flashing. The PHY may emit internal calibration tones at boot. Install the `usb`
extra and confirm the [port, location and serial hash](field.md) first.

```sh
esp-sideband nr-capture "$PRIVATE/new.bin" --port "$PORT" --location "$LOCATION" \
  --serial-sha256 "$SERIAL_HASH" --lo-mhz 2140 --antenna 1 --frames 170
esp-sideband nr-replay "$PRIVATE/new.bin" --observatory "$OBS" --scs-khz 15 --ppm "$PPM" --broadcast
```

Use a private directory outside Git. The example LO is not a promise of coverage;
use the local channel, its spacing and measured clock correction. Antenna 1 is
U.FL, 0 onboard. The command checks firmware, temperature, receive-only audit
and burst completion. Only complete CRC-checked recordings are linked into place
with owner-only permissions, without replacing existing files. Use a filesystem
supporting hard links. A replay of a hardware recording is still labeled REPLAY.

## Optional 30 kHz n38 search

The pinned `nr_sync` uses the n41 step at 30 kHz. This skips two out of
three global raster positions, including valid n38 synchronization blocks.
Use this opt-in build for **n38 at 30 kHz** only. Keep the stock build for
15 kHz and n41. The mode selects a search grid, not proof of an operating band.

From a Sideband checkout or unpacked source distribution, using the trusted
`OBS` checkout above, Python 3.12+ and a C compiler:

```sh
mkdir -p build
N38_SHA=$(python3 tools/build_n38.py "$OBS" build/n38) || exit 1
esp-sideband nr-replay "$PRIVATE/new.bin" --observatory "$OBS" --scs-khz 30 \
  --ppm auto --n38-sync build/n38/nr_sync_n38 --sha256 "$N38_SHA" --broadcast
```

The offline helper checks the pinned `nr_sync.c` by SHA-256 and creates a new
build directory. Save the digest separately; it identifies the executable,
not its trustworthiness. The helper and external decoder are GPL-3.0-only
(Keven Crick's Observatory; `tools/COPYING.lte`). No upstream files change.
The broadcast stage still requires the original Python and polar decoder.

[TS 38.104 §5.4.3](https://www.etsi.org/deliver/etsi_ts/138100_138199/138104/18.05.00_60/ts_138104v180500p.pdf)
assigns GSCN 6437–6538 (step 1) to this case. The summary adds `sync_raster`
(`n38`) and `raster_points`. The latter counts search frequencies, not cells.
At 2590 MHz there are 26 within ±5.08 MHz instead of nine. Only 21 fit a
full 240-subcarrier block at nominal clock; the broadcast stage checks this
separately with the clock correction. No sync in a recording cannot exclude
a deployment: bandwidth, dwell, timing and signal quality matter.

A shifted primary sequence can match on only the overlapping carriers at
another frequency. For unresolved primary-only candidates with at least three
looks, this build rejects outer-quarter coherent powers differing by more than
8:1. This heuristic may miss strongly frequency-selective primary-only signals;
it never suppresses a resolved secondary sync. The optional `test_n38.py`
compiler test (`SIDEBAND_OBSERVATORY="$OBS"`) uses two seeded sync-only signals,
wrong-sequence controls and a primary-only example. It does not test NR data.

### Planning an n1 replay

At 15 kHz the stock search covers ±6.04 MHz. A recording at 2140 MHz covers
30 of the 141 n1 raster positions (GSCN 5279–5419, channels above 3 MHz).
Adding separate recordings at 2118, 2130, 2152 and 2164 MHz covers the rest
geometrically. This is a nominal frequency plan, not an operator map, a
simultaneous scan or evidence of reception. Recalibrate each capture.
