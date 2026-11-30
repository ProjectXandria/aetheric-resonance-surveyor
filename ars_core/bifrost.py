"""Bifrost: emergent event detection & classification (Heimdall
Phase III).

Pipeline per the spec: the Heimdall-Scan baseline is established,
the monitor watches for deviations, and upon detecting an anomaly
the event is classified using the Codex and reported as a Glyphic
Resonance Report. The doc names two classes:

* Convergence Node (◬): a sudden global coherence spike -- many
  channels flagging together, or a flagged cross-channel synchrony
  pair. Rule here: >= 3 distinct channels anomaly_flag=True in one
  pass, OR a flagged correlation pair over the archive.
* Collapse Glyph (📉): a rapid destabilization -- a sharp excursion
  in a stability scalar. Rule here: S&P daily move <= -3%, OR the
  station field range spiking past its 100 nT screening gate.

A pass can carry both signatures; both are listed when they fire.
Otherwise the pass is Unclassified -- which is the honest default,
not a failure. Every class line names the measured features that
triggered it, and the classification is screening-level: it says
what pattern the measurements match, not what caused it.
"""

from __future__ import annotations

from typing import Any, Optional

from . import CALIBRATION_DISCLAIMER
from .channels import ChannelReading

CONVERGENCE_MIN_CHANNELS = 3
COLLAPSE_SPX_PCT = -3.0
COLLAPSE_F_RANGE_NT = 100.0


def classify(readings: list[ChannelReading],
             correlation: Optional[dict[str, Any]] = None
             ) -> dict[str, Any]:
    """Classify one pass into the doc's Bifrost classes."""
    by = {r.channel: r for r in readings}
    flagged = [r.channel for r in readings if r.anomaly_flag]
    classes = []

    conv_features = []
    if len(flagged) >= CONVERGENCE_MIN_CHANNELS:
        conv_features.append(f"{len(flagged)} channels flagged: "
                             f"{', '.join(sorted(flagged))}")
    flagged_pairs = []
    if correlation and not correlation.get("insufficient"):
        flagged_pairs = correlation.get("flagged") or []
        if flagged_pairs:
            top = flagged_pairs[0]
            conv_features.append(
                f"flagged synchrony: {' + '.join(top['pair'])} "
                f"r={top['r']}, p={top.get('p', top.get('p_perm'))}")
    if conv_features:
        classes.append({"class": "Convergence Node", "glyph": "◬",
                        "meaning": "sudden global coherence spike",
                        "features": conv_features})

    col_features = []
    mkt = by.get("market_substrate")
    if mkt is not None:
        chg = mkt.metrics.get("spx_change_pct")
        if chg is not None and chg <= COLLAPSE_SPX_PCT:
            col_features.append(f"S&P daily move {chg:.2f}%")
    mag = by.get("intermagnet")
    if mag is not None:
        fr = mag.metrics.get("f_range_nt")
        if fr is not None and fr > COLLAPSE_F_RANGE_NT:
            col_features.append(f"station F range {fr} nT")
    if col_features:
        classes.append({"class": "Collapse Glyph", "glyph": "📉",
                        "meaning": "rapid destabilization",
                        "features": col_features})

    return {"flagged_channels": sorted(flagged), "classes": classes}


def format_report(result: dict[str, Any]) -> str:
    lines = ["Bifrost classification -- screening level"]
    if not result["classes"]:
        lines.append("Unclassified: no Convergence or Collapse "
                     "signature in this pass.")
    for c in result["classes"]:
        lines.append(f"  {c['glyph']} {c['class']}: {c['meaning']}")
        for f in c["features"]:
            lines.append(f"    - {f}")
    lines.append("Classification names measured patterns; it does not "
                 "establish cause or origin. " + CALIBRATION_DISCLAIMER)
    return "\n".join(lines)
