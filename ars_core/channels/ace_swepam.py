"""NOAA SWPC ACE SWEPAM solar wind plasma channel (1-hour).

Source: the SWPC ACE SWEPAM 1-hour JSON feed, no key -- a light
(~70 KB) list of hourly solar wind plasma records: density
(cm^-3), speed (km/s), temperature (K), plus a data-quality flag.
The list is newest-first; the channel takes the record with the
latest time_tag and reports its plasma values.

Screening gate (documented, not a tier rule): speed >= 800 km/s
or density >= 20 cm^-3 flags the channel. The 2026-11-13 probe's
~24-day file peaked at 772 km/s and 16.2 cm^-3, so both thresholds
sit above the observed recent range. A flag means "the solar wind
at L1 is unusually fast or dense", nothing about causes.

Offline behaviour: falls back to a bundled fixture (three real
hourly records from the 2026-11-13 probe, labelled offline). A
failed fetch never fabricates plasma values.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

from . import ChannelReading, utc_now_iso

CHANNEL = "ace_swepam"
ACE_URL = ("https://services.swpc.noaa.gov/json/ace/swepam/"
           "ace_swepam_1h.json")
TIMEOUT_S = 15.0
SPEED_FLAG_KMS = 800.0
DENS_FLAG_CM3 = 20.0

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "ace_swepam_fixture.json")


def _fetch_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read(1_000_000).decode("utf-8", "replace"))


def latest_record(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Newest record by time_tag, skipping entries with no plasma data."""
    usable = [r for r in records if isinstance(r, dict)
              and r.get("time_tag") is not None
              and (r.get("speed") is not None
                   or r.get("dens") is not None)]
    if not usable:
        raise RuntimeError("no ACE SWEPAM records with plasma data")
    return max(usable, key=lambda r: str(r["time_tag"]))


def _load_fixture() -> dict[str, Any]:
    with open(_FIXTURE, "r", encoding="utf-8") as fh:
        return latest_record(json.load(fh))


def summarize(record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Screening statistics for one ACE SWEPAM record.

    Returns (metrics, flag). Raises when speed and density are both
    missing.
    """
    speed = record.get("speed")
    dens = record.get("dens")
    if speed is None and dens is None:
        raise RuntimeError("ACE record has neither speed nor density")
    metrics = {
        "latest_time_tag": str(record.get("time_tag")),
        "dsflag": record.get("dsflag"),
        "speed_kms": (round(float(speed), 1)
                      if speed is not None else None),
        "density_cm3": (round(float(dens), 3)
                        if dens is not None else None),
        "temperature_k": (round(float(record["temperature"]), 0)
                          if record.get("temperature") is not None
                          else None),
        "speed_threshold_kms": SPEED_FLAG_KMS,
        "density_threshold_cm3": DENS_FLAG_CM3,
    }
    flag = ((speed is not None and float(speed) >= SPEED_FLAG_KMS)
            or (dens is not None and float(dens) >= DENS_FLAG_CM3))
    return metrics, flag


def collect(ace_url: str = ACE_URL) -> ChannelReading:
    """Collect the latest ACE SWEPAM hourly plasma record."""
    offline = False
    note = ""
    try:
        record = latest_record(_fetch_json(ace_url))
        metrics, flag = summarize(record)
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        metrics, flag = summarize(_load_fixture())
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    if flag:
        note = (note + " " if note else "") + (
            f"speed {metrics['speed_kms']} km/s / density "
            f"{metrics['density_cm3']} cm^-3 crossed threshold")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
