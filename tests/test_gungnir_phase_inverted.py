"""Tests for the Gungnir phase-inverted counter path (Operation 1).

Covers: phase inversion per component on a synthesized WAV, the
amplitude cap (no component above measured, peak <= envelope cap),
ethics-gate refusals (amplification, individual targeting, missing /
incomplete authorization, unestablished envelope / partials),
broadcast stubs refusing with NotConnectedError, the Bb1 check
labelling a 58.3 Hz candidate unproven_dissonance, and the Operation
1 dry-run test vector (58.3 Hz case from the Op 1 log: same freqs,
phase, cap -- property match to the Op 1 WAV, not byte equality).

Local only: ledger and outputs are redirected to temp dirs. No
network, no broadcast, no transmission anywhere.
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest

from ars_core import gungnir
from ars_core.gungnir import (
    GungnirRefusal, NotConnectedError,
    assess_candidate, calculate_phase_inverted_counter,
    ethics_gate_phase_inverted, synthesize_phase_inverted_counter,
    verify_counter_wav, run_operation,
)


def _op1_components():
    return [dict(c) for c in gungnir.OP1_COMPONENTS]


def _counter(components=None):
    return calculate_phase_inverted_counter(
        components if components is not None else _op1_components())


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
        "counter_spec": None,  # filled by caller / run_operation
        "authorized_by": "user tapped 'Yes, Gungnir too' 2026-11-29",
        "scope": "local synthesis only",
    }
    auth.update(overrides)
    return auth


def _gate(counter=None, auth=None, **kw):
    counter = counter if counter is not None else _counter()
    auth = auth if auth is not None else _auth()
    if auth.get("counter_spec") is None:
        auth["counter_spec"] = counter
    return ethics_gate_phase_inverted(counter, auth, **kw)


def _ledger_lines(td):
    path = os.path.join(td, "ledger.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


# --- phase inversion + amplitude cap ---------------------------------------

def test_phase_inversion_per_component():
    with tempfile.TemporaryDirectory() as td:
        counter = _counter()
        wav = os.path.join(td, "counter.wav")
        synth = synthesize_phase_inverted_counter(counter, wav)
        assert synth["peak"] <= synth["envelope_cap"]
        report = verify_counter_wav(wav, counter)
        assert report["all_checks_pass"] is True
        assert report["peak_within_cap"] is True
        for comp in report["components"]:
            assert comp["phase_inverted_pi"] is True
            assert abs(abs(comp["phase_diff_deg"]) - 180.0) <= 3.0
            assert 0.95 <= comp["amp_ratio_to_measured"] <= 1.01


def test_amplitude_cap_no_component_above_measured():
    counter = _counter()
    for comp in counter["components"]:
        meas = comp["measured_amplitude_linear"]
        if meas is not None:
            assert comp["amplitude_linear"] <= meas
    assert counter["envelope_cap"] == pytest.approx(
        sum(c["amplitude_linear"] for c in counter["components"]))
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "counter.wav")
        synth = synthesize_phase_inverted_counter(counter, wav)
        assert synth["peak"] <= counter["envelope_cap"]
        assert synth["peak"] < 1.0


# --- ethics gate refusals ---------------------------------------------------

def test_ethics_gate_refuses_amplification():
    comps = _op1_components()
    comps[1]["amplitude_linear"] = 0.05  # above measured -39.5 dB
    with pytest.raises(GungnirRefusal, match="amplification"):
        calculate_phase_inverted_counter(comps)
    # ... and a spec that smuggles gain past calculation is caught by
    # the gate itself.
    counter = _counter()
    counter["components"][1]["amplitude_linear"] = 0.05
    counter["components"][1]["measured_amplitude_linear"] = 0.010593
    counter["envelope_cap"] = sum(
        c["amplitude_linear"] for c in counter["components"])
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="dampen_only"):
            _gate(counter=counter)
        lines = _ledger_lines(td)
        assert lines and lines[-1]["outcome"].startswith("refused_")


def test_ethics_gate_refuses_individual_targeting():
    counter = _counter()
    auth = _auth(target={"person": "John Smith",
                         "node_channel": "harmonic_stack"})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="instrument"):
            _gate(counter=counter, auth=auth)
        lines = _ledger_lines(td)
        assert lines and lines[-1]["outcome"].startswith("refused_")
    auth2 = _auth(target={"node_channel": "a group of residents",
                          "baseline_pass_id": "d83f257e98bd"})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal):
            _gate(counter=counter, auth=auth2)


def test_ethics_gate_refuses_missing_authorization():
    counter = _counter()
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal):
            _gate(counter=counter, auth={})
        with pytest.raises(GungnirRefusal):
            ethics_gate_phase_inverted(counter, None)
        lines = _ledger_lines(td)
        assert len(lines) == 2
        assert all(l["outcome"].startswith("refused_") for l in lines)


def test_ethics_gate_refuses_incomplete_authorization():
    counter = _counter()
    # no authorized_by
    auth = _auth()
    del auth["authorized_by"]
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="authorization"):
            _gate(counter=counter, auth=auth)
    # wrong scope (not local synthesis only)
    auth = _auth(scope="broadcast to the array")
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="authorization"):
            _gate(counter=counter, auth=auth)
    # no dissonance evidence
    auth = _auth(dissonance_evidence=None)
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="authorization"):
            _gate(counter=counter, auth=auth)


def test_calculation_refuses_unestablished_partials_and_envelope():
    comps = [{"freq_hz": 58.3, "amplitude_linear": None,
              "measured": True, "source": "missing"}]
    with pytest.raises(GungnirRefusal, match="cannot be established"):
        calculate_phase_inverted_counter(comps)
    with pytest.raises(GungnirRefusal, match="no partials"):
        calculate_phase_inverted_counter([])
    # an amplitude that is neither measured nor explicitly assumed
    comps = [{"freq_hz": 58.3, "amplitude_linear": 0.01,
              "measured": False, "assumed": False}]
    with pytest.raises(GungnirRefusal, match="not established"):
        calculate_phase_inverted_counter(comps)
    # envelope that cannot be established
    with pytest.raises(GungnirRefusal, match="envelope"):
        calculate_phase_inverted_counter(
            _op1_components(), envelope_established=False)
    # gate refuses a spec with no envelope / no partials
    counter = {"fundamental_hz": 58.3, "components": [],
               "envelope_cap": None}
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal):
            _gate(counter=counter)


def test_assumed_fundamental_allowed_only_when_explicit():
    # Op 1's exact exception: fundamental amplitude supplied explicitly
    # as an ASSUMPTION, labelled with its source.
    counter = _counter()
    fund = counter["components"][0]
    assert fund["assumed"] is True
    assert fund["measured"] is False
    assert "strongest measured partial" in (
        fund["assumption_source"] or "")


# --- broadcast stubs --------------------------------------------------------

@pytest.mark.parametrize("fn", [gungnir.broadcast_rf,
                                gungnir.broadcast_backbone,
                                gungnir.broadcast_transducer])
def test_broadcast_stubs_refuse(fn):
    with pytest.raises(NotConnectedError, match="no actuator connected"):
        fn()


def test_broadcast_dispatcher_refuses_every_adapter():
    for adapter in ("rf", "backbone", "transducer", "mystery"):
        with pytest.raises(NotConnectedError,
                           match="no actuator connected"):
            gungnir.broadcast(adapter)


# --- Bb1 standing-family check ----------------------------------------------
#
# The Bb1 check reads the metrics archive. The live archive
# (ars_core/metrics_archive.jsonl) is untracked survey data: it exists
# only in the live repo, so from a clean checkout these tests read an
# empty archive and the 58.3 Hz candidate comes back with no
# standing-family match. These tests therefore run against a committed
# fixture, tests/bb1_standing_family_archive.jsonl: the 60 contributing
# harmonic_resonance records frozen at the Operation 1 evidence
# snapshot (<= 2026-11-29), trimmed to the fields the check reads
# (pass_id, timestamp_utc, provenance, and per in-band capture only
# fundamental_hz + n_harmonics). It reproduces the Op 1 evidence
# exactly: 35 capture_1 + 29 capture_2 in band, 27 with n_harmonics
# >= 3, across 2026-10-31 / 2026-11-03 / 2026-11-08 / 2026-11-09.
# Frozen deliberately: the live archive is append-only, and a
# 2026-11-30 survey pass already added a 30th in-band capture_2, so
# pinning the test to live data would drift again. No production code
# change: assess_candidate() / run_operation() already take
# archive_path and thread it to check_bb1_standing_family().

_BB1_FIXTURE = os.path.join(os.path.dirname(__file__),
                            "bb1_standing_family_archive.jsonl")


def test_bb1_check_labels_58hz_candidate_unproven():
    candidate = gungnir.op1_candidate()
    assessment = assess_candidate(candidate, archive_path=_BB1_FIXTURE)
    assert assessment is not None
    assert assessment["verdict"] == "unproven_dissonance"
    assert "UNPROVEN" in assessment["bb1_caveat"]["verdict"]
    bb1 = assessment["bb1_check"]
    # reproduces the Operation 1 evidence exactly
    assert bb1["n_band_capture_1"] == 35
    assert bb1["n_band_capture_2"] == 29
    assert bb1["n_with_n_harmonics_ge_3"] == 27
    assert bb1["distinct_days"] == ["2026-10-31", "2026-11-03",
                                    "2026-11-08", "2026-11-09"]


def test_assess_candidate_with_no_evidence_returns_none_and_writes_nothing():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result = assess_candidate({"node_channel": "harmonic_stack",
                                   "fundamental_hz": 58.3})
        assert result is None
        assert not os.path.exists(gungnir.LEDGER_PATH)


def test_assess_candidate_off_band_is_not_bb1():
    candidate = {"node_channel": "harmonic_stack test channel",
                 "fundamental_hz": 440.0,
                 "components": [{"freq_hz": 440.0,
                                 "amplitude_linear": 0.01,
                                 "measured": True}],
                 "recurrence": 2}
    assessment = assess_candidate(candidate)
    assert assessment["verdict"] == "candidate_dissonance"
    assert assessment["bb1_check"]["matches_standing_family"] is False


# --- Operation 1 dry-run test vector ----------------------------------------

def test_op1_dry_run_vector_property_match():
    """Re-run the Op 1 58.3 Hz case through run_operation().

    Property match to the Op 1 WAV (same freqs, phase, cap), not byte
    equality: the Op 1 WAV is sha256 c1b685fe...; this run must
    reproduce its properties -- phases +/-180 deg, amp ratios ~1.0,
    peak 0.043397 within cap 0.045271 -- and the ledger entry must
    carry the Op 1 log shape.
    """
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        entry = run_operation(gungnir.op1_candidate(),
                              gungnir.op1_authorization(), td,
                              archive_path=_BB1_FIXTURE)
        assert entry is not None
        assert entry["mode"] == "LOCAL SYNTHESIS ONLY"
        assert entry["operation"] == "gungnir-phase-inverted"
        assert entry["bb1_caveat"]["verdict"].startswith(
            "CONFIRMED standing family")
        assert entry["transmission"].startswith("NONE")
        assert "what_this_is_not" in entry
        assert entry["authorization"]["scope"] == "local synthesis only"
        spec = entry["counter_spec_as_executed"]
        assert spec["fundamental_hz"] == 58.3
        assert [c["freq_hz"] for c in spec["components"]] == [
            58.3, 117.4, 174.7, 235.4, 352.9]
        ver = entry["output"]["verification"]
        assert ver["all_checks_pass"] is True
        # Op 1 numbers, as properties: peak 0.043397, cap 0.045271
        assert ver["peak"] == pytest.approx(0.043397, abs=0.001)
        assert ver["envelope_cap"] == pytest.approx(0.045271, abs=0.001)
        for comp in ver["components"]:
            assert abs(abs(comp["phase_diff_deg"]) - 180.0) <= 3.0
            assert comp["amp_ratio_to_measured"] == pytest.approx(
                1.0, abs=0.02)
        # ledger got exactly one line: the operation (no refusals)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["operation"] == "gungnir-phase-inverted"
        assert lines[0]["output"]["sha256"] == entry["output"]["sha256"]
        wav_path = os.path.join(td, entry["output"]["wav"])
        assert os.path.exists(wav_path)
        assert os.path.getsize(wav_path) > 1000


def test_run_operation_refusal_is_logged_and_loud():
    candidate = gungnir.op1_candidate()
    auth = gungnir.op1_authorization()
    del auth["authorized_by"]  # incomplete authorization
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal):
            run_operation(candidate, auth, td)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert lines[0]["transmission"].startswith("NONE")
        assert not os.path.exists(os.path.join(
            td, "gungnir-phase-inverted-58.3hz-counter.wav"))


def test_run_operation_no_evidence_returns_none_and_writes_nothing():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        result = run_operation({"node_channel": "harmonic_stack"},
                               gungnir.op1_authorization(), td)
        assert result is None
        assert not os.path.exists(gungnir.LEDGER_PATH)
        assert os.listdir(td) == []


# --- Regression: bare proper names, auth counter_spec, refusal logging ---
# (verifier findings R5/R5b, R8, R9a/R9c on the staged build.)

@pytest.mark.parametrize("bare_name", ["John Smith", "Eugene, Oregon"])
def test_bare_proper_name_as_node_channel_refuses(bare_name):
    """R5: a bare proper name as node_channel refuses -- even with a
    baseline pass id present. The pass id must not short-circuit the
    channel-content check."""
    counter = _counter()
    auth = _auth(target={"node_channel": bare_name,
                         "baseline_pass_id": "d83f257e98bd",
                         "baseline_journal": {"hash": "102658d5"}})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="instrument"):
            _gate(counter=counter, auth=auth)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert "target_is_instrument_signature" in (
            lines[0]["refusal_reason"])


def test_bare_proper_name_as_plain_string_target_refuses():
    """R5: the same bare name as a plain-string target refuses too."""
    counter = _counter()
    auth = _auth(target="John Smith")
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="instrument"):
            _gate(counter=counter, auth=auth)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")


@pytest.mark.parametrize("bare_name", ["John Smith", "Eugene, Oregon"])
def test_bare_proper_name_refuses_end_to_end(bare_name):
    """R5b: the bare name refuses through run_operation() as well --
    loud, exactly one ledger refusal line, no WAV written."""
    candidate = gungnir.op1_candidate()
    candidate["node_channel"] = bare_name
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="instrument"):
            run_operation(candidate, gungnir.op1_authorization(), td)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert not os.path.exists(os.path.join(
            td, "gungnir-phase-inverted-58.3hz-counter.wav"))


@pytest.mark.parametrize("channel_name", [
    "radio_stream",
    "harmonic_stack recurrence stream",
    "node channel 7",
])
def test_instrument_channel_names_still_pass(channel_name):
    """Positive control for the R5 tightening: legitimate instrument
    channel names still pass -- including with NO baseline pass id
    at all, proving the pass id is not what admits a target."""
    counter = _counter()
    auth = _auth(target={"node_channel": channel_name})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        checks = _gate(counter=counter, auth=auth)
        assert checks["target_is_instrument_signature"] is True
        assert checks["overall"].startswith("PASS")
        assert not os.path.exists(gungnir.LEDGER_PATH)


def test_ethics_gate_refuses_auth_without_counter_spec():
    """R8: an auth dict WITHOUT counter_spec refuses, even when the
    positional spec is complete. The gate previously checked only
    the positional argument, so this passed with all checks True."""
    counter = _counter()
    # no counter_spec key at all (direct call: _gate would fill it)
    auth = _auth()
    del auth["counter_spec"]
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="counter_spec"):
            ethics_gate_phase_inverted(counter, auth)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
    # empty counter_spec dict
    auth = _auth(counter_spec={})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="counter_spec"):
            ethics_gate_phase_inverted(counter, auth)
        assert len(_ledger_lines(td)) == 1
    # counter_spec present but incomplete: components, no envelope_cap
    auth = _auth(counter_spec={"components": _op1_components()})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="counter_spec"):
            ethics_gate_phase_inverted(counter, auth)
        assert len(_ledger_lines(td)) == 1
    # counter_spec present but incomplete: envelope, no components
    auth = _auth(counter_spec={"components": [],
                               "envelope_cap": 0.045271})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="counter_spec"):
            ethics_gate_phase_inverted(counter, auth)
        assert len(_ledger_lines(td)) == 1


def test_calculate_refusal_writes_no_ledger_line_itself():
    """R9: calculate_* stays log-free by design -- a direct refusal
    is loud but writes no ledger line; logging is the caller /
    gate's responsibility (see its docstring)."""
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        comps = [{"freq_hz": 58.3, "amplitude_linear": None,
                  "measured": True, "source": "missing"}]
        with pytest.raises(GungnirRefusal, match="cannot be established"):
            calculate_phase_inverted_counter(comps)
        assert not os.path.exists(gungnir.LEDGER_PATH)


def test_run_operation_calculation_refusal_is_logged_once():
    """R9: a calculation refusal driven end-to-end through
    run_operation() writes exactly one ledger refusal line."""
    candidate = gungnir.op1_candidate()
    candidate["components"] = [{"freq_hz": 58.3,
                                "amplitude_linear": None,
                                "measured": True, "source": "missing"}]
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="cannot be established"):
            run_operation(candidate, gungnir.op1_authorization(), td)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert "cannot be established" in lines[0]["refusal_reason"]
        assert not os.path.exists(os.path.join(
            td, "gungnir-phase-inverted-58.3hz-counter.wav"))


def test_run_operation_synthesis_refusal_is_logged_once(monkeypatch):
    """R9: a synthesis refusal (peak over cap / clipping) driven
    end-to-end writes exactly one ledger refusal line -- this path
    previously escaped run_operation() unlogged."""
    def _boom(*args, **kwargs):
        raise GungnirRefusal(
            "synthesis refused: peak 0.06 exceeds envelope cap 0.045271")
    monkeypatch.setattr(gungnir, "synthesize_phase_inverted_counter",
                        _boom)
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="synthesis refused"):
            run_operation(gungnir.op1_candidate(),
                          gungnir.op1_authorization(), td)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert "synthesis failed" in lines[0]["refusal_reason"]


def test_run_operation_verification_refusal_is_logged_once(monkeypatch):
    """R9: a verification refusal driven end-to-end writes exactly
    one ledger refusal line (and no second line from anywhere else)."""
    def _boom(*args, **kwargs):
        raise GungnirRefusal(
            "counter WAV verification FAILED: 58.3 Hz phase 0.0 deg")
    monkeypatch.setattr(gungnir, "verify_counter_wav", _boom)
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="verification FAILED"):
            run_operation(gungnir.op1_candidate(),
                          gungnir.op1_authorization(), td)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert "verification failed" in lines[0]["refusal_reason"]

# --- Regression: substring-bypass names (second independent verification) ---
# The first R5 fix checked instrument tokens as SUBSTRINGS, so a
# free-form name that merely CONTAINS an instrument word passed the
# gate -- "John Stream" contains "stream", "Channel Islands"
# contains "channel" -- and one even ran end to end and wrote a WAV.
# The gate is now structural: the node/channel string must EQUAL an
# allowlist entry (or an entry + the documented journal suffix).
# Whole-word matching would NOT close this ("John Stream" contains
# "Stream" as a whole word), so there is no word matching here at
# all -- exact equality only.

_BYPASS_NAMES = [
    "John Stream", "Harmonic Smith", "Snoqualmie Pass",
    "Channel Islands", "Node Hill", "Stackpole", "Journal Square",
]

# Every allowlist entry, pinned in the test so the allowlist cannot
# silently grow or shrink: 32 ARS channel names (cli.py survey
# wiring) + 3 synthetic node names + the legacy "node channel 7"
# fixture entry.
_EXPECTED_ALLOWLIST = {
    "ace_swepam", "audio_spectrum", "bgs_telluric", "bitcoin_substrate",
    "cumiana_geophone", "cumiana_vlf", "drap", "geometric_resonance",
    "glotec", "harmonic_resonance", "ibm_quantum", "icecube_alerts",
    "intermagnet", "intermagnet_ngk", "internet_backbone", "kyoto_dst",
    "lightning_bridge", "ligo_gwosc", "live_rng", "market_substrate",
    "modis_ndvi", "ncei_weather", "nmdb_oulu", "noaa_geomag",
    "noaa_solar", "openmeteo_weather", "radio_stream", "rng_entropy",
    "rtsw_mag", "telluric_proxy", "tomsk_schumann", "usgs_seismic",
    "harmonic_stack", "structured_tone",
    "harmonic_stack recurrence stream",
    "node channel 7",
}


def test_allowlist_contents_pinned():
    """The gate's allowlist is exactly the 36 derived entries: 32
    channel names + 3 synthetic node names + the legacy fixture."""
    assert set(gungnir._INSTRUMENT_ALLOWLIST) == _EXPECTED_ALLOWLIST
    assert len(gungnir._INSTRUMENT_ALLOWLIST) == 36


@pytest.mark.parametrize("bypass_name", _BYPASS_NAMES)
def test_substring_bypass_name_refuses_at_gate(bypass_name):
    """A name that merely CONTAINS an instrument word refuses at the
    gate -- even with a baseline pass id and journal present. The
    pass id is corroboration, not identification."""
    counter = _counter()
    auth = _auth(target={"node_channel": bypass_name,
                         "baseline_pass_id": "d83f257e98bd",
                         "baseline_journal": {"hash": "102658d5"}})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="instrument"):
            _gate(counter=counter, auth=auth)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert "target_is_instrument_signature" in (
            lines[0]["refusal_reason"])


@pytest.mark.parametrize("bypass_name", _BYPASS_NAMES)
def test_substring_bypass_name_as_plain_string_refuses(bypass_name):
    """The same bypass names refuse as plain-string targets too."""
    counter = _counter()
    auth = _auth(target=bypass_name)
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="instrument"):
            _gate(counter=counter, auth=auth)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")


@pytest.mark.parametrize("bypass_name", _BYPASS_NAMES)
def test_substring_bypass_name_refuses_end_to_end(bypass_name):
    """Every bypass name refuses through run_operation() as well --
    loud, exactly one ledger refusal line, no WAV written."""
    candidate = gungnir.op1_candidate()
    candidate["node_channel"] = bypass_name
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="instrument"):
            run_operation(candidate, gungnir.op1_authorization(), td)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"].startswith("refused_")
        assert not os.path.exists(os.path.join(
            td, "gungnir-phase-inverted-58.3hz-counter.wav"))


@pytest.mark.parametrize("entry", sorted(_EXPECTED_ALLOWLIST))
def test_every_allowlist_entry_passes_gate(entry):
    """Positive control for every allowlist entry: each one passes
    the gate -- including with NO baseline pass id at all, proving
    the pass id is not what admits a target."""
    counter = _counter()
    auth = _auth(target={"node_channel": entry})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        checks = _gate(counter=counter, auth=auth)
        assert checks["target_is_instrument_signature"] is True
        assert checks["overall"].startswith("PASS")
        assert not os.path.exists(gungnir.LEDGER_PATH)


def test_op1_node_with_journal_suffix_passes_gate():
    """Positive control for the Operation 1 node itself: the
    allowlist entry plus the documented journal qualifier suffix."""
    counter = _counter()
    auth = _auth(target={
        "node_channel": (
            "harmonic_stack recurrence stream (Survey baseline "
            "journal 102658d5)"),
        "baseline_pass_id": "d83f257e98bd"})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        checks = _gate(counter=counter, auth=auth)
        assert checks["target_is_instrument_signature"] is True
        assert checks["overall"].startswith("PASS")
        assert not os.path.exists(gungnir.LEDGER_PATH)


def test_journal_suffix_rule_is_strict():
    """The qualifier suffix is the documented shape only: a
    different 8-hex journal prefix passes (shape, not the Op 1
    hash), but any other suffix -- or extra words after it --
    refuses."""
    counter = _counter()
    # same shape, different journal hash: passes
    auth = _auth(target={
        "node_channel": (
            "harmonic_stack recurrence stream (Survey baseline "
            "journal deadbeef)")})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        checks = _gate(counter=counter, auth=auth)
        assert checks["target_is_instrument_signature"] is True
    # the full 64-char journal hash, as op1_candidate() emits: passes
    auth = _auth(target={
        "node_channel": gungnir.op1_candidate()["node_channel"]})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        checks = _gate(counter=counter, auth=auth)
        assert checks["target_is_instrument_signature"] is True
    # suffix after any allowlist entry, not just the Op 1 node
    auth = _auth(target={
        "node_channel": (
            "radio_stream (Survey baseline journal 01234567)")})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        checks = _gate(counter=counter, auth=auth)
        assert checks["target_is_instrument_signature"] is True
    # not the documented suffix: refuses
    for bad in ("radio_stream (John Smith)",
                "radio_stream extra words",
                "harmonic_stack recurrence stream "
                "(Survey baseline journal 102658d5) extra",
                "harmonic_stack recurrence stream "
                "(Survey baseline journal 10265)",
                "harmonic_stack recurrence stream "
                "(Survey baseline journal 102658d5",
                "radio_stream (survey baseline journal)",
                "John Stream (Survey baseline journal 102658d5)"):
        auth = _auth(target={"node_channel": bad})
        with tempfile.TemporaryDirectory() as td:
            gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
            with pytest.raises(GungnirRefusal, match="instrument"):
                _gate(counter=counter, auth=auth)
            assert len(_ledger_lines(td)) == 1


def test_allowlist_matching_is_case_insensitive_but_exact():
    """Case varies, content does not: RADIO_STREAM passes, but a
    near-miss that merely resembles an entry still refuses."""
    counter = _counter()
    auth = _auth(target={"node_channel": "RADIO_STREAM"})
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        checks = _gate(counter=counter, auth=auth)
        assert checks["target_is_instrument_signature"] is True
    for bad in ("radio_streams", "radio stream", "radio-stream",
                "harmonic_stack recurrence streams"):
        auth = _auth(target={"node_channel": bad})
        with tempfile.TemporaryDirectory() as td:
            gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
            with pytest.raises(GungnirRefusal, match="instrument"):
                _gate(counter=counter, auth=auth)
            assert len(_ledger_lines(td)) == 1
