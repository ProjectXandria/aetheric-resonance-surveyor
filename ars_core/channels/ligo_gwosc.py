"""LIGO/Virgo/KAGRA gravitational-wave channel (Heimdall Fundamental
Physics Array).

Uses the real public GWOSC event API. The earlier candidate paths
(/api/events/, /api/v1/events/) return HTML in this environment; the
working surface is /eventapi/json/<catalog>/, which returns the event
catalog as JSON.

Honest scope, stated in the reading notes: this channel is an
event-catalog screening input. Strain time series themselves are NOT
downloaded here (multi-GB HDF5 files), and the GWTC catalogs are
snapshots that change only when GWOSC publishes a new catalog -- so
event_count is a slow-moving number, not a real-time strain feed.
A catalog snapshot is not a live detector readout, and the reading
says so.

Offline behaviour: on any failure the reading carries NO catalog data
(event_count None, latest_event None) and offline=True. A failed fetch
never fabricates events.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "ligo_gwosc"
CANDIDATE_URLS = [
    "https://gwosc.org/eventapi/json/GWTC-3-confident/",
    "https://gwosc.org/eventapi/json/GWTC-2.1-confident/",
    "https://gwosc.org/api/events/?format=json",
]
TIMEOUT_S = 15.0
READ_CAP = 500_000


def _fetch_catalog(urls: Optional[list[str]] = None) -> dict[str, Any]:
    """Try GWOSC; return a result dict (live or failed, never fake data)."""
    attempts: list[dict[str, str]] = []
    for url in (urls if urls is not None else CANDIDATE_URLS):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "ars/0.1"})
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                body = resp.read(READ_CAP).decode("utf-8", "replace")
            data = json.loads(body)
            events = data.get("events") if isinstance(data, dict) else None
            if not isinstance(events, dict) or not events:
                attempts.append({"url": url,
                                 "error": "no events dict in response"})
                continue
            latest, latest_gps = None, -1.0
            for ev_id, ev in events.items():
                gps = float(ev.get("GPS", -1)) if isinstance(ev, dict) \
                    else -1.0
                if gps > latest_gps:
                    latest, latest_gps = ev_id, gps
            return {
                "status": "LIVE",
                "url": url,
                "event_count": len(events),
                "latest_event": latest,
                "latest_gps": latest_gps if latest_gps >= 0 else None,
                "offline": False,
            }
        except Exception as exc:  # noqa: BLE001 - record the failure exactly
            attempts.append({"url": url,
                             "error": f"{type(exc).__name__}: {exc}"})
    return {"status": "FAILED", "url": None, "event_count": None,
            "latest_event": None, "latest_gps": None, "offline": True,
            "attempts": attempts}


def collect(urls: Optional[list[str]] = None) -> ChannelReading:
    """Collect the GWOSC catalog snapshot as a channel reading."""
    res = _fetch_catalog(urls)
    if res["status"] == "LIVE":
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"event_count": res["event_count"],
                     "latest_event": res["latest_event"],
                     "latest_gps": res["latest_gps"],
                     "catalog_url": res["url"]},
            anomaly_flag=False,
            notes=("GWOSC event-catalog screening input "
                   f"({res['event_count']} confident events; latest "
                   f"{res['latest_event']}). Catalog snapshot -- strain "
                   "time series are not downloaded by this channel."),
            offline=False)
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics={"event_count": None, "latest_event": None,
                 "latest_gps": None, "attempts": res.get("attempts", [])},
        anomaly_flag=False,
        notes=("GWOSC unreachable; no catalog data in this reading "
               "(no fabrication)."),
        offline=True)
