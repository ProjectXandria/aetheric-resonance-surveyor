"""NOAA NCEI weather channel (ATM-001, Heimdall Atmospheric &
Oceanic Array) -- the spec's named weather source.

Endpoint (VERIFIED 2026-11-29 by fetching the NCEI Access Data
Service user documentation): the REST endpoint is
https://www.ncei.noaa.gov/access/services/data/v1 with dataset,
stations, startDate, endDate, dataTypes, format and units as GET
parameters. No API key is required for this service (anonymous;
the separate Climate Data Online API is the one that needs a
token -- this channel does not use it).

Dataset: two attempts, in order, both recorded.
1. ``global-hourly`` (Integrated Surface Database hourly) with
   dataTypes TMP, SLP, WND -- temperature, sea-level pressure and
   wind, the closest NCEI dataset carrying all three. ISD values
   arrive as comma strings with quality codes: TMP "+0123,1" is
   12.3 degC (tenths), SLP "+10132,1" is 1013.2 hPa (tenths),
   WND "270,1,N,0050,1" is direction 270 deg, speed 5.0 m/s
   (tenths). Sentinels 9999 / 99999 mean missing.
2. ``daily-summaries`` (GHCN-Daily, the dataset the NCEI docs use
   in their example: ?dataset=daily-summaries) with TMAX, TMIN,
   PRCP -- temperature + precipitation only, no pressure or wind.
   With units=metric the API returns values already converted
   (degrees C, mm -- e.g. TMAX "15.6" is 15.6 C, verified live
   2026-11-29); no tenths scaling is applied, and raw values are
   kept in metrics so any future format change stays visible.

Stations (same IDs valid in both datasets): USW00094728 New York
Central Park, USW00023174 Los Angeles Intl, USW00014819 Chicago
O'Hare. Window: the 7 days ending yesterday (UTC) -- GHCN-Daily /
ISD carry a 1-3 day ingest lag, so "today" is usually empty and
the window deliberately ends yesterday.

Open-Meteo STAYS as the live weather substitute in the survey;
this channel sits beside it and does not replace it. If NCEI
fails, the reading is offline=True with both attempts recorded;
Open-Meteo is unaffected.

Screening: none -- anomaly_flag is always False by design. These
are station values, not a detection input; they feed no tier rule.
"""

from __future__ import annotations

import datetime
import json
import urllib.parse
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "ncei_weather"
BASE_URL = "https://www.ncei.noaa.gov/access/services/data/v1"
STATIONS: tuple[tuple[str, str], ...] = (
    ("USW00094728", "new_york_central_park"),
    ("USW00023174", "los_angeles_intl"),
    ("USW00014819", "chicago_ohare"),
)
TIMEOUT_S = 20.0
READ_CAP = 2_000_000
WINDOW_DAYS = 7


def _fetch(dataset: str, data_types: str,
           start: str, end: str, base_url: str = BASE_URL
           ) -> list[dict[str, Any]]:
    params = {
        "dataset": dataset,
        "dataTypes": data_types,
        "stations": ",".join(s[0] for s in STATIONS),
        "startDate": start,
        "endDate": end,
        "format": "json",
        "units": "metric",
    }
    url = base_url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        data = json.loads(resp.read(READ_CAP).decode("utf-8", "replace"))
    if not isinstance(data, list):
        raise RuntimeError(f"unexpected NCEI payload shape: "
                           f"{type(data).__name__}")
    return data


def _num(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _isd_field(raw: Any, index: int, scale: float,
               missing: float) -> Optional[float]:
    """One comma-separated ISD field: value at `index`, tenths scaled."""
    if not isinstance(raw, str):
        return None
    parts = raw.split(",")
    if index >= len(parts):
        return None
    value = _num(parts[index])
    if value is None or value == missing:
        return None
    return value * scale


def _parse_hourly(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Latest usable hourly row per station: temp / pressure / wind."""
    names = dict(STATIONS)
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        station = row.get("STATION")
        if station not in names:
            continue
        date = str(row.get("DATE", ""))
        prev = latest.get(station)
        if prev is not None and date <= str(prev.get("date", "")):
            continue
        temp = _isd_field(row.get("TMP"), 0, 0.1, 9999.0)
        slp = _isd_field(row.get("SLP"), 0, 0.1, 99999.0)
        wdir = _isd_field(row.get("WND"), 0, 1.0, 999.0)
        wspd = _isd_field(row.get("WND"), 3, 0.1, 9999.0)
        if temp is None and slp is None and wspd is None:
            continue
        latest[station] = {
            "station": station, "name": names[station], "date": date,
            "temp_c": temp, "pressure_hpa": slp,
            "wind_mps": wspd, "wind_dir_deg": wdir,
            "raw": {"TMP": row.get("TMP"), "SLP": row.get("SLP"),
                    "WND": row.get("WND")},
        }
    return [latest[s] for s in sorted(latest)]


def _parse_daily(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Latest usable daily row per station: TMAX / TMIN / PRCP."""
    names = dict(STATIONS)
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        station = row.get("STATION")
        if station not in names:
            continue
        date = str(row.get("DATE", ""))
        prev = latest.get(station)
        if prev is not None and date <= str(prev.get("date", "")):
            continue
        tmax = _num(row.get("TMAX"))
        tmin = _num(row.get("TMIN"))
        prcp = _num(row.get("PRCP"))
        # With units=metric the API returns converted values (deg C,
        # mm -- verified live 2026-11-29: TMAX "15.6" is 15.6 C, not
        # tenths). -9999 is the missing sentinel.
        tmax = tmax if tmax is not None and tmax != -9999 else None
        tmin = tmin if tmin is not None and tmin != -9999 else None
        prcp = prcp if prcp is not None and prcp != -9999 else None
        if tmax is None and tmin is None and prcp is None:
            continue
        latest[station] = {
            "station": station, "name": names[station], "date": date,
            "tmax_c": tmax, "tmin_c": tmin, "prcp_mm": prcp,
            "raw": {"TMAX": row.get("TMAX"), "TMIN": row.get("TMIN"),
                    "PRCP": row.get("PRCP")},
        }
    return [latest[s] for s in sorted(latest)]


def collect(base_url: str = BASE_URL) -> ChannelReading:
    """Fetch NCEI weather: global-hourly, daily-summaries fallback."""
    today = datetime.datetime.now(datetime.timezone.utc).date()
    end = today - datetime.timedelta(days=1)
    start = end - datetime.timedelta(days=WINDOW_DAYS - 1)
    window = f"{start.isoformat()} to {end.isoformat()}"
    attempts: list[dict[str, str]] = []
    try:
        rows = _fetch("global-hourly", "TMP,SLP,WND",
                      start.isoformat(), end.isoformat(), base_url)
        stations = _parse_hourly(rows)
        if stations:
            temps = [s["temp_c"] for s in stations
                     if s.get("temp_c") is not None]
            return ChannelReading(
                timestamp_utc=utc_now_iso(), channel=CHANNEL,
                metrics={"dataset": "global-hourly",
                         "window": window, "n_rows": len(rows),
                         "stations": stations,
                         "n_stations": len(stations),
                         "temp_c_mean": round(
                             sum(temps) / len(temps), 2) if temps else None,
                         "latency_note": "ISD hourly ingest lags "
                                         "real time by ~1 day"},
                anomaly_flag=False,
                notes=(f"NCEI global-hourly (ISD): {len(stations)} "
                       f"stations, {window}; latest temps "
                       + ", ".join(
                           f"{s['name']} {s.get('temp_c')}C"
                           for s in stations)
                       + ". Open-Meteo stays the live weather "
                         "substitute; this is the spec's NCEI source "
                         "beside it. No screening gate."),
                offline=False)
        attempts.append({"dataset": "global-hourly",
                         "error": "no usable station rows"})
    except Exception as exc:  # noqa: BLE001 - try the daily fallback
        attempts.append({"dataset": "global-hourly",
                         "error": f"{type(exc).__name__}: {exc}"})
    try:
        rows = _fetch("daily-summaries", "TMAX,TMIN,PRCP",
                      start.isoformat(), end.isoformat(), base_url)
        stations = _parse_daily(rows)
        if stations:
            return ChannelReading(
                timestamp_utc=utc_now_iso(), channel=CHANNEL,
                metrics={"dataset": "daily-summaries",
                         "window": window, "n_rows": len(rows),
                         "stations": stations,
                         "n_stations": len(stations),
                         "pressure_hpa": None, "wind_mps": None,
                         "latency_note": "GHCN-Daily ingest lags "
                                         "real time by 1-3 days",
                         "attempts": attempts},
                anomaly_flag=False,
                notes=(f"NCEI daily-summaries (GHCN-Daily fallback; "
                       f"global-hourly yielded nothing: "
                       f"{attempts[0]['error'] if attempts else '?'}): "
                       f"{len(stations)} stations, {window}. "
                       "Temperature + precipitation only -- "
                       "daily summaries carry no pressure or wind. "
                       "Open-Meteo stays the live weather "
                       "substitute. No screening gate."),
                offline=False)
        attempts.append({"dataset": "daily-summaries",
                         "error": "no usable station rows"})
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        attempts.append({"dataset": "daily-summaries",
                         "error": f"{type(exc).__name__}: {exc}"})
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics={"dataset": None, "window": window,
                 "stations": [], "n_stations": 0, "attempts": attempts},
        anomaly_flag=False,
        notes=("NCEI Access Data Service unreachable or empty for "
               "both global-hourly and daily-summaries "
               f"({window}); no weather data in this reading "
               "(no fabrication). Open-Meteo substitute unaffected."),
        offline=True)
