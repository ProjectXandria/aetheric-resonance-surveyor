"""BGS telluric-current channel (GEO-003, Heimdall Geophysical &
Telluric Array).

VERIFIED FINDING (2026-11-29, probed before this module was written):
there is NO public, machine-readable BGS geo-electric field series.

* BGS publishes geo-electric measurements at Eskdalemuir, Lerwick and
  Hartland ONLY as plots (PNG, 1-second averages on the daily / 6-hour
  plots, 1-minute averages on the monthly plots, updated every 10
  minutes) at
  https://geomag.bgs.ac.uk/data_service/space_weather/geoelectric.html
  -- e.g. https://geomag.bgs.ac.uk/data_service/space_weather/
  geoelectric/esk_daily_py.png . No CSV/JSON/IAGA download is linked.
* The BGS Sensor Data Service (OGC SensorThings, FROST-Server,
  https://sensors.bgs.ac.uk/FROST-Server/v1.1) was queried for
  electric datastreams --
  Datastreams?$filter=substringof('electric',name) -- and returned
  {"value":[]}: zero datastreams. The service carries groundwater /
  barometric / geoenergy sensors, not the observatory electric field.

So this module is a real client against the two verified public BGS
surfaces, not a fabricated endpoint: every pass (1) queries the
SensorThings service for an electric datastream and, if one ever
appears, fetches its latest Observation and reports it live; (2)
checks the Eskdalemuir daily plot PNG is still published (liveness
only -- a PNG carries no numbers and is never parsed as data).
Until BGS publishes a numeric feed, every reading is offline=True
with the named reason. That is the honest state, not a failure of
this client.

BLOCKER (stated, not a failure): a live Ex/Ey (mV/km) series needs
either a numeric BGS geo-electric feed (none exists publicly) or a
data request to BGS (enquiries@bgs.ac.uk). No key is involved -- the
SensorThings service and the plot page are both unauthenticated.

Offline behaviour: no values are ever invented. metrics carry the
probe results (datastream count, plot reachability) so the blocker
is auditable pass by pass.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "bgs_telluric"
SENSORTHINGS_BASE = "https://sensors.bgs.ac.uk/FROST-Server/v1.1"
# Verified 2026-11-29: substringof() is the filter form this FROST
# server accepts (contains() 400s); it returns {"value":[]} today.
ELECTRIC_FILTER = ("Datastreams?$filter=substringof(%27electric%27,name)"
                   "&$top=5&$select=name,description")
PLOT_URL = ("https://geomag.bgs.ac.uk/data_service/space_weather/"
            "geoelectric/esk_daily_py.png")
GEOELECTRIC_PAGE = ("https://geomag.bgs.ac.uk/data_service/space_weather/"
                    "geoelectric.html")
STATIONS = ("eskdalemuir", "lerwick", "hartland")
TIMEOUT_S = 15.0
READ_CAP = 1_000_000


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read(READ_CAP).decode("utf-8", "replace"))


def _plot_reachable(plot_url: str) -> bool:
    """True if the published geo-electric plot PNG still answers."""
    try:
        req = urllib.request.Request(
            plot_url, headers={"User-Agent": "ars/0.1"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return resp.read(8)[:4] == b"\x89PNG"
    except Exception:  # noqa: BLE001 - liveness probe only
        return False


def _latest_observation(stream_id: Any) -> Optional[dict[str, Any]]:
    data = _get_json(
        f"{SENSORTHINGS_BASE}/Datastreams({stream_id})/Observations"
        "?$top=1&$orderby=phenomenonTime desc"
        "&$select=result,phenomenonTime")
    values = data.get("value") if isinstance(data, dict) else None
    if not values:
        return None
    return values[0]


def collect(sensorthings_base: str = SENSORTHINGS_BASE,
            plot_url: str = PLOT_URL) -> ChannelReading:
    """Probe the verified public BGS surfaces for geo-electric data."""
    attempts: list[dict[str, str]] = []
    try:
        data = _get_json(f"{sensorthings_base}/{ELECTRIC_FILTER}")
        streams = data.get("value") if isinstance(data, dict) else None
        if streams:
            first = streams[0]
            obs = _latest_observation(first.get("@iot.id"))
            if obs is not None:
                try:
                    value = float(obs.get("result"))
                except (TypeError, ValueError):
                    value = None
                if value is not None:
                    return ChannelReading(
                        timestamp_utc=utc_now_iso(), channel=CHANNEL,
                        metrics={
                            "datastream": first.get("name"),
                            "latest_value": value,
                            "latest_time": obs.get("phenomenonTime"),
                            "sensorthings_electric_datastreams":
                                len(streams),
                        },
                        anomaly_flag=False,
                        notes=("BGS SensorThings electric datastream "
                               f"'{first.get('name')}' latest value "
                               f"{value} at {obs.get('phenomenonTime')}. "
                               "First numeric BGS geo-electric series "
                               "seen by this channel."),
                        offline=False)
            attempts.append({"url": "sensorthings-observations",
                             "error": "datastream found but no usable "
                                      "latest observation"})
        n_streams = len(streams) if isinstance(streams, list) else 0
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        attempts.append({"url": f"{sensorthings_base}/{ELECTRIC_FILTER}",
                         "error": f"{type(exc).__name__}: {exc}"})
        n_streams = -1
    plot_ok = _plot_reachable(plot_url)
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics={"ex_mv_per_km": None, "ey_mv_per_km": None,
                 "stations": list(STATIONS),
                 "sensorthings_electric_datastreams": n_streams,
                 "plot_png_reachable": plot_ok,
                 "plot_url": plot_url,
                 "geoelectric_page": GEOELECTRIC_PAGE,
                 "attempts": attempts,
                 "error": "no machine-readable BGS geo-electric series "
                          "exists publicly"},
        anomaly_flag=False,
        notes=("BGS geo-electric field is published as plots only "
               "(PNG, updated every 10 min, Eskdalemuir / Lerwick / "
               "Hartland) and the BGS SensorThings service carries "
               f"no electric datastream ({n_streams} found); "
               f"plot PNG reachable: {plot_ok}. No Ex/Ey values in "
               "this reading (no fabrication). BLOCKER: a live "
               "series needs BGS to publish a numeric feed or a "
               "data request to BGS."),
        offline=True)
