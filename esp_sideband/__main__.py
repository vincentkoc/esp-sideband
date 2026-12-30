"""ESP-Sideband unified command line. Offline operations never select a device."""

import argparse
import importlib
import json
import sys
from pathlib import Path

from . import adsb, cap20, device, lte, nr, sdr

MODULE_COMMANDS = {
    "serve": "esp_sideband.console",
    "probe": "esp_sideband.probe",
    "app": "esp_sideband.app",
    "tui": "esp_sideband.tui",
    "sweep": "esp_sideband.sweep",
    "energy": "esp_sideband.energy",
    "weather": "esp_sideband.weather",
    "subg": "esp_sideband.subg",
    "motion": "esp_sideband.motion",
    "csi-live": "esp_sideband.csi_live",
    "nr-capture": "esp_sideband.nr_capture",
    "wifi-csi": "esp_sideband.wifi_csi",
    "airsea": "esp_sideband.airsea",
}


def write_new(path, payload):
    with path.open("xb") as stream:
        stream.write(payload)


def main(argv=None):
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] in MODULE_COMMANDS:
        mod = importlib.import_module(MODULE_COMMANDS[raw_args[0]])
        old_argv = sys.argv
        sys.argv = [f"esp-sideband {raw_args[0]}", *raw_args[1:]]
        try:
            return mod.main()
        finally:
            sys.argv = old_argv

    parser = argparse.ArgumentParser(
        prog="esp-sideband",
        epilog="Live/field commands: " + ", ".join(MODULE_COMMANDS),
    )
    commands = parser.add_subparsers(dest="action", required=True)
    tone = commands.add_parser("tone", help="write a synthetic two-tone CAP20 burst")
    tone.add_argument("output", type=Path)
    replay = commands.add_parser("spectrum", help="plot an offline CAP20 burst")
    replay.add_argument("input", type=Path)
    replay.add_argument("--framed", action="store_true", help="expect DATA header and CRC32")
    replay.add_argument("--rate", type=float, required=True, metavar="HZ")
    replay.add_argument("--fft", type=int, default=256)
    replay.add_argument("--output", type=Path, required=True, metavar="PNG")
    vector = commands.add_parser("adsb-frame", help="verify an offline Mode S DF17 hex vector")
    vector.add_argument("hex")
    fixture = commands.add_parser("adsb-demo", help="write synthetic 2 MS/s CAP20 Mode S IQ")
    fixture.add_argument("output", type=Path)
    iq = commands.add_parser("adsb-iq", help="decode sample-aligned 2 MS/s offline IQ")
    iq.add_argument("input", type=Path)
    iq.add_argument("--format", choices=("cap20", "cu8"), default="cap20")
    replay_lte = commands.add_parser("lte-replay", help="identify public LTE networks in offline FSB1")
    replay_lte.add_argument("input", type=Path)
    replay_lte.add_argument("--decoder", required=True, type=Path, help="trusted tower_sib1 executable")
    replay_lte.add_argument(
        "--mode", choices=("tdd", "fdd"), default="tdd", help="duplex mode (default: tdd)"
    )
    replay_lte.add_argument("--sha256", required=True, help="expected digest of the trusted executable")
    replay_lte.add_argument(
        "--ppm", type=lambda text: text if text == "auto" else float(text), default="auto", metavar="PPM|auto"
    )
    replay_nr = commands.add_parser(
        "nr-replay", help="count 5G NR sync and broadcast results in offline FSB1"
    )
    replay_nr.add_argument("input", type=Path)
    replay_nr.add_argument(
        "--observatory", required=True, type=Path, help="trusted external Observatory checkout"
    )
    replay_nr.add_argument(
        "--scs-khz", type=int, choices=(15, 30), default=15, help="subcarrier spacing (default 15)"
    )
    replay_nr.add_argument(
        "--ppm",
        type=lambda text: text if text == "auto" else float(text),
        default=0.0,
        metavar="PPM|auto",
        help="receiver clock correction or auto from recorded OFDM timing (default 0)",
    )
    replay_nr.add_argument("--n38-sync", type=Path, help="use the n38 30 kHz sync build (docs/nr.md)")
    replay_nr.add_argument("--sha256", help="trusted SHA-256 for --n38-sync")
    replay_nr.add_argument(
        "--row12-dir", type=Path, help="use the external SIB1 row 12 build with --broadcast (docs/nr.md)"
    )
    replay_nr.add_argument(
        "--networks",
        action="store_true",
        help="include public PLMNs and bands (requires --broadcast and the nr extra)",
    )
    replay_nr.add_argument("--broadcast", action="store_true", help="also try public MIB and SIB1 decoding")
    commands.add_parser("capabilities", help="list offline modes and supported transports")
    bound = commands.add_parser("device", help="use exactly one explicitly bound macOS port")
    bound.add_argument("operation", choices=("select", "caps", "lora-rx"))
    bound.add_argument("--binding", required=True, type=Path)
    bound.add_argument("--port", required=True)
    args = parser.parse_args(raw_args)
    try:
        if args.action == "tone":
            write_new(args.output, cap20.encode(cap20.demo_tone()))
            result = {"samples": 4096, "format": "CAP20"}
        elif args.action == "spectrum":
            result = sdr.render(cap20.read_burst(args.input, args.framed), args.rate, args.fft, args.output)
        elif args.action == "adsb-frame":
            result = adsb.inspect_frame(bytes.fromhex(args.hex))
        elif args.action == "adsb-demo":
            samples = adsb.lab_iq()
            write_new(args.output, cap20.encode(samples))
            result = {"samples": len(samples), "rate_hz": 2000000, "format": "CAP20"}
        elif args.action == "adsb-iq":
            reader = adsb.read_cu8 if args.format == "cu8" else cap20.read_burst
            result = {"frames": adsb.decode_iq(reader(args.input))}
        elif args.action == "lte-replay":
            result = lte.replay(args.input, args.decoder, args.sha256, args.ppm, mode=args.mode)
        elif args.action == "nr-replay":
            result = nr.replay(
                args.input,
                args.observatory,
                args.scs_khz,
                args.ppm,
                args.broadcast,
                row12_dir=args.row12_dir,
                networks=args.networks,
                n38_sync=args.n38_sync,
                sha256=args.sha256,
            )
        elif args.action == "capabilities":
            result = {
                "offline": ["cap20-spectrum", "waterfall", "df17-crc", "df17-iq", "nr-replay", "lte-replay"],
                "field_modules": list(MODULE_COMMANDS.keys()),
                "board": "xiao-nrf52840-sense",
                "native": ["usb-control"],
                "external_profile": "sx1262-lab-rx",
                "hardware_checked": False,
            }
        elif args.action == "device":
            binding = device.Binding.load(args.binding, args.port)
            result = device.device_command(binding, args.operation)
        print(json.dumps(result))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"esp-sideband: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
