"""Tier-1 pursuit loop: stay and watch a candidate instead of
taking one more snapshot.

The hole this closes (2026-12-02, operator's call): ``t1_harmonic_code``
fires on two consecutive captures with the same fundamental within
+/-2% and >= 3 harmonics each -- but two consecutive captures can
both catch one long bass note. A sustained low note in a jazz track
satisfies the rule exactly the way a structured signal would, and the
old confirmation (one extra capture minutes later) just samples the
same song again. The same gap applies to the null-spike rule: one
capture says a spike exists, it says nothing about how long it lasts
or what surrounds it.

The pursuit loop answers the two questions a single capture cannot:

* **Duration** -- how long does the shape actually last? Seconds
  says music; minutes across a track change says look closer.
* **Context** -- what else is active in the same window, and what
  follows after the shape ends?

It is observation only. It never changes a threshold, a tier rule,
or a verdict; its own verdicts (``music`` / ``persistent`` /
``unclassified``) are labels on the pursuit record, never tier
changes. It never transmits anything (every ledger line carries
``"transmission": "NONE"``), never triggers Gungnir, and never
imports any Gungnir execution path. It reads the tier checks
read-only through :func:`candidates_from_verdict`.

Two cadences, one ledger shape:

* **Audio** (harmonic code, null spike, near-misses): 30-second
  cadence, one short capture per step, bounded 30-minute window,
  quiet-period stop (signal absent for 4 consecutive steps ends
  the loop early). The 30-minute cap is a hard stop, never extended.
* **Pass-by-pass** (geometric regularity, and any other Tier-1 hit):
  a 30-minute window is meaningless for quakes or a solar flare, so
  these advance one step per survey pass (12 passes max), tracking
  whether the triggering statistic holds, strengthens, or dissolves
  as the window slides. Geometric loops persist across separate
  survey invocations through the state file; audio loops run to
  completion inside the invoking survey (a bass note is decided in
  minutes, and a 4-hour-old audio loop is stale by definition).

Up to 4 loops run at once, one per candidate, each with its own
ledger. A 5th candidate is queued, not dropped: a ``deferred``
ledger line is written and the candidate is promoted when a slot
frees (audio candidates whose window already expired are dropped
with a ``deferred_expired`` line instead of being pursued stale).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional, Sequence

from .channels import ChannelReading, utc_now_iso
from .tiers import TIER_RULES, TierVerdict

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

#: seconds between steps of an audio pursuit
CADENCE_S = 30.0
#: hard time cap for an audio pursuit (30 minutes, never extended)
WINDOW_S = 1800.0
#: consecutive signal-absent steps that end an audio loop early
QUIET_AFTER = 4
#: maximum loops running at once (one per candidate)
MAX_CONCURRENT = 4
#: maximum candidates waiting for a slot
QUEUE_MAX = 8
#: present steps (same f0 within +/-2%) that count as persistent
MIN_STEPS_PERSISTENT = 8
#: present steps at or below which a shape is "died within seconds"
MUSIC_MAX_STEPS = 2
#: f0 match tolerance, same as the tier persistence gate
F0_TOL = 0.02
#: harmonics required for a stack to be worth pursuing
MIN_HARMONICS = 3
#: maximum survey passes tracked by a pass-by-pass pursuit
GEO_WINDOW_PASSES = 12
#: consecutive passes with the statistic back below threshold that
#: end a pass-by-pass loop early (the pattern dissolved)
GEO_QUIET_AFTER = 2
#: FAP threshold for the geometric temporal flag (same as tiers.py)
GEO_FAP_THRESHOLD = 1e-3
#: passes a pass-by-pass statistic must stay above threshold to
#: count as persistent
MIN_PASSES_PERSISTENT = 4

TRANSMISSION_NONE = "NONE"

DEFAULT_LEDGER_PATH = os.path.join(os.path.dirname(__file__),
                                   "pursuit_ledger.jsonl")
DEFAULT_LEDGER_PATH = os.path.abspath(DEFAULT_LEDGER_PATH)
DEFAULT_STATE_PATH = os.path.join(os.path.dirname(__file__),
                                  "pursuit_state.json")
DEFAULT_STATE_PATH = os.path.abspath(DEFAULT_STATE_PATH)

# rule_id -> (kind, channel) for the rules a pursuit can follow.
# Kinds: "audio_harmonic", "audio_spike", "geometric", "context".
# "context" covers every other Tier-1 rule: the loop tracks the
# triggering statistic pass by pass instead of pretending a 30-second
# audio cadence applies to a solar flare or a Kp storm.
_TIER1_KINDS: dict[str, tuple[str, str]] = {
    "t1_harmonic_code": ("audio_harmonic", "harmonic_resonance"),
    "t1_null_spike": ("audio_spike", "radio_stream"),
    "t1_geometric_regular": ("geometric", "geometric_resonance"),
    "t1_quake_rate": ("context", "usgs_seismic"),
    "t1_geomag_storm_major": ("context", "noaa_geomag"),
    "t1_solar_x": ("context", "noaa_solar"),
    "t1_gamma_40hz": ("context", "audio_spectrum"),
    "t1_rng_chi2": ("context", "rng_entropy"),
}

#: the two manual Tier-1 rules can never fire from readings alone,
#: so they never produce a candidate (listed here so the reason is
#: recorded, not silently missing).
_MANUAL_TIER1 = {"t1_prediction_validated", "t1_timestamp_anomaly"}

#: verdict labels. "music" is only ever assigned to audio kinds:
#: a quake rhythm or a Kp storm cannot be music, so pass-by-pass
#: verdicts are "persistent" or "unclassified" only.
VERDICTS = ("music", "persistent", "unclassified")


# ---------------------------------------------------------------------------
# data shapes
# ---------------------------------------------------------------------------

@dataclass
class Candidate:
    """One thing worth staying to watch.

    Built read-only from a tier verdict + the survey's readings.
    ``tier_hit`` is False for near-misses: a harmonic stack with
    >= 3 harmonics that has NOT yet met the persistence condition.
    A near-miss is pursued to see whether it becomes persistent or
    dies -- it is not a tier hit and must never be reported as one.
    """
    candidate_id: str
    rule_id: str
    kind: str                      # audio_harmonic | audio_spike |
                                   # geometric | context
    channel: str
    trigger_ts: str
    signature: dict[str, Any] = field(default_factory=dict)
    tier_hit: bool = True
    stream_name: Optional[str] = None
    provenance_at_trigger: Optional[str] = None
    now_playing_at_trigger: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Candidate":
        return cls(**{k: d.get(k, getattr(cls, k, None))
                      for k in ("candidate_id", "rule_id", "kind",
                                "channel", "trigger_ts", "signature",
                                "tier_hit", "stream_name",
                                "provenance_at_trigger",
                                "now_playing_at_trigger")})


@dataclass
class StepObservation:
    """One step of one pursuit.

    ``present`` means the triggering shape was in this capture.
    ``error`` means the capture itself failed (network, no stream):
    that is NOT "signal absent" and does not count toward the
    quiet-period stop. ``context`` is the compact snapshot of the
    other channels at this step (see :func:`context_summary`).
    """
    ts: str
    present: bool
    f0_hz: Optional[float] = None
    n_harmonics: int = 0
    harmonics: list[dict[str, Any]] = field(default_factory=list)
    freqs_hz: list[float] = field(default_factory=list)
    now_playing: Optional[str] = None
    stream_name: Optional[str] = None
    provenance: Optional[str] = None
    period_h: Optional[float] = None
    fap: Optional[float] = None
    spatial_z: Optional[float] = None
    n_events: Optional[int] = None
    context_value: Optional[float] = None   # pass-by-pass statistic
    context: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    notes: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "StepObservation":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


# ---------------------------------------------------------------------------
# context snapshot
# ---------------------------------------------------------------------------

def context_summary(readings: Sequence[ChannelReading]) -> dict[str, Any]:
    """Compact snapshot of the other channels at one moment.

    Per channel: flagged or not, offline or not, and a short notes
    excerpt. Deliberately small -- the ledger records that the
    context was sampled, not a second copy of the whole survey.
    """
    out: dict[str, Any] = {}
    for r in readings:
        out[r.channel] = {
            "flag": bool(r.anomaly_flag),
            "offline": bool(r.offline),
            "notes": (r.notes or "")[:80],
        }
    return out


def _best_harmonic_capture(metrics: dict[str, Any]) -> dict[str, Any]:
    """Best of the two captures on a harmonic_resonance reading."""
    caps = [metrics.get("capture_1") or {}, metrics.get("capture_2") or {}]
    return max(caps, key=lambda c: c.get("n_harmonics", 0))


def _reading_by_channel(readings: Sequence[ChannelReading],
                        channel: str) -> Optional[ChannelReading]:
    return next((r for r in readings if r.channel == channel), None)


# ---------------------------------------------------------------------------
# candidates: read the tier verdict, never the tier logic
# ---------------------------------------------------------------------------

def _candidate_id(rule_id: str, channel: str, sig: str,
                  trigger_ts: str) -> str:
    return f"{rule_id}:{channel}:{sig}:{trigger_ts}"


def candidates_from_verdict(
        verdict: TierVerdict,
        readings: Sequence[ChannelReading]) -> list[Candidate]:
    """Candidates for one survey's verdict + readings.

    Every Tier-1 hit in the verdict becomes a candidate (manual
    rules cannot fire from readings and are skipped with a note in
    the returned list's... no: they are simply not candidates --
    there is nothing to pursue from a reading that does not exist).
    Plus harmonic near-misses: a stack with >= 3 harmonics whose
    persistence condition has not yet been met. The near-miss is
    pursued to see whether it becomes persistent or dies.

    This function READS the verdict; it never re-evaluates or
    alters any tier rule.
    """
    out: list[Candidate] = []
    ts = utc_now_iso()
    known_rules = {r.rule_id for r in TIER_RULES}
    for rule_id in verdict.tier1_hits:
        if rule_id in _MANUAL_TIER1 or rule_id not in known_rules:
            continue
        kind, channel = _TIER1_KINDS.get(rule_id, ("context", ""))
        reading = _reading_by_channel(readings, channel)
        sig: dict[str, Any] = {}
        if kind == "audio_harmonic" and reading is not None:
            best = _best_harmonic_capture(reading.metrics)
            sig = {"f0_hz": best.get("fundamental_hz"),
                   "n_harmonics": best.get("n_harmonics", 0)}
            out.append(Candidate(
                candidate_id=_candidate_id(
                    rule_id, channel,
                    f"f0={sig['f0_hz']}", ts),
                rule_id=rule_id, kind=kind, channel=channel,
                trigger_ts=ts, signature=sig, tier_hit=True,
                stream_name=reading.metrics.get("stream_name"),
                provenance_at_trigger=reading.metrics.get("provenance"),
                now_playing_at_trigger=reading.metrics.get("now_playing")))
        elif kind == "audio_spike" and reading is not None:
            # t1_null_spike can trip on either spectral-screen
            # channel; attribute to the one that actually carries
            # spikes in this survey's readings.
            spike_reading = next(
                (r for r in readings
                 if r.channel in ("audio_spectrum", "radio_stream")
                 and (r.metrics.get("spikes") or [])),
                reading)
            spikes = spike_reading.metrics.get("spikes") or []
            freqs = sorted({round(float(s["freq_hz"]))
                            for s in spikes})
            sig = {"freqs_hz": freqs}
            out.append(Candidate(
                candidate_id=_candidate_id(
                    rule_id, spike_reading.channel,
                    "freqs=" + "/".join(map(str, freqs)), ts),
                rule_id=rule_id, kind=kind,
                channel=spike_reading.channel,
                trigger_ts=ts, signature=sig, tier_hit=True,
                stream_name=spike_reading.metrics.get("stream_name"),
                provenance_at_trigger=spike_reading.metrics.get(
                    "provenance"),
                now_playing_at_trigger=spike_reading.metrics.get(
                    "now_playing")))
        elif kind in ("geometric", "context"):
            if kind == "geometric" and reading is not None:
                temp = reading.metrics.get("temporal") or {}
                spat = reading.metrics.get("spatial") or {}
                sig = {"period_h": temp.get("best_period_h"),
                       "fap": temp.get("fap"),
                       "spatial_z": spat.get("z")}
            out.append(Candidate(
                candidate_id=_candidate_id(
                    rule_id, channel or "survey",
                    f"sig={json.dumps(sig, sort_keys=True)}", ts),
                rule_id=rule_id, kind=kind, channel=channel,
                trigger_ts=ts, signature=sig, tier_hit=True))
    # near-miss: a stack worth watching that has NOT met persistence
    harm = _reading_by_channel(readings, "harmonic_resonance")
    if harm is not None and not harm.metrics.get("persistent"):
        best = _best_harmonic_capture(harm.metrics)
        if best.get("n_harmonics", 0) >= MIN_HARMONICS \
                and best.get("fundamental_hz"):
            f0 = best["fundamental_hz"]
            # not already covered by a t1_harmonic_code candidate
            if not any(c.kind == "audio_harmonic"
                       and abs((c.signature.get("f0_hz") or -1) - f0)
                       / f0 <= F0_TOL for c in out):
                out.append(Candidate(
                    candidate_id=_candidate_id(
                        "near_miss_harmonic", "harmonic_resonance",
                        f"f0={f0}", ts),
                    rule_id="near_miss_harmonic",
                    kind="audio_harmonic",
                    channel="harmonic_resonance",
                    trigger_ts=ts,
                    signature={"f0_hz": f0,
                               "n_harmonics": best.get("n_harmonics", 0)},
                    tier_hit=False,
                    stream_name=harm.metrics.get("stream_name"),
                    provenance_at_trigger=harm.metrics.get("provenance"),
                    now_playing_at_trigger=harm.metrics.get(
                        "now_playing")))
    return out


# ---------------------------------------------------------------------------
# the loop (step-driven: no sleeps, no network in here)
# ---------------------------------------------------------------------------

@dataclass
class PursuitLoop:
    """One candidate, watched step by step.

    Step-driven on purpose: the loop holds no clock of its own
    beyond the injected ``clock`` (default :func:`time.time`) and
    never sleeps or touches the network. The manager drives it;
    tests drive it directly with fabricated observations.
    """
    candidate: Candidate
    clock: Callable[[], float] = time.time
    # None -> the injected clock's now at construction. It must
    # come from the same clock elapsed_s() reads: defaulting to
    # real time.time() while the clock is fake makes the window
    # math go negative and the cap never fire.
    started_at: Optional[float] = None
    steps: list[StepObservation] = field(default_factory=list)
    status: str = "active"          # active | done
    end_reason: Optional[str] = None  # quiet_stop | cap | window_passes

    def __post_init__(self) -> None:
        if self.started_at is None:
            self.started_at = self.clock()

    @property
    def kind(self) -> str:
        return self.candidate.kind

    @property
    def is_pass_driven(self) -> bool:
        return self.kind in ("geometric", "context")

    def max_steps(self) -> int:
        if self.is_pass_driven:
            return GEO_WINDOW_PASSES
        return int(WINDOW_S // CADENCE_S)

    def elapsed_s(self) -> float:
        return self.clock() - self.started_at

    def advance(self, obs: StepObservation) -> str:
        """Record one step; returns the loop status afterwards."""
        if self.status != "active":
            return self.status
        self.steps.append(obs)
        if self.is_pass_driven:
            self._check_pass_driven_end()
        else:
            self._check_audio_end()
        return self.status

    def _check_audio_end(self) -> None:
        # hard cap: elapsed time OR step count, never extended
        if self.elapsed_s() >= WINDOW_S or \
                len(self.steps) >= self.max_steps():
            self.status, self.end_reason = "done", "cap"
            return
        # quiet-period stop: signal absent for QUIET_AFTER
        # consecutive *clean* steps (a failed capture is not
        # "absent" -- it says nothing about the signal)
        quiet = 0
        for s in reversed(self.steps):
            if s.error is not None:
                break
            if s.present:
                break
            quiet += 1
        if quiet >= QUIET_AFTER:
            self.status, self.end_reason = "done", "quiet_stop"

    def _check_pass_driven_end(self) -> None:
        if len(self.steps) >= GEO_WINDOW_PASSES:
            self.status, self.end_reason = "done", "cap"
            return
        # dissolved: the triggering statistic back below threshold
        # for GEO_QUIET_AFTER consecutive passes
        quiet = 0
        for s in reversed(self.steps):
            if s.error is not None:
                break
            if self._pass_below_threshold(s):
                quiet += 1
            else:
                break
        if quiet >= GEO_QUIET_AFTER:
            self.status, self.end_reason = "done", "quiet_stop"

    def _pass_below_threshold(self, s: StepObservation) -> bool:
        if self.kind == "geometric":
            return s.fap is None or s.fap >= GEO_FAP_THRESHOLD
        return s.context_value is None or not _context_above(
            self.candidate.rule_id, s.context_value)

    def to_dict(self) -> dict[str, Any]:
        return {"candidate": self.candidate.as_dict(),
                "started_at": self.started_at,
                "steps": [s.as_dict() for s in self.steps],
                "status": self.status,
                "end_reason": self.end_reason}

    @classmethod
    def from_dict(cls, d: dict[str, Any],
                  clock: Callable[[], float] = time.time) -> "PursuitLoop":
        loop = cls(candidate=Candidate.from_dict(d["candidate"]),
                   clock=clock, started_at=d.get("started_at", 0.0))
        loop.steps = [StepObservation.from_dict(s)
                      for s in d.get("steps", [])]
        loop.status = d.get("status", "active")
        loop.end_reason = d.get("end_reason")
        return loop


def _context_above(rule_id: str, value: float) -> bool:
    """Is a pass-by-pass context statistic still above its Tier-1
    threshold? Mirrors the tier checks' thresholds read-only; the
    numbers live here only so a pursuit can tell "still hot" from
    "cooled off" without re-running tier logic."""
    if rule_id == "t1_quake_rate":
        return value > 3.0
    if rule_id == "t1_geomag_storm_major":
        return value >= 7.0
    if rule_id == "t1_solar_x":
        return value >= 1.0
    if rule_id == "t1_gamma_40hz":
        return value > 3.0
    if rule_id == "t1_rng_chi2":
        return value < 0.001
    return False


def _context_value(rule_id: str,
                   readings: Sequence[ChannelReading]) -> Optional[float]:
    """The triggering statistic for a context candidate, from one
    survey pass's readings. None when the channel is offline."""
    if rule_id == "t1_quake_rate":
        r = _reading_by_channel(readings, "usgs_seismic")
        return float(r.metrics.get("rate_zscore", 0.0)) \
            if r and not r.offline else None
    if rule_id == "t1_geomag_storm_major":
        r = _reading_by_channel(readings, "noaa_geomag")
        return float(r.metrics.get("kp_latest", 0.0)) \
            if r and not r.offline else None
    if rule_id == "t1_solar_x":
        r = _reading_by_channel(readings, "noaa_solar")
        if r and not r.offline:
            return float(int(r.metrics.get("x_flares_24h", 0) or 0) +
                         int(r.metrics.get("m_flares_24h", 0) or 0) / 3.0)
        return None
    if rule_id == "t1_gamma_40hz":
        r = _reading_by_channel(readings, "audio_spectrum")
        return float(r.metrics.get("gamma_sigma_excess", 0.0)) \
            if r and not r.offline else None
    if rule_id == "t1_rng_chi2":
        r = _reading_by_channel(readings, "rng_entropy")
        if r and not r.offline:
            ps = [s["chi2_p"] for s in r.metrics.values()
                  if isinstance(s, dict) and "chi2_p" in s]
            return min(ps) if ps else None
        return None
    return None


# ---------------------------------------------------------------------------
# verdicts: labels on the record, never tier changes
# ---------------------------------------------------------------------------

def _distinct_titles(steps: list[StepObservation]) -> list[str]:
    """Declared track titles in order of first appearance.

    "UNDECLARED" / empty provenance is silence, not a title: a
    silent stretch is not a track change.
    """
    out: list[str] = []
    for s in steps:
        t = (s.now_playing or "").strip()
        if t and t != "UNDECLARED" and t not in out:
            out.append(t)
    return out


def decide_verdict(loop: PursuitLoop) -> dict[str, Any]:
    """End-of-loop verdict for one pursuit.

    Audio harmonic / spike:
      * ``music`` -- the shape died within seconds (<= 2 present
        steps), or it tracked the declared content (a different
        fundamental per track), or it died exactly when the track
        changed and never came back. A bass note is all three.
      * ``persistent`` -- the same shape held for >= 8 steps AND
        survived at least one declared track change (or the
        provenance was silent throughout, in which case stability
        + duration is the only evidence and the note says so).
      * ``unclassified`` -- everything else: needs a human look.
    Geometric / context (pass-by-pass):
      * ``persistent`` -- the statistic kept strengthening or held
        above threshold through the tracked passes.
      * ``unclassified`` -- it dissolved, or there were too few
        passes to tell. The trend field says which.
    """
    cand = loop.candidate
    steps = loop.steps
    if loop.kind in ("audio_harmonic", "audio_spike"):
        return _decide_audio_verdict(loop)
    if loop.kind == "geometric":
        return _decide_geometric_verdict(loop)
    return _decide_context_verdict(loop)


def _decide_audio_verdict(loop: PursuitLoop) -> dict[str, Any]:
    cand = loop.candidate
    steps = loop.steps
    f0 = (cand.signature or {}).get("f0_hz")
    freqs = (cand.signature or {}).get("freqs_hz")

    def matches(s: StepObservation) -> bool:
        if not s.present:
            return False
        if loop.kind == "audio_harmonic":
            return s.f0_hz is not None and f0 is not None and \
                abs(s.f0_hz - f0) / f0 <= F0_TOL
        return sorted(s.freqs_hz or []) == sorted(freqs or [])

    present = [s for s in steps if matches(s)]
    # Titles are read from ALL steps, not just present ones: a
    # shape that died when the track changed leaves no present step
    # under the new title, and computing titles from present steps
    # only would make that death invisible -- the exact case this
    # verdict exists to catch.
    all_titles = _distinct_titles(steps)
    present_titles = _distinct_titles(present)
    survived_change = len(present_titles) >= 2
    # tracks the content: a different fundamental per declared
    # track. This is judged on EVERYTHING present in the captures,
    # not only steps matching the trigger f0 -- a track change that
    # brings a different fundamental is exactly "the shape follows
    # the content", and filtering to trigger-matching steps first
    # would hide it.
    present_any = [s for s in steps if s.present]
    by_title: dict[str, list[float]] = {}
    for s in present_any:
        t = (s.now_playing or "").strip()
        if t and t != "UNDECLARED" and s.f0_hz is not None:
            by_title.setdefault(t, []).append(s.f0_hz)
    tracks_change = False
    if len(by_title) >= 2:
        meds = [sorted(v)[len(v) // 2] for v in by_title.values()]
        tracks_change = (max(meds) - min(meds)) / max(meds) > F0_TOL
    # died with the track: the declared content changed and no
    # present step exists at or after the first step carrying the
    # new title
    died_with_track = False
    if len(all_titles) >= 2 and present:
        first_change_idx = next(
            (i for i, s in enumerate(steps)
             if (s.now_playing or "").strip() == all_titles[1]),
            None)
        if first_change_idx is not None:
            died_with_track = not any(
                matches(s) for s in steps[first_change_idx:])
    provenance_silent = not all_titles
    titles = present_titles
    duration_s = (len(present) * CADENCE_S) if present else 0.0
    evidence = {
        "present_steps": len(present),
        "total_steps": len(steps),
        "duration_s": duration_s,
        "distinct_titles": titles,
        "survived_provenance_change": survived_change,
        "tracks_provenance_change": tracks_change,
        "died_with_track_change": died_with_track,
        "provenance_silent_throughout": provenance_silent,
        "end_reason": loop.end_reason,
    }
    if len(present) <= MUSIC_MAX_STEPS or tracks_change \
            or died_with_track:
        verdict = "music"
        note = ("shape died within seconds, tracked the declared "
                "content, or died with the track change: music-shaped")
    elif len(present) >= MIN_STEPS_PERSISTENT and \
            (survived_change or provenance_silent):
        verdict = "persistent"
        note = ("same shape held across >= 8 steps"
                + (" and survived a declared track change"
                   if survived_change else
                   " (provenance silent throughout: stability + "
                   "duration only)"))
    else:
        verdict = "unclassified"
        note = "shape neither died like music nor held like a signal"
    return {"verdict": verdict, "evidence": evidence, "note": note}


def _decide_geometric_verdict(loop: PursuitLoop) -> dict[str, Any]:
    series = [(s.period_h, s.fap) for s in loop.steps
              if s.present and s.fap is not None
              and s.period_h is not None]
    evidence = {"passes_tracked": len(series),
                "periods_h": [p for p, _ in series],
                "faps": [f for _, f in series],
                "end_reason": loop.end_reason}
    if len(series) < 3:
        return {"verdict": "unclassified", "trend": "insufficient_data",
                "evidence": evidence,
                "note": "too few passes tracked to judge the rhythm"}
    periods = [p for p, _ in series]
    faps = [f for _, f in series]
    med = sorted(periods)[len(periods) // 2]
    drift = (max(periods) - min(periods)) / med if med else 1.0
    strengthening = faps[-1] < faps[0] and faps[-1] < GEO_FAP_THRESHOLD
    dissolved = faps[-1] >= GEO_FAP_THRESHOLD and \
        all(f >= GEO_FAP_THRESHOLD for f in faps[-GEO_QUIET_AFTER:])
    evidence["period_drift_frac"] = round(drift, 4)
    evidence["fap_first"] = faps[0]
    evidence["fap_last"] = faps[-1]
    if strengthening and drift <= 0.05:
        return {"verdict": "persistent", "trend": "strengthening",
                "evidence": evidence,
                "note": "period held within 5% and FAP kept falling"}
    if dissolved or drift > 0.10:
        return {"verdict": "unclassified", "trend": "dissolving",
                "evidence": evidence,
                "note": "FAP rose back above threshold or the period "
                        "drifted: the rhythm dissolved"}
    return {"verdict": "unclassified", "trend": "holding",
            "evidence": evidence,
            "note": "rhythm neither strengthened nor dissolved"}


def _decide_context_verdict(loop: PursuitLoop) -> dict[str, Any]:
    vals = [s.context_value for s in loop.steps
            if s.present and s.context_value is not None]
    above = [v for v in vals
             if _context_above(loop.candidate.rule_id, v)]
    evidence = {"passes_tracked": len(vals),
                "values": vals,
                "passes_above_threshold": len(above),
                "end_reason": loop.end_reason}
    if len(above) >= MIN_PASSES_PERSISTENT:
        return {"verdict": "persistent", "trend": "holding",
                "evidence": evidence,
                "note": "triggering statistic stayed above threshold "
                        "for >= 4 passes"}
    if vals and not above:
        return {"verdict": "unclassified", "trend": "dissolved",
                "evidence": evidence,
                "note": "statistic fell back below threshold"}
    return {"verdict": "unclassified", "trend": "insufficient_data",
            "evidence": evidence,
            "note": "too few live passes to judge"}


# ---------------------------------------------------------------------------
# ledger: append-only, observation-only, transmission NONE
# ---------------------------------------------------------------------------

def _ledger_line(kind: str, candidate: Candidate,
                 extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Every ledger line states, in the line itself, that this is
    observation only and that nothing was transmitted. There is no
    transmission path in this module, so the field can never be
    anything but NONE -- the assertion below makes that structural,
    not a promise."""
    line: dict[str, Any] = {
        "kind": kind,
        "candidate_id": candidate.candidate_id,
        "rule_id": candidate.rule_id,
        "pursuit_kind": candidate.kind,
        "channel": candidate.channel,
        "tier_hit": candidate.tier_hit,
        "timestamp_utc": utc_now_iso(),
        "observation_only": True,
        "transmission": TRANSMISSION_NONE,
    }
    if extra:
        line.update(extra)
    assert line["transmission"] == TRANSMISSION_NONE
    assert line["observation_only"] is True
    return line


def append_ledger(entry: dict[str, Any],
                  path: str = DEFAULT_LEDGER_PATH) -> bool:
    """Append one ledger line; returns False only if the write
    failed (the caller still holds the record in memory)."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return True
    except Exception:
        return False


def read_ledger(path: str = DEFAULT_LEDGER_PATH) -> list[dict[str, Any]]:
    """All ledger lines in append order ([] if absent)."""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out


# ---------------------------------------------------------------------------
# live capture sources (network lives here, never in the loop)
# ---------------------------------------------------------------------------

def live_audio_observation(candidate: Candidate) -> StepObservation:
    """One 30-second-cadence audio step from the live stream.

    A single short capture (not the channel's two-capture
    persistence screen -- that takes ~45 s and would blow the
    cadence), analysed the same way, with broadcaster provenance
    attached. A failed capture returns present=False with
    ``error`` set: it says nothing about the signal and does not
    count toward the quiet-period stop.
    """
    ts = utc_now_iso()
    try:
        if candidate.kind == "audio_spike":
            from .channels import radio_stream
            name, url, samples = _radio_capture()
            metrics = radio_stream._analyze(
                samples, radio_stream.SAMPLE_RATE)
            radio_stream._attach_provenance(metrics, url)
            spikes = metrics.get("spikes") or []
            freqs = sorted({round(float(s["freq_hz"]))
                            for s in spikes})
            return StepObservation(
                ts=ts, present=bool(freqs),
                freqs_hz=[float(f) for f in freqs],
                now_playing=metrics.get("now_playing"),
                stream_name=metrics.get("stream_name") or name,
                provenance=metrics.get("provenance"))
        from .channels import harmonic_resonance, radio_stream
        name, url, samples = harmonic_resonance._capture_stream(
            None, radio_stream.CAPTURE_SECONDS, 10.0)
        analysis = harmonic_resonance.analyze_harmonicity(
            samples, harmonic_resonance.SAMPLE_RATE)
        metrics: dict[str, Any] = {"stream_name": name}
        radio_stream._attach_provenance(metrics, url)
        return StepObservation(
            ts=ts,
            present=bool(analysis.get("fundamental_hz")) and
            int(analysis.get("n_harmonics", 0)) >= 1,
            f0_hz=analysis.get("fundamental_hz"),
            n_harmonics=int(analysis.get("n_harmonics", 0)),
            harmonics=analysis.get("harmonics") or [],
            now_playing=metrics.get("now_playing"),
            stream_name=name,
            provenance=metrics.get("provenance"))
    except Exception as exc:  # capture failed: no claim either way
        return StepObservation(ts=ts, present=False,
                               error=f"{type(exc).__name__}: {exc}"[:200])


def _radio_capture() -> tuple[str, str, Any]:
    """First working stream, same candidate list as radio_stream."""
    from .channels import radio_stream
    for name, url in radio_stream.CANDIDATE_STREAMS:
        try:
            return name, url, radio_stream._capture(
                url, seconds=radio_stream.CAPTURE_SECONDS)
        except Exception:
            continue
    raise RuntimeError("no public stream captured")


def geometric_observation(readings: Sequence[ChannelReading],
                          candidate: Candidate) -> StepObservation:
    """One pass-by-pass step from a survey pass's readings."""
    ts = utc_now_iso()
    r = _reading_by_channel(readings, "geometric_resonance")
    if r is None or r.offline:
        return StepObservation(ts=ts, present=False,
                               error="geometric_resonance offline",
                               context=context_summary(readings))
    temp = r.metrics.get("temporal") or {}
    spat = r.metrics.get("spatial") or {}
    return StepObservation(
        ts=ts, present=True,
        period_h=temp.get("best_period_h"),
        fap=temp.get("fap"),
        spatial_z=(spat.get("z") if isinstance(spat, dict) else None),
        n_events=r.metrics.get("n_events"),
        context=context_summary(readings))


def context_observation(readings: Sequence[ChannelReading],
                        candidate: Candidate) -> StepObservation:
    """One pass-by-pass step for a non-audio, non-geometric Tier-1."""
    ts = utc_now_iso()
    value = _context_value(candidate.rule_id, readings)
    return StepObservation(
        ts=ts, present=value is not None,
        context_value=value,
        error=None if value is not None else "trigger channel offline",
        context=context_summary(readings))


# ---------------------------------------------------------------------------
# manager: up to 4 at once, a queue, a state file, a ledger
# ---------------------------------------------------------------------------

class PursuitManager:
    """Owns active loops, the queue, the state file and the ledger.

    Audio loops run to completion inside :meth:`run_blocking`
    (bounded by the 30-minute cap, usually much sooner via the
    quiet stop). Geometric / context loops advance one step per
    survey pass via :meth:`advance_pass` and persist across
    separate survey invocations through the state file, because a
    quake rhythm is decided over days, not minutes.
    """

    def __init__(self,
                 ledger_path: str = DEFAULT_LEDGER_PATH,
                 state_path: str = DEFAULT_STATE_PATH,
                 journal_path: Optional[str] = None,
                 registry_path: Optional[str] = None,
                 clock: Callable[[], float] = time.time):
        self.ledger_path = ledger_path
        self.state_path = state_path
        self.journal_path = journal_path
        self.registry_path = registry_path
        self.clock = clock
        self.active: dict[str, PursuitLoop] = {}
        self.queue: list[Candidate] = []
        # Only write the state file when something actually
        # changed. A survey that pursues nothing must not drop a
        # (possibly empty) state file into the repo tree on every
        # run -- the test suite's survey test caught this.
        self._dirty = False
        self._load_state()

    # -- state ---------------------------------------------------------
    def _load_state(self) -> None:
        if not os.path.exists(self.state_path):
            return
        try:
            with open(self.state_path, "r", encoding="utf-8") as fh:
                state = json.load(fh)
        except Exception:
            return  # a torn state file never blocks the watch
        for d in state.get("active", []):
            try:
                loop = PursuitLoop.from_dict(d, clock=self.clock)
            except Exception:
                continue
            if loop.status != "active":
                continue
            if not loop.is_pass_driven and \
                    loop.elapsed_s() >= WINDOW_S:
                # an audio loop whose window passed while we were
                # away: verdict from the steps it did record, with
                # the note saying so. It is not pursued stale.
                loop.status, loop.end_reason = "done", "cap"
                self._finalize(loop, note_suffix=(
                    "window expired across survey invocations"))
                continue
            self.active[loop.candidate.candidate_id] = loop
        for d in state.get("queue", []):
            try:
                self.queue.append(Candidate.from_dict(d))
            except Exception:
                continue
        self.queue = self.queue[:QUEUE_MAX]

    def _save_state(self) -> None:
        if not self._dirty:
            return
        state = {"active": [l.to_dict() for l in self.active.values()],
                 "queue": [c.as_dict() for c in self.queue]}
        try:
            os.makedirs(os.path.dirname(self.state_path) or ".",
                        exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh, sort_keys=True)
            os.replace(tmp, self.state_path)
            self._dirty = False
        except Exception:
            pass  # state loss degrades to "loops restart"; the
            # ledger (append-only) is the record that matters

    # -- submission ----------------------------------------------------
    def submit(self, candidate: Candidate) -> str:
        """Start a pursuit, queue it, or report a duplicate.

        Returns "started" | "deferred" | "duplicate". A deferred
        candidate gets a ledger line -- it is never dropped
        silently. A duplicate (same candidate_id already active
        or queued) is not started twice and writes no new line.
        """
        if candidate.candidate_id in self.active or \
                any(c.candidate_id == candidate.candidate_id
                    for c in self.queue):
            return "duplicate"
        if len(self.active) >= MAX_CONCURRENT:
            if len(self.queue) >= QUEUE_MAX:
                append_ledger(_ledger_line(
                    "pursuit_deferred", candidate, {
                        "reason": "queue full",
                        "note": "at max concurrent loops (4) and "
                                "queue full (8): candidate not pursued"}),
                    self.ledger_path)
                return "deferred"
            self.queue.append(candidate)
            append_ledger(_ledger_line(
                "pursuit_deferred", candidate, {
                    "reason": "at max concurrent loops (4)",
                    "queue_position": len(self.queue),
                    "note": "queued; promoted when a slot frees"}),
                self.ledger_path)
            self._dirty = True
            self._save_state()
            return "deferred"
        loop = PursuitLoop(candidate=candidate, clock=self.clock)
        self.active[candidate.candidate_id] = loop
        self._dirty = True
        append_ledger(_ledger_line("pursuit_start", candidate, {
            "cadence_s": CADENCE_S if not loop.is_pass_driven else None,
            "window": ("30 minutes" if not loop.is_pass_driven
                       else f"{GEO_WINDOW_PASSES} survey passes"),
            "note": "observation only; no transmission"}),
            self.ledger_path)
        self._journal(
            f"pursuit started: {candidate.rule_id} on "
            f"{candidate.channel} "
            f"(candidate {candidate.candidate_id[:24]}...) -- "
            f"observation only, transmission NONE")
        self._save_state()
        return "started"

    def submit_candidates(self, candidates: Sequence[Candidate]
                          ) -> dict[str, str]:
        """Submit many; returns candidate_id -> outcome."""
        return {c.candidate_id: self.submit(c) for c in candidates}

    # -- driving -------------------------------------------------------
    def run_blocking(self,
                     capture_fn: Callable[
                         [Candidate], StepObservation] = None,
                     sleep_fn: Callable[[float], None] = time.sleep
                     ) -> list[dict[str, Any]]:
        """Drive all active audio loops to completion, in parallel
        in the tick sense: every active loop gets one capture per
        tick, so no candidate waits for another to finish. Each
        tick takes as long as its captures take (one 10 s capture
        per loop), so with 4 loops a tick is ~40 s -- the cadence
        is the interval between one loop's own steps, not a
        wall-clock metronome. Pass-by-pass loops are not driven
        here; they advance via :meth:`advance_pass`."""
        capture_fn = capture_fn or live_audio_observation
        verdicts: list[dict[str, Any]] = []
        while True:
            audio = [l for l in self.active.values()
                     if not l.is_pass_driven]
            if not audio:
                break
            for loop in audio:
                if loop.status != "active":
                    continue
                try:
                    obs = capture_fn(loop.candidate)
                except Exception as exc:
                    # a capture failure says nothing about the
                    # signal and must never break the run
                    obs = StepObservation(
                        ts=utc_now_iso(), present=False,
                        error=f"{type(exc).__name__}: {exc}"[:200])
                self._dirty = True
                loop.advance(obs)
                append_ledger(_ledger_line("pursuit_step",
                                           loop.candidate, {
                    "step": len(loop.steps),
                    "observation": obs.as_dict()}),
                    self.ledger_path)
                if loop.status == "done":
                    verdicts.append(self._finalize(loop))
                    # a freed slot promotes the queue at once, so
                    # the next candidate joins the next tick instead
                    # of waiting for every other loop to finish
                    self._promote_queue()
            self._save_state()
            if any(l.status == "active"
                   for l in self.active.values()
                   if not l.is_pass_driven):
                sleep_fn(CADENCE_S)
        self._promote_queue()
        return verdicts

    def advance_pass(self, readings: Sequence[ChannelReading]
                     ) -> list[dict[str, Any]]:
        """One survey pass's readings through every active
        pass-by-pass loop. Returns verdicts for loops that ended."""
        verdicts: list[dict[str, Any]] = []
        for loop in list(self.active.values()):
            if not loop.is_pass_driven or loop.status != "active":
                continue
            if loop.kind == "geometric":
                obs = geometric_observation(readings, loop.candidate)
            else:
                obs = context_observation(readings, loop.candidate)
            self._dirty = True
            loop.advance(obs)
            append_ledger(_ledger_line("pursuit_step", loop.candidate, {
                "step": len(loop.steps),
                "observation": obs.as_dict()}),
                self.ledger_path)
            if loop.status == "done":
                verdicts.append(self._finalize(loop))
        self._save_state()
        if verdicts:
            self._promote_queue()
        return verdicts

    def _promote_queue(self) -> None:
        """Fill freed slots from the queue, oldest first. An audio
        candidate whose 30-minute window already expired is
        dropped with a line, not pursued stale."""
        while self.queue and len(self.active) < MAX_CONCURRENT:
            self._dirty = True
            cand = self.queue.pop(0)
            if cand.kind in ("audio_harmonic", "audio_spike"):
                # wall-clock window measured from the trigger
                try:
                    from datetime import datetime, timezone
                    trig = datetime.fromisoformat(
                        cand.trigger_ts.replace("Z", "+00:00"))
                    age = (datetime.now(timezone.utc) - trig
                           ).total_seconds()
                except Exception:
                    age = 0.0
                if age >= WINDOW_S:
                    append_ledger(_ledger_line(
                        "pursuit_deferred", cand, {
                            "reason": "deferred_expired",
                            "note": "queued audio candidate expired "
                                    "before a slot freed; not pursued "
                                    "stale"}),
                        self.ledger_path)
                    continue
            self.submit(cand)
        self._save_state()

    # -- finishing -----------------------------------------------------
    def _finalize(self, loop: PursuitLoop,
                  note_suffix: Optional[str] = None) -> dict[str, Any]:
        """Verdict + ledger line + journal entry + registry entry
        for one finished loop. Removes it from the active set."""
        result = decide_verdict(loop)
        if note_suffix:
            result["note"] = (result.get("note", "") + " -- "
                              + note_suffix)
        result["candidate_id"] = loop.candidate.candidate_id
        result["rule_id"] = loop.candidate.rule_id
        result["end_reason"] = loop.end_reason
        self.active.pop(loop.candidate.candidate_id, None)
        self._dirty = True
        append_ledger(_ledger_line("pursuit_verdict", loop.candidate,
                                   {"verdict": result["verdict"],
                                    "trend": result.get("trend"),
                                    "evidence": result.get("evidence"),
                                    "note": result.get("note")}),
                      self.ledger_path)
        self._journal(
            f"pursuit verdict [{loop.candidate.rule_id} on "
            f"{loop.candidate.channel}]: {result['verdict']} -- "
            f"{result.get('note', '')} "
            f"(candidate {loop.candidate.candidate_id[:24]}...; "
            f"observation only, transmission NONE)")
        self._registry_verdict(loop, result)
        self._save_state()
        return result

    def _journal(self, content: str) -> None:
        if not self.journal_path:
            return
        try:
            from .channels import journal as journal_ch
            journal_ch.add_entry(content, path=self.journal_path,
                                 tag="pursuit")
        except Exception:
            pass  # the ledger is the record; a failed journal
            # write must never break a pursuit

    def _registry_verdict(self, loop: PursuitLoop,
                          result: dict[str, Any]) -> None:
        if not self.registry_path:
            return
        try:
            from .transients import append_transients
            sig = loop.candidate.signature or {}
            entry: dict[str, Any] = {
                "ts": utc_now_iso(),
                "kind": "pursuit_verdict",
                "candidate_id": loop.candidate.candidate_id,
                "rule_id": loop.candidate.rule_id,
                "verdict": result["verdict"],
                "f0_hz": sig.get("f0_hz"),
                "freqs_hz": sig.get("freqs_hz"),
                "stream_name": loop.candidate.stream_name,
                "now_playing": loop.candidate.now_playing_at_trigger,
                "provenance": loop.candidate.provenance_at_trigger,
                "note": result.get("note"),
            }
            append_transients([entry], path=self.registry_path)
        except Exception:
            pass

    # -- reporting -----------------------------------------------------
    def report(self) -> dict[str, Any]:
        """Summary of the pursuit ledger (read-only)."""
        lines = read_ledger(self.ledger_path)
        verdicts: dict[str, int] = {}
        starts = deferred = steps = 0
        for line in lines:
            if line.get("kind") == "pursuit_verdict":
                v = line.get("verdict", "?")
                verdicts[v] = verdicts.get(v, 0) + 1
            elif line.get("kind") == "pursuit_start":
                starts += 1
            elif line.get("kind") == "pursuit_deferred":
                deferred += 1
            elif line.get("kind") == "pursuit_step":
                steps += 1
        return {"ledger_lines": len(lines),
                "starts": starts, "steps": steps,
                "deferred": deferred, "verdicts": verdicts,
                "active": len(self.active),
                "queued": len(self.queue),
                "active_ids": sorted(self.active)}


def submit_candidates_from_survey(
        verdict: TierVerdict,
        readings: Sequence[ChannelReading],
        manager: PursuitManager) -> dict[str, str]:
    """Survey-path entry point: build candidates from this pass's
    verdict + readings (read-only) and submit them. Returns
    candidate_id -> outcome ("started" / "deferred" /
    "duplicate"). Never raises: a pursuit failure must never
    break a survey."""
    try:
        candidates = candidates_from_verdict(verdict, readings)
    except Exception:
        return {}
    try:
        return manager.submit_candidates(candidates)
    except Exception:
        return {}
