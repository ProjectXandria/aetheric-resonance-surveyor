"""Tests for raw-audio preservation on pursuit holds
(ars_core/pursuit.py: hold audio saving).

No network and no microphone required: every test drives the
manager with fabricated StepObservations carrying fake PCM
audio. WAVs are verified with the stdlib ``wave`` module.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import numpy as np

from ars_core.pursuit import (
    AUDIO_DIR_MAX_BYTES, CADENCE_S, DEFAULT_AUDIO_DIR, HOLD_BLOCK_STEPS,
    MAX_AUDIO_STEPS_PER_HOLD, Candidate, PursuitManager, StepObservation,
    _samples_to_pcm16, read_ledger,
)

SR = 44100
SECONDS = 10.0


class FakeClock:
    """Clock whose time only moves when the test moves it."""
    def __init__(self, start: float = 1_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _manager_with_audio(clock=None, max_bytes=None):
    td = tempfile.mkdtemp()
    audio_dir = os.path.join(td, "pursuit_audio")
    ledger = os.path.join(td, "pursuit_ledger.jsonl")
    state = os.path.join(td, "pursuit_state.json")
    journal = os.path.join(td, "journal.jsonl")
    registry = os.path.join(td, "registry.jsonl")
    mgr = PursuitManager(
        ledger_path=ledger, state_path=state,
        journal_path=journal, registry_path=registry,
        clock=clock or FakeClock(),
        audio_dir=audio_dir,
        audio_dir_max_bytes=(AUDIO_DIR_MAX_BYTES if max_bytes is None
                             else max_bytes))
    mgr._paths = (ledger, state, journal, registry)
    mgr._audio_dir = audio_dir
    return mgr


def _fake_samples(channels=1):
    """Deterministic float samples: a 73.4 Hz tone; stereo gets a
    different tone on the right so a downmix would be detectable."""
    n = int(SR * SECONDS)
    t = np.arange(n) / SR
    left = 0.5 * np.sin(2 * np.pi * 73.4 * t)
    if channels == 1:
        return left
    right = 0.5 * np.sin(2 * np.pi * 87.3 * t)
    return np.column_stack([left, right])


def _audio_obs(f0=58.3, n=4, title="Track A", present=True, ts="t",
               channels=1):
    pcm = None
    sr = 0
    ch = 0
    if present:
        pcm, ch = _samples_to_pcm16(_fake_samples(channels))
        sr = SR
    return StepObservation(
        ts=ts, present=present, f0_hz=f0 if present else None,
        n_harmonics=n if present else 0,
        harmonics=[{"k": k, "freq_hz": f0 * k, "db": -40.0}
                   for k in range(2, n + 1)] if present else [],
        now_playing=title, stream_name="Radio Swiss Jazz",
        provenance="broadcaster_declared",
        audio=pcm, audio_sr=sr, audio_channels=ch)


def _spike_obs(freqs=(175.0,), title="Track A", present=True, ts="t",
               channels=1):
    pcm = None
    sr = 0
    ch = 0
    if present:
        pcm, ch = _samples_to_pcm16(_fake_samples(channels))
        sr = SR
    return StepObservation(
        ts=ts, present=present,
        freqs_hz=[float(f) for f in freqs] if present else [],
        now_playing=title, stream_name="Radio Swiss Jazz",
        provenance="broadcaster_declared",
        audio=pcm, audio_sr=sr, audio_channels=ch)


def _harmonic_candidate(f0=58.3, cid="audio:test"):
    return Candidate(
        candidate_id=cid, rule_id="t1_harmonic_code",
        kind="audio_harmonic", channel="harmonic_resonance",
        trigger_ts="2026-12-02T11:00:00Z",
        signature={"f0_hz": f0, "n_harmonics": 4}, tier_hit=True)


def _spike_candidate(freqs=(175.0,), cid="audio:spike"):
    return Candidate(
        candidate_id=cid, rule_id="t1_null_spike",
        kind="audio_spike", channel="radio_stream",
        trigger_ts="2026-12-02T11:00:00Z",
        signature={"freqs_hz": [float(f) for f in freqs]},
        tier_hit=True)


def _scripted_capture(script):
    """One candidate: return script[i] per call, then absent
    steps (which end the loop via the quiet stop)."""
    state = {"n": 0}

    def capture(cand):
        i = state["n"]
        state["n"] += 1
        if i < len(script):
            return script[i]
        return StepObservation(ts="t", present=False,
                               now_playing="Track A")
    return capture


def _wav_info(path):
    with wave.open(path, "rb") as wf:
        return {"channels": wf.getnchannels(),
                "sampwidth": wf.getsampwidth(),
                "framerate": wf.getframerate(),
                "nframes": wf.getnframes(),
                "frames": wf.readframes(wf.getnframes())}


def _audio_saved_lines(mgr):
    return [l for l in read_ledger(mgr._paths[0])
            if l.get("kind") == "pursuit_audio_saved"]


# ---------------------------------------------------------------------------
# (a) a 3-step hold with stereo captures writes 3 WAVs + a sidecar
# ---------------------------------------------------------------------------

def test_three_step_stereo_hold_saves_three_wavs_and_sidecar():
    mgr = _manager_with_audio()
    mgr.submit(_harmonic_candidate())
    script = [_audio_obs(58.3, title="Track A", channels=2)
              for _ in range(3)]
    script += [_audio_obs(present=False, channels=2)
               for _ in range(4)]
    mgr.run_blocking(capture_fn=_scripted_capture(script),
                     sleep_fn=lambda s: None)
    names = sorted(os.listdir(mgr._audio_dir))
    wavs = [n for n in names if n.endswith(".wav")]
    sidecars = [n for n in names if n.endswith(".json")]
    assert len(wavs) == 3
    assert len(sidecars) == 1
    expected_pcm, _ = _samples_to_pcm16(_fake_samples(2))
    for w in wavs:
        info = _wav_info(os.path.join(mgr._audio_dir, w))
        assert info["channels"] == 2
        assert info["sampwidth"] == 2
        assert info["framerate"] == SR
        assert info["nframes"] == int(SR * SECONDS)  # 10 s
        # byte-exact round-trip: stereo preserved, never downmixed
        assert info["frames"] == expected_pcm
        # the two channels genuinely differ (a downmix would
        # collapse them into one)
        arr = np.frombuffer(info["frames"], dtype="<i2").reshape(-1, 2)
        assert not np.array_equal(arr[:, 0], arr[:, 1])
    with open(os.path.join(mgr._audio_dir, sidecars[0]),
              encoding="utf-8") as fh:
        sidecar = json.load(fh)
    assert sidecar["candidate_id"] == "audio:test"
    assert sidecar["rule_id"] == "t1_harmonic_code"
    assert sidecar["hold_index"] == 1
    assert sidecar["sample_rate_hz"] == SR
    assert sidecar["channels"] == 2
    assert [s["step"] for s in sidecar["steps"]] == [1, 2, 3]
    assert all(s["f0_hz"] == 58.3 for s in sidecar["steps"])
    assert all(s["now_playing"] == "Track A"
               for s in sidecar["steps"])
    assert all(s["harmonics"] for s in sidecar["steps"])  # peak list
    assert sidecar["observation_only"] is True
    assert sidecar["transmission"] == "NONE"
    saved = _audio_saved_lines(mgr)
    assert len(saved) == 3
    assert [l["step"] for l in saved] == [1, 2, 3]
    for line in saved:
        assert line["observation_only"] is True
        assert line["transmission"] == "NONE"
        assert line["sample_rate_hz"] == SR
        assert line["channels"] == 2
        assert line["hold_index"] == 1
        assert line["file"].endswith(".wav")
        assert line["sidecar"].endswith(".json")
        assert os.path.exists(
            os.path.join(mgr._audio_dir,
                         os.path.basename(line["file"])))
    assert mgr.report()["audio_saved"] == 3


# ---------------------------------------------------------------------------
# (b) scattered recurrence saves nothing
# ---------------------------------------------------------------------------

def test_scattered_recurrence_saves_nothing():
    mgr = _manager_with_audio()
    mgr.submit(_harmonic_candidate(f0=73.4, cid="audio:scattered"))
    # the live 73.4 pattern, compressed: present at steps 1, 5, 9
    script = []
    for i in range(9):
        if i in (0, 4, 8):
            script.append(_audio_obs(73.4, title="Track A"))
        else:
            script.append(_audio_obs(present=False))
    script += [_audio_obs(present=False) for _ in range(4)]
    mgr.run_blocking(capture_fn=_scripted_capture(script),
                     sleep_fn=lambda s: None)
    if os.path.exists(mgr._audio_dir):
        assert os.listdir(mgr._audio_dir) == []
    assert _audio_saved_lines(mgr) == []
    assert mgr.report()["audio_saved"] == 0


# ---------------------------------------------------------------------------
# (c) mono capture writes a 1-channel WAV, sidecar says channels 1
# ---------------------------------------------------------------------------

def test_mono_hold_saves_one_channel_wavs():
    mgr = _manager_with_audio()
    mgr.submit(_harmonic_candidate())
    script = [_audio_obs(58.3, title="Track A", channels=1)
              for _ in range(3)]
    script += [_audio_obs(present=False) for _ in range(4)]
    mgr.run_blocking(capture_fn=_scripted_capture(script),
                     sleep_fn=lambda s: None)
    names = sorted(os.listdir(mgr._audio_dir))
    wavs = [n for n in names if n.endswith(".wav")]
    assert len(wavs) == 3
    for w in wavs:
        info = _wav_info(os.path.join(mgr._audio_dir, w))
        assert info["channels"] == 1
        assert info["framerate"] == SR
        assert info["nframes"] == int(SR * SECONDS)
    sidecar = json.load(open(os.path.join(
        mgr._audio_dir, [n for n in names if n.endswith(".json")][0]),
        encoding="utf-8"))
    assert sidecar["channels"] == 1
    assert sidecar["sample_rate_hz"] == SR


# ---------------------------------------------------------------------------
# (d) the 8-step per-hold cap is respected on a longer hold
# ---------------------------------------------------------------------------

def test_twelve_step_hold_saves_exactly_eight():
    mgr = _manager_with_audio()
    mgr.submit(_harmonic_candidate())
    script = [_audio_obs(58.3, title="Track A") for _ in range(6)]
    script += [_audio_obs(58.3, title="Track B") for _ in range(6)]
    script += [_audio_obs(present=False) for _ in range(4)]
    verdicts = mgr.run_blocking(
        capture_fn=_scripted_capture(script), sleep_fn=lambda s: None)
    names = sorted(os.listdir(mgr._audio_dir))
    wavs = [n for n in names if n.endswith(".wav")]
    assert len(wavs) == MAX_AUDIO_STEPS_PER_HOLD  # 8, not 12
    saved = _audio_saved_lines(mgr)
    assert len(saved) == 8
    assert [l["step"] for l in saved] == list(range(1, 9))
    sidecar = json.load(open(os.path.join(
        mgr._audio_dir, [n for n in names if n.endswith(".json")][0]),
        encoding="utf-8"))
    assert [s["step"] for s in sidecar["steps"]] == list(range(1, 9))
    # the verdict is unaffected by the cap: 12 present steps
    # across a track change is still persistent
    assert verdicts and verdicts[0]["verdict"] == "persistent"


# ---------------------------------------------------------------------------
# two separate holds in one loop get two sidecars
# ---------------------------------------------------------------------------

def test_two_holds_in_one_loop_get_two_sidecars():
    mgr = _manager_with_audio()
    mgr.submit(_harmonic_candidate())
    script = [_audio_obs(58.3, title="Track A") for _ in range(3)]
    script += [_audio_obs(present=False)]  # breaks the run, not quiet
    script += [_audio_obs(58.3, title="Track A") for _ in range(3)]
    script += [_audio_obs(present=False) for _ in range(4)]
    mgr.run_blocking(capture_fn=_scripted_capture(script),
                     sleep_fn=lambda s: None)
    names = sorted(os.listdir(mgr._audio_dir))
    wavs = [n for n in names if n.endswith(".wav")]
    sidecars = sorted(n for n in names if n.endswith(".json"))
    assert len(wavs) == 6
    assert len(sidecars) == 2
    saved = _audio_saved_lines(mgr)
    assert sorted({l["hold_index"] for l in saved}) == [1, 2]
    assert [l["step"] for l in saved] == [1, 2, 3, 5, 6, 7]


# ---------------------------------------------------------------------------
# spike holds save too (same predicate as the verdict)
# ---------------------------------------------------------------------------

def test_spike_hold_saves_audio():
    mgr = _manager_with_audio()
    mgr.submit(_spike_candidate())
    script = [_spike_obs((175.0,), title="Track A") for _ in range(3)]
    script += [_spike_obs(present=False) for _ in range(4)]
    mgr.run_blocking(capture_fn=_scripted_capture(script),
                     sleep_fn=lambda s: None)
    names = sorted(os.listdir(mgr._audio_dir))
    assert len([n for n in names if n.endswith(".wav")]) == 3
    saved = _audio_saved_lines(mgr)
    assert len(saved) == 3
    assert all(l["rule_id"] == "t1_null_spike" for l in saved)


# ---------------------------------------------------------------------------
# (e) every ledger line stays observation-only, transmission NONE
# ---------------------------------------------------------------------------

def test_all_ledger_lines_observation_only():
    mgr = _manager_with_audio()
    mgr.submit(_harmonic_candidate())
    script = [_audio_obs(58.3, title="Track A", channels=2)
              for _ in range(3)]
    script += [_audio_obs(present=False) for _ in range(4)]
    mgr.run_blocking(capture_fn=_scripted_capture(script),
                     sleep_fn=lambda s: None)
    lines = read_ledger(mgr._paths[0])
    assert lines
    kinds = {l["kind"] for l in lines}
    assert {"pursuit_start", "pursuit_step", "pursuit_audio_saved",
            "pursuit_verdict"} <= kinds
    for line in lines:
        assert line["observation_only"] is True
        assert line["transmission"] == "NONE"


# ---------------------------------------------------------------------------
# step lines never carry raw audio (ledger stays JSON, old shape)
# ---------------------------------------------------------------------------

def test_step_observation_as_dict_excludes_audio():
    obs = _audio_obs(58.3, channels=2)
    assert obs.audio is not None and len(obs.audio) > 0
    d = obs.as_dict()
    assert "audio" not in d
    assert "audio_sr" not in d
    assert "audio_channels" not in d
    json.dumps(d)  # must not raise: bytes are not JSON-serialisable
    assert d["f0_hz"] == 58.3


# ---------------------------------------------------------------------------
# (f) the audio directory is gitignored and no audio is tracked
# ---------------------------------------------------------------------------

def test_audio_directory_is_gitignored():
    repo = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    with open(os.path.join(repo, ".gitignore"), encoding="utf-8") as fh:
        assert "ars_core/pursuit_audio/" in fh.read()
    git = shutil.which("git")
    if git is None:
        return  # no git in this environment; nothing to check
    probe = subprocess.run(
        [git, "check-ignore", "-q",
         "ars_core/pursuit_audio/test.wav"],
        cwd=repo, capture_output=True)
    if probe.returncode not in (0, 1):
        return  # git unavailable in this checkout; skip quietly
    assert probe.returncode == 0, "pursuit_audio/ must be gitignored"
    tracked = subprocess.run(
        [git, "ls-files", "ars_core/pursuit_audio"],
        cwd=repo, capture_output=True, text=True)
    assert tracked.stdout.strip() == "", "no audio file may be tracked"


def test_default_audio_dir_is_under_the_gitignored_path():
    assert os.path.abspath(DEFAULT_AUDIO_DIR).startswith(
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..",
                                     "ars_core", "pursuit_audio")))


# ---------------------------------------------------------------------------
# (g) a save failure never breaks the survey
# ---------------------------------------------------------------------------

def test_save_failure_logs_and_continues():
    td = tempfile.mkdtemp()
    blocker = os.path.join(td, "not-a-directory")
    with open(blocker, "w", encoding="utf-8") as fh:
        fh.write("a file sits where the audio dir should be")
    ledger = os.path.join(td, "pursuit_ledger.jsonl")
    state = os.path.join(td, "pursuit_state.json")
    journal = os.path.join(td, "journal.jsonl")
    registry = os.path.join(td, "registry.jsonl")
    mgr = PursuitManager(
        ledger_path=ledger, state_path=state,
        journal_path=journal, registry_path=registry,
        clock=FakeClock(), audio_dir=blocker)
    mgr._paths = (ledger, state, journal, registry)
    mgr.submit(_harmonic_candidate())
    script = [_audio_obs(58.3, title="Track A") for _ in range(3)]
    script += [_audio_obs(present=False) for _ in range(4)]
    # must not raise: the survey runs to its verdict anyway
    verdicts = mgr.run_blocking(
        capture_fn=_scripted_capture(script), sleep_fn=lambda s: None)
    assert verdicts and verdicts[0]["verdict"] == "unclassified"
    lines = read_ledger(ledger)
    errors = [l for l in lines if l.get("kind") == "pursuit_audio_error"]
    assert errors, "a failed save must be logged"
    for line in errors:
        assert line["observation_only"] is True
        assert line["transmission"] == "NONE"
    assert _audio_saved_lines(mgr) == []


# ---------------------------------------------------------------------------
# pruning: the directory cap drops the oldest hold, logged
# ---------------------------------------------------------------------------

def test_directory_cap_prunes_oldest_hold():
    # one mono hold (3 steps) is ~2.65 MB; cap at 5 MB so a second
    # hold forces the first one out
    cap = 5_000_000
    mgr = _manager_with_audio(max_bytes=cap)
    counts: dict[str, int] = {}

    def capture(cand):
        n = counts.get(cand.candidate_id, 0)
        counts[cand.candidate_id] = n + 1
        if n < 3:
            return _audio_obs(58.3, title="Track A")
        return _audio_obs(present=False)

    a = _harmonic_candidate(cid="audio:prune-a")
    b = _harmonic_candidate(cid="audio:prune-b")
    mgr.submit(a)
    mgr.submit(b)
    mgr.run_blocking(capture_fn=capture, sleep_fn=lambda s: None)
    a_files = [n for n in os.listdir(mgr._audio_dir)
               if n.startswith("audio_prune-a")]
    b_files = [n for n in os.listdir(mgr._audio_dir)
               if n.startswith("audio_prune-b")]
    assert a_files == [], "oldest hold must be pruned past the cap"
    assert len([n for n in b_files if n.endswith(".wav")]) == 3
    lines = read_ledger(mgr._paths[0])
    pruned = [l for l in lines if l.get("kind") == "pursuit_audio_pruned"]
    assert len(pruned) == 1
    assert pruned[0]["candidate_id"] == "audio:prune-a"
    assert pruned[0]["bytes_freed"] > 0
    assert pruned[0]["observation_only"] is True
    assert pruned[0]["transmission"] == "NONE"
    # the surviving hold is still complete
    saved = [l for l in lines
             if l.get("kind") == "pursuit_audio_saved"
             and l["candidate_id"] == "audio:prune-b"]
    assert len(saved) == 3
