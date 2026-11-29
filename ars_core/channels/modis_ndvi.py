"""MODIS vegetation channel (Heimdall Biological & Anthropic Systems).

Source: ORNL DAAC MODIS subset API, no key -- 16-day MOD13Q1 NDVI
composites at three biome reference points (Amazon rainforest, US
Great Plains, Siberian taiga). The mean across the points is the
channel's screening scalar.

Honest scope, stated in the notes: this is a POINT SAMPLE, not a
global vegetation census, and it lags reality by weeks -- the
composites are 16-day means published ~46 days behind the present
at probe time. A slow, lagged sample is what the public feed offers;
the channel reports the composite date and the lag alongside every
value so the lag is never hidden.

Retry discipline: requesting a window past the latest published
composite returns HTTP 400 "No data available". The channel steps
the window back 32 days at a time (3 attempts) instead of failing
on the first 400.

No flag: NDVI has a strong seasonal cycle, and this channel has no
seasonal baseline yet, so it never flags. It is a screening input
only; a flag would need a same-season baseline (future work).

Offline behaviour: if all points fail, the reading carries no NDVI
data (offline=True). Partial points are reported with the working
subset named.
"""

from __future__ import annotations

import datetime
import json
import urllib.parse
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "modis_ndvi"
API_BASE = "https://modis.ornl.gov"
BAND = "250m_16_days_NDVI"
TIMEOUT_S = 15.0
POINTS = [
    {"name": "amazon", "lat": -3.4653, "lon": -62.2159},
    {"name": "great_plains", "lat": 39.0, "lon": -105.0},
    {"name": "siberian_taiga", "lat": 62.0, "lon": 129.0},
]


def _modis_date(d: datetime.date) -> str:
    return f"A{d.year}{d.timetuple().tm_yday:03d}"


def _fetch_point(api_base: str, lat: float, lon: float,
                 today: datetime.date) -> dict[str, Any]:
    """Latest composite for one point, stepping the window back on 400s."""
    for backoff_days in (0, 32, 64):
        end = today - datetime.timedelta(days=backoff_days)
        start = end - datetime.timedelta(days=96)
        params = {
            "latitude": lat, "longitude": lon, "band": BAND,
            "startDate": _modis_date(start), "endDate": _modis_date(end),
            "kmAboveBelow": 0, "kmLeftRight": 0,
        }
        url = f"{api_base}/rst/api/v1/MOD13Q1/subset?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                data = json.loads(resp.read(500_000).decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code == 400 and backoff_days < 64:
                continue
            raise
        records = data.get("subset") or []
        if not records:
            raise RuntimeError("no MODIS records in window")
        scale = float(data.get("scale", 0.0001))
        last = records[-1]
        raw = (last.get("data") or [None])[0]
        if raw is None:
            raise RuntimeError("latest composite has no data value")
        cal = last.get("calendar_date", "")
        try:
            comp = datetime.date.fromisoformat(cal)
            lag = (today - comp).days
        except ValueError:
            comp, lag = None, None
        return {"ndvi": round(float(raw) * scale, 4),
                "composite_date": cal, "lag_days": lag}
    raise RuntimeError("MODIS window stepping exhausted")


def collect(api_base: str = API_BASE) -> ChannelReading:
    """Collect NDVI at the biome reference points."""
    today = datetime.date.today()
    points = []
    errors = []
    for p in POINTS:
        try:
            rec = _fetch_point(api_base, p["lat"], p["lon"], today)
            points.append({"name": p["name"], "lat": p["lat"],
                           "lon": p["lon"], **rec})
        except Exception as exc:  # noqa: BLE001 - per-point failure
            errors.append(f"{p['name']}: {type(exc).__name__}")
    if not points:
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"errors": errors}, anomaly_flag=False,
            notes="ORNL DAAC unreachable for all points; no NDVI data "
                  "in this reading (no fabrication).",
            offline=True)
    mean_ndvi = round(sum(p["ndvi"] for p in points) / len(points), 4)
    max_lag = max((p["lag_days"] for p in points
                   if p["lag_days"] is not None), default=None)
    metrics: dict[str, Any] = {"ndvi_mean": mean_ndvi, "points": points,
                               "max_lag_days": max_lag}
    if errors:
        metrics["errors"] = errors
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=metrics,
        anomaly_flag=False,
        notes=f"MODIS NDVI mean {mean_ndvi} over {len(points)}/"
              f"{len(POINTS)} biome points; composite lag up to "
              f"{max_lag} days (16-day means, lagged feed). Slow "
              "biosphere baseline only -- anomaly_flag is always False "
              "by design, not an event detector; feeds no tier input.",
        offline=False)
