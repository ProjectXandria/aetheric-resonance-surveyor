"""Tests for the Tier-1 pursuit loop (ars_core/pursuit.py).

No network and no microphone required: every test drives the loop
with fabricated StepObservations or fake capture functions. The
loop itself is step-driven and never sleeps or touches the network;
only the live capture sources do, and they are never called here.
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ars_core.channels import ChannelReading
from ars_core.pursuit import (
    CADENCE_S, GEO_WINDOW_PASSES, MAX_CONCURRENT, MIN_STEPS_PERSISTENT,
    WINDOW_S, Candidate, PursuitLoop, PursuitManager, StepObservation,
    candidates_from_verdict, decide_verdict, read_ledger,
)
from ars_core.tiers import evaluate_tiers


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

class FakeClock:
    """Clock whose time only moves when the test moves it."""
    def __init__(self, start: float = 1_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _tmp_paths():
    td = tempfile.mkdtemp()
    return (os.path.join(td, "pursuit_ledger.jsonl"),
            os.path.join(td, "pursuit_state.json"),
            os.path.join(td, "journal.jsonl"),
            os.path.join(td, "registry.jsonl"))


def _manager(clock=None):
    ledger, state, journal, registry = _tmp_paths()
    mgr = PursuitManager(ledger_path=ledger, state_path=state,
                         journal_path=journal, registry_path=registry,
                         clock=clock or FakeClock())
    mgr._paths = (ledger, state, journal, registry)
    return mgr


def _harmonic_reading(f0=58.3, n=4, persistent=False, title="Track A"):
    return ChannelReading(
        timestamp_utc="2026-12-02T11:00:00Z",
        channel="harmonic_resonance",
        metrics={"persistent": persistent,
                 "capture_1": {"fundamental_hz": f0, "n_harmonics": n},
                 "capture_2": {"fundamental_hz": f0, "n_harmonics": n},
                 "stream_name": "Radio Swiss Jazz",
                 "now_playing": title,
                 "provenance": "broadcaster_declared"},
        anomaly_flag=persistent)


def _spike_reading(freqs=(175.0,), title="Track A"):
    return ChannelReading(
        timestamp_utc="2026-12-02T11:00:00Z",
        channel="radio_stream",
        metrics={"spikes": [{"freq_hz": f} for f in freqs],
                 "stream_name": "Radio Swiss Jazz",
                 "now_playing": title,
                 "provenance": "broadcaster_declared"},
        anomaly_flag=True)


def _geometric_reading(period=127.7, fap=1e-7, flag=True, z=-66.0):
    return ChannelReading(
        timestamp_utc="2026-12-02T11:00:00Z",
        channel="geometric_resonance",
        metrics={"n_events": 1879,
                 "spatial": {"R": 0.2, "z": z},
                 "temporal": {"best_period_h": period, "fap": fap,
                              "flag": flag, "best_power_z": 22.0}},
        anomaly_flag=flag)


def _audio_obs(f0=58.3, n=4, title="Track A", present=True, ts="t"):
    # now_playing is recorded on EVERY step, present or not: the
    # stream keeps playing a track while the signal is absent, and
    # that is exactly how "died with the track change" is visible.
    return StepObservation(ts=ts, present=present, f0_hz=f0 if present else None,
                           n_harmonics=n if present else 0,
                           harmonics=[{"k": k, "freq_hz": f0 * k,
                                       "db": -40.0} for k in range(2, n + 1)]
                           if present else [],
                           now_playing=title,
                           stream_name="Radio Swiss Jazz",
                           provenance="broadcaster_declared")


def _audio_loop(f0=58.3, clock=None):
    cand = Candidate(candidate_id=f"test:{f0}:t0", rule_id="t1_harmonic_code",
                     kind="audio_harmonic", channel="harmonic_resonance",
                     trigger_ts="2026-12-02T11:00:00Z",
                     signature={"f0_hz": f0, "n_harmonics": 4},
                     tier_hit=True)
    return PursuitLoop(candidate=cand, clock=clock or FakeClock())


def _run_loop_to_end(loop, observations):
    for obs in observations:
        if loop.advance(obs) == "done":
            break
    return loop


# ---------------------------------------------------------------------------
# verdicts: music vs persistent
# ---------------------------------------------------------------------------

def test_bass_note_resolves_music():
    """The hole that motivated the loop: same f0 across two captures,
    then dying. Two captures of a bass note must read as music, not
    as a persistent signal."""
    loop = _audio_loop(58.3)
    _run_loop_to_end(loop, [
        _audio_obs(58.3, title="Track A"),
        _audio_obs(58.3, title="Track A"),
        _audio_obs(present=False), _audio_obs(present=False),
        _audio_obs(present=False), _audio_obs(present=False),
    ])
    assert loop.status == "done" and loop.end_reason == "quiet_stop"
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "music"
    assert verdict["evidence"]["present_steps"] == 2


def test_stable_f0_surviving_provenance_change_resolves_persistent():
    """Same f0 holding across 8 steps while the declared track
    changes underneath it: not a bass note, persistent."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(4)]
    obs += [_audio_obs(58.3, title="Track B") for _ in range(4)]
    _run_loop_to_end(loop, obs)
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "persistent"
    assert verdict["evidence"]["survived_provenance_change"] is True


def test_f0_tracking_track_change_resolves_music():
    """A different fundamental under each declared track: the shape
    is the content, not a signal riding on top of it. The first
    run is 2 steps on purpose: a 3-step run of the trigger f0
    would be a 90-second continuous hold, and the hold block
    (HOLD_BLOCK_STEPS) would rightly call that unclassified
    instead -- see test_three_consecutive_hold_is_unclassified."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(2)]
    obs += [_audio_obs(65.5, title="Track B") for _ in range(3)]
    obs += [_audio_obs(present=False) for _ in range(4)]
    _run_loop_to_end(loop, obs)
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "music"
    assert verdict["evidence"]["tracks_provenance_change"] is True
    assert verdict["evidence"]["longest_run_steps"] == 2


def test_died_with_track_change_resolves_music():
    """Present under Track A, gone the moment Track B starts, never
    returns: the shape was the track. The first run is 2 steps
    on purpose: a 3-step run of the trigger f0 would be a
    90-second continuous hold, and the hold block would rightly
    call that unclassified instead -- a hold that long is not a
    bass note even if it died with the track."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(2)]
    obs += [_audio_obs(present=False, title="Track B") for _ in range(4)]
    # the absent steps carry the new title: the track changed and
    # the shape did not survive it
    _run_loop_to_end(loop, obs)
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "music"
    assert verdict["evidence"]["died_with_track_change"] is True


def test_short_ambiguous_run_is_unclassified():
    """Present for 4 steps, no track change, then quiet: neither
    died-like-music nor held-like-a-signal. Needs a human look."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(4)]
    obs += [_audio_obs(present=False) for _ in range(4)]
    _run_loop_to_end(loop, obs)
    assert decide_verdict(loop)["verdict"] == "unclassified"


def test_silent_provenance_persistent_on_stability_plus_duration():
    """Provenance silent throughout (UNDECLARED): stability +
    duration is the only evidence, and the note must say so."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="UNDECLARED")
           for _ in range(MIN_STEPS_PERSISTENT)]
    _run_loop_to_end(loop, obs)
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "persistent"
    assert "provenance silent" in verdict["note"]


# ---------------------------------------------------------------------------
# hold block: a continuous hold is not a bass note
# ---------------------------------------------------------------------------
# The audio verdict used to count TOTAL present steps, so three
# appearances minutes apart and one 90-second continuous hold
# both read as "present_steps 3". The longest unbroken run is
# the duration evidence that separates them: a single frequency
# held for >= 3 consecutive steps (90 s) is drone-like and
# blocks a music verdict, even when the shape also tracks the
# declared content.

def test_three_consecutive_hold_with_track_change_is_unclassified():
    """Same shape as the old track-change test, but the trigger f0
    holds for 3 consecutive steps (90 s) under Track A before
    the content moves: that is a hold, not a bass note, and the
    hold block outranks tracks_change."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(3)]
    obs += [_audio_obs(65.5, title="Track B") for _ in range(3)]
    obs += [_audio_obs(present=False) for _ in range(4)]
    _run_loop_to_end(loop, obs)
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "unclassified"
    assert verdict["evidence"]["tracks_provenance_change"] is True
    assert verdict["evidence"]["present_steps"] == 3
    assert verdict["evidence"]["longest_run_steps"] == 3
    assert verdict["evidence"]["longest_run_s"] == 90.0
    assert "90 s" in verdict["note"]


def test_live_73_4_scattered_pattern_still_music():
    """Regression fixture from the live ledger (2026-12-02
    20:46Z pursuit, near_miss_harmonic f0=73.4): the trigger
    shape appeared at steps 4, 16 and 32 -- once per track,
    never consecutively -- across 48 steps and three declared
    tracks. Total present is 3, the same count as a 90-second
    hold, but the longest run is 1 step. It must still read
    as music: scattered recurrence, not a hold."""
    live_steps = [
        (122.7, "Andrew McCormack - Somebody Else's Song"),
        (123.0, "James Morrison - Here, There And Everywhere"),
        (65.9, "James Morrison - Here, There And Everywhere"),
        (82.3, "James Morrison - Here, There And Everywhere"),
        (73.4, "James Morrison - Here, There And Everywhere"),
        (97.8, "James Morrison - Here, There And Everywhere"),
        (65.6, "Kick Bong - In Doo"),
        (50.8, "Zero Cult - If"),
        (53.8, "Zero Cult - If"),
        (53.8, "Zero Cult - If"),
        (54.5, "Zero Cult - If"),
        (66.1, "Viktoria Tolstoy - The Great City"),
        (66.8, "Viktoria Tolstoy - The Great City"),
        (50.8, "Zero Cult - If"),
        (92.6, "Three's A Crowd - It's Been So Long"),
        (117.2, "Three's A Crowd - It's Been So Long"),
        (73.3, "Zero Cult - If"),
        (116.6, "Three's A Crowd - It's Been So Long"),
        (53.8, "Zero Cult - If"),
        (69.3, "Rena Jones - Mesmerized"),
        (64.2, "Orlando Cachaito Lopez - Mis dos pequeñas"),
        (64.2, "Orlando Cachaito Lopez - Mis dos pequeñas"),
        (65.0, "Orlando Cachaito Lopez - Mis dos pequeñas"),
        (65.4, "Orlando Cachaito Lopez - Mis dos pequeñas"),
        (64.4, "Radio Swiss Jazz - www.radioswissjazz.ch"),
        (69.7, "Bobby Timmons - This Here"),
        (116.3, "Bobby Timmons - This Here"),
        (63.8, "Bobby Timmons - This Here"),
        (68.8, "Bobby Timmons - This Here"),
        (70.2, "Radio Swiss Jazz - www.radioswissjazz.ch"),
        (58.1, "BistroBoy - Forgive"),
        (77.0, "Nicolas Bearde - If You Were Mine"),
        (73.6, "BistroBoy - Forgive"),
        (65.1, "Nicolas Bearde - If You Were Mine"),
        (64.5, "Nicolas Bearde - If You Were Mine"),
        (58.1, "Radio Swiss Jazz - www.radioswissjazz.ch"),
        (98.7, "Bistro Boy - Journey"),
        (60.5, "Neff's Hard Bop Sextet - Kickin"),
        (57.4, "Jim Snidero - Time After Time"),
        (58.2, "Jim Snidero - Time After Time"),
        (61.5, "Jim Snidero - Time After Time"),
        (65.4, "Bistro Boy - Journey"),
        (69.5, "Bistro Boy - Journey"),
        (130.7, "Intelligent Jazz - Bionics (Jimpster's Jazz Mix)"),
        (55.2, "Intelligent Jazz - Bionics (Jimpster's Jazz Mix)"),
        (56.7, "Intelligent Jazz - Bionics (Jimpster's Jazz Mix)"),
        (82.2, "Frankfurt Jazz Trio - Mona Lisa"),
        (70.5, "Frankfurt Jazz Trio - Mona Lisa"),
    ]
    loop = _audio_loop(73.4)
    # Replay the complete historical record straight into the
    # step list: this fixture pins decide_verdict on all 48
    # recorded steps. Feeding via advance() would now quiet-stop
    # at step 9 (trigger absent 4 consecutive steps -- the
    # 2026-12-04 quiet-stop fix), which is covered separately by
    # test_quiet_stop_live_734_pattern_stops_early_music. The
    # verdict regression this test exists for -- scattered
    # recurrence reads music, never hold-blocked -- is about the
    # full record, so the record is what it feeds.
    for f0, title in live_steps:
        loop.steps.append(_audio_obs(f0, title=title))
    loop.status, loop.end_reason = "done", "cap"  # as recorded live
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "music"
    assert verdict["evidence"]["present_steps"] == 3
    assert verdict["evidence"]["duration_s"] == 90.0
    assert verdict["evidence"]["longest_run_steps"] == 1
    assert verdict["evidence"]["longest_run_s"] == 30.0
    assert verdict["evidence"]["tracks_provenance_change"] is True


def test_single_present_step_resolves_music():
    """One present step, then quiet: a single 30-second capture
    of the shape. Music, with a longest run of one step."""
    loop = _audio_loop(58.3)
    _run_loop_to_end(loop, [
        _audio_obs(58.3, title="Track A"),
        _audio_obs(present=False), _audio_obs(present=False),
        _audio_obs(present=False), _audio_obs(present=False),
    ])
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "music"
    assert verdict["evidence"]["present_steps"] == 1
    assert verdict["evidence"]["longest_run_steps"] == 1
    assert verdict["evidence"]["longest_run_s"] == 30.0


def test_eight_step_continuous_hold_still_persistent():
    """Eight consecutive steps at one f0 across a track change:
    the persistent bar is unchanged by the hold block -- a
    >= 8-step hold that survives a change is persistent, and
    the evidence pins the run at 8 steps / 240 s."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(4)]
    obs += [_audio_obs(58.3, title="Track B") for _ in range(4)]
    _run_loop_to_end(loop, obs)
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "persistent"
    assert verdict["evidence"]["longest_run_steps"] == 8
    assert verdict["evidence"]["longest_run_s"] == 240.0


def test_five_step_continuous_hold_is_unclassified():
    """Five consecutive steps at one f0 across a track change:
    below the >= 8 persistent bar, above the >= 3 hold block.
    It survives the change, so it is not music; it has not
    held long enough to be persistent. Unclassified."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(3)]
    obs += [_audio_obs(58.3, title="Track B") for _ in range(2)]
    obs += [_audio_obs(present=False) for _ in range(4)]
    _run_loop_to_end(loop, obs)
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "unclassified"
    assert verdict["evidence"]["present_steps"] == 5
    assert verdict["evidence"]["longest_run_steps"] == 5
    assert verdict["evidence"]["longest_run_s"] == 150.0
    assert verdict["evidence"]["survived_provenance_change"] is True


# ---------------------------------------------------------------------------
# stops: quiet period and the hard cap
# ---------------------------------------------------------------------------

def test_quiet_period_stop():
    loop = _audio_loop(58.3)
    _run_loop_to_end(loop, [_audio_obs(58.3)] +
                     [_audio_obs(present=False) for _ in range(4)])
    assert loop.status == "done"
    assert loop.end_reason == "quiet_stop"
    assert len(loop.steps) == 5  # 1 present + 4 quiet, no more


def test_capture_errors_do_not_count_toward_quiet_stop():
    """A failed capture is not 'signal absent': four error steps
    must not end the loop, and a later present step still counts."""
    loop = _audio_loop(58.3)
    _run_loop_to_end(loop, [
        StepObservation(ts="t", present=False, error="network down"),
        StepObservation(ts="t", present=False, error="network down"),
        StepObservation(ts="t", present=False, error="network down"),
        StepObservation(ts="t", present=False, error="network down"),
        _audio_obs(58.3),
    ])
    assert loop.status == "active"
    assert len(loop.steps) == 5


# ---------------------------------------------------------------------------
# quiet stop counts TRIGGER absence, not any-shape presence
# (2026-12-04 defect: live_audio_observation sets present=True for
# any fundamental / any spike frequency, so counting s.present
# meant the counter never reached QUIET_AFTER on a music stream
# and harmonic pursuits ran to the 30-minute cap)
# ---------------------------------------------------------------------------

def test_quiet_stop_other_notes_do_not_keep_loop_alive():
    """Stream always has a fundamental (present=True every step)
    but never the trigger f0: the loop must quiet-stop after 4
    trigger-absent steps, not run to the cap."""
    loop = _audio_loop(58.3)
    _run_loop_to_end(loop, [_audio_obs(110.0) for _ in range(20)])
    assert loop.status == "done"
    assert loop.end_reason == "quiet_stop"
    assert len(loop.steps) == 4


def test_quiet_stop_live_734_pattern_stops_early_music():
    """The live 73.4 Hz case (2026-12-02): trigger present at
    steps 4, 16, 32 of 48, some other fundamental on every other
    step, tracks changing underneath. Old behavior: ran all 48
    steps to the cap. Fixed: stops 4 steps after the last
    trigger appearance it saw (step 8), verdict still music."""
    titles = ["Track A"] * 12 + ["Track B"] * 12 + \
        ["Track C"] * 24
    obs = []
    for i in range(1, 49):
        if i in (4, 16, 32):
            obs.append(_audio_obs(73.4, title=titles[i - 1]))
        else:
            # some other note every step: present=True, never the
            # trigger shape
            obs.append(_audio_obs(98.0 + (i % 7) * 11.0,
                                  title=titles[i - 1]))
    loop = _audio_loop(73.4)
    _run_loop_to_end(loop, obs)
    assert loop.status == "done"
    assert loop.end_reason == "quiet_stop"
    assert len(loop.steps) == 8  # 4 after the step-4 appearance
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "music"
    assert verdict["evidence"]["present_steps"] == 1
    assert verdict["evidence"]["longest_run_steps"] == 1


def _spike_loop(freqs=(175.0,)):
    cand = Candidate(candidate_id="test:spike:t0",
                     rule_id="t1_null_spike", kind="audio_spike",
                     channel="radio_stream",
                     trigger_ts="2026-12-02T11:00:00Z",
                     signature={"freqs_hz": list(freqs)},
                     tier_hit=True)
    return PursuitLoop(candidate=cand, clock=FakeClock())


def _spike_obs(freqs, title="Track A"):
    return StepObservation(
        ts="t", present=bool(freqs),
        freqs_hz=[float(f) for f in freqs], now_playing=title,
        stream_name="Radio Swiss Jazz",
        provenance="broadcaster_declared")


def test_quiet_stop_other_null_freqs_do_not_keep_loop_alive():
    """Spike pursuit for 175 Hz while only other null frequencies
    (280, then 175+280 -- not the exact trigger set) appear:
    present=True throughout, trigger absent throughout, so the
    loop quiet-stops after 4 steps."""
    loop = _spike_loop((175.0,))
    _run_loop_to_end(loop, [
        _spike_obs([280.0]), _spike_obs([280.0]),
        _spike_obs([175.0, 280.0]), _spike_obs([420.0]),
        _spike_obs([175.0]),  # never reached
    ])
    assert loop.status == "done"
    assert loop.end_reason == "quiet_stop"
    assert len(loop.steps) == 4


def test_held_shape_still_persistent_after_quiet_fix():
    """A genuinely held shape is unaffected: trigger present for
    8 steps across a track change, then other notes for 4 steps
    -> quiet_stop, verdict persistent (the hold evidence was
    already complete before the shape died)."""
    loop = _audio_loop(58.3)
    obs = [_audio_obs(58.3, title="Track A") for _ in range(4)]
    obs += [_audio_obs(58.3, title="Track B") for _ in range(4)]
    obs += [_audio_obs(130.8, title="Track B") for _ in range(4)]
    _run_loop_to_end(loop, obs)
    assert loop.status == "done"
    assert loop.end_reason == "quiet_stop"
    assert len(loop.steps) == 12
    verdict = decide_verdict(loop)
    assert verdict["verdict"] == "persistent"
    assert verdict["evidence"]["present_steps"] == 8
    assert verdict["evidence"]["longest_run_steps"] == 8


def test_hard_cap_30_minutes():
    """A signal that never dies must still stop at 30 minutes:
    60 steps at the 30 s cadence, end reason cap, never extended."""
    clock = FakeClock()
    mgr = _manager(clock=clock)

    def always_present(cand):
        clock.advance(CADENCE_S)
        return _audio_obs(58.3, title="Drone")

    cand = Candidate(candidate_id="cap:test", rule_id="t1_harmonic_code",
                     kind="audio_harmonic", channel="harmonic_resonance",
                     trigger_ts="2026-12-02T11:00:00Z",
                     signature={"f0_hz": 58.3, "n_harmonics": 4},
                     tier_hit=True)
    assert mgr.submit(cand) == "started"
    verdicts = mgr.run_blocking(capture_fn=always_present,
                                sleep_fn=lambda s: None)
    assert len(verdicts) == 1
    assert verdicts[0]["end_reason"] == "cap"
    ledger, _, _, _ = mgr._paths
    steps = [l for l in read_ledger(ledger)
             if l.get("kind") == "pursuit_step"]
    assert len(steps) == int(WINDOW_S // CADENCE_S)  # exactly 60
    assert clock.now - 1_000_000.0 >= WINDOW_S


# ---------------------------------------------------------------------------
# concurrency: 4 at once, 5th deferred, promotion, independence
# ---------------------------------------------------------------------------

def _five_candidates():
    # trigger_ts must be NOW, not a fixed past time: a queued audio
    # candidate whose 30-minute window already expired is dropped
    # as deferred_expired on promotion (by design), which would
    # make a promotion test fail for the wrong reason.
    from ars_core.channels import utc_now_iso
    out = []
    for i, f0 in enumerate((58.3, 65.5, 73.5, 82.4, 92.0)):
        out.append(Candidate(
            candidate_id=f"conc:{i}", rule_id="t1_harmonic_code",
            kind="audio_harmonic", channel="harmonic_resonance",
            trigger_ts=utc_now_iso(),
            signature={"f0_hz": f0, "n_harmonics": 4}, tier_hit=True))
    return out


def test_four_concurrent_cap_fifth_deferred_and_logged():
    mgr = _manager()
    outcomes = mgr.submit_candidates(_five_candidates())
    assert list(outcomes.values()).count("started") == MAX_CONCURRENT
    assert list(outcomes.values()).count("deferred") == 1
    assert len(mgr.active) == 4 and len(mgr.queue) == 1
    ledger, _, _, _ = mgr._paths
    deferred = [l for l in read_ledger(ledger)
                if l.get("kind") == "pursuit_deferred"]
    assert len(deferred) == 1
    assert "max concurrent loops (4)" in deferred[0]["reason"]
    assert deferred[0]["transmission"] == "NONE"
    assert deferred[0]["observation_only"] is True


def test_deferred_promoted_when_slot_frees():
    mgr = _manager()

    def capture(cand):
        # every loop dies at once: present once, then absent
        n = getattr(capture, "calls", {}).get(cand.candidate_id, 0)
        calls = getattr(capture, "calls", {})
        calls[cand.candidate_id] = n + 1
        capture.calls = calls
        if n == 0:
            return _audio_obs(cand.signature["f0_hz"])
        return _audio_obs(present=False)

    mgr.submit_candidates(_five_candidates())
    verdicts = mgr.run_blocking(capture_fn=capture,
                                sleep_fn=lambda s: None)
    # all five pursued (4 at once, 5th promoted when a slot freed)
    assert len(verdicts) == 5
    ledger, _, _, _ = mgr._paths
    starts = [l for l in read_ledger(ledger)
              if l.get("kind") == "pursuit_start"]
    assert len(starts) == 5
    assert len(mgr.queue) == 0


def test_multi_loop_independence():
    """Two candidates in parallel: one's steps must not leak into
    the other's verdict."""
    mgr = _manager()
    a = Candidate(candidate_id="ind:a", rule_id="t1_harmonic_code",
                  kind="audio_harmonic", channel="harmonic_resonance",
                  trigger_ts="2026-12-02T11:00:00Z",
                  signature={"f0_hz": 58.3, "n_harmonics": 4},
                  tier_hit=True)
    b = Candidate(candidate_id="ind:b", rule_id="t1_harmonic_code",
                  kind="audio_harmonic", channel="harmonic_resonance",
                  trigger_ts="2026-12-02T11:00:00Z",
                  signature={"f0_hz": 73.5, "n_harmonics": 4},
                  tier_hit=True)
    mgr.submit(a)
    mgr.submit(b)

    # drive manually so the two loops get different step counts:
    # A dies after 2 present steps; B holds 8 present steps across
    # a track change, then dies. Both must end on their own
    # evidence, unaffected by each other.
    loops = mgr.active
    for i in range(12):
        for loop in list(loops.values()):
            if loop.status != "active":
                continue
            if loop.candidate.candidate_id == "ind:a":
                obs = _audio_obs(58.3, title="Track A") if i < 2 \
                    else _audio_obs(present=False)
            else:
                obs = _audio_obs(73.5,
                                 title="Track A" if i < 4 else "Track B") \
                    if i < 8 else _audio_obs(present=False)
            loop.advance(obs)
            if loop.status == "done":
                mgr._finalize(loop)
    # re-read verdicts from the ledger (finalize wrote them)
    ledger, _, _, _ = mgr._paths
    got = {l["candidate_id"]: l["verdict"]
           for l in read_ledger(ledger)
           if l.get("kind") == "pursuit_verdict"}
    assert got["ind:a"] == "music"
    assert got["ind:b"] == "persistent"


def test_duplicate_submission_is_not_started_twice():
    mgr = _manager()
    cand = _five_candidates()[0]
    assert mgr.submit(cand) == "started"
    assert mgr.submit(cand) == "duplicate"
    ledger, _, _, _ = mgr._paths
    starts = [l for l in read_ledger(ledger)
              if l.get("kind") == "pursuit_start"]
    assert len(starts) == 1


# ---------------------------------------------------------------------------
# ledger shape: append-only, observation-only, transmission NONE
# ---------------------------------------------------------------------------

def test_ledger_shape_and_append_only():
    mgr = _manager()

    def capture(cand):
        n = getattr(capture, "n", 0)
        capture.n = n + 1
        if n < 2:
            return _audio_obs(58.3, title="Track A")
        return _audio_obs(present=False)

    cand = _five_candidates()[0]
    mgr.submit(cand)
    before = len(read_ledger(mgr._paths[0]))
    mgr.run_blocking(capture_fn=capture, sleep_fn=lambda s: None)
    lines = read_ledger(mgr._paths[0])
    assert len(lines) > before  # only ever appended
    for line in lines:
        assert line["observation_only"] is True
        assert line["transmission"] == "NONE"
        assert "transmission" in line
    kinds = {l["kind"] for l in lines}
    assert {"pursuit_start", "pursuit_step", "pursuit_verdict"} <= kinds
    verdict = [l for l in lines if l["kind"] == "pursuit_verdict"][0]
    assert verdict["verdict"] == "music"


def test_journal_and_registry_entries_written():
    mgr = _manager()
    ledger, _, journal, registry = mgr._paths

    def capture(cand):
        n = getattr(capture, "n", 0)
        capture.n = n + 1
        return _audio_obs(58.3) if n < 2 else _audio_obs(present=False)

    mgr.submit(_five_candidates()[0])
    mgr.run_blocking(capture_fn=capture, sleep_fn=lambda s: None)
    with open(journal, encoding="utf-8") as fh:
        entries = [json.loads(l) for l in fh if l.strip()]
    assert entries and all(e["tag"] == "pursuit" for e in entries)
    assert any("pursuit verdict" in e["content"] for e in entries)
    assert any("transmission NONE" in e["content"] for e in entries)
    with open(registry, encoding="utf-8") as fh:
        regs = [json.loads(l) for l in fh if l.strip()]
    assert any(r.get("kind") == "pursuit_verdict" for r in regs)


# ---------------------------------------------------------------------------
# candidates: Tier-1 hits and near-misses, tiers untouched
# ---------------------------------------------------------------------------

def test_tier1_harmonic_code_becomes_candidate_and_tiers_unchanged():
    readings = [_harmonic_reading(58.3, 4, persistent=True)]
    verdict = evaluate_tiers(readings)
    assert "t1_harmonic_code" in verdict.tier1_hits
    cands = candidates_from_verdict(verdict, readings)
    assert len(cands) == 1
    assert cands[0].tier_hit is True
    assert cands[0].kind == "audio_harmonic"
    assert cands[0].signature["f0_hz"] == 58.3
    # the tier verdict is exactly what evaluate_tiers returned:
    # pursuit read it, never re-derived or altered it
    assert evaluate_tiers(readings).tier1_hits == verdict.tier1_hits


def test_near_miss_harmonic_stack_becomes_candidate():
    """A stack with >= 3 harmonics that has NOT met persistence:
    pursued to see whether it becomes persistent or dies. It is
    not a tier hit and must never be reported as one."""
    readings = [_harmonic_reading(61.8, 4, persistent=False)]
    verdict = evaluate_tiers(readings)
    assert "t1_harmonic_code" not in verdict.tier1_hits
    cands = candidates_from_verdict(verdict, readings)
    assert len(cands) == 1
    assert cands[0].tier_hit is False
    assert cands[0].rule_id == "near_miss_harmonic"
    assert cands[0].signature["f0_hz"] == 61.8


def test_two_harmonic_stack_below_threshold_is_not_a_candidate():
    readings = [_harmonic_reading(110.0, 2, persistent=False)]
    verdict = evaluate_tiers(readings)
    assert candidates_from_verdict(verdict, readings) == []


def test_null_spike_candidate_attributes_to_the_spiking_channel():
    readings = [_spike_reading((175.0, 420.0))]
    verdict = evaluate_tiers(readings)
    assert "t1_null_spike" in verdict.tier1_hits
    cands = candidates_from_verdict(verdict, readings)
    assert len(cands) == 1
    assert cands[0].kind == "audio_spike"
    assert cands[0].channel == "radio_stream"
    assert cands[0].signature["freqs_hz"] == [175, 420]


def test_geometric_and_context_candidates():
    readings = [_geometric_reading()]
    verdict = evaluate_tiers(readings)
    assert "t1_geometric_regular" in verdict.tier1_hits
    cands = candidates_from_verdict(verdict, readings)
    assert len(cands) == 1 and cands[0].kind == "geometric"
    assert cands[0].signature["fap"] == 1e-7

    quake = ChannelReading(
        timestamp_utc="2026-12-02T11:00:00Z", channel="usgs_seismic",
        metrics={"rate_zscore": 4.2}, anomaly_flag=True)
    verdict = evaluate_tiers([quake])
    assert "t1_quake_rate" in verdict.tier1_hits
    cands = candidates_from_verdict(verdict, [quake])
    assert len(cands) == 1 and cands[0].kind == "context"


# ---------------------------------------------------------------------------
# geometric: pass-by-pass tracking, strengthening vs dissolving
# ---------------------------------------------------------------------------

def _geometric_manager():
    mgr = _manager()
    cand = Candidate(candidate_id="geo:test",
                     rule_id="t1_geometric_regular",
                     kind="geometric", channel="geometric_resonance",
                     trigger_ts="2026-12-02T11:00:00Z",
                     signature={"period_h": 127.7, "fap": 1e-7},
                     tier_hit=True)
    assert mgr.submit(cand) == "started"
    return mgr


def test_geometric_strengthening_resolves_persistent():
    """Period holds ~128 h while the FAP keeps falling pass by
    pass: the rhythm is strengthening, verdict persistent. The
    loop runs the full 12-pass window because a strengthening
    rhythm never trips the quiet stop."""
    mgr = _geometric_manager()
    verdicts = []
    for i in range(GEO_WINDOW_PASSES):
        verdicts += mgr.advance_pass([_geometric_reading(
            period=128.0 - i * 0.1, fap=1e-4 * (10 ** (-i * 0.4)))])
    assert verdicts and verdicts[0]["verdict"] == "persistent"
    assert verdicts[0]["trend"] == "strengthening"
    assert verdicts[0]["end_reason"] == "cap"
    assert verdicts[0]["evidence"]["fap_last"] < 1e-7


def test_geometric_dissolving_resolves_unclassified():
    """FAP rises back above threshold for two consecutive passes:
    the rhythm dissolved; the loop ends early via quiet stop."""
    mgr = _geometric_manager()
    mgr.advance_pass([_geometric_reading(fap=1e-7)])
    mgr.advance_pass([_geometric_reading(fap=1e-6)])
    verdicts = mgr.advance_pass([_geometric_reading(fap=0.4)])
    verdicts += mgr.advance_pass([_geometric_reading(fap=0.5)])
    assert verdicts and verdicts[0]["verdict"] == "unclassified"
    assert verdicts[0]["trend"] == "dissolving"
    assert verdicts[0]["end_reason"] == "quiet_stop"


def test_geometric_cap_twelve_passes():
    mgr = _geometric_manager()
    verdicts = []
    for i in range(GEO_WINDOW_PASSES + 2):
        # FAP hovers just below threshold: never dissolves, never
        # strengthens -- the loop must still stop at 12 passes
        verdicts += mgr.advance_pass(
            [_geometric_reading(period=128.0, fap=5e-4)])
    assert verdicts and verdicts[0]["end_reason"] == "cap"
    ledger, _, _, _ = mgr._paths
    steps = [l for l in read_ledger(ledger)
             if l.get("kind") == "pursuit_step"]
    assert len(steps) == GEO_WINDOW_PASSES


def test_context_quake_rate_holds_then_decays():
    """A pass-by-pass loop only ends at the 12-pass cap or a quiet
    stop, so a held statistic is judged after the full window:
    12 passes above threshold -> persistent."""
    mgr = _manager()
    quake = ChannelReading(
        timestamp_utc="2026-12-02T11:00:00Z", channel="usgs_seismic",
        metrics={"rate_zscore": 4.2}, anomaly_flag=True)
    verdict = evaluate_tiers([quake])
    cands = candidates_from_verdict(verdict, [quake])
    assert mgr.submit(cands[0]) == "started"
    verdicts = []
    for z in (4.5, 4.1, 3.8, 3.5, 3.4, 3.3, 3.2, 3.15, 3.1, 3.05,
              3.02, 3.01):
        verdicts += mgr.advance_pass([ChannelReading(
            timestamp_utc="2026-12-02T11:00:00Z", channel="usgs_seismic",
            metrics={"rate_zscore": z}, anomaly_flag=True)])
    assert verdicts and verdicts[0]["verdict"] == "persistent"
    assert verdicts[0]["end_reason"] == "cap"
    assert verdicts[0]["evidence"]["passes_above_threshold"] == 12


# ---------------------------------------------------------------------------
# state persistence across survey invocations
# ---------------------------------------------------------------------------

def test_geometric_loop_survives_reload():
    ledger, state, journal, registry = _tmp_paths()
    mgr1 = PursuitManager(ledger_path=ledger, state_path=state,
                          journal_path=journal, registry_path=registry,
                          clock=FakeClock())
    cand = Candidate(candidate_id="geo:reload",
                     rule_id="t1_geometric_regular",
                     kind="geometric", channel="geometric_resonance",
                     trigger_ts="2026-12-02T11:00:00Z",
                     signature={"period_h": 127.7, "fap": 1e-7},
                     tier_hit=True)
    mgr1.submit(cand)
    mgr1.advance_pass([_geometric_reading(fap=1e-5)])
    assert os.path.exists(state)
    mgr2 = PursuitManager(ledger_path=ledger, state_path=state,
                          journal_path=journal, registry_path=registry,
                          clock=FakeClock())
    assert len(mgr2.active) == 1
    loop = next(iter(mgr2.active.values()))
    assert len(loop.steps) == 1
    verdicts = mgr2.advance_pass([_geometric_reading(fap=1e-7)])
    assert verdicts == []  # still tracking: too few passes to judge
    assert len(next(iter(mgr2.active.values())).steps) == 2


def test_expired_audio_loop_finalized_on_load_not_pursued_stale():
    ledger, state, journal, registry = _tmp_paths()
    clock = FakeClock()
    mgr1 = PursuitManager(ledger_path=ledger, state_path=state,
                          journal_path=journal, registry_path=registry,
                          clock=clock)
    cand = Candidate(candidate_id="audio:stale",
                     rule_id="t1_harmonic_code",
                     kind="audio_harmonic", channel="harmonic_resonance",
                     trigger_ts="2026-12-02T11:00:00Z",
                     signature={"f0_hz": 58.3, "n_harmonics": 4},
                     tier_hit=True)
    mgr1.submit(cand)
    loop = mgr1.active[cand.candidate_id]
    loop.advance(_audio_obs(58.3))
    mgr1._save_state()
    # three hours pass before the next survey invocation
    clock.advance(3 * 3600)
    mgr2 = PursuitManager(ledger_path=ledger, state_path=state,
                          journal_path=journal, registry_path=registry,
                          clock=clock)
    assert len(mgr2.active) == 0  # expired, not carried over
    lines = read_ledger(ledger)
    verdict = [l for l in lines if l["kind"] == "pursuit_verdict"]
    assert len(verdict) == 1
    assert "expired across survey invocations" in verdict[0]["note"]
    assert verdict[0]["transmission"] == "NONE"


def test_report_counts():
    mgr = _manager()
    mgr.submit(_five_candidates()[0])
    rep = mgr.report()
    assert rep["starts"] == 1
    assert rep["active"] == 1
    assert rep["verdicts"] == {}
