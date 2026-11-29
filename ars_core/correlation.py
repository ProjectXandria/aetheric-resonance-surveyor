"""Non-Local Correlation Engine (Heimdall Phase II core).

The original ARS spec's central engine is a real-time cross-correlation
matrix over ALL sensor streams, looking for synchronous, acausal
phase-locking between disparate systems -- not for causal links, and
not for single-channel excursions. The tier evaluator that shipped
does something weaker: it checks each channel against its own
threshold and counts distinct channels for Tier-2 corroboration. It
never measures whether two channels actually move together.

This module measures that. It reads the per-pass metrics archive,
extracts one canonical scalar per channel per pass, and computes
pairwise Pearson correlations with permutation p-values over
pass-aligned series.

Honesty gates, all documented and none silent:
* MIN_PASSES (8): below that, the engine returns INSUFFICIENT_N and
  claims no pairs at all -- the same discipline as the experiment's
  correlation gate.
* A constant series (zero variance, e.g. a catalog count that never
  changes) is excluded, not correlated: correlating a constant is
  undefined, and reporting it would be fabrication.
* A flagged pair needs |r| >= 0.7 AND permutation p < 0.01 (1000
  shuffles, fixed seed, reproducible).
* OFFLINE / STALE GUARD (Step 6): a reading whose channel reported
  offline=True, or whose metrics carry stale=True, or whose scalar
  is a cache repeat rather than a fresh measurement of this pass
  (market_substrate source "cached"/"stale-cache"; internet_backbone
  latency_source ending "-cached"), is EXCLUDED from the matrix and
  listed in ``excluded_offline_stale`` -- it never enters a series
  as if it were live. The gates themselves (MIN_PASSES, MIN_COMMON,
  R_GATE, P_GATE) are untouched by the guard; a pair that loses
  points to exclusion simply needs more live passes to qualify.
* Correlation is synchrony, not a signal: the output says which
  channels moved together, over how many passes, with what
  significance. It establishes nothing about cause, origin, or
  "quantum foam". The calibration disclaimer applies to this output
  exactly as it applies to tier flags.

Co-flag synchrony is reported alongside correlation: for each pair,
the number of passes where BOTH channels' anomaly_flag was True, out
of the passes where both were present. That is the measured version
of Tier-2 corroboration.
"""

from __future__ import annotations

import math
from typing import Any, Optional

import numpy as np

from . import CALIBRATION_DISCLAIMER
from .metrics_archive import read_passes

MIN_PASSES = 8
MIN_COMMON = 8
R_GATE = 0.7
P_GATE = 0.01
N_PERM = 1000
PERM_SEED = 20261030


def exclusion_reason(channel: str, metrics: dict[str, Any],
                     offline: bool = False) -> Optional[str]:
    """Why a reading must NOT enter the correlation matrix, or None.

    A cache repeat is not a fresh measurement of its pass: a
    within-TTL market cache hit replays the previous fetch's VIX
    verbatim, and a cached backbone latency replays the previous
    probe's RTT. Including either would correlate a repeated value
    as if it had been measured again. ``stale=True`` is the
    market channel's own stale-cache marker (always offline=True
    there, but checked independently so the guard does not depend
    on any one channel's flag discipline).
    """
    if offline:
        return "offline"
    if (metrics or {}).get("stale") is True:
        return "stale"
    if channel == "market_substrate" and \
            metrics.get("source") in ("cached", "stale-cache"):
        return "cached-repeat"
    if channel == "internet_backbone" and \
            str(metrics.get("latency_source") or "").endswith("-cached"):
        return "cached-repeat"
    return None


def _scalar(channel: str, metrics: dict[str, Any]) -> Optional[float]:
    """One canonical scalar per channel, or None if not extractable."""
    try:
        if channel == "usgs_seismic":
            return float(metrics["rate_zscore"])
        if channel == "noaa_geomag":
            return float(metrics["kp_latest"])
        if channel == "noaa_solar":
            flux = float(metrics["current_flux_wm2"])
            return math.log10(flux) if flux > 0 else None
        if channel == "openmeteo_weather":
            return float(metrics["max_abs_z"])
        if channel == "bitcoin_substrate":
            return float(metrics["mempool_tx_count"])
        if channel == "radio_stream":
            return float(len(metrics.get("spikes") or []))
        if channel == "harmonic_resonance":
            return 1.0 if metrics.get("persistent") else 0.0
        if channel == "geometric_resonance":
            return float((metrics.get("spatial") or {}).get("z"))
        if channel == "rng_entropy":
            ps = [float(v["chi2_p"]) for v in metrics.values()
                  if isinstance(v, dict) and "chi2_p" in v]
            return min(ps) if ps else None
        if channel == "audio_spectrum":
            return float(metrics["gamma_40hz_power"])
        if channel == "ligo_gwosc":
            ec = metrics.get("event_count")
            return float(ec) if ec is not None else None
        if channel == "internet_backbone":
            rtt = metrics.get("latency_avg_rtt_ms")
            if rtt is None:  # back-compat: pre-latency-cache passes
                rtt = metrics.get("atlas_avg_rtt_ms")
            return float(rtt) if rtt is not None else None
        if channel == "telluric_proxy":
            return float(metrics["max_abs_dF_dt_nT_per_min"])
        if channel == "live_rng":
            return float(metrics["z"])
        # lightning_bridge has no scalar: its snapshot updates hourly
        # while passes run every ~1-2 min, so a step series would
        # correlate spuriously (same reason icecube has none).
        if channel == "market_substrate":
            return float(metrics["vix"])
        if channel == "intermagnet":
            return float(metrics["f_range_nt"])
        if channel == "modis_ndvi":
            return float(metrics["ndvi_mean"])
        # icecube_alerts is an event feed, not a series: no scalar.
        # (A days-since sawtooth would correlate spuriously.)
    except (KeyError, TypeError, ValueError):
        return None
    return None


def _pearson(x: np.ndarray, y: np.ndarray) -> float:
    if x.size < 2 or float(np.std(x)) == 0.0 or float(np.std(y)) == 0.0:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def _perm_p(x: np.ndarray, y: np.ndarray, r_obs: float,
            n_perm: int = N_PERM) -> float:
    """Two-sided permutation p: fraction of shuffles with |r| >= |r_obs|."""
    rng = np.random.default_rng(PERM_SEED)
    count = 0
    for _ in range(n_perm):
        r = _pearson(x, rng.permutation(y))
        if not math.isnan(r) and abs(r) >= abs(r_obs):
            count += 1
    return (count + 1) / (n_perm + 1)


def run(archive_path: Optional[str] = None,
        min_common: int = MIN_COMMON) -> dict[str, Any]:
    """Run the correlation engine over the metrics archive."""
    passes = read_passes(archive_path) if archive_path else read_passes()
    result: dict[str, Any] = {
        "n_passes": len(passes),
        "channels": sorted({ch for p in passes for ch in p["readings"]}),
        "pairs": [],
        "flagged": [],
        "excluded_constant": [],
        "excluded_offline_stale": [],
        "insufficient": len(passes) < MIN_PASSES,
        "disclaimer": CALIBRATION_DISCLAIMER,
    }
    if result["insufficient"]:
        return result

    # Align by pass index: a channel's series is sparse across passes,
    # so each entry is keyed by pass position, not by list order.
    # OFFLINE / STALE GUARD: a reading that is offline, stale, or a
    # cache repeat never enters a series; exclusions are aggregated
    # per channel+reason so the report can show what was left out.
    _excl: dict[tuple[str, str], int] = {}
    aligned: dict[str, dict[int, tuple[float, bool]]] = {}
    for i, p in enumerate(passes):
        for ch, rec in p["readings"].items():
            reason = exclusion_reason(ch, rec.get("metrics") or {},
                                      bool(rec.get("offline")))
            if reason is not None:
                _excl[(ch, reason)] = _excl.get((ch, reason), 0) + 1
                continue
            s = _scalar(ch, rec.get("metrics") or {})
            if s is not None and math.isfinite(s):
                aligned.setdefault(ch, {})[i] = (s, bool(rec.get("anomaly_flag")))
    result["excluded_offline_stale"] = [
        {"channel": ch, "reason": reason, "passes": n}
        for (ch, reason), n in sorted(_excl.items())]

    channels = sorted(aligned)
    for ai in range(len(channels)):
        for bi in range(ai + 1, len(channels)):
            a, b = channels[ai], channels[bi]
            common = sorted(set(aligned[a]) & set(aligned[b]))
            if len(common) < min_common:
                continue
            x = np.array([aligned[a][i][0] for i in common], dtype=float)
            y = np.array([aligned[b][i][0] for i in common], dtype=float)
            if float(np.std(x)) == 0.0 or float(np.std(y)) == 0.0:
                result["excluded_constant"].append(
                    {"pair": [a, b], "reason": "zero variance in a series"})
                continue
            r = _pearson(x, y)
            if math.isnan(r):
                continue
            p = _perm_p(x, y, r)
            coflag = sum(1 for i in common
                         if aligned[a][i][1] and aligned[b][i][1])
            pair = {"pair": [a, b], "n": len(common), "r": round(r, 4),
                    "p_perm": round(p, 4), "coflag_passes": coflag,
                    "flagged": abs(r) >= R_GATE and p < P_GATE}
            result["pairs"].append(pair)
            if pair["flagged"]:
                result["flagged"].append(pair)
    result["pairs"].sort(key=lambda d: -abs(d["r"]))
    result["flagged"].sort(key=lambda d: -abs(d["r"]))
    return result


def format_report(result: dict[str, Any]) -> str:
    """Human-readable correlation report."""
    lines = ["Non-Local Correlation Engine -- pass-aligned channel series"]
    lines.append(f"passes in archive: {result['n_passes']}  "
                 f"channels: {', '.join(result['channels'])}")
    if result["insufficient"]:
        lines.append(f"INSUFFICIENT_N: need >= {MIN_PASSES} passes before "
                     "any pair is claimed.")
        lines.append(result["disclaimer"])
        return "\n".join(lines)
    if result["flagged"]:
        lines.append(f"FLAGGED synchronous pairs (|r| >= {R_GATE}, "
                     f"perm p < {P_GATE}):")
        for f in result["flagged"]:
            lines.append(f"  {f['pair'][0]} <-> {f['pair'][1]}: "
                         f"r={f['r']} p={f['p_perm']} n={f['n']} "
                         f"coflag={f['coflag_passes']}")
    else:
        lines.append("no pair clears the synchrony gate.")
    lines.append(f"pairs tested: {len(result['pairs'])}  "
                 f"constant series excluded: "
                 f"{len(result['excluded_constant'])}")
    for e in result.get("excluded_offline_stale") or []:
        lines.append(f"  excluded from matrix: {e['channel']} "
                     f"({e['reason']}, {e['passes']} passes) -- "
                     f"offline/stale/cache-repeat readings are not "
                     f"live measurements of those passes")
    for f in result["pairs"][:5]:
        lines.append(f"  strongest: {f['pair'][0]} <-> {f['pair'][1]} "
                     f"r={f['r']} p={f['p_perm']} n={f['n']}")
    lines.append("correlation is synchrony, not cause or origin. "
                 + result["disclaimer"])
    return "\n".join(lines)
