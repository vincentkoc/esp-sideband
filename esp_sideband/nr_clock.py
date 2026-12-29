"""Estimate common sample/board clock drift from normal-CP OFDM snapshots."""

import numpy as np

_GRID = np.arange(-250, 251) / 10  # ppm; boundary maxima are not usable estimates
_HARMONICS = np.arange(1, 11)


def _peak(iq, seconds, scs):
    # Normal CP: 7 or 14 symbols per half millisecond. The repeated tail
    # is one useful symbol behind; project its correlation onto the first
    # ten harmonics of the mean symbol rate (below the first CP null).
    rate = 14_000 * (scs // 15)
    lag = round(16_000 / scs)
    product = iq[:, lag:] * iq[:, :-lag].conj()
    samples = np.arange(product.shape[1])[:, None]
    basis = np.exp(-2j * np.pi * rate / 16e6 * samples * _HARMONICS)
    # Pool both sidebands as powers so a changing carrier phase doesn't
    # systematically shift the timing estimate in one direction.
    features = np.stack([product @ basis, product.conj() @ basis], axis=-1) / len(samples)
    phase = np.exp(-2j * np.pi * rate * seconds / (1 + _GRID[:, None] * 1e-6))
    scores = np.zeros_like(_GRID)
    power = np.zeros_like(_GRID)
    for harmonic, coeff in zip(_HARMONICS, features.transpose(1, 0, 2)):
        coherent = np.mean(abs((phase**harmonic @ coeff) / len(iq)) ** 2, axis=1)
        power += coherent
        scores += coherent / max(np.mean(abs(coeff) ** 2), 1e-15)
    scores /= len(_HARMONICS)
    best = scores.argmax()
    # Require coherent energy as well as phase consistency; otherwise even
    # tiny deterministic artifacts can look perfectly aligned.
    if scores[best] < 0.25 or power[best] / len(_HARMONICS) < 0.006**2:
        return None
    ppm = _GRID[best]
    # Exclude the main lobe (one cycle at the middle harmonic over the dwell).
    separate = abs(_GRID - ppm) * 1e-6 * seconds[-1] * rate * 6 >= 1
    if abs(ppm) == _GRID[-1] or scores[separate].max() >= 0.65 * scores[best]:
        raise ValueError('ambiguous or out-of-range clock; supply a measured --ppm')
    return float(ppm)


def estimate_ppm(snapshots):
    """Return a correction only for a well-supported, unambiguous clock."""
    ticks, packed = zip(*snapshots)
    seconds = np.array([t - ticks[0] for t in ticks]) / 160e6
    if not 2 <= seconds[-1] <= 20 or np.any(np.diff(seconds) <= 0):
        raise ValueError('automatic ppm requires increasing board timestamps spanning 2–20 s')
    # Replaying identical noise at a fixed slot cadence can masquerade as
    # perfect coherence. Real independent snapshots also contain receiver noise.
    if len(set(packed)) != len(ticks):
        raise ValueError('duplicate snapshots cannot establish an independent clock')
    raw = np.frombuffer(b''.join(packed), dtype=np.int8).reshape(len(ticks), -1)
    # Both nibbles are signed; conjugating all samples is immaterial here.
    iq = ((raw << 4) >> 4).astype(np.complex64)
    iq.imag = raw >> 4
    iq -= iq.mean(axis=1, keepdims=True)
    iq /= np.maximum(np.sqrt(np.mean(abs(iq) ** 2, axis=1, keepdims=True)), 1e-6)
    # A 15 kHz LTE reference can calibrate a 30 kHz NR search and vice versa.
    peaks = [p for scs in (15, 30) if (p := _peak(iq, seconds, scs)) is not None]
    if not peaks or max(peaks) - min(peaks) > 0.5:
        raise ValueError('no consistent OFDM clock; supply a measured --ppm')
    return peaks[-1]  # Prefer the finer timing resolution when both agree.
