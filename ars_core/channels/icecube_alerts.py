"""IceCube neutrino alert channel (Heimdall Fundamental Physics
Array).

Source: the GCN Classic AMON IceCube Gold/Bronze event page, no key
-- an HTML table, most-recent-first, scraped with a regex row
parser. Each event appears twice (Rev 0 preliminary, Rev 1 revised);
the latest event is the first data row.

Honest scope: this is a SCRAPED ALERT LIST, not the real-time
stream. The page updates per notice, so lag is minutes to hours,
and the true real-time JSON (GCN Kafka) needs credentials this
system does not have. The reading reports the latest alert's age so
the lag is visible.

Screening flag (documented, not a tier rule): the latest alert is
GOLD (higher-probability astrophysical) AND less than 24 hours old.
A flag means "a notable external event notice arrived recently",
not an instrument anomaly -- no tier rule references this channel.

Date format on the page is YY/MM/DD (e.g. 26/10/20 = 2026-10-20).

Offline behaviour: if the page cannot be fetched or parsed, the
reading carries no alert data (offline=True). A failed scrape never
fabricates an event.
"""

from __future__ import annotations

import datetime
import html
import re
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "icecube_alerts"
PAGE_URL = "https://gcn.gsfc.nasa.gov/amon_icecube_gold_bronze_events.html"
TIMEOUT_S = 20.0
READ_CAP = 2_000_000
GOLD_FRESH_HOURS = 24.0

_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.I | re.S)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean(cell: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", _TAG_RE.sub(" ", cell))).strip()


def _parse_latest(page: str) -> dict[str, Any]:
    for row in _ROW_RE.findall(page):
        cells = [_clean(c) for c in _CELL_RE.findall(row)]
        # data rows: [RunNum_EventNum, Rev, Date, Time UT, NoticeType,
        #             RA, Dec, Error90, Error50, Energy, Signalness, FAR,
        #             Comments]
        if len(cells) < 12 or cells[0] in ("EVENT", "RunNum_EventNum"):
            continue
        if cells[4] not in ("GOLD", "BRONZE"):
            continue
        try:
            yy, mm, dd = (int(x) for x in cells[2].split("/"))
            event_dt = datetime.datetime(2000 + yy, mm, dd,
                                         tzinfo=datetime.timezone.utc)
            t = cells[3].split(":")
            event_dt = event_dt.replace(hour=int(t[0]), minute=int(t[1]),
                                        second=int(float(t[2])))
            ra = float(cells[5])
            dec = float(cells[6])
        except (ValueError, IndexError):
            continue
        now = datetime.datetime.now(datetime.timezone.utc)
        return {
            "latest_event_id": cells[0],
            "latest_type": cells[4],
            "latest_utc": event_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ra_deg": ra, "dec_deg": dec,
            "signalness": _to_float(cells[10]),
            "far_per_year": _to_float(cells[11]),
            "days_since_latest": round(
                (now - event_dt).total_seconds() / 86400.0, 2),
        }
    raise RuntimeError("no parseable Gold/Bronze data row found")


def _to_float(s: str) -> Optional[float]:
    try:
        return float(s)
    except ValueError:
        return None


def collect(page_url: str = PAGE_URL) -> ChannelReading:
    """Collect the latest IceCube Gold/Bronze alert from the GCN page."""
    try:
        req = urllib.request.Request(page_url,
                                     headers={"User-Agent": "ars/0.1"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            page = resp.read(READ_CAP).decode("utf-8", "replace")
        n_rows = len(_ROW_RE.findall(page))
        metrics = _parse_latest(page)
        metrics["n_rows_parsed"] = n_rows
        fresh_gold = (metrics["latest_type"] == "GOLD"
                      and metrics["days_since_latest"] * 24.0
                      < GOLD_FRESH_HOURS)
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=metrics,
            anomaly_flag=bool(fresh_gold),
            notes=f"GCN Classic HTML scrape: latest {metrics['latest_type']} "
                  f"{metrics['latest_event_id']} "
                  f"({metrics['days_since_latest']} days ago, RA "
                  f"{metrics['ra_deg']}, Dec {metrics['dec_deg']}). "
                  "Scraped page -- a GCN layout change can break parsing; "
                  "this is an alert list, not the real-time stream.",
            offline=False)
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"error": f"{type(exc).__name__}: {exc}"},
            anomaly_flag=False,
            notes="GCN IceCube page unreachable or unparseable; no "
                  "alert data in this reading (no fabrication).",
            offline=True)
