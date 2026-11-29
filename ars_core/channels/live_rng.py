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


def _bit_stats(hexstr: str) -> dict[str, Any]:
    raw = bytes.fromhex(hexstr)
    n_bits = len(raw) * 8
    ones = sum(bin(b).count("1") for b in raw)
    frac = ones / n_bits if n_bits else 0.0
    z = (ones - n_bits / 2.0) / math.sqrt(n_bits / 4.0) if n_bits else 0.0
    return {"n_bits": n_bits, "ones_fraction": round(frac, 4),
            "z": round(z, 2)}


def _nist() -> dict[str, Any]:
    req = urllib.request.Request(NIST_URL, headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        pulse = json.loads(resp.read(1_000_000).decode("utf-8",
                                                       "replace"))["pulse"]
    stats = _bit_stats(pulse["outputValue"])
    stats.update({"source": "nist-beacon",
                  "pulse_id": pulse.get("pulseIndex"),
                  "timestamp": pulse.get("timeStamp")})
    return stats


def _drand() -> dict[str, Any]:
    req = urllib.request.Request(DRAND_URL,
                                 headers={"User-Agent": "ars/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        data = json.loads(resp.read(1_000_000).decode("utf-8", "replace"))
    stats = _bit_stats(data["randomness"])
    stats.update({"source": "drand", "pulse_id": data.get("round"),
                  "timestamp": None})
    return stats


def collect() -> ChannelReading:
    """Fetch a live public randomness pulse and score uniformity."""
    errors = []
    for fn in (_nist, _drand):
        try:
            metrics = fn()
            flag = abs(metrics["z"]) > Z_FLAG
            return ChannelReading(
                timestamp_utc=utc_now_iso(), channel=CHANNEL,
                metrics=metrics, anomaly_flag=flag,
                notes=f"{metrics['source']} pulse {metrics['pulse_id']}: "
                      f"{metrics['n_bits']} bits, ones fraction "
                      f"{metrics['ones_fraction']}, z={metrics['z']}. "
                      "Substitute live randomness feed -- NOT the GCP "
                      "network (no live GCP endpoint exists).",
                offline=False)
        except Exception as exc:  # noqa: BLE001 - try the next source
            errors.append(f"{getattr(fn, '__name__', repr(fn))}: "
                          f"{type(exc).__name__}")
    return ChannelReading(
        timestamp_utc=utc_now_iso(), channel=CHANNEL,
        metrics={"errors": errors},
        anomaly_flag=False,
        notes="NIST beacon and drand both unreachable; no live "
              "randomness pulse in this reading (no fabrication).",
        offline=True)
