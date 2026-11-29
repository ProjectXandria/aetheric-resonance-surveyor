"""Internet backbone health channel (Heimdall Digital & Economic
Substrate).

Primary source: RIPEstat public API, no key -- network-info and
bgp-state for a fixed reference prefix (8.8.8.0/24, Google DNS), a
stable, globally routed reference point.

Latency source (fixed 2026-10-30 after the Atlas leg kept timing
out): Globalping, no key -- a real ping measurement from 3 probes
worldwide against the same reference, polled to completion. Fallback:
RIPE Atlas measurement 1001 results (24 h window, 60 s cap -- the
results endpoint answers, but takes ~46 s for a full day window, so
it is a fallback, not the primary). Direct ICMP from this sandbox
is impossible (raw sockets not permitted).

Cache discipline (same pattern as the market channel): latency
results are cached 15 minutes, so the back-to-back loop does not
create a measurement every pass. A total latency failure writes a
short 5-minute negative marker so an outage does not add ~90 s of
retries to every pass. Cached reads are labeled cached.

Offline behaviour: if RIPEstat itself fails, the reading carries no
backbone data (offline=True). Latency failure alone never takes the
channel offline -- it stays live on RIPEstat and claims no latency
numbers it did not measure.
"""

from __future__ import annotations

import datetime
import json
import os
import statistics
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "internet_backbone"
REFERENCE = "8.8.8.8"
RIPESTAT_BASE = "https://stat.ripe.net"
ATLAS_BASE = "https://atlas.ripe.net"
ATLAS_MEASUREMENT_ID = 1001
ATLAS_TIMEOUT_S = 60.0
GLOBALPING_BASE = "https://api.globalping.io"
GLOBALPING_POLL_S = 30.0
TIMEOUT_S = 15.0
CACHE_TTL_S = 900
NEGATIVE_TTL_S = 300
CACHE_PATH = os.path.join(os.path.dirname(__file__), ".backbone_cache.json")
LOSS_FLAG_PCT = 10.0


def _get_json(url: str, timeout: float = TIMEOUT_S) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(1_000_000).decode("utf-8", "replace"))


def _ripestat(ripe_base: str) -> dict[str, Any]:
    info = _get_json(f"{ripe_base}/data/network-info/data.json"
                     f"?resource={REFERENCE}")
    bgp = _get_json(f"{ripe_base}/data/bgp-state/data.json"
                    f"?resource={REFERENCE}")
    if info.get("status") != "ok" or bgp.get("status") != "ok":
        raise RuntimeError("RIPEstat status not ok")
    info_data = info["data"]
    bgp_data = bgp["data"]
    paths = bgp_data.get("bgp_state") or []
    path_lens = [len(p.get("path") or []) for p in paths if p.get("path")]
    return {
        "prefix": info_data.get("prefix"),
        "asns": info_data.get("asns"),
        "nr_routes": bgp_data.get("nr_routes"),
        "paths_seen": len(paths),
        "median_path_len": (statistics.median(path_lens)
                            if path_lens else None),
        "bgp_timestamp": bgp_data.get("timestamp"),
    }


def _aggregate_globalping(results: list[dict[str, Any]]
                          ) -> dict[str, Any]:
    avgs, sent, rcvd = [], 0, 0
    for r in results:
        stats = (r.get("result") or {}).get("stats") or {}
        if stats.get("avg") is not None:
            avgs.append(float(stats["avg"]))
        sent += int(stats.get("total") or 0)
        rcvd += int(stats.get("rcv") or 0)
    if not avgs:
        raise RuntimeError("Globalping returned no probe averages")
    loss = 100.0 * (sent - rcvd) / sent if sent else None
    return {"avg_rtt_ms": round(statistics.mean(avgs), 2),
            "loss_pct": round(loss, 2) if loss is not None else None,
            "n_probes": len(results)}


def _globalping(gp_base: str) -> dict[str, Any]:
    payload = json.dumps({
        "type": "ping", "target": REFERENCE,
        "locations": [{"magic": "world"}], "limit": 3,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{gp_base}/v1/measurements", data=payload,
        headers={"Content-Type": "application/json",
                 "User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        mid = json.loads(resp.read(100_000).decode("utf-8", "replace"))["id"]
    deadline = time.time() + GLOBALPING_POLL_S
    while time.time() < deadline:
        data = _get_json(f"{gp_base}/v1/measurements/{mid}",
                         timeout=TIMEOUT_S)
        if data.get("status") == "finished":
            out = _aggregate_globalping(data.get("results") or [])
            out["source"] = "globalping"
            return out
        time.sleep(2.0)
    raise RuntimeError("Globalping measurement did not finish in time")


def _atlas(atlas_base: str) -> dict[str, Any]:
    now = datetime.datetime.now(datetime.timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%S"
    start = (now - datetime.timedelta(hours=24)).strftime(fmt)
    stop = now.strftime(fmt)
    url = (f"{atlas_base}/api/v2/measurements/{ATLAS_MEASUREMENT_ID}/"
           f"results/?format=json&page_size=20&start={start}&stop={stop}")
    data = _get_json(url, timeout=ATLAS_TIMEOUT_S)
    rows = data.get("results") or []
    if isinstance(data, list):
        rows = data
    sent = sum(int(r.get("sent") or 0) for r in rows)
    rcvd = sum(int(r.get("rcvd") or 0) for r in rows)
    avgs = [float(r["avg"]) for r in rows if r.get("avg") is not None]
    if not rows or not avgs:
        raise RuntimeError("no Atlas results in window")
    loss = (100.0 * (sent - rcvd) / sent) if sent else None
    return {"avg_rtt_ms": round(statistics.mean(avgs), 2),
            "loss_pct": round(loss, 2) if loss is not None else None,
            "n_probes": len(rows), "source": "ripe-atlas"}


def _read_cache(path: str) -> Optional[dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _write_cache(path: str, latency: Optional[dict[str, Any]]) -> None:
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"ts": time.time(), "latency": latency}, fh)
    except Exception:
        pass  # cache failure never fails the channel


def _latency(atlas_base: str, gp_base: str,
             cache_path: str) -> tuple[Optional[dict[str, Any]], str]:
    """Return (latency dict or None, status string)."""
    now = time.time()
    cached = _read_cache(cache_path)
    if cached:
        age = now - float(cached.get("ts", 0))
        lat = cached.get("latency")
        if lat is not None and age < CACHE_TTL_S:
            out = dict(lat)
            out["source"] = f"{lat.get('source')}-cached"
            return out, f"cached {int(age)}s ago"
        if lat is None and age < NEGATIVE_TTL_S:
            return None, "unavailable (retry suppressed 5 min)"
    errors = []
    for fn in ((_globalping, gp_base), (_atlas, atlas_base)):
        try:
            lat = fn[0](fn[1])
            _write_cache(cache_path, lat)
            return lat, "live"
        except Exception as exc:  # noqa: BLE001 - try the next source
            errors.append(f"{fn[0].__name__}: {type(exc).__name__}")
    _write_cache(cache_path, None)
    return None, "unavailable: " + "; ".join(errors)


def collect(ripe_base: str = RIPESTAT_BASE,
            atlas_base: str = ATLAS_BASE,
            gp_base: str = GLOBALPING_BASE,
            cache_path: str = CACHE_PATH) -> ChannelReading:
    """Collect backbone health: RIPEstat + cached latency."""
    try:
        metrics: dict[str, Any] = {"reference": REFERENCE}
        metrics.update(_ripestat(ripe_base))
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"reference": REFERENCE, "error": str(exc)},
            anomaly_flag=False,
            notes="RIPEstat unreachable; no backbone data in this "
                  "reading (no fabrication).",
            offline=True)
    lat, lat_status = _latency(atlas_base, gp_base, cache_path)
    if lat is not None:
        metrics["latency_source"] = lat.get("source")
        metrics["latency_avg_rtt_ms"] = lat.get("avg_rtt_ms")
        metrics["latency_loss_pct"] = lat.get("loss_pct")
        metrics["latency_n_probes"] = lat.get("n_probes")
        loss = lat.get("loss_pct")
        flag = loss is not None and loss > LOSS_FLAG_PCT
        lat_note = (f"latency {lat.get('avg_rtt_ms')} ms avg, "
                    f"loss {loss}% ({lat.get('source')}, "
                    f"{lat_status}).")
    else:
        metrics["latency_source"] = None
        metrics["latency_avg_rtt_ms"] = None
        metrics["latency_loss_pct"] = None
        flag = False
        lat_note = f"latency {lat_status} (no numbers claimed)."
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics=metrics, anomaly_flag=flag,
        notes=f"RIPEstat live: {metrics['prefix']} via "
              f"{metrics['asns']}, {metrics['nr_routes']} routes; "
              f"{lat_note} RIPEstat/Globalping substitute for Kentik "
              "-- NOT Kentik itself.",
        offline=False)
