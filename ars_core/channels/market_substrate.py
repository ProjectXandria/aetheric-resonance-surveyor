"""Market substrate channel (Heimdall Digital & Economic Substrate).

Source: unofficial Yahoo Finance chart API, no key, with a browser
User-Agent. It is unofficial and rate-limits aggressively, and it is
fragile to upstream changes (endpoint/field renames break the fetch
with no notice) -- the source swap to an official keyed API (e.g.
Alpha Vantage) is a separate, user-level decision needing an API key
and is NOT made here.

Cache discipline (honest labelling): a fresh cache hit (within the
15-minute TTL, the rate-limit guard for back-to-back passes) is
labeled cached and offline=False; a live fetch is labeled live.
When the live fetch FAILS, the reading reports offline=True even if
a stale cache exists -- stale cached quotes may still be carried in
metrics, but only marked stale (metrics["stale"]=True plus the cache
age) with notes saying so, never presented as live. Only a total
miss (no live data, no cache) also goes offline=True, with no values
at all. Cached values are real past quotes, never invented ones.

Honest scope: two index quotes (S&P 500, VIX) sampled occasionally.
This is a market-sentiment snapshot, not high-frequency trading
data -- the spec's HFT feed is not available keyless, and this
channel does not pretend to be it.

Screening gates (documented, not tier rules): VIX >= 30 (elevated
fear) or |S&P daily move| >= 3% flags the channel. A flag means
"the snapshot crossed a screening gate", nothing about causes.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "market_substrate"
CHART_BASE = "https://query1.finance.yahoo.com"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
TIMEOUT_S = 15.0
CACHE_TTL_S = 900
CACHE_PATH = os.path.join(os.path.dirname(__file__), ".market_cache.json")
VIX_FLAG = 30.0
SPX_MOVE_FLAG_PCT = 3.0


def _fetch_quote(symbol: str, chart_base: str) -> dict[str, float]:
    req = urllib.request.Request(
        f"{chart_base}/v8/finance/chart/{symbol}",
        headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        data = json.loads(resp.read(500_000).decode("utf-8", "replace"))
    meta = data["chart"]["result"][0]["meta"]
    price = float(meta["regularMarketPrice"])
    prev = meta.get("chartPreviousClose")
    change_pct = (100.0 * (price - float(prev)) / float(prev)) \
        if prev else None
    return {"price": price, "change_pct": change_pct}


def _read_cache(path: str) -> Optional[dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _write_cache(path: str, metrics: dict[str, Any]) -> None:
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"ts": time.time(), "metrics": metrics}, fh)
    except Exception:
        pass  # cache failure never fails the channel


def _age_str(age_s: int) -> str:
    """Human-readable cache age, e.g. 45s or 17m 30s."""
    if age_s < 60:
        return f"{age_s}s"
    return f"{age_s // 60}m {age_s % 60}s"


def collect(chart_base: str = CHART_BASE,
            cache_path: str = CACHE_PATH) -> ChannelReading:
    """Collect the market snapshot, with cache discipline."""
    now = time.time()
    cached = _read_cache(cache_path)
    if cached and now - float(cached.get("ts", 0)) < CACHE_TTL_S:
        m = dict(cached["metrics"])
        m["source"] = "cached"
        age = int(now - float(cached["ts"]))
        flag = bool(m.get("vix", 0.0) >= VIX_FLAG or
                    abs(m.get("spx_change_pct") or 0.0) >= SPX_MOVE_FLAG_PCT)
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=m,
            anomaly_flag=flag,
            notes=f"cached {age}s ago (Yahoo rate-limit guard); "
                  f"S&P {m.get('spx_price')}, VIX {m.get('vix')}.",
            offline=False)
    try:
        spx = _fetch_quote("%5EGSPC", chart_base)
        vix = _fetch_quote("%5EVIX", chart_base)
        metrics: dict[str, Any] = {
            "spx_price": spx["price"], "spx_change_pct": spx["change_pct"],
            "vix": vix["price"], "vix_change_pct": vix["change_pct"],
            "source": "live",
        }
        _write_cache(cache_path, metrics)
        flag = bool(vix["price"] >= VIX_FLAG or
                    abs(spx["change_pct"] or 0.0) >= SPX_MOVE_FLAG_PCT)
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=metrics,
            anomaly_flag=flag,
            notes=f"Yahoo live (unofficial): S&P {spx['price']} "
                  f"({spx['change_pct']:+.2f}%), VIX {vix['price']}.",
            offline=False)
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        if cached:
            # STALE-CACHE FIX: a failed live fetch is offline, full stop.
            # The cached quotes may still ride along, but only marked
            # stale (metrics["stale"]=True + cache age) -- they must
            # never again be reported as a live, not-offline reading.
            age = int(now - float(cached.get("ts", 0)))
            m = dict(cached["metrics"])
            m["source"] = "stale-cache"
            m["stale"] = True
            m["cache_age_s"] = age
            flag = bool(m.get("vix", 0.0) >= VIX_FLAG or
                        abs(m.get("spx_change_pct") or 0.0)
                        >= SPX_MOVE_FLAG_PCT)
            return ChannelReading(
                timestamp_utc=utc_now_iso(), channel=CHANNEL, metrics=m,
                anomaly_flag=flag,
                notes=f"live fetch failed ({type(exc).__name__}); "
                      f"stale cache, last live fetch {_age_str(age)} ago "
                      f"-- offline. Unofficial Yahoo Finance source; "
                      "values are stale, not live.",
                offline=True)
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"error": str(exc)}, anomaly_flag=False,
            notes="Unofficial Yahoo Finance unreachable and no cache; "
                  "no market data in this reading (no fabrication).",
            offline=True)
