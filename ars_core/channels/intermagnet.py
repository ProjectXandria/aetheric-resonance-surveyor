"""INTERMAGNET station magnetometer channel (Heimdall Geophysical &
Telluric Array).

Primary source: the BGS HAPI server (Edinburgh GIN), no key --
1-minute X/Y/Z/F variation data for station BOU (Boulder, an
INTERMAGNET station) and, as a second station on the same code
path, NGK (Niemegk). Fallback: the USGS geomag web service for the
same station and elements (US stations only, so NGK has HAPI only).
This is the spec's station-magnetometer array: higher resolution
and local where the existing noaa_geomag channel reports only the
planetary Kp index. ESK (Eskdalemuir) is skipped: its best-avail
series lags the trailing window (HAPI 1405 on the probe).

Window: the last 60 minutes inside the source's valid range (HAPI
best-avail lags real time, so the window is anchored to the
server-reported stopDate, not to now). The reported scalar is the
total-field range over that hour, a direct measure of geomagnetic
activity at the station.

Screening gate (documented, not a tier rule): F range > 100 nT over
the hour flags the channel. Quiet mid-latitude hours typically vary
by tens of nT; storms by hundreds. A flag means "the station field
moved unusually in the last hour", nothing about causes.

Offline behaviour: if both sources fail, the reading carries no
field data (offline=True). A failed fetch never fabricates
nanoteslas.
"""

from __future__ import annotations

import datetime
import json
import math
import statistics
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "intermagnet"
STATION = "BOU"
HAPI_BASE = "https://imag-data.bgs.ac.uk"
USGS_BASE = "https://geomag.usgs.gov"
TIMEOUT_S = 15.0
WINDOW_MIN = 60
F_RANGE_FLAG_NT = 100.0


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read(1_000_000).decode("utf-8", "replace"))


FILL = 99990.0  # INTERMAGNET missing-value sentinel is 99999.0


def _f_series_from_xyzf(x: list, y: list,
                        z: list, f: Optional[list]
                        ) -> list[float]:
    if f:
        return [float(v) for v in f
                if v is not None and abs(float(v)) < FILL]
    out = []
    for a, b, c in zip(x, y, z):
        if a is None or b is None or c is None:
            continue
        if abs(float(a)) >= FILL or abs(float(b)) >= FILL \
                or abs(float(c)) >= FILL:
            continue
        out.append(math.sqrt(float(a) ** 2 + float(b) ** 2 + float(c) ** 2))
    return out


def _parse_hapi_time(s: str) -> datetime.datetime:
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _hapi(hapi_base: str, tmin: str, tmax: str,
          station: str) -> dict[str, Any]:
    # best-avail lags real time (embargo/processing): a trailing-hour
    # window returns HAPI 1405 "time outside valid range". Ask the
    # server for the dataset's valid range first, then take the last
    # 60 minutes inside it. Fall back to windows ending 3h/6h back
    # if the info call itself fails.
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    station_id = station.lower()
    windows = []
    try:
        info = _get_json(f"{hapi_base}/GIN_V1/hapi/info"
                         f"?id={station_id}/best-avail/PT1M/xyzf")
        stop = _parse_hapi_time(info["stopDate"])
        windows.append(((stop - datetime.timedelta(minutes=WINDOW_MIN))
                        .strftime(fmt), stop.strftime(fmt)))
    except Exception:
        pass  # noqa: BLE001 - fall back to lagged windows below
    now = datetime.datetime.now(datetime.timezone.utc)
    for lag_h in (3, 6):
        end = now - datetime.timedelta(hours=lag_h)
        windows.append(((end - datetime.timedelta(minutes=WINDOW_MIN))
                        .strftime(fmt), end.strftime(fmt)))
    last_err: Exception | None = None
    for wmin, wmax in windows:
        try:
            url = (f"{hapi_base}/GIN_V1/hapi/data"
                   f"?id={station_id}/best-avail/PT1M/xyzf&time.min={wmin}"
                   f"&time.max={wmax}&format=json")
            data = _get_json(url)
            rows = data.get("data") or []
            if not rows:
                raise RuntimeError("HAPI returned no rows")
            xs, ys, zs, fs = [], [], [], []
            for row in rows:
                xyz = row[1] if len(row) > 1 else []
                if len(xyz) != 3:
                    continue
                xs.append(xyz[0])
                ys.append(xyz[1])
                zs.append(xyz[2])
                fs.append(row[2] if len(row) > 2 else None)
            f_series = _f_series_from_xyzf(xs, ys, zs, fs)
            if len(f_series) < 30:
                # Window mostly fill values (data not yet published):
                # step back rather than reporting sentinel statistics.
                raise RuntimeError(
                    f"only {len(f_series)} valid rows in window")
            return f_series, "BGS HAPI best-avail", f"{wmin} to {wmax}"
        except Exception as exc:  # noqa: BLE001 - try the next window
            last_err = exc
    raise RuntimeError(f"HAPI windows exhausted: {last_err}")


def _summarize(f_series: list[float], source: str,
               station: str) -> dict[str, Any]:
    return {
        "station": station, "source": source,
        "n_rows": len(f_series),
        "f_latest_nt": round(f_series[-1], 2),
        "f_mean_nt": round(statistics.mean(f_series), 2),
        "f_std_nt": round(statistics.pstdev(f_series), 2)
        if len(f_series) > 1 else 0.0,
        "f_range_nt": round(max(f_series) - min(f_series), 2),
    }


def _usgs(usgs_base: str, tmin: str, tmax: str,
         station: str) -> dict[str, Any]:
    url = (f"{usgs_base}/ws/data/?id={station}&starttime={tmin}"
           f"&endtime={tmax}&elements=X,Y,Z,F&type=variation&format=json")
    data = _get_json(url)
    by_id: dict[str, list] = {}
    for entry in data.get("values") or []:
        by_id[entry.get("id")] = entry.get("values") or []
    f_series = _f_series_from_xyzf(by_id.get("X", []), by_id.get("Y", []),
                                   by_id.get("Z", []),
                                   by_id.get("F") or None)
    if not f_series:
        raise RuntimeError("USGS response had no usable field values")
    return f_series, "USGS geomag variation", "trailing hour"


def fetch_f_series(hapi_base: str = HAPI_BASE,
                   usgs_base: str = USGS_BASE,
                   station: str = STATION
                   ) -> tuple[list[float], str, str]:
    """Return (F series in nT, source label, window label).

    Shared by this channel and the telluric proxy, so both derive
    from the same measured series. Raises on total failure.
    """
    now = datetime.datetime.now(datetime.timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    tmax = now.strftime(fmt)
    tmin = (now - datetime.timedelta(minutes=WINDOW_MIN)).strftime(fmt)
    errors = []
    for fn, base in ((_hapi, hapi_base), (_usgs, usgs_base)):
        try:
            return fn(base, tmin, tmax, station)
        except Exception as exc:  # noqa: BLE001 - try the next source
            errors.append(f"{fn.__name__}: {type(exc).__name__}")
    raise RuntimeError("intermagnet sources exhausted: "
                       + "; ".join(errors))


def collect(hapi_base: str = HAPI_BASE,
            usgs_base: str = USGS_BASE,
            station: str = STATION) -> ChannelReading:
    """Collect trailing-hour station field data, HAPI then USGS.

    ``station`` defaults to BOU (channel ``intermagnet``, behaviour
    unchanged); any other station reports as its own channel, e.g.
    NGK -> ``intermagnet_ngk``.
    """
    channel = CHANNEL if station == STATION \
        else f"{CHANNEL}_{station.lower()}"
    try:
        f_series, source, window = fetch_f_series(hapi_base, usgs_base,
                                                  station)
        metrics = _summarize(f_series, source, station)
        metrics["window"] = window
        flag = metrics["f_range_nt"] > F_RANGE_FLAG_NT
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=channel,
            metrics=metrics, anomaly_flag=flag,
            notes=f"{source}: {metrics['n_rows']} 1-min "
                  f"rows, F range {metrics['f_range_nt']} nT "
                  f"({window}).",
            offline=False)
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=channel,
            metrics={"station": station,
                     "errors": [f"{type(exc).__name__}: {exc}"]},
            anomaly_flag=False,
            notes="HAPI and USGS both unreachable; no field data in "
                  "this reading (no fabrication).",
            offline=True)
