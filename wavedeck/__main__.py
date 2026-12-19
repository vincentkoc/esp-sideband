"""WaveDeck command line. Offline operations never select a device."""

import argparse
import json
from pathlib import Path

from . import cap20, sdr


def write_new(path, payload):
    with path.open("xb") as stream:
        stream.write(payload)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="wavedeck")
    commands = parser.add_subparsers(dest="action", required=True)
    tone = commands.add_parser("tone", help="write a synthetic two-tone CAP20 burst")
    tone.add_argument("output", type=Path)
    replay = commands.add_parser("spectrum", help="plot an offline CAP20 burst")
    replay.add_argument("input", type=Path)
    replay.add_argument("--framed", action="store_true", help="expect DATA header and CRC32")
    replay.add_argument("--rate", type=float, required=True, metavar="HZ")
    replay.add_argument("--fft", type=int, default=256)
    replay.add_argument("--output", type=Path, required=True, metavar="PNG")
    args = parser.parse_args(argv)
    try:
        if args.action == "tone":
            write_new(args.output, cap20.encode(cap20.demo_tone()))
            result = {"samples": 4096, "format": "CAP20"}
        elif args.action == "spectrum":
            result = sdr.render(cap20.read_burst(args.input, args.framed), args.rate, args.fft, args.output)
        print(json.dumps(result))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"wavedeck: {exc}\n")


if __name__ == "__main__":
    main()
