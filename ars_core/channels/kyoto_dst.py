"""Kyoto WDC real-time (quicklook) Dst index channel.

Source: the World Data Center for Geomagnetism, Kyoto -- the
month-to-date fixed-format Dst file, no key, hourly values in nT.
Dst measures the equatorial ring current; it is genuinely distinct
from the planetary Kp index the existing noaa_geomag channel
reports. Each line is fixed-width: a 16-character header
(``DST`` + YYMM + ``*`` + DD + 2-character data type, ``RR`` for
real-time/quicklook) followed by 26 four-character fields -- a
leading field, 24 hourly values, and the daily mean. Missing hours
are 9999. ``RR`` values are quicklook and can be revised in the
final Dst; the reading records that provisional status.

Screening gate (documented, not a tier rule): latest Dst <= -50 nT
flags the channel. -50 nT is the conventional moderate-storm level
(NOAA G1-class disturbance begins around Dst -50 nT). A flag means
"the ring-current index reached storm level in the latest hour",
nothing about causes.

Offline behaviour: falls back to a bundled fixture (five real
day-lines from the 2026-11-13 probe, including an all-9999 day to
exercise missing-value handling, labelled offline). A failed fetch
never fabricates nanoteslas.
"""

from __future__ import annotations

import datetime
import os
import urllib.request
from typing import Any

from . import ChannelReading, utc_now_iso

CHANNEL = "kyoto_dst"
TIMEOUT_S = 15.0
DST_FLAG_NT = -50.0
MISSING = 9999.0

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "kyoto_dst_fixture.txt")


def _dst_url(now: datetime.datetime) -> str:
    yyyymm = now.strftime("%Y%m")
    yy_mm = now.strftime("%y%m")
    return ("https://wdc.kugi.kyoto-u.ac.jp/dst_realtime/"
            f"{yyyymm}/dst{yy_mm}.for.request")


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return resp.read(1_000_000).decode("utf-8", "replace")


def parse_dst(text: str) -> list[dict[str, Any]]:
    """Parse the fixed-format month file into per-hour records.

    Each record: {year, month, day, hour, dst_nt, kind} where kind
    is the 2-character data type (``RR`` = real-time/quicklook).
    Missing hours (9999) are skipped, not zero-filled.
    """
    out: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.startswith("DST") or len(line) < 16 + 26 * 4:
            continue
        header = line[:16]
        try:
            year = 2000 + int(header[3:5])
            month = int(header[5:7])
            day = int(header[8:10])
        except ValueError:
            continue
        kind = header[10:12]
        rest = line[16:16 + 26 * 4]
        fields = [rest[i:i + 4] for i in range(0, len(rest), 4)]
        try:
            values = [float(f) for f in fields[1:25]]
        except ValueError:
            continue
        for hour, value in enumerate(values):
            if abs(value) >= MISSING:
                continue
            out.append({"year": year, "month": month, "day": day,
                        "hour": hour, "dst_nt": value, "kind": kind})
    out.sort(key=lambda r: (r["year"], r["month"], r["day"], r["hour"]))
    return out


def _load_fixture() -> list[dict[str, Any]]:
    with open(_FIXTURE, "r", encoding="utf-8") as fh:
        return parse_dst(fh.read())


def summarize(records: list[dict[str, Any]]) -> tuple[dict[str, Any], bool]:
    """Screening statistics for parsed Dst records.

    Returns (metrics, flag). Raises when no usable hour exists.
    """
    if not records:
        raise RuntimeError("no usable Dst hours parsed")
    latest = records[-1]
    latest_dt = datetime.datetime(latest["year"], latest["month"],
                                  latest["day"], latest["hour"],
                                  tzinfo=datetime.timezone.utc)
    dst_min = min(r["dst_nt"] for r in records)
    metrics = {
        "latest_dst_nt": latest["dst_nt"],
        "latest_time_utc": latest_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dst_min_month_nt": dst_min,
        "n_hours": len(records),
        "kind": latest["kind"],
        "provisional": latest["kind"] == "RR",
        "flag_threshold_nt": DST_FLAG_NT,
    }
    return metrics, latest["dst_nt"] <= DST_FLAG_NT


def collect(now: datetime.datetime | None = None,
            dst_url: str | None = None) -> ChannelReading:
    """Collect the latest hourly Dst value for the current month."""
    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    if dst_url is None:
        dst_url = _dst_url(now)
    offline = False
    note = ""
    try:
        records = parse_dst(_fetch_text(dst_url))
        if not records:
            raise RuntimeError("no usable Dst hours parsed")
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        records = _load_fixture()
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    metrics, flag = summarize(records)
    if flag:
        note = (note + " " if note else "") + (
            f"Dst {metrics['latest_dst_nt']} nT <= "
            f"{DST_FLAG_NT} nT (storm level)")
    if metrics["provisional"]:
        note = (note + " " if note else "") + "quicklook (RR) values; " \
            "revisable in final Dst"
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
