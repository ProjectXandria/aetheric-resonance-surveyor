"""Tests for the Heimdall Phase II additions: metrics archive,
correlation engine, glyphic translation, LIGO channel offline path.

Runs under pytest (``python -m pytest tests/ -q``) and under plain
Python (``python tests/test_correlation_glyphs.py``). No network and
no microphone required.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ars_core.channels import ChannelReading
from ars_core.channels import ligo_gwosc
from ars_core.correlation import run as run_correlation
from ars_core.glyphs import glyphs_for_pass
from ars_core.metrics_archive import append_readings, read_passes


def _reading(channel, metrics, flag=False, offline=False):
    return ChannelReading(timestamp_utc="2026-10-30T00:00:00Z",
                          channel=channel, metrics=metrics,
                          anomaly_flag=flag, notes="", offline=offline)


def _archive_with_series(path, n, a_vals, b_vals, c_vals):
    """n passes; channel A follows a_vals, B follows b_vals, C c_vals."""
    for i in range(n):
        append_readings([
            _reading("usgs_seismic", {"rate_zscore": a_vals[i]}),
            _reading("noaa_geomag", {"kp_latest": b_vals[i]}),
            _reading("openmeteo_weather", {"max_abs_z": c_vals[i]}),
            _reading("ligo_gwosc", {"event_count": 90}),
        ], pass_id=f"pass-{i:02d}", path=path)


def test_archive_roundtrip_and_pass_grouping():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        append_readings([_reading("usgs_seismic", {"rate_zscore": 0.5})],
                        pass_id="p1", path=path)
        append_readings([_reading("usgs_seismic", {"rate_zscore": 1.5}),
                         _reading("noaa_geomag", {"kp_latest": 3.0})],
                        pass_id="p2", path=path)
        passes = read_passes(path)
        assert len(passes) == 2
        assert passes[0]["readings"]["usgs_seismic"]["metrics"][
            "rate_zscore"] == 0.5
        assert passes[1]["readings"]["noaa_geomag"]["metrics"][
            "kp_latest"] == 3.0


def test_correlation_insufficient_below_8_passes():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        _archive_with_series(path, 5, [0.1] * 5, [0.2] * 5, [0.3] * 5)
        res = run_correlation(archive_path=path)
        assert res["insufficient"] is True
        assert res["flagged"] == []


def test_correlation_detects_perfect_pair_ignores_independent():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        # A and B move together exactly; C is unrelated noise.
        a = [float(i) for i in range(12)]
        b = [2.0 * float(i) + 1.0 for i in range(12)]
        c = [1.0, -2.0, 0.5, 3.0, -1.0, 2.5, -0.5, 1.5, -3.0, 0.0,
             2.0, -1.5]
        _archive_with_series(path, 12, a, b, c)
        res = run_correlation(archive_path=path)
        assert res["insufficient"] is False
        flagged = {tuple(f["pair"]) for f in res["flagged"]}
        assert ("noaa_geomag", "usgs_seismic") in flagged or \
            ("usgs_seismic", "noaa_geomag") in flagged
        # C pairs with neither A nor B at the gate
        for f in res["flagged"]:
            assert "openmeteo_weather" not in f["pair"]
        # constant LIGO series excluded, not correlated
        assert any(e["pair"] == ["ligo_gwosc", "noaa_geomag"] or
                   e["pair"] == ["ligo_gwosc", "usgs_seismic"] or
                   e["pair"] == ["ligo_gwosc", "openmeteo_weather"]
                   for e in res["excluded_constant"])


def test_glyphs_hourglass_lattice_burst():
    readings = [
        _reading("geometric_resonance",
                 {"spatial": {"R": 1.4, "z": 4.5},
                  "temporal": {"fap": 0.0004, "flag": True}}),
        _reading("noaa_geomag", {"kp_latest": 8.0}),
        _reading("usgs_seismic", {"rate_zscore": 0.5}),
        _reading("noaa_solar", {"x_flares_24h": 0, "m_flares_24h": 0}),
        _reading("harmonic_resonance",
                 {"persistent": False,
                  "capture_1": {"fundamental_hz": 110.0, "n_harmonics": 2},
                  "capture_2": {"fundamental_hz": 111.0, "n_harmonics": 2}}),
    ]
    names = {g["name"] for g in glyphs_for_pass(readings)}
    assert "Hourglass Sigil" in names
    assert "Lattice" in names
    assert "Burst Glyph" in names
    assert "Crystal Node" not in names  # a Tier-1 hit exists
    assert "Core Pulse" in names  # 110 vs 111 Hz within 2%


def test_glyphs_quiet_pass_gets_crystal_node_no_trend():
    readings = [
        _reading("geometric_resonance",
                 {"spatial": {"R": 0.6, "z": -1.0},
                  "temporal": {"fap": 0.4, "flag": False}}),
        _reading("noaa_geomag", {"kp_latest": 2.0}),
        _reading("usgs_seismic", {"rate_zscore": 0.2}),
        _reading("noaa_solar", {"x_flares_24h": 0, "m_flares_24h": 0}),
    ]
    names = {g["name"] for g in glyphs_for_pass(readings)}
    assert "Crystal Node" in names
    assert "Ascendant Flame" not in names  # no previous pass: no trend


def test_glyphs_ascendant_flame_needs_rise():
    cur = [_reading("noaa_geomag", {"kp_latest": 5.0}),
           _reading("usgs_seismic", {"rate_zscore": 0.2}),
           _reading("noaa_solar", {"x_flares_24h": 0, "m_flares_24h": 0})]
    prev = [_reading("noaa_geomag", {"kp_latest": 2.0}),
            _reading("usgs_seismic", {"rate_zscore": 0.2}),
            _reading("noaa_solar", {"x_flares_24h": 0, "m_flares_24h": 0})]
    names = {g["name"] for g in glyphs_for_pass(cur, prev)}
    assert "Ascendant Flame" in names


def test_ligo_offline_no_fabrication():
    # Point at a dead local port: fast refusal, no network dependence.
    reading = ligo_gwosc.collect(urls=["http://127.0.0.1:1/"])
    assert reading.offline is True
    assert reading.metrics["event_count"] is None
    assert reading.anomaly_flag is False


def test_new_channels_offline_no_fabrication():
    from ars_core.channels import (icecube_alerts, intermagnet,
                                   internet_backbone, market_substrate,
                                   modis_ndvi)
    dead = "http://127.0.0.1:1"
    with tempfile.TemporaryDirectory() as td:
        cache = os.path.join(td, "cache.json")
        r = internet_backbone.collect(ripe_base=dead, atlas_base=dead)
        assert r.offline is True and r.metrics.get("prefix") is None
        r = market_substrate.collect(chart_base=dead, cache_path=cache)
        assert r.offline is True
        r = intermagnet.collect(hapi_base=dead, usgs_base=dead)
        assert r.offline is True
        r = modis_ndvi.collect(api_base=dead)
        assert r.offline is True
        r = icecube_alerts.collect(page_url=dead)
        assert r.offline is True


def test_market_cache_hit_labels_cached():
    import json as _json
    from ars_core.channels import market_substrate
    with tempfile.TemporaryDirectory() as td:
        cache = os.path.join(td, "cache.json")
        with open(cache, "w", encoding="utf-8") as fh:
            _json.dump({"ts": __import__("time").time(), "metrics": {
                "spx_price": 7500.0, "spx_change_pct": 0.1,
                "vix": 18.0, "vix_change_pct": 0.0,
                "source": "live"}}, fh)
        r = market_substrate.collect(chart_base="http://127.0.0.1:1",
                                     cache_path=cache)
        assert r.offline is False
        assert r.metrics["source"] == "cached"
        assert r.metrics["vix"] == 18.0


def test_correlation_scalars_new_channels():
    from ars_core.correlation import _scalar
    assert _scalar("intermagnet", {"f_range_nt": 42.5}) == 42.5
    assert _scalar("market_substrate", {"vix": 19.42}) == 19.42
    assert _scalar("modis_ndvi", {"ndvi_mean": 0.55}) == 0.55
    assert _scalar("internet_backbone",
                   {"atlas_avg_rtt_ms": 14.1}) == 14.1
    assert _scalar("internet_backbone", {}) is None  # Atlas down: no scalar
    assert _scalar("icecube_alerts",
                   {"days_since_latest": 10.0}) is None  # event feed


def test_intermagnet_fill_values_filtered():
    from ars_core.channels.intermagnet import _f_series_from_xyzf
    # 99999.0 is the INTERMAGNET missing-value sentinel, not a field.
    s = _f_series_from_xyzf([20000.0, 20000.0], [3000.0, 3000.0],
                            [46000.0, 46000.0],
                            [51000.0, 99999.0])
    assert s == [51000.0]
    s = _f_series_from_xyzf([20000.0, 99999.0], [3000.0, 3000.0],
                            [46000.0, 46000.0], None)
    assert len(s) == 1


def test_icecube_parser_latest_row():
    from ars_core.channels import icecube_alerts
    page = """<html><body><table>
    <tr><td>EVENT</td><td>OBSERVATION</td></tr>
    <tr><td>RunNum_EventNum</td><td>Rev</td><td>Date</td><td>Time UT</td>
    <td>NoticeType</td><td>RA [deg]</td><td>Dec [deg]</td><td>Error90</td>
    <td>Error50</td><td>Energy</td><td>Signalness</td><td>FAR</td>
    <td>Comments</td></tr>
    <tr><td>143317_9424183</td><td>1</td><td>26/10/20</td><td>03:58:53.39</td>
    <td>BRONZE</td><td>224.1200</td><td>+20.6200</td><td>33.92</td>
    <td>18.41</td><td>1.1556e+02</td><td>3.7984e-01</td><td>2.1081</td>
    <td>IceCube Bronze event.</td></tr>
    </table></body></html>"""
    m = icecube_alerts._parse_latest(page)
    assert m["latest_event_id"] == "143317_9424183"
    assert m["latest_type"] == "BRONZE"
    assert m["latest_utc"] == "2026-10-20T03:58:53Z"
    assert m["ra_deg"] == 224.12 and m["dec_deg"] == 20.62


def _archive_market_series(path, n, usgs_vals, vix_vals, market_kw):
    """n passes; usgs live, market per market_kw (offline/source)."""
    for i in range(n):
        append_readings([
            _reading("usgs_seismic", {"rate_zscore": usgs_vals[i]}),
            _reading("noaa_geomag", {"kp_latest": 2.0 * usgs_vals[i]}),
            _reading("market_substrate",
                     {"vix": vix_vals[i], "spx_change_pct": 0.1,
                      "source": market_kw.get("source", "live")},
                     **({"offline": True} if market_kw.get("offline")
                        else {})),
        ], pass_id=f"pass-{i:02d}", path=path)


def test_correlation_excludes_offline_readings():
    # STEP 6 honesty guard: an offline market reading whose VIX would
    # correlate perfectly must NOT enter the matrix as if live.
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        usgs = [float(i) for i in range(10)]
        _archive_market_series(path, 10, usgs,
                               [2.0 * v + 1.0 for v in usgs],
                               {"offline": True, "source": "live"})
        res = run_correlation(archive_path=path)
        assert res["insufficient"] is False
        assert not any("market_substrate" in f["pair"]
                       for f in res["pairs"])
        assert not any("market_substrate" in f["pair"]
                       for f in res["flagged"])
        assert any(e["channel"] == "market_substrate" and
                   e["reason"] == "offline" and e["passes"] == 10
                   for e in res["excluded_offline_stale"])
        # the live pair still flags: the guard removes, it does not
        # break, the engine
        flagged = {tuple(f["pair"]) for f in res["flagged"]}
        assert ("noaa_geomag", "usgs_seismic") in flagged


def test_correlation_offline_points_shrink_common_n():
    # A channel offline in 3 of 10 passes has only 7 live points in
    # common with any partner: below MIN_COMMON, so no pair -- the
    # guard costs coverage honestly instead of filling the gap.
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        for i in range(10):
            append_readings([
                _reading("usgs_seismic", {"rate_zscore": float(i)},
                         **({"offline": True} if i >= 7 else {})),
                _reading("noaa_geomag", {"kp_latest": 2.0 * float(i)}),
            ], pass_id=f"pass-{i:02d}", path=path)
        res = run_correlation(archive_path=path)
        assert res["insufficient"] is False
        assert not any("usgs_seismic" in f["pair"]
                       for f in res["pairs"])


def test_correlation_excludes_cached_market_and_backbone():
    # A within-TTL cache hit replays the previous fetch's numbers:
    # source "cached" (market) / latency_source "*-cached" (backbone)
    # is a repeat, not a fresh measurement of the pass.
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        usgs = [float(i) for i in range(10)]
        _archive_market_series(path, 10, usgs,
                               [2.0 * v + 1.0 for v in usgs],
                               {"source": "cached"})
        for i in range(10):
            append_readings([
                _reading("internet_backbone",
                         {"latency_avg_rtt_ms": 3.0 * float(i) + 5.0,
                          "latency_source": "ripe-atlas-cached"}),
            ], pass_id=f"pass-{i:02d}", path=path)
        res = run_correlation(archive_path=path)
        assert not any("market_substrate" in f["pair"]
                       for f in res["pairs"])
        assert not any("internet_backbone" in f["pair"]
                       for f in res["pairs"])
        reasons = {(e["channel"], e["reason"])
                   for e in res["excluded_offline_stale"]}
        assert ("market_substrate", "cached-repeat") in reasons
        assert ("internet_backbone", "cached-repeat") in reasons
    # control: the same values fetched LIVE do correlate and flag
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        _archive_market_series(path, 10, usgs,
                               [2.0 * v + 1.0 for v in usgs],
                               {"source": "live"})
        res = run_correlation(archive_path=path)
        flagged = {tuple(f["pair"]) for f in res["flagged"]}
        assert ("market_substrate", "usgs_seismic") in flagged or \
            ("usgs_seismic", "market_substrate") in flagged


def test_correlation_stale_flag_excluded():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "m.jsonl")
        usgs = [float(i) for i in range(10)]
        for i in range(10):
            append_readings([
                _reading("usgs_seismic", {"rate_zscore": usgs[i]}),
                _reading("market_substrate",
                         {"vix": 2.0 * usgs[i] + 1.0, "stale": True,
                          "source": "stale-cache"}, offline=True),
            ], pass_id=f"pass-{i:02d}", path=path)
        res = run_correlation(archive_path=path)
        assert not any("market_substrate" in f["pair"]
                       for f in res["pairs"])


def test_glyphs_ascendant_flame_skips_stale_market():
    # A cached VIX "rise" (18 live -> 25 cached-repeat) is not a
    # trend: the cached value is the previous fetch replayed.
    base = [_reading("noaa_geomag", {"kp_latest": 2.0}),
            _reading("usgs_seismic", {"rate_zscore": 0.2}),
            _reading("noaa_solar", {"x_flares_24h": 0,
                                    "m_flares_24h": 0})]
    prev = base + [_reading("market_substrate",
                            {"vix": 18.0, "source": "live"})]
    cur_cached = base + [_reading("market_substrate",
                                  {"vix": 25.0, "source": "cached"})]
    flames = [g for g in glyphs_for_pass(cur_cached, prev)
              if g["name"] == "Ascendant Flame"]
    assert not any(g["channel"] == "market_substrate" for g in flames)
    cur_live = base + [_reading("market_substrate",
                                {"vix": 25.0, "source": "live"})]
    flames = [g for g in glyphs_for_pass(cur_live, prev)
              if g["name"] == "Ascendant Flame"]
    assert any(g["channel"] == "market_substrate" for g in flames)


def test_cli_survey_prints_correlation_and_glyphs():
    # STEP 6 wiring: a simulated survey prints the correlation
    # section (over the live archive) and the glyphic report, and
    # the tier verdict is still printed -- reporting only.
    import argparse
    import io
    from contextlib import redirect_stdout
    from ars_core.cli import cmd_survey
    with tempfile.TemporaryDirectory() as td:
        jp = os.path.join(td, "j.jsonl")
        args = argparse.Namespace(minutes=0.0, loops=1, simulate=True,
                                  journal=jp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_survey(args)
        out = buf.getvalue()
        assert rc == 0
        assert "--- survey pass 1/1 ---" in out
        assert "Non-Local Correlation Engine" in out
        assert "INSUFFICIENT_N" in out or "pairs tested" in out
        assert "reporting only" in out
        assert "Glyphic Resonance Report" in out
        assert "Crystal Node" in out  # simulated pass is quiet


# plain-python runner (mirrors test_ars_core.py)
def _run_all():
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:
            failed += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} tests passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(_run_all())
