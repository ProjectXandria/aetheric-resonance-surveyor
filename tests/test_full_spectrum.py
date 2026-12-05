"""Tests for the full-spectrum scan channel + unlisted_tone transients.

No network: analysis/screen functions run on synthetic tones, and
collect() is driven through a mocked capture stream. The channel
is reporting-only (flag always False, no tier feed); these tests
pin that contract as well as the peak-picking geometry the
channel exists for (unlisted frequencies, close pairs, outside
the old 50-4000 Hz band).
"""

import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import numpy as np

from ars_core import cli as ars_cli
from ars_core.channels import full_spectrum
from ars_core.channels.full_spectrum import (
    analyze_spectrum, find_spectrum_peaks, screen_captures)
from ars_core.metrics_archive import append_readings, read_records
from ars_core.transients import (
    extract_transients, find_recurrences, read_archive_history)

SR = 44100


def _sig(tones, noise=0.001, seed=3, seconds=10.0):
    """Synthetic capture: sum of (freq, amplitude) sines + noise."""
    t = np.arange(int(SR * seconds)) / SR
    x = np.random.default_rng(seed).standard_normal(len(t)) * noise
    for f, a in tones:
        x = x + a * np.sin(2 * np.pi * f * t)
    return x


def _peak(freq, db=-20.0, excess=40.0):
    return {"freq_hz": float(freq), "db": float(db),
            "excess_db": float(excess), "floor_db": float(db - excess)}


def _cap(peaks):
    return {"peaks": peaks, "n_peaks": len(peaks)}


# ---------------------------------------------------------------------------
# peak picking geometry
# ---------------------------------------------------------------------------

def test_unlisted_frequency_appears_in_peak_list():
    """1234 Hz is on no watch list; the scan must record it."""
    peaks = find_spectrum_peaks(_sig([(1234.0, 0.2)]), SR)
    assert any(abs(p["freq_hz"] - 1234.0) < 1.0 for p in peaks)


def test_close_pair_both_resolved():
    """Two tones 3 Hz apart are separate peaks -- the geometry
    the harmonic channel's 15 Hz merge hides."""
    peaks = find_spectrum_peaks(
        _sig([(1000.0, 0.2), (1003.0, 0.2)]), SR)
    freqs = [p["freq_hz"] for p in peaks]
    assert any(abs(f - 1000.0) < 1.0 for f in freqs)
    assert any(abs(f - 1003.0) < 1.0 for f in freqs)


def test_weak_modulator_beside_strong_carrier_resolved():
    """A tone 40 dB below a carrier 3 Hz away still records:
    Blackman-Harris sidelobes (~-92 dB) keep it clear of the
    carrier's leakage."""
    peaks = find_spectrum_peaks(
        _sig([(1000.0, 0.3), (1003.0, 0.003)]), SR)
    assert any(abs(p["freq_hz"] - 1003.0) < 1.0 for p in peaks)


def test_outside_old_band_both_found():
    """30 Hz (below the harmonic channel's 50 Hz floor) and
    8000 Hz (above its 4000 Hz ceiling) are both recorded."""
    peaks = find_spectrum_peaks(
        _sig([(30.0, 0.2), (440.0, 0.2), (8000.0, 0.2)]), SR)
    freqs = [p["freq_hz"] for p in peaks]
    assert any(abs(f - 30.0) < 1.0 for f in freqs)
    assert any(abs(f - 8000.0) < 5.0 for f in freqs)


def test_pure_tone_no_sidelobe_artifacts():
    """One clean tone records as one peak, not a comb of window
    sidelobes that could be mistaken for close companions."""
    peaks = find_spectrum_peaks(_sig([(440.0, 0.2)], noise=0.0), SR)
    assert len(peaks) == 1
    assert abs(peaks[0]["freq_hz"] - 440.0) < 1.0


def test_analyze_spectrum_shape():
    cap = analyze_spectrum(
        _sig([(73.4, 0.3), (146.8, 0.15), (1234.0, 0.05)]), SR)
    assert cap["band_hz"] == [20.0, 20000.0]
    assert cap["n_peaks"] == len(cap["peaks"]) >= 3
    assert cap["strongest_peak"]["freq_hz"] == 73.4
    assert cap["spectral_centroid_hz"] is not None
    assert len(cap["octave_bands"]) == 10
    json.dumps(cap, sort_keys=True)  # archive-safe


# ---------------------------------------------------------------------------
# reporting-only screen
# ---------------------------------------------------------------------------

def test_screen_recurring_unlisted_fires():
    peaks = [_peak(73.4, db=-10.0), _peak(146.8, db=-16.0),
             _peak(220.2, db=-21.0), _peak(1234.0, db=-26.0)]
    screen = screen_captures(_cap(peaks), _cap(list(peaks)))
    freqs = [r["freq_hz"] for r in screen["recurring_unlisted"]]
    assert freqs == [1234.0]


def test_screen_null_freq_and_harmonics_do_not_fire():
    """175 Hz belongs to the spike screen; 146.8/220.2 are
    partials of the dominant 73.4; the dominant itself has
    harmonic companions. None is an unlisted tone."""
    peaks = [_peak(73.4, db=-10.0), _peak(146.8, db=-16.0),
             _peak(175.0, db=-18.0), _peak(220.2, db=-21.0)]
    screen = screen_captures(_cap(peaks), _cap(list(peaks)))
    assert screen["recurring_unlisted"] == []
    assert screen["prominent"] == []


def test_screen_pure_dominant_tone_not_explained_away():
    """A dominant peak with NO harmonic companions is a pure
    tone, not an instrument fundamental: it stays reportable."""
    peaks = [_peak(1234.0, db=-10.0)]
    screen = screen_captures(_cap(peaks), _cap(list(peaks)))
    assert [r["freq_hz"] for r in screen["recurring_unlisted"]] \
        == [1234.0]


def test_screen_prominent_single_capture():
    # 73.4 with its 146.8 harmonic is an explained instrument
    # fundamental; only the 5555 Hz tone is prominent/unlisted
    cap1 = _cap([_peak(73.4, db=-10.0), _peak(146.8, db=-16.0),
                 _peak(5555.0, db=-30.0, excess=30.0)])
    cap2 = _cap([_peak(73.4, db=-10.0), _peak(146.8, db=-16.0)])
    screen = screen_captures(cap1, cap2)
    assert screen["recurring_unlisted"] == []
    assert [(p["freq_hz"], p["capture"])
            for p in screen["prominent"]] == [(5555.0, "capture_1")]


def test_screen_unrelated_context():
    peaks = [_peak(73.4, db=-10.0), _peak(146.8, db=-16.0),
             _peak(1234.0, db=-26.0)]
    screen = screen_captures(_cap(peaks), _cap(peaks))
    unrel = screen["unrelated_capture_1"]
    assert unrel["dominant_fundamental_hz"] == 73.4
    assert unrel["n_unrelated"] == 1
    assert unrel["strongest_unrelated"][0]["freq_hz"] == 1234.0


# ---------------------------------------------------------------------------
# collect(): offline honesty + mocked live path
# ---------------------------------------------------------------------------

def test_collect_offline_no_fabricated_peaks():
    with mock.patch.object(
            full_spectrum, "_capture_stream",
            side_effect=RuntimeError("no public stream captured")):
        r = full_spectrum.collect()
    assert r.offline is True
    assert r.anomaly_flag is False
    assert "capture_1" not in r.metrics  # no invented spectrum
    assert "offline" in r.notes


def _mocked_collect(samples):
    def fake_capture(streams, seconds, timeout):
        return ("Radio Swiss Jazz", "https://example.invalid/s",
                samples)
    with mock.patch.object(full_spectrum, "_capture_stream",
                           side_effect=fake_capture), \
            mock.patch.object(full_spectrum, "CAPTURE_GAP_S", 0), \
            mock.patch.object(full_spectrum, "resolve_now_playing",
                              return_value=("Some Track", "icy")):
        return full_spectrum.collect()


def test_collect_mocked_live_reporting_only():
    r = _mocked_collect(_sig([(73.4, 0.3), (146.8, 0.15),
                              (1234.0, 0.05)]))
    assert r.offline is False
    assert r.anomaly_flag is False  # recorder, never a gate
    assert r.metrics["now_playing"] == "Some Track"
    assert r.metrics["provenance"] == "broadcaster_declared"
    recurring = r.metrics["screen"]["recurring_unlisted"]
    assert [x["freq_hz"] for x in recurring] == [1234.0]
    assert "reporting only" in r.notes


# ---------------------------------------------------------------------------
# archive shape + survey wiring
# ---------------------------------------------------------------------------

def test_archive_record_shape():
    r = _mocked_collect(_sig([(440.0, 0.2), (1234.0, 0.05)]))
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "metrics_archive.jsonl")
        assert append_readings([r], pass_id="testpass",
                               path=path) == 1
        recs = read_records(path)
    assert len(recs) == 1
    rec = recs[0]
    assert rec["channel"] == "full_spectrum"
    assert rec["offline"] is False
    assert rec["anomaly_flag"] is False
    peaks = rec["metrics"]["capture_1"]["peaks"]
    assert any(abs(p["freq_hz"] - 1234.0) < 1.0 for p in peaks)
    assert "screen" in rec["metrics"]
    assert "octave_bands" in rec["metrics"]["capture_1"]


def test_survey_includes_full_spectrum_simulated():
    readings = ars_cli._run_channels_once(simulate=True)
    names = [r.channel for r in readings]
    assert "full_spectrum" in names
    assert len(readings) == 33


# ---------------------------------------------------------------------------
# unlisted_tone transients: emission rules + recurrence + history
# ---------------------------------------------------------------------------

def _fs_reading(recurring, prominent, ts="2026-12-04T00:00:00Z"):
    from ars_core.channels import ChannelReading
    return ChannelReading(
        timestamp_utc=ts, channel="full_spectrum",
        metrics={"stream_name": "Radio Swiss Jazz",
                 "now_playing": "Some Track",
                 "provenance": "broadcaster_declared",
                 "screen": {"recurring_unlisted": recurring,
                            "prominent": prominent}},
        anomaly_flag=False, notes="test", offline=False)


def test_unlisted_tone_emission_cap_threshold_dedupe():
    recurring = [{"freq_hz": 1000.0 + 137.0 * i,
                  "excess_db": 40.0 - i} for i in range(8)]
    # same tone again as prominent (dedupe), one below the
    # emission bar (dropped)
    prominent = [{"freq_hz": 1002.0, "excess_db": 39.0,
                  "capture": "capture_1"},
                 {"freq_hz": 9999.0, "excess_db": 15.0,
                  "capture": "capture_1"}]
    entries = extract_transients([_fs_reading(recurring, prominent)])
    assert len(entries) == 5  # capped, strongest first
    assert all(e["kind"] == "unlisted_tone" for e in entries)
    assert entries[0]["f0_hz"] == 1000.0
    assert entries[0]["in_both_captures"] is True
    assert all(e["f0_hz"] != 9999.0 for e in entries)


def test_unlisted_tone_recurrence_across_days():
    entries = []
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        entries += extract_transients([_fs_reading(
            [{"freq_hz": 1234.0, "excess_db": 30.0}], [],
            ts=f"{day}T00:00:00Z")])
    patterns = find_recurrences(entries)
    unlisted = [p for p in patterns if p["kind"] == "unlisted_tone"]
    assert len(unlisted) == 1
    assert unlisted[0]["f0_hz"] == 1234.0
    assert unlisted[0]["distinct_days"] == 3
    # two days is not a pattern yet
    assert find_recurrences(entries[:2]) == []


def test_unlisted_tone_archive_history():
    """History reconstruction applies the same emission rules, so
    a post-rotation pattern can be marked previously_logged."""
    r = _fs_reading([{"freq_hz": 1234.0, "excess_db": 30.0}], [])
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "metrics_archive.jsonl")
        append_readings([r], pass_id="p1", path=path)
        history = read_archive_history(path)
    assert len(history) == 1
    assert history[0]["kind"] == "unlisted_tone"
    assert history[0]["f0_hz"] == 1234.0
    assert history[0]["source"] == "metrics_archive"
