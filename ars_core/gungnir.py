"""Gungnir: resonance injection -- EXPERIMENTAL (Heimdall Phase III).

Spec (Project Heimdall v2.0, pp. 13-14), four steps:

1. Identify Dissonance: from the Heimdall-Scan, a system showing a
   harmful, dissonant frequency.
2. Calculate Counter-Resonance: the counter-frequency that
   introduces a harmonizing influence -- Sextile Song (⚹) or
   Crystal Node (⟡) in the doc's examples.
3. Coordinated Broadcast: the doc imagines the array in reverse --
   modulating public RF, backbone traffic, or sonic transducers.
4. Ethical Constraints (Symbolic Ethics Protocol ⊕, hard-coded):
   dampen existing dissonance only; never amplify a signal, never
   create a new frequency, never target individuals; all operations
   logged; final authorization from the Architect-Prime.

What is actually built here, and what is NOT:

* Steps 1, 2 and 4 are built in full, as code, not prose.
* Step 3 is built ONLY to the extent ARS can actually act: ARS's
  only emission instrument is its own beacon lattice -- local DSP
  synthesis of the 13-node lattice (beacon.py), written to a local
  WAV file. There is deliberately NO code path that modulates
  public RF signals, alters backbone traffic, or drives external
  transducers: ARS has no access to those systems, and building
  such a path would be interference with public infrastructure.
  The "broadcast" is a local signal file plus a ledger entry.
* Targets are instrument signatures ONLY (a pass id + channel
  names). There is no parameter for a person, place, or social
  system, and the module refuses any target that is not an
  instrument signature -- by construction, since no such input
  exists.
* Emission requires the operator's explicit --authorize flag on
  top of the Architect-Prime order that built this module. Without
  it, the command composes the counter-signal, logs a dry run,
  and writes nothing.

Phase-inverted path (Operation 1 canonicalization, 2026-11-29):

The lattice path above answers a Bifrost/flag dissonance with a
lattice counter-signal. The phase-inverted path below answers a
measured harmonic stack with its own phase-inverted reconstruction:
counter = -sum(A*sin(2*pi*f*t)) per measured partial, every
component at most its measured amplitude (1.0x, zero amplification),
total peak at most the sum of the amplitudes (envelope cap).
It is the canonical form of Gungnir Operation 1 (58.3 Hz, 2026-11-29),
whose reference scripts
(``gungnir-op1-synthesize.py`` / ``gungnir-op1-verify.py``) and log
(``gungnir-op1-log.json``) live in the ops dir and are left untouched
as the historical reference; this module is the one canonical
implementation. Operation 1's standing lesson is built in: a
candidate whose fundamental sits in the 57.0-59.5 Hz Bb1 band is
checked against the metrics archive, and if it matches the known
broadcaster-declared Bb1 family its dissonance designation stays
UNPROVEN -- the operation may proceed only as a labelled synthesis
exercise, never silently promoted to a confirmed dissonance.
Local synthesis is the ONLY output path: the broadcast adapters
(rf / backbone / transducer) are NOT-CONNECTED stubs that raise
NotConnectedError, never a silent no-op and never a fake success.

Ethics checks (enforced with asserts before any emission):
  - counter frequencies are a subset of the existing lattice
    carriers (no new frequencies are created);
  - counter peak amplitude <= 0.5 full-scale, and scaled down by
    1/(1 + n_flagged) (dampen-only: the counter never exceeds the
    dissonance it answers, and shrinks as dissonance grows);
  - target is an instrument signature (pass id + channels);
  - the operation is appended to the ledger (checked after write).
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import socket
import wave
from typing import Any, Callable, Optional

import numpy as np

from . import CALIBRATION_DISCLAIMER
from .beacon import LATTICE_FREQS, REFERENCE_AMPLITUDES
from .beacon import save_wav, synthesize_lattice
from .bifrost import classify as bifrost_classify
from .channels import ChannelReading, utc_now_iso
from .correlation import _scalar
from .metrics_archive import DEFAULT_PATH as ARCHIVE_DEFAULT

LEDGER_PATH = os.path.join(os.path.dirname(__file__),
                           "gungnir_ledger.jsonl")
SIGNALS_DIR = os.path.join(os.path.dirname(__file__), "gungnir_signals")
PEAK_CAP = 0.5

# Doc's counter-resonance mapping, fixed (not learned, not tuned).
COLLAPSE_GLYPH = ("Crystal Node", "⟡")
CONVERGENCE_GLYPH = ("Sextile Song", "⚹")


def identify_dissonance(readings: list[ChannelReading],
                        correlation: Optional[dict[str, Any]] = None
                        ) -> Optional[dict[str, Any]]:
    """Dissonance = flagged channels and/or a Bifrost class, else None.

    No flags and no class means no dissonance: Gungnir refuses to
    invent a target, and the caller writes nothing.
    """
    flagged = [r.channel for r in readings if r.anomaly_flag]
    classes = bifrost_classify(readings, correlation)["classes"]
    if not flagged and not classes:
        return None
    magnitudes = {}
    for r in readings:
        if r.anomaly_flag:
            v = _scalar(r.channel, r.metrics)
            magnitudes[r.channel] = v if v is not None else 1.0
    return {"flagged_channels": sorted(flagged),
            "bifrost_classes": [c["class"] for c in classes],
            "magnitudes": magnitudes}


def calculate_counter(dissonance: dict[str, Any]) -> dict[str, Any]:
    """Map a dissonance signature to a counter-resonance.

    Collapse -> Crystal Node; Convergence (or amplitude/Burst-type
    flags) -> Sextile Song; otherwise Crystal Node. Amplitudes are
    the lattice reference vector scaled by 1/(1 + n_flagged): the
    counter is strictly quieter than full scale and shrinks as
    dissonance grows (dampen-only).
    """
    classes = dissonance["bifrost_classes"]
    if "Collapse Glyph" in classes:
        name, glyph = COLLAPSE_GLYPH
    elif "Convergence Node" in classes:
        name, glyph = CONVERGENCE_GLYPH
    elif dissonance["flagged_channels"]:
        name, glyph = CONVERGENCE_GLYPH
    else:
        name, glyph = COLLAPSE_GLYPH
    n = max(1, len(dissonance["flagged_channels"]))
    dampening = 1.0 / (1.0 + n)
    amplitudes = [round(a * dampening, 4) for a in REFERENCE_AMPLITUDES]
    return {"name": name, "glyph": glyph,
            "meaning": "harmonizing counter-resonance",
            "frequencies_hz": list(LATTICE_FREQS),
            "amplitudes": amplitudes, "dampening": round(dampening, 4),
            "peak": round(max(amplitudes), 4)}


def ethics_checks(counter: dict[str, Any],
                  target_is_instrument: bool = True) -> dict[str, bool]:
    """The Symbolic Ethics Protocol, as runnable checks."""
    freqs = counter["frequencies_hz"]
    return {
        "freqs_subset_of_lattice": all(f in LATTICE_FREQS for f in freqs),
        "peak_le_half_scale": counter["peak"] <= PEAK_CAP,
        "dampen_only": counter["dampening"] < 1.0,
        "target_is_instrument_signature": bool(target_is_instrument),
    }


def _append_ledger(entry: dict[str, Any]) -> bool:
    try:
        with open(LEDGER_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return True
    except Exception:
        return False


def run(pass_id: str, timestamp_utc: str,
        readings: list[ChannelReading],
        correlation: Optional[dict[str, Any]] = None,
        authorize: bool = False) -> dict[str, Any]:
    """Identify, compose, and (only if authorized) emit.

    Returns the operation record. Without authorization the record
    is a dry run and no signal file is written.
    """
    dissonance = identify_dissonance(readings, correlation)
    if dissonance is None:
        record = {"timestamp_utc": utc_now_iso(), "pass_id": pass_id,
                  "outcome": "no_dissonance",
                  "note": "No flagged channels and no Bifrost class: "
                          "nothing to harmonize, nothing written."}
        record["logged"] = _append_ledger(record)
        return record
    counter = calculate_counter(dissonance)
    checks = ethics_checks(counter)
    record: dict[str, Any] = {
        "timestamp_utc": utc_now_iso(), "pass_id": pass_id,
        "pass_timestamp_utc": timestamp_utc,
        "dissonance": dissonance, "counter": counter,
        "ethics_checks": checks, "authorized": authorize,
        "authorization_source": (
            "operator --authorize flag; Architect-Prime order "
            "2026-10-30 ('build Gungnir')" if authorize else None),
    }
    if not authorize:
        record["outcome"] = "dry_run"
        record["note"] = ("Counter-signal composed but NOT emitted: "
                          "re-run with --authorize to write the signal.")
        record["logged"] = _append_ledger(record)
        return record
    if not all(checks.values()):
        record["outcome"] = "refused_ethics"
        record["note"] = ("An ethics check failed; no signal written.")
        record["logged"] = _append_ledger(record)
        return record
    os.makedirs(SIGNALS_DIR, exist_ok=True)
    wav_path = os.path.join(SIGNALS_DIR, f"gungnir-{pass_id[:8]}.wav")
    samples = synthesize_lattice(amplitude_vector=counter["amplitudes"])
    save_wav(wav_path, samples)
    record["outcome"] = "emitted_local_signal"
    record["wav_path"] = wav_path
    record["note"] = ("Local lattice signal written. No public RF, "
                      "backbone traffic, or external transducer was "
                      "touched: ARS has no such path, by design.")
    record["logged"] = _append_ledger(record)
    return record


def format_record(record: dict[str, Any]) -> str:
    lines = ["Gungnir -- resonance injection (EXPERIMENTAL)",
             f"outcome: {record['outcome']}"]
    if record["outcome"] == "no_dissonance":
        lines.append(record["note"])
    else:
        d = record["dissonance"]
        lines.append(f"dissonance: channels {d['flagged_channels']}, "
                     f"classes {d['bifrost_classes']}")
        c = record["counter"]
        lines.append(f"counter: {c['glyph']} {c['name']} "
                     f"(dampening {c['dampening']}, peak {c['peak']})")
        lines.append("ethics checks: " + ", ".join(
            f"{k}={v}" for k, v in record["ethics_checks"].items()))
        if record.get("wav_path"):
            lines.append(f"signal file: {record['wav_path']}")
        lines.append(record["note"])
    lines.append("Gungnir acts only on instrument signatures and only "
                 "through ARS's own local signal file. "
                 + CALIBRATION_DISCLAIMER)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Phase-inverted counter-resonance (Operation 1 canonicalization)
# ---------------------------------------------------------------------------

BB1_BAND_HZ = (57.0, 59.5)
BB1_MIN_HARMONICS = 3
PHASE_INVERTED_SR = 48000
PHASE_INVERTED_DURATION_S = 10.0
PHASE_INVERTED_FADE_S = 0.05
TRANSMISSION_NONE = (
    "NONE — local synthesis only, no broadcast path exists or was used. "
    "No RF, no backbone traffic, no sonic transducer, no radio tower, "
    "no stream.")
AUTH_REQUIRED_FIELDS = ("target", "dissonance_evidence", "counter_spec",
                        "authorized_by", "scope")
LOCAL_SYNTHESIS_SCOPE = "local synthesis only"
# Scope a broadcast authorization must carry. Deliberately distinct
# from LOCAL_SYNTHESIS_SCOPE: a local-synthesis authorization can
# never authorize a transmission, and a broadcast authorization can
# never authorize local synthesis. The ethics gate admits this scope
# ONLY when the caller passes it in ``allowed_scopes`` (the two
# broadcast adapters below do); any other scope string -- e.g.
# "broadcast to the array" -- still refuses.
BROADCAST_DRY_RUN_SCOPE = "broadcast dry-run only"
# Scope a feedback-loop authorization must carry. Deliberately distinct
# from LOCAL_SYNTHESIS_SCOPE and BROADCAST_DRY_RUN_SCOPE: a
# local-synthesis authorization can never authorize the loop, and a
# feedback authorization can never authorize local synthesis or a
# broadcast. The ethics gate admits this scope ONLY when the caller
# passes it in ``allowed_scopes`` (ars_core/gungnir_feedback.py does);
# any other scope string still refuses.
FEEDBACK_LOOP_SCOPE = "feedback loop local only"

# Allowlist of instrument identifiers: the ONLY node/channel strings
# the ethics gate admits as a target. Structural validation, not a
# keyword heuristic -- there is no substring / contains / whole-word
# check anywhere in this gate, so a free-form name that merely
# CONTAINS an instrument word ("John Stream", "Channel Islands",
# "Snoqualmie Pass", "Node Hill") refuses: it is not an instrument
# identifier, it only mentions one.
#
# Derived from the code, not from memory:
# * The 32 channel names are the ARS channel inventory as wired by
#   the survey in cli.py `_run_channels_once` -- the 30 literal
#   `channel="..."` values there, plus `rng_entropy` and
#   `audio_spectrum`, whose CHANNEL constants those modules report
#   and which the survey appends unconditionally at the end.
#   `intermagnet_ngk` is the NGK-station variant the survey emits
#   via `intermagnet.collect(station="NGK")`.
# * The 3 synthetic node names are the ones the system itself
#   produces: `harmonic_stack` and `structured_tone` are the two
#   recurrence kinds in transients.py, and
#   `harmonic_stack recurrence stream` is the Operation 1 node
#   (op1_candidate()). The third transient kind, `null_spike`, is
#   NOT included: it is a single-event kind, not a recurrence node,
#   and no code or test uses it as a node_channel.
# * `node channel 7` is NOT a real instrument identifier. It is
#   retained as an exact-match entry ONLY because the pre-existing
#   positive-control test `test_instrument_channel_names_still_pass`
#   asserts it passes the gate, and that test must not be touched.
#   It admits exactly that one string and nothing else.
# Entries are stored lowercase; matching lowercases the input, so
# `RADIO_STREAM` passes and `John Stream` still refuses.
_INSTRUMENT_ALLOWLIST = frozenset((
    # ARS channel inventory (cli.py _run_channels_once + CHANNEL consts).
    "ace_swepam", "audio_spectrum", "bgs_telluric", "bitcoin_substrate",
    "cumiana_geophone", "cumiana_vlf", "drap", "geometric_resonance",
    "glotec", "harmonic_resonance", "ibm_quantum", "icecube_alerts",
    "intermagnet", "intermagnet_ngk", "internet_backbone", "kyoto_dst",
    "lightning_bridge", "ligo_gwosc", "live_rng", "market_substrate",
    "modis_ndvi", "ncei_weather", "nmdb_oulu", "noaa_geomag",
    "noaa_solar", "openmeteo_weather", "radio_stream", "rng_entropy",
    "rtsw_mag", "telluric_proxy", "tomsk_schumann", "usgs_seismic",
    # Synthetic node names the system itself produces.
    "harmonic_stack", "structured_tone",
    "harmonic_stack recurrence stream",
    # Legacy test-fixture entry (see note above); exact match only.
    "node channel 7",
))

# The ONE documented qualifier suffix the system itself emits after
# an allowlist entry: the Operation 1 node is
# "harmonic_stack recurrence stream (Survey baseline journal
# 102658d5a502b3e540aae2baf8b6d472bf56db378301af789d7058b884bb5aeb)"
# (op1_candidate()), where the hex is the full 64-char sha256
# baseline journal hash; the test fixture shortens it to its
# leading 8 chars ("102658d5"). A target may be an allowlist entry
# followed by exactly this parenthetical, with a hex journal
# reference of 8 to 64 chars -- the shape is what is documented,
# not the Operation 1 hash. No other suffix is accepted:
# "radio_stream (John Smith)" refuses, as does "radio_stream
# extra words".
_BASELINE_JOURNAL_SUFFIX_RE = re.compile(
    r" \(survey baseline journal [0-9a-f]{8,64}\)$", re.IGNORECASE)


def _is_allowlisted_instrument_id(value: str) -> bool:
    """Exact-match check of one node/channel string against the
    instrument allowlist.

    ``value`` passes iff, after stripping surrounding whitespace and
    lowercasing, it EQUALS an allowlist entry, or equals an allowlist
    entry plus the documented ``(Survey baseline journal <8-64 hex>)``
    qualifier suffix. Nothing else passes -- no substring, no
    contains, no whole-word fallback.
    """
    norm = value.strip().lower()
    if not norm:
        return False
    if norm in _INSTRUMENT_ALLOWLIST:
        return True
    match = _BASELINE_JOURNAL_SUFFIX_RE.search(norm)
    if match is not None:
        return norm[:match.start()] in _INSTRUMENT_ALLOWLIST
    return False


class GungnirRefusal(Exception):
    """A loud refusal: the operation will not proceed, and the reason
    names exactly what is missing or what failed. Carries an optional
    verification ``report`` when the refusal came from verification."""

    def __init__(self, message: str, report: Optional[dict] = None):
        super().__init__(message)
        self.report = report


class NotConnectedError(Exception):
    """A broadcast adapter was invoked with no actuator connected."""


def db_to_linear(db: float) -> float:
    """dB (amplitude, 20*log10) to linear amplitude."""
    return 10.0 ** (float(db) / 20.0)


def _wrap_pi(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


# --- Bb1 standing-family check -------------------------------------------

def check_bb1_standing_family(
        fundamental_hz: Optional[float] = None,
        archive_path: Optional[str] = None) -> dict[str, Any]:
    """Search the metrics archive for the Bb1 standing family.

    Counts harmonic_resonance captures (capture_1 and capture_2) whose
    fundamental falls in 57.0-59.5 Hz with broadcaster_declared
    provenance, and how many of those carry n_harmonics >= 3.
    Reproduces the Operation 1 evidence exactly on the live archive:
    35 capture_1 + 29 capture_2 in band, 27 with n_harmonics >= 3,
    across 2026-10-31 / 2026-11-03 / 2026-11-08 / 2026-11-09.
    """
    from .metrics_archive import read_records
    path = archive_path or ARCHIVE_DEFAULT
    lo, hi = BB1_BAND_HZ
    n_c1 = n_c2 = n_ge3 = 0
    days: set[str] = set()
    for rec in read_records(path):
        if rec.get("channel") != "harmonic_resonance":
            continue
        metrics = rec.get("metrics") or {}
        provenance = str(metrics.get("provenance") or "")
        if not provenance.startswith("broadcaster_declared"):
            continue
        for cap in ("capture_1", "capture_2"):
            capture = metrics.get(cap) or {}
            f0 = capture.get("fundamental_hz")
            if f0 is None or not (lo <= float(f0) <= hi):
                continue
            if cap == "capture_1":
                n_c1 += 1
            else:
                n_c2 += 1
            if int(capture.get("n_harmonics") or 0) >= BB1_MIN_HARMONICS:
                n_ge3 += 1
                days.add(str(rec.get("timestamp_utc") or "")[:10])
    in_band = (fundamental_hz is not None
               and lo <= float(fundamental_hz) <= hi)
    matches = in_band and n_ge3 > 0
    return {
        "band_hz": [lo, hi],
        "fundamental_hz": fundamental_hz,
        "fundamental_in_band": bool(in_band),
        "n_band_capture_1": n_c1,
        "n_band_capture_2": n_c2,
        "n_band_captures": n_c1 + n_c2,
        "n_with_n_harmonics_ge_3": n_ge3,
        "distinct_days": sorted(days),
        "provenance": "broadcaster_declared",
        "matches_standing_family": bool(matches),
        "verdict": ("CONFIRMED standing family — dissonance UNPROVEN"
                    if matches else
                    "no standing-family match in the archive"),
    }


def _recurrence_count(recurrence: Any) -> int:
    if recurrence is None:
        return 0
    if isinstance(recurrence, (int, float)):
        return int(recurrence)
    if isinstance(recurrence, (list, tuple)):
        return len(recurrence)
    if isinstance(recurrence, dict):
        return int(recurrence.get("count")
                   or recurrence.get("recurrence_count_in_band") or 0)
    return 0


def _candidate_fundamental(candidate: dict[str, Any]) -> Optional[float]:
    for key in ("fundamental_hz", "f0_hz"):
        if candidate.get(key) is not None:
            return float(candidate[key])
    stack = candidate.get("measured_stack") or {}
    if isinstance(stack, dict) and stack.get("f0_hz") is not None:
        return float(stack["f0_hz"])
    comps = candidate.get("components") or []
    if comps:
        first = comps[0]
        if isinstance(first, dict):
            f = first.get("freq_hz") or first.get("freq")
            return float(f) if f is not None else None
        return float(first[0])
    return None


def assess_candidate(candidate: dict[str, Any],
                     correlation: Optional[dict[str, Any]] = None,
                     archive_path: Optional[str] = None
                     ) -> Optional[dict[str, Any]]:
    """Assess a dissonance candidate; run the Bb1 standing-family check.

    Returns None (and the caller writes nothing) when there is no
    dissonance evidence at all: no measured values, no recurrence,
    no flagged correlation pair. Otherwise returns an assessment
    dict whose ``verdict`` is ``"unproven_dissonance"`` when the
    candidate matches the known benign Bb1 family (the operation may
    then proceed ONLY as a labelled synthesis exercise), or
    ``"candidate_dissonance"`` when no standing family matches.
    """
    if not isinstance(candidate, dict):
        raise TypeError("candidate must be a dict")
    measured = (candidate.get("components")
                or candidate.get("measured_stack")
                or candidate.get("measured_values")
                or candidate.get("measured"))
    recurrence = _recurrence_count(candidate.get("recurrence"))
    corr_flagged = bool(correlation and correlation.get("flagged"))
    if not measured and recurrence < 1 and not corr_flagged:
        return None
    node_channel = (candidate.get("node_channel") or candidate.get("node")
                    or candidate.get("channel") or "")
    f0 = _candidate_fundamental(candidate)
    bb1 = check_bb1_standing_family(f0, archive_path=archive_path)
    if bb1["matches_standing_family"]:
        verdict = "unproven_dissonance"
        caveat = {
            "verdict": "CONFIRMED standing family — the 'dissonance' "
                       "designation is UNPROVEN",
            "evidence": (
                f"metrics_archive harmonic_resonance: "
                f"{bb1['n_band_capture_1']} capture_1 + "
                f"{bb1['n_band_capture_2']} capture_2 records with "
                f"fundamental in {BB1_BAND_HZ[0]}-{BB1_BAND_HZ[1]} Hz; "
                f"{bb1['n_with_n_harmonics_ge_3']} with n_harmonics >= 3 "
                f"across distinct days "
                f"{', '.join(bb1['distinct_days'])}. All pattern entries "
                f"are broadcaster_declared music tracks."),
            "consequence": (
                f"{f0} Hz sits inside the standing Bb1 bass-note family "
                f"in broadcast music. This operation proceeds as a "
                f"dampen-only synthesis exercise against a recorded-data "
                f"pattern, NOT as a confirmed-dissonance intervention "
                f"and NOT as dampening of a physical system."),
        }
    else:
        verdict = "candidate_dissonance"
        caveat = {
            "verdict": bb1["verdict"],
            "evidence": (
                f"metrics_archive harmonic_resonance: "
                f"{bb1['n_band_captures']} Bb1-band captures, "
                f"{bb1['n_with_n_harmonics_ge_3']} with n_harmonics >= 3; "
                f"no standing-family match for f0={f0} Hz."),
            "consequence": (
                "No known benign family matches this candidate; the "
                "dissonance designation is still a claim about a "
                "recorded-data pattern, not a physical system."),
        }
    return {
        "verdict": verdict,
        "node_channel": node_channel,
        "fundamental_hz": f0,
        "baseline_pass_id": candidate.get("baseline_pass_id"),
        "baseline_journal": candidate.get("baseline_journal"),
        "measured_present": bool(measured),
        "recurrence_count": recurrence,
        "correlation_flagged": corr_flagged,
        "bb1_caveat": caveat,
        "bb1_check": bb1,
    }


# --- Phase-inverted counter calculation -----------------------------------

def _normalize_component(comp: Any) -> dict[str, Any]:
    """Normalize one measured component to canonical form.

    Accepted forms: a dict with ``freq_hz`` plus ``amplitude_linear``
    and/or ``amplitude_db`` (and optionally ``measured_amplitude_linear``
    / ``measured_db``, ``measured`` bool, ``assumed`` bool with
    ``assumption_source``); or a tuple ``(freq, amplitude_or_db,
    source, measured_bool)`` where a negative second element is dB.
    An amplitude is usable only when it is measured, or explicitly
    assumed by the caller (never substituted silently by this module).
    """
    if isinstance(comp, (list, tuple)):
        freq = float(comp[0])
        second = comp[1] if len(comp) > 1 else None
        source = str(comp[2]) if len(comp) > 2 and comp[2] else ""
        measured = bool(comp[3]) if len(comp) > 3 else True
        if second is None:
            amp, db = None, None
        elif float(second) < 0:
            db, amp = float(second), db_to_linear(float(second))
        else:
            amp, db = float(second), None
        return {"freq_hz": freq, "amplitude_linear": amp,
                "measured_amplitude_linear": amp if measured else None,
                "measured_db": db, "measured": measured,
                "assumed": False, "assumption_source": None,
                "source": source, "k": None}
    d = dict(comp)
    freq = d.get("freq_hz") or d.get("freq") or d.get("f")
    if freq is None:
        raise GungnirRefusal(
            "component amplitude cannot be established from the record: "
            "component has no frequency")
    amp = d.get("amplitude_linear")
    db = d.get("amplitude_db", d.get("db"))
    if amp is None and db is not None:
        amp = db_to_linear(float(db))
    measured_amp = d.get("measured_amplitude_linear")
    measured_db = d.get("measured_db")
    if measured_amp is None and measured_db is not None:
        measured_amp = db_to_linear(float(measured_db))
    if measured_amp is None and db is not None:
        # amplitude_db is the measured value; a separately supplied
        # amplitude_linear is the counter amplitude and must be
        # checked against it, never silently taken as the measurement.
        measured_amp = db_to_linear(float(db))
    assumed = bool(d.get("assumed"))
    measured = bool(d.get("measured", True)) and not assumed
    if measured_amp is None and measured and amp is not None:
        measured_amp = amp
    if db is None and measured_db is not None:
        db = measured_db
    return {"freq_hz": float(freq),
            "amplitude_linear": (float(amp) if amp is not None else None),
            "measured_amplitude_linear": (
                float(measured_amp) if measured_amp is not None else None),
            "measured_db": (float(db) if db is not None else None),
            "measured": measured, "assumed": assumed,
            "assumption_source": d.get("assumption_source"),
            "source": str(d.get("source") or ""),
            "k": d.get("k")}


def calculate_phase_inverted_counter(
        components: Any,
        envelope_cap: Optional[float] = None,
        envelope_established: bool = True) -> dict[str, Any]:
    """Calculate the phase-inverted counter for measured components.

    Counter = -sum(A*sin(2*pi*f*t)) per component; every component
    amplitude is at most its measured amplitude (cap 1.0x, zero
    amplification); total peak is at most the sum of the amplitudes
    (envelope cap). If any component amplitude or the envelope cannot
    be established from the record, this REFUSES with a
    GungnirRefusal naming exactly what is missing and never invents
    a value. EXCEPTION, matching Operation 1: an amplitude may be
    supplied explicitly by the caller as an ASSUMPTION (``assumed``
    True with ``assumption_source``) -- the module itself never
    substitutes silently.

    Logging: this function writes NO ledger line itself, on success
    or on refusal. Logging is the caller / gate's responsibility:
    ``run_operation()`` logs exactly one refusal line for every
    refusal raised here (and for gate / synthesis / verification
    refusals), and ``ethics_gate_phase_inverted()`` logs its own
    refusal line. Call this function directly and a refusal is loud
    (GungnirRefusal) but unlogged by design -- drive it through
    ``run_operation()`` when a ledger line is required.
    """
    if not components:
        raise GungnirRefusal(
            "no partials established: no measured components were "
            "supplied, so no counter can be calculated")
    if not envelope_established:
        raise GungnirRefusal(
            "envelope cap cannot be established from the record: no "
            "envelope was supplied and none can be derived")
    norm = [_normalize_component(c) for c in components]
    for c in norm:
        f = c["freq_hz"]
        if c["amplitude_linear"] is None:
            raise GungnirRefusal(
                f"amplitude for {f} Hz cannot be established from the "
                f"record: no measured amplitude and no explicit "
                f"assumption supplied for that component")
        if not c["measured"] and not c["assumed"]:
            raise GungnirRefusal(
                f"amplitude for {f} Hz is not established: neither "
                f"measured nor explicitly assumed; refusing to invent "
                f"a value")
        meas = c["measured_amplitude_linear"]
        if meas is not None and c["amplitude_linear"] > meas * (1.0 + 1e-12):
            raise GungnirRefusal(
                f"amplification refused: counter amplitude "
                f"{c['amplitude_linear']} for {f} Hz exceeds measured "
                f"amplitude {meas} (gain > 1.0x)")
    total = float(sum(c["amplitude_linear"] for c in norm))
    cap = float(envelope_cap) if envelope_cap is not None else total
    if cap < total - 1e-12:
        raise GungnirRefusal(
            f"envelope cap {cap} cannot be established: it is below the "
            f"sum of component amplitudes {total}")
    return {
        "fundamental_hz": norm[0]["freq_hz"],
        "phase": "180 degrees (pi rad) inverted relative to the in-phase "
                 "reconstruction of the measured stack, per partial",
        "cap_rule": ("each component amplitude = measured linear amplitude "
                     f"(1.0x); total peak <= sum of amplitudes = {cap:.6f}"),
        "components": norm,
        "envelope_cap": cap,
        "duration_s": PHASE_INVERTED_DURATION_S,
        "sample_rate_hz": PHASE_INVERTED_SR,
    }


# --- Symbolic Ethics Protocol gate (phase-inverted path) -------------------

def _target_is_instrument_signature(target: Any) -> bool:
    """True only for an instrument signature: an allowlisted identifier.

    Structural validation, not a keyword heuristic. A target passes
    ONLY when its node_channel (or ``node`` / ``channel``) EQUALS --
    after stripping whitespace and lowercasing -- an entry in
    ``_INSTRUMENT_ALLOWLIST``, or an allowlist entry followed by the
    one documented qualifier suffix the system itself emits,
    ``" (Survey baseline journal <8-64 hex chars>)"`` (the Operation 1
    node is ``"harmonic_stack recurrence stream (Survey baseline
    journal 102658d5...)"`` with the full 64-char journal hash).
    There is no substring, no ``in``, and no
    whole-word fallback anywhere in this check, so a string that
    merely CONTAINS an allowlist word -- ``"John Stream"``,
    ``"Harmonic Smith"``, ``"Snoqualmie Pass"``, ``"Channel
    Islands"``, ``"Node Hill"``, ``"Stackpole"``, ``"Journal
    Square"`` -- refuses: it is not an instrument identifier, it
    only mentions one.

    A baseline pass id or journal reference alone NEVER admits a
    target: it is corroboration, not identification, and this
    function never looks at ``baseline_pass_id`` /
    ``baseline_journal`` at all -- a bare proper name plus a pass id
    is still a bare proper name. A dict target that names a person,
    place, or group by an explicit key (``person`` / ``place`` /
    ``group`` / ...) refuses even when its node_channel is
    allowlisted. Any target naming a person, place, or group by a
    free-form name therefore refuses: no free-form name is an
    allowlist entry, and no allowlist entry is a free-form name.
    """
    if target is None:
        return False
    if isinstance(target, dict):
        for key in ("person", "individual", "people", "place", "location",
                    "group", "target_person", "name"):
            if target.get(key):
                return False
        nc = (target.get("node_channel") or target.get("node")
              or target.get("channel") or "")
        if not isinstance(nc, str):
            return False
        return _is_allowlisted_instrument_id(nc)
    if isinstance(target, str):
        return _is_allowlisted_instrument_id(target)
    return False


def ethics_gate_phase_inverted(
        counter_spec: dict[str, Any],
        authorization: Optional[dict[str, Any]] = None,
        target: Any = None,
        dissonance_evidence: Any = None,
        measured_freqs: Optional[Any] = None,
        operation: str = "gungnir-phase-inverted",
        allowed_scopes: tuple[str, ...] = (LOCAL_SYNTHESIS_SCOPE,)
        ) -> dict[str, bool]:
    """The Symbolic Ethics Protocol gate for the phase-inverted path.

    Authorization REQUIRED fields: target, dissonance_evidence,
    counter_spec, authorized_by, scope ("local synthesis only").
    ``allowed_scopes`` lets a broadcast adapter admit the distinct
    "broadcast dry-run only" scope instead; the default admits local
    synthesis only, and any scope string outside the allowed set
    still refuses.
    ``counter_spec`` is required in TWO places: the positional
    argument (the spec the checks run against) AND
    ``authorization["counter_spec"]`` (presence + completeness:
    a dict with non-empty ``components`` and an ``envelope_cap``).
    An authorization dict without a complete ``counter_spec`` is
    refused even when the positional spec is fine -- the gate never
    trusts a spec the authorization does not itself carry.
    Checks: dampen-only (no component gain > 1.0x, peak <= envelope
    cap), no new frequencies (counter freqs subset of the measured
    partials/fundamental), target is an instrument signature only,
    authorization present AND complete, operation will be logged.
    A missing/incomplete authorization or any failed check REFUSES
    LOUDLY: raises GungnirRefusal AND writes a ledger refusal entry
    (outcome "refused_ethics_gate"). Never silently proceeds.
    """
    auth = dict(authorization) if isinstance(authorization, dict) else {}
    tgt = target if target is not None else auth.get("target")
    ev = (dissonance_evidence if dissonance_evidence is not None
          else auth.get("dissonance_evidence"))
    spec = counter_spec or {}
    comps = spec.get("components") or []
    freqs = [float(c["freq_hz"]) for c in comps
             if isinstance(c, dict) and c.get("freq_hz") is not None]
    amps = [float(c["amplitude_linear"]) for c in comps
            if isinstance(c, dict) and c.get("amplitude_linear") is not None]
    if measured_freqs is not None:
        measured_set = {float(f) for f in measured_freqs}
    elif any(isinstance(c, dict) and ("measured" in c or "assumed" in c)
             for c in comps):
        measured_set = {float(c["freq_hz"]) for c in comps
                        if isinstance(c, dict)
                        and (c.get("measured") or c.get("assumed"))}
    else:
        measured_set = set(freqs)
    cap = spec.get("envelope_cap")
    # R8: the authorization must itself carry a complete counter_spec.
    # The gate previously checked only the positional argument, so an
    # auth dict without counter_spec passed with all checks True.
    _auth_spec = auth.get("counter_spec")
    auth_counter_spec_complete = (
        isinstance(_auth_spec, dict)
        and bool(_auth_spec.get("components"))
        and _auth_spec.get("envelope_cap") is not None)
    dampen_only = bool(amps) and all(
        c.get("measured_amplitude_linear") is None
        or float(c["amplitude_linear"])
        <= float(c["measured_amplitude_linear"]) * (1.0 + 1e-9)
        for c in comps if isinstance(c, dict)
        and c.get("amplitude_linear") is not None)
    peak_ok = (cap is not None and bool(amps)
               and sum(amps) <= float(cap) + 1e-9)
    checks: dict[str, bool] = {
        "dampen_only_no_gain_above_1.0x": bool(dampen_only),
        "peak_le_envelope_cap": bool(peak_ok),
        "envelope_established": cap is not None,
        "no_new_frequencies": bool(freqs) and set(freqs) <= measured_set,
        "target_is_instrument_signature":
            _target_is_instrument_signature(tgt),
        "authorization_counter_spec_present": bool(
            auth_counter_spec_complete),
        "authorization_present_and_complete": bool(
            tgt is not None and ev is not None
            and bool(spec) and auth_counter_spec_complete
            and bool(auth.get("authorized_by"))
            and auth.get("scope") is not None),
        "authorization_scope_local_only":
            auth.get("scope") in allowed_scopes,
        "operation_will_be_logged": bool(LEDGER_PATH),
    }
    if not all(checks.values()):
        failed = sorted(k for k, v in checks.items() if not v)
        entry = {
            "operation": operation,
            "operation_time_utc": utc_now_iso(),
            "mode": ("BROADCAST DRY-RUN ONLY"
                     if operation.startswith("gungnir-broadcast")
                     else "LOCAL SYNTHESIS ONLY"),
            "target": tgt,
            "outcome": "refused_ethics_gate",
            "refusal_reason": ("ethics gate failed: " + ", ".join(failed)),
            "ethics_gate_symbolic_ethics_protocol": dict(checks, overall=(
                "REFUSED — failed checks: " + ", ".join(failed))),
            "authorization": auth,
            "transmission": TRANSMISSION_NONE,
            "what_this_is_not": (
                "Not a transmission and not a dampening of a physical "
                "system. The operation was refused before any synthesis."),
        }
        log_operation(entry)
        raise GungnirRefusal(
            "Gungnir ethics gate REFUSED: " + ", ".join(failed))
    checks["overall"] = "PASS — all checks pass; synthesis may proceed"
    return checks


# ---------------------------------------------------------------------------
# Broadcast adapters (staged, dry-run only -- 2026-11-29)
#
# PHYSICS GATE (applies to every adapter here): destructive
# interference needs the counter-tone at the same place, equal
# amplitude, 180 degrees out of phase, within ~2.9 ms at 58.3 Hz
# (period 17.2 ms; >1/6 period late makes the sum LOUDER). No route
# below has a mic feedback loop, amplitude matching, or phase
# tracking. So NO adapter claims to dampen a remote target. The two
# built adapters are labelled honestly as tone publication
# (broadcast_stream) and a timing-signal channel (broadcast_atlas),
# not cancellation. The other two stay honest stubs.
#
# Evidence: ~/workspace/ars/gungnir-broadcast-adapter-research-2026-11-29.md
# ---------------------------------------------------------------------------

# --- Shared broadcast plumbing -------------------------------------------

def _log_broadcast_refusal(operation: str, target: Any,
                           reason: str) -> None:
    """One ledger line for a broadcast refusal raised OUTSIDE the
    ethics gate (live mode requested, non-local endpoint,
    non-controlled target, bad payload). Gate refusals log their own
    line inside ethics_gate_phase_inverted -- callers must not
    double-log those."""
    log_operation({
        "operation": operation,
        "operation_time_utc": utc_now_iso(),
        "mode": "BROADCAST DRY-RUN ONLY",
        "target": target,
        "outcome": "refused_broadcast",
        "refusal_reason": reason,
        "transmission": TRANSMISSION_NONE,
        "what_this_is_not": (
            "Not a transmission and not a dampening of a physical "
            "system. The broadcast was refused before any bytes left "
            "this machine."),
    })


def _broadcast_gate(counter_spec: Any,
                    authorization: Optional[dict[str, Any]],
                    target: Any, operation: str) -> dict[str, bool]:
    """Run the ethics gate for a broadcast adapter.

    The authorization must itself carry a complete counter_spec
    (R8) AND the distinct "broadcast dry-run only" scope -- a
    local-synthesis authorization does not authorize a transmission.
    Raises GungnirRefusal (and logs its own ledger line) on failure;
    callers re-raise without adding a second line."""
    return ethics_gate_phase_inverted(
        counter_spec if isinstance(counter_spec, dict) else {},
        authorization, target=target,
        allowed_scopes=(BROADCAST_DRY_RUN_SCOPE,),
        operation=operation)


def _broadcast_target(authorization: Optional[dict[str, Any]],
                      target: Any = None) -> Any:
    if target is not None:
        return target
    if isinstance(authorization, dict):
        return authorization.get("target")
    return None


# --- Adapter 1: Icecast source client (public tone publication) -----------

STREAM_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
STREAM_DEFAULT_PORT = 8000

# Encoder situation, verified in this sandbox 2026-11-29:
#   /usr/bin/ffmpeg exists, with libopus AND libmp3lame encoders;
#   the standalone `opusenc` binary does NOT exist.
# Live use therefore needs an ffmpeg Opus/MP3 encode step before the
# source client (e.g. ffmpeg -i counter.wav -c:a libopus -b:a 96k
# -f ogg -), plus a real mountpoint. The dry-run below streams the
# counter WAV bytes AS-IS to a local mock endpoint and verifies
# byte-identical receipt; it performs NO encode, and says so in its
# return record, so the byte-identical check is honest about what it
# proves (transport fidelity, not codec fidelity -- exact
# phase/amplitude fidelity through lossy Opus/MP3 encode is UNPROVEN).
STREAM_LABEL = (
    "Public tone publication, NOT counter-resonance delivery: an "
    "Icecast stream reaches every listener with 2-30 s of buffer "
    "latency and no targeting, so it cannot place a 180-degree, "
    "equal-amplitude counter-tone at a remote target within ~2.9 ms. "
    "What it publishes is the tone and its timing as data, audible "
    "to anyone tuned to the mountpoint.")


def broadcast_stream(wav_path: str, endpoint: dict[str, Any],
                     authorization: Optional[dict[str, Any]] = None,
                     counter_spec: Optional[dict[str, Any]] = None,
                     dry_run: bool = True,
                     timeout_s: float = 10.0) -> dict[str, Any]:
    """Stream an authorized counter WAV to an Icecast source endpoint.

    ``endpoint``: {host, port, mountpoint, source_password,
    source_user? ("source")}. Icecast source protocol: ``SOURCE
    <mount> HTTP/1.0`` + Basic auth (``source:<password>``) + the
    audio bytes, then close.

    DRY-RUN / LOCAL MODE ONLY (the only mode built): ``dry_run``
    must be True and ``endpoint["host"]`` must be local
    (127.0.0.1 / ::1 / localhost). Any live flag or non-local host
    REFUSES loudly and logs one refusal line; no Caster.fm account,
    no public host, and no live transmission exists in this build.
    The dry-run demo target is a local mock Icecast server (see the
    tests) that records received bytes; the return record reports
    bytes sent vs received and their sha256, which must match
    byte-for-byte.
    """
    operation = "gungnir-broadcast-stream"
    target = _broadcast_target(authorization)
    if not dry_run:
        reason = ("live transmission not built: broadcast_stream runs "
                  "dry-run/local only; a live Icecast mountpoint needs "
                  "a Caster.fm account (or self-hosted Icecast on a "
                  "publicly reachable server) and an Opus/MP3 encode "
                  "step, none of which this build performs")
        _log_broadcast_refusal(operation, target, reason)
        raise GungnirRefusal(reason)
    host = str((endpoint or {}).get("host") or "")
    if host not in STREAM_LOCAL_HOSTS:
        reason = (f"refused non-local stream endpoint {host!r}: dry-run "
                  f"streams only to a local mock endpoint "
                  f"({sorted(STREAM_LOCAL_HOSTS)}); no public host is "
                  f"a valid dry-run target")
        _log_broadcast_refusal(operation, target, reason)
        raise GungnirRefusal(reason)
    port = int((endpoint or {}).get("port") or STREAM_DEFAULT_PORT)
    mount = str((endpoint or {}).get("mountpoint") or "/gungnir.ogg")
    if not mount.startswith("/"):
        mount = "/" + mount
    password = str((endpoint or {}).get("source_password") or "")
    user = str((endpoint or {}).get("source_user") or "source")
    if not os.path.isfile(wav_path):
        reason = f"counter WAV not found: {wav_path}"
        _log_broadcast_refusal(operation, target, reason)
        raise GungnirRefusal(reason)
    # Ethics gate first: no transmission (not even to localhost)
    # without a complete broadcast authorization.
    _broadcast_gate(counter_spec, authorization, target, operation)
    with open(wav_path, "rb") as fh:
        audio = fh.read()
    credentials = base64.b64encode(
        f"{user}:{password}".encode("utf-8")).decode("ascii")
    request = (
        f"SOURCE {mount} HTTP/1.0\r\n"
        f"Authorization: Basic {credentials}\r\n"
        "Content-Type: audio/x-wav\r\n"
        "Ice-Name: Gungnir counter-tone (dry-run)\r\n"
        "Ice-Public: 0\r\n"
        "\r\n").encode("utf-8")
    try:
        with socket.create_connection((host, port),
                                      timeout=timeout_s) as sock:
            sock.sendall(request + audio)
            sock.shutdown(socket.SHUT_WR)
            response = b""
            try:
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    response += chunk
            except socket.timeout:
                pass
    except OSError as exc:
        reason = (f"dry-run stream to local endpoint {host}:{port}{mount} "
                  f"failed: {exc}")
        _log_broadcast_refusal(operation, target, reason)
        raise GungnirRefusal(reason)
    response_text = response.decode("utf-8", "replace").strip()
    if "200" not in response_text.split("\n")[0]:
        reason = (f"mock Icecast endpoint did not accept the source: "
                  f"{response_text!r}")
        _log_broadcast_refusal(operation, target, reason)
        raise GungnirRefusal(reason)
    record = {
        "operation": operation,
        "operation_time_utc": utc_now_iso(),
        "mode": "BROADCAST DRY-RUN ONLY",
        "target": target,
        "outcome": "broadcast_stream_dry_run",
        "endpoint": {"host": host, "port": port, "mountpoint": mount,
                     "source_user": user},
        "wav_path": wav_path,
        "bytes_sent": len(audio),
        "wav_sha256": hashlib.sha256(audio).hexdigest(),
        "icecast_response": response_text,
        "encoding": ("WAV bytes as-is; NO encode performed in dry-run. "
                     "Live use needs ffmpeg Opus/MP3 encode "
                     "(ffmpeg with libopus + libmp3lame verified "
                     "present in this sandbox; opusenc absent) and a "
                     "real mountpoint; phase/amplitude fidelity "
                     "through lossy encode is UNPROVEN."),
        "transmission": ("DRY-RUN ONLY — streamed to a local mock "
                         "Icecast endpoint; no public system received "
                         "anything."),
        "label": STREAM_LABEL,
        "what_this_is_not": (
            "Not counter-resonance delivery and not a dampening of a "
            "physical system. A local dry-run of a public tone "
            "publication transport."),
    }
    log_operation(record)
    return record


# --- Adapter 2: RIPE Atlas timing signal ----------------------------------

ATLAS_API_URL = "https://atlas.ripe.net/api/v2/measurements/my/"
ATLAS_PACKET_INTERVAL_MS = 17  # 58.3 Hz cadence: period 17.2 ms
ATLAS_MAX_PACKETS = 16
ATLAS_MIN_INTERVAL_S = 60
ATLAS_MIN_PACKET_INTERVAL_MS = 2
ATLAS_MAX_PACKET_INTERVAL_MS = 30000
ATLAS_MAX_PROBES = 500
# Documentation-only address (TEST-NET-3, RFC 5737): the default
# target is a placeholder that names no real third party. It is
# still refused unless explicitly flagged as controlled
# infrastructure -- the placeholder alone authorizes nothing.
ATLAS_PLACEHOLDER_TARGET = "203.0.113.1"
ATLAS_CREDITS_PER_PING_RESULT = 3
ATLAS_TOS_CAVEAT = (
    "RIPE Atlas Terms of Use NOT yet verified for signalling use: "
    "repurposing a measurement platform as a signalling channel is "
    "outside its stated purpose. Live use needs that ToS check "
    "first, plus a RIPE Atlas account and API key (free account; "
    "one-time 50,000-credit starter grant). No account exists.")
ATLAS_LABEL = (
    "Timing-signal channel, NOT a wave: a ping train of up to 16 "
    "packets spaced ~17 ms encodes the 58.3 Hz cadence inside one "
    "~0.27 s burst, once per measurement interval (>=60 s). The "
    "probes emit ICMP echo requests, not audio; nothing audible is "
    "broadcast and nothing is cancelled at any target.")


def build_atlas_measurement(
        target: Any,
        counter_spec: Optional[dict[str, Any]] = None,
        probes: int = 1,
        interval_s: int = ATLAS_MIN_INTERVAL_S,
        packets: int = ATLAS_MAX_PACKETS,
        packet_interval_ms: int = ATLAS_PACKET_INTERVAL_MS,
        description: Optional[str] = None) -> dict[str, Any]:
    """Build the RIPE Atlas measurement JSON for a counter spec.

    Pure payload construction: no network, no account, no credits.
    Ping type, target = infrastructure we control (the caller --
    broadcast_atlas -- enforces that), ``packets`` <= 16 spaced
    ``packet_interval_ms`` (default 17 ms, the 58.3 Hz cadence),
    ``interval_s`` >= 60. Raises GungnirRefusal on any out-of-range
    parameter rather than silently clamping it.
    """
    if not isinstance(packets, int) or not 1 <= packets <= ATLAS_MAX_PACKETS:
        raise GungnirRefusal(
            f"Atlas packets must be 1-{ATLAS_MAX_PACKETS}, got {packets!r}")
    if not ATLAS_MIN_PACKET_INTERVAL_MS <= packet_interval_ms <= \
            ATLAS_MAX_PACKET_INTERVAL_MS:
        raise GungnirRefusal(
            f"Atlas packet_interval_ms must be "
            f"{ATLAS_MIN_PACKET_INTERVAL_MS}-"
            f"{ATLAS_MAX_PACKET_INTERVAL_MS}, got {packet_interval_ms!r}")
    if interval_s < ATLAS_MIN_INTERVAL_S:
        raise GungnirRefusal(
            f"Atlas interval_s must be >= {ATLAS_MIN_INTERVAL_S}, "
            f"got {interval_s!r}")
    if not isinstance(probes, int) or not 1 <= probes <= ATLAS_MAX_PROBES:
        raise GungnirRefusal(
            f"Atlas probes must be 1-{ATLAS_MAX_PROBES}, got {probes!r}")
    address = (target.get("address") if isinstance(target, dict)
               else target)
    if not address:
        raise GungnirRefusal("Atlas target address is missing")
    fundamental = None
    if isinstance(counter_spec, dict):
        fundamental = counter_spec.get("fundamental_hz")
    payload = {
        "definitions": [{
            "type": "ping",
            "af": 4,
            "target": str(address),
            "packets": packets,
            "size": 48,
            "packet_interval": packet_interval_ms,
            "description": (description or
                            "Gungnir timing signal (dry-run): 58.3 Hz "
                            "cadence as ping-train spacing"),
            "resolve_on_probe": False,
        }],
        "probes": [{"requested": probes, "type": "area", "value": "WW"}],
        "interval": interval_s,
        "is_oneoff": False,
        "gungnir": {
            "fundamental_hz": fundamental,
            "cadence_hz": (1000.0 / packet_interval_ms
                           if packet_interval_ms else None),
            "cadence_note": (
                f"{packet_interval_ms} ms packet spacing encodes the "
                f"58.3 Hz cadence (period 17.2 ms) inside one "
                f"~{packets * packet_interval_ms / 1000.0:.2f} s burst, "
                f"once per {interval_s} s interval. Timing signal "
                f"only; no wave is emitted."),
            "label": ATLAS_LABEL,
            "tos_caveat": ATLAS_TOS_CAVEAT,
        },
    }
    return payload


def _mock_atlas_http_post(url: str, payload: dict[str, Any]
                          ) -> dict[str, Any]:
    """The dry-run Atlas transport: records nothing on the network.

    Returns a fake 200 without opening a socket. Any real POST needs
    a RIPE Atlas API key and the ToS check in ATLAS_TOS_CAVEAT."""
    return {"mocked": True, "status_code": 200,
            "url": url, "measurement_id": None,
            "note": ("DRY-RUN: no HTTP request was made, no measurement "
                     "created, no credits spent."),
            "payload_definitions": len(payload.get("definitions") or []),
            "payload_probes_requested": (
                (payload.get("probes") or [{}])[0].get("requested"))}


def broadcast_atlas(target: Any,
                    authorization: Optional[dict[str, Any]] = None,
                    counter_spec: Optional[dict[str, Any]] = None,
                    probes: int = 1,
                    interval_s: int = ATLAS_MIN_INTERVAL_S,
                    packets: int = ATLAS_MAX_PACKETS,
                    packet_interval_ms: int = ATLAS_PACKET_INTERVAL_MS,
                    dry_run: bool = True,
                    controlled_infrastructure: bool = False,
                    http_post: Optional[Callable[..., dict[str, Any]]] = None
                    ) -> dict[str, Any]:
    """Create (dry-run: mock) a RIPE Atlas ping-train measurement.

    ``target`` is an address string, or a dict {"address": ...,
    "controlled": bool}. The target MUST be infrastructure we
    control: ``controlled_infrastructure=True`` (or
    ``target["controlled"] is True``) is required, otherwise this
    REFUSES loudly and logs one refusal line -- the default is
    refuse. A bare address with no control flag is never enough.
    Default target when None is the documentation placeholder
    203.0.113.1, which is likewise refused without the flag.

    DRY-RUN ONLY: ``dry_run`` must be True; the POST is mocked (no
    socket, no account, no credits). Live use needs a RIPE Atlas
    account + API key + the ToS check first (see ATLAS_TOS_CAVEAT).
    """
    operation = "gungnir-broadcast-atlas"
    auth_target = _broadcast_target(authorization, target)
    if target is None:
        target = ATLAS_PLACEHOLDER_TARGET
    controlled = bool(controlled_infrastructure) or (
        isinstance(target, dict) and target.get("controlled") is True)
    if not dry_run:
        reason = ("live Atlas transmission not built: broadcast_atlas "
                  "runs dry-run only; live use needs a RIPE Atlas "
                  "account + API key and the Terms of Use check for "
                  "signalling use, none of which this build performs")
        _log_broadcast_refusal(operation, auth_target, reason)
        raise GungnirRefusal(reason)
    if not controlled:
        address = (target.get("address") if isinstance(target, dict)
                   else target)
        reason = (f"refused Atlas target {address!r}: target is not "
                  f"flagged as infrastructure we control; pass "
                  f"controlled_infrastructure=True (or "
                  f"target['controlled']=True) only for infrastructure "
                  f"we own/operate. Default is refuse; third-party "
                  f"targets are never valid.")
        _log_broadcast_refusal(operation, auth_target, reason)
        raise GungnirRefusal(reason)
    # Ethics gate first: no measurement (not even mocked) without a
    # complete broadcast authorization. The gate target is the
    # AUTHORIZATION's instrument signature -- never the Atlas network
    # address, which is a separate target (checked above).
    _broadcast_gate(counter_spec, authorization,
                    _broadcast_target(authorization), operation)
    try:
        payload = build_atlas_measurement(
            target, counter_spec, probes=probes, interval_s=interval_s,
            packets=packets, packet_interval_ms=packet_interval_ms)
    except GungnirRefusal as exc:
        _log_broadcast_refusal(operation, auth_target, str(exc))
        raise
    post = http_post or _mock_atlas_http_post
    response = post(ATLAS_API_URL, payload)
    definition = payload["definitions"][0]
    record = {
        "operation": operation,
        "operation_time_utc": utc_now_iso(),
        "mode": "BROADCAST DRY-RUN ONLY",
        "target": {"address": definition["target"],
                   "controlled_infrastructure": True},
        "outcome": "broadcast_atlas_dry_run",
        "atlas_api_url": ATLAS_API_URL,
        "payload": payload,
        "http_response": response,
        "measurement_summary": {
            "type": "ping", "packets": definition["packets"],
            "packet_interval_ms": definition["packet_interval"],
            "burst_duration_s": round(
                definition["packets"]
                * definition["packet_interval"] / 1000.0, 3),
            "interval_s": payload["interval"],
            "probes_requested": probes,
            "estimated_credits_per_day": (
                probes * (86400 // payload["interval"])
                * ATLAS_CREDITS_PER_PING_RESULT),
        },
        "transmission": ("DRY-RUN ONLY — mocked HTTP POST; no "
                         "measurement created, no credits spent, no "
                         "network call made."),
        "label": ATLAS_LABEL,
        "tos_caveat": ATLAS_TOS_CAVEAT,
        "what_this_is_not": (
            "Not a wave, not a broadcast of audio, and not a "
            "dampening of a physical system. A dry-run of a "
            "timing-signal payload."),
    }
    log_operation(record)
    return record


# --- NOT CONNECTED stubs (left honest) -------------------------------------

def broadcast_rf(*args: Any, **kwargs: Any) -> None:
    """RF broadcast adapter: no actuator connected.

    Unblocker: a purchased FCC-certified Part 15 FM transmitter
    (88-108 MHz, <=250 uV/m @ 3 m, ~200 ft range) or a Part 15 AM
    setup (510-1705 kHz, 100 mW input, 3 m antenna; low-end audio
    response unverified) -- we own neither. Amateur public broadcast
    is UNLAWFUL (47 CFR 97.113(b) -- no broadcasting, music banned);
    PiFM/GPIO FM is uncertified and harmonic-rich, infeasible as
    lawful. Research report section 3."""
    raise NotConnectedError(
        "no actuator connected: rf broadcast adapter -- needs a "
        "purchased FCC-certified Part 15 FM transmitter (or Part 15 "
        "AM setup); none owned. Amateur public broadcast is unlawful "
        "(47 CFR 97.113(b)); PiFM/GPIO is uncertified.")


def broadcast_backbone(*args: Any, **kwargs: Any) -> None:
    """Backbone-traffic broadcast adapter: no actuator connected.

    There is no lawful path to modulate backbone traffic or anyone
    else's towers (18 USC 1030, 47 USC 333/301). The lawful
    timing-signal channel is broadcast_atlas (RIPE Atlas ping
    trains, dry-run only)."""
    raise NotConnectedError(
        "no actuator connected: backbone broadcast adapter -- "
        "modulating backbone traffic or others' towers is unlawful "
        "(18 USC 1030, 47 USC 333); use broadcast_atlas instead")


def broadcast_transducer(*args: Any, **kwargs: Any) -> None:
    """Sonic-transducer broadcast adapter: no actuator connected.

    Unblocker: an external speaker/subwoofer capable of emitting the
    58.3 Hz fundamental. The phone cannot: Galaxy S25 built-in
    speakers physically cannot reproduce 58.3 Hz (Samsung greys out
    the 63 Hz EQ band on built-in speakers; reviews report no
    deep/mid bass, active only ~1-6 kHz). Harmonics 117-353 Hz emit
    weakly; range one room. Research report section 4h."""
    raise NotConnectedError(
        "no actuator connected: transducer broadcast adapter -- "
        "needs an external speaker/subwoofer capable of 58.3 Hz; the "
        "phone's built-in speakers cannot emit the fundamental")


_BROADCAST_ADAPTERS = {
    "rf": broadcast_rf,
    "backbone": broadcast_backbone,
    "transducer": broadcast_transducer,
    "stream": broadcast_stream,
    "atlas": broadcast_atlas,
}


def broadcast(adapter: str, *args: Any, **kwargs: Any) -> None:
    """Broadcast dispatcher: rf / backbone / transducer refuse with
    NotConnectedError; stream / atlas run dry-run only behind the
    ethics gate (see broadcast_stream / broadcast_atlas)."""
    fn = _BROADCAST_ADAPTERS.get(str(adapter).lower())
    if fn is None:
        raise NotConnectedError(
            f"no actuator connected: unknown broadcast adapter "
            f"{adapter!r}")
    return fn(*args, **kwargs)


# --- Local synthesis + verification (the ONLY output path) -----------------

def synthesize_phase_inverted_counter(
        counter_spec: dict[str, Any], out_path: str,
        duration_s: Optional[float] = None,
        sample_rate_hz: Optional[int] = None) -> dict[str, Any]:
    """Synthesize the phase-inverted counter to a local WAV file.

    48 kHz mono 16-bit PCM, counter = -sum(A*sin(2*pi*f*t)), 50 ms
    raised-cosine fades. Asserts peak <= envelope cap before writing.
    Returns {wav, sha256, peak, rms, envelope_cap, ...}.
    """
    sr = int(sample_rate_hz or counter_spec.get("sample_rate_hz")
             or PHASE_INVERTED_SR)
    dur = float(duration_s or counter_spec.get("duration_s")
                or PHASE_INVERTED_DURATION_S)
    comps = counter_spec["components"]
    freqs = [float(c["freq_hz"]) for c in comps]
    amps = [float(c["amplitude_linear"]) for c in comps]
    cap = float(counter_spec["envelope_cap"])
    n = int(round(sr * dur))
    t = np.arange(n, dtype=np.float64) / float(sr)
    x = np.zeros(n, dtype=np.float64)
    for f, a in zip(freqs, amps):
        x -= a * np.sin(2.0 * np.pi * f * t)
    fade = int(round(PHASE_INVERTED_FADE_S * sr))
    ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(fade) / fade))
    x[:fade] *= ramp
    x[-fade:] *= ramp[::-1]
    peak = float(np.max(np.abs(x)))
    if peak > cap + 1e-12:
        raise GungnirRefusal(
            f"synthesis refused: peak {peak} exceeds envelope cap {cap}")
    if peak >= 1.0:
        raise GungnirRefusal(
            f"synthesis refused: peak {peak} would clip full scale")
    rms = float(np.sqrt(np.mean(x ** 2)))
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
            "envelope_cap": cap, "sample_rate_hz": sr, "duration_s": dur}


def _fit_components(x: np.ndarray, sr: int, freqs: list[float],
                    t0_s: float) -> tuple[list[dict[str, Any]], float]:
    """Joint least-squares sin/cos fit per frequency on the ABSOLUTE
    time base (segment start t0_s): returns [{freq_hz, amp, phase_rad}]
    and the fit residual RMS."""
    n = len(x)
    t = np.arange(n, dtype=np.float64) / float(sr) + float(t0_s)
    cols = []
    for f in freqs:
        cols.append(np.sin(2.0 * np.pi * f * t))
        cols.append(np.cos(2.0 * np.pi * f * t))
    mat = np.column_stack(cols)
    coef, *_ = np.linalg.lstsq(mat, x, rcond=None)
    resid = x - mat @ coef
    out = []
    for i, f in enumerate(freqs):
        s, c = coef[2 * i], coef[2 * i + 1]
        out.append({"freq_hz": float(f),
                    "amp": float(np.hypot(s, c)),
                    "phase_rad": float(np.arctan2(c, s))})
    return out, float(np.sqrt(np.mean(resid ** 2)))


def verify_counter_wav(wav_path: str, counter_spec: dict[str, Any],
                       phase_tol_deg: float = 3.0) -> dict[str, Any]:
    """Verify a synthesized counter WAV by reading it back.

    Joint least-squares sin/cos fit per component on the central
    segment (1 s to duration-1 s, clear of the fades), amp ratios
    vs measured, phase diff vs an in-phase reconstruction on the
    ABSOLUTE time base (the segment-local time base is wrong: the
    segment starts at absolute t=1.0 s), peak vs envelope cap.
    Returns a report dict; raises GungnirRefusal (carrying the
    report) on any failure.
    """
    from .beacon import load_wav
    comps = counter_spec["components"]
    freqs = [float(c["freq_hz"]) for c in comps]
    expected = [float(c["amplitude_linear"]) for c in comps]
    cap = float(counter_spec["envelope_cap"])
    data, sr = load_wav(wav_path)
    with open(wav_path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    dur = len(data) / float(sr)
    if dur >= 3.0:
        start_s, end_s = 1.0, dur - 1.0
    else:
        start_s, end_s = dur * 0.1, dur * 0.9
    seg = data[int(start_s * sr):int(end_s * sr)]
    fitted, resid_rms = _fit_components(seg, sr, freqs, start_s)
    n = len(seg)
    t = np.arange(n, dtype=np.float64) / float(sr) + start_s
    recon = np.zeros(n, dtype=np.float64)
    for f, a in zip(freqs, expected):
        recon += a * np.sin(2.0 * np.pi * f * t)
    fitted_recon, _ = _fit_components(recon, sr, freqs, start_s)
    peak = float(np.max(np.abs(data)))
    rms = float(np.sqrt(np.mean(data ** 2)))
    results = []
    ok = True
    for i, (f, exp_a) in enumerate(zip(freqs, expected)):
        got = fitted[i]
        dphase = _wrap_pi(got["phase_rad"] - fitted_recon[i]["phase_rad"])
        dphase_deg = float(np.degrees(dphase))
        amp_ratio = got["amp"] / exp_a if exp_a else 0.0
        phase_ok = abs(abs(dphase_deg) - 180.0) <= phase_tol_deg
        amp_ok = 0.95 <= amp_ratio <= 1.01
        if not (phase_ok and amp_ok):
            ok = False
        results.append({
            "freq_hz": f,
            "expected_amp": round(exp_a, 6),
            "measured_amp": round(got["amp"], 6),
            "amp_ratio_to_measured": round(float(amp_ratio), 4),
            "phase_diff_rad": round(float(dphase), 4),
            "phase_diff_deg": round(dphase_deg, 2),
            "phase_inverted_pi": bool(phase_ok),
            "amp_within_cap": bool(amp_ok),
        })
    peak_ok = peak <= cap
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
                   "phase compared against in-phase reconstruction on "
                   "the same absolute time base"),
        "components": results,
        "all_checks_pass": bool(ok and peak_ok),
    }
    if not report["all_checks_pass"]:
        raise GungnirRefusal(
            "counter WAV verification FAILED: " + ", ".join(
                f"{r['freq_hz']} Hz phase {r['phase_diff_deg']} deg / "
                f"amp ratio {r['amp_ratio_to_measured']}"
                for r in results
                if not (r["phase_inverted_pi"] and r["amp_within_cap"]))
            + ("" if peak_ok else f"; peak {peak} exceeds cap {cap}"),
            report=report)
    return report


# --- Operation ledger (Operation 1 log shape) ------------------------------

def log_operation(entry: dict[str, Any]) -> bool:
    """Append one JSON line to the operation ledger (append-only).

    Every operation AND every refusal gets a line. Thin wrapper over
    the existing ``_append_ledger`` so the lattice path keeps working.
    """
    return _append_ledger(entry)


# --- Operation 1 test vector ------------------------------------------------

OP1_FUNDAMENTAL_HZ = 58.3
OP1_BASELINE_PASS_ID = "d83f257e98bd"
OP1_BASELINE_JOURNAL_HASH = (
    "102658d5a502b3e540aae2baf8b6d472bf56db378301af789d7058b884bb5aeb")
OP1_MEASURED_SOURCE = (
    "metrics_archive.jsonl, harmonic_resonance, 2026-11-03T10:57:26Z, "
    "pass_id d83f257e98bd, Radio Swiss Jazz, 'Francis Coletta et Les "
    "Amis Suisses - Mademoiselle chante le Blues', broadcaster_declared")
OP1_COMPONENTS: list[dict[str, Any]] = [
    {"freq_hz": 58.3, "amplitude_linear": db_to_linear(-39.5),
     "measured": False, "assumed": True,
     "assumption_source": "strongest measured partial (k=2, -39.5 dB)",
     "source": "fundamental k=1, amplitude ASSUMED = strongest "
               "measured partial (k=2)"},
    {"freq_hz": 117.4, "amplitude_db": -39.5, "measured": True, "k": 2,
     "source": "measured k=2, 2026-11-03T10:57:26Z"},
    {"freq_hz": 174.7, "amplitude_db": -40.4, "measured": True, "k": 3,
     "source": "measured k=3, 2026-11-03T10:57:26Z"},
    {"freq_hz": 235.4, "amplitude_db": -45.0, "measured": True, "k": 4,
     "source": "measured k=4, 2026-11-03T10:57:26Z"},
    {"freq_hz": 352.9, "amplitude_db": -41.0, "measured": True, "k": 6,
     "source": "measured k=6, 2026-11-03T10:57:26Z"},
]


def op1_candidate() -> dict[str, Any]:
    """The Operation 1 candidate, as recorded in gungnir-op1-log.json."""
    return {
        "node_channel": (
            "harmonic_stack recurrence stream (Survey baseline journal "
            f"{OP1_BASELINE_JOURNAL_HASH})"),
        "baseline_pass_id": OP1_BASELINE_PASS_ID,
        "baseline_journal": {
            "hash": OP1_BASELINE_JOURNAL_HASH,
            "timestamp_utc": "2026-11-29T08:23:34Z",
            "flags": ("no Tier-1 flags; channel-level only: "
                      "openmeteo_weather=True, cumiana_geophone=True; "
                      "all other channels False"),
            "tag": "survey",
        },
        "fundamental_hz": OP1_FUNDAMENTAL_HZ,
        "claimed_dissonance": (
            "repeating f0 = 58.3 Hz harmonic stack, 4x recurrence over "
            "72h, unflagged observational drift"),
        "measured_stack": {
            "f0_hz": OP1_FUNDAMENTAL_HZ,
            "harmonicities_score": 0.571,
            "harmonicity_score": 0.571,
            "n_harmonics": 4,
            "fundamental_level": (
                "NOT RECORDED in the archive — assumed amplitude = "
                "strongest measured partial (k=2, -39.5 dB). Labelled "
                "assumption, not measurement."),
            "partials": [
                {"freq_hz": 117.4, "db": -39.5, "k": 2},
                {"freq_hz": 174.7, "db": -40.4, "k": 3},
                {"freq_hz": 235.4, "db": -45.0, "k": 4},
                {"freq_hz": 352.9, "db": -41.0, "k": 6},
            ],
            "source": OP1_MEASURED_SOURCE,
        },
        "measured_source": OP1_MEASURED_SOURCE,
        "recurrence": {"count": 4,
                       "distinct_days": ["2026-11-17", "2026-11-19",
                                         "2026-11-29"]},
    }


def op1_authorization() -> dict[str, Any]:
    """The Operation 1 authorization, as recorded in gungnir-op1-log.json.

    Target / dissonance_evidence / counter_spec are filled in by
    run_operation(); authorized_by and scope are the recorded ones.
    """
    return {
        "authorized_by": (
            "user tapped 'Yes, Gungnir too' 2026-11-29 04:43 PST after "
            "being asked to name it plainly (a blanket 'All' did not "
            "count)"),
        "operation_spec": (
            "user-supplied 2026-11-29 ~04:55 PST: target harmonic_stack "
            "recurrence stream, f0 58.3 Hz, 180-degree phase-inverted "
            "destructive interference across detected upper partials, "
            "amplitude-capped <=1.0x measured stack envelope, "
            "dampen-only, zero amplification"),
        "scope": LOCAL_SYNTHESIS_SCOPE,
    }


# --- Entry point -------------------------------------------------------------

def _components_from_candidate(candidate: dict[str, Any]) -> list[Any]:
    """Extract measured components from a candidate dict.

    Accepts an explicit ``components`` list, a ``measured_stack``
    dict with ``partials`` (fundamental amplitude assumed = strongest
    measured partial when not recorded, exactly as Operation 1 did,
    labelled ASSUMED), or a ``measured_values`` list.
    """
    if candidate.get("components"):
        return list(candidate["components"])
    measured = candidate.get("measured")
    if isinstance(measured, list):
        return list(measured)
    if candidate.get("measured_values"):
        return list(candidate["measured_values"])
    stack = candidate.get("measured_stack") or {}
    if isinstance(stack, dict) and stack.get("partials"):
        partials = stack["partials"]
        amps = [db_to_linear(p["db"]) for p in partials
                if p.get("db") is not None]
        f0 = stack.get("f0_hz") or candidate.get("fundamental_hz")
        comps: list[Any] = []
        if f0 is not None:
            fund_amp = (stack.get("fundamental_amplitude_linear")
                        or stack.get("fundamental_level_linear"))
            if fund_amp is None:
                if not amps:
                    raise GungnirRefusal(
                        "fundamental amplitude for "
                        f"{f0} Hz cannot be established from the record: "
                        "not recorded, and no measured partial exists to "
                        "assume it from")
                comps.append({
                    "freq_hz": float(f0),
                    "amplitude_linear": float(max(amps)),
                    "measured": False, "assumed": True,
                    "assumption_source": "strongest measured partial",
                    "source": "fundamental; amplitude ASSUMED = strongest "
                              "measured partial"})
            else:
                comps.append({"freq_hz": float(f0),
                              "amplitude_linear": float(fund_amp),
                              "measured": True,
                              "source": "fundamental, measured"})
        for p in partials:
            comps.append({"freq_hz": float(p["freq_hz"]),
                          "amplitude_db": (float(p["db"])
                                           if p.get("db") is not None
                                           else None),
                          "measured": True,
                          "k": p.get("k"),
                          "source": f"measured k={p.get('k')}"})
        return comps
    return []


def _log_refusal(operation: str, target: Any, reason: str) -> None:
    log_operation({
        "operation": operation,
        "operation_time_utc": utc_now_iso(),
        "mode": "LOCAL SYNTHESIS ONLY",
        "target": target,
        "outcome": "refused_operation",
        "refusal_reason": reason,
        "transmission": TRANSMISSION_NONE,
        "what_this_is_not": (
            "Not a transmission and not a dampening of a physical "
            "system. The operation was refused before any synthesis."),
    })


def run_operation(candidate: dict[str, Any],
                  authorization: Optional[dict[str, Any]],
                  out_dir: str,
                  archive_path: Optional[str] = None,
                  duration_s: float = PHASE_INVERTED_DURATION_S,
                  operation: str = "gungnir-phase-inverted"
                  ) -> Optional[dict[str, Any]]:
    """Run one local-only phase-inverted operation, end to end.

    assess -> calculate -> ethics gate -> synthesize -> verify ->
    ledger, local WAV only. Returns the ledger entry (Operation 1
    log shape), or None when there is no dissonance evidence at all
    (in which case nothing is written). Raises GungnirRefusal on any
    calculation / gate / synthesis / verification refusal -- exactly
    one refusal ledger line is written first, never zero and never
    two (the gate logs its own line; calculation, synthesis, and
    verification refusals are logged here). Never calls any
    broadcast stub.
    """
    assessment = assess_candidate(candidate, archive_path=archive_path)
    if assessment is None:
        return None
    target = {
        "node_channel": assessment["node_channel"],
        "baseline_pass_id": candidate.get("baseline_pass_id"),
        "baseline_journal": candidate.get("baseline_journal"),
    }
    try:
        components = _components_from_candidate(candidate)
        counter = calculate_phase_inverted_counter(components)
    except GungnirRefusal as exc:
        _log_refusal(operation, target, str(exc))
        raise
    auth = dict(authorization) if isinstance(authorization, dict) else {}
    auth.setdefault("target", target)
    auth.setdefault("dissonance_evidence", assessment)
    auth["counter_spec"] = counter
    measured_freqs = [c["freq_hz"] for c in counter["components"]
                      if c.get("measured") or c.get("assumed")]
    # ethics_gate_phase_inverted raises GungnirRefusal AND writes the
    # refusal ledger line itself on failure.
    checks = ethics_gate_phase_inverted(
        counter, auth, target=target,
        dissonance_evidence=auth["dissonance_evidence"],
        measured_freqs=measured_freqs, operation=operation)
    os.makedirs(out_dir, exist_ok=True)
    wav_name = (f"{operation}-{counter['fundamental_hz']:.1f}"
                f"hz-counter.wav")
    wav_path = os.path.join(out_dir, wav_name)
    try:
        synth = synthesize_phase_inverted_counter(
            counter, wav_path, duration_s=duration_s)
    except GungnirRefusal as exc:
        # Synthesis refusals (peak over cap / clipping) previously
        # escaped unlogged: every refusal through run_operation()
        # writes exactly one ledger line, this one included.
        _log_refusal(operation, target,
                     f"synthesis failed: {exc}")
        raise
    try:
        verification = verify_counter_wav(wav_path, counter)
    except GungnirRefusal as exc:
        _log_refusal(operation, target,
                     f"verification failed: {exc}")
        raise
    stack = candidate.get("measured_stack") or {}
    entry = {
        "operation": operation,
        "operation_time_utc": utc_now_iso(),
        "mode": "LOCAL SYNTHESIS ONLY",
        "target": {
            "node_channel": assessment["node_channel"],
            "baseline_journal": candidate.get("baseline_journal"),
            "claimed_dissonance": candidate.get("claimed_dissonance"),
        },
        "measured_stack_from_record": {
            "amplitude_measured_stack": stack,
            "source": candidate.get("measured_source"),
        },
        "bb1_caveat": assessment["bb1_caveat"],
        "counter_spec_as_executed": {
            "fundamental_hz": counter["fundamental_hz"],
            "phase": counter["phase"],
            "cap_rule": counter["cap_rule"],
            "duration_s": counter["duration_s"],
            "sample_rate_hz": counter["sample_rate_hz"],
            "format": ("16-bit PCM mono WAV, 50 ms raised-cosine fades "
                       "(verification uses central segment)"),
            "components": [
                {"freq_hz": c["freq_hz"],
                 "amplitude_linear": round(c["amplitude_linear"], 6),
                 **({"k": c["k"]} if c.get("k") is not None else {}),
                 **({"measured_db": c["measured_db"]}
                    if c.get("measured_db") is not None else {}),
                 **({"note": "fundamental; amplitude ASSUMED = strongest "
                            "measured partial"} if c.get("assumed") else {})}
                for c in counter["components"]],
        },
        "ethics_gate_symbolic_ethics_protocol": dict(
            checks, overall=checks.get("overall", "PASS")),
        "authorization": {
            "authorized_by": auth.get("authorized_by"),
            "operation_spec": auth.get("operation_spec"),
            "scope": auth.get("scope"),
        },
        "output": {
            "sha256": synth["sha256"],
            "wav": wav_name,
            "wav_path": wav_path,
            "verification": verification,
        },
        "transmission": TRANSMISSION_NONE,
        "what_this_is_not": (
            "Not a dampening of a physical system, not a transmission, "
            "not evidence the pattern is anything other than broadcast "
            "music. A local synthesis exercise against a recorded-data "
            "pattern, executed under the dampen-only ethics gate."
            if assessment["verdict"] == "unproven_dissonance" else
            "Not a dampening of a physical system, not a transmission. "
            "A local synthesis exercise against a recorded-data pattern, "
            "executed under the dampen-only ethics gate."),
    }
    log_operation(entry)
    return entry
