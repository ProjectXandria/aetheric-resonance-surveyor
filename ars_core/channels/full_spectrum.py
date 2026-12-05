"""Full-spectrum scan channel: look across the whole spectrum.

The other audio channels each watch a narrow, pre-registered slice:
``harmonic_resonance`` keeps the top 12 peaks between 50 and
4000 Hz, merging anything closer than 15 Hz; ``radio_stream``
screens only the five null frequencies (175/280/420/630/840 Hz);
the gamma check is 40 +/- 2 Hz. A tone anywhere else -- above
4000 Hz, below 50 Hz, a few Hz from a stronger carrier, at any
unlisted frequency -- is invisible to the survey by construction,
even though the 44.1 kHz capture already contains the spectrum
up to ~22 kHz. This channel records that spectrum instead of
throwing it away (operator's direction, 2026-12-04: "checking
for other tones and frequencies as well, not just the main ones
we have listed, we should be looking across the spectrum").

Method (documented honestly):
  1. Capture two ~10 s samples of a public broadcast stream
     (~25 s apart, same capture machinery and provenance
     cross-check as ``harmonic_resonance``). Two captures, like
     the harmonic channel, so a tone's recurrence can be judged
     inside one survey as well as across surveys.
  2. Per capture, compute the magnitude spectrum over
     20 Hz-20 kHz with a 4-term Blackman-Harris window. The
     window matters: its sidelobes sit ~92 dB down, so a weak
     tone a few Hz from a strong carrier (the carrier/modulator
     geometry a binaural-beat-style signal would have) stands
     clear of the carrier's own leakage, and leakage sidelobes
     do not masquerade as peaks. The price is a wider main lobe
     (~0.8 Hz null-to-null on a 10 s capture): tones closer
     than ~1 Hz still merge, which the 1 Hz minimum peak
     separation below already concedes.
  3. Pick peaks: local maxima standing >= 12 dB above a local
     floor (median level in a one-octave window around the
     frequency, so a narrowband tone in a quiet band counts and
     broadband loudness does not), no more than 70 dB below the
     strongest bin (below that is codec/quantization territory),
     at least 1 Hz apart, strongest 100 by excess over the
     local floor. Record each peak's frequency, level, excess,
     and local floor, plus energy by octave band and the
     spectral centroid. The peak list is the archive: an
     unlisted tone is findable after the fact instead of gone.
  4. Screen the two peak lists (reporting only):
     * recurring unlisted tones -- the same frequency (within
       +/-0.5%) standing above the floor in BOTH captures,
       excluding the five null frequencies (the spike screen
       owns those) and excluding harmonics of any stronger peak
       (an instrument's partials are not unlisted tones);
     * prominent narrowband peaks -- excess >= 25 dB over the
       local floor in either capture, same exclusions;
     * unrelated peaks -- peaks with no harmonic relation to
       the dominant fundamental (strongest peak), counted with
       the strongest few listed. In music this is most peaks;
       it is recorded as context, not as a finding on its own.
     Findings go to the reading's metrics and, capped, to the
     transient registry as ``unlisted_tone`` entries, where the
     recurrence scan across days is what earns a human look.

This channel is a recorder, not a gate. ``anomaly_flag`` is
always False (same convention as ``lightning_bridge``): it feeds
no tier rule, starts no pursuit, and changes no threshold. A
screen finding means "a narrowband tone was present at an
unlisted frequency in a public broadcast capture" -- a screening
statement about the captured audio, nothing more. Music explains
most of what this screen will ever list; that is why the
registry's across-days recurrence, not a single survey, is the
filter.

Mono limit, stated plainly: the capture path is mono (ffmpeg
``-ac 1``), so this scan sees one mixed channel. A true binaural
presentation (different tones per ear) still cannot be tested
from this capture; what the scan CAN see is two close tones in
the mix, which the 15 Hz peak merge previously hid.

Offline behaviour: if no stream can be captured, the channel
marks the reading ``offline=True`` and reports the attempt. No
spectrum is ever fabricated.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Optional

import numpy as np

from . import ChannelReading, utc_now_iso
from .audio_spectrum import DEFAULT_NULL_FREQS
from ..provenance import resolve_now_playing
from .harmonic_resonance import _capture_stream
from .radio_stream import CAPTURE_SECONDS, SAMPLE_RATE

CHANNEL = "full_spectrum"
BAND_MIN_HZ = 20.0
BAND_MAX_HZ = 20000.0
#: minimum separation between recorded peaks. ~1 Hz: fine enough
#: to resolve a carrier/modulator pair a few Hz apart (the case
#: the harmonic channel's 15 Hz merge hides), coarse enough that
#: one tone's main lobe is not recorded as several peaks.
PEAK_MIN_SEP_HZ = 1.0
#: a recorded peak must stand at least this far above its local
#: floor (one-octave-window median). 12 dB matches the harmonic
#: channel's floor margin; the local floor is what changes.
PEAK_EXCESS_DB = 12.0
#: ...and no further than this below the strongest bin. Below
#: -70 dB relative, MP3 quantization and dither live; a tone
#: there is not evidence of anything.
PEAK_DYNAMIC_RANGE_DB = 70.0
TOP_N_PEAKS = 100
#: screen: excess at or above this is a prominent narrowband peak
#: (well above the local floor, not just above the recording bar)
PROMINENT_EXCESS_DB = 25.0
#: screen: same tone in both captures / null-frequency exclusion,
#: relative frequency tolerance
RECUR_TOL = 0.005
NULL_EXCLUDE_TOL = 0.005
#: screen: harmonic relation tolerance (same as harmonic channel)
HARMONIC_TOL = 0.01
MAX_HARMONIC = 8
CAPTURE_GAP_S = 25.0

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "full_spectrum_fixture.json")


def _blackman_harris(n: int) -> np.ndarray:
    """4-term Blackman-Harris window (sidelobes ~-92 dB)."""
    if n <= 1:
        return np.ones(max(n, 1))
    k = np.arange(n, dtype=np.float64)
    phase = 2.0 * np.pi * k / (n - 1)
    return (0.35875
            - 0.48829 * np.cos(phase)
            + 0.14128 * np.cos(2.0 * phase)
            - 0.01168 * np.cos(3.0 * phase))


def _spectrum(samples: np.ndarray,
              sr: int) -> tuple[np.ndarray, np.ndarray]:
    """One-sided magnitude spectrum, Blackman-Harris windowed.

    Same normalization as audio_spectrum.fft_spectrum (a sine of
    amplitude A peaks at magnitude ~A), different window: see the
    module docstring for why sidelobe level is the point here.
    """
    x = np.asarray(samples, dtype=np.float64)
    n = x.shape[0]
    win = _blackman_harris(n)
    spec = np.abs(np.fft.rfft(x * win)) * 2.0 / max(1.0, win.sum())
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    return freqs, spec


def _local_floor_db(freqs: np.ndarray, db: np.ndarray) -> np.ndarray:
    """Local noise/content floor per bin, in dB.

    Median level inside a one-octave window ([f/sqrt(2),
    f*sqrt(2)]) evaluated on a log-spaced grid (12 points per
    octave) and interpolated in log-frequency. A median over an
    octave is robust to the tone being measured (its leakage is
    a handful of bins) while still tracking how loud each region
    of the spectrum actually is -- the property a single global
    median over 20 Hz-20 kHz does not have (half its bins sit
    above 10 kHz, where broadcast content is quiet).
    """
    centers = np.exp(np.linspace(np.log(BAND_MIN_HZ),
                                 np.log(BAND_MAX_HZ), 121))
    floors = np.empty_like(centers)
    sqrt2 = np.sqrt(2.0)
    for j, c in enumerate(centers):
        m = (freqs >= c / sqrt2) & (freqs <= c * sqrt2)
        floors[j] = float(np.median(db[m])) if np.any(m) else -240.0
    lf = np.log(np.maximum(freqs, BAND_MIN_HZ))
    return np.interp(lf, np.log(centers), floors)


def find_spectrum_peaks(samples: np.ndarray, sr: int,
                        top_n: int = TOP_N_PEAKS) -> list[dict[str, Any]]:
    """Narrowband peaks across 20 Hz-20 kHz, strongest excess first.

    Each peak: {freq_hz, db, excess_db, floor_db}. See the module
    docstring for the recording bar (excess, dynamic range,
    separation, count) and why excess -- not raw level -- ranks
    the list: a quiet tone in a quiet band is exactly what a
    power-ranked list buries under bass harmonics.
    """
    freqs, spec = _spectrum(samples, sr)
    db = 20.0 * np.log10(spec + 1e-12)
    band = (freqs >= BAND_MIN_HZ) & (freqs <= BAND_MAX_HZ)
    idx = np.where(band)[0]
    if idx.size < 3:
        return []
    floor = _local_floor_db(freqs, db)
    excess = db - floor
    max_db = float(db[idx].max())
    core = idx[1:-1]
    is_max = (db[core] >= db[core - 1]) & (db[core] >= db[core + 1])
    ok = is_max & (excess[core] >= PEAK_EXCESS_DB) \
        & (db[core] >= max_db - PEAK_DYNAMIC_RANGE_DB)
    cand = core[ok]
    if cand.size == 0:
        return []
    cand = cand[np.argsort(-excess[cand])]
    kept: list[int] = []
    kept_freqs: list[float] = []
    for i in cand:
        f = float(freqs[i])
        if all(abs(f - kf) > PEAK_MIN_SEP_HZ for kf in kept_freqs):
            kept.append(int(i))
            kept_freqs.append(f)
            if len(kept) >= top_n:
                break
    return [{"freq_hz": round(float(freqs[i]), 2),
             "db": round(float(db[i]), 1),
             "excess_db": round(float(excess[i]), 1),
             "floor_db": round(float(floor[i]), 1)}
            for i in kept]


def _octave_bands(freqs: np.ndarray,
                  spec: np.ndarray) -> list[dict[str, Any]]:
    """Mean power per octave band, in dB (relative levels)."""
    out = []
    lo = BAND_MIN_HZ
    while lo < BAND_MAX_HZ:
        hi = min(lo * 2.0, BAND_MAX_HZ)
        m = (freqs >= lo) & (freqs < hi)
        power = float(np.mean(spec[m] ** 2)) if np.any(m) else 0.0
        out.append({"lo_hz": lo, "hi_hz": hi,
                    "db": round(float(10.0 * np.log10(power + 1e-24)),
                                1)})
        lo = hi
    return out


def analyze_spectrum(samples: np.ndarray, sr: int) -> dict[str, Any]:
    """Full-spectrum analysis of one capture (pure; no network)."""
    x = np.asarray(samples, dtype=np.float64)
    freqs, spec = _spectrum(x, sr)
    band = (freqs >= BAND_MIN_HZ) & (freqs <= BAND_MAX_HZ)
    power = spec[band] ** 2
    total = float(power.sum())
    centroid = float((freqs[band] * power).sum() / total) \
        if total > 0 else None
    peaks = find_spectrum_peaks(x, sr)
    strongest = max(peaks, key=lambda p: p["db"]) if peaks else None
    return {
        "captured_seconds": round(x.shape[0] / float(sr), 3),
        "sample_rate": sr,
        "rms": round(float(np.sqrt(np.mean(x ** 2))), 6)
        if x.size else 0.0,
        "band_hz": [BAND_MIN_HZ, BAND_MAX_HZ],
        "n_peaks": len(peaks),
        "peaks": peaks,
        "strongest_peak": strongest,
        "spectral_centroid_hz": round(centroid, 1)
        if centroid is not None else None,
        "octave_bands": _octave_bands(freqs, spec),
    }


# ---------------------------------------------------------------------------
# reporting-only screen over the two captures' peak lists
# ---------------------------------------------------------------------------

def _is_null_freq(freq: float) -> bool:
    return any(abs(freq - nf) / nf <= NULL_EXCLUDE_TOL
               for nf in DEFAULT_NULL_FREQS)


def _harmonic_of_stronger(peak: dict[str, Any],
                          peaks: list[dict[str, Any]]) -> bool:
    """True if ``peak`` is a harmonic partial of a stronger peak.

    An instrument's overtones are not unlisted tones. The check
    runs against every stronger peak in the same capture, not
    only the dominant fundamental: a second instrument's partials
    are explained by its own fundamental. The dominant
    fundamental itself is explained only when it has harmonic
    companions in the list (a normal instrument fundamental);
    a dominant peak with no harmonics -- a pure tone -- is NOT
    explained away, because that is precisely the shape this
    channel exists to record.
    """
    f = float(peak["freq_hz"])
    for q in peaks:
        if q is peak:
            continue
        qf = float(q["freq_hz"])
        if q["db"] > peak["db"]:
            for k in range(2, MAX_HARMONIC + 1):
                if abs(f - k * qf) / (k * qf) <= HARMONIC_TOL:
                    return True
    # dominant fundamental with harmonic companions
    if peaks and peak is max(peaks, key=lambda p: p["db"]):
        for q in peaks:
            if q is peak:
                continue
            for k in range(2, MAX_HARMONIC + 1):
                if abs(float(q["freq_hz"]) - k * f) / (k * f) \
                        <= HARMONIC_TOL:
                    return True
    return False


def _unexplained(peaks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Peaks the screen may report: not null, not a partial."""
    return [p for p in peaks
            if not _is_null_freq(float(p["freq_hz"]))
            and not _harmonic_of_stronger(p, peaks)]


def screen_captures(cap1: dict[str, Any],
                    cap2: dict[str, Any]) -> dict[str, Any]:
    """Reporting-only screen over two captures' peak lists.

    Pure function of the two ``analyze_spectrum`` dicts. Findings
    are observations for the archive/registry, never a flag or a
    tier input (see module docstring).
    """
    peaks1 = cap1.get("peaks") or []
    peaks2 = cap2.get("peaks") or []
    unexp1 = _unexplained(peaks1)
    unexp2 = _unexplained(peaks2)

    # (i) recurring unlisted tones: same frequency in both captures
    recurring = []
    used2: set[int] = set()
    for p in unexp1:
        f = float(p["freq_hz"])
        match = None
        for j, q in enumerate(unexp2):
            if j in used2:
                continue
            if abs(float(q["freq_hz"]) - f) / f <= RECUR_TOL:
                match = (j, q)
                break
        if match is not None:
            used2.add(match[0])
            q = match[1]
            recurring.append({
                "freq_hz": round((f + float(q["freq_hz"])) / 2.0, 2),
                "excess_db": max(p["excess_db"], q["excess_db"]),
                "excess_db_capture_1": p["excess_db"],
                "excess_db_capture_2": q["excess_db"],
                "db_capture_1": p["db"],
                "db_capture_2": q["db"],
            })
    recurring.sort(key=lambda r: -r["excess_db"])

    # (ii) prominent narrowband peaks in either capture
    prominent = []
    for label, unexp in (("capture_1", unexp1), ("capture_2", unexp2)):
        for p in unexp:
            if p["excess_db"] >= PROMINENT_EXCESS_DB:
                prominent.append({
                    "freq_hz": p["freq_hz"],
                    "excess_db": p["excess_db"],
                    "db": p["db"],
                    "capture": label,
                })
    prominent.sort(key=lambda r: -r["excess_db"])

    # (iii) peaks unrelated to the dominant fundamental (context)
    def _unrelated(peaks: list[dict[str, Any]]) -> dict[str, Any]:
        if not peaks:
            return {"dominant_fundamental_hz": None,
                    "n_unrelated": 0, "strongest_unrelated": []}
        dom = max(peaks, key=lambda p: p["db"])
        f_dom = float(dom["freq_hz"])
        unrelated = []
        for p in peaks:
            if p is dom:
                continue
            f = float(p["freq_hz"])
            related = any(
                abs(f - k * f_dom) / (k * f_dom) <= HARMONIC_TOL
                for k in range(1, MAX_HARMONIC + 1)) or any(
                abs(f - f_dom / k) / (f_dom / k) <= HARMONIC_TOL
                for k in range(2, 5))
            if not related:
                unrelated.append(p)
        unrelated.sort(key=lambda p: -p["excess_db"])
        return {
            "dominant_fundamental_hz": f_dom,
            "n_unrelated": len(unrelated),
            "strongest_unrelated": [
                {"freq_hz": p["freq_hz"], "excess_db": p["excess_db"],
                 "db": p["db"]} for p in unrelated[:5]],
        }

    return {
        "recurring_unlisted": recurring,
        "prominent": prominent,
        "unrelated_capture_1": _unrelated(peaks1),
        "unrelated_capture_2": _unrelated(peaks2),
        "thresholds": {
            "peak_excess_db": PEAK_EXCESS_DB,
            "prominent_excess_db": PROMINENT_EXCESS_DB,
            "recur_tol": RECUR_TOL,
            "null_exclude_tol": NULL_EXCLUDE_TOL,
            "reporting_only": True,
        },
    }


def _load_fixture() -> dict[str, Any]:
    with open(_FIXTURE, "r", encoding="utf-8") as fh:
        return json.load(fh)


def collect(streams: Optional[list[tuple[str, str]]] = None,
            seconds: float = CAPTURE_SECONDS,
            timeout: float = 10.0) -> ChannelReading:
    """Two captures, full-spectrum peak record + reporting screen.

    ``anomaly_flag`` is always False: this channel records and
    screens for the archive/registry; it feeds no tier rule and
    starts no pursuit (see module docstring).
    """
    try:
        name1, url1, s1 = _capture_stream(streams, seconds, timeout)
        time.sleep(CAPTURE_GAP_S)
        _name2, _url2, s2 = _capture_stream(streams, seconds, timeout)
    except Exception as exc:
        fx = _load_fixture()
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"fixture_note": fx.get("note"),
                     "error": f"{type(exc).__name__}: {exc}"[:200]},
            anomaly_flag=False,
            notes=f"offline: {exc}"[:200],
            offline=True)

    cap1 = analyze_spectrum(s1, SAMPLE_RATE)
    cap2 = analyze_spectrum(s2, SAMPLE_RATE)
    screen = screen_captures(cap1, cap2)
    metrics = {
        "stream_name": name1,
        "stream_url": url1,
        "capture_seconds": seconds,
        "capture_gap_s": CAPTURE_GAP_S,
        "band_hz": [BAND_MIN_HZ, BAND_MAX_HZ],
        "capture_1": cap1,
        "capture_2": cap2,
        "screen": screen,
    }
    # provenance cross-check, same as harmonic_resonance: what did
    # the broadcaster declare it was playing? Recorded on every
    # reading so a screen finding can be accounted against the
    # declared content; undeclared stays undeclared.
    title, source = resolve_now_playing(url1, name1)
    metrics["now_playing"] = title
    metrics["provenance"] = (
        "broadcaster_declared" if source == "icy"
        else "broadcaster_declared_songlog" if source == "songlog"
        else "undeclared")
    notes = (f"full spectrum {BAND_MIN_HZ:.0f}-{BAND_MAX_HZ:.0f} Hz: "
             f"{cap1['n_peaks']}/{cap2['n_peaks']} peaks; "
             f"{len(screen['recurring_unlisted'])} recurring unlisted, "
             f"{len(screen['prominent'])} prominent "
             f"(reporting only, no tier feed)")
    if title:
        notes += f'; now_playing="{title}"'
    else:
        notes += "; now_playing=UNDECLARED"
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics=metrics, anomaly_flag=False, notes=notes,
        offline=False)
