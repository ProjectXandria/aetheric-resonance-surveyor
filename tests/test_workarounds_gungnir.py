"""Tests for the lightning/GCP workarounds and Gungnir.

Runs under pytest and plain Python. No network required: the
bridge channel is tested against file:// fixtures, the RNG stats
against fixed hex, Gungnir against synthetic readings with its
ledger/signals redirected to temp dirs.

Two of the modules under test are optional in this checkout and are
guarded at the point of use, never at module level, so the tests
that do not need them still run:
- ``ars_core.gungnir`` lives on the ars/gungnir-staged branch, not main;
  only the three Gungnir tests need it.
- ``collect_lightning`` lives in the separate ars-lightning-bridge repo
  (sys.path insert below); only test_bridge_collector_parses_ms_and_ns
  needs it.
A missing optional module skips just its tests; a present-but-broken
one still fails loudly (see _optional below).
"""

import importlib.util
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

try:
    import pytest
except ImportError:  # plain-Python run in an env without pytest
    pytest = None

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..",
                 "ars-lightning-bridge")))

from ars_core.channels import ChannelReading
from ars_core.channels import lightning_bridge, live_rng


def _optional(name):
    """Import `name` if present in this checkout, else None.

    Uses find_spec so a present-but-broken module still raises its
    real ImportError instead of being silently treated as absent.
    """
    if importlib.util.find_spec(name) is None:
        return None
    return importlib.import_module(name)


gungnir = _optional("ars_core.gungnir")
collect_lightning = _optional("collect_lightning")


class _Skipped(Exception):
    """A test skipped because its optional dependency is absent.

    Used by the plain-Python runner below; under pytest the same
    situation raises pytest.skip() instead (see _require).
    """


def _require(module, name):
    """Return `module`, or skip the calling test if it is None."""
    if module is not None:
        return module
    reason = f"{name} is not available in this checkout; skipping"
    if pytest is not None:
        pytest.skip(reason)
    raise _Skipped(reason)


def _reading(channel, metrics, flag=False):
    return ChannelReading(timestamp_utc="2026-10-30T00:00:00Z",
                          channel=channel, metrics=metrics,
                          anomaly_flag=flag, notes="")


# --- live RNG bit stats ------------------------------------------------

def test_rng_bit_stats_balanced_and_extreme():
    bal = live_rng._bit_stats("55" * 64)  # alternating bits
    assert bal["n_bits"] == 512
    assert abs(bal["z"]) < 0.01
    zero = live_rng._bit_stats("00" * 64)
    assert zero["ones_fraction"] == 0.0 and zero["z"] < -4.0
    ones = live_rng._bit_stats("ff" * 64)
    assert ones["ones_fraction"] == 1.0 and ones["z"] > 4.0


# --- lightning bridge --------------------------------------------------

def _fixture(path, hours_ago=0.0, n=3):
    gen = (datetime.now(timezone.utc)
           - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")
    data = {"generated_utc": gen, "window_s": 45.0, "n_strikes": n,
            "strikes": [{"t": 1.0, "lat": 48.1 + i * 0.1, "lon": 9.2}
                        for i in range(n)]}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def test_lightning_bridge_fixture_live():
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "snap.json")
        _fixture(p)
        r = lightning_bridge.collect(f"file://{p}")
        assert r.offline is False
        assert r.metrics["n_strikes"] == 3
        assert abs(r.metrics["latest_lat"] - 48.3) < 1e-9
        assert r.anomaly_flag is False


def test_lightning_bridge_stale_is_offline():
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "snap.json")
        _fixture(p, hours_ago=7.0)
        r = lightning_bridge.collect(f"file://{p}")
        assert r.offline is True
        assert "stale" in r.metrics["error"]


def test_lightning_bridge_undeployed_is_live_via_xhr():
    # STEP 5 REWRITE (2026-11-29) superseded the pre-Step-5 behavior:
    # collect("") no longer reports offline "not deployed". An empty
    # bridge URL now routes to the live LightningMaps.org XHR feed,
    # which the step-2 long-term-route decision (2026-11-29) adopted;
    # the bridge remains an optional fallback only. The XHR call is
    # monkeypatched so this test stays network-free (live XHR is
    # verified separately by manual survey passes).
    orig = lightning_bridge._lmo_collect
    try:
        lightning_bridge._lmo_collect = lambda gap_s=4.0: ChannelReading(
            timestamp_utc="2026-11-29T00:00:00Z",
            channel="lightning_bridge",
            metrics={"source": "blitzortung-via-lightningmaps-xhr",
                     "n_strikes": 95},
            anomaly_flag=False, notes="live", offline=False)
        r = lightning_bridge.collect("")
    finally:
        lightning_bridge._lmo_collect = orig
    assert r.offline is False
    assert r.metrics["source"] == "blitzortung-via-lightningmaps-xhr"
    assert r.metrics["n_strikes"] == 95


def test_bridge_collector_parses_ms_and_ns():
    _require(collect_lightning, "collect_lightning")
    s = collect_lightning._parse_strike(
        json.dumps({"lat": 48.1, "lon": 9.2, "time": 1793428800000}))
    assert s is not None and abs(s["t"] - 1793428800.0) < 1.0
    s2 = collect_lightning._parse_strike(
        json.dumps({"lat": 48.1, "lon": 9.2, "time": 1793428800000000000}))
    assert s2 is not None and abs(s2["t"] - 1793428800.0) < 1.0
    assert collect_lightning._parse_strike("not json") is None
    assert collect_lightning._parse_strike(
        json.dumps({"lat": 48.1})) is None


# --- Gungnir ------------------------------------------------------------

def test_gungnir_no_dissonance_writes_nothing():
    _require(gungnir, "ars_core.gungnir")
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        gungnir.SIGNALS_DIR = os.path.join(td, "signals")
        readings = [_reading("usgs_seismic", {"rate_zscore": 0.1}),
                    _reading("noaa_geomag", {"kp_latest": 2.0})]
        rec = gungnir.run("p1", "2026-10-30T00:00:00Z", readings,
                          {"insufficient": True}, authorize=False)
        assert rec["outcome"] == "no_dissonance"
        assert not os.path.exists(gungnir.SIGNALS_DIR)


def test_gungnir_dry_run_composes_without_emitting():
    _require(gungnir, "ars_core.gungnir")
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        gungnir.SIGNALS_DIR = os.path.join(td, "signals")
        readings = [
            _reading("usgs_seismic", {"rate_zscore": 5.0}, flag=True),
            _reading("noaa_geomag", {"kp_latest": 8.0}, flag=True),
            _reading("radio_stream", {"spikes": [1]}, flag=True),
        ]
        rec = gungnir.run("p2", "2026-10-30T00:00:00Z", readings,
                          {"insufficient": True}, authorize=False)
        assert rec["outcome"] == "dry_run"
        assert rec["counter"]["name"] == "Sextile Song"
        assert all(rec["ethics_checks"].values())
        assert "wav_path" not in rec
        assert not os.path.exists(gungnir.SIGNALS_DIR)


def test_gungnir_authorized_emission_and_ethics():
    _require(gungnir, "ars_core.gungnir")
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        gungnir.SIGNALS_DIR = os.path.join(td, "signals")
        readings = [
            _reading("market_substrate",
                     {"spx_change_pct": -4.2, "vix": 35.0}, flag=True),
        ]
        rec = gungnir.run("p3", "2026-10-30T00:00:00Z", readings,
                          {"insufficient": True}, authorize=True)
        assert rec["outcome"] == "emitted_local_signal"
        assert rec["counter"]["name"] == "Crystal Node"
        assert rec["counter"]["peak"] <= 0.5
        assert all(f in gungnir.LATTICE_FREQS
                   for f in rec["counter"]["frequencies_hz"])
        assert os.path.exists(rec["wav_path"])
        assert os.path.getsize(rec["wav_path"]) > 1000
        with open(gungnir.LEDGER_PATH, encoding="utf-8") as fh:
            logged = json.loads(fh.readline())
        assert logged["outcome"] == "emitted_local_signal"
        assert logged["authorized"] is True


def _run_all():
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    skipped = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except _Skipped as exc:
            skipped += 1
            print(f"SKIP {name}: {exc}")
        except BaseException as exc:
            # pytest.skip() raises Skipped, a BaseException subclass, so
            # it escapes `except Exception`; count it as a skip here.
            if type(exc).__name__ == "Skipped":
                skipped += 1
                print(f"SKIP {name}: {exc}")
            elif isinstance(exc, Exception):
                failed += 1
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
            else:
                raise
    print(f"\n{len(tests) - failed - skipped}/{len(tests)} tests passed"
          f" ({skipped} skipped)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(_run_all())
