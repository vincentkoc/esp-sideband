# Aircraft and ship message counts

Run from the repository root with Python 3.12+. `esp_sideband.airsea` reads decoder
text on stdin. The external receiver handles tuning and demodulation. By default
all processing stays local. The optional `--push` flag sends aggregate counts
to an ESP-Sideband console over HTTP.

## Try it without a tuner

These are synthetic records, not observations:

```sh
printf '%s\n' '*8d000000085c15851050cbb850ba;' | python3 -m esp_sideband.airsea adsb
printf '%s\n' '!AIVDM,1,1,,A,1000000000000000000000000000,0*27' | python3 -m esp_sideband.airsea ais
```

The second command prints `{"accepted": 1, "mode": "ais", "rejected": 0, "types": {"1": 1}}`.
One JSON summary appears at EOF or after `--limit N` input lines, including
rejected lines. The limit is not a timeout. Exit status is 0 for at least one
accepted record, 1 for none. Counts are **messages**. Repeats count again.
Output excludes payloads, addresses, positions,
callsigns and timestamps. Keep decoder diagnostics separate from the pipe;
ESP-Sideband cannot control the decoder's logs or network settings.

## Send counts to the console

Run `esp-sideband serve --port 8765` in one terminal and press **5** in the
browser. In a second terminal, try the synthetic ADS-B record.

```sh
printf '%s\n' '*8d000000085c15851050cbb850ba;' | esp-sideband airsea adsb --push http://127.0.0.1:8765
```

The first accepted record updates the console immediately. During a continuous
feed, each subsequent batch goes out on the next accepted record after one
second. EOF or the input limit flushes the last batch. The terminal summary
still covers the full input. Radar dots represent message types. Their layout
has no geographic meaning.

## Switch one RTL-SDR between modes

For an existing local decoder setup, check the installed build's options
before starting. Use stdout only, with network feeds and recording disabled.
These are setup examples, not hardware-tested commands.

1. Connect a 1090 MHz antenna and use a dump1090 build with raw AVR stdout:

   ```sh
   dump1090 --raw | python3 -m esp_sideband.airsea adsb --limit 100
   ```

   A readsb AVR text stream works too. Binary Beast, SBS and JSON are not AVR.
2. Stop the first decoder and confirm it has released the tuner. Closing the
   pipe at the line limit does not guarantee the decoder has exited. Change to
   a marine VHF antenna and remove any 1090 MHz-only filter. Use AIS 1 and 2
   (161.975 and 162.025 MHz) with a decoder configured for NMEA stdout. For
   rtl_ais builds where `-L` means **stdout only, no UDP**:

   ```sh
   rtl_ais -L | python3 -m esp_sideband.airsea ais --limit 100
   ```

   If the build does not offer that mode, use an existing NMEA text fixture
   instead: `python3 -m esp_sideband.airsea ais < sample.nmea`.
3. Stop that decoder before switching back. One tuner cannot cover both bands
   simultaneously.

## What counts

- `adsb`: `*` followed by 28 hex digits and `;`, or `@` followed by 12 hex
  timestamp digits, the 28-digit frame and `;`. Only 112-bit DF17 frames with
  valid Mode S CRC count. Keys are ADS-B type codes.
- `ais`: one `!AIVDM,1,1,...` sentence, empty or single-digit sequence field,
  channel A or B, valid NMEA XOR checksum, six-bit armoring, zero padding and
  matching bit length. Keys are AIS message numbers. Supported fixed lengths:
  1–4, 9, 11, 18, 22 and 24B (168 bits), 10 (72), 19 (312), 23 and 24A (160),
  27 (96). The NMEA checksum is not an RF integrity check. This does not
  validate individual navigation fields or assemble multipart reports.
- LF, CRLF or a final complete record at EOF; up to 80 bytes before the line
  ending. Malformed, blank, oversized and unsupported records each count as one
  rejection. A rejection need not indicate poor reception.
