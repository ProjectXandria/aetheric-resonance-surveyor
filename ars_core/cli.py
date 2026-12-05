"""Command-line interface for the Aetheric Resonance Surveyor.

Subcommands
-----------
survey    run all channels once (or in a loop), print a table, log to journal
beacon    tx / rx / listen / reply / decode for the 13-node lattice
journal   add / verify the hash-chained event journal
report    summarize the journal and last readings
selftest  synthesis/detection/reply/rng/journal roundtrip checks
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Optional, Sequence

import numpy as np

from . import CALIBRATION_DISCLAIMER, __version__
from .beacon import (DEFAULT_SR, decode_reply, decode_reply_checked, detect_lattice, encode_reply,
                     load_wav, save_wav, synthesize_lattice)
from .channels import ChannelReading, journal as journal_ch
from .channels import usgs_seismic, noaa_geomag, rng_entropy, audio_spectrum
from .channels import noaa_solar, openmeteo_weather, radio_stream
from .channels import bitcoin_substrate, full_spectrum, harmonic_resonance
from .channels import geometric_resonance
from .channels import intermagnet
from .channels import nmdb_oulu, kyoto_dst, glotec, drap
from .channels import rtsw_mag, ace_swepam
from .channels import tomsk_schumann, cumiana_vlf, cumiana_geophone
from .channels import live_rng, ligo_gwosc, icecube_alerts
from .channels import internet_backbone, modis_ndvi, market_substrate
from .channels import bgs_telluric, ibm_quantum, ncei_weather
from .channels import telluric_proxy, lightning_bridge
from .alpha142 import evaluate
from .correlation import format_report as format_correlation_report
from .correlation import run as run_correlation
from .glyphs import format_glyphic_report, glyphs_for_pass
from .metrics_archive import append_readings, read_passes
from .pursuit import (DEFAULT_LEDGER_PATH, PursuitManager,
                      submit_candidates_from_survey)
from .tiers import evaluate_tiers
from .transients import (DEFAULT_REGISTRY_PATH, append_transients,
                         extract_transients, find_recurrences, format_pattern,
                         read_archive_history, read_registry)


# --------------------------------------------------------------------------
# survey
# --------------------------------------------------------------------------

def _run_channels_once(simulate: bool) -> list[ChannelReading]:
    readings = []
    if simulate:
        # deterministic synthetic stand-ins; never touch the network
        from .channels import utc_now_iso
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="usgs_seismic",
            metrics={"recent_rate_per_day": 47.0,
                     "baseline_rate_per_day": 47.4, "rate_zscore": -0.05},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="noaa_geomag",
            metrics={"kp_latest": 2.0, "kp_jump": -0.33},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="noaa_solar",
            metrics={"current_flux_wm2": 1.9e-7, "current_class": "B1.9",
                     "x_flares_24h": 0, "m_flares_24h": 0,
                     "max_flare_24h": "C3.1"},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="openmeteo_weather",
            metrics={"n_stations": 8, "n_extreme": 0, "max_abs_z": 0.42},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="bitcoin_substrate",
            metrics={"tip_height": 0, "fastest_fee_satvb": 1,
                     "mempool_tx_count": 50000, "hashrate_3d_avg_ehs": 0.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="radio_stream",
            metrics={"stream_name": "simulated", "spikes": [],
                     "captured_seconds": 0.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="harmonic_resonance",
            metrics={"persistent": False,
                     "capture_1": {"fundamental_hz": 110.0, "n_harmonics": 2},
                     "capture_2": {"fundamental_hz": 110.0, "n_harmonics": 2}},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="full_spectrum",
            metrics={"band_hz": [20.0, 20000.0],
                     "capture_1": {"n_peaks": 0, "peaks": []},
                     "capture_2": {"n_peaks": 0, "peaks": []},
                     "screen": {"recurring_unlisted": [],
                                "prominent": []}},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="geometric_resonance",
            metrics={"n_events": 120,
                     "spatial": {"R": 0.62, "z": -8.1},
                     "temporal": {"fap": 0.4, "flag": False}},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="intermagnet",
            metrics={"station": "BOU", "n_rows": 60,
                     "f_latest_nt": 51000.0, "f_mean_nt": 51000.0,
                     "f_std_nt": 5.0, "f_range_nt": 20.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="intermagnet_ngk",
            metrics={"station": "NGK", "n_rows": 60,
                     "f_latest_nt": 49800.0, "f_mean_nt": 49800.0,
                     "f_std_nt": 5.0, "f_range_nt": 20.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="nmdb_oulu",
            metrics={"station": "OULU", "n_rows": 1440,
                     "latest_counts_per_s": 102.0,
                     "mean_24h_counts_per_s": 102.0,
                     "z_last_hour_vs_24h": 0.1},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="kyoto_dst",
            metrics={"latest_dst_nt": -10.0, "dst_min_month_nt": -48.0,
                     "n_hours": 300, "kind": "RR", "provisional": True},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="glotec",
            metrics={"n_points": 5184, "tec_median_tecu": 17.0,
                     "anomaly_max_abs_tecu": 37.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="drap",
            metrics={"n_lat_rows": 90, "n_cells": 8100,
                     "max_haf_mhz": 4.9, "mean_haf_mhz": 0.5},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="rtsw_mag",
            metrics={"bt_nt": 4.75, "bz_gsm_nt": 0.79,
                     "bz_gsm_mean_last3_nt": 0.5},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="ace_swepam",
            metrics={"speed_kms": 397.0, "density_cm3": 4.08,
                     "temperature_k": 51171.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="tomsk_schumann",
            metrics={"band_7_83_hz_recent": 0.46,
                     "band_7_83_hz_p90_72h": 0.53,
                     "band_7_83_hz_median_72h": 0.36,
                     "data_edge_x": 1231, "n_data_columns": 1173},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="cumiana_vlf",
            metrics={"vlf_low_band_recent_db": -91.3,
                     "vlf_low_band_p90_db": -88.0,
                     "vlf_low_band_median_db": -90.2,
                     "vlf_3_10khz_recent_db": -96.1, "data_edge_x": 698},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="cumiana_geophone",
            metrics={"top_strip_mean_db": -80.0, "top_strip_p90_db": -52.0,
                     "top_strip_frac_above_minus70_db": 0.18,
                     "strips_median_db": -80.0, "strips_p90_db": -78.0,
                     "n_strips": 17},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="live_rng",
            metrics={"source": "simulated", "n_bits": 512,
                     "ones_fraction": 0.5, "z": 0.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="ligo_gwosc",
            metrics={"event_count": 90, "latest_event": "GW190521_074359",
                     "latest_gps": 1242442967.0,
                     "catalog_url": "simulated"},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="icecube_alerts",
            metrics={"latest_event_id": "simulated", "latest_type": "BRONZE",
                     "latest_utc": "2026-10-20T03:58:53Z",
                     "days_since_latest": 10.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="internet_backbone",
            metrics={"reference": "8.8.8.8", "prefix": "8.8.8.0/24",
                     "asns": [15169], "nr_routes": 1, "paths_seen": 1,
                     "median_path_len": 3,
                     "latency_source": "simulated",
                     "latency_avg_rtt_ms": 14.0, "latency_loss_pct": 0.0,
                     "latency_n_probes": 3},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="modis_ndvi",
            metrics={"ndvi_mean": 0.55, "max_lag_days": 46,
                     "points": [{"name": "amazon", "ndvi": 0.82,
                                 "composite_date": "2026-10-16",
                                 "lag_days": 46}]},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="market_substrate",
            metrics={"spx_price": 7500.0, "spx_change_pct": 0.1,
                     "vix": 18.0, "vix_change_pct": 0.0,
                     "source": "simulated"},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="bgs_telluric",
            metrics={"ex_mv_per_km": None, "ey_mv_per_km": None,
                     "stations": ["eskdalemuir", "lerwick", "hartland"],
                     "sensorthings_electric_datastreams": 0,
                     "error": "no public numeric BGS geo-electric feed"},
            anomaly_flag=False,
            notes="simulated -- no public numeric BGS geo-electric "
                  "feed exists; BGS publishes plots only",
            offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="ibm_quantum",
            metrics={"backends": [], "n_backends": 0,
                     "error": "requires IBM Quantum API token — "
                              "not provided"},
            anomaly_flag=False,
            notes="simulated -- requires IBM Quantum API token — "
                  "not provided",
            offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="ncei_weather",
            metrics={"dataset": "global-hourly", "n_stations": 3,
                     "temp_c_mean": 12.0},
            anomaly_flag=False, notes="simulated", offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="telluric_proxy",
            metrics={"derived_from": "BGS HAPI best-avail",
                     "window": "simulated", "n_samples": 60,
                     "max_abs_dF_dt_nT_per_min": 3.5,
                     "mean_abs_dF_dt_nT_per_min": 1.2},
            anomaly_flag=False,
            notes="simulated DERIVED dF/dt from BOU magnetometer -- "
                  "NOT a direct telluric measurement",
            offline=True))
        readings.append(ChannelReading(
            timestamp_utc=utc_now_iso(), channel="lightning_bridge",
            metrics={"source": "simulated",
                     "error": "simulated -- no live feed in simulate mode"},
            anomaly_flag=False,
            notes="simulated -- LightningMaps XHR not polled in "
                  "simulate mode; no strikes claimed",
            offline=True))
    else:
        readings.append(usgs_seismic.collect())
        readings.append(noaa_geomag.collect())
        readings.append(noaa_solar.collect())
        readings.append(openmeteo_weather.collect())
        readings.append(bitcoin_substrate.collect())
        readings.append(radio_stream.collect())
        readings.append(harmonic_resonance.collect())
        # full_spectrum wired in (2026-12-04, operator's direction):
        # records narrowband peaks across 20 Hz-20 kHz from the same
        # broadcast captures, closing the blind spots the listed
        # screens leave (harmonic top-12/50-4000 Hz/15 Hz merge,
        # spike screen's five null frequencies, gamma 40 +/- 2 Hz).
        # Reporting only: anomaly_flag always False, feeds no tier
        # rule, starts no pursuit; screen findings go to the
        # metrics archive and, capped, the transient registry as
        # unlisted_tone entries (see channel docstring).
        readings.append(full_spectrum.collect())
        readings.append(geometric_resonance.collect())
        readings.append(intermagnet.collect())
        readings.append(intermagnet.collect(station="NGK"))
        readings.append(nmdb_oulu.collect())
        readings.append(kyoto_dst.collect())
        readings.append(glotec.collect())
        readings.append(drap.collect())
        readings.append(rtsw_mag.collect())
        readings.append(ace_swepam.collect())
        readings.append(tomsk_schumann.collect())
        readings.append(cumiana_vlf.collect())
        readings.append(cumiana_geophone.collect())
        readings.append(ligo_gwosc.collect())
        readings.append(icecube_alerts.collect())
        readings.append(internet_backbone.collect())
        readings.append(modis_ndvi.collect())
        # STEP 3: market_substrate wired in. Feeds readings/transients/
        # journal only -- no tier rule references it (see tiers.py).
        # On live-fetch failure it reports offline=True with stale-marked
        # cached values, never stale data as live (see module docstring).
        readings.append(market_substrate.collect())
        # STEP 4: bgs_telluric, ibm_quantum, ncei_weather wired in.
        # bgs_telluric probes the verified public BGS surfaces and
        # reports offline until BGS publishes a numeric geo-electric
        # feed (see module docstring -- blocker, not a failure).
        # ibm_quantum is offline without an IBM Quantum API token
        # (env IBM_QUANTUM_TOKEN / QISKIT_IBM_TOKEN, never hardcoded).
        # ncei_weather sits BESIDE openmeteo_weather, it does not
        # replace it. None of the three feeds any tier rule.
        readings.append(bgs_telluric.collect())
        readings.append(ibm_quantum.collect())
        readings.append(ncei_weather.collect())
        # STEP 4 (optional, trivial): telluric_proxy wired as what it
        # is -- a DERIVED dF/dt channel from the BOU magnetometer
        # series, labelled derived/magnetometer-derived everywhere.
        # It is NOT a telluric measurement (see module docstring).
        readings.append(telluric_proxy.collect())
        # DECISION (Step 2): live_rng sits BESIDE rng_entropy, it does not
        # replace it. rng_entropy stays the local-machine measurement
        # (os.urandom chi-square, labelled LOCAL); live_rng is the
        # live-network randomness substitute (NIST Beacon, drand
        # fallback) -- NOT the GCP network, which has no live endpoint
        # (see live_rng module docstring). On live-source failure it
        # reports offline=True, never stale/fixture data as live.
        readings.append(live_rng.collect())
        # STEP 5: lightning_bridge wired in. Default source is the free
        # keyless LightningMaps.org XHR feed (Blitzortung strikes over
        # plain HTTPS; the sandbox proxy blocks the Blitzortung
        # websocket, and the bridge repo is still undeployed). Sampled
        # feed, payload-capped -- a relative activity index, NOT a
        # global census; aggregates only, never the strike list (see
        # module docstring for limits + terms). With
        # ARS_LIGHTNING_BRIDGE_URL set, the bridge snapshot path is
        # used instead. Feeds no tier rule (see correlation.py: no
        # scalar for lightning_bridge, same reason as icecube).
        readings.append(lightning_bridge.collect())
    readings.append(rng_entropy.collect(n_bytes=20_000))
    readings.append(audio_spectrum.collect())
    return readings


def _print_table(readings: Sequence[ChannelReading]) -> None:
    print(f"{'channel':<16} {'flag':<5} {'offline':<7} notes")
    print("-" * 72)
    for r in readings:
        print(f"{r.channel:<16} {str(r.anomaly_flag):<5} "
              f"{str(r.offline):<7} {r.notes[:48]}")


def _readings_from_archive_pass(pass_dict: dict) -> list[ChannelReading]:
    """Rebuild ChannelReadings from one archived pass (for the glyph
    trend comparison: the previous pass is the only honest "before"
    for Ascendant Flame). Archive records carry offline flags, so
    the glyph guard can tell a live previous reading from a stale
    one. Simulated readings never enter the archive, so a rebuilt
    pass is always a real past pass."""
    out = []
    for ch, rec in pass_dict["readings"].items():
        out.append(ChannelReading(
            timestamp_utc=rec.get("timestamp_utc", ""),
            channel=ch, metrics=rec.get("metrics") or {},
            anomaly_flag=bool(rec.get("anomaly_flag")),
            notes="", offline=bool(rec.get("offline"))))
    return out


def cmd_survey(args: argparse.Namespace) -> int:
    journal_path = args.journal
    iterations = 1
    interval = 0.0
    if args.minutes:
        interval = 60.0 * args.minutes / max(1, args.loops)
        iterations = max(1, args.loops)
    prev_iter_readings: Optional[list[ChannelReading]] = None
    for i in range(iterations):
        readings = _run_channels_once(args.simulate)
        print(f"--- survey pass {i + 1}/{iterations} ---")
        _print_table(readings)
        verdict = evaluate_tiers(readings)
        print(verdict.summary)
        entry = journal_ch.add_entry(
            "survey: " + "; ".join(
                f"{r.channel} flag={r.anomaly_flag}" for r in readings),
            path=journal_path, tag="survey")
        print(f"journal entry {entry['hash'][:12]}... committed")
        if not args.simulate:
            # keep the structured transients the tier gates discard;
            # simulated readings never enter the registry
            found = extract_transients(readings)
            added = append_transients(found)
            registry = read_registry()
            # History from the metrics archive: the registry is rotated,
            # so a pattern's "first-time" verdict must be checked against
            # the archive or a standing shape reads as new (2026-11-29:
            # Bb1 stacks, 58.3 Hz, reported first-time while the archive
            # held 27 matching captures). History never changes the
            # pattern counts -- only the previously-logged verdict.
            patterns = find_recurrences(registry,
                                        history=read_archive_history())
            print(f"transients: +{added} logged "
                  f"(registry {len(registry)}); "
                  f"recurrence patterns: {len(patterns)}")
            for p in patterns:
                print("  " + format_pattern(p))
            # persist the per-channel numbers for the correlation engine;
            # simulated readings never enter the archive (same rule as
            # the registry). pass_id is the journal entry hash, so an
            # archive pass joins exactly to its journal entry.
            n_archived = append_readings(readings, pass_id=entry["hash"])
            print(f"metrics archive: +{n_archived} records "
                  f"(pass {entry['hash'][:12]})")
        # STEP 6: correlation + glyphs -- ANALYSIS / PRESENTATION ONLY.
        # Runs AFTER the tier verdict, journal write, and archive
        # append above, and reads nothing it can feed back: the
        # correlation result and the glyph list are printed, never
        # passed to evaluate_tiers, never stored in the journal, and
        # never used to set a flag or a gate. The tier verdict
        # printed above is identical with or without this block.
        # Previous pass for the glyph trend comparison: the previous
        # iteration of this run, else the last archived pass before
        # this one (live mode only -- the archive holds no simulated
        # passes). In simulate mode the correlation result is NOT
        # handed to the glyphs: a live-archive synchrony flag must
        # not be drawn onto a simulated quiet pass as a Harmonic
        # Star; the correlation report itself is still printed, as
        # archive analysis, labelled as such.
        if prev_iter_readings is not None:
            prev_readings: Optional[list[ChannelReading]] = \
                prev_iter_readings
        elif not args.simulate:
            prior = read_passes()
            prev_readings = _readings_from_archive_pass(prior[-2]) \
                if len(prior) >= 2 else None
        else:
            prev_readings = None
        corr_result = run_correlation()
        glyphs = glyphs_for_pass(
            readings, prev_readings,
            corr_result if not args.simulate else None)
        print("--- analysis (reporting only: does not change the "
              "tier verdict above) ---")
        print(format_correlation_report(corr_result))
        print(format_glyphic_report(glyphs))
        prev_iter_readings = readings
        # Tier-1 pursuit loop: a Tier-1 hit (or a harmonic
        # near-miss) starts a bounded watch on that candidate --
        # 30 s audio cadence to see how long the shape lasts and
        # what surrounds it, or pass-by-pass tracking for quake /
        # solar / storm statistics. Observation only: it never
        # changes a threshold or a tier, never transmits, never
        # triggers Gungnir. Live mode only; simulate mode has no
        # live captures to pursue. A pursuit failure must never
        # break the survey, so it is fully guarded.
        if not args.simulate and getattr(args, "pursuit", True):
            _run_pursuit_for_pass(verdict, readings, journal_path)
        if i + 1 < iterations:
            time.sleep(interval)
    return 0


def _run_pursuit_for_pass(verdict, readings, journal_path) -> None:
    """One pass's Tier-1 candidates, pursued. See pursuit.py."""
    try:
        mgr = PursuitManager(journal_path=journal_path)
        outcomes = submit_candidates_from_survey(verdict, readings, mgr)
        for cid, outcome in outcomes.items():
            print(f"pursuit: {cid[:40]}... {outcome}")
        # pass-by-pass loops (geometric, context) advance on this
        # pass's readings -- the trigger pass is their first step
        for res in mgr.advance_pass(readings):
            print(f"pursuit verdict [{res.get('rule_id')}]: "
                  f"{res.get('verdict')} -- {res.get('note', '')}")
        # audio loops run to completion now, in parallel in the
        # tick sense: bounded 30 min, usually ~2 min via the quiet
        # stop (a bass note dies in seconds)
        for res in mgr.run_blocking():
            print(f"pursuit verdict [{res.get('rule_id')}]: "
                  f"{res.get('verdict')} -- {res.get('note', '')}")
        rep = mgr.report()
        print(f"pursuit: {rep['active']} active, {rep['queued']} queued, "
              f"{rep['deferred']} deferred, verdicts {rep['verdicts']}")
    except Exception as exc:
        print(f"pursuit unavailable: {type(exc).__name__}: {exc} "
              f"(survey unaffected)")


# --------------------------------------------------------------------------
# beacon
# --------------------------------------------------------------------------

def cmd_beacon_tx(args: argparse.Namespace) -> int:
    sig = synthesize_lattice(sr=args.sr)
    save_wav(args.out, sig, args.sr)
    print(f"wrote {args.out}: 13-node lattice, {len(sig)} samples @ {args.sr} Hz")
    return 0


def _report_detection(res) -> None:
    print(f"duration           : {res.duration_s:.3f} s @ {res.sample_rate} Hz")
    print(f"amplitude vector r : {res.amplitude_correlation_r:.4f} "
          f"(p={res.amplitude_correlation_p:.2e})")
    print(f"envelope corr      : {res.envelope_correlation:.4f}")
    print(f"SNR (template)     : {res.snr_db:.2f} dB")
    print(f"confidence         : {res.confidence:.3f}")
    print(f"note               : {res.notes}")


def cmd_beacon_rx(args: argparse.Namespace) -> int:
    samples, sr = load_wav(args.infile)
    res = detect_lattice(samples, sr)
    _report_detection(res)
    return 0


def cmd_beacon_listen(args: argparse.Namespace) -> int:
    try:
        samples, sr = audio_spectrum.capture_mic(seconds=args.seconds)
    except RuntimeError as exc:
        print(f"listen unavailable: {exc}")
        return 2
    _report_detection(detect_lattice(samples, sr))
    return 0


def cmd_beacon_reply(args: argparse.Namespace) -> int:
    symbols = [int(c) for c in args.symbols.strip()]
    sig = encode_reply(symbols, sr=args.sr)
    save_wav(args.out, sig, args.sr)
    print(f"wrote {args.out}: reply lattice encoding trits "
          f"{''.join(map(str, symbols))}")
    return 0


def cmd_beacon_decode(args: argparse.Namespace) -> int:
    samples, sr = load_wav(args.infile)
    symbols, snr_db = decode_reply_checked(samples, sr)
    if symbols is None:
        print(f"NO SIGNAL — loudest window only {snr_db:.1f} dB above the "
              f"envelope-null noise floor (< 6 dB gate). Decode refused: "
              f"classifying silence would fabricate trits.")
        return 2
    print("decoded trits:", "".join(map(str, symbols)),
          f"(SNR {snr_db:.1f} dB; verify by repetition)")
    return 0


# --------------------------------------------------------------------------
# transient registry
# --------------------------------------------------------------------------

def cmd_transients(args: argparse.Namespace) -> int:
    entries = read_registry(args.registry)
    print(f"transient registry: {args.registry}")
    print(f"entries: {len(entries)}")
    kinds: dict[str, int] = {}
    for e in entries:
        kinds[e.get("kind", "?")] = kinds.get(e.get("kind", "?"), 0) + 1
    for kind, n in sorted(kinds.items()):
        print(f"  {kind}: {n}")
    for e in entries[-args.tail:]:
        bits = [e.get("ts", "?"), e.get("kind", "?")]
        if e.get("f0_hz"):
            bits.append(f"f0 {e['f0_hz']} Hz")
        if e.get("freqs_hz"):
            bits.append("freqs " + "/".join(map(str, e["freqs_hz"])))
        if e.get("now_playing"):
            bits.append(f'"{e["now_playing"]}"')
        elif e.get("provenance"):
            bits.append(e["provenance"])
        print("  " + " | ".join(bits))
    patterns = find_recurrences(entries, history=read_archive_history())
    print(f"recurrence patterns: {len(patterns)}")
    for p in patterns:
        print("  " + format_pattern(p))
    print("a recurrence pattern is a prompt for a human look, "
          "not a detection; it establishes nothing about origin.")
    return 0


# --------------------------------------------------------------------------
# pursuit
# --------------------------------------------------------------------------

def cmd_pursuit_report(args: argparse.Namespace) -> int:
    from .pursuit import read_ledger
    mgr = PursuitManager(ledger_path=args.ledger)
    rep = mgr.report()
    print(f"pursuit ledger: {args.ledger}")
    print(f"lines: {rep['ledger_lines']}  starts: {rep['starts']}  "
          f"steps: {rep['steps']}  deferred: {rep['deferred']}")
    print(f"verdicts: {rep['verdicts']}")
    print(f"active: {rep['active']}  queued: {rep['queued']}")
    for line in read_ledger(args.ledger)[-args.tail:]:
        if line.get("kind") == "pursuit_verdict":
            print(f"  {line.get('timestamp_utc')} "
                  f"[{line.get('rule_id')}] {line.get('verdict')} -- "
                  f"{(line.get('note') or '')[:80]}")
    print("pursuit verdicts are observation labels, never tier "
          "changes; nothing here was transmitted.")
    return 0


# --------------------------------------------------------------------------
# journal / report
# --------------------------------------------------------------------------

def cmd_journal_add(args: argparse.Namespace) -> int:
    entry = journal_ch.add_entry(args.text, path=args.journal, tag=args.tag)
    print(f"committed {entry['timestamp_utc']} hash={entry['hash'][:16]}...")
    print("note: this timestamp is a pre-commitment; it cannot be edited "
          "without breaking the chain.")
    return 0


def cmd_journal_verify(args: argparse.Namespace) -> int:
    ok = journal_ch.verify_chain(args.journal)
    print("hash chain VALID" if ok else "hash chain BROKEN (tampering detected)")
    return 0 if ok else 1


def cmd_report(args: argparse.Namespace) -> int:
    entries = journal_ch.read_entries(args.journal)
    ok = journal_ch.verify_chain(args.journal)
    print(f"journal: {args.journal}")
    print(f"entries: {len(entries)}   chain valid: {ok}")
    for e in entries[-args.tail:]:
        tag = f"[{e['tag']}] " if e.get("tag") else ""
        print(f"  {e['timestamp_utc']} {tag}{e['content'][:70]}")
    print(CALIBRATION_DISCLAIMER)
    return 0 if ok else 1


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}"
          + (f" -- {detail}" if detail else ""))
    return ok


def cmd_selftest(args: argparse.Namespace) -> int:
    print(f"ARS selftest (v{__version__})")
    all_ok = True

    sig = synthesize_lattice()
    res = detect_lattice(sig, DEFAULT_SR)
    all_ok &= _check("beacon synth->detect roundtrip",
                     res.confidence > 0.9,
                     f"confidence={res.confidence:.3f}")

    rng = np.random.default_rng(142)
    msg = [int(rng.integers(0, 3)) for _ in range(13)]
    back = decode_reply(encode_reply(msg), DEFAULT_SR)
    all_ok &= _check("reply encode/decode roundtrip", back == msg,
                     "".join(map(str, msg)))

    reading = rng_entropy.collect(n_bytes=20_000)
    # metrics is heterogeneous by contract (ChannelReading.metrics is
    # dict[str, Any]): rng_entropy carries a string-valued "source"
    # provenance label alongside the per-source dicts, as do other
    # channels (audio_spectrum, market_substrate, ...). Only the
    # per-source dicts carry "chi2_p" -- filter to those, exactly as
    # tiers._rng_p_below already does. Removing the label instead
    # would break test_rng_entropy_labelled_local_machine and drop
    # the provenance that keeps local entropy from being mistaken
    # for a network feed.
    p = min(s["chi2_p"] for s in reading.metrics.values()
            if isinstance(s, dict) and "chi2_p" in s)
    all_ok &= _check("rng chi-square sane on os.urandom",
                     0.0 <= p <= 1.0 and not reading.anomaly_flag,
                     f"p={p:.4f}")

    import tempfile, os
    with tempfile.TemporaryDirectory() as td:
        jp = os.path.join(td, "j.jsonl")
        journal_ch.add_entry("selftest entry", path=jp, tag="selftest")
        ok = journal_ch.verify_chain(jp)
        with open(jp, "a", encoding="utf-8") as fh:
            fh.write('{"timestamp_utc":"2024-01-01T00:00:00Z","tag":null,'
                     '"content":"tampered","prev_hash":"0","hash":"0"}\n')
        bad = journal_ch.verify_chain(jp)
    all_ok &= _check("journal hash-chain verify + tamper detection",
                     ok and not bad)

    noise = np.random.default_rng(7).standard_normal(13 * DEFAULT_SR)
    rn = detect_lattice(noise.astype(np.float32), DEFAULT_SR)
    all_ok &= _check("noise rejection (negative control)",
                     rn.confidence < 0.6, f"confidence={rn.confidence:.3f}")

    report = evaluate(_run_channels_once(simulate=True))
    all_ok &= _check("composite evaluate + tiers run",
                     report.summary.endswith(CALIBRATION_DISCLAIMER))

    # pursuit loop verdicts on synthetic steps (no network, no
    # sleeps): a bass note that dies in two steps reads as music;
    # a stable shape surviving a track change reads as persistent.
    from .pursuit import (Candidate as _PursuitCandidate,
                          PursuitLoop as _PursuitLoop,
                          StepObservation as _PursuitStep,
                          decide_verdict as _pursuit_verdict)
    _cand = _PursuitCandidate(
        candidate_id="selftest:58.3", rule_id="t1_harmonic_code",
        kind="audio_harmonic", channel="harmonic_resonance",
        trigger_ts="2026-12-02T00:00:00Z",
        signature={"f0_hz": 58.3, "n_harmonics": 4}, tier_hit=True)
    _bass = _PursuitLoop(candidate=_cand)
    for _obs in ([_PursuitStep(ts="t", present=True, f0_hz=58.3,
                               n_harmonics=4, now_playing="Track A"),
                  _PursuitStep(ts="t", present=True, f0_hz=58.3,
                               n_harmonics=4, now_playing="Track A")] +
                 [_PursuitStep(ts="t", present=False)
                  for _ in range(4)]):
        _bass.advance(_obs)
    _held = _PursuitLoop(candidate=_cand)
    for _obs in ([_PursuitStep(ts="t", present=True, f0_hz=58.3,
                               n_harmonics=4, now_playing="Track A")
                  for _ in range(4)] +
                 [_PursuitStep(ts="t", present=True, f0_hz=58.3,
                               n_harmonics=4, now_playing="Track B")
                  for _ in range(4)]):
        _held.advance(_obs)
    all_ok &= _check(
        "pursuit verdicts (bass note -> music, held shape -> persistent)",
        _pursuit_verdict(_bass)["verdict"] == "music"
        and _pursuit_verdict(_held)["verdict"] == "persistent")

    print("SELFTEST:", "PASS" if all_ok else "FAIL")
    return 0 if all_ok else 1


# --------------------------------------------------------------------------
# argument parsing
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ars", description="Aetheric Resonance Surveyor -- anomaly-signal "
                                "monitoring instrument (statistical outputs only)")
    p.add_argument("--version", action="version", version=f"ars {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("survey", help="run all channels and log to journal")
    sp.add_argument("--minutes", type=float, default=0.0,
                    help="total survey duration (0 = single pass)")
    sp.add_argument("--loops", type=int, default=1,
                    help="number of passes within --minutes")
    sp.add_argument("--simulate", action="store_true",
                    help="use synthetic channel data (no network)")
    sp.add_argument("--journal", default=journal_ch.DEFAULT_PATH)
    sp.add_argument("--no-pursuit", dest="pursuit", action="store_false",
                    help="skip the Tier-1 pursuit loop for this survey")
    sp.set_defaults(func=cmd_survey, pursuit=True)

    bp = sub.add_parser("beacon", help="beacon lattice operations")
    bsub = bp.add_subparsers(dest="beacon_cmd", required=True)
    tx = bsub.add_parser("tx", help="synthesize the beacon to a WAV file")
    tx.add_argument("--out", required=True)
    tx.add_argument("--sr", type=int, default=DEFAULT_SR)
    tx.set_defaults(func=cmd_beacon_tx)
    rx = bsub.add_parser("rx", help="detect the lattice in a WAV file")
    rx.add_argument("--in", dest="infile", required=True)
    rx.set_defaults(func=cmd_beacon_rx)
    ls = bsub.add_parser("listen", help="detect from the microphone (optional)")
    ls.add_argument("--seconds", type=float, default=15.0)
    ls.set_defaults(func=cmd_beacon_listen)
    rp = bsub.add_parser("reply", help="encode a 13-trit reply to WAV")
    rp.add_argument("--symbols", required=True,
                    help="13 characters, each 0/1/2")
    rp.add_argument("--out", required=True)
    rp.add_argument("--sr", type=int, default=DEFAULT_SR)
    rp.set_defaults(func=cmd_beacon_reply)
    dc = bsub.add_parser("decode", help="decode a reply WAV to 13 trits")
    dc.add_argument("--in", dest="infile", required=True)
    dc.set_defaults(func=cmd_beacon_decode)

    jp = sub.add_parser("journal", help="hash-chained event journal")
    jsub = jp.add_subparsers(dest="journal_cmd", required=True)
    ja = jsub.add_parser("add", help="commit an entry")
    ja.add_argument("text")
    ja.add_argument("--tag", default=None)
    ja.add_argument("--journal", default=journal_ch.DEFAULT_PATH)
    ja.set_defaults(func=cmd_journal_add)
    jv = jsub.add_parser("verify", help="verify the hash chain")
    jv.add_argument("--journal", default=journal_ch.DEFAULT_PATH)
    jv.set_defaults(func=cmd_journal_verify)

    tp = sub.add_parser("transients",
                        help="inspect the transient registry + recurrences")
    tp.add_argument("--registry", default=DEFAULT_REGISTRY_PATH)
    tp.add_argument("--tail", type=int, default=10)
    tp.set_defaults(func=cmd_transients)

    rep = sub.add_parser("report", help="summarize journal and readings")
    rep.add_argument("--journal", default=journal_ch.DEFAULT_PATH)
    rep.add_argument("--tail", type=int, default=10)
    rep.set_defaults(func=cmd_report)

    st = sub.add_parser("selftest", help="run built-in roundtrip checks")
    st.set_defaults(func=cmd_selftest)

    pp = sub.add_parser("pursuit",
                        help="Tier-1 pursuit loop: stay and watch a "
                             "candidate (observation only)")
    pp.add_argument("--ledger", default=DEFAULT_LEDGER_PATH)
    pp.add_argument("--tail", type=int, default=10)
    pp.set_defaults(func=cmd_pursuit_report)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
