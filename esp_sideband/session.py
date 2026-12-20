"""Portable receive-only reports and operator marks. Raw captures stay local."""

import json
import math
import re
from pathlib import Path

SCHEMA = "esp-sideband.bundle.v1"
MAC_RE = re.compile(r"(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}")
ENERGY_ROW = {"channel", "mhz", "windows", "clipped", "clipped_pct", "p10_dbfs", "p95_dbfs", "elevated_pct"}
SUBG_ROW = {"mhz", "samples", "min", "median", "p95", "max"}


def _numbers(row, allowed, required=()):
    if (
        not isinstance(row, dict)
        or not set(required) <= row.keys() <= allowed
        or any(type(v) is not int and (type(v) is not float or not math.isfinite(v)) for v in row.values())
    ):
        raise ValueError("invalid or unexpected measurement fields")


def validate_scan(report, *, subg=False):
    """Accept only fields produced by sweep and scan_band, including optional gain probes."""
    if not isinstance(report, dict):
        raise ValueError("expected a scan report")
    fields = report.copy()
    rows = fields.pop("channels", None)
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected nonempty channels")
    if subg:
        peaks = fields.pop("top_peaks", [])
        if not isinstance(peaks, list):
            raise ValueError("expected a list of peaks")
        for row in rows + peaks:
            _numbers(row, SUBG_ROW, {"mhz", "max"})
        _numbers(fields, {"start_mhz", "stop_mhz", "step_mhz", "dwell_ms", "band_median_dbm"})
    else:
        probes = fields.pop("probe_history", [])
        if not isinstance(probes, list) or type(fields.pop("auto_gain", False)) is not bool:
            raise ValueError("invalid gain settings")
        for probe in probes:
            _numbers(probe, {"gain_index", "clipped"})
        for row in rows:
            if not isinstance(row, dict) or row.get("wifi", "") not in (
                "",
                "WiFi 1",
                "WiFi 6",
                "WiFi 11",
                "gap",
                "edge",
            ):
                raise ValueError("expected Wi-Fi overlap category")
            _numbers(
                {k: v for k, v in row.items() if k != "wifi"}, ENERGY_ROW, {"channel", "mhz", "elevated_pct"}
            )
        _numbers(fields, {"margin_db", "window_us", "gain_index", "rounds", "sample_rate"})


def validate_label(label):
    if (
        not isinstance(label, str)
        or not 1 <= len(label) <= 32
        or not label.isprintable()
        or MAC_RE.search(label)
    ):
        raise ValueError("use a short, printable mark without a MAC address")


def _validate_airsea(report):
    if not isinstance(report, dict):
        raise ValueError("expected air/sea counters")
    fields = report.copy()
    targets = fields.pop("targets", [])
    counters = {"aircraft", "vessels", "frames"}
    if (
        fields.keys() != counters
        or any(type(n) is not int or n < 0 for n in fields.values())
        or fields["frames"] != fields["aircraft"] + fields["vessels"]
        or not isinstance(targets, list)
    ):
        raise ValueError("invalid air/sea counters")
    for item in targets:
        if not isinstance(item, dict):
            raise ValueError("expected message type")
        fields = item.copy()
        kind = fields.pop("kind", None)
        label = fields.pop("label", None)
        detail = fields.pop("detail", None)
        if (
            kind not in ("air", "sea")
            or not isinstance(label, str)
            or not re.fullmatch(r"TC[0-9]{1,2}" if kind == "air" else r"AIS-[0-9]{1,2}", label)
            or not isinstance(detail, str)
            or not re.fullmatch(r"[0-9]+ frames", detail)
        ):
            raise ValueError("expected aggregate message type and count")
        _numbers(fields, {"bearing_deg", "range_norm"})


def build_bundle(energy_base=None, energy_active=None, subg_scan=None, airsea=None, marks=None):
    for report in (energy_base, energy_active):
        if report is not None:
            validate_scan(report)
    if subg_scan is not None:
        validate_scan(subg_scan, subg=True)
    if airsea is not None:
        _validate_airsea(airsea)
    if marks is not None and not isinstance(marks, list):
        raise ValueError("expected a list of marks")
    for mark in marks or []:
        if not isinstance(mark, dict):
            raise ValueError("invalid mark")
        fields = mark.copy()
        validate_label(fields.pop("label", None))
        _numbers(fields, {"ms", "wall_s"}, {"ms"})
    return {
        "schema": SCHEMA,
        "rx_only": True,
        "energy_base": energy_base,
        "energy_active": energy_active,
        "subg_scan": subg_scan,
        "airsea": airsea,
        "marks": list(marks or []),
    }


def save_bundle(path, **kwargs):
    out = Path(path)
    bundle = build_bundle(**kwargs)
    with out.open("xb") as f:
        f.write(json.dumps(bundle, indent=2, allow_nan=False).encode("utf-8"))
    return out


def load_bundle(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.pop("schema", None) != SCHEMA
        or data.pop("rx_only", None) is not True
        or data.keys() - {"energy_base", "energy_active", "subg_scan", "airsea", "marks"}
    ):
        raise ValueError("unsupported esp-sideband bundle schema")
    return build_bundle(**data)
