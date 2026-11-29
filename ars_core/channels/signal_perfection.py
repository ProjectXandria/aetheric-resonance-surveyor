"""Perfection screen: is this tone too perfect to be a human performance?

A designed narrowband transmission would carry machine precision:
near-zero pitch drift, exact integer harmonic ratios, no vibrato. Human
(and most natural) pitched sound carries the opposite signature: 4-8 Hz
vibrato, tens of cents of drift even on "steady" notes, inharmonic
partials (piano strings are measurably stretched), attack transients.

This screen measures *perfection*, not origin. Verdicts:

* ``natural``      -- shows human/natural imperfection markers.
* ``structured``   -- machine-precise tone. Proves machinery, not contact:
                     a synthesizer, test equipment, or mains hum scores here
                     too. It separates "definitely a performance" from
                     "could be a beacon", which is the correct shape for a
                     screening gate.
* ``indeterminate``-- too weak, sparse, or noisy to judge.

The screen is a descriptor, never a Tier-1 contact criterion. A clever
sender could fake vibrato; imperfection argues for natural origin, but
perfection alone cannot establish design, let alone intent.
"""

from __future__ import annotations

from typing import Any, Optional

import numpy as np

from .audio_spectrum import fft_spectrum

# peak-finder parameters (kept local to avoid a circular import:
# harmonic_resonance already depends on radio_stream)
PEAK_FLOOR_DB = 12.0
PEAK_MIN_HZ = 50.0
PEAK_MAX_HZ = 4000.0
PEAK_MIN_SEP_HZ = 15.0

# f0 tracking: 0.25 s windows, 0.05 s hop -> 20 Hz f0 track, so 4-8 Hz
# vibrato is resolvable (Nyquist 10 Hz).
TRACK_WIN_S = 0.25
TRACK_HOP_S = 0.05
F0_MIN_HZ = 60.0
F0_MAX_HZ = 4000.0
PEAK_FLOOR_DB = 6.0          # window peak must clear its own floor by this

VIBRATO_BAND = (4.0, 8.0)    # human vibrato rate range (Hz)
VIBRATO_POWER_RATIO = 4.0    # band peak must exceed local median by this

DRIFT_STRUCTURED_CENTS = 5.0   # below human motor control for held tones
DRIFT_NATURAL_CENTS = 15.0     # typical floor for sung/played "steady" notes
INHARM_STRUCTURED_CENTS = 10.0
INHARM_NATURAL_CENTS = 25.0    # piano partials routinely exceed this
MIN_COVERAGE = 0.25            # fraction of windows needing a valid f0


def _parabolic_peak(mag: np.ndarray, idx: int) -> float:
    """Sub-bin peak offset via parabolic interpolation (-0.5..0.5)."""
    if idx <= 0 or idx >= mag.size - 1:
        return 0.0
    a, b, c = mag[idx - 1], mag[idx], mag[idx + 1]
    denom = a - 2.0 * b + c
    if denom == 0.0:
        return 0.0
    return float(0.5 * (a - c) / denom)


def f0_track(samples: np.ndarray, sr: int,
             win_s: float = TRACK_WIN_S,
             hop_s: float = TRACK_HOP_S) -> tuple[np.ndarray, float]:
    """Per-window fundamental estimate (Hz); NaN where no clear peak.

    Returns (track, track_sr). Each window's peak is the strongest bin in
    60-4000 Hz, refined by parabolic interpolation, accepted only if it
    clears the window's own spectral floor by PEAK_FLOOR_DB.
    """
    x = np.asarray(samples, dtype=np.float64)
    win = max(8, int(win_s * sr))
    hop = max(1, int(hop_s * sr))
    track_sr = sr / float(hop)
    if x.shape[0] < win:
        return np.array([], dtype=np.float64), track_sr
    est = []
    for start in range(0, x.shape[0] - win + 1, hop):
        seg = x[start:start + win] * np.hanning(win)
        spec = np.abs(np.fft.rfft(seg))
        freqs = np.fft.rfftfreq(win, d=1.0 / sr)
        band = (freqs >= F0_MIN_HZ) & (freqs <= F0_MAX_HZ)
        if not np.any(band):
            est.append(np.nan)
            continue
        db = 20.0 * np.log10(spec + 1e-12)
        floor = float(np.median(db[band]))
        idx = np.where(band)[0]
        rel = np.argmax(spec[idx])
        peak = idx[rel]
        if db[peak] - floor < PEAK_FLOOR_DB:
            est.append(np.nan)
            continue
        f = float(freqs[peak] +
                  _parabolic_peak(spec, int(peak)) * (freqs[1] - freqs[0]))
        est.append(f)
    return np.asarray(est, dtype=np.float64), track_sr


def _detect_vibrato(track_cents: np.ndarray,
                    track_sr: float) -> tuple[bool, Optional[float]]:
    """Look for periodic f0 modulation in the human vibrato band.

    Requires both spectral prominence (band peak > 4x local median) and a
    physical modulation amplitude (> 8 cents): sub-cent numerical wobble
    from the f0 tracker must never count as vibrato.
    """
    v = track_cents[~np.isnan(track_cents)]
    if v.size < 16:
        return False, None
    v = v - np.median(v)
    win = np.hanning(v.size)
    spec = np.abs(np.fft.rfft(v * win))
    freqs = np.fft.rfftfreq(v.size, d=1.0 / track_sr)
    band = (freqs >= VIBRATO_BAND[0]) & (freqs <= VIBRATO_BAND[1])
    rest = (freqs >= 1.0) & (freqs <= 12.0) & ~band
    if not np.any(band) or not np.any(rest):
        return False, None
    peak = float(np.max(spec[band]))
    med = float(np.median(spec[rest])) + 1e-12
    if peak <= VIBRATO_POWER_RATIO * med:
        return False, None
    # modulation amplitude from the one-sided Hanning spectrum:
    # peak ~= A * N / 4  ->  A ~= 4 * peak / N   (in cents)
    amplitude_cents = 4.0 * peak / float(v.size)
    if amplitude_cents < 8.0:
        return False, None
    rate = float(freqs[band][int(np.argmax(spec[band]))])
    return True, round(rate, 2)


def _spectral_peaks(samples: np.ndarray, sr: int,
                    top_n: int = 12) -> list[tuple[float, float]]:
    """Strongest spectral peaks as (freq_hz, dB), power-descending."""
    freqs, spec = fft_spectrum(samples, sr)
    db = 20.0 * np.log10(spec + 1e-12)
    band = (freqs >= PEAK_MIN_HZ) & (freqs <= PEAK_MAX_HZ)
    thr = float(np.median(db[band])) + PEAK_FLOOR_DB
    idx = np.where(band)[0]
    peaks: list[tuple[float, float]] = []
    for i in idx[1:-1]:
        if db[i] > thr and db[i] >= db[i - 1] and db[i] >= db[i + 1]:
            f = float(freqs[i])
            if not peaks or f - peaks[-1][0] > PEAK_MIN_SEP_HZ:
                peaks.append((f, float(db[i])))
            elif float(db[i]) > peaks[-1][1]:
                peaks[-1] = (f, float(db[i]))
    peaks.sort(key=lambda t: -t[1])
    return peaks[:top_n]


def _inharmonicity(samples: np.ndarray, sr: int) -> tuple[Optional[float], int]:
    """Mean |deviation| of partials from exact integer ratios, in cents.

    Returns (inharmonicity_cents, n_harmonics_measured); (None, 0) when no
    harmonic series is measurable (e.g. pure tone or noise).
    """
    peaks = _spectral_peaks(samples, sr, top_n=12)
    if not peaks:
        return None, 0
    # fundamental = lowest peak among the strong ones (a weak noise bump
    # below the true fundamental must not become f0)
    strongest_db = peaks[0][1]
    strong = [p for p in peaks if strongest_db - p[1] <= 20.0]
    f0 = min(p[0] for p in strong)
    devs = []
    for k in range(2, 7):
        target = k * f0
        near = [p for p in peaks
                if abs(p[0] - target) / target <= 0.03 and p[0] > f0 * 1.5]
        if not near:
            continue
        f_meas = min(near, key=lambda p: abs(p[0] - target))[0]
        devs.append(abs(1200.0 * np.log2(f_meas / target)))
    if len(devs) < 2:
        return None, len(devs)
    return float(np.mean(devs)), len(devs)


def analyze_perfection(samples: np.ndarray, sr: int) -> dict[str, Any]:
    """Score how machine-perfect a pitched signal is.

    Returns f0 drift (cents std), vibrato detection, partial
    inharmonicity, a 0..1 perfection score, and a verdict of
    "natural" | "structured" | "indeterminate".
    """
    x = np.asarray(samples, dtype=np.float64)
    out: dict[str, Any] = {
        "f0_median_hz": None, "f0_drift_cents_std": None,
        "f0_coverage": 0.0, "vibrato_detected": False,
        "vibrato_rate_hz": None, "inharmonicity_cents": None,
        "n_harmonics_measured": 0, "perfection_score": 0.0,
        "verdict": "indeterminate", "note": "",
    }
    if x.size < int(sr * 1.0) or float(np.sqrt(np.mean(x ** 2))) < 1e-6:
        out["note"] = "signal too short or too quiet to judge"
        return out

    track, track_sr = f0_track(x, sr)
    valid = track[~np.isnan(track)]
    coverage = float(valid.size / max(1, track.size))
    out["f0_coverage"] = round(coverage, 3)
    if coverage < MIN_COVERAGE or valid.size < 8:
        out["note"] = (f"f0 track too sparse (coverage {coverage:.2f}); "
                       "no stable pitched content to judge")
        return out

    f0_med = float(np.median(valid))
    cents = 1200.0 * np.log2(valid / f0_med)
    drift = float(np.std(cents))
    out["f0_median_hz"] = round(f0_med, 2)
    out["f0_drift_cents_std"] = round(drift, 2)
    if drift > 200.0:
        # the "pitch" jumps randomly window to window: there is no stable
        # pitched content here at all (e.g. broadband noise), so there is
        # nothing whose perfection can be judged
        out["note"] = ("no coherent pitch (f0 track unstable); "
                       "nothing to judge")
        return out

    vib, rate = _detect_vibrato(cents, track_sr)
    out["vibrato_detected"] = bool(vib)
    out["vibrato_rate_hz"] = rate

    inharm, n_harm = _inharmonicity(x, sr)
    out["inharmonicity_cents"] = (round(inharm, 2)
                                 if inharm is not None else None)
    out["n_harmonics_measured"] = n_harm

    # --- verdict ---
    if vib or drift > DRIFT_NATURAL_CENTS or \
            (inharm is not None and inharm > INHARM_NATURAL_CENTS):
        verdict = "natural"
        note = "shows human/natural imperfection markers"
    elif drift < DRIFT_STRUCTURED_CENTS and not vib and \
            (inharm is None or inharm < INHARM_STRUCTURED_CENTS):
        verdict = "structured"
        note = ("machine-precise tone (synth, test gear, or beacon-like); "
                "perfection proves machinery, not contact")
    else:
        verdict = "indeterminate"
        note = "borderline stability; neither clearly natural nor structured"
    out["verdict"] = verdict
    out["note"] = note

    drift_term = 1.0 - min(drift, 40.0) / 40.0
    vib_term = 0.0 if vib else 1.0
    inh_term = (1.0 - min(inharm, 60.0) / 60.0) if inharm is not None else 1.0
    out["perfection_score"] = round(float(drift_term * vib_term * inh_term), 3)
    return out
