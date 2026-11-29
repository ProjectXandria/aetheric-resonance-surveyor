"""NOAA SWPC real-time solar wind magnetometer channel (RTSW, 1-min).

Source: the SWPC RTSW 1-minute IMF JSON feed, no key -- a rolling
~24 h list of 1-minute interplanetary magnetic field records
(Bt, Bx/By/Bz in GSE and GSM, nT), about 1.6 MB per fetch. The
feed is newest-first, so the channel never ingests the whole file
into the reading: it fetches only the leading ~96 KB of the
response and parses just the newest few flat ``time_tag`` records
out of that head.

The reported statistics are the latest total field Bt and the
GSM Bz component, with the mean GSM Bz over the last three records
for context. Southward (negative) Bz is the component that couples
solar wind energy into the magnetosphere.

Screening gate (documented, not a tier rule): GSM Bz <= -10 nT or
Bt >= 20 nT flags the channel. The 2026-11-13 probe's ~24 h window
spanned Bt <= 5.91 nT and Bz (GSM) >= -3.52 nT, so both thresholds
sit well above the observed quiet range. A flag means "the
interplanetary field at L1 is unusually strong or southward",
nothing about causes.

Offline behaviour: falls back to a bundled fixture (three real
1-minute records from the 2026-11-13 probe, labelled offline). A
failed fetch never fabricates field values.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import urllib.request
from typing import Any

from . import ChannelReading, utc_now_iso

CHANNEL = "rtsw_mag"
RTSW_URL = "https://services.swpc.noaa.gov/json/rtsw/rtsw_mag_1m.json"
TIMEOUT_S = 15.0
BZ_FLAG_NT = -10.0
BT_FLAG_NT = 20.0
HEAD_BYTES = 96_000
CHUNK_BYTES = 65_536

# Flat JSON objects only (the RTSW records have no nested objects).
_OBJ_RE = re.compile(r"\{[^{}]*\"time_tag\"\s*:\s*\"[^\"]+\"[^{}]*\}")

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "rtsw_mag_fixture.json")


def _fetch_head_text(url: str) -> str:
    """Fetch only the leading bytes of a response, as text.

    The RTSW feed is newest-first, so the newest records live at
    the head; the remaining ~1.5 MB of older minutes is never read.
    """
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        head = b""
        while len(head) < HEAD_BYTES:
            chunk = resp.read(min(CHUNK_BYTES, HEAD_BYTES - len(head)))
            if not chunk:
                break
            head += chunk
    return head.decode("utf-8", "replace")


def parse_head_records(text: str) -> list[dict[str, Any]]:
    """Parse the newest few flat time_tag records out of a JSON head."""
    records = []
    for match in _OBJ_RE.finditer(text):
        try:
            records.append(json.loads(match.group(0)))
        except (json.JSONDecodeError, ValueError):
            continue
    records.sort(key=lambda r: str(r.get("time_tag", "")))
    return records[-3:]


def _load_fixture() -> list[dict[str, Any]]:
    with open(_FIXTURE, "r", encoding="utf-8") as fh:
        records = json.load(fh)
    records.sort(key=lambda r: str(r.get("time_tag", "")))
    return records[-3:]


def summarize(records: list[dict[str, Any]]) -> tuple[dict[str, Any], bool]:
    """Screening statistics for the latest RTSW records.

    Returns (metrics, flag). Raises when no record carries Bt/Bz.
    """
    usable = [r for r in records
              if r.get("bt") is not None and r.get("bz_gsm") is not None]
    if not usable:
        raise RuntimeError("no RTSW records with Bt/Bz")
    latest_tag = max(str(r.get("time_tag")) for r in usable)
    # The feed carries several spacecraft (SOLAR1, ACE, ...) per
    # minute; average the tied records at the latest minute rather
    # than picking one spacecraft arbitrarily.
    group = [r for r in usable if str(r.get("time_tag")) == latest_tag]
    sources = sorted({str(r.get("source")) for r in group})
    metrics = {
        "latest_time_tag": latest_tag,
        "source": "+".join(sources),
        "n_records": len(usable),
        "bt_nt": round(statistics.mean(float(r["bt"]) for r in group), 2),
        "bz_gsm_nt": round(statistics.mean(float(r["bz_gsm"])
                                           for r in group), 2),
        "bz_gse_nt": (round(statistics.mean(float(r["bz_gse"])
                                            for r in group
                                            if r.get("bz_gse") is not None), 2)
                      if any(r.get("bz_gse") is not None for r in group)
                      else None),
        "bz_gsm_mean_last3_nt": round(
            statistics.mean(float(r["bz_gsm"]) for r in usable), 2),
        "bz_threshold_nt": BZ_FLAG_NT,
        "bt_threshold_nt": BT_FLAG_NT,
    }
    flag = (metrics["bz_gsm_nt"] <= BZ_FLAG_NT
            or metrics["bt_nt"] >= BT_FLAG_NT)
    return metrics, flag


def collect(rtsw_url: str = RTSW_URL) -> ChannelReading:
    """Collect the latest RTSW 1-minute IMF records (head only)."""
    offline = False
    note = ""
    try:
        records = parse_head_records(_fetch_head_text(rtsw_url))
        metrics, flag = summarize(records)
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        metrics, flag = summarize(_load_fixture())
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    if flag:
        note = (note + " " if note else "") + (
            f"Bt {metrics['bt_nt']} nT / Bz(GSM) "
            f"{metrics['bz_gsm_nt']} nT crossed threshold")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
