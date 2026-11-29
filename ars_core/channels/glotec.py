"""NOAA SWPC GloTEC global TEC channel.

Source: the SWPC GloTEC 2-D urgent GeoJSON product, no key -- a
5,184-point global grid of total electron content (TECU) plus
anomaly, hmF2, NmF2 and a quality flag, refreshed every 10 minutes.
The collect polls the small index (a rolling ~31-day list of
{url, time_tag} entries) and fetches only the newest file. The
grid file is ~2.5 MB, so this channel fetches at most once per
survey run and never more often than the survey itself runs; do
not call it in a tight loop.

The reported statistics are the global median TEC, the maximum
absolute TEC anomaly over the grid, and the share of grid points
carrying a non-zero quality flag.

Screening gate (documented, not a tier rule): maximum |anomaly|
> 50 TECU flags the channel. The 2026-11-13 probe's quiet-day grid
peaked at 37.07 TECU of |anomaly| (p99 17.65 TECU), so 50 TECU sits
above the observed quiet background. A flag means "the global TEC
grid shows an unusually large local deviation", nothing about
causes.

Offline behaviour: falls back to a bundled fixture (a 6-point
hand-trimmed grid with real probe values, labelled offline). A
failed fetch never fabricates TEC values.
"""

from __future__ import annotations

import json
import os
import statistics
import urllib.request
from typing import Any

from . import ChannelReading, utc_now_iso

CHANNEL = "glotec"
INDEX_URL = ("https://services.swpc.noaa.gov/products/glotec/"
             "geojson_2d_urt.json")
BASE_URL = "https://services.swpc.noaa.gov"
TIMEOUT_S = 15.0
ANOMALY_FLAG_TECU = 50.0

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "glotec_fixture.json")


def _fetch_json(url: str, max_bytes: int) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read(max_bytes).decode("utf-8", "replace"))


def _newest_entry(index: list[dict[str, Any]]) -> dict[str, Any]:
    entries = [e for e in index
               if isinstance(e, dict) and e.get("url")
               and e.get("time_tag")]
    if not entries:
        raise RuntimeError("GloTEC index had no usable entries")
    return max(entries, key=lambda e: str(e["time_tag"]))


def parse_grid(grid: dict[str, Any]) -> dict[str, Any]:
    """Summarize a GloTEC GeoJSON grid into screening statistics."""
    features = grid.get("features") or []
    tecs, anomalies = [], []
    n_flagged = 0
    for feat in features:
        props = (feat or {}).get("properties") or {}
        try:
            tec = float(props["tec"])
            anomaly = float(props["anomaly"])
        except (KeyError, TypeError, ValueError):
            continue
        tecs.append(tec)
        anomalies.append(anomaly)
        if props.get("quality_flag"):
            n_flagged += 1
    if len(tecs) < 3:
        raise RuntimeError(f"only {len(tecs)} usable GloTEC grid points")
    abs_anom = sorted(abs(a) for a in anomalies)
    p99 = abs_anom[min(len(abs_anom) - 1, int(0.99 * len(abs_anom)))]
    return {
        "time_tag": grid.get("time_tag"),
        "n_points": len(tecs),
        "tec_median_tecu": round(statistics.median(tecs), 2),
        "tec_mean_tecu": round(statistics.mean(tecs), 2),
        "tec_max_tecu": round(max(tecs), 2),
        "anomaly_max_abs_tecu": round(max(abs_anom), 2),
        "anomaly_p99_abs_tecu": round(p99, 2),
        "n_quality_flagged": n_flagged,
        "quality_flagged_fraction": round(n_flagged / len(tecs), 3),
    }


def _load_fixture() -> dict[str, Any]:
    with open(_FIXTURE, "r", encoding="utf-8") as fh:
        return json.load(fh)


def summarize(grid: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Screening statistics for one GloTEC grid. Returns (metrics, flag)."""
    metrics = parse_grid(grid)
    metrics["anomaly_threshold_tecu"] = ANOMALY_FLAG_TECU
    return metrics, metrics["anomaly_max_abs_tecu"] > ANOMALY_FLAG_TECU


def collect(index_url: str = INDEX_URL,
            base_url: str = BASE_URL) -> ChannelReading:
    """Poll the GloTEC index, fetch the newest grid once, summarize."""
    offline = False
    note = ""
    try:
        index = _fetch_json(index_url, 2_000_000)
        entry = _newest_entry(index)
        url = entry["url"]
        if url.startswith("/"):
            url = base_url.rstrip("/") + url
        grid = _fetch_json(url, 8_000_000)
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        grid = _load_fixture()
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    metrics, flag = summarize(grid)
    if flag:
        note = (note + " " if note else "") + (
            f"max |TEC anomaly| {metrics['anomaly_max_abs_tecu']} TECU "
            f"> {ANOMALY_FLAG_TECU} TECU")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
