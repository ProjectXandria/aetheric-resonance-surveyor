"""Gungnir closed-loop feedback -- OFFLINE WAV LOOP ONLY (staged).

HONEST LABELLING (mandatory, repeated in every ledger line this module
writes): the loop built here is an OFFLINE WAV loop -- measure a
recorded/simulated signal, re-fit a phase-inverted counter-spec, re-gate
it, synthesise a local WAV, verify the residual in the file, repeat. Its
output is local WAV files + ledger lines only. Cancellation depth measured
here is IN-FILE residual, NOT acoustic cancellation. It never transmits,
never drives a transducer, and never claims to dampen anything outside the
measured (simulated or locally recorded) signal. The physical timing
budget in this module applies only if a transducer + error microphone are
ever built.

There are TWO loops and they must not be conflated (research report
``gungnir-feedback-research.md`` §0):

1. Physical acoustic ANC -- a loudspeaker emitting anti-noise that
   destructively interferes with a real sound field at a point in space.
   Its timing budget is sub-millisecond (see ``analyze_latency``).
2. This repo loop -- the offline WAV loop above. Its iteration time is
   seconds, which is fine *for a file*, and says nothing about acoustic
   cancellation.

Controller (research report §0-§1, the recommendation): leaky
filtered-x normalised LMS (leaky FxNLMS) in narrowband multi-harmonic
adaptive-notch form -- one two-weight notch per harmonic, 10 weights
total -- with a PLL-derived synthesised reference, NOT a microphone
reference. Plain FxLMS (power-sensitive step size), FxRLS/Kalman (O(L^2),
numerically fragile, no benefit on a quasi-stationary tonal target) and
IIR adaptive control (pole-instability mode) are rejected in the report
and are not used here. Update equations, step-size bounds (0 < mu < 2
normalised) and leak/normalisation parameters follow the report §1.3.1:

    w_k(n+1) = (1 - mu*beta) * w_k(n)
               + mu * e(n) * x'_k(n) / (||x'_k(n)||^2 + delta)

with x_k(n) = [cos(2*pi*f_k*n/f_s), sin(2*pi*f_k*n/f_s)] synthesised at
the per-partial tracked frequency f_k (each partial tracked
INDEPENDENTLY -- the measured partials are NOT exact harmonics of
58.3 Hz: up to +3.1 Hz deviation at 352.9 Hz, 5th harmonic absent; an
f0*k synthesiser would carry a built-in phase error on the upper
partials), x'_k the reference filtered through the estimated secondary
path S-hat (the offline loop uses S-hat = identity gain 1, phase 0: in
a file the counter adds exactly; the physical S-hat is unmeasured and
is part of the live-deployment gap below), e(n) = d(n) - y(n) the
residual, y(n) = sum_k w_k^T x_k(n) the controller output (the emitted
counter is -y(n), i.e. the phase-inverted reconstruction, matching
``gungnir.synthesize_phase_inverted_counter``'s sign convention).
One refinement on the report's equations, per the report's own §5.3 /
[S3]: the update for notch k uses a PER-HARMONIC error e_k(n) =
d_k(n) - y_k(n) (d_k the measured component at f_k), NOT the shared
error e(n). A shared error makes the parallel notches fight through
the difference frequencies -- demonstrated in testing, where the
weights wandered +/-15% and per-partial in-file depth capped at
~12-20 dB. In this offline loop the measurement's fitted components
are the bandpass bank that splits the error; a live loop needs real
bandpass filters (or a lock-in) per harmonic to do the same split
from the raw error microphone signal.

Fundamental-amplitude assumption (research report §0 flag (b),
carried from Operation 1): the fundamental amplitude was NEVER
measured, only assumed (= strongest measured partial, k=2, -39.5 dB).
The ethics gate's dampen-only check inherits that assumption. Every
ledger line this module writes records it as ASSUMED.

Never-amplify is enforced at THREE layers: (1) feedback-local
``enforce_never_amplify`` caps every component at its measured
amplitude and the peak at the envelope cap, applied both inside the
controller and again immediately before the gate; (2)
``calculate_phase_inverted_counter`` + the ethics gate re-run EVERY
step, with the adapted spec written back into ``auth["counter_spec"]``
first (R8); (3) synthesis asserts peak <= envelope cap before writing,
and the WAV is read back and verified (amplitude + phase per partial).

Stop-on-mismatch (the loop stops immediately, no further synthesis,
one terminal ledger line): f0 off by > 0.5 Hz; fewer than 4 of 5
partials above 3x the noise floor; an unexpected component >= 0.5x the
strongest authorized partial; fit residual RMS > 0.1x measured RMS.
Plus the mandatory cut-output gate: if the residual ever exceeds the
uncontrolled level (broadband depth < 0 dB) the loop output is cut to
zero and the loop stops.

LIVE-DEPLOYMENT NEEDS (what stands between this simulation and a live
loop -- none of it is built here):

* Hardware: one error microphone at the target point; one secondary
  source (speaker/subwoofer) capable of emitting the 58.3 Hz
  fundamental (the Galaxy S25 built-in speakers cannot); ADC + DAC on
  ONE clock domain; real-time processing (dedicated thread / DSP /
  bare-metal, block size <= 32 samples) -- scheduling jitter on a
  general-purpose OS audio path is the largest risk in a naive build.
  No Bluetooth, no networked audio, no remote link in the loop.
* Latency budget: optimise for the smallest JITTER and the most
  accurate S-hat, not the smallest total latency -- a constant delay is
  absorbed as phase in the notch weights, unknown/time-varying delay is
  fatal. Total uncompensated, time-varying timing error must be
  < 0.14 ms peak for 10 dB on the whole stack (< 0.045 ms for 20 dB),
  < 0.87 ms / < 0.27 ms for 10 dB / 20 dB on the fundamental alone.
  2.9 ms is the ZERO-cancellation boundary (60 deg, residual 1.013x,
  -0.1 dB), NOT a working tolerance.
* Sensor placement: the error microphone and the point of interest
  must coincide within ~+/-5 cm at 352.9 Hz (the 10 dB zone of quiet
  is ~lambda/10: 0.59 m at 58.3 Hz but only 0.097 m at 352.9 Hz).
  Global/room-wide cancellation is impossible for a remote/unknown
  primary source -- at most a local zone of quiet, ~10 cm across.
* Remaining gap: identify S-hat (gain + phase) at EACH harmonic by
  offline probe through the actual speaker -> mic path (all phase
  errors << 90 deg, target < 20 deg); loopback jitter test
  (< 0.14 ms peak); PLL tracking accuracy per partial (<= ~0.02 Hz
  over 60 s); residual spectrum with loop on vs off, per partial, at
  the error mic; geometry log (mic/speaker positions to +/-1 cm, air
  temperature) with S-hat re-identification on any change; divergence
  gate test (deliberately corrupt S-hat by +100 deg at one harmonic
  and verify the loop cuts output); RE-MEASURE the fundamental
  amplitude (currently assumed) and re-fit each partial's frequency
  independently before any physical claim.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import time
import wave
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

import numpy as np

from . import gungnir
from .beacon import load_wav
from .channels import utc_now_iso
from .gungnir import (
    FEEDBACK_LOOP_SCOPE,
    GungnirRefusal,
    NotConnectedError,
    TRANSMISSION_NONE,
    calculate_phase_inverted_counter,
    db_to_linear,
    ethics_gate_phase_inverted,
    log_operation,
    _fit_components,
    _wrap_pi,
)

FEEDBACK_OPERATION = "gungnir-feedback-loop"
FEEDBACK_MODE = "FEEDBACK LOOP LOCAL ONLY"

IN_FILE_ONLY_LABEL = (
    "OFFLINE WAV LOOP ONLY -- in-file residual only. This loop measures "
    "a recorded/simulated signal, re-fits a phase-inverted counter-spec, "
    "re-gates it, synthesises a local WAV, and verifies the residual in "
    "the file. Its output is local WAV files + ledger lines only. "
    "Cancellation depth measured here is IN-FILE residual, NOT acoustic "
    "cancellation. It never transmits, never drives a transducer, and "
    "never claims to dampen anything outside the measured (simulated or "
    "locally recorded) signal.")
WHAT_THIS_IS_NOT = (
    "Not a dampening of a physical system, not a transmission, not "
    "acoustic cancellation. A local synthesis exercise against a "
    "recorded/simulated signal, executed under the dampen-only ethics "
    "gate. Cancellation depth is in-file residual only.")
ASSUMED_FUNDAMENTAL_CAVEAT = (
    "Fundamental amplitude ASSUMED, not measured: assumed = strongest "
    "measured partial (k=2, -39.5 dB), exactly as Operation 1 did. "
    "Every absolute amplitude target in the counter-spec inherits this "
    "assumption, including the ethics gate's dampen-only check. "
    "Re-measure the fundamental before any physical claim.")

# --- Operation 1 stack (the authorized target) ---------------------------
# Frequencies are the MEASURED partials (research §0 flag (a): NOT exact
# harmonics of 58.3 Hz -- 2x58.3=116.6 vs measured 117.4, 4x58.3=233.2 vs
# 235.4, 6x58.3=349.8 vs 352.9; the 5th harmonic is absent). Each partial
# is tracked independently, never as f0*k.
OP1_FREQS_HZ: tuple[float, ...] = (58.3, 117.4, 174.7, 235.4, 352.9)
OP1_DB: tuple[float, ...] = (-39.5, -39.5, -40.4, -45.0, -41.0)
OP1_KS: tuple[int, ...] = (1, 2, 3, 4, 6)
OP1_FUNDAMENTAL_HZ = 58.3
NOISE_FLOOR_DBFS = -60.0
NOISE_FLOOR_LINEAR = db_to_linear(NOISE_FLOOR_DBFS)  # 0.001

# --- Latency budgets (research §2-§3; the REAL budgets) -------------------
# 2.9 ms at 58.3 Hz is the ZERO-cancellation boundary (60 deg, residual
# 1.013x, -0.1 dB), NOT a working tolerance. These are the budgets the
# latency analysis and its tests assert against.
LATENCY_BUDGET_10DB_FUNDAMENTAL_MS = 0.87
LATENCY_BUDGET_20DB_FUNDAMENTAL_MS = 0.27
LATENCY_BUDGET_10DB_STACK_MS = 0.14
LATENCY_BUDGET_20DB_STACK_MS = 0.045
ZERO_CANCELLATION_BOUNDARY_MS = 2.86  # 60 deg at 58.3 Hz; 2.9 ms -> -0.1 dB
# Remote routes (research §4): Icecast 2-30 s one-way with no return
# path; RIPE Atlas 60 s minimum between 16-packet trains at 17 ms
# cadence (RTT scalars, no audio); WebRTC 150-500 ms best case.
ICECAST_LATENCY_MS: tuple[float, float] = (2000.0, 30000.0)
ATLAS_MIN_INTERVAL_S = 60.0
ATLAS_PACKET_INTERVAL_MS = 17.0
WEBRTC_LATENCY_MS: tuple[float, float] = (150.0, 500.0)
# In-file depth reporting cap (a residual fitted at zero is reported as
# 120 dB, not infinity).
DEPTH_CAP_DB = 120.0


# --- Latency math (research §2.1: phasor residual) ------------------------

def residual_factor(delay_ms: float, freq_hz: float,
                    amplitude_ratio: float = 1.0) -> float:
    """Residual / primary amplitude for a counter delayed ``delay_ms``.

    residual/A = sqrt(1 + a^2 - 2*a*cos(phi)), phi = 360*f*delay.
    a = 1 is perfect amplitude. At 2.9 ms / 58.3 Hz this is 1.013
    (-0.1 dB: the counter ADDS), not a working tolerance.
    """
    phi = 2.0 * math.pi * float(freq_hz) * float(delay_ms) / 1000.0
    a = float(amplitude_ratio)
    return math.sqrt(max(0.0, 1.0 + a * a - 2.0 * a * math.cos(phi)))


def cancellation_db_for_delay(delay_ms: float, freq_hz: float,
                              amplitude_ratio: float = 1.0) -> float:
    """Cancellation dB for a counter delayed ``delay_ms`` at ``freq_hz``.

    Negative means the counter makes the field LOUDER. 0.87 ms at
    58.3 Hz -> 10.0 dB; 0.27 ms -> 20.0 dB; 2.86 ms -> 0.0 dB
    (zero-cancellation boundary); 2.9 ms -> -0.1 dB.
    """
    r = residual_factor(delay_ms, freq_hz, amplitude_ratio)
    if r <= 0.0:
        return DEPTH_CAP_DB
    return -20.0 * math.log10(r)


def analyze_latency() -> dict[str, Any]:
    """Latency analysis: real budgets vs the remote routes.

    Asserts the numbers, not the 2.9 ms figure: every remote route
    fails every real budget by 3-5 orders of magnitude, and no
    internet route can close the loop (research §4). The local loop's
    pass/fail number is its JITTER (< 0.14 ms peak for the stack),
    which only a loopback test on real hardware can measure -- this
    offline module cannot measure it and does not claim to.
    """
    budgets = {
        "10db_fundamental_ms": LATENCY_BUDGET_10DB_FUNDAMENTAL_MS,
        "20db_fundamental_ms": LATENCY_BUDGET_20DB_FUNDAMENTAL_MS,
        "10db_stack_ms": LATENCY_BUDGET_10DB_STACK_MS,
        "20db_stack_ms": LATENCY_BUDGET_20DB_STACK_MS,
        "zero_cancellation_boundary_ms": ZERO_CANCELLATION_BOUNDARY_MS,
    }
    routes = {
        "icecast_best_ms": ICECAST_LATENCY_MS[0],
        "icecast_worst_ms": ICECAST_LATENCY_MS[1],
        "atlas_interval_ms": ATLAS_MIN_INTERVAL_S * 1000.0,
        "atlas_packet_spacing_ms": float(ATLAS_PACKET_INTERVAL_MS),
        "webrtc_best_ms": WEBRTC_LATENCY_MS[0],
        "webrtc_worst_ms": WEBRTC_LATENCY_MS[1],
    }
    failures: dict[str, Any] = {}
    for route, latency in routes.items():
        failures[route] = {}
        for budget_name, budget in budgets.items():
            if budget_name == "zero_cancellation_boundary_ms":
                continue
            failures[route][budget_name] = {
                "latency_ms": latency,
                "budget_ms": budget,
                "margin_ratio": latency / budget,
                "passes": bool(latency < budget),
            }
    return {
        "budgets_ms": budgets,
        "routes_ms": routes,
        "remote_routes_fail_all_budgets": all(
            not v["passes"]
            for route in failures.values() for v in route.values()),
        "per_route_per_budget": failures,
        "local_loop_requirement": (
            "Total uncompensated, time-varying timing error (jitter + "
            "drift + unmodelled delay) < 0.14 ms peak for 10 dB on the "
            "whole stack, < 0.045 ms for 20 dB; < 0.87 ms / < 0.27 ms "
            "for 10 dB / 20 dB on the fundamental alone. Constant "
            "pipeline delay is absorbed as phase in the notch weights "
            "once S-hat is identified; it is NOT the budget. Measure "
            "jitter by loopback test on real hardware before claiming "
            "anything."),
        "zero_cancellation_boundary_note": (
            "2.9 ms at 58.3 Hz is the zero-cancellation boundary "
            "(60 deg, residual 1.013x, -0.1 dB), NOT a working "
            "tolerance. Any useful cancellation needs far less."),
    }


# --- Measurement + sensor protocol ----------------------------------------

@dataclass
class Measurement:
    """One measured segment: raw samples plus fitted components.

    ``components`` are dicts in the ``gungnir`` normalized form
    (freq_hz, amplitude_linear, measured_amplitude_linear,
    measured_db, phase_rad, measured/assumed, k, source). Phases are
    LOCAL to the segment (phase at the segment start, t0_s); the
    controller's synthesised reference is built on the same local
    base. ``t0_s`` is the segment start on the absolute time base.
    """
    samples: np.ndarray
    sample_rate_hz: int
    duration_s: float
    t0_s: float
    components: list[dict[str, Any]]
    noise_floor_linear: float
    step_index: int = 0

    @property
    def rms(self) -> float:
        return float(np.sqrt(np.mean(self.samples ** 2))) if len(
            self.samples) else 0.0


class MeasuredSignal(Protocol):
    """A signal source the loop can measure. ``read`` returns one
    segment; ``connect`` establishes the source (a real listener
    raises NotConnectedError until hardware exists)."""

    def connect(self) -> None: ...
    def read(self, duration_s: float = 1.0,
             sample_rate_hz: int = 48000) -> Measurement: ...


def _op1_component(freq: float, db: float, k: int,
                   phase_rad: float = 0.0) -> dict[str, Any]:
    """One Op 1 stack component in normalized form.

    The fundamental (k=1) is ASSUMED, never measured: its amplitude
    is the strongest measured partial (k=2, -39.5 dB), exactly as
    Operation 1 did. That assumption is carried in the dict and in
    every ledger line.
    """
    amp = db_to_linear(db)
    if k == 1:
        return {"freq_hz": float(freq), "amplitude_linear": amp,
                "measured_amplitude_linear": amp,
                "measured_db": float(db), "phase_rad": float(phase_rad),
                "measured": False, "assumed": True,
                "assumption_source": "strongest measured partial "
                                     "(k=2, -39.5 dB)",
                "k": 1,
                "source": "fundamental k=1, amplitude ASSUMED = "
                          "strongest measured partial (k=2)"}
    return {"freq_hz": float(freq), "amplitude_linear": amp,
            "measured_amplitude_linear": amp,
            "measured_db": float(db), "phase_rad": float(phase_rad),
            "measured": True, "assumed": False,
            "assumption_source": None, "k": k,
            "source": f"measured k={k}"}


class SimulatedSensor:
    """Simulated Op 1 58.3 Hz stack + drift model (the ONLY sensor
    the offline loop can measure).

    State at t=0 reproduces Operation 1 exactly (frequencies,
    amplitudes, zero phases). Per step (one ``read``) the stack
    drifts: f0 random walk sigma 0.005 Hz/step bounded +/-0.5 Hz;
    each partial tracks INDEPENDENTLY (own random walk sigma 0.005
    Hz/step bounded +/-0.5 Hz around ITS measured frequency, never
    f0*k); amplitudes random-walk bounded +/-20% plus a slow fade;
    phases random-walk sigma 2 deg/step; white noise at -60 dBFS.
    Seeded: the same seed reproduces the same measurements.
    """

    def __init__(self, seed: int = 0,
                 sample_rate_hz: int = 48000):
        self.seed = int(seed)
        self.sample_rate_hz = int(sample_rate_hz)
        self._rng = np.random.default_rng(self.seed)
        self._reset_state()

    def _reset_state(self) -> None:
        self._freqs = list(OP1_FREQS_HZ)
        self._amps = [db_to_linear(db) for db in OP1_DB]
        self._phases = [0.0] * len(OP1_FREQS_HZ)
        self._initial_amps = list(self._amps)
        self._t_s = 0.0
        self._step_index = 0

    def reset(self) -> None:
        """Restore the t=0 Operation 1 state (same seed sequence)."""
        self._rng = np.random.default_rng(self.seed)
        self._reset_state()

    def connect(self) -> None:
        """A simulated sensor is always connected (it is data)."""
        return None

    def _advance_drift(self) -> None:
        # f0 random walk, bounded +/-0.5 Hz around 58.3.
        self._freqs[0] = float(np.clip(
            self._freqs[0] + self._rng.normal(0.0, 0.005),
            OP1_FUNDAMENTAL_HZ - 0.5, OP1_FUNDAMENTAL_HZ + 0.5))
        # Each partial tracks INDEPENDENTLY around ITS OWN measured
        # frequency (research §0 flag (a)): never f0*k.
        for j in range(1, len(self._freqs)):
            self._freqs[j] = float(np.clip(
                self._freqs[j] + self._rng.normal(0.0, 0.005),
                OP1_FREQS_HZ[j] - 0.5, OP1_FREQS_HZ[j] + 0.5))
        # Amplitude walk bounded +/-20% of the initial value, plus a
        # slow fade (0.05% per step).
        for j in range(len(self._amps)):
            walked = self._amps[j] * math.exp(
                self._rng.normal(0.0, 0.01))
            lo = 0.8 * self._initial_amps[j]
            hi = 1.2 * self._initial_amps[j]
            self._amps[j] = float(np.clip(walked, lo, hi)) * 0.9995
        # Phase walk sigma 2 deg/step per partial.
        for j in range(len(self._phases)):
            self._phases[j] += math.radians(
                self._rng.normal(0.0, 2.0))

    def read(self, duration_s: float = 1.0,
             sample_rate_hz: int = 48000) -> Measurement:
        """Return one segment; the drift advances one step per read
        (except the first read, which is exactly Operation 1)."""
        sr = int(sample_rate_hz)
        dur = float(duration_s)
        if self._step_index > 0:
            self._advance_drift()
        n = int(round(sr * dur))
        t_abs = self._t_s + np.arange(n, dtype=np.float64) / sr
        x = np.zeros(n, dtype=np.float64)
        for f, a, ph in zip(self._freqs, self._amps, self._phases):
            x += a * np.sin(2.0 * np.pi * f * t_abs + ph)
        x += self._rng.normal(0.0, NOISE_FLOOR_LINEAR, n)
        # Local phases (phase at the segment start) for the ledger
        # and the controller's local-base synthesis.
        components = []
        for j, (f, db, k) in enumerate(
                zip(OP1_FREQS_HZ, OP1_DB, OP1_KS)):
            local_phase = (self._phases[j]
                           + 2.0 * math.pi * self._freqs[j] * self._t_s)
            local_phase = (local_phase + math.pi) % (2.0 * math.pi) - math.pi
            comp = _op1_component(self._freqs[j], db, k,
                                  phase_rad=local_phase)
            # The amplitude is the CURRENT (drifted) amplitude, not
            # the Op 1 book value: report what is actually present.
            comp["amplitude_linear"] = float(self._amps[j])
            comp["measured_amplitude_linear"] = float(self._amps[j])
            comp["measured_db"] = float(
                20.0 * math.log10(self._amps[j])) if self._amps[j] > 0 \
                else float("-inf")
            components.append(comp)
        meas = Measurement(samples=x, sample_rate_hz=sr,
                           duration_s=dur, t0_s=self._t_s,
                           components=components,
                           noise_floor_linear=NOISE_FLOOR_LINEAR,
                           step_index=self._step_index)
        self._t_s += dur
        self._step_index += 1
        return meas


class RealListenerSensor:
    """A real (physical) listener: honestly UNCONNECTED.

    ``connect()`` and ``read()`` raise NotConnectedError on EVERY
    call and never fake data, mirroring the broadcast stubs in
    ``gungnir``. Unblocker: an error microphone + ADC at the target
    point, on the same clock as the DAC, with a real-time processing
    path (see the module docstring's live-deployment needs). Until
    that hardware exists and is wired in, the offline loop measures
    only the SimulatedSensor.
    """

    def connect(self) -> None:
        raise NotConnectedError(
            "no listener connected: real-listener sensor -- needs an "
            "error microphone + ADC at the target point on the same "
            "clock as the DAC, with a real-time processing path; none "
            "connected. Use SimulatedSensor for the offline loop.")

    def read(self, duration_s: float = 1.0,
             sample_rate_hz: int = 48000) -> Measurement:
        raise NotConnectedError(
            "no listener connected: real-listener sensor -- needs an "
            "error microphone + ADC at the target point on the same "
            "clock as the DAC, with a real-time processing path; none "
            "connected. Use SimulatedSensor for the offline loop.")

# --- Configuration ----------------------------------------------------------

@dataclass
class FeedbackConfig:
    """Loop configuration. Defaults follow the research report:
    mu 0.2 (0 < mu < 2 normalised bound; start 0.1-0.3), leak beta
    0.001 (0.001-0.01), delta 1e-6 x typical ||x'||^2. The leak
    bounds the weights when the error is noise-dominated, at a small
    steady-state cost: measured in testing, beta=0.005 biases the
    null by 3.7 deg at 58.3 Hz (phase bias proportional to mu*beta),
    beta=0.001 by ~0.7 deg, beta=0 by 0.0 deg -- the default sits
    at the low end of the prescribed range, "small enough not to
    bias the null measurably". S-hat is the offline identity
    (gain 1, phase 0): in a file the counter adds exactly. A
    physical loop MUST identify S-hat per harmonic first.
    """
    sample_rate_hz: int = 48000
    segment_duration_s: float = 1.0
    max_steps: int = 20
    mu: float = 0.2
    leak_beta: float = 0.001
    delta: float = 1e-6
    target_depth_db: float = 10.0
    sustain_steps: int = 3
    f0_authorized_hz: float = OP1_FUNDAMENTAL_HZ
    authorized_freqs_hz: tuple[float, ...] = OP1_FREQS_HZ
    authorized_amps_linear: tuple[float, ...] = field(
        default_factory=lambda: tuple(
            db_to_linear(db) for db in OP1_DB))
    noise_floor_linear: float = NOISE_FLOOR_LINEAR
    secondary_gain: float = 1.0
    secondary_phase_deg: float = 0.0
    phase_tol_deg: float = 10.0

    def __post_init__(self) -> None:
        if not 0.0 < self.mu < 2.0:
            raise ValueError(
                f"mu must satisfy 0 < mu < 2 (normalised NLMS bound), "
                f"got {self.mu}")
        if not 0.0 <= self.leak_beta < 1.0:
            raise ValueError(
                f"leak_beta must satisfy 0 <= beta < 1, got "
                f"{self.leak_beta}")
        if self.max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        if self.sustain_steps < 1:
            raise ValueError("sustain_steps must be >= 1")
        if self.segment_duration_s <= 0:
            raise ValueError("segment_duration_s must be > 0")
        if len(self.authorized_freqs_hz) != len(
                self.authorized_amps_linear):
            raise ValueError("authorized freqs/amps length mismatch")


# --- Never-amplify (layer 1) ------------------------------------------------

def enforce_never_amplify(
        counter_spec: dict[str, Any],
        measured_components: list[dict[str, Any]]) -> tuple[
            dict[str, Any], list[float]]:
    """Hard cap: every component amplitude <= its measured amplitude
    (1.0x, zero amplification) and total peak <= the envelope cap
    (the sum of the measured amplitudes).

    Returns (capped_spec, capped_freqs_hz). Raises GungnirRefusal if
    a component's measured amplitude cannot be established -- the cap
    cannot be checked, so nothing is executed. This is enforcement
    point 1 (controller) and point 2 (immediately before the gate);
    the gate + synthesis assert are layers 2 and 3.
    """
    measured: dict[float, float] = {}
    for c in measured_components:
        amp = c.get("measured_amplitude_linear")
        if amp is None:
            amp = c.get("amplitude_linear")
        if amp is None:
            # Measured components may arrive in dB form
            # (amplitude_db / measured_db), as Operation 1 records them.
            db = c.get("measured_db", c.get("amplitude_db"))
            if db is not None:
                amp = db_to_linear(float(db))
        if amp is not None:
            if not math.isfinite(float(amp)):
                raise GungnirRefusal(
                    "never-amplify cap cannot be established: measured "
                    f"amplitude for {c['freq_hz']} Hz is not finite; "
                    f"refusing to execute an uncapped counter")
            measured[float(c["freq_hz"])] = float(amp)
    spec = copy.deepcopy(counter_spec)
    capped: list[float] = []
    total = 0.0
    for comp in spec.get("components") or []:
        f = float(comp["freq_hz"])
        # Match by exact frequency; fall back to the nearest measured
        # frequency within 0.5 Hz (the mismatch gate's tolerance).
        meas = measured.get(f)
        if meas is None:
            near = [mf for mf in measured if abs(mf - f) <= 0.5]
            if not near:
                raise GungnirRefusal(
                    "never-amplify cap cannot be established: no "
                    f"measured amplitude for {f} Hz; refusing to "
                    f"execute an uncapped counter")
            meas = measured[min(near, key=lambda mf: abs(mf - f))]
        amp = float(comp["amplitude_linear"])
        if not math.isfinite(amp):
            # Non-finite amplitudes must NEVER slip past the cap:
            # NaN comparisons are False, so an unchecked NaN would
            # pass every <= test below. Refuse loudly instead.
            raise GungnirRefusal(
                "never-amplify cap violated: counter amplitude for "
                f"{f} Hz is not finite (adaptation diverged); "
                f"refusing to execute it")
        if amp > meas:
            comp["amplitude_linear"] = meas
            capped.append(f)
        total += float(comp["amplitude_linear"])
    envelope = sum(measured.values())
    if spec.get("envelope_cap") is None or float(
            spec["envelope_cap"]) > envelope:
        spec["envelope_cap"] = envelope
    if total > envelope + 1e-12:
        raise GungnirRefusal(
            "never-amplify cap violated: summed counter amplitude "
            f"{total} exceeds measured envelope {envelope}")
    return spec, capped


# --- Cancellation depth (in-file only) --------------------------------------

def measure_cancellation_depth(
        measured_samples: np.ndarray, residual_samples: np.ndarray,
        freqs: list[float], sample_rate_hz: int,
        t0_s: float = 0.0) -> dict[str, Any]:
    """Cancellation depth of the residual vs the measured signal,
    IN THE FILE ONLY (never acoustic cancellation).

    Broadband: 20*log10(RMS_measured / RMS_residual). Per-partial:
    joint least-squares fit at each frequency in both signals,
    20*log10(amp_measured / amp_residual), capped at 120 dB. A
    negative broadband depth means the counter made the file LOUDER
    than the uncontrolled signal -- the cut-output gate fires on it.
    """
    meas = np.asarray(measured_samples, dtype=np.float64)
    resid = np.asarray(residual_samples, dtype=np.float64)
    n = min(len(meas), len(resid))
    meas, resid = meas[:n], resid[:n]
    # A diverged counter can make the residual astronomically large
    # (or non-finite): squaring it would overflow. That IS the
    # cut-output case -- report the floor depth, do not crash.
    if (n == 0 or not np.isfinite(resid).all()
            or (len(resid) and float(np.max(np.abs(resid))) > 1e100)):
        return {"broadband_db": -DEPTH_CAP_DB,
                "per_partial_db": {str(float(f)): -DEPTH_CAP_DB
                                   for f in freqs},
                "measured_rms": round(
                    float(np.sqrt(np.mean(meas ** 2))) if n else 0.0, 8),
                "residual_rms": float("inf")}
    rms_meas = float(np.sqrt(np.mean(meas ** 2))) if n else 0.0
    rms_resid = float(np.sqrt(np.mean(resid ** 2))) if n else 0.0
    if rms_resid <= 0.0:
        broadband = DEPTH_CAP_DB
    elif rms_meas <= 0.0:
        broadband = 0.0
    else:
        broadband = 20.0 * math.log10(rms_meas / rms_resid)
    fitted_meas, _ = _fit_components(meas, int(sample_rate_hz),
                                     [float(f) for f in freqs], t0_s)
    fitted_resid, _ = _fit_components(resid, int(sample_rate_hz),
                                      [float(f) for f in freqs], t0_s)
    per_partial: dict[str, float] = {}
    for fm, fr in zip(fitted_meas, fitted_resid):
        a_meas = fm["amp"]
        a_resid = fr["amp"]
        if a_meas <= 0.0:
            depth = 0.0
        elif a_resid <= 0.0:
            depth = DEPTH_CAP_DB
        else:
            depth = 20.0 * math.log10(a_meas / a_resid)
        per_partial[str(fm["freq_hz"])] = round(
            min(depth, DEPTH_CAP_DB), 3)
    return {"broadband_db": round(min(broadband, DEPTH_CAP_DB), 3),
            "per_partial_db": per_partial,
            "measured_rms": round(rms_meas, 8),
            "residual_rms": round(rms_resid, 8)}


# --- Stop-on-mismatch --------------------------------------------------------

class MismatchStop(Exception):
    """Controlled stop: the measurement no longer matches the
    authorized target. Not an error -- the loop stops, writes one
    terminal ledger line, and returns. ``trigger`` names which of
    the four design triggers fired."""

    def __init__(self, trigger: str, detail: str):
        super().__init__(f"stop-on-mismatch ({trigger}): {detail}")
        self.trigger = trigger
        self.detail = detail


class DivergenceError(Exception):
    """The adaptation diverged: non-finite notch weights (the usual
    cause is a secondary-path phase error past 90 deg, research
    §5.2 -- past 90 deg no positive step size is stable). The loop
    cuts its output to zero and stops; it never executes a
    diverged counter."""


def check_mismatch(measurement: Measurement,
                   config: FeedbackConfig) -> None:
    """The four stop-on-mismatch triggers (design §4). Raises
    MismatchStop on the first trigger that fires; returns None when
    the measurement matches the authorized target.

    T1 f0 drift: |measured f0 - authorized f0| > 0.5 Hz.
    T2 weak partials: fewer than 4 of 5 partials above 3x the noise
    floor. T3 unexpected component: a reported component not within
    0.5 Hz of an authorized frequency, at >= 0.5x the strongest
    authorized partial. T4 fit residual: the 5-component model leaves
    a fit residual RMS > 0.1x the measured RMS (the waveform is not
    explained by the authorized stack).
    """
    comps = measurement.components
    if not comps:
        raise MismatchStop(
            "no_partials",
            "measurement reports no components; nothing matches the "
            "authorized stack")
    freqs = [float(c["freq_hz"]) for c in comps]
    amps = [float(c.get("measured_amplitude_linear")
                  if c.get("measured_amplitude_linear") is not None
                  else c["amplitude_linear"]) for c in comps]
    # T1: fundamental drift.
    f0 = freqs[0]
    if abs(f0 - config.f0_authorized_hz) > 0.5:
        raise MismatchStop(
            "f0_drift",
            f"measured f0 {f0} Hz is > 0.5 Hz from authorized "
            f"{config.f0_authorized_hz} Hz")
    # T2: at least 4 of 5 partials above 3x the noise floor.
    floor = measurement.noise_floor_linear
    above = sum(1 for a in amps if a > 3.0 * floor)
    if above < 4:
        raise MismatchStop(
            "weak_partials",
            f"only {above} of {len(amps)} partials above 3x the noise "
            f"floor ({3.0 * floor:.6f} linear)")
    # T3: unexpected component at >= 0.5x the strongest authorized
    # partial.
    strongest = max(config.authorized_amps_linear)
    for f, a in zip(freqs, amps):
        if all(abs(f - af) > 0.5
               for af in config.authorized_freqs_hz):
            if a >= 0.5 * strongest:
                raise MismatchStop(
                    "unexpected_component",
                    f"unexpected component at {f} Hz, amplitude {a:.6f} "
                    f">= 0.5x strongest authorized partial "
                    f"({0.5 * strongest:.6f})")
    # T4: the authorized stack must explain the waveform.
    _, resid_rms = _fit_components(
        measurement.samples, measurement.sample_rate_hz,
        [float(f) for f in config.authorized_freqs_hz], 0.0)
    if resid_rms > 0.1 * measurement.rms and measurement.rms > 0:
        raise MismatchStop(
            "fit_residual",
            f"fit residual RMS {resid_rms:.6f} > 0.1x measured RMS "
            f"({0.1 * measurement.rms:.6f}); the waveform is not the "
            f"authorized stack")


def residual_exceeds_uncontrolled(depth: dict[str, Any]) -> bool:
    """Cut-output gate predicate: True when the residual is louder
    than the uncontrolled signal (broadband depth < 0 dB). The loop
    must never make the field louder than no loop (research §5.3)."""
    return float(depth.get("broadband_db", 0.0)) < 0.0


# --- Counter synthesis + verification (layer 3) -----------------------------

def synthesize_counter_wav(counter_spec: dict[str, Any],
                           out_path: str) -> dict[str, Any]:
    """Synthesize the adapted counter to a local WAV file.

    48 kHz mono 16-bit PCM, counter = -sum(A*sin(2*pi*f*t + phase))
    per component on the segment-local time base, 50 ms raised-cosine
    fades. Asserts peak <= envelope cap before writing (layer 3).
    Unlike ``gungnir.synthesize_phase_inverted_counter`` this carries
    a per-component ``phase_rad`` (the adaptive notch's phase); with
    phase 0 it reduces to the same waveform.
    """
    sr = int(counter_spec.get("sample_rate_hz") or 48000)
    dur = float(counter_spec.get("duration_s") or 1.0)
    comps = counter_spec["components"]
    cap = float(counter_spec["envelope_cap"])
    n = int(round(sr * dur))
    t = np.arange(n, dtype=np.float64) / float(sr)
    x = np.zeros(n, dtype=np.float64)
    for c in comps:
        f = float(c["freq_hz"])
        a = float(c["amplitude_linear"])
        ph = float(c.get("phase_rad") or 0.0)
        x -= a * np.sin(2.0 * np.pi * f * t + ph)
    fade = int(round(0.05 * sr))
    fade = min(fade, n // 2)
    if fade > 0:
        ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(fade) / fade))
        x[:fade] *= ramp
        x[-fade:] *= ramp[::-1]
    peak = float(np.max(np.abs(x))) if n else 0.0
    if peak > cap + 1e-12:
        raise GungnirRefusal(
            f"synthesis refused: peak {peak} exceeds envelope cap {cap}")
    if peak >= 1.0:
        raise GungnirRefusal(
            f"synthesis refused: peak {peak} would clip full scale")
    rms = float(np.sqrt(np.mean(x ** 2))) if n else 0.0
    pcm = np.round(x * 32767.0).astype("<i2")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    with open(out_path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    return {"wav": out_path, "sha256": sha, "peak": peak, "rms": rms,
            "envelope_cap": cap, "sample_rate_hz": sr,
            "duration_s": dur}


def verify_counter_wav(counter_spec: dict[str, Any],
                       wav_path: str,
                       phase_tol_deg: float = 10.0) -> dict[str, Any]:
    """Verify a synthesized feedback counter WAV by reading it back.

    Joint least-squares sin/cos fit per component on the central
    segment (20%-80% of duration, clear of the fades): fitted
    amplitude vs spec amplitude (ratio 0.95-1.01) and fitted phase vs
    the expected counter phase (spec phase + 180 deg, the
    phase-inverted reconstruction) within ``phase_tol_deg``; peak vs
    envelope cap. Raises GungnirRefusal (carrying the report) on any
    failure. This verifies the FILE matches the SPEC; whether the
    spec is any good is the depth measurement's job, not this one's.
    """
    comps = counter_spec["components"]
    freqs = [float(c["freq_hz"]) for c in comps]
    expected = [float(c["amplitude_linear"]) for c in comps]
    phases = [float(c.get("phase_rad") or 0.0) for c in comps]
    cap = float(counter_spec["envelope_cap"])
    data, sr = load_wav(wav_path)
    with open(wav_path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    dur = len(data) / float(sr)
    start_s, end_s = dur * 0.2, dur * 0.8
    seg = data[int(start_s * sr):int(end_s * sr)]
    fitted, resid_rms = _fit_components(seg, sr, freqs, start_s)
    peak = float(np.max(np.abs(data))) if len(data) else 0.0
    rms = float(np.sqrt(np.mean(data ** 2))) if len(data) else 0.0
    results = []
    ok = True
    for i, (f, exp_a, exp_ph) in enumerate(
            zip(freqs, expected, phases)):
        got = fitted[i]
        expected_phase = _wrap_pi(exp_ph + math.pi)
        dphase = _wrap_pi(got["phase_rad"] - expected_phase)
        dphase_deg = float(math.degrees(dphase))
        amp_ratio = got["amp"] / exp_a if exp_a else 0.0
        phase_ok = abs(dphase_deg) <= phase_tol_deg
        amp_ok = 0.95 <= amp_ratio <= 1.01
        if not (phase_ok and amp_ok):
            ok = False
        results.append({
            "freq_hz": f,
            "expected_amp": round(exp_a, 6),
            "measured_amp": round(got["amp"], 6),
            "amp_ratio_to_spec": round(float(amp_ratio), 4),
            "expected_phase_deg": round(float(math.degrees(
                expected_phase)), 2),
            "phase_diff_deg": round(dphase_deg, 2),
            "phase_inverted_pi": bool(phase_ok),
            "amp_within_cap": bool(amp_ok),
        })
    peak_ok = peak <= cap + 1e-12
    report = {
        "wav": wav_path,
        "sha256": sha,
        "sample_rate": sr,
        "duration_s": dur,
        "peak": round(peak, 6),
        "rms": round(rms, 6),
        "envelope_cap": round(cap, 6),
        "peak_within_cap": bool(peak_ok),
        "fit_residual_rms": round(resid_rms, 8),
        "method": ("file read back; joint least-squares fit of sin/cos "
                   "at exact component frequencies on central segment; "
                   "phase compared against spec phase + 180 deg on the "
                   "same absolute time base"),
        "components": results,
        "all_checks_pass": bool(ok and peak_ok),
    }
    if not report["all_checks_pass"]:
        raise GungnirRefusal(
            "counter WAV verification FAILED: " + ", ".join(
                f"{r['freq_hz']} Hz phase diff {r['phase_diff_deg']} "
                f"deg / amp ratio {r['amp_ratio_to_spec']}"
                for r in results
                if not (r["phase_inverted_pi"] and r["amp_within_cap"]))
            + ("" if peak_ok else f"; peak {peak} exceeds cap {cap}"),
            report=report)
    return report

# --- Controller (leaky FxNLMS adaptive notch) -------------------------------

@dataclass
class AdaptResult:
    """One adaptation pass: the adapted counter-spec, the notch
    weights it came from, and the diagnostics."""
    spec: dict[str, Any]
    weights: list[list[float]]
    phase_error_deg: dict[str, float]
    refined_freqs_hz: dict[str, float]
    tracker_error_hz: dict[str, float]
    adapt_ms: float
    residual_samples: np.ndarray
    counter_samples: np.ndarray


@dataclass
class StepResult:
    """One loop step (or a cut-output stop)."""
    step_index: int
    outcome: str  # "step_ok" | "cut_output"
    spec: Optional[dict[str, Any]] = None
    depth: Optional[dict[str, Any]] = None
    phase_error_deg: Optional[dict[str, float]] = None
    wav_path: Optional[str] = None
    sha256: Optional[str] = None
    latency_ms: Optional[dict[str, Any]] = None
    gate_checks: Optional[dict[str, bool]] = None
    ledger_entry: Optional[dict[str, Any]] = None
    reason: str = ""


@dataclass
class LoopResult:
    """The loop's terminal result."""
    outcome: str
    steps_completed: int
    step_results: list[StepResult]
    terminal_entry: dict[str, Any]
    reason: str


class FeedbackController:
    """Leaky FxNLMS narrowband multi-harmonic adaptive-notch
    controller (research §1.3.1): one two-weight notch per harmonic,
    10 weights total, synthesised reference at the per-partial
    tracked frequencies, S-hat identity in the offline loop.

    ``run`` / ``step`` / ``stop`` are the loop interface. ``adapt``
    is the pure adaptation pass (tracker + sample loop + layer-1
    cap), exposed for unit tests.
    """

    def __init__(self, config: Optional[FeedbackConfig] = None):
        self.config = config or FeedbackConfig()
        self._weights: list[list[float]] = [
            [0.0, 0.0] for _ in self.config.authorized_freqs_hz]
        self._stopped = False
        self._step_index = 0
        self._shat: list[complex] = [
            self.config.secondary_gain * complex(
                math.cos(math.radians(self.config.secondary_phase_deg)),
                math.sin(math.radians(self.config.secondary_phase_deg)))
            for _ in self.config.authorized_freqs_hz]

    def stop(self) -> None:
        """Ask the loop to stop after the current step."""
        self._stopped = True

    # -- PLL-derived synthesised reference: per-partial frequency
    #    tracker. Estimates each line's frequency from the SAMPLES
    #    (phase advance between the two halves of the segment), never
    #    from a microphone reference and never as f0*k. ---

    def _estimate_freq_error(self, samples: np.ndarray,
                             sample_rate_hz: int,
                             freq_hz: float) -> float:
        """Frequency error (Hz) of the tone near ``freq_hz``.

        Splits the segment in halves, fits the tone's phase in each
        half on the absolute time base, and converts the phase
        advance between half-centres into a frequency error. Returns
        0.0 when the segment is too short to split.
        """
        n = len(samples)
        half = n // 2
        if half < 16:
            return 0.0
        sr = int(sample_rate_hz)
        # Half centres are half/2 and half + half/2 samples in, so
        # the time between them is half/sr.
        dt_centres = half / sr
        first, _ = _fit_components(samples[:half], sr, [freq_hz], 0.0)
        second, _ = _fit_components(
            samples[half:2 * half], sr, [freq_hz], half / sr)
        dphase = _wrap_pi(second[0]["phase_rad"]
                          - first[0]["phase_rad"])
        return dphase / (2.0 * math.pi * dt_centres)

    def _refine_frequencies(
            self, measurement: Measurement
            ) -> tuple[dict[str, float], dict[str, float]]:
        """Per-partial tracked frequencies from the samples.

        Returns (refined, error) keyed by str(freq). The refined
        value is the reported frequency corrected by the tracker's
        estimate, clipped to +/-0.1 Hz: a larger disagreement is a
        tracking failure, reported, not chased.
        """
        refined: dict[str, float] = {}
        error: dict[str, float] = {}
        for comp in measurement.components:
            f = float(comp["freq_hz"])
            try:
                d_f = self._estimate_freq_error(
                    measurement.samples, measurement.sample_rate_hz, f)
            except Exception:
                d_f = 0.0
            d_f = float(np.clip(d_f, -0.1, 0.1))
            refined[str(f)] = f + d_f
            error[str(f)] = d_f
        return refined, error

    # -- Leaky FxNLMS sample loop (research §1.3.1) ---------------------

    def _adapt_samples(self, d: np.ndarray, sample_rate_hz: int,
                       freqs: list[float], t0_s: float,
                       components: list[dict[str, Any]]
                       ) -> tuple[np.ndarray, np.ndarray, list[list[float]]]:
        """Run the leaky FxNLMS update over the segment, with a
        PER-HARMONIC error signal (research §5.3 / [S3]).

        A shared error signal updating all notches makes the weights
        fight: each notch's update is driven by the other harmonics'
        residuals at the difference frequencies, and the weights
        wander +/-15% instead of converging (demonstrated in testing
        -- per-partial in-file depth capped at ~12-20 dB). The fix
        prescribed by [S3] is to bandpass-split the error per
        harmonic before updating each notch. In this offline loop the
        measurement's fitted components ARE that bandpass bank: the
        error for notch k is e_k(n) = d_k(n) - y_k(n), where d_k is
        the measured component at f_k (amplitude + phase from the
        measurement) and y_k is notch k's output. A live loop needs
        real bandpass filters (or a lock-in) per harmonic to do the
        same split from the raw error microphone signal; the offline
        loop inherits the measurement's fit accuracy here, and the
        raw-sample residual (which still carries the noise and the
        fit residual) is what the depth measurement verifies against.

        Reference x_k is synthesised at the tracked frequencies on
        the ABSOLUTE time base (rotors initialised from t0_s, so the
        reference is continuous across segments and the carried-over
        weights stay valid). Returns (y, e, w_avg): controller
        output, raw residual e = d - y (from the RAW samples, noise
        included), and the notch weights AVERAGED over the last
        quarter of the segment (the loop's converged estimate; a
        static counter synthesised from a single noisy snapshot
        inherits NLMS misadjustment jitter as phase error). The
        emitted counter is -y for the in-loop residual; the executed
        spec is derived from w_avg.
        """
        n = len(d)
        sr = int(sample_rate_hz)
        k = len(freqs)
        two_pi = 2.0 * math.pi
        rotors = [complex(math.cos(two_pi * f * t0_s),
                          math.sin(two_pi * f * t0_s)) for f in freqs]
        steps = [complex(math.cos(two_pi * f / sr),
                         math.sin(two_pi * f / sr)) for f in freqs]
        # Per-harmonic measured tone on the absolute base:
        # d_k = A*sin(2*pi*f*t_abs + psi_abs) with psi_abs =
        # psi_local - 2*pi*f*t0_s. Written as (t0*cos + t1*sin)
        # with t0 = A*sin(psi_abs), t1 = A*cos(psi_abs).
        targets: list[tuple[float, float]] = []
        for j, comp in enumerate(components):
            amp = float(comp["amplitude_linear"])
            psi_local = float(comp.get("phase_rad") or 0.0)
            psi_abs = psi_local - two_pi * freqs[j] * t0_s
            targets.append((amp * math.sin(psi_abs),
                            amp * math.cos(psi_abs)))
        while len(targets) < k:
            targets.append((0.0, 0.0))
        ws = [list(w) for w in self._weights]
        shats = self._shat
        mu = self.config.mu
        leak = 1.0 - mu * self.config.leak_beta
        delta = self.config.delta
        denoms = [abs(s) ** 2 + delta for s in shats]
        y = np.empty(n, dtype=np.float64)
        e = np.empty(n, dtype=np.float64)
        avg_start = (3 * n) // 4
        w_acc = [[0.0, 0.0] for _ in range(k)]
        w_count = 0
        for i in range(n):
            di = float(d[i])
            yi = 0.0
            xs = list(rotors)  # reference phasors this sample
            for j in range(k):
                r = xs[j]
                yi += ws[j][0] * r.real + ws[j][1] * r.imag
            y[i] = yi
            e[i] = di - yi
            for j in range(k):
                r = xs[j]
                t0j, t1j = targets[j]
                d_k = t0j * r.real + t1j * r.imag
                y_k = ws[j][0] * r.real + ws[j][1] * r.imag
                e_k = d_k - y_k
                xp = r * shats[j]
                den = denoms[j]
                wj = ws[j]
                mu_e = mu * e_k
                wj[0] = leak * wj[0] + mu_e * xp.real / den
                wj[1] = leak * wj[1] + mu_e * xp.imag / den
                rotors[j] = r * steps[j]
            if i >= avg_start:
                for j in range(k):
                    w_acc[j][0] += ws[j][0]
                    w_acc[j][1] += ws[j][1]
                w_count += 1
        if w_count:
            w_avg = [[w_acc[j][0] / w_count, w_acc[j][1] / w_count]
                     for j in range(k)]
        else:
            w_avg = [list(w) for w in ws]
        for j, w in enumerate(w_avg):
            if not (math.isfinite(w[0]) and math.isfinite(w[1])):
                # Past 90 deg of secondary-path phase error no
                # positive step size is stable (research §5.2): the
                # weights run away. Cut, do not execute.
                raise DivergenceError(
                    f"adaptation diverged: non-finite notch weights "
                    f"at {freqs[j]} Hz (secondary-path phase error "
                    f"past 90 deg?); loop output cut to zero")
        self._weights = [list(w) for w in w_avg]
        return y, e, w_avg

    def adapt(self, measurement: Measurement) -> AdaptResult:
        """One adaptation pass: track, adapt, cap (layer 1).

        Returns the adapted counter-spec (frequencies copied exactly
        from the measurement, so the gate's no-new-frequencies check
        is exact) with per-component phase_rad, plus diagnostics.
        Amplitudes are capped at the measured amplitudes and the
        weights rescaled to match, so controller state can never
        carry an amplifying counter into the next step.
        """
        t_start = time.perf_counter()
        cfg = self.config
        freqs = [float(c["freq_hz"]) for c in measurement.components]
        if not freqs:
            freqs = list(cfg.authorized_freqs_hz)
        if len(freqs) != len(self._weights):
            # A measurement with a different partial count than the
            # config: fresh notches (run() mismatch-checks first, so
            # this only fires for direct adapt() calls).
            self._weights = [[0.0, 0.0] for _ in freqs]
            self._shat = [self._shat[0] if self._shat else 1.0 + 0.0j
                          for _ in freqs]
        refined, tracker_error = self._refine_frequencies(measurement)
        y, e, _w_avg = self._adapt_samples(
            measurement.samples, measurement.sample_rate_hz,
            freqs, measurement.t0_s, measurement.components)
        adapt_ms = (time.perf_counter() - t_start) * 1000.0
        # Weights -> (amplitude, phase) per partial. y_k =
        # w0*cos + w1*sin = R*sin(theta + phi) with R = hypot(w),
        # phi = atan2(w0, w1) on the ABSOLUTE base; convert to the
        # segment-local base for the spec/synthesis.
        spec_components: list[dict[str, Any]] = []
        phase_error: dict[str, float] = {}
        for j, comp in enumerate(measurement.components):
            f = float(comp["freq_hz"])
            w0, w1 = self._weights[j]
            amp = float(math.hypot(w0, w1))
            phi_abs = math.atan2(w0, w1)
            phi_local = _wrap_pi(phi_abs
                                 + 2.0 * math.pi * f * measurement.t0_s)
            spec_comp = dict(comp)
            spec_comp["amplitude_linear"] = amp
            spec_comp["phase_rad"] = float(phi_local)
            spec_components.append(spec_comp)
            psi_local = float(comp.get("phase_rad") or 0.0)
            phase_error[str(f)] = round(
                float(math.degrees(_wrap_pi(phi_local - psi_local))), 3)
        spec: dict[str, Any] = {
            "fundamental_hz": freqs[0],
            "phase": ("180 degrees (pi rad) inverted relative to the "
                      "in-phase reconstruction of the measured stack, "
                      "per partial (adaptive-notch phase per partial)"),
            "cap_rule": ("each component amplitude = measured linear "
                         "amplitude (1.0x); total peak <= sum of "
                         "amplitudes"),
            "components": spec_components,
            "envelope_cap": sum(
                float(c.get("measured_amplitude_linear")
                      if c.get("measured_amplitude_linear") is not None
                      else c["amplitude_linear"])
                for c in measurement.components),
            "duration_s": measurement.duration_s,
            "sample_rate_hz": measurement.sample_rate_hz,
        }
        # Layer 1 (controller): cap + rescale weights to match.
        capped_spec, capped_freqs = enforce_never_amplify(
            spec, measurement.components)
        if capped_freqs:
            for comp in capped_spec["components"]:
                f = float(comp["freq_hz"])
                if f in capped_freqs:
                    j = freqs.index(f)
                    w0, w1 = self._weights[j]
                    r = math.hypot(w0, w1)
                    if r > 0:
                        scale = float(
                            comp["amplitude_linear"]) / r
                        self._weights[j] = [w0 * scale, w1 * scale]
        return AdaptResult(
            spec=capped_spec, weights=[list(w) for w in self._weights],
            phase_error_deg=phase_error,
            refined_freqs_hz=refined, tracker_error_hz=tracker_error,
            adapt_ms=adapt_ms, residual_samples=e,
            counter_samples=-y)

    # -- Ledger -----------------------------------------------------------

    def _log_feedback_refusal(self, target: Any, reason: str) -> None:
        """One refusal line for a calculation / synthesis /
        verification refusal raised OUTSIDE the gate (the gate logs
        its own line; callers must not double-log those)."""
        log_operation({
            "operation": FEEDBACK_OPERATION,
            "operation_time_utc": utc_now_iso(),
            "mode": FEEDBACK_MODE,
            "target": target,
            "outcome": "refused_operation",
            "refusal_reason": reason,
            "transmission": TRANSMISSION_NONE,
            "what_this_is": IN_FILE_ONLY_LABEL,
            "what_this_is_not": WHAT_THIS_IS_NOT,
            "assumed_fundamental_caveat": ASSUMED_FUNDAMENTAL_CAVEAT,
        })

    def _step_entry(self, step_index: int, target: Any,
                    measurement: Measurement, spec: dict[str, Any],
                    depth: dict[str, Any],
                    phase_error_deg: dict[str, float],
                    latency_ms: dict[str, Any],
                    gate_checks: dict[str, bool],
                    synth: dict[str, Any],
                    verification: dict[str, Any],
                    authorization: dict[str, Any],
                    assessment: Optional[dict[str, Any]]) -> dict[str, Any]:
        """Exactly one ledger line per step (the discipline)."""
        _, fit_resid_rms = _fit_components(
            measurement.samples, measurement.sample_rate_hz,
            [float(c["freq_hz"]) for c in measurement.components], 0.0)
        entry = {
            "operation": FEEDBACK_OPERATION,
            "operation_time_utc": utc_now_iso(),
            "mode": FEEDBACK_MODE,
            "step_index": step_index,
            "target": target,
            "measured": {
                "frequencies_hz": [c["freq_hz"] for c in
                                   measurement.components],
                "amplitudes_linear": [
                    round(float(c["amplitude_linear"]), 6) for c in
                    measurement.components],
                "phases_rad": [round(float(c.get("phase_rad") or 0.0), 4)
                               for c in measurement.components],
                "noise_floor_linear": measurement.noise_floor_linear,
                "fit_residual_rms": round(float(fit_resid_rms), 8),
                "measured_rms": round(measurement.rms, 8),
                "components": [
                    {"freq_hz": c["freq_hz"],
                     "amplitude_linear": round(
                         float(c["amplitude_linear"]), 6),
                     **({"k": c["k"]} if c.get("k") is not None else {}),
                     **({"measured_db": round(float(c["measured_db"]), 2)}
                        if c.get("measured_db") is not None else {}),
                     **({"note": "fundamental; amplitude ASSUMED = "
                                "strongest measured partial"}
                        if c.get("assumed") else {})}
                    for c in measurement.components],
            },
            "counter_spec_as_executed": {
                "fundamental_hz": spec["fundamental_hz"],
                "phase": spec["phase"],
                "cap_rule": spec["cap_rule"],
                "duration_s": spec["duration_s"],
                "sample_rate_hz": spec["sample_rate_hz"],
                "envelope_cap": round(float(spec["envelope_cap"]), 6),
                "components": [
                    {"freq_hz": c["freq_hz"],
                     "amplitude_linear": round(
                         float(c["amplitude_linear"]), 6),
                     "phase_rad": round(float(c.get("phase_rad") or 0.0),
                                        4),
                     **({"k": c["k"]} if c.get("k") is not None else {}),
                     **({"measured_db": round(float(c["measured_db"]), 2)}
                        if c.get("measured_db") is not None else {}),
                     **({"note": "fundamental; amplitude ASSUMED = "
                                "strongest measured partial"}
                        if c.get("assumed") else {})}
                    for c in spec["components"]],
            },
            "cancellation_depth_db": depth,
            "phase_error_deg": dict(
                phase_error_deg,
                max_deg=round(max(
                    (abs(v) for v in phase_error_deg.values()),
                    default=0.0), 3)),
            "latency_ms": latency_ms,
            "ethics_gate_symbolic_ethics_protocol": dict(gate_checks),
            "authorization": {
                "authorized_by": authorization.get("authorized_by"),
                "operation_spec": authorization.get("operation_spec"),
                "scope": authorization.get("scope"),
            },
            "output": {
                "sha256": synth["sha256"],
                "wav": os.path.basename(synth["wav"]),
                "wav_path": synth["wav"],
                "verification": verification,
            },
            "outcome": "step_ok",
            "transmission": TRANSMISSION_NONE,
            "what_this_is": IN_FILE_ONLY_LABEL,
            "what_this_is_not": WHAT_THIS_IS_NOT,
            "assumed_fundamental_caveat": ASSUMED_FUNDAMENTAL_CAVEAT,
        }
        if assessment is not None:
            entry["bb1_caveat"] = assessment.get("bb1_caveat")
        return entry

    def _terminal_entry(self, target: Any, outcome: str, reason: str,
                        steps_completed: int,
                        depth: Optional[dict[str, Any]],
                        step_index: Optional[int] = None) -> dict[str, Any]:
        """The one terminal ledger line that closes every run."""
        return {
            "operation": FEEDBACK_OPERATION,
            "operation_time_utc": utc_now_iso(),
            "mode": FEEDBACK_MODE,
            "step_index": step_index,
            "target": target,
            "outcome": outcome,
            "reason": reason,
            "steps_completed": steps_completed,
            "final_cancellation_depth_db": depth,
            "transmission": TRANSMISSION_NONE,
            "what_this_is": IN_FILE_ONLY_LABEL,
            "what_this_is_not": WHAT_THIS_IS_NOT,
            "assumed_fundamental_caveat": ASSUMED_FUNDAMENTAL_CAVEAT,
        }

    def _latency_ms(self, sense_ms: float, adapt_ms: float,
                    synthesize_ms: float, verify_ms: float
                    ) -> dict[str, Any]:
        """Per-step timing breakdown (wall-clock of the OFFLINE
        file loop -- seconds-scale iteration, NOT acoustic latency)
        next to the physical budgets, which apply only if a
        transducer + error mic are ever built."""
        total = sense_ms + adapt_ms + synthesize_ms + verify_ms
        return {
            "sense_ms": round(sense_ms, 3),
            "adapt_ms": round(adapt_ms, 3),
            "synthesize_ms": round(synthesize_ms, 3),
            "verify_ms": round(verify_ms, 3),
            "total_step_ms": round(total, 3),
            "physical_budget_10db_fundamental_ms":
                LATENCY_BUDGET_10DB_FUNDAMENTAL_MS,
            "physical_budget_20db_fundamental_ms":
                LATENCY_BUDGET_20DB_FUNDAMENTAL_MS,
            "physical_budget_10db_stack_ms":
                LATENCY_BUDGET_10DB_STACK_MS,
            "physical_budget_20db_stack_ms":
                LATENCY_BUDGET_20DB_STACK_MS,
            "zero_cancellation_boundary_ms":
                ZERO_CANCELLATION_BOUNDARY_MS,
            "note": ("Offline file-loop wall-clock timings (measure, "
                     "adapt, synthesise, verify a local WAV). They are "
                     "NOT acoustic latencies and say nothing about "
                     "acoustic cancellation. The physical budgets "
                     "beside them apply only if a transducer + error "
                     "microphone are ever built; 2.9 ms is the "
                     "zero-cancellation boundary, not a tolerance."),
        }

    # -- One full step ----------------------------------------------------

    def step(self, measurement: Measurement,
             authorization: dict[str, Any], target: Any,
             out_dir: str, step_index: int = 0,
             sense_ms: float = 0.0,
             assessment: Optional[dict[str, Any]] = None
             ) -> StepResult:
        """Adapt -> cap -> validate -> gate -> synthesise -> verify
        -> depth -> (cut check) -> exactly one ledger line.

        Raises GungnirRefusal on a gate / calculation / synthesis /
        verification refusal (exactly one refusal ledger line is
        written first: the gate logs its own, the others are logged
        here). Returns a StepResult with outcome "cut_output" (no
        step line, no counter file) when the residual exceeds the
        uncontrolled level.
        """
        cfg = self.config
        auth = authorization
        try:
            adapted = self.adapt(measurement)
        except DivergenceError as exc:
            # Diverged weights have no meaningful residual: cut the
            # output to zero, no counter file, no step line; the
            # terminal line records it.
            return StepResult(
                step_index=step_index, outcome="cut_output",
                reason=str(exc))
        spec = adapted.spec
        # Layer 2, enforcement point 2 (defense in depth): cap again
        # immediately before the gate.
        spec, _ = enforce_never_amplify(spec, measurement.components)
        # Layer 2, calculation validation (dampen-only + envelope).
        try:
            calculate_phase_inverted_counter(
                spec["components"], envelope_cap=spec["envelope_cap"])
        except GungnirRefusal as exc:
            self._log_feedback_refusal(target, str(exc))
            raise
        # R8: the adapted spec goes back into the authorization
        # BEFORE re-gating -- the gate never trusts a spec the
        # authorization does not itself carry.
        auth["counter_spec"] = copy.deepcopy(spec)
        measured_freqs = [c["freq_hz"] for c in measurement.components]
        # Gate re-run EVERY step, with the loop's own scope. A
        # local-synthesis or broadcast dry-run authorization refuses
        # here; the gate logs its own refusal line.
        checks = ethics_gate_phase_inverted(
            spec, auth, target=target,
            dissonance_evidence=auth.get("dissonance_evidence"),
            measured_freqs=measured_freqs,
            operation=FEEDBACK_OPERATION,
            allowed_scopes=(FEEDBACK_LOOP_SCOPE,))
        # Cut-output gate (preliminary, in-memory counter, full
        # segment): if the residual already exceeds the uncontrolled
        # level, cut the output to zero -- no counter file, no step
        # line; the terminal line records it.
        prelim_depth = measure_cancellation_depth(
            measurement.samples, measurement.samples
            + adapted.counter_samples,
            [float(c["freq_hz"]) for c in measurement.components],
            measurement.sample_rate_hz, 0.0)
        if residual_exceeds_uncontrolled(prelim_depth):
            return StepResult(
                step_index=step_index, outcome="cut_output",
                spec=spec, depth=prelim_depth,
                phase_error_deg=adapted.phase_error_deg,
                gate_checks=checks,
                reason="residual exceeded the uncontrolled level "
                       "(broadband depth "
                       f"{prelim_depth['broadband_db']} dB); loop "
                       f"output cut to zero")
        # Layer 3: synthesise (peak assert) + read-back verify.
        os.makedirs(out_dir, exist_ok=True)
        wav_name = (f"feedback-step-{step_index:03d}-counter.wav")
        wav_path = os.path.join(out_dir, wav_name)
        t0 = time.perf_counter()
        try:
            synth = synthesize_counter_wav(spec, wav_path)
        except GungnirRefusal as exc:
            self._log_feedback_refusal(
                target, f"synthesis failed: {exc}")
            raise
        synthesize_ms = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        try:
            verification = verify_counter_wav(
                spec, wav_path, phase_tol_deg=cfg.phase_tol_deg)
        except GungnirRefusal as exc:
            self._log_feedback_refusal(
                target, f"verification failed: {exc}")
            raise
        verify_ms = (time.perf_counter() - t0) * 1000.0
        # In-file depth on the central segment (clear of the fades),
        # from the WAV as read back -- what is in the file is what
        # is measured.
        counter_data, _ = load_wav(wav_path)
        n = min(len(measurement.samples), len(counter_data))
        lo, hi = int(0.2 * n), int(0.8 * n)
        depth = measure_cancellation_depth(
            measurement.samples[lo:hi],
            measurement.samples[lo:hi] + counter_data[lo:hi],
            [float(c["freq_hz"]) for c in measurement.components],
            measurement.sample_rate_hz, lo / measurement.sample_rate_hz)
        latency = self._latency_ms(sense_ms, adapted.adapt_ms,
                                   synthesize_ms, verify_ms)
        entry = self._step_entry(
            step_index, target, measurement, spec, depth,
            adapted.phase_error_deg, latency, checks, synth,
            verification, auth, assessment)
        log_operation(entry)
        return StepResult(
            step_index=step_index, outcome="step_ok", spec=spec,
            depth=depth, phase_error_deg=adapted.phase_error_deg,
            wav_path=wav_path, sha256=synth["sha256"],
            latency_ms=latency, gate_checks=checks,
            ledger_entry=entry)

    # -- Full loop --------------------------------------------------------

    def run(self, sensor: Any, authorization: dict[str, Any],
            target: Any, out_dir: str,
            assessment: Optional[dict[str, Any]] = None
            ) -> LoopResult:
        """Measure -> mismatch-check -> step -> repeat until
        convergence (target depth sustained), max steps, a stop
        trigger, a cut, a refusal, or ``stop()``.

        Returns a LoopResult and writes exactly one ledger line per
        completed step plus one terminal line. Gate refusals raise
        GungnirRefusal (the gate logged its own line; the terminal
        line is still written first). Sensor failures raise after
        the terminal line is written. Mismatch and cut-output are
        controlled stops: returned, not raised.
        """
        cfg = self.config
        auth = authorization
        results: list[StepResult] = []
        sustained = 0
        last_depth: Optional[dict[str, Any]] = None
        try:
            for i in range(cfg.max_steps):
                if self._stopped:
                    entry = self._terminal_entry(
                        target, "stopped_by_operator",
                        "stop() called", len(results), last_depth,
                        step_index=i)
                    log_operation(entry)
                    return LoopResult(
                        outcome="stopped_by_operator",
                        steps_completed=len(results),
                        step_results=results, terminal_entry=entry,
                        reason="stop() called")
                t0 = time.perf_counter()
                measurement = sensor.read(cfg.segment_duration_s,
                                          cfg.sample_rate_hz)
                sense_ms = (time.perf_counter() - t0) * 1000.0
                try:
                    check_mismatch(measurement, cfg)
                except MismatchStop as stop:
                    entry = self._terminal_entry(
                        target, f"stopped_mismatch_{stop.trigger}",
                        str(stop), len(results), last_depth,
                        step_index=i)
                    log_operation(entry)
                    return LoopResult(
                        outcome=f"stopped_mismatch_{stop.trigger}",
                        steps_completed=len(results),
                        step_results=results, terminal_entry=entry,
                        reason=str(stop))
                try:
                    result = self.step(
                        measurement, auth, target, out_dir,
                        step_index=i, sense_ms=sense_ms,
                        assessment=assessment)
                except GungnirRefusal as exc:
                    # The gate logs its own refusal line; calculation
                    # / synthesis / verification refusals were logged
                    # by step(). Either way the terminal line closes
                    # the run, then the refusal propagates loudly.
                    outcome = ("stopped_gate_refusal"
                               if str(exc).startswith(
                                   "Gungnir ethics gate REFUSED")
                               else "stopped_refusal")
                    entry = self._terminal_entry(
                        target, outcome,
                        f"{outcome}: {exc}", len(results), last_depth,
                        step_index=i)
                    log_operation(entry)
                    raise
                if result.outcome == "cut_output":
                    entry = self._terminal_entry(
                        target, "stopped_cut_output",
                        result.reason or (
                            "residual exceeded the uncontrolled level; "
                            "loop output cut to zero, no counter file "
                            "written for this step"),
                        len(results), result.depth, step_index=i)
                    log_operation(entry)
                    return LoopResult(
                        outcome="stopped_cut_output",
                        steps_completed=len(results),
                        step_results=results, terminal_entry=entry,
                        reason=result.reason or (
                            "residual exceeded uncontrolled level; "
                            "output cut to zero"))
                results.append(result)
                last_depth = result.depth
                if (result.depth is not None
                        and float(result.depth["broadband_db"])
                        >= cfg.target_depth_db):
                    sustained += 1
                else:
                    sustained = 0
                if sustained >= cfg.sustain_steps:
                    entry = self._terminal_entry(
                        target, "converged",
                        f"broadband in-file depth >= "
                        f"{cfg.target_depth_db} dB sustained for "
                        f"{cfg.sustain_steps} steps",
                        len(results), last_depth, step_index=i)
                    log_operation(entry)
                    return LoopResult(
                        outcome="converged",
                        steps_completed=len(results),
                        step_results=results, terminal_entry=entry,
                        reason=f"broadband in-file depth >= "
                               f"{cfg.target_depth_db} dB sustained "
                               f"for {cfg.sustain_steps} steps")
        except (NotConnectedError, OSError) as exc:
            entry = self._terminal_entry(
                target, "stopped_sensor_error", str(exc),
                len(results), last_depth,
                step_index=len(results))
            log_operation(entry)
            raise
        entry = self._terminal_entry(
            target, "completed_max_steps",
            f"ran {cfg.max_steps} steps without sustaining "
            f"{cfg.target_depth_db} dB for {cfg.sustain_steps} steps",
            len(results), last_depth, step_index=len(results) - 1)
        log_operation(entry)
        return LoopResult(
            outcome="completed_max_steps",
            steps_completed=len(results),
            step_results=results, terminal_entry=entry,
            reason=f"ran {cfg.max_steps} steps without sustaining "
                   f"{cfg.target_depth_db} dB for "
                   f"{cfg.sustain_steps} steps")


def run_feedback_loop(candidate: dict[str, Any],
                      authorization: Optional[dict[str, Any]],
                      sensor: Any, out_dir: str,
                      config: Optional[FeedbackConfig] = None,
                      archive_path: Optional[str] = None
                      ) -> Optional[LoopResult]:
    """Run the closed feedback loop around the phase-inverted path.

    assess -> measure -> mismatch-check -> adapt -> cap -> gate ->
    synthesise -> verify -> depth -> ledger, local WAVs only.
    Returns the LoopResult, or None when there is no dissonance
    evidence at all (in which case nothing is written, like
    ``run_operation``). The authorization must carry the
    ``FEEDBACK_LOOP_SCOPE`` ("feedback loop local only") scope: a
    local-synthesis or broadcast dry-run authorization refuses at
    the gate on the first step. Never calls any broadcast stub.
    """
    assessment = gungnir.assess_candidate(
        candidate, archive_path=archive_path)
    if assessment is None:
        return None
    target = {
        "node_channel": assessment["node_channel"],
        "baseline_pass_id": candidate.get("baseline_pass_id"),
        "baseline_journal": candidate.get("baseline_journal"),
    }
    auth = dict(authorization) if isinstance(authorization, dict) else {}
    auth.setdefault("target", target)
    auth.setdefault("dissonance_evidence", assessment)
    controller = FeedbackController(config or FeedbackConfig())
    return controller.run(sensor, auth, target, out_dir,
                          assessment=assessment)
