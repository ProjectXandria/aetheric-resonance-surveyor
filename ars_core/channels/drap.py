"""NOAA SWPC D-RAP (D-region absorption) channel.

Source: the SWPC D-RAP global-frequencies text product, no key --
a tabular grid of highest-affected HF frequencies (MHz) by
latitude/longitude, refreshed about every 10 minutes, with a
``Product Valid At`` timestamp in the header. The table lists 90
latitude rows (89 N to 89 S) against 90 longitudes. A value of 0.0
means no absorption at that cell; higher values mean the D-region
is absorbing HF up to that frequency.

The reported statistic is the maximum highest-affected frequency
over the whole grid, with the mean and the count of non-zero cells
for context.

Screening gate (documented, not a tier rule): maximum HAF >= 10 MHz
flags the channel. The 2026-11-13 probe's grid peaked at 4.9 MHz
(quiet polar background of ~2-5 MHz, mid-latitudes 0.0), so 10 MHz
sits about 2x above the observed quiet maximum. A flag means "the
ionosphere is absorbing HF unusually strongly somewhere on the
globe", nothing about causes.

Offline behaviour: falls back to a bundled fixture (real probe
header plus six latitude rows, labelled offline). A failed fetch
never fabricates absorption values.
"""

from __future__ import annotations

import os
import re
import statistics
import urllib.request
from typing import Any

from . import ChannelReading, utc_now_iso

CHANNEL = "drap"
DRAP_URL = ("https://services.swpc.noaa.gov/text/"
            "drap_global_frequencies.txt")
TIMEOUT_S = 15.0
HAF_FLAG_MHZ = 10.0

_ROW_RE = re.compile(r"^\s*(-?\d+)\s*\|\s*(.*)$")
_VALID_RE = re.compile(r"Product Valid At\s*:\s*(.+?)\s*$")

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "drap_fixture.txt")


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return resp.read(1_000_000).decode("utf-8", "replace")


def parse_drap(text: str) -> dict[str, Any]:
    """Parse a D-RAP tabular-values file into grid statistics.

    Returns {valid_at, n_lat_rows, n_cells, max_haf_mhz,
    mean_haf_mhz, n_nonzero, lat_of_max_mhz}. Raises on no data rows.
    """
    valid_at = None
    values: list[float] = []
    lat_of_max: float | None = None
    max_haf = 0.0
    n_rows = 0
    for line in text.splitlines():
        m = _VALID_RE.search(line)
        if m:
            valid_at = m.group(1)
            continue
        m = _ROW_RE.match(line)
        if not m:
            continue
        try:
            row_vals = [float(v) for v in m.group(2).split()]
        except ValueError:
            continue
        if not row_vals:
            continue
        n_rows += 1
        row_max = max(row_vals)
        if row_max > max_haf:
            max_haf = row_max
            lat_of_max = float(m.group(1))
        values.extend(row_vals)
    if not values:
        raise RuntimeError("no D-RAP data rows parsed")
    return {
        "valid_at": valid_at,
        "n_lat_rows": n_rows,
        "n_cells": len(values),
        "max_haf_mhz": round(max_haf, 2),
        "mean_haf_mhz": round(statistics.mean(values), 3),
        "n_nonzero": sum(1 for v in values if v > 0),
        "lat_of_max": lat_of_max,
    }


def _load_fixture() -> str:
    with open(_FIXTURE, "r", encoding="utf-8") as fh:
        return fh.read()


def summarize(text: str) -> tuple[dict[str, Any], bool]:
    """Screening statistics for one D-RAP file. Returns (metrics, flag)."""
    metrics = parse_drap(text)
    metrics["haf_threshold_mhz"] = HAF_FLAG_MHZ
    return metrics, metrics["max_haf_mhz"] >= HAF_FLAG_MHZ


def collect(drap_url: str = DRAP_URL) -> ChannelReading:
    """Collect the latest D-RAP global-frequencies table."""
    offline = False
    note = ""
    try:
        text = _fetch_text(drap_url)
        metrics, flag = summarize(text)
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        metrics, flag = summarize(_load_fixture())
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    if flag:
        note = (note + " " if note else "") + (
            f"max HAF {metrics['max_haf_mhz']} MHz >= "
            f"{HAF_FLAG_MHZ} MHz")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
