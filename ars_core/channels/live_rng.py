"""Live randomness channel (Heimdall Digital & Economic Substrate
/ Fundamental Physics adjacency).

There is NO live programmatic GCP endpoint: the network's daily
archives end ~2025-10-30, the Dot page is dead Flash, and the
observer/realtime pages carry no data endpoints. What DOES exist
live, no key, is public randomness infrastructure: the NIST
Randomness Beacon (a fresh 512-bit pulse every 60 s, chained and
timestamped) and the drand network (public randomness rounds).

This channel reads one of those feeds -- NIST primary, drand
fallback -- and scores the pulse for uniformity: the fraction of
1-bits against the 0.5 expectation, as a z-score. A uniform random
source sits near z=0; |z| > 4 flags the reading (a screening gate
for non-randomness, not a claim about what caused it).

STALENESS GATE (data-honesty, not detection): a pulse is only a
live reading if its timestamp proves it fresh. NIST publishes a
new pulse every 60 s, so the freshness bound is STALE_AFTER_S =
1800 s (30 minutes) -- 30x the publish cadence. That absorbs
transient fetch delays, clock skew, and brief beacon hiccups,
while a pulse hours or days old is unambiguously NOT live: the
beacon's own "last pulse" endpoint was observed serving a pulse
~63-68 h old (2026-11-26T18:08:00Z fetched 2026-11-29), which
the pre-gate code treated as a live reading. A stale pulse is
excluded exactly like a fetch failure: the drand fallback is
engaged, and if drand is itself stale or unreachable the reading
reports honestly offline/stale -- an old pulse is never silently
reused as fresh, and nothing is fabricated. A missing or
unparseable timestamp is stale by the same rule: freshness must
be proven, not assumed. This gate changes no tier rule and no
threshold (tiers.py keys its RNG rules on rng_entropy, not this
channel); it only decides whether a pulse counts as live.

Notes on every reading state plainly: these are SUBSTITUTE live
randomness feeds, NOT the GCP network. The local rng_entropy
channel (os.urandom chi-square) is unchanged and stays labeled
LOCAL. If a live GCP endpoint ever appears, it replaces this
channel's sources; until then this is the honest live slot.
"""

from __future__ import annotations

import datetime
import json
import math
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "live_rng"
NIST_URL = "https://beacon.nist.gov/beacon/2.0/pulse/last"
DRAND_URL = "https://api.drand.sh/public/latest"
TIMEOUT_S = 15.0
Z_FLAG = 4.0
# Freshness bound: 30 minutes. NIST publishes every 60 s, so 30 min
# is 30x the cadence -- generous to transient delays and skew, far
# below the hours-to-days staleness actually observed from the
# beacon's "last pulse" endpoint (~63-68 h on 2026-11-29).
STALE_AFTER_S = 30 * 60
# Timestamps up to 5 min in the future are tolerated as clock skew;
# further ahead is treated as stale (untrustworthy timestamp).
CLOCK_SKEW_S = 5 * 60
# drand mainnet: genesis 2020-07-22T20:37:30Z, one round per 30 s.
# Verified live 2026-11-29: round 6684221 derives to
# 2026-11-29T13:07:30Z, ~20 s before the fetch.
DRAND_GENESIS_S = 1595431050
DRAND_PERIOD_S = 30


def _bit_stats(hexstr: str) -> dict[str, Any]:
    raw = bytes.fromhex(hexstr)
    n_bits = len(raw) * 8
    ones = sum(bin(b).count("1") for b in raw)
    frac = ones / n_bits if n_bits else 0.0
    z = (ones - n_bits / 2.0) / math.sqrt(n_bits / 4.0) if n_bits else 0.0
    return {"n_bits": n_bits, "ones_fraction": round(frac, 4),
            "z": round(z, 2)}


def _parse_ts(value: Any) -> Optional[datetime.datetime]:
    """Parse an ISO-8601 timestamp to an aware UTC datetime, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.datetime.fromisoformat(
            value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _pulse_age_s(timestamp: Any) -> Optional[float]:
    """Seconds since the pulse timestamp, or None if it is unusable."""
    dt = _parse_ts(timestamp)
    if dt is None:
        return None
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - dt).total_seconds()


def _stale_reason(metrics: dict[str, Any]) -> Optional[str]:
    """Why a fetched pulse must NOT count as live, or None if fresh.

    Freshness must be proven by the pulse timestamp: missing or
    unparseable timestamps, pulses older than STALE_AFTER_S, and
    timestamps impossibly far in the future are all stale.
    """
    ts = metrics.get("timestamp")
    if ts is None:
        return "no timestamp on pulse"
    age = _pulse_age_s(ts)
    if age is None:
        return f"unparseable timestamp {ts!r}"
    if age > STALE_AFTER_S:
        return (f"pulse age {age:.0f}s exceeds {STALE_AFTER_S}s "
                "freshness bound")
    if age < -CLOCK_SKEW_S:
        return f"pulse timestamp {age:.0f}s in the future"
    return None


def _annotate(metrics: dict[str, Any]) -> dict[str, Any]:
    """Add age_s / stale transparency fields to a pulse's metrics."""
    age = _pulse_age_s(metrics.get("timestamp"))
    metrics["age_s"] = round(age, 1) if age is not None else None
    metrics["stale"] = _stale_reason(metrics) is not None
    return metrics


def _nist() -> dict[str, Any]:
    req = urllib.request.Request(NIST_URL, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        pulse = json.loads(resp.read(1_000_000).decode("utf-8",
                                                       "replace"))["pulse"]
    stats = _bit_stats(pulse["outputValue"])
    stats.update({"source": "nist-beacon",
                  "pulse_id": pulse.get("pulseIndex"),
                  "timestamp": pulse.get("timeStamp")})
    return _annotate(stats)


def _drand_round_time(round_no: Any) -> Optional[str]:
    """ISO timestamp of a drand mainnet round, or None if unusable."""
    try:
        rnd = int(round_no)
    except (TypeError, ValueError):
        return None
    if rnd < 1:
        return None
    ts = DRAND_GENESIS_S + (rnd - 1) * DRAND_PERIOD_S
    return datetime.datetime.fromtimestamp(
        ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _drand() -> dict[str, Any]:
    req = urllib.request.Request(DRAND_URL,
                                 headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        data = json.loads(resp.read(1_000_000).decode("utf-8", "replace"))
    stats = _bit_stats(data["randomness"])
    stats.update({"source": "drand", "pulse_id": data.get("round"),
                  "timestamp": _drand_round_time(data.get("round"))})
    return _annotate(stats)


def collect() -> ChannelReading:
    """Fetch a live public randomness pulse and score uniformity.

    Staleness is a failure, exactly like a fetch failure: a stale
    NIST pulse engages the drand fallback, and if drand is stale
    or unreachable too the reading reports offline/stale -- never
    a reused old pulse presented as fresh.
    """
    errors = []
    for fn in (_nist, _drand):
        try:
            # Annotate here as well as in the fetchers: any dict a
            # source returns (including mocked ones in tests) gets
            # age_s / stale from its timestamp before the gate runs.
            metrics = _annotate(fn())
        except Exception as exc:  # noqa: BLE001 - try the next source
            errors.append(f"{getattr(fn, '__name__', repr(fn))}: "
                          f"{type(exc).__name__}")
            continue
        stale = _stale_reason(metrics)
        if stale is not None:
            errors.append(f"{getattr(fn, '__name__', repr(fn))}: "
                          f"stale pulse ({stale})")
            continue
        flag = abs(metrics["z"]) > Z_FLAG
        notes = (f"{metrics['source']} pulse {metrics['pulse_id']}: "
                 f"{metrics['n_bits']} bits, ones fraction "
                 f"{metrics['ones_fraction']}, z={metrics['z']}, "
                 f"pulse age {metrics['age_s']}s "
                 f"(freshness bound {STALE_AFTER_S}s). "
                 "Substitute live randomness feed -- NOT the GCP "
                 "network (no live GCP endpoint exists).")
        if errors:
            notes = ("NIST stale/unavailable (" + "; ".join(errors) +
                     "); fell back to drand. " + notes)
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics=metrics, anomaly_flag=flag,
            notes=notes,
            offline=False)
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics={"errors": errors, "stale": True},
        anomaly_flag=False,
        notes="NIST beacon and drand both stale or unreachable; no "
              "live randomness pulse in this reading (no fabrication).",
        offline=True)
