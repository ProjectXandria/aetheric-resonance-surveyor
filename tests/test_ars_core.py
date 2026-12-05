"""Test suite for ars_core.

Runs under pytest (``python -m pytest tests/ -q``) and under plain Python
(``python tests/test_ars_core.py``). No network and no microphone required:
every channel is exercised through its offline fallback path.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import numpy as np

from ars_core import CALIBRATION_DISCLAIMER
from ars_core.beacon import (DEFAULT_SR, LATTICE_FREQS, N_NODES,
                             REFERENCE_AMPLITUDES, decode_reply,
                             detect_lattice, encode_reply, goertzel_power,
                             synthesize_lattice)
from ars_core.channels import ChannelReading, journal, noaa_geomag, \
    rng_entropy, usgs_seismic, audio_spectrum, noaa_solar, \
    openmeteo_weather, radio_stream, bitcoin_substrate, \
    harmonic_resonance, geometric_resonance
from ars_core.channels import intermagnet
from ars_core.channels import nmdb_oulu, kyoto_dst, glotec, drap
from ars_core.channels import rtsw_mag, ace_swepam
from ars_core.channels import tomsk_schumann, cumiana_vlf, cumiana_geophone
from ars_core.channels.image_common import LayoutError, StaleFeedError
from ars_core import cli as ars_cli
from ars_core.tiers import evaluate_tiers
from datetime import datetime, timedelta, timezone


# --------------------------------------------------------------------------
# beacon synthesis / detection
# --------------------------------------------------------------------------

def _estimated_freq(samples, sr, approx):
    """Peak frequency within +/-1 Hz of ``approx`` at 0.05 Hz resolution."""
    best_f, best_p = approx, -1.0
    f = approx - 1.0
    while f <= approx + 1.0 + 1e-9:
        p = goertzel_power(samples, sr, f)
        if p > best_p:
            best_f, best_p = f, p
        f += 0.05
    return best_f


def test_lattice_synthesis_exactness():
    sig = synthesize_lattice()
    assert sig.dtype == np.float32
    assert sig.shape[0] == 13 * DEFAULT_SR  # duration exactly 13.000 s

    # each node's carrier within 0.5 Hz of spec (Goertzel refinement)
    for k, f0 in enumerate(LATTICE_FREQS):
        seg = sig[k * DEFAULT_SR:(k + 1) * DEFAULT_SR].astype(np.float64)
        est = _estimated_freq(seg, DEFAULT_SR, f0)
        assert abs(est - f0) <= 0.5, f"node {k}: {est} Hz vs {f0} Hz"

    # envelope zeros at integer seconds: local amplitude near zero
    half = int(0.005 * DEFAULT_SR)
    peak = float(np.max(np.abs(sig)))
    for s in range(14):
        c = s * DEFAULT_SR
        lo, hi = max(0, c - half), min(sig.shape[0], c + half)
        assert float(np.max(np.abs(sig[lo:hi]))) < 0.02 * peak + 1e-3, \
            f"envelope not zero at t={s}s"

    # per-node amplitudes track the reference vector
    amps = []
    for k, f0 in enumerate(LATTICE_FREQS):
        seg = sig[k * DEFAULT_SR:(k + 1) * DEFAULT_SR].astype(np.float64)
        t = np.arange(seg.shape[0]) / DEFAULT_SR
        c = abs(np.dot(seg, np.exp(-2j * np.pi * f0 * t))) / (seg.shape[0] / 2.0)
        amps.append(2.0 * c)  # undo sin^2 lobe mean of 1/2
    assert np.corrcoef(amps, REFERENCE_AMPLITUDES)[0, 1] > 0.999


def test_detect_lattice_recovers_synth():
    sig = synthesize_lattice()
    res = detect_lattice(sig, DEFAULT_SR)
    assert res.confidence > 0.9, f"confidence {res.confidence}"
    assert res.amplitude_correlation_r > 0.99
    assert res.envelope_correlation > 0.9
    # negative control: white noise must not false-positive
    noise = np.random.default_rng(1).standard_normal(sig.shape[0])
    rn = detect_lattice(noise.astype(np.float32) * 0.2, DEFAULT_SR)
    assert rn.confidence < 0.6, f"noise confidence {rn.confidence}"


def test_reply_roundtrip_random_trits():
    rng = np.random.default_rng(2024)
    for _ in range(5):
        msg = [int(rng.integers(0, 3)) for _ in range(N_NODES)]
        assert decode_reply(encode_reply(msg), DEFAULT_SR) == msg


# --------------------------------------------------------------------------
# rng channel
# --------------------------------------------------------------------------

def test_rng_chi_square_sane():
    reading = rng_entropy.collect(n_bytes=50_000)
    src = reading.metrics["os.urandom"]
    assert 0.0 <= src["chi2_p"] <= 1.0
    # os.urandom failing chi-square would be extraordinary; require sanity
    assert src["chi2_p"] > 1e-6
    assert 0.0 <= src["serial_p"] <= 1.0
    assert reading.channel == "rng_entropy"


# --------------------------------------------------------------------------
# journal
# --------------------------------------------------------------------------

def test_journal_chain_and_tamper_detection():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "journal.jsonl")
        e1 = journal.add_entry("prediction: test event", path=path, tag="pred")
        e2 = journal.add_entry("outcome observed", path=path, tag="outcome")
        assert e2["prev_hash"] == e1["hash"]
        assert journal.verify_chain(path)

        # tamper: rewrite first entry's content but keep hashes
        lines = open(path, encoding="utf-8").read().splitlines()
        import json
        entry = json.loads(lines[0])
        entry["content"] = "retroactively edited prediction"
        lines[0] = json.dumps(entry)
        open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        assert not journal.verify_chain(path)


# --------------------------------------------------------------------------
# tiers evaluator
# --------------------------------------------------------------------------

def _rng_reading(p):
    return ChannelReading(timestamp_utc="2024-01-01T00:00:00Z",
                          channel="rng_entropy",
                          metrics={"os.urandom": {"chi2_p": p, "serial_p": 0.5}},
                          anomaly_flag=p < 0.001)


def test_tiers_evaluator_logic():
    # clean readings -> no flags, disclaimer present
    v = evaluate_tiers([_rng_reading(0.4)])
    assert not v.tier1_hits and not v.tier2_hits
    assert v.summary.endswith(CALIBRATION_DISCLAIMER)

    # RNG p<0.001 hits tier-1 single-detection AND tier-2 (one channel only)
    v = evaluate_tiers([_rng_reading(1e-5)])
    assert "t1_rng_chi2" in v.tier1_hits
    assert "t2_rng" in v.tier2_hits
    assert not v.tier2_corroborated  # needs >= 2 independent channels

    # second independent channel corroborates tier 2
    audio = ChannelReading(timestamp_utc="2024-01-01T00:00:00Z",
                           channel="audio_spectrum",
                           metrics={"coherent_13hz": {"detected": True}})
    v = evaluate_tiers([_rng_reading(1e-5), audio])
    assert v.tier2_corroborated
    assert set(v.tier2_channels) == {"rng_entropy", "audio_spectrum"}

    # manual attestations: prediction validation is tier 1; somatic is tier 3
    v = evaluate_tiers([], manual_attestations=["prediction_validated",
                                                "somatic_event"])
    assert "t1_prediction_validated" in v.tier1_hits
    assert "t3_somatic" in v.tier3_hits
    assert v.summary.endswith(CALIBRATION_DISCLAIMER)


# --------------------------------------------------------------------------
# offline channel paths (no network)
# --------------------------------------------------------------------------

def test_usgs_offline_fixture(monkeypatch=None):
    # force the network path to fail regardless of connectivity
    usgs_seismic.requests = None
    try:
        r = usgs_seismic.collect()
    finally:
        import importlib
        importlib.reload(usgs_seismic)
    assert r.offline
    assert r.channel == "usgs_seismic"
    assert not r.anomaly_flag  # fixture is calm: z well below 3
    assert "rate_zscore" in r.metrics


def test_noaa_offline_fixture():
    noaa_geomag.requests = None
    try:
        r = noaa_geomag.collect()
    finally:
        import importlib
        importlib.reload(noaa_geomag)
    assert r.offline
    assert r.metrics["kp_latest"] < 5.0
    assert not r.anomaly_flag


# --------------------------------------------------------------------------
# sensor-expansion channels (2026-11-13 probe; no network in tests)
# --------------------------------------------------------------------------

_BAD = "https://invalid.example/"


def test_intermagnet_ngk_monkeypatched():
    # canned HAPI info + data for NGK, served through _get_json
    def fake_get_json(url):
        if "/hapi/info" in url:
            assert "ngk/best-avail" in url
            return {"stopDate": "2026-11-14T02:14:00Z"}
        if "/hapi/data" in url:
            assert "ngk/best-avail" in url
            return {"data": [["2026-11-14T01:15Z", [18850.0, 1635.0,
                                                     46157.0], 49884.0]
                             for _ in range(60)]}
        raise AssertionError(f"unexpected url {url}")
    intermagnet._get_json = fake_get_json
    try:
        r = intermagnet.collect(station="NGK")
    finally:
        import importlib
        importlib.reload(intermagnet)
    assert not r.offline
    assert r.channel == "intermagnet_ngk"
    assert r.metrics["station"] == "NGK"
    assert r.metrics["n_rows"] == 60
    assert not r.anomaly_flag  # constant series: F range 0


def test_intermagnet_bou_channel_name_unchanged():
    r = intermagnet.collect(hapi_base=_BAD, usgs_base=_BAD)
    assert r.channel == "intermagnet"
    assert r.offline
    assert r.metrics["station"] == "BOU"
    assert not r.anomaly_flag


def test_intermagnet_ngk_offline():
    r = intermagnet.collect(station="NGK", hapi_base=_BAD,
                            usgs_base=_BAD)
    assert r.channel == "intermagnet_ngk"
    assert r.offline
    assert not r.anomaly_flag
    assert r.metrics["station"] == "NGK"


def test_nmdB_fixture_parse_and_offline():
    rows = nmdb_oulu.parse_rows(
        open(nmdb_oulu._FIXTURE, encoding="utf-8").read())
    assert len(rows) == 150
    assert rows[-1] == ("2026-11-14 02:07:00", 103.407)
    assert rows[0][0] == "2026-11-13 23:38:00"
    r = nmdb_oulu.collect(nmdb_url=_BAD)
    assert r.offline
    assert r.channel == "nmdb_oulu"
    assert r.metrics["n_rows"] == 150
    assert r.metrics["latest_counts_per_s"] == 103.407
    assert not r.anomaly_flag  # fixture z is -0.87, |z| < 4


def test_nmdB_flag_synthetic():
    rows = [("2026-11-14 %02d:%02d:00" % (h, m), 100.0)
            for h in range(24) for m in range(60)]
    rows += [("2026-11-15 00:%02d:00" % m, 60.0) for m in range(60)]
    _, flag = nmdb_oulu.summarize(rows)
    assert flag  # a 40% drop in the last hour is |z| >> 4


def test_kyoto_dst_fixture_parse_and_offline():
    records = kyoto_dst.parse_dst(
        open(kyoto_dst._FIXTURE, encoding="utf-8").read())
    # day 30 is all-9999: contributes zero hours; day 14 has 2 hours
    assert records[-1]["dst_nt"] == 5.0
    assert (records[-1]["day"], records[-1]["hour"]) == (14, 1)
    assert records[-1]["kind"] == "RR"
    assert all(r["day"] != 30 for r in records)
    r = kyoto_dst.collect(dst_url=_BAD)
    assert r.offline
    assert r.channel == "kyoto_dst"
    assert r.metrics["latest_dst_nt"] == 5.0
    assert r.metrics["latest_time_utc"] == "2026-11-14T01:00:00Z"
    assert r.metrics["provisional"] is True
    assert not r.anomaly_flag


def test_kyoto_dst_flag_synthetic():
    line = ("DST2611*15RRX020" + "".join("%4d" % v for v in
            [0] + [-60] * 24 + [-60]))
    metrics, flag = kyoto_dst.summarize(kyoto_dst.parse_dst(line))
    assert flag
    assert metrics["latest_dst_nt"] == -60.0


def test_glotec_fixture_parse_and_offline():
    grid = glotec._load_fixture()
    metrics, flag = glotec.summarize(grid)
    assert metrics["n_points"] == 6
    assert metrics["time_tag"] == "2026-11-14T01:45:00Z"
    assert not flag  # fixture max |anomaly| 0.68 TECU < 50
    r = glotec.collect(index_url=_BAD)
    assert r.offline
    assert r.channel == "glotec"
    assert r.metrics["n_points"] == 6
    assert not r.anomaly_flag


def test_glotec_flag_synthetic():
    grid = {"time_tag": "2026-11-14T02:00:00Z", "features": [
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [0.0, 0.0]},
         "properties": {"tec": 50.0, "anomaly": 55.0, "hmF2": 300.0,
                        "NmF2": 1e11, "quality_flag": 0}}
        for _ in range(6)]}
    _, flag = glotec.summarize(grid)
    assert flag


def test_drap_fixture_parse_and_offline():
    text = open(drap._FIXTURE, encoding="utf-8").read()
    metrics, flag = drap.summarize(text)
    assert metrics["valid_at"] == "2026-11-14 02:07 UTC"
    assert metrics["n_lat_rows"] == 6
    assert metrics["max_haf_mhz"] == 0.0
    assert not flag
    r = drap.collect(drap_url=_BAD)
    assert r.offline
    assert r.channel == "drap"
    assert r.metrics["n_cells"] == 540
    assert not r.anomaly_flag


def test_drap_flag_synthetic():
    text = ("# DRAP Tabular Values\n"
            "# Product Valid At : 2026-11-14 02:07 UTC\n"
            " 89 | " + " ".join(["12.5"] * 90) + "\n")
    _, flag = drap.summarize(text)
    assert flag


def test_rtsw_mag_fixture_parse_and_offline():
    records = rtsw_mag.parse_head_records(
        open(rtsw_mag._FIXTURE, encoding="utf-8").read())
    assert len(records) == 3
    metrics, flag = rtsw_mag.summarize(records)
    assert metrics["latest_time_tag"] == "2026-11-14T02:04:00"
    assert metrics["source"] == "ACE+SOLAR1"  # two craft, one minute
    assert not flag
    r = rtsw_mag.collect(rtsw_url=_BAD)
    assert r.offline
    assert r.channel == "rtsw_mag"
    assert r.metrics["bt_nt"] == 4.14
    assert not r.anomaly_flag


def test_rtsw_mag_flag_synthetic():
    tail = ('[{"time_tag": "2026-11-14T02:04:00", "source": "ACE", '
            '"bt": 6.0, "bx_gse": 1.0, "by_gse": 1.0, "bz_gse": -12.0, '
            '"bz_gsm": -12.5}]')
    _, flag = rtsw_mag.summarize(rtsw_mag.parse_head_records(tail))
    assert flag  # Bz(GSM) -12.5 nT <= -10 nT


def test_ace_swepam_fixture_parse_and_offline():
    record = ace_swepam._load_fixture()
    assert record["time_tag"] == "2026-11-14T01:00:00"
    metrics, flag = ace_swepam.summarize(record)
    assert metrics["speed_kms"] == 396.8
    assert metrics["density_cm3"] == 4.076
    assert not flag
    r = ace_swepam.collect(ace_url=_BAD)
    assert r.offline
    assert r.channel == "ace_swepam"
    assert r.metrics["temperature_k"] == 51171.0
    assert not r.anomaly_flag


def test_ace_swepam_flag_synthetic():
    _, flag = ace_swepam.summarize(
        {"time_tag": "2026-11-14T01:00:00", "dsflag": 0, "dens": 4.0,
         "speed": 850.0, "temperature": 50000.0})
    assert flag  # 850 km/s >= 800 km/s


def test_survey_wires_new_channels_simulated():
    readings = ars_cli._run_channels_once(simulate=True)
    names = {r.channel for r in readings}
    for expected in ("intermagnet_ngk", "nmdb_oulu", "kyoto_dst",
                     "glotec", "drap", "rtsw_mag", "ace_swepam",
                     "tomsk_schumann", "cumiana_vlf", "cumiana_geophone",
                     "live_rng", "ligo_gwosc", "icecube_alerts",
                     "internet_backbone", "modis_ndvi",
                     "market_substrate", "bgs_telluric", "ibm_quantum",
                     "ncei_weather", "telluric_proxy", "lightning_bridge",
                     "full_spectrum"):
        assert expected in names, f"{expected} missing from survey"
    assert "intermagnet" in names  # BOU unchanged
    assert len(readings) == 33


class _FakeResp:
    """Minimal urlopen stand-in: canned bytes, context-manager protocol."""

    def __init__(self, body: bytes):
        self._body = body

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_live_rng_mocked_pulse_wiring():
    # mocked-source wiring test: NIST pulse, no network
    import datetime
    from unittest import mock

    from ars_core.channels import live_rng
    # fresh relative to the run: the staleness gate judges the
    # timestamp, so a fixed calendar date would go stale.
    fresh_ts = (datetime.datetime.now(datetime.timezone.utc)
                - datetime.timedelta(seconds=60)).strftime(
                    "%Y-%m-%dT%H:%M:%SZ")
    pulse = {"n_bits": 512, "ones_fraction": 0.5, "z": 0.12,
             "source": "nist-beacon", "pulse_id": 123456,
             "timestamp": fresh_ts}
    with mock.patch.object(live_rng, "_nist", return_value=pulse):
        r = live_rng.collect()
    assert r.channel == "live_rng" and r.offline is False
    assert r.metrics["source"] == "nist-beacon"
    assert r.metrics["stale"] is False
    assert "NOT the GCP network" in r.notes
    # both sources down: honest offline, no fabricated pulse
    with mock.patch.object(live_rng, "_nist",
                           side_effect=RuntimeError("down")), \
         mock.patch.object(live_rng, "_drand",
                           side_effect=RuntimeError("down")):
        r = live_rng.collect()
    assert r.offline is True and r.anomaly_flag is False
    assert "no fabrication" in r.notes


def test_live_rng_stale_nist_falls_back_to_drand():
    # staleness gate: a NIST pulse older than the bound is excluded
    # and the drand fallback engages; if drand is stale too the
    # reading reports honestly offline/stale -- no network.
    import datetime
    from unittest import mock

    from ars_core.channels import live_rng

    def _iso(dt):
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    now = datetime.datetime.now(datetime.timezone.utc)
    stale_ts = _iso(now - datetime.timedelta(days=3))
    fresh_ts = _iso(now - datetime.timedelta(seconds=60))
    stale_nist = {"n_bits": 512, "ones_fraction": 0.5, "z": 0.12,
                  "source": "nist-beacon", "pulse_id": 999,
                  "timestamp": stale_ts}
    fresh_drand = {"n_bits": 512, "ones_fraction": 0.5, "z": -0.3,
                   "source": "drand", "pulse_id": 6684221,
                   "timestamp": fresh_ts}
    # stale NIST + fresh drand: fallback engages, reading is live
    # via drand and the stale NIST is never presented as fresh
    with mock.patch.object(live_rng, "_nist",
                           return_value=stale_nist), \
         mock.patch.object(live_rng, "_drand",
                           return_value=fresh_drand):
        r = live_rng.collect()
    assert r.offline is False
    assert r.metrics["source"] == "drand"
    assert r.metrics["stale"] is False
    assert "fell back to drand" in r.notes
    # both stale: honest offline, no fabricated pulse
    stale_drand = dict(fresh_drand, timestamp=stale_ts)
    with mock.patch.object(live_rng, "_nist",
                           return_value=stale_nist), \
         mock.patch.object(live_rng, "_drand",
                           return_value=stale_drand):
        r = live_rng.collect()
    assert r.offline is True and r.anomaly_flag is False
    assert "no fabrication" in r.notes
    assert r.metrics["stale"] is True
    assert any("stale" in e for e in r.metrics["errors"])
    # NIST pulse with no timestamp at all: stale by the same rule
    # (freshness must be proven, not assumed)
    no_ts_nist = dict(stale_nist, timestamp=None)
    with mock.patch.object(live_rng, "_nist",
                           return_value=no_ts_nist), \
         mock.patch.object(live_rng, "_drand",
                           return_value=fresh_drand):
        r = live_rng.collect()
    assert r.offline is False and r.metrics["source"] == "drand"


def test_ligo_mocked_catalog_wiring():
    # mocked-source wiring test: canned GWOSC catalog JSON, no network
    import json
    from unittest import mock

    from ars_core.channels import ligo_gwosc
    body = json.dumps({"events": {
        "GW190521_074359": {"GPS": 1242442967.0},
        "GW150914": {"GPS": 1126259462.0}}}).encode()
    with mock.patch("urllib.request.urlopen",
                    return_value=_FakeResp(body)):
        r = ligo_gwosc.collect()
    assert r.channel == "ligo_gwosc" and r.offline is False
    assert r.metrics["event_count"] == 2
    assert r.metrics["latest_event"] == "GW190521_074359"
    assert "Catalog snapshot" in r.notes


def test_icecube_mocked_page_wiring():
    # mocked-source wiring test: canned GCN page, no network
    from unittest import mock

    from ars_core.channels import icecube_alerts
    page = ("""<html><body><table>
    <tr><td>RunNum_EventNum</td><td>Rev</td><td>Date</td><td>Time UT</td>
    <td>NoticeType</td><td>RA [deg]</td><td>Dec [deg]</td><td>Error90</td>
    <td>Error50</td><td>Energy</td><td>Signalness</td><td>FAR</td>
    <td>Comments</td></tr>
    <tr><td>143317_9424183</td><td>1</td><td>26/10/20</td><td>03:58:53.39</td>
    <td>BRONZE</td><td>224.1200</td><td>+20.6200</td><td>33.92</td>
    <td>18.41</td><td>1.1556e+02</td><td>3.7984e-01</td><td>2.1081</td>
    <td>IceCube Bronze event.</td></tr>
    </table></body></html>""").encode()
    with mock.patch("urllib.request.urlopen",
                    return_value=_FakeResp(page)):
        r = icecube_alerts.collect()
    assert r.channel == "icecube_alerts" and r.offline is False
    assert r.metrics["latest_event_id"] == "143317_9424183"
    assert "HTML scrape" in r.notes and "can break parsing" in r.notes


def test_internet_backbone_mocked_wiring():
    # mocked-source wiring test: canned RIPEstat + latency, no network
    from unittest import mock

    from ars_core.channels import internet_backbone
    ripe = {"prefix": "8.8.8.0/24", "asns": [15169], "nr_routes": 1,
            "paths_seen": 1, "median_path_len": 3,
            "bgp_timestamp": "2026-11-29T00:00:00Z"}
    lat = {"avg_rtt_ms": 14.0, "loss_pct": 0.0, "n_probes": 3,
           "source": "globalping"}
    with mock.patch.object(internet_backbone, "_ripestat",
                           return_value=ripe), \
         mock.patch.object(internet_backbone, "_latency",
                           return_value=(lat, "live")):
        r = internet_backbone.collect()
    assert r.channel == "internet_backbone" and r.offline is False
    assert r.metrics["latency_avg_rtt_ms"] == 14.0
    assert "NOT Kentik itself" in r.notes


def test_modis_mocked_wiring_never_flags():
    # mocked-source wiring test: canned composites, no network
    from unittest import mock

    from ars_core.channels import modis_ndvi
    point = {"ndvi": 0.55, "composite_date": "2026-10-16",
             "lag_days": 46}
    with mock.patch.object(modis_ndvi, "_fetch_point",
                           return_value=point):
        r = modis_ndvi.collect()
    assert r.channel == "modis_ndvi" and r.offline is False
    assert r.metrics["ndvi_mean"] == 0.55
    assert r.anomaly_flag is False  # always False by design
    assert "always False by design" in r.notes
    assert "feeds no tier input" in r.notes


def test_market_mocked_live_wiring():
    # mocked-source wiring test: canned Yahoo chart JSON, no network
    import json
    import time
    from unittest import mock

    from ars_core.channels import market_substrate
    spx_body = json.dumps({"chart": {"result": [{"meta": {
        "regularMarketPrice": 7500.0,
        "chartPreviousClose": 7450.0}}]}}).encode()
    vix_body = json.dumps({"chart": {"result": [{"meta": {
        "regularMarketPrice": 18.0,
        "chartPreviousClose": 17.5}}]}}).encode()
    with tempfile.TemporaryDirectory() as td:
        cache = os.path.join(td, "cache.json")
        with mock.patch("urllib.request.urlopen",
                        side_effect=[_FakeResp(spx_body),
                                     _FakeResp(vix_body)]):
            r = market_substrate.collect(cache_path=cache)
    assert r.channel == "market_substrate" and r.offline is False
    assert r.metrics["source"] == "live"
    assert r.metrics["spx_price"] == 7500.0
    assert r.metrics["vix"] == 18.0
    assert abs(r.metrics["spx_change_pct"]
               - 100.0 * 50.0 / 7450.0) < 1e-9
    assert "unofficial" in r.notes


def test_market_stale_cache_reports_offline():
    # STEP 3 stale-cache fix: live fetch fails with a cache older than
    # the 15-min TTL -> offline=True, values kept but marked stale.
    # Proved with a dead endpoint + populated cache, no network touched.
    import json
    import time

    from ars_core.channels import market_substrate
    with tempfile.TemporaryDirectory() as td:
        cache = os.path.join(td, "cache.json")
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump({"ts": time.time() - 3600, "metrics": {
                "spx_price": 7500.0, "spx_change_pct": 0.1,
                "vix": 18.0, "vix_change_pct": 0.0,
                "source": "live"}}, fh)
        r = market_substrate.collect(chart_base="http://127.0.0.1:1",
                                     cache_path=cache)
    assert r.offline is True  # was False before the fix: stale as live
    assert r.metrics["source"] == "stale-cache"
    assert r.metrics["stale"] is True
    assert 3600 <= r.metrics["cache_age_s"] < 3700
    assert r.metrics["spx_price"] == 7500.0  # values kept, marked stale
    assert r.metrics["vix"] == 18.0
    assert "stale" in r.notes and "offline" in r.notes
    assert "last live fetch" in r.notes


def test_market_total_miss_reports_offline():
    # live fetch fails and no cache exists at all -> offline, no values
    from ars_core.channels import market_substrate
    with tempfile.TemporaryDirectory() as td:
        cache = os.path.join(td, "no-such-cache.json")
        r = market_substrate.collect(chart_base="http://127.0.0.1:1",
                                     cache_path=cache)
    assert r.offline is True
    assert "error" in r.metrics
    assert "spx_price" not in r.metrics and "vix" not in r.metrics
    assert "no fabrication" in r.notes


def test_bgs_telluric_no_datastream_reports_offline():
    # mocked-source wiring test: SensorThings returns zero electric
    # datastreams, plot PNG answers -- no values, honest offline.
    import json
    from unittest import mock

    from ars_core.channels import bgs_telluric
    empty = json.dumps({"value": []}).encode()
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
    with mock.patch("urllib.request.urlopen",
                    side_effect=[_FakeResp(empty), _FakeResp(png)]):
        r = bgs_telluric.collect()
    assert r.channel == "bgs_telluric" and r.offline is True
    assert r.metrics["sensorthings_electric_datastreams"] == 0
    assert r.metrics["plot_png_reachable"] is True
    assert r.metrics["ex_mv_per_km"] is None
    assert "plots only" in r.notes and "no fabrication" in r.notes
    assert not r.anomaly_flag


def test_bgs_telluric_mocked_datastream_live():
    # if a numeric electric datastream ever appears, the live path
    # parses its latest observation -- mocked, no network
    import json
    from unittest import mock

    from ars_core.channels import bgs_telluric
    streams = json.dumps({"value": [{"@iot.id": 7,
                                     "name": "ESK electric field"}]}).encode()
    obs = json.dumps({"value": [{"result": 12.5,
                                 "phenomenonTime":
                                     "2026-11-29T00:00:00Z"}]}).encode()
    with mock.patch("urllib.request.urlopen",
                    side_effect=[_FakeResp(streams), _FakeResp(obs)]):
        r = bgs_telluric.collect()
    assert r.channel == "bgs_telluric" and r.offline is False
    assert r.metrics["latest_value"] == 12.5
    assert r.metrics["datastream"] == "ESK electric field"


def test_bgs_telluric_fetch_failure_offline():
    # SensorThings down and plot down: offline, no fabricated values
    from unittest import mock

    from ars_core.channels import bgs_telluric
    with mock.patch("urllib.request.urlopen",
                    side_effect=RuntimeError("down")):
        r = bgs_telluric.collect()
    assert r.offline is True and r.anomaly_flag is False
    assert r.metrics["ex_mv_per_km"] is None
    assert "no fabrication" in r.notes


def test_ibm_quantum_no_token_offline():
    # no token in the environment: exact blocker, no network attempted
    import os
    from unittest import mock

    from ars_core.channels import ibm_quantum
    with mock.patch.dict(os.environ, {"IBM_QUANTUM_TOKEN": "",
                                      "QISKIT_IBM_TOKEN": ""}):
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("must not fetch")):
            r = ibm_quantum.collect()
    assert r.channel == "ibm_quantum" and r.offline is True
    assert "requires IBM Quantum API token" in r.metrics["error"]
    assert "not provided" in r.metrics["error"]
    assert "IBM_QUANTUM_TOKEN" in r.notes
    assert not r.anomaly_flag


def test_ibm_quantum_mocked_backends_live():
    # mocked-source wiring test: canned /backends + /properties
    import json
    from unittest import mock

    from ars_core.channels import ibm_quantum
    backends = json.dumps([{"name": "ibm_brisbane",
                            "simulator": False}]).encode()
    props = json.dumps({
        "last_update_date": "2026-11-29T00:00:00Z",
        "qubits": [
            [{"name": "T1", "value": 0.00025},
             {"name": "T2", "value": 0.00018},
             {"name": "readout_error", "value": 0.01}],
            [{"name": "T1", "value": 0.00030},
             {"name": "T2", "value": 0.00020},
             {"name": "readout_error", "value": 0.012}]],
        "gates": [
            {"gate": "cz", "qubits": [0, 1],
             "parameters": [{"name": "gate_error", "value": 0.008}]},
            {"gate": "x", "qubits": [0],
             "parameters": [{"name": "gate_error", "value": 0.0002}]}],
    }).encode()
    with mock.patch("urllib.request.urlopen",
                    side_effect=[_FakeResp(backends), _FakeResp(props)]):
        r = ibm_quantum.collect(token="fake-token-for-test")
    assert r.channel == "ibm_quantum" and r.offline is False
    assert r.metrics["n_backends"] == 1
    b = r.metrics["backends"][0]
    assert b["name"] == "ibm_brisbane" and b["n_qubits"] == 2
    assert b["t1_median_us"] == 275.0  # median(250, 300)
    assert b["t2_median_us"] == 190.0  # median(180, 200)
    assert b["readout_error_median"] == 0.011
    assert b["gate_error_2q_median"] == 0.008  # cz only, not x
    assert r.metrics["min_median_t2_us"] == 190.0
    assert "NOT a live ambient-field" in r.notes
    assert "NOT error-correction rates" in r.notes
    assert not r.anomaly_flag


def test_ibm_quantum_http_error_offline():
    # token present but the API rejects it: exact status, offline
    import urllib.error
    from unittest import mock

    from ars_core.channels import ibm_quantum
    err = urllib.error.HTTPError("https://example.invalid/backends",
                                 401, "Unauthorized", {}, None)
    with mock.patch("urllib.request.urlopen", side_effect=err):
        r = ibm_quantum.collect(token="fake-token-for-test")
    assert r.offline is True and r.anomaly_flag is False
    assert "401" in r.metrics["error"]
    assert "no fabrication" in r.notes


def test_ncei_mocked_hourly_live():
    # mocked-source wiring test: canned global-hourly JSON, no network
    import json
    from unittest import mock

    from ars_core.channels import ncei_weather
    rows = json.dumps([
        {"DATE": "2026-11-27T23:00:00", "STATION": "USW00094728",
         "TMP": "+0123,1", "SLP": "+10132,1", "WND": "270,1,N,0050,1"},
        {"DATE": "2026-11-27T22:00:00", "STATION": "USW00094728",
         "TMP": "+0110,1", "SLP": "+10130,1", "WND": "260,1,N,0040,1"},
        {"DATE": "2026-11-27T23:00:00", "STATION": "USW00023174",
         "TMP": "+0180,1", "SLP": "+10150,1", "WND": "999,1,N,9999,1"},
    ]).encode()
    with mock.patch("urllib.request.urlopen",
                    return_value=_FakeResp(rows)):
        r = ncei_weather.collect()
    assert r.channel == "ncei_weather" and r.offline is False
    assert r.metrics["dataset"] == "global-hourly"
    assert r.metrics["n_stations"] == 2
    nyc = [s for s in r.metrics["stations"]
           if s["station"] == "USW00094728"][0]
    assert nyc["temp_c"] == 12.3 and nyc["pressure_hpa"] == 1013.2
    assert nyc["wind_mps"] == 5.0 and nyc["wind_dir_deg"] == 270.0
    lax = [s for s in r.metrics["stations"]
           if s["station"] == "USW00023174"][0]
    assert lax["temp_c"] == 18.0 and lax["wind_mps"] is None  # 9999 = missing
    assert "Open-Meteo stays" in r.notes
    assert not r.anomaly_flag


def test_ncei_hourly_fails_daily_fallback_live():
    # global-hourly 400s, daily-summaries answers: live via fallback
    import json
    import urllib.error
    from unittest import mock

    from ars_core.channels import ncei_weather
    daily = json.dumps([
        {"DATE": "2026-11-26", "STATION": "USW00094728",
         "TMAX": 12.3, "TMIN": 4.5, "PRCP": 0.0},
    ]).encode()
    err = urllib.error.HTTPError("https://example.invalid/",
                                 400, "Bad Request", {}, None)
    with mock.patch("urllib.request.urlopen",
                    side_effect=[err, _FakeResp(daily)]):
        r = ncei_weather.collect()
    assert r.channel == "ncei_weather" and r.offline is False
    assert r.metrics["dataset"] == "daily-summaries"
    assert r.metrics["pressure_hpa"] is None  # daily has no pressure
    st = r.metrics["stations"][0]
    assert st["tmax_c"] == 12.3 and st["tmin_c"] == 4.5  # metric units, as returned
    assert "daily summaries carry no pressure" in r.notes


def test_ncei_both_datasets_fail_offline():
    # both datasets down: offline, attempts recorded, no fabrication
    from unittest import mock

    from ars_core.channels import ncei_weather
    with mock.patch("urllib.request.urlopen",
                    side_effect=RuntimeError("down")):
        r = ncei_weather.collect()
    assert r.offline is True and r.anomaly_flag is False
    assert [a["dataset"] for a in r.metrics["attempts"]] == [
        "global-hourly", "daily-summaries"]
    assert "no fabrication" in r.notes


def test_telluric_proxy_mocked_series_wiring():
    # mocked BOU F series: derived dF/dt, labelled DERIVED everywhere
    from unittest import mock

    from ars_core.channels import telluric_proxy
    series = [51000.0, 51001.5, 51000.5, 51003.0, 51002.0]
    with mock.patch.object(telluric_proxy, "fetch_f_series",
                           return_value=(series, "BGS HAPI best-avail",
                                         "window")):
        r = telluric_proxy.collect()
    assert r.channel == "telluric_proxy" and r.offline is False
    assert r.metrics["max_abs_dF_dt_nT_per_min"] == 2.5
    assert r.metrics["mean_abs_dF_dt_nT_per_min"] == 1.5
    assert "DERIVED" in r.notes
    assert "NOT a direct telluric measurement" in r.notes


def test_telluric_proxy_series_failure_offline():
    from unittest import mock

    from ars_core.channels import telluric_proxy
    with mock.patch.object(telluric_proxy, "fetch_f_series",
                           side_effect=RuntimeError("down")):
        r = telluric_proxy.collect()
    assert r.offline is True and r.anomaly_flag is False
    assert "no fabrication" in r.notes


def test_lightning_lmo_mocked_live():
    # STEP 5: mocked LightningMaps XHR two-step (sync cursor, then
    # strike fetch). Canned payload mirrors the real shape: each flash
    # twice (consecutive ids), one unparseable entry, median del ~1.8 s.
    import json
    from unittest import mock

    from ars_core.channels import lightning_bridge
    sync = json.dumps({"s": 5405420, "w": 500, "o": 500}).encode()
    fetch = json.dumps({"w": 2000, "o": 5000, "s": 5406056, "d": [
        {"time": -154585, "lat": "35.227926", "lon": "-53.008806",
         "src": 2, "id": 9545957, "del": 1725, "dev": 3484},
        {"time": -154585, "lat": "35.227926", "lon": "-53.008806",
         "src": 2, "id": 9545958, "del": 1725, "dev": 3484},
        {"time": -3294, "lat": "34.080701", "lon": "33.855460",
         "src": 2, "id": 9546146, "del": 1800, "dev": 2826},
        {"time": -3294, "lat": "34.080701", "lon": "33.855460",
         "src": 2, "id": 9546147, "del": 1800, "dev": 2826},
        {"time": -90000, "lat": "not-a-number", "lon": "0",
         "src": 2, "id": 9999999, "del": 1700, "dev": 1},
    ]}).encode()
    with mock.patch("urllib.request.urlopen",
                    side_effect=[_FakeResp(sync), _FakeResp(fetch)]):
        r = lightning_bridge.collect(gap_s=0)
    assert r.channel == "lightning_bridge" and r.offline is False
    assert r.metrics["source"] == "blitzortung-via-lightningmaps-xhr"
    assert r.metrics["n_strikes"] == 2  # deduped by id, bad entry dropped
    assert r.metrics["n_entries"] == 5
    assert r.metrics["window_s"] == 151.3  # (-3294 - -154585) / 1000
    assert r.metrics["rate_per_s"] == round(2 / 151.291, 3)
    assert r.metrics["latest_lat"] == 34.080701
    assert r.metrics["latest_lon"] == 33.855460
    assert r.metrics["median_del_ms"] == 1762.5
    assert "NOT a global census" in r.notes
    assert "Aggregates only" in r.notes
    assert not r.anomaly_flag


def test_lightning_lmo_source_down_offline():
    # XHR endpoint unreachable: offline, error named, nothing claimed
    from unittest import mock

    from ars_core.channels import lightning_bridge
    with mock.patch("urllib.request.urlopen",
                    side_effect=RuntimeError("down")):
        r = lightning_bridge.collect(gap_s=0)
    assert r.offline is True and r.anomaly_flag is False
    assert "RuntimeError" in r.metrics["error"]
    assert "no strikes claimed" in r.notes


def test_lightning_lmo_empty_payload_offline():
    # sync answers but both fetches return a bare cursor with no 'd':
    # offline, not zero-strikes-as-live
    import json
    from unittest import mock

    from ars_core.channels import lightning_bridge
    sync = json.dumps({"s": 5405420}).encode()
    bare = json.dumps({"s": 5406056, "w": 500}).encode()
    with mock.patch("urllib.request.urlopen", side_effect=[
            _FakeResp(sync), _FakeResp(bare),
            _FakeResp(sync), _FakeResp(bare)]):
        r = lightning_bridge.collect(gap_s=0)
    assert r.offline is True and r.anomaly_flag is False
    assert "no strike payload" in r.metrics["error"]
    assert "no strikes claimed" in r.notes


def test_lightning_bridge_snapshot_live_and_stale():
    # the bridge path still works when a URL is supplied: fresh
    # snapshot live, >6 h snapshot offline (stale, never live)
    import datetime
    import json
    from unittest import mock

    from ars_core.channels import lightning_bridge
    now = datetime.datetime.now(datetime.timezone.utc)
    fresh = json.dumps({
        "generated_utc": now.isoformat().replace("+00:00", "Z"),
        "window_s": 45, "n_strikes": 3,
        "strikes": [{"t": 1, "lat": 10.0, "lon": 20.0}]}).encode()
    with mock.patch("urllib.request.urlopen",
                    return_value=_FakeResp(fresh)):
        r = lightning_bridge.collect(
            bridge_url="https://example.invalid/lightning-latest.json")
    assert r.offline is False
    assert r.metrics["source"] == "blitzortung-via-bridge"
    assert r.metrics["n_strikes"] == 1
    stale = json.dumps({
        "generated_utc": (now - datetime.timedelta(hours=7)).isoformat()
        .replace("+00:00", "Z"),
        "window_s": 45, "n_strikes": 3,
        "strikes": [{"t": 1, "lat": 10.0, "lon": 20.0}]}).encode()
    with mock.patch("urllib.request.urlopen",
                    return_value=_FakeResp(stale)):
        r = lightning_bridge.collect(
            bridge_url="https://example.invalid/lightning-latest.json")
    assert r.offline is True
    assert r.metrics["error"] == "bridge snapshot stale"
    assert "not live data" in r.notes


def test_survey_wires_all_new_channels_mocked_live():
    # full live-path wiring with every collect() mocked: no network,
    # no microphone. Proves the Step-2, Step-3 and Step-4 channels are
    # actually invoked by _run_channels_once(simulate=False) and that
    # live_rng sits BESIDE rng_entropy rather than replacing it.
    from contextlib import ExitStack
    from unittest import mock

    modules = [
        "usgs_seismic", "noaa_geomag", "noaa_solar", "openmeteo_weather",
        "bitcoin_substrate", "radio_stream", "harmonic_resonance",
        "full_spectrum",
        "geometric_resonance", "intermagnet", "nmdb_oulu", "kyoto_dst",
        "glotec", "drap", "rtsw_mag", "ace_swepam", "tomsk_schumann",
        "cumiana_vlf", "cumiana_geophone", "live_rng", "ligo_gwosc",
        "icecube_alerts", "internet_backbone", "modis_ndvi",
        "market_substrate", "bgs_telluric", "ibm_quantum",
        "ncei_weather", "telluric_proxy", "lightning_bridge",
        "rng_entropy", "audio_spectrum",
    ]
    with ExitStack() as stack:
        for name in modules:
            mod = getattr(ars_cli, name)
            reading = ChannelReading(
                timestamp_utc="2026-11-29T00:00:00Z", channel=name,
                metrics={}, anomaly_flag=False, notes="mocked",
                offline=True)
            stack.enter_context(mock.patch.object(
                mod, "collect", return_value=reading))
        readings = ars_cli._run_channels_once(simulate=False)
    names = {r.channel for r in readings}
    for expected in ("live_rng", "ligo_gwosc", "icecube_alerts",
                     "internet_backbone", "modis_ndvi",
                     "market_substrate", "bgs_telluric", "ibm_quantum",
                     "ncei_weather", "telluric_proxy", "lightning_bridge",
                     "full_spectrum"):
        assert expected in names, f"{expected} missing from live survey"
    assert "rng_entropy" in names  # local measurement kept beside live_rng
    assert "openmeteo_weather" in names  # NCEI sits beside it, not over it
    assert len(readings) == 33


def test_new_channels_never_flag_tiers_simulated():
    # the four Step-4 channels carry no screening gate and feed no
    # tier rule: a simulated pass must produce zero tier hits at all
    from ars_core.tiers import evaluate_tiers
    readings = ars_cli._run_channels_once(simulate=True)
    assert len(readings) == 33
    verdict = evaluate_tiers(readings)
    assert verdict.tier1_hits == []
    assert verdict.tier2_hits == []
    for name in ("bgs_telluric", "ibm_quantum", "ncei_weather",
                 "telluric_proxy", "lightning_bridge",
                 "full_spectrum"):
        assert name not in verdict.summary


def test_audio_spectrum_synth_is_labelled_offline():
    # bare collect() analyses the deterministic 440 Hz test tone: it must
    # never be reported as live audio
    r = audio_spectrum.collect()
    assert r.offline is True
    assert r.metrics["synthetic"] is True
    assert r.metrics["source"] == "synthetic_test_tone"
    assert "SYNTHETIC" in r.notes and "no live audio" in r.notes
    assert not r.anomaly_flag  # 2 s / 440 Hz cannot trip any tier screen


def test_rng_entropy_labelled_local_machine():
    r = rng_entropy.collect(n_bytes=10_000)
    assert "local-machine" in r.metrics["source"]
    assert "NOT the GCP network" in r.metrics["source"]
    assert "local-machine entropy" in r.notes
    assert r.metrics["os.urandom"]["chi2_p"] > 1e-6


def test_selftest_survives_string_valued_source_metric():
    """Regression: ``python tools/ars.py selftest`` crashed (exit 1) at
    cli.py:571 with ``TypeError: string indices must be integers``.

    ``rng_entropy.collect()`` puts a string-valued ``"source"``
    provenance label into ``metrics`` alongside the per-source dicts,
    and ``cmd_selftest`` assumed every metrics value was a dict with
    ``"chi2_p"``. This runs the exact selftest path and requires exit
    0; on the old code it raises TypeError before any check completes.
    """
    import argparse
    assert isinstance(rng_entropy.collect(n_bytes=10_000).metrics["source"], str)
    assert ars_cli.cmd_selftest(argparse.Namespace()) == 0


def test_survey_persists_metrics_archive():
    import argparse
    from unittest import mock
    fake = ars_cli._run_channels_once(simulate=True)
    assert len(fake) == 33
    calls: dict = {}
    with tempfile.TemporaryDirectory() as td:
        jp = os.path.join(td, "journal.jsonl")
        args = argparse.Namespace(minutes=0.0, loops=1, simulate=False,
                                  journal=jp)
        with mock.patch.object(ars_cli, "_run_channels_once",
                               return_value=fake), \
             mock.patch.object(ars_cli, "append_transients",
                               return_value=0), \
             mock.patch.object(ars_cli, "read_registry", return_value=[]), \
             mock.patch.object(ars_cli, "find_recurrences",
                               return_value=[]), \
             mock.patch.object(ars_cli, "append_readings") as m:
            def _capture(readings, pass_id):
                calls["n"] = len(readings)
                calls["pass_id"] = pass_id
                return len(readings)
            m.side_effect = _capture
            assert ars_cli.cmd_survey(args) == 0
        assert calls["n"] == 33
        entries = journal.read_entries(jp)
        assert len(entries) == 1
        # archive pass joins exactly to its journal entry
        assert calls["pass_id"] == entries[0]["hash"]


def test_audio_spectrum_spike_and_coherent():
    sr = 44100
    # Tier-1: 6 dB spike at a null frequency (280 Hz)
    t = np.arange(2 * sr) / sr
    x = 0.3 * np.sin(2 * np.pi * 280.0 * t) \
        + 0.001 * np.random.default_rng(3).standard_normal(t.shape[0])
    spikes = audio_spectrum.detect_spikes(x, sr)
    assert any(abs(s["freq_hz"] - 280.0) < 1e-6 for s in spikes)

    # Tier-2: coherent 13.00 Hz tone, 12 s, drift << 0.1 Hz
    t = np.arange(12 * sr) / sr
    x = 0.3 * np.sin(2 * np.pi * 13.00 * t) \
        + 0.01 * np.random.default_rng(4).standard_normal(t.shape[0])
    coh = audio_spectrum.coherent_tone_13hz(x, sr)
    assert coh["detected"], coh
    assert coh["drift_hz"] < 0.1


def test_mic_capture_informative_error():
    import importlib.util
    if importlib.util.find_spec("sounddevice") is not None:
        return  # hardware stack present: nothing to assert in CI
    try:
        audio_spectrum.capture_mic(seconds=0.1)
    except RuntimeError as exc:
        assert "sounddevice" in str(exc)
    else:
        raise AssertionError("capture_mic should raise without sounddevice")


# --------------------------------------------------------------------------
# new channels: solar X-ray, weather grid, public radio, bitcoin substrate
# --------------------------------------------------------------------------

def test_noaa_solar_offline_fixture():
    noaa_solar.requests = None
    try:
        r = noaa_solar.collect()
    finally:
        import importlib
        importlib.reload(noaa_solar)
    assert r.offline
    assert r.channel == "noaa_solar"
    assert r.metrics["current_class"].startswith("B")
    assert r.metrics["x_flares_24h"] == 0
    assert not r.anomaly_flag  # recorded fixture is solar-quiet


def test_noaa_solar_class_of_flux():
    assert noaa_solar.class_of_flux(2.4e-4) == "X2.4"
    assert noaa_solar.class_of_flux(5.0e-6) == "C5.0"
    assert noaa_solar.class_of_flux(1.94e-7) == "B1.9"
    assert noaa_solar.class_of_flux(1.2e-8) == "A1.2"


def test_noaa_solar_flag_logic():
    now = datetime(2026, 10, 4, 5, 0, tzinfo=timezone.utc)
    xray = [{"time_tag": "2026-10-04T05:00:00Z", "flux": 1.2e-4,
             "satellite": 18}]

    def flare(mc, mt="2026-10-04T04:00:00Z"):
        return {"max_time": mt, "max_class": mc, "max_xrlong": 1.2e-4}

    out = noaa_solar._analyze([flare("X1.2")], xray, now)
    assert out["anomaly_flag"] and out["metrics"]["x_flares_24h"] == 1
    out = noaa_solar._analyze([flare("M1.0"), flare("M2.1"), flare("M5.0")],
                              xray, now)
    assert out["anomaly_flag"] and out["metrics"]["m_flares_24h"] == 3
    out = noaa_solar._analyze([flare("C2.0"), flare("M1.0")], xray, now)
    assert not out["anomaly_flag"]
    # stale flares (outside the 24h window) must not count
    out = noaa_solar._analyze([flare("X9.9", "2026-09-20T04:00:00Z")],
                              xray, now)
    assert not out["anomaly_flag"]
    assert out["metrics"]["x_flares_24h"] == 0


def test_openmeteo_offline_fixture():
    openmeteo_weather.requests = None
    try:
        r = openmeteo_weather.collect()
    finally:
        import importlib
        importlib.reload(openmeteo_weather)
    assert r.offline
    assert r.channel == "openmeteo_weather"
    assert r.metrics["n_stations"] == 8
    assert "max_abs_z" in r.metrics
    assert all(s["name"] for s in r.metrics["stations"])
    # flag must be consistent with the extreme-station count, whatever the
    # recorded weather was doing (no calm-weather assumption baked in)
    assert r.anomaly_flag == (r.metrics["n_extreme"] >= 2)


def test_openmeteo_zscore_and_flag():
    series = [1013.0 + (i % 5) * 0.2 for i in range(48)]
    calm_z = openmeteo_weather._pressure_z(1013.4, series)
    assert abs(calm_z) < 1.0
    storm_z = openmeteo_weather._pressure_z(1045.0, series)
    assert storm_z > 3.0

    def st(name, p):
        return {"name": name,
                "current": {"pressure_msl": p, "temperature_2m": 20.0,
                            "wind_speed_10m": 10.0},
                "hourly": {"pressure_msl": series}}

    out = openmeteo_weather._analyze([st("a", 1045.0), st("b", 1045.0),
                                      st("c", 1013.4)])
    assert out["anomaly_flag"] and out["metrics"]["n_extreme"] == 2
    out = openmeteo_weather._analyze([st("a", 1013.4), st("b", 1013.4),
                                      st("c", 1013.4)])
    assert not out["anomaly_flag"]


def test_radio_stream_offline_no_fabrication():
    # streams=[] skips candidates; requests=None kills the directory
    # fallback -> must report offline, never invent spectrum
    radio_stream.requests = None
    try:
        r = radio_stream.collect(streams=[])
    finally:
        import importlib
        importlib.reload(radio_stream)
    assert r.offline
    assert r.channel == "radio_stream"
    assert not r.anomaly_flag
    assert "no public stream captured" in r.notes


def test_radio_stream_spike_detection():
    sr = 44100
    t = np.arange(3 * sr) / sr
    x = 0.25 * np.sin(2 * np.pi * 420.0 * t) \
        + 0.001 * np.random.default_rng(11).standard_normal(t.shape[0])
    metrics = radio_stream._analyze(x, sr)
    assert any(abs(s["freq_hz"] - 420.0) < 1e-6 for s in metrics["spikes"])
    assert metrics["rms"] > 0
    assert 0.0 <= metrics["spectral_flatness"] <= 1.0


def test_bitcoin_offline_fixture():
    bitcoin_substrate.requests = None
    try:
        r = bitcoin_substrate.collect()
    finally:
        import importlib
        importlib.reload(bitcoin_substrate)
    assert r.offline
    assert r.channel == "bitcoin_substrate"
    assert r.metrics["tip_height"] > 900_000
    assert r.metrics["hashrate_3d_avg_ehs"] > 100.0
    assert not r.anomaly_flag  # recorded fixture is fee-quiet


def test_bitcoin_congestion_flag():
    out = bitcoin_substrate._analyze(
        969801,
        {"fastestFee": 62, "halfHourFee": 40, "hourFee": 20},
        {"count": 160000, "vsize": 9e7},
        {"currentHashrate": 9.5e20, "hashrates": []})
    assert out["anomaly_flag"]
    assert "fee congestion" in out["notes"]
    out = bitcoin_substrate._analyze(
        969801,
        {"fastestFee": 2, "halfHourFee": 1, "hourFee": 1},
        {"count": 77002, "vsize": 4.1e7},
        {"currentHashrate": 9.5e20, "hashrates": []})
    assert not out["anomaly_flag"]


def test_tiers_new_environmental_rules():
    def rd(ch, metrics):
        return ChannelReading(timestamp_utc="2024-01-01T00:00:00Z",
                              channel=ch, metrics=metrics)

    v = evaluate_tiers([rd("usgs_seismic", {"rate_zscore": 4.2})])
    assert "t1_quake_rate" in v.tier1_hits
    v = evaluate_tiers([rd("noaa_geomag", {"kp_latest": 7.33})])
    assert "t1_geomag_storm_major" in v.tier1_hits
    v = evaluate_tiers([rd("noaa_solar",
                           {"x_flares_24h": 1, "m_flares_24h": 0})])
    assert "t1_solar_x" in v.tier1_hits
    v = evaluate_tiers([rd("radio_stream",
                           {"spikes": [{"freq_hz": 280.0,
                                        "excess_db": 9.1}]})])
    assert "t1_null_spike" in v.tier1_hits

    # quiet readings -> no tier-1 hits
    v = evaluate_tiers([rd("usgs_seismic", {"rate_zscore": 0.5}),
                        rd("noaa_geomag", {"kp_latest": 2.0}),
                        rd("noaa_solar", {"x_flares_24h": 0,
                                          "m_flares_24h": 1})])
    assert not v.tier1_hits


# --------------------------------------------------------------------------
# harmonic + geometric resonance channels
# --------------------------------------------------------------------------

def _synth_harmonic_series(sr=44100, seconds=3.0, f0=110.0):
    t = np.arange(int(sr * seconds)) / sr
    x = sum(0.2 * np.sin(2 * np.pi * f0 * k * t) for k in (1, 2, 3, 4))
    x = x + 0.002 * np.random.default_rng(21).standard_normal(t.shape[0])
    return x, sr


def test_harmonic_synth_series_detected():
    x, sr = _synth_harmonic_series()
    a = harmonic_resonance.analyze_harmonicity(x, sr)
    assert abs(a["fundamental_hz"] - 110.0) < 2.0, a
    assert a["n_harmonics"] >= 3, a
    assert a["harmonicity_score"] >= 3 / 7


def test_harmonic_noise_not_a_code():
    sr = 44100
    x = np.random.default_rng(22).standard_normal(3 * sr)
    a = harmonic_resonance.analyze_harmonicity(x, sr)
    assert a["n_harmonics"] < 3, a


def test_harmonic_offline_no_fabrication():
    # the stream resolver lives in radio_stream: null both modules
    harmonic_resonance.requests = None
    radio_stream.requests = None
    try:
        r = harmonic_resonance.collect(streams=[])
    finally:
        import importlib
        importlib.reload(harmonic_resonance)
        importlib.reload(radio_stream)
    assert r.offline
    assert r.channel == "harmonic_resonance"
    assert not r.anomaly_flag


def test_clark_evans_regular_grid():
    g = np.linspace(-5, 5, 8)
    lon, lat = np.meshgrid(g, g)
    ce = geometric_resonance.clark_evans(lon.ravel(), lat.ravel())
    assert ce["R"] > 1.5, ce
    assert ce["z"] > 3.09, ce


def test_clark_evans_clustered_not_regular():
    rng = np.random.default_rng(23)
    centers = [(-3, -3), (3, 3), (-3, 3), (3, -3), (0, 0)]
    pts = np.vstack([np.array(c) + 0.05 * rng.standard_normal((20, 2))
                     for c in centers])
    ce = geometric_resonance.clark_evans(pts[:, 0], pts[:, 1])
    assert ce["R"] < 1.0, ce
    assert ce["z"] < 3.09, ce


def test_lomb_scargle_finds_periodicity():
    # 10 days of events, rate modulated at 24 h
    rng = np.random.default_rng(24)
    times = []
    for h in range(240):
        n = 4 if (h % 24) < 6 else 0
        times += list((h + rng.random(n)) * 3600.0)
    times = np.array(sorted(times))
    ls = geometric_resonance.lomb_scargle_screen(times, 0.0, 10 * 86400.0)
    assert ls["available"]
    assert ls["flag"], ls
    assert abs(ls["best_period_h"] - 24.0) < 2.0, ls


def test_lomb_scargle_quiet_on_uniform():
    rng = np.random.default_rng(25)
    times = np.sort(rng.random(300) * 10 * 86400.0)
    ls = geometric_resonance.lomb_scargle_screen(times, 0.0, 10 * 86400.0)
    assert ls["available"]
    assert not ls["flag"], ls


def test_geometric_offline_fixture():
    geometric_resonance.requests = None
    try:
        r = geometric_resonance.collect()
    finally:
        import importlib
        importlib.reload(geometric_resonance)
    assert r.offline
    assert r.channel == "geometric_resonance"
    assert r.metrics["n_events"] == 120
    assert "R" in r.metrics["spatial"]
    assert "fap" in r.metrics["temporal"] or \
        "note" in r.metrics["temporal"]
    # flag must match the sub-screen outcomes, whatever the fixture holds
    spatial_hit = r.metrics["spatial"].get("z", 0) > 3.09
    temporal_hit = bool(r.metrics["temporal"].get("flag"))
    assert r.anomaly_flag == (spatial_hit or temporal_hit)


def test_tiers_harmonic_geometric_rules():
    def rd(ch, metrics):
        return ChannelReading(timestamp_utc="2024-01-01T00:00:00Z",
                              channel=ch, metrics=metrics)

    v = evaluate_tiers([rd("harmonic_resonance", {"persistent": True})])
    assert "t1_harmonic_code" in v.tier1_hits
    v = evaluate_tiers([rd("harmonic_resonance", {"persistent": False})])
    assert "t1_harmonic_code" not in v.tier1_hits

    v = evaluate_tiers([rd("geometric_resonance",
                           {"spatial": {"z": 4.5},
                            "temporal": {"flag": False}})])
    assert "t1_geometric_regular" in v.tier1_hits
    v = evaluate_tiers([rd("geometric_resonance",
                           {"spatial": {"z": -8.0},
                            "temporal": {"flag": True,
                                         "best_period_h": 24.0}})])
    assert "t1_geometric_regular" in v.tier1_hits
    v = evaluate_tiers([rd("geometric_resonance",
                           {"spatial": {"z": -8.0},
                            "temporal": {"flag": False}})])
    assert "t1_geometric_regular" not in v.tier1_hits


def test_decode_reply_checked_refuses_silence_and_noise():
    """The gated decoder must refuse silence/noise, accept real signals."""
    import numpy as np
    from ars_core.beacon import (DEFAULT_SR, decode_reply_checked,
                                 encode_reply)
    silence = np.zeros(13 * DEFAULT_SR)
    trits, snr = decode_reply_checked(silence)
    assert trits is None and snr <= 0.0
    rng = np.random.default_rng(7)
    noise = 0.001 * rng.standard_normal(13 * DEFAULT_SR)
    trits, snr = decode_reply_checked(noise)
    assert trits is None and snr < 6.0
    msg = [2, 0, 1, 2, 2, 0, 0, 1, 0, 1, 2, 0, 1]
    trits, snr = decode_reply_checked(encode_reply(msg))
    assert trits == msg and snr >= 20.0


# --------------------------------------------------------------------------
# signal_perfection: the perfection screen
# --------------------------------------------------------------------------

def _synth_harmonic(sr, seconds, f0, inharmonicity_B=0.0, vibrato=None,
                    drift_cents=0.0, seed=0):
    """Deterministic pitched test signal.

    inharmonicity_B: partials at k*f0*sqrt(1+B*k^2) (piano-like stretch).
    vibrato: (rate_hz, depth_cents) or None.
    drift_cents: total linear pitch drift across the signal.
    """
    rng = np.random.default_rng(seed)
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float64) / sr
    cents_mod = np.zeros(n)
    if vibrato is not None:
        rate, depth = vibrato
        cents_mod += depth * np.sin(2 * np.pi * rate * t)
    cents_mod += np.linspace(0.0, drift_cents, n)
    freq_mult = 2.0 ** (cents_mod / 1200.0)
    # integrate instantaneous frequency -> phase (handles FM correctly)
    phase = 2 * np.pi * np.cumsum(f0 * freq_mult) / sr
    x = np.zeros(n)
    for k in range(1, 7):
        fk = k * f0 * np.sqrt(1.0 + inharmonicity_B * k * k)
        # scale phase by the stretched ratio so partials track the FM
        x += (0.5 / k) * np.sin(phase * (fk / f0))
    x += 0.002 * rng.standard_normal(n)
    return x / max(1e-9, float(np.max(np.abs(x)))) * 0.5


def test_perfection_structured_exact():
    from ars_core.channels import signal_perfection as sp
    sr, f0 = 8000, 175.0
    x = _synth_harmonic(sr, 10.0, f0)
    r = sp.analyze_perfection(x, sr)
    assert r["verdict"] == "structured", r
    assert r["f0_drift_cents_std"] < 2.0, r
    assert r["vibrato_detected"] is False
    assert r["perfection_score"] > 0.8, r


def test_perfection_pure_tone_structured():
    from ars_core.channels import signal_perfection as sp
    sr = 8000
    t = np.arange(10 * sr, dtype=np.float64) / sr
    x = 0.5 * np.sin(2 * np.pi * 440.0 * t)
    r = sp.analyze_perfection(x, sr)
    assert r["verdict"] == "structured", r
    assert r["n_harmonics_measured"] == 0  # pure tone: drift-only judgement


def test_perfection_natural_vibrato():
    from ars_core.channels import signal_perfection as sp
    sr = 8000
    x = _synth_harmonic(sr, 10.0, 220.0, vibrato=(5.5, 60.0),
                        drift_cents=20.0, seed=1)
    r = sp.analyze_perfection(x, sr)
    assert r["verdict"] == "natural", r
    assert r["vibrato_detected"] is True, r
    assert r["vibrato_rate_hz"] is not None
    assert abs(r["vibrato_rate_hz"] - 5.5) < 1.0, r


def test_perfection_natural_inharmonic():
    from ars_core.channels import signal_perfection as sp
    sr = 8000
    x = _synth_harmonic(sr, 10.0, 110.0, inharmonicity_B=0.004,
                        drift_cents=8.0, seed=2)
    r = sp.analyze_perfection(x, sr)
    assert r["verdict"] == "natural", r
    assert r["inharmonicity_cents"] is not None
    assert r["inharmonicity_cents"] > 25.0, r


def test_perfection_indeterminate_noise():
    from ars_core.channels import signal_perfection as sp
    rng = np.random.default_rng(3)
    x = 0.01 * rng.standard_normal(10 * 8000)
    r = sp.analyze_perfection(x, 8000)
    assert r["verdict"] == "indeterminate", r
    r2 = sp.analyze_perfection(np.zeros(8000), 8000)
    assert r2["verdict"] == "indeterminate", r2


def test_radio_stream_perfection_wired():
    from ars_core.channels import radio_stream
    from ars_core.channels import signal_perfection as sp  # noqa: F401
    sr = radio_stream.SAMPLE_RATE
    x = _synth_harmonic(sr, 10.0, 175.0)
    m = radio_stream._analyze(x, sr)
    assert "perfection" in m, m.keys()
    assert m["perfection"]["verdict"] == "structured", m["perfection"]


# --------------------------------------------------------------------------
# provenance cross-check (broadcaster-declared now-playing)
# --------------------------------------------------------------------------

def test_icy_block_parse():
    from ars_core.provenance import parse_icy_block
    block = b"StreamTitle='Miles Davis - So What';StreamUrl='';"
    block += b"\x00" * (64 - len(block))
    assert parse_icy_block(block) == "Miles Davis - So What"
    assert parse_icy_block(b"") is None
    assert parse_icy_block(b"\x00" * 32) is None
    assert parse_icy_block(b"StreamTitle='';") is None


def test_fetch_now_playing_paths():
    import io
    from ars_core import provenance

    class _Resp:
        def __init__(self, headers, payload):
            self.headers = headers
            self.raw = io.BytesIO(payload)

        def raise_for_status(self):
            pass

        def close(self):
            pass

    block = b"StreamTitle='A - B';"
    block += b"\x00" * (32 - len(block))
    payload = b"\x00" * 16 + bytes([2]) + block

    class _FakeRequests:
        @staticmethod
        def get(url, **kw):
            return _Resp({"icy-metaint": "16"}, payload)

    orig = provenance.requests
    try:
        provenance.requests = _FakeRequests
        assert provenance.fetch_now_playing("http://x") == "A - B"

        class _NoMeta:
            @staticmethod
            def get(url, **kw):
                return _Resp({}, payload)

        provenance.requests = _NoMeta
        assert provenance.fetch_now_playing("http://x") is None

        class _Boom:
            @staticmethod
            def get(url, **kw):
                raise RuntimeError("network down")

        provenance.requests = _Boom
        assert provenance.fetch_now_playing("http://x") is None
    finally:
        provenance.requests = orig


# --------------------------------------------------------------------------
# SomaFM song-log fallback (ICY silent -> station's published song log)
# --------------------------------------------------------------------------

_SONGLOG_XML = b"""<?xml version="1.0" encoding="ISO-8859-1"?>
<songs id="groovesalad">
<song><title><![CDATA[Existence]]></title><artist><![CDATA[Ascendant]]></artist>
<album><![CDATA[Aethereal]]></album><date>1793919098</date></song>
<song><title><![CDATA[Thin Air]]></title><artist><![CDATA[Baby Mammoth]]></artist>
<album><![CDATA[Thin Air]]></album><date>1793919468</date></song>
<song><title><![CDATA[Autumn]]></title><artist><![CDATA[Rena Jones]]></artist>
<album><![CDATA[Transmigration]]></album><date>1794549845</date></song>
</songs>"""


def test_parse_somafm_songlog():
    import datetime
    from ars_core.provenance import parse_somafm_songlog
    utc = datetime.timezone.utc
    # 2026-11-05 22:55 UTC sits inside Ascendant - Existence (22:51:38-22:57:48)
    at = datetime.datetime(2026, 11, 5, 22, 55, 9, tzinfo=utc)
    assert parse_somafm_songlog(_SONGLOG_XML, at) == "Ascendant - Existence"
    at2 = datetime.datetime(2026, 11, 5, 22, 58, 0, tzinfo=utc)
    assert parse_somafm_songlog(_SONGLOG_XML, at2) == "Baby Mammoth - Thin Air"
    # before the earliest logged start: unresolvable, never a guess
    at0 = datetime.datetime(2026, 11, 5, 22, 0, 0, tzinfo=utc)
    assert parse_somafm_songlog(_SONGLOG_XML, at0) is None
    assert parse_somafm_songlog(b"", at) is None
    assert parse_somafm_songlog(b"<not xml", at) is None


def test_resolve_now_playing_songlog_fallback():
    import datetime
    import io
    from ars_core import provenance

    class _Resp:
        def __init__(self, headers, payload, content=b""):
            self.headers = headers
            self.raw = io.BytesIO(payload)
            self.content = content

        def raise_for_status(self):
            pass

        def close(self):
            pass

    payload = b"\x00" * 16 + bytes([0])  # ICY block length 0 -> no title

    class _FakeRequests:
        def __init__(self):
            self.fetched = []

        def get(self, url, **kw):
            self.fetched.append(url)
            if "somafm.com/songs" in url:
                return _Resp({}, b"", _SONGLOG_XML)
            return _Resp({}, payload)

    orig = provenance.requests
    try:
        fake = _FakeRequests()
        provenance.requests = fake
        at = datetime.datetime(2026, 11, 5, 22, 55, 9,
                               tzinfo=datetime.timezone.utc)
        title, source = provenance.resolve_now_playing(
            "https://ice1.somafm.com/groovesalad-128-mp3",
            "SomaFM Groove Salad", at)
        assert (title, source) == ("Ascendant - Existence", "songlog")
        # non-SomaFM stream with silent ICY: no song-log attempt
        fake.fetched.clear()
        title2, source2 = provenance.resolve_now_playing(
            "https://stream.srg-ssr.ch/m/rsj/mp3_128",
            "Radio Swiss Jazz", at)
        assert (title2, source2) == (None, "undeclared")
        assert not any("somafm.com/songs" in u for u in fake.fetched)
    finally:
        provenance.requests = orig


def test_provenance_line_songlog():
    v = evaluate_tiers([_radio_reading(
        now_playing="Ascendant - Existence",
        provenance="broadcaster_declared_songlog")])
    assert "t1_null_spike" in v.tier1_hits
    assert "song log" in v.summary, v.summary
    assert "UNACCOUNTED" not in v.summary


def _radio_reading(**metrics):
    base = {"spikes": [{"freq_hz": 175.0, "db": 9.0}],
            "stream_name": "Radio Swiss Jazz"}
    base.update(metrics)
    return ChannelReading(timestamp_utc="2026-10-20T00:00:00Z",
                          channel="radio_stream", metrics=base,
                          anomaly_flag=True, notes="", offline=False)


def test_provenance_line_declared():
    v = evaluate_tiers([_radio_reading(
        now_playing="Nils Landgren - Funky ABBA",
        provenance="broadcaster_declared")])
    assert "t1_null_spike" in v.tier1_hits
    assert "broadcaster-declared" in v.summary, v.summary
    assert "UNACCOUNTED" not in v.summary


def test_provenance_line_unaccounted():
    v = evaluate_tiers([_radio_reading(now_playing=None,
                                       provenance="undeclared")])
    assert "t1_null_spike" in v.tier1_hits
    assert "UNACCOUNTED" in v.summary, v.summary


def test_provenance_line_harmonic_and_acoustic_exempt():
    harm = ChannelReading(
        timestamp_utc="2026-10-20T00:00:00Z", channel="harmonic_resonance",
        metrics={"persistent": True, "stream_name": "Radio Swiss Jazz",
                 "now_playing": " house band set",
                 "provenance": "broadcaster_declared"},
        anomaly_flag=True, notes="", offline=False)
    v = evaluate_tiers([harm])
    assert "t1_harmonic_code" in v.tier1_hits
    assert "broadcaster-declared" in v.summary, v.summary
    # an acoustic (non-radio) spike carries no provenance line
    ac = ChannelReading(
        timestamp_utc="2026-10-20T00:00:00Z", channel="audio_spectrum",
        metrics={"spikes": [{"freq_hz": 420.0, "db": 8.0}]},
        anomaly_flag=True, notes="", offline=False)
    v2 = evaluate_tiers([ac])
    assert "t1_null_spike" in v2.tier1_hits
    assert "provenance [" not in v2.summary, v2.summary


# --------------------------------------------------------------------------
# transient registry
# --------------------------------------------------------------------------

def _harmonic_reading(c1, c2, persistent=False, **kw):
    m = {"capture_1": c1, "capture_2": c2, "persistent": persistent,
         "stream_name": "Radio Swiss Jazz", "now_playing": None,
         "provenance": "undeclared"}
    m.update(kw)
    return ChannelReading(timestamp_utc="2026-10-20T00:00:00Z",
                          channel="harmonic_resonance", metrics=m,
                          anomaly_flag=persistent, notes="", offline=False)


def test_extract_transients():
    from ars_core.transients import extract_transients
    cap = lambda f0, n: {"fundamental_hz": f0, "n_harmonics": n}  # noqa: E731
    # non-persistent stack: still kept (that is the registry's point)
    out = extract_transients([_harmonic_reading(cap(61.8, 4), cap(91.0, 0))])
    assert len(out) == 1 and out[0]["kind"] == "harmonic_stack"
    assert out[0]["f0_hz"] == 61.8 and out[0]["persistent"] is False
    # persistent stack: kept, marked persistent
    out = extract_transients([_harmonic_reading(cap(65.4, 4), cap(65.4, 5),
                                                persistent=True)])
    assert len(out) == 1 and out[0]["persistent"] is True
    assert out[0]["n_harmonics"] == 5
    # below the harmonic bar: nothing kept
    assert extract_transients([_harmonic_reading(cap(110.0, 2),
                                                 cap(110.0, 2))]) == []
    # radio spikes kept; quiet radio not; structured tone kept
    out = extract_transients([_radio_reading()])
    assert [e["kind"] for e in out] == ["null_spike"]
    assert out[0]["freqs_hz"] == [175]
    quiet = _radio_reading(spikes=[], perfection={"verdict": "natural"})
    assert extract_transients([quiet]) == []
    structured = _radio_reading(
        spikes=[], perfection={"verdict": "structured",
                                "f0_median_hz": 440.0,
                                "perfection_score": 0.97})
    out = extract_transients([structured])
    assert [e["kind"] for e in out] == ["structured_tone"]
    # offline readings never contribute
    off = _harmonic_reading(cap(61.8, 4), cap(61.8, 4))
    off.offline = True
    assert extract_transients([off]) == []


def test_registry_recurrence():
    from ars_core.transients import (append_transients, find_recurrences,
                                     read_registry)
    stack = lambda d, f0: {"ts": f"2026-10-{d:02d}T03:00:00Z",  # noqa: E731
                           "kind": "harmonic_stack", "f0_hz": f0,
                           "n_harmonics": 4}
    spike = lambda d: {"ts": f"2026-10-{d:02d}T03:00:00Z",  # noqa: E731
                       "kind": "null_spike", "freqs_hz": [175, 420]}
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "reg.jsonl")
        assert append_transients([], path) == 0
        assert not os.path.exists(path)
        entries = [stack(1, 100.0), stack(3, 100.8), stack(5, 101.6),
                   stack(2, 200.0), stack(4, 200.0)]
        assert append_transients(entries, path) == 5
        assert read_registry(path) == entries
        pats = find_recurrences(read_registry(path))
        # 100 Hz cluster spans 3 days -> pattern; 200 Hz only 2 -> none
        assert len(pats) == 1, pats
        assert pats[0]["kind"] == "harmonic_stack"
        assert pats[0]["distinct_days"] == 3
        # null spikes need 5 distinct days at the same freq set
        append_transients([spike(d) for d in (1, 2, 3, 4)], path)
        assert not any(p["kind"] == "null_spike"
                       for p in find_recurrences(read_registry(path)))
        append_transients([spike(6)], path)
        pats = find_recurrences(read_registry(path))
        assert any(p["kind"] == "null_spike" and p["distinct_days"] == 5
                   for p in pats), pats


def test_recurrence_archive_history():
    """A pattern is only 'first-time' relative to the registry file.

    Regression test for 2026-11-29: the Bb1 harmonic-stack pattern
    (58.3 Hz) was reported first-time after the 2026-11-16/17 registry
    rotation wiped 918 entries, while the metrics archive held matching
    captures from Oct 31 / Nov 3. History from the archive must mark
    such a pattern previously_logged without changing its registry
    count or day span (archive rows are per-capture, registry rows are
    per-survey best captures -- mixing them would inflate both).
    """
    import json

    from ars_core.transients import (find_recurrences, format_pattern,
                                     read_archive_history)
    stack = lambda ts, f0: {"ts": ts, "kind": "harmonic_stack",  # noqa: E731
                            "f0_hz": f0, "n_harmonics": 4}
    tone = lambda ts, f0: {"ts": ts, "kind": "structured_tone",  # noqa: E731
                           "f0_hz": f0, "perfection_score": 0.97}
    rec = lambda ts, ch, m, off=False: {"pass_id": "p",  # noqa: E731
                                        "timestamp_utc": ts, "channel": ch,
                                        "metrics": m, "anomaly_flag": False,
                                        "offline": off}
    with tempfile.TemporaryDirectory() as td:
        apath = os.path.join(td, "archive.jsonl")
        # missing archive -> no history, no crash
        assert read_archive_history(apath) == []
        rows = [
            # Bb1 stacks on two pre-rotation days; the below-bar second
            # captures (0 / 1 harmonics) must not count as history
            rec("2026-10-31T03:05:33Z", "harmonic_resonance",
                {"capture_1": {"fundamental_hz": 58.3, "n_harmonics": 3},
                 "capture_2": {"fundamental_hz": 59.1, "n_harmonics": 0}}),
            rec("2026-11-03T10:57:26Z", "harmonic_resonance",
                {"capture_1": {"fundamental_hz": 58.3, "n_harmonics": 4},
                 "capture_2": {"fundamental_hz": 58.2, "n_harmonics": 1}}),
            # a structured 440 Hz tone, also pre-rotation
            rec("2026-11-03T12:00:00Z", "radio_stream",
                {"perfection": {"verdict": "structured",
                                "f0_median_hz": 440.0,
                                "perfection_score": 0.97}}),
            # offline records never contribute
            rec("2026-11-03T13:00:00Z", "harmonic_resonance",
                {"capture_1": {"fundamental_hz": 58.3, "n_harmonics": 5}},
                off=True),
        ]
        with open(apath, "w") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        hist = read_archive_history(apath)
        assert [h["kind"] for h in hist] == ["harmonic_stack",
                                             "harmonic_stack",
                                             "structured_tone"], hist
        assert all(h.get("source") == "metrics_archive" for h in hist)

        entries = [
            stack("2026-11-17T14:55:47Z", 57.8),
            stack("2026-11-19T02:56:03Z", 57.9),
            stack("2026-11-19T06:55:28Z", 58.3),
            stack("2026-11-29T02:56:11Z", 58.3),
            stack("2026-11-15T06:55:00Z", 69.4),
            stack("2026-11-22T06:55:00Z", 69.4),
            stack("2026-11-28T18:55:51Z", 69.4),
            tone("2026-11-10T06:55:00Z", 440.0),
            tone("2026-11-20T06:55:00Z", 440.0),
            tone("2026-11-28T06:55:00Z", 440.0),
        ]
        pats = find_recurrences(entries, history=hist)
        by_f0 = {round(p["f0_hz"], 1): p for p in pats
                 if p["kind"] == "harmonic_stack"}
        bb1 = by_f0[58.3]
        # registry counts unchanged by history; verdict flips
        assert bb1["count"] == 4 and bb1["distinct_days"] == 3, bb1
        assert bb1["previously_logged"] is True, bb1
        assert bb1["history_count"] == 2 and bb1["history_days"] == 2, bb1
        assert bb1["history_first_seen"] == "2026-10-31T03:05:33Z", bb1
        assert bb1["history_last_seen"] == "2026-11-03T10:57:26Z", bb1
        assert "previously logged in metrics archive: 2x across 2 days, " \
               "2026-10-31..2026-11-03" in format_pattern(bb1), \
            format_pattern(bb1)
        # genuinely new shape: no archive match, verdict stays False
        new = by_f0[69.4]
        assert new["previously_logged"] is False, new
        assert new["history_count"] == 0 and new["history_days"] == 0, new
        assert "previously logged" not in format_pattern(new)
        # structured tones get the same treatment
        tone_pat = [p for p in pats if p["kind"] == "structured_tone"][0]
        assert tone_pat["previously_logged"] is True, tone_pat
        assert tone_pat["history_count"] == 1, tone_pat
        # no history passed -> previous behaviour, nothing flips
        assert all(p["previously_logged"] is False
                   for p in find_recurrences(entries)), pats


# --------------------------------------------------------------------------
# plain-python runner (kept last so every test_ above is collected)
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# image-only feeds: Tomsk Schumann, Cumiana VLF, Cumiana geophone
# --------------------------------------------------------------------------

def _approx(actual, expected, tol):
    assert abs(actual - expected) <= tol, f"{actual} != {expected} +/- {tol}"


def test_tomsk_fixture_analyze_and_offline():
    img, sha = tomsk_schumann._load_fixture()
    metrics = tomsk_schumann.analyze(
        img, sha, now=tomsk_schumann.FIXTURE_EDGE_UTC)
    assert metrics["data_edge_x"] == 1231
    assert metrics["n_data_columns"] == 1173
    _approx(metrics["band_7_83_hz_recent"], 0.462, 0.02)
    _approx(metrics["band_7_83_hz_p90_72h"], 0.532, 0.02)
    _approx(metrics["band_7_83_hz_median_72h"], 0.359, 0.02)
    _approx(metrics["band_14_1_hz_recent"], 0.326, 0.02)
    _approx(metrics["band_20_3_hz_recent"], 0.231, 0.02)
    _approx(metrics["band_26_4_hz_recent"], 0.207, 0.02)
    _approx(metrics["elf_recent_mean"], 0.194, 0.02)
    assert abs(metrics["data_edge_age_min"]) < 5.0
    _, flag = tomsk_schumann.summarize(metrics)
    assert not flag  # fixture recent 0.462 < 72h p90 0.532
    r = tomsk_schumann.collect(tomsk_url=_BAD)
    assert r.offline
    assert r.channel == "tomsk_schumann"
    assert r.metrics["data_edge_x"] == 1231
    assert not r.anomaly_flag


def test_tomsk_flag_and_stale():
    base = {"band_7_83_hz_recent": 0.4, "band_7_83_hz_p90_72h": 0.5}
    assert not tomsk_schumann.summarize(dict(base))[1]
    assert tomsk_schumann.summarize(
        dict(base, band_7_83_hz_recent=0.6))[1]
    # A data edge 60 min old is past the 30-min cutoff.
    img, sha = tomsk_schumann._load_fixture()
    stale_now = (tomsk_schumann.FIXTURE_EDGE_UTC
                 + timedelta(minutes=60))
    try:
        tomsk_schumann.analyze(img, sha, now=stale_now)
    except StaleFeedError:
        pass
    else:
        raise AssertionError("stale Tomsk edge did not raise")


def test_tomsk_second_frame():
    """The 03:53 UTC frame: edge advanced 8 cols, 72 h stats identical."""
    path = os.path.join(os.path.dirname(tomsk_schumann.__file__),
                        "fixtures", "tomsk_schumann_fixture2.jpg")
    with open(path, "rb") as fh:
        data = fh.read()
    from ars_core.channels.image_common import load_rgb, sha256_hex
    now = datetime(2026, 11, 14, 3, 55, tzinfo=timezone.utc)
    metrics = tomsk_schumann.analyze(load_rgb(data), sha256_hex(data),
                                     now=now)
    assert metrics["data_edge_x"] == 1239
    assert metrics["n_data_columns"] == 1181
    _approx(metrics["band_7_83_hz_recent"], 0.269, 0.02)
    _approx(metrics["band_7_83_hz_p90_72h"], 0.533, 0.02)
    _approx(metrics["band_7_83_hz_median_72h"], 0.359, 0.02)
    assert abs(metrics["data_edge_age_min"]) < 5.0
    assert not tomsk_schumann.summarize(metrics)[1]


def test_cumiana_vlf_second_frame():
    """The 03:45 UTC frame: gridlines scrolled left 23 px, edge stayed 698.

    Regression: the first build hardcoded gridline positions and an
    LM-implied edge, and went offline on this frame.
    """
    path = os.path.join(os.path.dirname(cumiana_vlf.__file__),
                        "fixtures", "cumiana_vlf_fixture2.jpg")
    with open(path, "rb") as fh:
        data = fh.read()
    from ars_core.channels.image_common import (load_rgb, parse_http_date,
                                                sha256_hex)
    img = load_rgb(data)
    assert cumiana_vlf._detect_gridlines(img) == [180, 360, 540]
    lm = parse_http_date("Sat, 14 Nov 2026 03:45:00 GMT")
    assert lm is not None
    metrics = cumiana_vlf.analyze(img, sha256_hex(data), lm)
    assert metrics["data_edge_x"] == 698
    _approx(metrics["vlf_low_band_recent_db"], -91.6, 0.5)
    _approx(metrics["vlf_low_band_p90_db"], -88.0, 0.5)
    _approx(metrics["vlf_low_band_median_db"], -90.3, 0.5)
    _approx(metrics["vlf_3_10khz_recent_db"], -95.8, 0.5)
    assert not cumiana_vlf.summarize(metrics)[1]


def test_tomsk_layout_rejected():
    blank = np.zeros((460, 1540, 3), dtype=np.float64)
    try:
        tomsk_schumann.analyze(blank, "0" * 64,
                               now=tomsk_schumann.FIXTURE_EDGE_UTC)
    except LayoutError:
        pass
    else:
        raise AssertionError("blank Tomsk image did not raise")


def test_cumiana_vlf_fixture_analyze_and_offline():
    img, sha, lm = cumiana_vlf._load_fixture()
    metrics = cumiana_vlf.analyze(img, sha, lm)
    assert metrics["data_edge_x"] == 698
    assert metrics["last_modified_utc"] == "2026-11-14T03:30:00Z"
    _approx(metrics["vlf_low_band_recent_db"], -91.3, 0.5)
    _approx(metrics["vlf_low_band_p90_db"], -88.0, 0.5)
    _approx(metrics["vlf_low_band_median_db"], -90.2, 0.5)
    _approx(metrics["vlf_3_10khz_recent_db"], -96.1, 0.5)
    _approx(metrics["vlf_3_10khz_mean_db"], -94.3, 0.5)
    _, flag = cumiana_vlf.summarize(metrics)
    assert not flag  # fixture recent -91.3 dB < 8h p90 -88.0 dB
    r = cumiana_vlf.collect(cumiana_url=_BAD)
    assert r.offline
    assert r.channel == "cumiana_vlf"
    assert r.metrics["data_edge_x"] == 698
    assert not r.anomaly_flag


def test_cumiana_vlf_flag_and_stale():
    base = {"vlf_low_band_recent_db": -92.0, "vlf_low_band_p90_db": -88.0}
    assert not cumiana_vlf.summarize(dict(base))[1]
    assert cumiana_vlf.summarize(
        dict(base, vlf_low_band_recent_db=-85.0))[1]
    old_lm = datetime(2026, 11, 14, 1, 0, tzinfo=timezone.utc)
    now = datetime(2026, 11, 14, 3, 30, tzinfo=timezone.utc)
    try:
        from ars_core.channels.image_common import check_fresh
        check_fresh(old_lm, now, cumiana_vlf.STALE_CUTOFF_MIN,
                    "cumiana_vlf")
    except StaleFeedError:
        pass
    else:
        raise AssertionError("stale Cumiana VLF did not raise")


def test_cumiana_vlf_layout_rejected():
    blank = np.zeros((573, 842, 3), dtype=np.float64)
    _, _, lm = cumiana_vlf._load_fixture()
    try:
        cumiana_vlf.analyze(blank, "0" * 64, lm)
    except LayoutError:
        pass
    else:
        raise AssertionError("blank Cumiana VLF image did not raise")


def test_cumiana_geophone_fixture_analyze_and_offline():
    img, sha, lm = cumiana_geophone._load_fixture()
    metrics = cumiana_geophone.analyze(img, sha, lm)
    assert metrics["n_strips"] == 17
    assert metrics["top_strip_rows"] == [4, 33]
    assert metrics["last_modified_utc"] == "2026-11-14T03:00:00Z"
    _approx(metrics["top_strip_mean_db"], -74.9, 0.5)
    _approx(metrics["top_strip_p90_db"], -51.6, 0.5)
    _approx(metrics["top_strip_frac_above_minus70_db"], 0.27, 0.02)
    _approx(metrics["strips_median_db"], -79.7, 0.5)
    _approx(metrics["strips_p90_db"], -77.3, 0.5)
    _, flag = cumiana_geophone.summarize(metrics)
    assert flag  # top strip -74.9 dB > strips p90 -77.3 dB (see fixture note)
    r = cumiana_geophone.collect(geophone_url=_BAD)
    assert r.offline
    assert r.channel == "cumiana_geophone"
    assert r.metrics["n_strips"] == 17
    assert r.anomaly_flag


def test_cumiana_geophone_flag():
    base = {"top_strip_mean_db": -80.0, "strips_p90_db": -78.0}
    assert not cumiana_geophone.summarize(dict(base))[1]
    assert cumiana_geophone.summarize(
        dict(base, top_strip_mean_db=-76.0))[1]


def test_cumiana_geophone_layout_rejected():
    blank = np.zeros((611, 812, 3), dtype=np.float64)
    _, _, lm = cumiana_geophone._load_fixture()
    try:
        cumiana_geophone.analyze(blank, "0" * 64, lm)
    except LayoutError:
        pass
    else:
        raise AssertionError("blank geophone image did not raise")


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
