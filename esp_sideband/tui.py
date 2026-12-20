"""Compact single-screen terminal tuner for Cardputer Zero and pocket displays (32..40 cols)."""
import argparse
import json
from pathlib import Path

BLOCKS = " ▁▂▃▄▅▆▇█"


def sparkline(values, width=32, lo=None, hi=None):
    if not values:
        return "·" * width
    vals = list(values)
    if len(vals) != width:
        step = len(vals) / width
        vals = [vals[min(len(vals) - 1, int(i * step))] for i in range(width)]
    v_lo = min(vals) if lo is None else lo
    v_hi = max(vals) if hi is None else hi
    span = max(v_hi - v_lo, 1e-6)
    return "".join(BLOCKS[min(8, max(0, round((v - v_lo) / span * 8)))] for v in vals)


def render_card(band, energy=None, subg=None, csi_summary=None, width=40):
    """Render one crisp pocket-sized radio screen (fits 40x10 Cardputer Zero terminal)."""
    w = max(30, width)
    sep = "─" * w
    if band == "menu":
        return "\n".join([
            "ESP-SIDEBAND // MENU          RX-ONLY"[:w],
            sep,
            "[1] 2.4G SPECTRUM   [4] LORA 915"[:w],
            "[2] SUB-G 433 MHZ   [5] AIR · SEA"[:w],
            "[3] WI-FI CSI       [0] HARDWARE"[:w],
            sep,
        ])
    if band == "24g" and energy:
        chs = energy["channels"]
        top = max(chs, key=lambda r: r["elevated_pct"])
        line = sparkline([r["elevated_pct"] for r in chs], width=w - 2, lo=0, hi=max(30, top["elevated_pct"]))
        return "\n".join([
            f"ESP-SIDEBAND · 2.4G         RX G={energy.get('gain_index', '?')}"[:w],
            sep,
            f"2405-2480 MHz  PK CH{top['channel']} {top['elevated_pct']:.1f}%"[:w],
            f" {line} ",
            " 11..14 W1   16..19 W6   21..24 W11"[:w],
            sep,
        ])
    if band == "subg" and subg:
        chs = subg["channels"]
        top = (subg.get("top_peaks") or [chs[0]])[0]
        line = sparkline([r["max"] for r in chs], width=w - 2, lo=-104, hi=-62)
        return "\n".join([
            f"ESP-SIDEBAND · SUB-G     FLR {subg['band_median_dbm']}dBm"[:w],
            sep,
            f"{top['mhz']:.3f} MHz  PK {top['max']:.1f} dBm"[:w],
            f" {line} ",
            f" {chs[0]['mhz']:.2f} MHz" + " " * max(1, w - 21) + f"{chs[-1]['mhz']:.2f} MHz",
            sep,
        ])
    if band == "csi" and csi_summary:
        return "\n".join([
            f"ESP-SIDEBAND · CSI      EV {csi_summary['events']:02d}"[:w],
            sep,
            f"2462.000 MHz  THR {csi_summary['threshold']:.4f}"[:w],
            f"MED {csi_summary.get('score_median', 0):.4f}  MAX {csi_summary.get('score_max', 0):.4f}"[:w],
            f"RATE {csi_summary.get('events_per_hour', 0):.1f}/hr  {csi_summary['packets']} PKTS"[:w],
            sep,
        ])
    if band == "lora":
        return "\n".join([
            "ESP-SIDEBAND · LORA          RX IDLE"[:w],
            sep,
            "915.000 MHz  SF7 BW125 CR4/5"[:w],
            "SX1262 SYNC 0x1424  MARKER SIDEBAND"[:w],
            sep,
        ])
    if band == "airsea":
        return "\n".join([
            "ESP-SIDEBAND · AIR/SEA       RX FEED"[:w],
            sep,
            "1090 MHz ADS-B DF17 · 162 MHz AIS"[:w],
            "PIPE dump1090 / rtl_ais -> airsea"[:w],
            sep,
        ])
    return "\n".join([f"ESP-SIDEBAND · {band.upper()}", sep, "STANDBY · RX-ONLY", sep])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--band", choices=("menu", "24g", "subg", "csi", "lora", "airsea"), default="menu")
    ap.add_argument("--energy-json", type=Path)
    ap.add_argument("--subg-json", type=Path)
    ap.add_argument("--csi-json", type=Path)
    ap.add_argument("--width", type=int, default=40)
    args = ap.parse_args(argv)
    e = json.loads(args.energy_json.read_text()) if args.energy_json else None
    s = json.loads(args.subg_json.read_text()) if args.subg_json else None
    c = json.loads(args.csi_json.read_text()) if args.csi_json else None
    print(render_card(args.band, energy=e, subg=s, csi_summary=c, width=args.width))


if __name__ == "__main__":
    main()
