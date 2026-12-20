"""Windowed complex baseband spectrum and waterfall, in dBFS per FFT bin."""

import math


def spectra(samples, rate, size):
    import numpy as np

    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("sample rate must be positive and finite")
    if not 8 <= size <= 8192 or size & (size - 1) or size > len(samples):
        raise ValueError("FFT size must be a power of two in [8, 8192] within the burst")
    # Non-overlapping frames; omit only the incomplete final window.
    frame_count = len(samples) // size
    frames = np.asarray(samples[: frame_count * size]).reshape(frame_count, size)
    window = np.hanning(size)
    fft = np.fft.fftshift(np.fft.fft(frames * window, axis=1), axes=1)
    power = np.abs(fft / (512 * window.sum())) ** 2
    freq = np.fft.fftshift(np.fft.fftfreq(size, d=1 / rate))
    return freq, power


def render(samples, rate, size, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    freq, power = spectra(samples, rate, size)
    mean_db = 10 * np.log10(np.maximum(power.mean(axis=0), 1e-12))
    rows_db = 10 * np.log10(np.maximum(power, 1e-12))
    fig, (spectrum, waterfall) = plt.subplots(2, 1, figsize=(9, 6), layout="constrained")
    try:
        spectrum.plot(freq / 1e3, mean_db, color="#145d73")
        spectrum.set(title="Mean spectrum", ylabel="Power (dBFS/bin)", xlabel="Baseband offset (kHz)")
        half_bin = rate / (2 * size)
        extent = ((freq[0] - half_bin) / 1e3, (freq[-1] + half_bin) / 1e3, 0, 1000 * len(power) * size / rate)
        plot = waterfall.imshow(
            rows_db,
            extent=extent,
            origin="lower",
            aspect="auto",
            interpolation="nearest",
            cmap="magma",
            vmin=-90,
            vmax=0,
        )
        waterfall.set(title="Waterfall", xlabel="Baseband offset (kHz)", ylabel="Burst time (ms)")
        fig.colorbar(plot, ax=waterfall, label="dBFS/bin")
        with path.open("xb") as stream:
            fig.savefig(stream, format="png", dpi=140)
    finally:
        plt.close(fig)
    return {
        "samples": len(samples),
        "fft_size": size,
        "frames": len(power),
        "peak_hz": float(freq[mean_db.argmax()]),
    }
