"""Zero-bloat frameless desktop window launcher for ESP-Sideband (Chrome/Brave --app mode)."""

import argparse
import json
import shutil
import subprocess
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

from . import console

BROWSER_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "brave-browser",
)


def find_app_browser():
    for cand in BROWSER_CANDIDATES:
        if cand.startswith("/") and Path(cand).is_file():
            return cand
        found = shutil.which(cand)
        if found:
            return found
    return None


def build_browser_command(url, pocket=False, browser=None):
    exe = browser or find_app_browser()
    if not exe:
        return None
    w, h = (480, 270) if pocket else (1180, 680)
    return [exe, f"--app={url}", f"--window-size={w},{h}"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--band", choices=("all", "24g", "subg", "csi", "lora", "airsea"), default="all")
    ap.add_argument("--theme", choices=("oled", "amber", "flipper", "dmg", "paper"), default="oled")
    ap.add_argument("--pocket", action="store_true", help="open compact 480x270 pocket-ratio window")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--energy-json", type=Path)
    ap.add_argument("--energy-active-json", type=Path)
    ap.add_argument("--subg-json", type=Path)
    ap.add_argument("--subg-local", action="store_true")
    ap.add_argument("--subg-cmd")
    ap.add_argument("--sweep-cmd")
    ap.add_argument("--no-open", action="store_true", help="print URL without launching browser")
    args = ap.parse_args(argv)
    energy_base = json.loads(args.energy_json.read_text()) if args.energy_json else None
    energy_act = json.loads(args.energy_active_json.read_text()) if args.energy_active_json else None
    subg_scan = json.loads(args.subg_json.read_text()) if args.subg_json else None
    actions = {}
    if args.subg_local:
        from . import weather

        actions["scan-subg"] = lambda: weather.scan_band(432.80, 434.80, 0.05, 30)
    elif args.subg_cmd:
        actions["scan-subg"] = lambda: console._cmd_json_probe(args.subg_cmd, timeout=30)
    if args.sweep_cmd:
        actions["sweep-24g"] = lambda: console._cmd_json_probe(args.sweep_cmd, timeout=90)
    state = console.ConsoleState(
        energy_base=energy_base,
        energy_active=energy_act,
        subg_scan=subg_scan,
        source_label="demo" if args.demo else "app",
        actions=actions,
    )
    stop = threading.Event()
    if args.demo:
        threading.Thread(target=console.generate_demo_stream, args=(state, stop, 0.05), daemon=True).start()
    srv = console.start_server(state, "127.0.0.1", 0)
    port = srv.server_address[1]
    qs = urlencode({"band": args.band, "theme": args.theme})
    url = f"http://127.0.0.1:{port}/?{qs}"
    print(f"ESP-Sideband app: {url} (Ctrl-C to stop)", flush=True)
    srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_thread.start()
    try:
        if not args.no_open:
            cmd = build_browser_command(url, pocket=args.pocket)
            if cmd:
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                # A running browser can accept the window and let the launcher exit at once.
                threading.Thread(target=proc.wait, daemon=True).start()
            else:
                webbrowser.open(url)
        srv_thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    main()
