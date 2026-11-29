"""Axiomatic Translation Engine (Heimdall Phase II): the Glyphic
Resonance Report.

The spec maps measured signal properties to the Alexandria Codex's
glyphic grammar:

* Frequency & rhythm  -> temporal glyphs: Hourglass Sigil (cyclic /
  periodic structure), Core Pulse (a stable single rhythm).
* Amplitude & power   -> force glyphs: Burst Glyph (a strong
  excursion), Ascendant Flame (a rising trend).
* Complexity & structure -> structural glyphs: The Lattice (spatial
  regularity), Hexa-Form (multi-harmonic structure).
* Stability & harmony -> stabilizing glyphs: Crystal Node (quiet /
  stable), Harmonic Star (coherent calm synchrony).

This module is a PRESENTATION mapping, and it says so on every
report: each glyph line names the measured property, the value, and
the channel that produced it. A glyph here is a label for a
measurement, not a measurement of a glyph. Nothing in this module
claims the glyphs exist in the data as anything but labels; the
underlying numbers are the readings and the correlation output, and
they are always shown alongside.

Rules (all thresholds reuse the pre-registered tier gates, no new
magic numbers except the documented trend comparison):
* Hourglass <- geometric_resonance temporal flag (periodicity FAP
  below the tier gate).
* Core Pulse <- harmonic_resonance two captures with matching
  fundamentals (+/-2%).
* Burst <- any Tier-1 amplitude excursion (Kp >= 7, X flare or >= 3
  M flares, quake rate z > 3).
* Ascendant Flame <- a channel scalar that ROSE versus the previous
  pass (needs two passes; a single pass cannot show a trend, so the
  glyph is omitted, not guessed).
* Lattice <- geometric_resonance spatial Clark-Evans z > 3.09.
* Hexa-Form <- a harmonic capture with >= 3 harmonics.
* Crystal Node <- the pass has no Tier-1 hits at all.
* Harmonic Star <- the correlation engine flags a synchronous pair
  AND the pass has no Tier-1 hits (coherent calm, not an excursion).
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from . import CALIBRATION_DISCLAIMER
from .channels import ChannelReading
from .correlation import _scalar as _corr_scalar
from .correlation import exclusion_reason
from .tiers import evaluate_tiers


def _by_channel(readings: Sequence[ChannelReading]) -> dict[str, ChannelReading]:
    return {r.channel: r for r in readings}


def glyphs_for_pass(readings: Sequence[ChannelReading],
                    prev_readings: Optional[Sequence[ChannelReading]] = None,
                    correlation: Optional[dict[str, Any]] = None
                    ) -> list[dict[str, Any]]:
    """Map one survey pass (+ optional previous pass + correlation) to
    glyph labels. Each entry: glyph, name, property, value, channel."""
    out: list[dict[str, Any]] = []
    by = _by_channel(readings)

    geo = by.get("geometric_resonance")
    if geo is not None:
        spatial = geo.metrics.get("spatial") or {}
        temporal = geo.metrics.get("temporal") or {}
        if bool(temporal.get("flag")):
            out.append({"glyph": "\u29d6", "name": "Hourglass Sigil",
                        "property": "temporal periodicity (FAP below gate)",
                        "value": temporal.get("fap"),
                        "channel": "geometric_resonance"})
        try:
            z = float(spatial.get("z"))
        except (TypeError, ValueError):
            z = 0.0
        if z > 3.09:
            out.append({"glyph": "\u25c8", "name": "Lattice",
                        "property": "spatial regularity (Clark-Evans z)",
                        "value": round(z, 2),
                        "channel": "geometric_resonance"})

    harm = by.get("harmonic_resonance")
    if harm is not None:
        c1 = harm.metrics.get("capture_1") or {}
        c2 = harm.metrics.get("capture_2") or {}
        f1, f2 = c1.get("fundamental_hz"), c2.get("fundamental_hz")
        if f1 and f2 and abs(f1 - f2) / max(f1, 1e-9) <= 0.02:
            out.append({"glyph": "\u29bf", "name": "Core Pulse",
                        "property": "stable fundamental across captures",
                        "value": f"{f1} Hz",
                        "channel": "harmonic_resonance"})
        for cap in (c1, c2):
            n = cap.get("n_harmonics")
            if isinstance(n, int) and n >= 3:
                out.append({"glyph": "\u2b21", "name": "Hexa-Form",
                            "property": "multi-harmonic structure",
                            "value": f"{n} harmonics",
                            "channel": "harmonic_resonance"})
                break

    # Burst: Tier-1 amplitude excursions, reusing the tier gates.
    verdict = evaluate_tiers(readings)

    def _m(ch: str, key: str) -> Any:
        r = by.get(ch)
        return r.metrics.get(key) if r is not None else None

    burst_map = {
        "t1_geomag_storm_major": ("noaa_geomag", "planetary Kp",
                                  _m("noaa_geomag", "kp_latest")),
        "t1_solar_x": ("noaa_solar", "GOES flare count 24h",
                       f"X={_m('noaa_solar', 'x_flares_24h')} "
                       f"M={_m('noaa_solar', 'm_flares_24h')}"),
        "t1_quake_rate": ("usgs_seismic", "24h event-rate z-score",
                          _m("usgs_seismic", "rate_zscore")),
    }
    for rule_id in verdict.tier1_hits:
        if rule_id in burst_map:
            ch, prop, val = burst_map[rule_id]
            out.append({"glyph": "\u2732", "name": "Burst Glyph",
                        "property": f"amplitude excursion: {prop}",
                        "value": val, "channel": ch})

    # Ascendant Flame: a scalar that rose versus the previous pass.
    # OFFLINE / STALE GUARD (Step 6, same rule as the correlation
    # matrix): a trend is only claimed between two LIVE readings.
    # An offline, stale, or cache-repeat scalar on either side is
    # not a fresh measurement, so the channel is skipped, not
    # compared -- a repeated cached value must not read as a rise.
    if prev_readings is not None:
        prev = _by_channel(prev_readings)
        for ch in ("noaa_geomag", "noaa_solar", "usgs_seismic",
                   "openmeteo_weather", "intermagnet", "market_substrate"):
            if ch in by and ch in prev:
                if exclusion_reason(ch, by[ch].metrics, by[ch].offline) \
                        is not None:
                    continue
                if exclusion_reason(ch, prev[ch].metrics,
                                    prev[ch].offline) is not None:
                    continue
                cur = _corr_scalar(ch, by[ch].metrics)
                old = _corr_scalar(ch, prev[ch].metrics)
                if cur is not None and old is not None and cur > old:
                    out.append({"glyph": "\u25b3", "name": "Ascendant Flame",
                                "property": f"rising trend in {ch} scalar",
                                "value": f"{old} -> {cur}",
                                "channel": ch})

    if not verdict.tier1_hits:
        out.append({"glyph": "\u27e1", "name": "Crystal Node",
                    "property": "no Tier-1 excursion in this pass",
                    "value": "quiet", "channel": "survey"})
    if correlation and correlation.get("flagged") and \
            not verdict.tier1_hits:
        f = correlation["flagged"][0]
        out.append({"glyph": "\u2736", "name": "Harmonic Star",
                    "property": "coherent calm synchrony (flagged pair, "
                               "no excursion)",
                    "value": f"{f['pair'][0]} <-> {f['pair'][1]} "
                             f"r={f['r']}",
                    "channel": "correlation"})
    return out


def format_glyphic_report(glyphs: Sequence[dict[str, Any]]) -> str:
    """Render the Glyphic Resonance Report."""
    lines = ["Glyphic Resonance Report -- labels for measured properties"]
    if not glyphs:
        lines.append("(no glyph conditions met in this pass)")
    for g in glyphs:
        lines.append(f"  {g['glyph']} {g['name']}: {g['property']} = "
                     f"{g['value']} [{g['channel']}]")
    lines.append("Glyphs are a presentation mapping of the measurements "
                 "above, not measurements themselves. "
                 + CALIBRATION_DISCLAIMER)
    return "\n".join(lines)
