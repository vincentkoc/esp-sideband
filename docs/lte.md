# Offline LTE TDD replay

`lte-replay` identifies networks from public SystemInformationBlockType1 (SIB1)
broadcasts in a local C6 FSB1 recording. It does not open a device or tune a radio.
This is LTE, not a 5G NR detection. For 5G use [nr-replay](nr.md).

## Requirements

- Install the optional parser and operator directory with `pip install '.[lte]'`.
- Supply a trusted **TDD-capable** external `tower_sib1` executable and its
  independently recorded SHA-256 digest. The private lab build is not bundled;
  stock Observatory at the [NR revision](nr.md) is FDD-only and is not a substitute.
  A matching digest checks file identity, not whether a program is trustworthy.
- Use 20–400 CRC-valid snapshots from one LO (16 MS/s, 16,380 packed samples
  each). Automatic calibration needs distinct snapshots spanning 2–20 s with
  increasing board timestamps and a consistent OFDM clock. Use `--ppm NUMBER`
  for a known correction. Do not carry a correction across cold starts.

```sh
# Set DECODER and EXPECTED_SHA256 from your trusted build record.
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
