"""Transient registry: the maybes we used to throw away.

The tier gates are deliberately strict, and strict gates discard data:
a harmonic stack that appears in one capture but not the next, a null
spike dismissed as broadcast content, a machine-precise tone that never
repeats. Each one alone is nothing -- that is what the gates are for.
But discarding them entirely makes a whole class of signal invisible by
construction: the *brief* one, and the one whose only pattern is that
it keeps coming back.

This module keeps them. Every survey appends its structured transients
to an append-only JSONL registry (alongside the journal), and a
recurrence scan looks for the same shape returning on separate days:

* ``harmonic_stack`` -- one capture with >= 3 harmonics on a fundamental,
  persistent or not. Recurrence: same f0 within +/-2% on >= 3 distinct
  UTC days.
* ``structured_tone`` -- a perfection verdict of "structured" (machine-
  precise tone) on the radio channel. Recurrence: same rule as above.
* ``null_spike`` -- spikes at the watched null frequencies. These use a
  fixed watch set, so recurrence is cheap; the bar is >= 5 distinct
  days before the pattern is even reported, and it is labelled
  low-information.
* ``unlisted_tone`` -- a narrowband tone at a frequency no screen
  watches, from the full-spectrum channel's reporting screen
  (recurring in both of a survey's captures, or standing >= 25 dB
  above its local floor; null frequencies and instrument partials
  excluded by the screen). Emission is capped per survey and
  requires >= 18 dB excess, so the registry keeps the strongest
  few, not every sustained note. Recurrence: same frequency
  within +/-0.5% on >= 3 distinct UTC days -- tighter than the
  stack tolerance, because a designed tone holds its frequency
  and a musical note bin does not need the help.

A recurrence pattern is not a detection and not Tier-anything. It is a
note that says: this shape has returned often enough to deserve a
human look. Origin, intent, and contact remain unestablished by it.

History check (2026-11-29): a pattern is only "first-time" relative to
the registry file it was scanned from, and the registry is rotated --
the 2026-11-16/17 rotation wiped 918 entries to 13, so a standing
shape (Bb1 harmonic stacks, 58.3 Hz) was reported as first-time on
2026-11-29 even though the per-pass metrics archive held 27 matching
captures across Oct 31 / Nov 3 / Nov 8 / Nov 9. ``find_recurrences``
therefore takes an optional ``history`` list read from the metrics
archive (``read_archive_history``) and marks each pattern
``previously_logged`` when the archive holds the same shape. Archive
rows are per-capture (two per survey pass) while registry rows are
per-survey best captures, so history is consulted only for the
previously-logged verdict -- it is never merged into the pattern's
count or distinct-day span, which would inflate both and change what
the recurrence bar means.
"""

from __future__ import annotations

import json
import os
from typing import Any, Iterable, Optional, Sequence

from .channels import ChannelReading

DEFAULT_REGISTRY_PATH = os.path.join(os.path.dirname(__file__),
                                     "transient_registry.jsonl")
DEFAULT_REGISTRY_PATH = os.path.abspath(DEFAULT_REGISTRY_PATH)
# Deliberately NOT imported from .metrics_archive: that module is
# untracked in git (present in the live tree, absent from a clean
# checkout), so transients must not depend on it. The archive format
# is one JSON record per line, {"pass_id", "timestamp_utc", "channel",
# "metrics", "anomaly_flag", "offline"} -- read_archive_history parses
# that format directly, with the same torn-line tolerance.
DEFAULT_ARCHIVE_PATH = os.path.join(os.path.dirname(__file__),
                                    "metrics_archive.jsonl")
DEFAULT_ARCHIVE_PATH = os.path.abspath(DEFAULT_ARCHIVE_PATH)

MIN_HARMONICS_TRANSIENT = 3
F0_CLUSTER_TOL = 0.02          # +/-2%, same tolerance as the persistence gate
MIN_DAYS_STACK = 3             # harmonic_stack / structured_tone recurrence
MIN_DAYS_SPIKE = 5             # null_spike recurrence (fixed watch set)
UNLISTED_TOL = 0.005           # +/-0.5% same-tone tolerance (full-spectrum)
MIN_DAYS_UNLISTED = 3          # unlisted_tone recurrence
UNLISTED_MIN_EXCESS_DB = 18.0  # registry emission bar (screen records at 12)
UNLISTED_MAX_PER_SURVEY = 5    # strongest few only; the archive keeps all


# --------------------------------------------------------------------------
# extraction: readings -> registry entries
# --------------------------------------------------------------------------

def _unlisted_tone_entries(metrics: dict, ts: str) -> list[dict]:
    """Registry entries from one full_spectrum reading's screen.

    Shared by live extraction and archive-history reconstruction so
    both apply the same emission rules: recurring-unlisted and
    prominent findings, deduplicated by frequency (within
    +/-0.5%), excess >= UNLISTED_MIN_EXCESS_DB, strongest
    UNLISTED_MAX_PER_SURVEY only. The full screen stays in the
    metrics archive regardless; the registry keeps the few that
    could earn a recurrence pattern.
    """
    screen = metrics.get("screen") or {}
    cands: list[dict] = []
    for r in screen.get("recurring_unlisted") or []:
        cands.append({"freq_hz": float(r["freq_hz"]),
                      "excess_db": float(r["excess_db"]),
                      "in_both_captures": True})
    for r in screen.get("prominent") or []:
        cands.append({"freq_hz": float(r["freq_hz"]),
                      "excess_db": float(r["excess_db"]),
                      "in_both_captures": False})
    cands = [c for c in cands
             if c["excess_db"] >= UNLISTED_MIN_EXCESS_DB]
    cands.sort(key=lambda c: -c["excess_db"])
    out: list[dict] = []
    for c in cands:
        dup = next((e for e in out
                    if abs(e["f0_hz"] - c["freq_hz"]) / c["freq_hz"]
                    <= UNLISTED_TOL), None)
        if dup is not None:
            dup["in_both_captures"] = bool(
                dup["in_both_captures"] or c["in_both_captures"])
            continue
        out.append({
            "ts": ts,
            "kind": "unlisted_tone",
            # f0_hz key, as with structured_tone: the clustering
            # and history code reads one key for every tone kind.
            "f0_hz": c["freq_hz"],
            "excess_db": c["excess_db"],
            "in_both_captures": c["in_both_captures"],
            "stream_name": metrics.get("stream_name"),
            "now_playing": metrics.get("now_playing"),
            "provenance": metrics.get("provenance"),
        })
        if len(out) >= UNLISTED_MAX_PER_SURVEY:
            break
    return out


def extract_transients(readings: Sequence[ChannelReading]) -> list[dict]:
    """Structured transients worth keeping from one survey's readings."""
    out: list[dict] = []
    for r in readings:
        if r.offline:
            continue
        m = r.metrics or {}
        if r.channel == "harmonic_resonance":
            caps = [m.get("capture_1") or {}, m.get("capture_2") or {}]
            best = max(caps, key=lambda c: c.get("n_harmonics", 0))
            if best.get("n_harmonics", 0) >= MIN_HARMONICS_TRANSIENT \
                    and best.get("fundamental_hz"):
                out.append({
                    "ts": r.timestamp_utc,
                    "kind": "harmonic_stack",
                    "f0_hz": best["fundamental_hz"],
                    "n_harmonics": best["n_harmonics"],
                    "persistent": bool(m.get("persistent")),
                    "stream_name": m.get("stream_name"),
                    "now_playing": m.get("now_playing"),
                    "provenance": m.get("provenance"),
                })
        elif r.channel == "radio_stream":
            spikes = m.get("spikes") or []
            perf = m.get("perfection") or {}
            if spikes:
                out.append({
                    "ts": r.timestamp_utc,
                    "kind": "null_spike",
                    "freqs_hz": sorted({round(float(s["freq_hz"]))
                                        for s in spikes}),
                    "perfection_verdict": perf.get("verdict"),
                    "stream_name": m.get("stream_name"),
                    "now_playing": m.get("now_playing"),
                    "provenance": m.get("provenance"),
                })
            if perf.get("verdict") == "structured":
                out.append({
                    "ts": r.timestamp_utc,
                    "kind": "structured_tone",
                    "f0_hz": perf.get("f0_median_hz"),
                    "perfection_score": perf.get("perfection_score"),
                    "stream_name": m.get("stream_name"),
                    "now_playing": m.get("now_playing"),
                    "provenance": m.get("provenance"),
                })
        elif r.channel == "full_spectrum":
            out.extend(_unlisted_tone_entries(m, r.timestamp_utc))
    return out


# --------------------------------------------------------------------------
# storage
# --------------------------------------------------------------------------

def append_transients(entries: Iterable[dict],
                      path: str = DEFAULT_REGISTRY_PATH) -> int:
    """Append entries as JSONL; returns how many were written."""
    entries = list(entries)
    if not entries:
        return 0
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    return len(entries)


def read_registry(path: str = DEFAULT_REGISTRY_PATH) -> list[dict]:
    """All registry entries in append order ([] if absent)."""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def read_archive_history(path: str = DEFAULT_ARCHIVE_PATH) -> list[dict]:
    """Transient-shaped history reconstructed from the metrics archive.

    The registry is append-only but it is rotated: a rotation wipes the
    history a "first-time" claim is checked against. The per-pass
    metrics archive (``metrics_archive.jsonl``) survives rotations and
    holds the same raw material the registry was extracted from, so the
    shapes it contains can be rebuilt in registry-entry form:

    * ``harmonic_stack`` -- a ``harmonic_resonance`` capture with
      >= ``MIN_HARMONICS_TRANSIENT`` harmonics on a fundamental.
    * ``structured_tone`` -- a ``radio_stream`` record whose perfection
      verdict is ``"structured"``.
    * ``unlisted_tone`` -- a ``full_spectrum`` record's screen
      findings, under the same emission rules as live extraction.

    Offline records never contribute (same rule as the registry).
    Missing archive file -> []. A torn line never kills the read.
    Note the archive's own coverage: the survey CLI stopped appending
    to it on 2026-11-14, so history reconstructed this way ends there
    -- it still covers every pre-rotation shape, which is exactly the
    gap this exists to close.
    """
    if not os.path.exists(path):
        return []
    out: list[dict] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue  # a torn line never kills the whole archive
            _archive_history_append(out, rec)
    return out


def _archive_history_append(out: list[dict], rec: dict) -> None:
    """One archive record -> zero or more history entries (in place)."""
    if rec.get("offline"):
        return
    ts = rec.get("timestamp_utc")
    if not ts:
        return
    m = rec.get("metrics") or {}
    if rec.get("channel") == "harmonic_resonance":
        for cap in (m.get("capture_1") or {}, m.get("capture_2") or {}):
            f0 = cap.get("fundamental_hz")
            n = cap.get("n_harmonics", 0)
            if f0 and n >= MIN_HARMONICS_TRANSIENT:
                out.append({
                    "ts": ts,
                    "kind": "harmonic_stack",
                    "f0_hz": f0,
                    "n_harmonics": n,
                    "persistent": bool(m.get("persistent")),
                    "stream_name": m.get("stream_name"),
                    "now_playing": m.get("now_playing"),
                    "provenance": m.get("provenance"),
                    "source": "metrics_archive",
                })
    elif rec.get("channel") == "radio_stream":
        perf = m.get("perfection") or {}
        if perf.get("verdict") == "structured" and perf.get("f0_median_hz"):
            out.append({
                "ts": ts,
                "kind": "structured_tone",
                "f0_hz": perf.get("f0_median_hz"),
                "perfection_score": perf.get("perfection_score"),
                "stream_name": m.get("stream_name"),
                "now_playing": m.get("now_playing"),
                "provenance": m.get("provenance"),
                "source": "metrics_archive",
            })
    elif rec.get("channel") == "full_spectrum":
        # same emission rules as live extraction, so history and
        # registry entries are comparable shapes
        for e in _unlisted_tone_entries(m, ts):
            e["source"] = "metrics_archive"
            out.append(e)


# --------------------------------------------------------------------------
# recurrence scan
# --------------------------------------------------------------------------

def _day(ts: str) -> str:
    return (ts or "")[:10]


def _cluster_f0(entries: list[dict],
                tol: float = F0_CLUSTER_TOL) -> list[list[dict]]:
    """Greedy f0 clusters: sorted walk, members within tol of the seed."""
    pts = sorted((e for e in entries if e.get("f0_hz")),
                 key=lambda e: float(e["f0_hz"]))
    clusters: list[list[dict]] = []
    for e in pts:
        f = float(e["f0_hz"])
        if clusters:
            seed = float(clusters[-1][0]["f0_hz"])
            if abs(f - seed) / seed <= tol:
                clusters[-1].append(e)
                continue
        clusters.append([e])
    return clusters


def find_recurrences(entries: Sequence[dict],
                     history: Optional[Sequence[dict]] = None) -> list[dict]:
    """Shapes that keep coming back on separate days.

    Returns pattern dicts (kind, key, count, distinct_days, first/last
    seen). A pattern is a prompt for a human look, never a detection.

    ``history`` is an optional list of older transient-shaped entries
    (see ``read_archive_history``) from before the current registry's
    start. It is consulted only for the previously-logged verdict: a
    pattern whose f0 matches a history entry of the same kind within
    the kind's tolerance (+/-2% stacks/tones, +/-0.5% unlisted)
    gets ``previously_logged=True`` plus ``history_count``,
    ``history_days`` and first/last seen in the archive. History is
    never merged into ``count`` / ``distinct_days``: archive rows are
    per-capture, registry rows are per-survey best captures, and
    mixing the two would inflate both. With ``history=None`` every
    pattern reports ``previously_logged=False`` (previous behaviour).
    """
    patterns: list[dict] = []

    def _history_match(p: dict, tol: float = F0_CLUSTER_TOL) -> None:
        hist = [h for h in (history or [])
                if h.get("kind") == p["kind"] and h.get("f0_hz")
                and abs(float(h["f0_hz"]) - p["f0_hz"]) / p["f0_hz"]
                <= tol]
        days = sorted({_day(h["ts"]) for h in hist})
        p["history_count"] = len(hist)
        p["history_days"] = len(days)
        p["history_first_seen"] = (min(h["ts"] for h in hist)
                                   if hist else None)
        p["history_last_seen"] = (max(h["ts"] for h in hist)
                                  if hist else None)
        p["previously_logged"] = len(hist) > 0

    for kind, tol, min_days in (
            ("harmonic_stack", F0_CLUSTER_TOL, MIN_DAYS_STACK),
            ("structured_tone", F0_CLUSTER_TOL, MIN_DAYS_STACK),
            ("unlisted_tone", UNLISTED_TOL, MIN_DAYS_UNLISTED)):
        same = [e for e in entries if e.get("kind") == kind]
        for cluster in _cluster_f0(same, tol=tol):
            days = sorted({_day(e["ts"]) for e in cluster})
            if len(days) >= min_days:
                f0s = sorted(float(e["f0_hz"]) for e in cluster)
                pat = {
                    "kind": kind,
                    "f0_hz": f0s[len(f0s) // 2],
                    "count": len(cluster),
                    "distinct_days": len(days),
                    "first_seen": min(e["ts"] for e in cluster),
                    "last_seen": max(e["ts"] for e in cluster),
                }
                _history_match(pat, tol=tol)
                patterns.append(pat)

    spike_groups: dict[tuple, list[dict]] = {}
    for e in entries:
        if e.get("kind") == "null_spike":
            spike_groups.setdefault(tuple(e.get("freqs_hz") or []),
                                    []).append(e)
    for freqs, group in spike_groups.items():
        days = sorted({_day(e["ts"]) for e in group})
        if len(days) >= MIN_DAYS_SPIKE:
            patterns.append({
                "kind": "null_spike",
                "freqs_hz": list(freqs),
                "count": len(group),
                "distinct_days": len(days),
                "first_seen": min(e["ts"] for e in group),
                "last_seen": max(e["ts"] for e in group),
                "note": "low-information: fixed watch-frequency set",
                # null spikes are not history-checked: the fixed watch
                # set makes recurrence cheap, and the archive holds the
                # same spikes -- the verdict would add no information.
                "history_count": 0,
                "history_days": 0,
                "history_first_seen": None,
                "history_last_seen": None,
                "previously_logged": False,
            })

    patterns.sort(key=lambda p: (-p["distinct_days"], -p["count"]))
    return patterns


def format_pattern(p: dict) -> str:
    """One-line rendering of a recurrence pattern."""
    if p["kind"] == "null_spike":
        key = "spikes at " + "/".join(str(f) for f in p["freqs_hz"]) + " Hz"
    else:
        key = f"f0 {p['f0_hz']:.1f} Hz"
    line = (f"recurring transient [{p['kind']}]: {key} -- {p['count']}x "
            f"across {p['distinct_days']} days "
            f"({p['first_seen'][:10]} .. {p['last_seen'][:10]})")
    if p.get("note"):
        line += f" ({p['note']})"
    if p.get("previously_logged"):
        line += (f" [previously logged in metrics archive: "
                 f"{p.get('history_count', 0)}x across "
                 f"{p.get('history_days', 0)} days, "
                 f"{(p.get('history_first_seen') or '?')[:10]}.."
                 f"{(p.get('history_last_seen') or '?')[:10]}]")
    return line
