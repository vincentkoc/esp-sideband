"""Privacy-scrubbed multi-band session bundles (save/load 2.4G, 433M, air/sea, and marks)."""
import json
from pathlib import Path
import re

SCHEMA = "esp-sideband.bundle.v1"
MAC_RE = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")


def build_bundle(energy_base=None, energy_active=None, subg_scan=None, airsea=None, marks=None):
    bundle = {
        "schema": SCHEMA,
        "rx_only": True,
        "energy_base": energy_base,
        "energy_active": energy_active,
        "subg_scan": subg_scan,
        "airsea": airsea,
        "marks": list(marks or []),
    }
    text = json.dumps(bundle, allow_nan=False)
    if MAC_RE.search(text):
        raise ValueError("refusing to serialize bundle containing a MAC address")
    return bundle


def save_bundle(path, **kwargs):
    out = Path(path)
    if out.exists():
        raise FileExistsError(f"bundle already exists: {out}")
    bundle = build_bundle(**kwargs)
    with out.open("xb") as f:
        f.write(json.dumps(bundle, indent=2, allow_nan=False).encode("utf-8"))
    return out


def load_bundle(path):
    raw = Path(path).read_text(encoding="utf-8")
    if MAC_RE.search(raw):
        raise ValueError("bundle contains unexpected MAC address")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError("unsupported esp-sideband bundle schema")
    return data
