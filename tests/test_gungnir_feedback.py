"""Tests for the Gungnir closed-loop feedback module (offline WAV loop).

Covers: the SimulatedSensor reproducing Operation 1 at t=0 and its
drift model (independent per-partial tracking, bounded amplitude walk,
seeded determinism); the never-amplify cap at both enforcement points
plus a case that would amplify without it; stop-on-mismatch on all
four triggers; gate enforcement on the loop path (wrong scopes, missing
authorized_by, R8 auth-without-spec, feedback authorization refused
on run_operation); convergence + stability under drift/noise; the
latency analysis against the REAL budgets (2.9 ms is the
zero-cancellation boundary, not a tolerance); the real-listener
refusal; ledger exactly-one-line discipline; controller unit tests
(notch adaptation, step-size stability, leak bounding on noise);
and the cut-output gate (diverged S-hat past the 90 deg rule).

Local only: ledger and outputs are redirected to temp dirs. No
network, no broadcast, no transmission anywhere. Every depth number
here is IN-FILE residual, never acoustic cancellation.
"""

import json
import math
import os
import sys
import tempfile

import numpy as np
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ars_core import gungnir
from ars_core import gungnir_feedback as fb
from ars_core.gungnir import (
    FEEDBACK_LOOP_SCOPE,
    GungnirRefusal,
    NotConnectedError,
    TRANSMISSION_NONE,
    calculate_phase_inverted_counter,
    db_to_linear,
    ethics_gate_phase_inverted,
)


def _candidate():
    return gungnir.op1_candidate()


def _auth(**overrides):
    auth = {
        "target": {
            "node_channel": (
                "harmonic_stack recurrence stream (Survey baseline "
                "journal 102658d5)"),
            "baseline_pass_id": "d83f257e98bd",
        },
        "dissonance_evidence": {"fundamental_hz": 58.3,
                                "measured": True},
        "counter_spec": None,  # filled by the loop per step (R8)
        "authorized_by": "user tapped 'Yes, Gungnir too' 2026-11-29",
        "scope": FEEDBACK_LOOP_SCOPE,
    }
    auth.update(overrides)
    return auth


def _config(**overrides):
    kw = dict(segment_duration_s=0.25, max_steps=8,
              target_depth_db=10.0, sustain_steps=2)
    kw.update(overrides)
    return fb.FeedbackConfig(**kw)


def _ledger_lines(td):
    path = os.path.join(td, "ledger.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _run_loop(sensor, auth=None, config=None, td=None):
    """Run the loop with the ledger redirected; returns (result, out_dir).

    ``td`` defaults to the directory of the redirected LEDGER_PATH
    (every test sets it first)."""
    if td is None:
        td = os.path.dirname(gungnir.LEDGER_PATH)
    out_dir = os.path.join(td, "out")
    result = fb.run_feedback_loop(
        _candidate(), auth if auth is not None else _auth(),
        sensor, out_dir,
        config=config if config is not None else _config())
    return result, out_dir


class _WrapperSensor:
    """Wrap a SimulatedSensor and mutate its measurements."""

    def __init__(self, base, mutate):
        self._base = base
        self._mutate = mutate

    def connect(self):
        return self._base.connect()

    def read(self, duration_s=1.0, sample_rate_hz=48000):
        meas = self._base.read(duration_s, sample_rate_hz)
        return self._mutate(meas)


# --- simulated sensor -------------------------------------------------------

def test_sim_reproduces_op1_at_t0():
    sensor = fb.SimulatedSensor(seed=0)
    meas = sensor.read(1.0, 48000)
    assert meas.step_index == 0
    assert [c["freq_hz"] for c in meas.components] == [
        58.3, 117.4, 174.7, 235.4, 352.9]
    assert [round(c["amplitude_linear"], 6) for c in meas.components] == [
        round(db_to_linear(db), 6)
        for db in (-39.5, -39.5, -40.4, -45.0, -41.0)]
    assert [c.get("phase_rad") or 0.0 for c in meas.components] == [0.0] * 5
    fund = meas.components[0]
    assert fund["assumed"] is True and fund["measured"] is False
    assert "strongest measured partial" in fund["assumption_source"]
    assert all(c["measured"] is True for c in meas.components[1:])


def test_sim_determinism_same_seed():
    a = fb.SimulatedSensor(seed=7)
    b = fb.SimulatedSensor(seed=7)
    for _ in range(5):
        ma, mb = a.read(0.25, 48000), b.read(0.25, 48000)
        assert np.array_equal(ma.samples, mb.samples)
        assert [c["freq_hz"] for c in ma.components] == [
            c["freq_hz"] for c in mb.components]
        assert [c["amplitude_linear"] for c in ma.components] == [
            c["amplitude_linear"] for c in mb.components]


def test_sim_drift_partials_track_independently():
    sensor = fb.SimulatedSensor(seed=3)
    sensor.read(0.25, 48000)
    seen_off_harmonic = False
    for _ in range(12):
        meas = sensor.read(0.25, 48000)
        f0 = meas.components[0]["freq_hz"]
        freqs = [c["freq_hz"] for c in meas.components]
        # Bounded +/-0.5 Hz around each Op 1 value.
        for f, f_op1 in zip(freqs, fb.OP1_FREQS_HZ):
            assert abs(f - f_op1) <= 0.5 + 1e-9
        assert abs(f0 - 58.3) <= 0.5 + 1e-9
        # Partials are NOT f0*k: at least one step must show a
        # deviation from the exact harmonic (they walk independently).
        if any(abs(f - f0 * k) > 0.05
               for f, k in zip(freqs[1:], (2, 3, 4, 6))):
            seen_off_harmonic = True
        # Amplitudes stay within +/-20% of the Op 1 values.
        for c, db in zip(meas.components, fb.OP1_DB):
            amp0 = db_to_linear(db)
            assert 0.8 * amp0 <= c["amplitude_linear"] <= 1.2 * amp0
    assert seen_off_harmonic


def test_sim_noise_floor_minus_60_dbfs():
    sensor = fb.SimulatedSensor(seed=0)
    meas = sensor.read(1.0, 48000)
    assert meas.noise_floor_linear == pytest.approx(0.001, rel=1e-9)
    # Fit residual of the clean 5-component model is ~ the noise.
    _, resid = gungnir._fit_components(
        meas.samples, 48000,
        [c["freq_hz"] for c in meas.components], 0.0)
    assert resid == pytest.approx(0.001, rel=0.25)


# --- never-amplify ----------------------------------------------------------

def test_enforce_never_amplify_caps_each_component():
    comps = [dict(c) for c in gungnir.OP1_COMPONENTS]
    spec = calculate_phase_inverted_counter(comps)
    # A spec that would amplify 2x without the cap.
    for c in spec["components"]:
        c["amplitude_linear"] *= 2.0
    spec["envelope_cap"] *= 2.0
    capped, capped_freqs = fb.enforce_never_amplify(spec, comps)
    assert sorted(capped_freqs) == [58.3, 117.4, 174.7, 235.4, 352.9]
    for c, m in zip(capped["components"], comps):
        m_amp = (m.get("amplitude_linear")
                 or db_to_linear(m["amplitude_db"]))
        assert c["amplitude_linear"] <= m_amp + 1e-12
    assert capped["envelope_cap"] <= sum(
        (m.get("amplitude_linear") or db_to_linear(m["amplitude_db"]))
        for m in comps) + 1e-12


def test_enforce_never_amplify_refuses_unknown_component():
    comps = [dict(c) for c in gungnir.OP1_COMPONENTS]
    spec = calculate_phase_inverted_counter(comps)
    spec["components"].append(
        {"freq_hz": 440.0, "amplitude_linear": 0.01,
         "measured_amplitude_linear": 0.01, "measured": True})
    with pytest.raises(GungnirRefusal, match="cannot be established"):
        fb.enforce_never_amplify(spec, comps)


def test_enforce_never_amplify_refuses_nonfinite():
    comps = [dict(c) for c in gungnir.OP1_COMPONENTS]
    spec = calculate_phase_inverted_counter(comps)
    spec["components"][0]["amplitude_linear"] = float("nan")
    with pytest.raises(GungnirRefusal, match="not finite"):
        fb.enforce_never_amplify(spec, comps)


def test_loop_never_amplifies_under_aggressive_mu():
    # mu=1.9 is inside the 0<mu<2 bound but near it: the loop must
    # still never execute an amplifying counter.
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            fb.SimulatedSensor(seed=1),
            config=_config(mu=1.9, max_steps=4))
        assert result is not None
        for line in _ledger_lines(td):
            if line.get("outcome") != "step_ok":
                continue
            for c, m in zip(
                    line["counter_spec_as_executed"]["components"],
                    gungnir.OP1_COMPONENTS):
                m_amp = (m.get("amplitude_linear")
                         or db_to_linear(m["amplitude_db"]))
                assert c["amplitude_linear"] <= m_amp * 1.05  # drifted amp
            assert line["counter_spec_as_executed"]["envelope_cap"] <= (
                sum(db_to_linear(db) for db in fb.OP1_DB) * 1.21)


# --- stop-on-mismatch (all four triggers) -----------------------------------

def test_stop_on_mismatch_f0_drift():
    def mutate(meas):
        meas.components[0]["freq_hz"] = 59.2  # 0.9 Hz off
        return meas
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, out_dir = _run_loop(
            _WrapperSensor(fb.SimulatedSensor(seed=0), mutate))
        assert result.outcome == "stopped_mismatch_f0_drift"
        assert result.steps_completed == 0
        lines = _ledger_lines(td)
        assert len(lines) == 1 and lines[0]["outcome"] == result.outcome
        assert not os.path.exists(out_dir) or not os.listdir(out_dir)


def test_stop_on_mismatch_weak_partials():
    def mutate(meas):
        # Two partials fall below 3x the noise floor (0.003).
        meas.components[2]["amplitude_linear"] = 0.001
        meas.components[2]["measured_amplitude_linear"] = 0.001
        meas.components[3]["amplitude_linear"] = 0.001
        meas.components[3]["measured_amplitude_linear"] = 0.001
        return meas
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            _WrapperSensor(fb.SimulatedSensor(seed=0), mutate))
        assert result.outcome == "stopped_mismatch_weak_partials"
        assert result.steps_completed == 0
        assert len(_ledger_lines(td)) == 1


def test_stop_on_mismatch_unexpected_component():
    def mutate(meas):
        meas.components.append(
            {"freq_hz": 250.0, "amplitude_linear": 0.008,
             "measured_amplitude_linear": 0.008, "measured": True,
             "assumed": False, "phase_rad": 0.0, "k": None,
             "source": "rogue"})
        return meas
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            _WrapperSensor(fb.SimulatedSensor(seed=0), mutate))
        assert result.outcome == "stopped_mismatch_unexpected_component"
        assert len(_ledger_lines(td)) == 1


def test_stop_on_mismatch_fit_residual():
    def mutate(meas):
        # A rogue tone in the SAMPLES (not in the components): the
        # 5-component model can no longer explain the waveform.
        sr = meas.sample_rate_hz
        t = np.arange(len(meas.samples), dtype=float) / sr + meas.t0_s
        meas.samples = meas.samples + 0.008 * np.sin(
            2.0 * np.pi * 250.0 * t)
        return meas
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            _WrapperSensor(fb.SimulatedSensor(seed=0), mutate))
        assert result.outcome == "stopped_mismatch_fit_residual"
        assert len(_ledger_lines(td)) == 1


# --- gate enforcement on the loop path --------------------------------------

def test_gate_refuses_local_synthesis_scope_on_loop_path():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="ethics gate REFUSED"):
            _run_loop(fb.SimulatedSensor(seed=0),
                      auth=_auth(scope="local synthesis only"))
        lines = _ledger_lines(td)
        # Gate refusal line + terminal line, no step lines, no WAVs.
        assert [l["outcome"] for l in lines] == [
            "refused_ethics_gate", "stopped_gate_refusal"]
        assert all(l["transmission"] == TRANSMISSION_NONE for l in lines)


def test_gate_refuses_broadcast_dry_run_scope_on_loop_path():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="ethics gate REFUSED"):
            _run_loop(fb.SimulatedSensor(seed=0),
                      auth=_auth(scope="broadcast dry-run only"))
        lines = _ledger_lines(td)
        assert [l["outcome"] for l in lines] == [
            "refused_ethics_gate", "stopped_gate_refusal"]


def test_gate_refuses_missing_authorized_by_on_loop_path():
    auth = _auth()
    del auth["authorized_by"]
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="ethics gate REFUSED"):
            _run_loop(fb.SimulatedSensor(seed=0), auth=auth)
        lines = _ledger_lines(td)
        assert lines[0]["outcome"] == "refused_ethics_gate"


def test_gate_r8_auth_without_spec_refuses_on_loop_path():
    # R8: a complete positional spec with an auth dict lacking
    # counter_spec REFUSES, even with the feedback scope.
    counter = calculate_phase_inverted_counter(
        [dict(c) for c in gungnir.OP1_COMPONENTS])
    auth = _auth()
    auth["counter_spec"] = None
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal,
                           match="authorization_counter_spec_present"):
            ethics_gate_phase_inverted(
                counter, auth,
                target=auth["target"],
                dissonance_evidence=auth["dissonance_evidence"],
                measured_freqs=[c["freq_hz"]
                                for c in counter["components"]],
                operation=fb.FEEDBACK_OPERATION,
                allowed_scopes=(FEEDBACK_LOOP_SCOPE,))
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "refused_ethics_gate"


def test_feedback_authorization_refused_on_run_operation():
    # A feedback-scope authorization must NOT authorize the
    # open-loop local-synthesis path (and vice versa).
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        auth = _auth()  # feedback loop local only
        with pytest.raises(GungnirRefusal, match="ethics gate REFUSED"):
            gungnir.run_operation(_candidate(), auth,
                                  os.path.join(td, "out"))
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "refused_ethics_gate"


def test_feedback_scope_constant():
    assert FEEDBACK_LOOP_SCOPE == "feedback loop local only"
    assert gungnir.FEEDBACK_LOOP_SCOPE == "feedback loop local only"
    assert FEEDBACK_LOOP_SCOPE not in (
        gungnir.LOCAL_SYNTHESIS_SCOPE,
        gungnir.BROADCAST_DRY_RUN_SCOPE)


# --- convergence + stability -------------------------------------------------

def test_convergence_within_steps_and_sustained():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            fb.SimulatedSensor(seed=0),
            config=_config(max_steps=10, sustain_steps=2))
        assert result.outcome == "converged"
        assert result.steps_completed <= 3  # converges fast, then stops
        depths = [s.depth["broadband_db"] for s in result.step_results]
        assert all(d >= 10.0 for d in depths)
        assert all(d >= 0.0 for d in depths)  # never louder than measured
        # Per-partial depths are reported for every partial.
        for s in result.step_results:
            assert len(s.depth["per_partial_db"]) == 5
            assert all(v >= 0.0 for v in
                       s.depth["per_partial_db"].values())


def test_stability_under_drift_and_noise():
    # Target depth 30 dB broadband is unreachable (the -60 dBFS
    # noise floor caps broadband depth near ~23 dB), so the loop
    # runs all max_steps: every step must stay >= 10 dB and never
    # louder than the uncontrolled signal.
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            fb.SimulatedSensor(seed=11),
            config=_config(segment_duration_s=0.5, max_steps=8,
                           target_depth_db=30.0, sustain_steps=2))
        assert result.outcome == "completed_max_steps"
        assert result.steps_completed == 8
        depths = [s.depth["broadband_db"] for s in result.step_results]
        assert all(d >= 10.0 for d in depths), depths
        assert all(d >= 0.0 for d in depths)
        # Holds: no step more than 6 dB below the first step's depth.
        assert min(depths) >= depths[0] - 6.0, depths


def test_measure_cancellation_depth_known_case():
    sr = 48000
    t = np.arange(sr, dtype=float) / sr
    tone = 0.01 * np.sin(2.0 * np.pi * 58.3 * t)
    resid = 0.001 * np.sin(2.0 * np.pi * 58.3 * t)
    depth = fb.measure_cancellation_depth(tone, resid, [58.3], sr)
    assert depth["broadband_db"] == pytest.approx(20.0, abs=0.05)
    assert depth["per_partial_db"]["58.3"] == pytest.approx(
        20.0, abs=0.05)
    depth_same = fb.measure_cancellation_depth(tone, tone, [58.3], sr)
    assert depth_same["broadband_db"] == pytest.approx(0.0, abs=0.05)


# --- latency: the REAL budgets -----------------------------------------------

def test_latency_2p9ms_is_the_zero_boundary_not_a_tolerance():
    # 2.9 ms at 58.3 Hz: 60.9 deg, residual 1.013x, -0.1 dB (AMPLIFIES).
    assert fb.residual_factor(2.9, 58.3) == pytest.approx(1.013, abs=0.002)
    assert fb.cancellation_db_for_delay(2.9, 58.3) == pytest.approx(
        -0.1, abs=0.15)
    # 2.86 ms is the exact 60 deg / 0 dB boundary.
    assert fb.cancellation_db_for_delay(2.86, 58.3) == pytest.approx(
        0.0, abs=0.15)
    # The worked examples from the research tables.
    assert fb.cancellation_db_for_delay(0.5, 58.3) == pytest.approx(
        14.8, abs=0.15)
    assert fb.cancellation_db_for_delay(1.0, 58.3) == pytest.approx(
        8.8, abs=0.15)


def test_latency_real_budgets():
    # 10 dB needs <0.87 ms (fundamental) / <0.14 ms (whole stack,
    # set by 352.9 Hz); 20 dB needs <0.27 ms / <0.045 ms.
    assert fb.cancellation_db_for_delay(0.87, 58.3) == pytest.approx(
        10.0, abs=0.15)
    assert fb.cancellation_db_for_delay(0.27, 58.3) == pytest.approx(
        20.0, abs=0.15)
    # The stack budgets are rounded in the research tables (exact:
    # 0.1436 ms at 352.9 Hz for 10 dB); 0.14 ms must give >= 10 dB.
    assert fb.cancellation_db_for_delay(0.14, 352.9) >= 10.0
    assert fb.cancellation_db_for_delay(0.1436, 352.9) == pytest.approx(
        10.0, abs=0.15)
    assert fb.cancellation_db_for_delay(0.045, 352.9) == pytest.approx(
        20.0, abs=0.15)
    assert fb.LATENCY_BUDGET_10DB_FUNDAMENTAL_MS == 0.87
    assert fb.LATENCY_BUDGET_20DB_FUNDAMENTAL_MS == 0.27
    assert fb.LATENCY_BUDGET_10DB_STACK_MS == 0.14
    assert fb.LATENCY_BUDGET_20DB_STACK_MS == 0.045


def test_latency_remote_routes_fail_real_budgets():
    report = fb.analyze_latency()
    assert report["remote_routes_fail_all_budgets"] is True
    ice = report["per_route_per_budget"]["icecast_best_ms"]
    # Best-case Icecast (2000 ms) vs the 10 dB fundamental budget.
    assert ice["10db_fundamental_ms"]["margin_ratio"] == pytest.approx(
        2000.0 / 0.87, rel=1e-9)
    assert ice["10db_fundamental_ms"]["margin_ratio"] > 2000
    # vs the whole-stack budget it is worse by ~6x more.
    assert ice["10db_stack_ms"]["margin_ratio"] > 14000
    atlas = report["per_route_per_budget"]["atlas_interval_ms"]
    assert atlas["10db_fundamental_ms"]["margin_ratio"] > 68000
    webrtc = report["per_route_per_budget"]["webrtc_best_ms"]
    assert webrtc["10db_fundamental_ms"]["margin_ratio"] > 170


# --- real listener refusal ----------------------------------------------------

def test_real_listener_refuses_every_call():
    sensor = fb.RealListenerSensor()
    with pytest.raises(NotConnectedError, match="no listener connected"):
        sensor.connect()
    with pytest.raises(NotConnectedError, match="no listener connected"):
        sensor.read()
    with pytest.raises(NotConnectedError, match="no listener connected"):
        sensor.read()  # still refuses on every call, never fakes data


def test_loop_with_real_listener_raises_and_closes_ledger():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(NotConnectedError):
            _run_loop(fb.RealListenerSensor())
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "stopped_sensor_error"
        assert lines[0]["steps_completed"] == 0


# --- ledger discipline ---------------------------------------------------------

def test_ledger_exactly_one_line_per_step_plus_terminal():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, out_dir = _run_loop(
            fb.SimulatedSensor(seed=0),
            config=_config(max_steps=10, sustain_steps=2))
        lines = _ledger_lines(td)
        n_steps = result.steps_completed
        assert len(lines) == n_steps + 1
        step_lines = lines[:n_steps]
        terminal = lines[-1]
        assert all(l["operation"] == fb.FEEDBACK_OPERATION
                   for l in lines)
        assert all(l["mode"] == fb.FEEDBACK_MODE for l in lines)
        assert all(l["outcome"] == "step_ok" for l in step_lines)
        assert terminal["outcome"] == "converged"
        assert terminal["steps_completed"] == n_steps
        for l in lines:
            assert l["transmission"] == TRANSMISSION_NONE
            assert "IN-FILE" in l["what_this_is"]
            assert "not acoustic cancellation" in l["what_this_is_not"]
            assert "ASSUMED" in l["assumed_fundamental_caveat"]
        for i, l in enumerate(step_lines):
            assert l["step_index"] == i
            assert "measured" in l and "counter_spec_as_executed" in l
            assert "cancellation_depth_db" in l
            assert "broadband_db" in l["cancellation_depth_db"]
            assert len(l["cancellation_depth_db"]["per_partial_db"]) == 5
            assert "phase_error_deg" in l and "latency_ms" in l
            assert l["latency_ms"]["physical_budget_10db_stack_ms"] == 0.14
            assert l["ethics_gate_symbolic_ethics_protocol"]["overall"].startswith("PASS")
        assert sorted(os.listdir(out_dir)) == [
            f"feedback-step-{i:03d}-counter.wav" for i in range(n_steps)]


def test_stop_writes_terminal_only():
    def mutate(meas):
        meas.components[0]["freq_hz"] = 59.2
        return meas
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            _WrapperSensor(fb.SimulatedSensor(seed=0), mutate))
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "stopped_mismatch_f0_drift"
        assert "IN-FILE" in lines[0]["what_this_is"]
        assert lines[0]["transmission"] == TRANSMISSION_NONE


# --- controller unit tests ------------------------------------------------------

def test_controller_notch_adaptation():
    sensor = fb.SimulatedSensor(seed=0)
    meas = sensor.read(1.0, 48000)
    ctrl = fb.FeedbackController(fb.FeedbackConfig(
        segment_duration_s=1.0))
    res = ctrl.adapt(meas)
    # Amplitudes converge to the measured values (leak bias ~0.2%).
    for c in res.spec["components"]:
        ratio = (c["amplitude_linear"]
                 / c["measured_amplitude_linear"])
        assert 0.95 <= ratio <= 1.0, ratio
    # Phase errors small (leak beta=0.001: ~0.7 deg at 58.3 Hz).
    assert max(abs(v) for v in res.phase_error_deg.values()) < 2.0
    # In-loop residual depth: broadband noise-limited, per-partial deep.
    depth = fb.measure_cancellation_depth(
        meas.samples, meas.samples + res.counter_samples,
        [c["freq_hz"] for c in meas.components], 48000, 0.0)
    assert depth["broadband_db"] >= 15.0
    assert all(v >= 25.0 for v in depth["per_partial_db"].values())
    # Ten weights total: one two-weight notch per harmonic.
    assert len(res.weights) == 5
    assert all(len(w) == 2 for w in res.weights)


def test_controller_step_size_stability():
    # mu=1.9 (just inside the 0<mu<2 NLMS bound): weights stay
    # finite and bounded, the loop does not diverge.
    sensor = fb.SimulatedSensor(seed=0)
    meas = sensor.read(0.25, 48000)
    ctrl = fb.FeedbackController(fb.FeedbackConfig(
        segment_duration_s=0.25, mu=1.9))
    res = ctrl.adapt(meas)
    assert all(math.isfinite(v) for w in res.weights for v in w)
    max_amp = max(db_to_linear(db) for db in fb.OP1_DB)
    assert max(abs(v) for w in res.weights for v in w) <= 5.0 * max_amp
    # mu outside the bound is refused at config time.
    with pytest.raises(ValueError, match="0 < mu < 2"):
        fb.FeedbackConfig(mu=2.0)
    with pytest.raises(ValueError, match="0 < mu < 2"):
        fb.FeedbackConfig(mu=0.0)


def test_controller_leak_bounds_weights_on_noise_only():
    rng = np.random.default_rng(0)
    noise = rng.normal(0.0, 0.001, 48000)
    meas = fb.Measurement(
        samples=noise, sample_rate_hz=48000, duration_s=1.0, t0_s=0.0,
        components=[], noise_floor_linear=0.001, step_index=0)
    ctrl = fb.FeedbackController(fb.FeedbackConfig(
        segment_duration_s=1.0))
    res = ctrl.adapt(meas)
    # No tone to cancel: the leak keeps the weights near zero
    # instead of blowing up chasing uncorrelated noise.
    assert max(abs(v) for w in res.weights for v in w) < 0.01


def test_controller_tracker_follows_each_partial():
    sensor = fb.SimulatedSensor(seed=5)
    sensor.read(1.0, 48000)
    meas = sensor.read(1.0, 48000)
    ctrl = fb.FeedbackController(fb.FeedbackConfig(
        segment_duration_s=1.0))
    res = ctrl.adapt(meas)
    # The tracker re-estimates each partial's frequency from the
    # samples and agrees with the reported values to ~0.02 Hz.
    for f_str, err in res.tracker_error_hz.items():
        assert abs(err) < 0.05, (f_str, err)
    assert len(res.refined_freqs_hz) == 5


# --- cut-output gate -------------------------------------------------------------

def test_cut_output_gate_on_residual_exceeding_uncontrolled():
    assert fb.residual_exceeds_uncontrolled({"broadband_db": -3.0})
    assert not fb.residual_exceeds_uncontrolled({"broadband_db": 5.0})
    assert not fb.residual_exceeds_uncontrolled({"broadband_db": 0.0})


def test_cut_output_gate_end_to_end_wrong_phase_counter():
    # Force the controller to emit a counter IN PHASE with the signal
    # (180 deg wrong): the file residual doubles, the loop must cut
    # its output to zero and stop, writing no counter file.
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        out_dir = os.path.join(td, "out")
        sensor = fb.SimulatedSensor(seed=0)
        meas = sensor.read(0.25, 48000)
        ctrl = fb.FeedbackController(_config())
        real_adapt = ctrl.adapt

        def bad_adapt(m):
            res = real_adapt(m)
            for c in res.spec["components"]:
                c["phase_rad"] = (c.get("phase_rad") or 0.0) + math.pi
            res.counter_samples = -res.counter_samples
            return res

        ctrl.adapt = bad_adapt
        target = {"node_channel": (
            "harmonic_stack recurrence stream (Survey baseline "
            "journal 102658d5)")}
        auth = _auth()
        auth.setdefault("dissonance_evidence",
                        {"fundamental_hz": 58.3, "measured": True})
        result = ctrl.step(meas, auth, target, out_dir, step_index=0)
        assert result.outcome == "cut_output"
        assert result.depth["broadband_db"] < 0.0
        assert not os.path.exists(out_dir) or not os.listdir(out_dir)


def test_cut_output_gate_on_diverged_secondary_path():
    # S-hat phase error past 90 deg: no positive step size is stable
    # (research §5.2). The loop must cut instead of diverging.
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, out_dir = _run_loop(
            fb.SimulatedSensor(seed=0),
            config=_config(secondary_phase_deg=120.0, mu=0.5,
                           max_steps=6))
        assert result.outcome == "stopped_cut_output"
        assert result.steps_completed == 0
        assert "diverg" in result.reason
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "stopped_cut_output"
        assert not os.path.exists(out_dir) or not os.listdir(out_dir)


def test_cut_output_gate_on_huge_but_finite_divergence():
    # S-hat +100 deg: weights stay finite but astronomically large;
    # the depth guard must still cut instead of crashing.
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, out_dir = _run_loop(
            fb.SimulatedSensor(seed=0),
            config=_config(secondary_phase_deg=100.0, mu=0.5,
                           max_steps=6))
        assert result.outcome == "stopped_cut_output"
        assert result.steps_completed == 0
        assert len(_ledger_lines(td)) == 1


def test_small_secondary_path_error_still_converges():
    # S-hat +45 deg is inside the 90 deg rule: slower, but the loop
    # still converges (cos 45 deg > 0).
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result, _ = _run_loop(
            fb.SimulatedSensor(seed=0),
            config=_config(secondary_phase_deg=45.0, mu=0.2,
                           max_steps=10, sustain_steps=3))
        assert result.outcome == "converged"
        assert all(s.depth["broadband_db"] >= 10.0
                   for s in result.step_results)


def test_stop_method_halts_loop():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        out_dir = os.path.join(td, "out")
        ctrl = fb.FeedbackController(_config(max_steps=10))
        ctrl.stop()
        result = ctrl.run(fb.SimulatedSensor(seed=0), _auth(),
                          {"node_channel": "harmonic_stack"}, out_dir)
        assert result.outcome == "stopped_by_operator"
        assert result.steps_completed == 0
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "stopped_by_operator"


def test_run_returns_none_without_evidence():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result = fb.run_feedback_loop(
            {}, _auth(), fb.SimulatedSensor(seed=0),
            os.path.join(td, "out"), config=_config())
        assert result is None
        assert not os.path.exists(os.path.join(td, "ledger.jsonl"))
