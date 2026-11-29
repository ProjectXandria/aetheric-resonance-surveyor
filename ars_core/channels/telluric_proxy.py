"""Telluric proxy channel (Heimdall Geophysical & Telluric Array).

There is no public raw telluric-current time-series feed: the SWPC
geoelectric product is a modeled map, not a series, and no other
open feed was found. What exists is the magnetometer series -- and
by Faraday's law, geoelectric variation tracks the TIME DERIVATIVE
of the magnetic field. So this channel DERIVES a telluric proxy
from the same measured BOU total-field series the intermagnet
channel reports: the per-minute |dF/dt| statistics.

This is labeled DERIVED on every reading. It is not a telluric
measurement, and it must never be described as one. A direct
telluric sensor feed would replace it; until then, dF/dt is the
honest available stand-in for the spec's telluric slot, because it
is computed from measured data with the derivation stated, not
modeled or invented.

Screening gate (documented, not a tier rule): max |dF/dt| > 20
nT/min flags the channel. Quiet mid-latitude hours run a few
nT/min; storms run into the tens.

Offline behaviour: if the magnetometer series is unavailable, this
channel is offline too (it derives from that series and has no
independent source). A failed derivation never fabricates values.
"""

from __future__ import annotations

import statistics
from typing import Any

from . import ChannelReading, utc_now_iso
from .intermagnet import fetch_f_series

CHANNEL = "telluric_proxy"
DFDT_FLAG_NT_PER_MIN = 20.0


def collect() -> ChannelReading:
    """Derive dF/dt statistics from the BOU field series."""
    try:
        series, source, window = fetch_f_series()
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"error": f"{type(exc).__name__}: {exc}"},
            anomaly_flag=False,
            notes="Magnetometer series unavailable, so the derived "
                  "telluric proxy cannot be computed (no fabrication).",
            offline=True)
    diffs = [abs(b - a) for a, b in zip(series, series[1:])]
    if not diffs:
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"error": "series too short for derivative"},
            anomaly_flag=False,
            notes="Magnetometer series too short to derive dF/dt.",
            offline=True)
    metrics: dict[str, Any] = {
        "derived_from": source,
        "window": window,
        "n_samples": len(series),
        "max_abs_dF_dt_nT_per_min": round(max(diffs), 2),
        "mean_abs_dF_dt_nT_per_min": round(statistics.mean(diffs), 2),
    }
    flag = metrics["max_abs_dF_dt_nT_per_min"] > DFDT_FLAG_NT_PER_MIN
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=metrics,
        anomaly_flag=flag,
        notes=f"DERIVED from {source} F series ({window}): max "
              f"|dF/dt| {metrics['max_abs_dF_dt_nT_per_min']} nT/min, "
              f"mean {metrics['mean_abs_dF_dt_nT_per_min']} nT/min. "
              "Proxy for geoelectric variation, NOT a direct "
              "telluric measurement.",
        offline=False)
