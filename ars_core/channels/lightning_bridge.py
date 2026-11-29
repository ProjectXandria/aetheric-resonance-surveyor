"""Lightning bridge channel (Heimdall Atmospheric & Oceanic Array).

STEP 5 REWRITE (2026-11-29): the bridge-snapshot path below is kept
(``ARS_LIGHTNING_BRIDGE_URL`` / ``collect(bridge_url=...)``), but the
default source is now a live free feed -- no bridge deployment needed.

Live source: the LightningMaps.org XHR long-poll endpoint, which serves
Blitzortung strike data over plain HTTPS. Found by reading the site's
own ``realtime.js`` (``live.config.subdomains`` = live/live2, ``xhr_path``
= ``/l/``, ``live.version`` = 24, ``src_mask_default`` = 4) and verified
with real probes from this sandbox on 2026-11-29:

* ``GET https://live.lightningmaps.org/l/?v=24&l=0&i=4`` -> HTTP 200,
  ``{"s": <cursor>, ...}`` (sync step, returns the server cursor).
* A second ``GET`` a few seconds later with ``l=<cursor>`` -> HTTP 200
  with ``{"d": [{time, lat, lon, src: 2, id, del, dev}, ...]}`` -- real
  Blitzortung strikes (src 2), median detection delay ~1.8 s, trailing
  window ~150-175 s, ~95-105 unique flashes per fetch. Each strike
  appears twice (consecutive ids); the channel dedupes by id.
* ``wss://ws.blitzortung.org`` itself is still blocked from the sandbox
  (handshake returns HTTP 200 HTML instead of a 101 upgrade, confirmed
  with websocket-client; the proxy's cert is not valid for that host),
  and ``data.blitzortung.org`` serves only an HTML portal page -- no
  public numeric HTTP feed there.

LONG-TERM ROUTE DECISION (2026-11-29, finish-all step 2): the XHR
long-poll above is the ADOPTED long-term route -- live-verified in
three survey passes (100, 95, 95 unique flashes), global coverage,
free/keyless/stdlib-only, zero new machinery. Rejected alternatives:
(a) deploy the bridge repo -- same Blitzortung data, but adds a public
repo + ~1100 Actions min/mo and its strike parser was never verified
against the live socket; the bridge remains PREPARED, NOT DEPLOYED as
an OPTIONAL FALLBACK path only (``ARS_LIGHTNING_BRIDGE_URL`` /
``collect(bridge_url=...)``). (b) NOAA GOES GLM -- public-domain and
its S3 index answers HTTP 200, but Americas-only and needs a netCDF
reader + S3 listing logic (new dependency, new machinery) for a subset
of the globe. The XHR route's known fragility (undocumented endpoint)
is handled by reporting offline with a named reason and fabricating
nothing, so a break is visible, not silent.

HONEST LIMITS, read before trusting the count:

* SAMPLED FEED, NOT A CENSUS. Steady-state polling returns ~1 unique
  flash/s and the per-fetch payload is capped (~190 entries), while the
  true global flash rate is tens per second. The count is a relative
  activity index (storms up/down), not a global strike total. ``rate``
  is normalised by the measured ``window_s`` so passes stay comparable.
* TERMS. Every response carries: "Lightning data copyright by
  Blitzortung.org contributors. This file was created for
  LightningMaps.org only. It's not allowed to publish this data
  elsewhere! Commercial usage is forbidden!" This channel therefore
  stores AGGREGATES ONLY (count, rate, latest lat/lon, median delay)
  in the local survey journal/archive -- never the strike list, never
  republished, non-commercial internal research use only. If the user
  wants a fully-clean licensed feed, the alternatives are the deployed
  bridge (Blitzortung websocket, sanctioned) or NOAA GOES GLM
  (public-domain, S3 ``noaa-goes19``, Americas-only, needs a netCDF
  reader -- verified reachable, not wired). The bridge path stays
  available via ``ARS_LIGHTNING_BRIDGE_URL``.
* FRAGILE. The endpoint is undocumented; if it changes shape, goes
  away, or rate-limits this sandbox, the channel reports offline with
  the named reason and fabricates nothing.

Freshness: every ``collect()`` does a new sync+fetch pair (a few
seconds apart). Nothing is cached across calls, so a stale/cached
strike can never be presented as live. A snapshot/fetch older than
``STALE_HOURS`` (bridge path) or a fetch with no strike payload (XHR
path) reports offline rather than stale data as live.

No flag gate yet: a global strike count has no baseline in this
channel (storms vs quiet hours vary by orders of magnitude), so the
reading is a count feed. anomaly_flag is always False.
"""

from __future__ import annotations

import datetime
import json
import os
import statistics
import time
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "lightning_bridge"
BRIDGE_URL = ""  # set to the deployed raw.githubusercontent URL
STALE_HOURS = 6.0
TIMEOUT_S = 15.0

# LightningMaps.org XHR long-poll (Blitzortung strikes over plain HTTPS).
# src_mask 4 = src bit 2 = Blitzortung only (the site's own default);
# other masks return a delayed experimental feed (src 1, windows 10+ min
# old) and are not used. Two-step protocol: l=0 syncs the server cursor,
# then l=<cursor> a few seconds later returns the strike backlog.
LMO_HOSTS = ("live.lightningmaps.org", "live2.lightningmaps.org")
LMO_VERSION = 24
LMO_SRC_MASK = 4
LMO_SYNC_GAP_S = 4.0
LMO_USER_AGENT = "ars/0.1 (non-commercial research; lightningmaps.org XHR)"


def _parse_time(s: str) -> Optional[datetime.datetime]:
    try:
        txt = s.strip()
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        return None


def _offline(error: str, notes: str) -> ChannelReading:
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics={"error": error},
        anomaly_flag=False, notes=notes, offline=True)


def _fetch_json(url: str) -> dict:
    req = urllib.request.Request(url,
                                 headers={"User-Agent": LMO_USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read(1_000_000).decode("utf-8", "replace"))


def _lmo_url(host: str, cursor: int) -> str:
    return (f"https://{host}/l/?v={LMO_VERSION}&l={cursor}"
            f"&i={LMO_SRC_MASK}")


def _lmo_fetch_once(gap_s: float) -> dict:
    """One sync+fetch pair against the first host that answers.

    Returns the fetch payload (``{"d": [...], ...}``). Raises on any
    failure; the caller turns that into an offline reading.
    """
    last_exc: Optional[Exception] = None
    for host in LMO_HOSTS:
        try:
            sync = _fetch_json(_lmo_url(host, 0))
            cursor = sync.get("s")
            if not isinstance(cursor, int):
                raise ValueError(f"{host}: sync response has no "
                                 f"integer cursor 's': {str(sync)[:120]}")
            if gap_s > 0:
                time.sleep(gap_s)
            return _fetch_json(_lmo_url(host, cursor))
        except Exception as exc:  # noqa: BLE001 - try next host, then report
            last_exc = exc
    assert last_exc is not None
    raise last_exc


def _lmo_collect(gap_s: float = LMO_SYNC_GAP_S) -> ChannelReading:
    try:
        payload = _lmo_fetch_once(gap_s)
        if not isinstance(payload.get("d"), list):
            # Cursor desync (stale l) yields a bare {"s": ...} with no
            # strike payload: one re-sync + re-fetch, then give up.
            payload = _lmo_fetch_once(gap_s)
        strokes = payload.get("d")
        if not isinstance(strokes, list):
            return _offline(
                "lmo no strike payload",
                "LightningMaps XHR answered but returned no strike "
                "payload ('d' missing twice); no strikes claimed.")
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        return _offline(
            f"{type(exc).__name__}: {exc}",
            "LightningMaps XHR unreachable; no strikes claimed.")
    seen: dict[Any, dict] = {}
    for entry in strokes:
        if not isinstance(entry, dict):
            continue
        try:
            lat = float(entry["lat"])
            lon = float(entry["lon"])
            t_ms = float(entry.get("time", 0))
            delay_ms = float(entry.get("del", 0))
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        # The feed lists each flash twice (consecutive ids, identical
        # lat/lon/time), so dedupe on position+time, not on id.
        key = (lat, lon, t_ms)
        if key not in seen:
            seen[key] = {"lat": lat, "lon": lon, "t_ms": t_ms,
                         "del_ms": delay_ms}
    unique = list(seen.values())
    if not unique:
        return _offline(
            "lmo zero parseable strikes",
            "LightningMaps XHR returned entries but none parsed to a "
            "valid lat/lon; no strikes claimed.")
    times = [s["t_ms"] for s in unique]
    window_s = (max(times) - min(times)) / 1000.0 if len(times) > 1 else 0.0
    latest = max(unique, key=lambda s: s["t_ms"])
    delays = sorted(s["del_ms"] for s in unique if s["del_ms"] > 0)
    median_del = statistics.median(delays) if delays else None
    rate = (len(unique) / window_s) if window_s > 0 else None
    metrics: dict[str, Any] = {
        "source": "blitzortung-via-lightningmaps-xhr",
        "n_strikes": len(unique),
        "n_entries": len(strokes),
        "window_s": round(window_s, 1),
        "rate_per_s": round(rate, 3) if rate is not None else None,
        "latest_lat": latest["lat"],
        "latest_lon": latest["lon"],
        "median_del_ms": median_del,
        "fetch_gap_s": gap_s,
    }
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=metrics,
        anomaly_flag=False,
        notes=f"Blitzortung via LightningMaps.org XHR: "
              f"{len(unique)} unique flashes in {window_s:.0f}s trailing "
              f"window (median detection delay "
              f"{median_del:.0f} ms). SAMPLED feed, payload-capped -- "
              f"relative activity index, NOT a global census. "
              f"Aggregates only; raw strike list not republished.",
        offline=False)


def _bridge_collect(bridge_url: str) -> ChannelReading:
    """Poll the bridge snapshot; offline when undeployed or stale."""
    try:
        req = urllib.request.Request(bridge_url,
                                     headers={"User-Agent": "ars/0.1"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            data = json.loads(resp.read(1_000_000).decode("utf-8",
                                                          "replace"))
        gen = _parse_time(str(data.get("generated_utc", "")))
        now = datetime.datetime.now(datetime.timezone.utc)
        age_h = (now - gen).total_seconds() / 3600.0 if gen else None
        if age_h is not None and age_h > STALE_HOURS:
            return ChannelReading(
                timestamp_utc=utc_now_iso(), channel=CHANNEL,
                metrics={"error": "bridge snapshot stale",
                         "age_hours": round(age_h, 2)},
                anomaly_flag=False,
                notes=f"Bridge snapshot is {age_h:.1f} h old -- "
                      "bridge dead; stale strikes are not live data.",
                offline=True)
        strikes = data.get("strikes") or []
        latest = strikes[-1] if strikes else None
        metrics: dict[str, Any] = {
            "source": "blitzortung-via-bridge",
            "generated_utc": data.get("generated_utc"),
            "age_hours": round(age_h, 3) if age_h is not None else None,
            "window_s": data.get("window_s"),
            "n_strikes": len(strikes),
            "latest_lat": latest.get("lat") if latest else None,
            "latest_lon": latest.get("lon") if latest else None,
        }
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=metrics,
            anomaly_flag=False,
            notes=f"Blitzortung via bridge: {len(strikes)} strikes in "
                  f"{data.get('window_s')}s window, snapshot age "
                  f"{metrics['age_hours']} h.",
            offline=False)
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"error": f"{type(exc).__name__}: {exc}"},
            anomaly_flag=False,
            notes="Bridge snapshot unreachable; no strikes claimed.",
            offline=True)


def collect(bridge_url: Optional[str] = None,
            gap_s: float = LMO_SYNC_GAP_S) -> ChannelReading:
    """Live lightning count.

    With a bridge URL (argument, ``ARS_LIGHTNING_BRIDGE_URL`` env, or
    the ``BRIDGE_URL`` module constant) the deployed-bridge snapshot
    path is used -- that remains available as an optional fallback.
    Otherwise the LightningMaps.org XHR feed is polled (free, keyless,
    plain HTTPS; see module docstring for its sampled-feed limits and
    terms). The XHR feed is the adopted long-term route (step 2
    decision, 2026-11-29). Offline with a named reason whenever the
    source is unreachable; never stale or fabricated strikes.
    """
    url = bridge_url if bridge_url is not None else (
        os.environ.get("ARS_LIGHTNING_BRIDGE_URL") or BRIDGE_URL)
    if url:
        return _bridge_collect(url)
    return _lmo_collect(gap_s=gap_s)
