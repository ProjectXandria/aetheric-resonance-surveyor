"""NMDB neutron monitor channel (Oulu cosmic-ray background).

Source: the NMDB NEST ASCII export for station OULU (Sodankyla
Geophysical Observatory, University of Oulu), no key -- 1-minute
efficiency-corrected neutron count rates in counts/s, trailing 24 h.
The ASCII block is wrapped in an HTML page, so the parser scans for
``YYYY-MM-DD HH:MM:SS;value`` rows anywhere in the response (the
query needs ``formchk=1`` and ``yunits=0`` or values come back as a
relative scale instead of counts/s).

The reported statistic is a z-score of the last hour's mean count
rate against the trailing day's 1-minute distribution: the hourly
mean is compared with the 24-hour mean, scaled by the standard
error of a 60-sample mean. Cosmic-ray count rates wander by a few
percent on quiet days (solar modulation, pressure effects); a
Forbush decrease or ground-level enhancement moves the hourly mean
by several counts/s.

Screening gate (documented, not a tier rule): |z| > 4 flags the
channel. A flag means "the Oulu count rate moved unusually against
its own trailing day", nothing about causes.

Offline behaviour: falls back to a bundled fixture (the last 150
real 1-minute rows from the 2026-11-13 probe, labelled offline).
A failed fetch never fabricates counts.
"""

from __future__ import annotations

import math
import os
import re
import statistics
import urllib.request
from typing import Any

from . import ChannelReading, utc_now_iso

CHANNEL = "nmdb_oulu"
STATION = "OULU"
NMDB_URL = ("https://www.nmdb.eu/nest/draw_graph.php?formchk=1"
            "&stations[]=OULU&output=ascii&tabchoice=ori"
            "&dtype=corr_for_efficiency&date_choice=last&last_days=1"
            "&last_label=days_label&yunits=0")
TIMEOUT_S = 15.0
Z_FLAG = 4.0
HOUR_MIN = 60

_ROW_RE = re.compile(
    r"(?m)^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2});\s*(-?[\d.]+)\s*$")

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "nmdb_oulu_fixture.txt")


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return resp.read(1_000_000).decode("utf-8", "replace")


def parse_rows(text: str) -> list[tuple[str, float]]:
    """Parse (timestamp, counts/s) rows out of the NMDB HTML wrapper."""
    rows = [(ts, float(val)) for ts, val in _ROW_RE.findall(text)]
    rows.sort(key=lambda r: r[0])
    return rows


def _load_fixture() -> list[tuple[str, float]]:
    with open(_FIXTURE, "r", encoding="utf-8") as fh:
        return parse_rows(fh.read())


def summarize(rows: list[tuple[str, float]]) -> tuple[dict[str, Any], bool]:
    """Screening statistics for a trailing-24h row list.

    Returns (metrics, flag). Raises on too few rows.
    """
    if len(rows) < HOUR_MIN:
        raise RuntimeError(f"only {len(rows)} NMDB rows (need >="
                           f" {HOUR_MIN})")
    values = [v for _, v in rows]
    hour_values = [v for _, v in rows[-HOUR_MIN:]]
    mean_all = statistics.mean(values)
    std_all = statistics.pstdev(values) if len(values) > 1 else 0.0
    mean_hour = statistics.mean(hour_values)
    se = std_all / math.sqrt(len(hour_values)) if std_all > 0 else 0.0
    z = (mean_hour - mean_all) / se if se > 0 else 0.0
    metrics = {
        "station": STATION,
        "n_rows": len(rows),
        "latest_time_utc": rows[-1][0],
        "latest_counts_per_s": round(rows[-1][1], 3),
        "mean_24h_counts_per_s": round(mean_all, 3),
        "std_24h_counts_per_s": round(std_all, 3),
        "mean_last_hour_counts_per_s": round(mean_hour, 3),
        "z_last_hour_vs_24h": round(z, 2),
        "z_threshold": Z_FLAG,
    }
    return metrics, abs(z) > Z_FLAG


def collect(nmdb_url: str = NMDB_URL) -> ChannelReading:
    """Collect the trailing-24h Oulu count-rate series."""
    offline = False
    note = ""
    try:
        rows = parse_rows(_fetch_text(nmdb_url))
        if len(rows) < HOUR_MIN:
            raise RuntimeError(f"only {len(rows)} NMDB rows parsed")
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        rows = _load_fixture()
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    metrics, flag = summarize(rows)
    if flag:
        note = (note + " " if note else "") + (
            f"Oulu hourly mean z={metrics['z_last_hour_vs_24h']} "
            f"vs trailing day (|z| > {Z_FLAG})")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
