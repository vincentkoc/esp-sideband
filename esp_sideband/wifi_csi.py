"""Passive 802.11g/n 20 MHz LTF CSI extraction from ESP-SDR 40 MS/s CAP20 bursts."""

import argparse
import json
from pathlib import Path

import numpy as np

from . import cap20

# IEEE 802.11a/g/n Long Training Sequence L[-26..+26] (52 active BPSK subcarriers, DC=0).
# fmt: off
_LTF_53 = np.array([
    1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1,
    0,
    1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1,
], dtype=np.float64)

# fmt: on
LTF_FFT = np.zeros(64, dtype=np.complex128)
LTF_FFT[1:27] = _LTF_53[27:53]
LTF_FFT[38:64] = _LTF_53[0:26]
ACTIVE_BINS = np.r_[np.arange(38, 64), np.arange(1, 27)]  # ordered -26..-1, +1..+26
NULL_BINS = np.r_[0, np.arange(27, 38)]
LTF_TIME = np.fft.ifft(LTF_FFT)
LTF_TIME /= np.linalg.norm(LTF_TIME)


def decimate_40_to_20(samples):
    """Decimate 40 MS/s complex IQ to 20 MS/s with a light anti-alias FIR."""
    x = np.asarray(samples, dtype=np.complex128)
    x = x - np.mean(x)
    # 5-tap symmetric lowpass (~0.25 normalized cutoff) before 2:1 decimation.
    h = np.array([-0.0625, 0.25, 0.625, 0.25, -0.0625], dtype=np.float64)
    y = np.convolve(x, h, mode='same')
    return y[::2]


def synthesize_ltf_burst(channel_taps, cfo_hz=0.0, snr_db=20.0, offset_20m=300, length_40m=16380, seed=0):
    """Generate a synthetic 40 MS/s 802.11g/n preamble burst (STF + LTF + payload) for testing."""
    rng = np.random.default_rng(seed)
    n20 = length_40m // 2
    # Simple 16-sample repeating STF (10 periods = 160 samples) + GI2 (32) + T1 (64) + T2 (64).
    stf_freq = np.zeros(64, dtype=np.complex128)
    for k in (-24, -20, -16, -12, -8, -4, 4, 8, 12, 16, 20, 24):
        stf_freq[k % 64] = (1 + 1j) if (k // 4) % 2 else (-1 - 1j)
    stf_sym = np.fft.ifft(stf_freq)
    stf_sym /= np.linalg.norm(stf_sym) / np.sqrt(1.0)
    stf = np.tile(stf_sym[:16], 10)
    ltf = np.concatenate([LTF_TIME[32:], LTF_TIME, LTF_TIME])
    data = (rng.choice([-1, 1], 400) + 1j * rng.choice([-1, 1], 400)) * (np.std(LTF_TIME) / np.sqrt(2))
    pkt = np.concatenate([stf, ltf, data])
    pkt_ch = np.convolve(pkt, np.asarray(channel_taps, dtype=np.complex128), mode='full')
    sig20 = np.zeros(n20, dtype=np.complex128)
    end = min(n20, offset_20m + len(pkt_ch))
    sig20[offset_20m:end] = pkt_ch[: end - offset_20m]
    # Upsample 2x to 40 MS/s via FFT zero-padding.
    spec = np.fft.fft(sig20)
    spec40 = np.zeros(n20 * 2, dtype=np.complex128)
    half = n20 // 2
    spec40[:half] = spec[:half]
    spec40[-half:] = spec[-half:]
    sig40 = np.fft.ifft(spec40) * 2.0
    t = np.arange(len(sig40)) / 40_000_000.0
    sig40 = sig40 * np.exp(1j * 2 * np.pi * cfo_hz * t)
    # Scale peak into 10-bit CAP20 headroom (~280) and add AWGN.
    pkt_power = np.mean(np.abs(sig40[offset_20m * 2 : min(len(sig40), (offset_20m + len(pkt)) * 2)]) ** 2)
    scale = 180.0 / max(np.sqrt(pkt_power), 1e-9)
    sig40 *= scale
    noise_power = (180.0**2) / (10 ** (snr_db / 10.0))
    noise = rng.normal(0, np.sqrt(noise_power / 2), len(sig40)) + 1j * rng.normal(
        0, np.sqrt(noise_power / 2), len(sig40)
    )
    return cap20.encode(
        np.clip(np.round((sig40 + noise).real), -511, 511)
        + 1j * np.clip(np.round((sig40 + noise).imag), -511, 511)
    )


def extract_ltf_csi(raw_or_samples, sample_rate=40_000_000, min_snr_db=6.0, min_cir_peak=8.0):
    """Detect an 802.11g/n 20 MHz LTF in a CAP20 burst and extract 52-subcarrier CSI."""
    if isinstance(raw_or_samples, (bytes, bytearray, memoryview)):
        iq = np.asarray(cap20.decode(raw_or_samples), dtype=np.complex128)
    else:
        iq = np.asarray(raw_or_samples, dtype=np.complex128)
    if sample_rate == 40_000_000:
        x = decimate_40_to_20(iq)
    elif sample_rate == 20_000_000:
        x = iq - np.mean(iq)
    else:
        raise ValueError('expected 40 MS/s or 20 MS/s input')
    n = len(x)
    if n < 256:
        return None
    # 64-sample delay-and-correlate (invariant to multipath and CFO).
    prod = np.conj(x[:-64]) * x[64:]
    p0 = np.abs(x[:-64]) ** 2
    p1 = np.abs(x[64:]) ** 2
    cs_prod = np.concatenate([[0j], np.cumsum(prod)])
    cs_p0 = np.concatenate([[0.0], np.cumsum(p0)])
    cs_p1 = np.concatenate([[0.0], np.cumsum(p1)])
    num = cs_prod[64:] - cs_prod[:-64]
    den = 0.5 * ((cs_p0[64:] - cs_p0[:-64]) + (cs_p1[64:] - cs_p1[:-64]))
    floor = float(np.median(den)) if len(den) else 0.0
    metric = np.where(den > max(1e-6, floor * 2.0), np.abs(num) / np.maximum(den, 1e-12), 0.0)
    # Require a plateau (LTF has 32-sample GI2 + 64 + 64 => metric high across ~33 samples).
    win = np.ones(24, dtype=np.float64) / 24.0
    plateau = np.convolve(metric, win, mode='valid')
    if len(plateau) == 0:
        return None
    best_p = int(np.argmax(plateau))
    if plateau[best_p] < 0.72:
        return None

    # Candidate LTF T1 starts near the end of the GI2 plateau (best_p + 12..best_p + 40).
    c_idx = min(len(num) - 1, best_p + 16)
    cfo_hz = float(np.angle(num[c_idx]) * 20_000_000.0 / (2.0 * np.pi * 64.0))

    best = None
    search_lo = max(0, best_p)
    search_hi = min(n - 128, best_p + 44)
    if search_hi <= search_lo:
        return None
    t_rel = np.arange(128, dtype=np.float64) / 20_000_000.0
    rot = np.exp(-1j * 2.0 * np.pi * cfo_hz * t_rel)
    ltf_ref = LTF_FFT[ACTIVE_BINS]

    for start in range(search_lo, search_hi + 1):
        seg = x[start : start + 128] * rot
        y1 = np.fft.fft(seg[:64])
        y2 = np.fft.fft(seg[64:128])
        y_avg = 0.5 * (y1 + y2)
        active_pow = float(np.mean(np.abs(y_avg[ACTIVE_BINS]) ** 2))
        null_pow = float(np.mean(np.abs(y_avg[NULL_BINS]) ** 2))
        if active_pow <= 0 or (active_pow / max(null_pow, 1e-12)) < 4.0:
            continue
        h1 = y1[ACTIVE_BINS] / ltf_ref
        h2 = y2[ACTIVE_BINS] / ltf_ref
        h_avg = 0.5 * (h1 + h2)
        sig_p = float(np.mean(np.abs(h_avg) ** 2))
        err_p = float(np.mean(np.abs(h1 - h2) ** 2) * 0.5)
        snr_db = float(10.0 * np.log10(max(sig_p, 1e-12) / max(err_p, 1e-12)))
        if snr_db < min_snr_db:
            continue
        # Verify the channel impulse response (CIR) is compact & causal (proves LTF match).
        h_full = np.zeros(64, dtype=np.complex128)
        h_full[ACTIVE_BINS] = h_avg
        cir = np.abs(np.fft.ifft(h_full)) ** 2
        cir_peak = float(np.max(cir) / max(np.mean(cir), 1e-12))
        peak_tap = int(np.argmax(cir))
        # Prefer alignment where main tap lands at tap 0..3 (true symbol boundary).
        score = cir_peak + 0.25 * snr_db - (0.0 if peak_tap in (0, 1, 2) else 5.0)
        if cir_peak >= min_cir_peak and peak_tap <= 8 and (best is None or score > best[0]):
            amps = np.abs(h_avg)
            norm = float(np.linalg.norm(amps))
            if norm > 0:
                best = (
                    score,
                    {
                        'sample_20m': start,
                        'plateau': round(float(plateau[best_p]), 4),
                        'cfo_hz': round(cfo_hz, 1),
                        'snr_db': round(snr_db, 2),
                        'active_to_null_db': round(
                            float(10.0 * np.log10(active_pow / max(null_pow, 1e-12))), 2
                        ),
                        'cir_peak_ratio': round(cir_peak, 2),
                        'peak_tap': peak_tap,
                        'subcarriers': 52,
                        'amplitudes': [round(float(v), 5) for v in (amps / norm)],
                    },
                )
    return best[1] if best is not None else None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('files', nargs='+', type=Path, help='raw 40 MS/s CAP20 files')
    ap.add_argument('--rate', type=int, default=40_000_000, choices=(20_000_000, 40_000_000))
    args = ap.parse_args()
    hits = []
    for path in args.files:
        res = extract_ltf_csi(path.read_bytes(), sample_rate=args.rate)
        if res is not None:
            hits.append({'file': path.name, **res})
    print(json.dumps({'files': len(args.files), 'detections': len(hits), 'hits': hits}))


if __name__ == '__main__':
    main()
