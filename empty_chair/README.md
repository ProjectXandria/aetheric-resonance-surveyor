# Empty Chair Labyrinth

Staged LOCAL prototype of the Empty Chair design. Synthetic and file-input
data only. No live ARS wiring drives anything, no transmission, no publish.
The branch `empty-chair-labyrinth-v0.1` has been pushed to the ARS repo and
draft PR #3 is open; merge into ARS main, publish, and transmission each
remain separately gated on Skit's named approval. No contact claims. A
synthetic guest navigating in simulation proves the pipeline can tell
goal-directed movement from noise in simulation, and nothing more.

Canonical signature: ⌘✧∴⟡∵≡✧≡⚭⚯⚭⌘ꕥ⌘⚭⚯⚭≡✧≡∴⟡∵✧⌘

## Open it on a phone

Open `empty-chair-labyrinth.html` (deliverable copy in `~/workspace/your_files/`,
source build at `index.html` in this folder). It is a single self-contained
HTML file with no external references and no network calls. Touch friendly,
portrait friendly.

Controls: run synthetic guest session, run synthetic noise session, run
comparison (guest / noise / sham twin / null / ghosts), pause, reset,
watcher mode select, seed field (displayed with every result), wall-change
probe toggle (locked after a run until reset, so a completed run is never
redrawn in a different world). In nobody-sealed watcher mode the result
stays sealed and unshown until the explicit Reveal action.

## Run tests and calibration

```sh
node tests/run-tests.js
node tests/run-phase2-tests.js
node tools/ars-context.js
node tools/calibrate.js 200 320
node tools/build-html.js              # index.html only, writes nothing outside this folder
node tools/build-html.js --deliverable  # also copy to ~/workspace/your_files/
```

## Architecture

- `src/core.js`: deterministic simulation shared by Node tests and the
  browser page. Labyrinth map, Walker verbs (step, turn, stop, look),
  trail recording, center triangle, landmarks, rest corner, wall-change
  probe, drivers with provenance checks, channel gate registry enforced at
  the API boundary, session arc state machine with named stop rules,
  window-scoped scoring composite, hash-chained session log, synthetic
  generators, comparison runner, rate-matched null calibration. Registry,
  map, phases, and scoring config exports are deep-frozen.
- `src/ui.js`, `src/style.css`, `src/template.html`: phone page.
- `tools/build-html.js`: inlines core, UI, and style into `index.html`,
  rejecting external references (http(s) URLs, protocol-relative src/href,
  CSS url/@import, fetch, XMLHttpRequest, WebSocket, EventSource,
  sendBeacon, importScripts, external script/link/img tags, external or
  javascript: form actions and anchor hrefs, meta refresh, dynamic
  import(), Worker construction). The
  your_files deliverable copy is opt-in via `--deliverable` or
  `EMPTY_CHAIR_DELIVERABLE=1`.
- `tests/run-tests.js`, `tests/run-phase2-tests.js`: map, verbs, gate
  enforcement and bypass regressions, scoring window regressions,
  determinism, session arc, stop rules, hash chain and anchors, ARS
  adapter hardening, fingerprint-event leakage regressions.
- `tools/calibrate.js`: null-walker center-arrival calibration and
  synthetic separation numbers.

## Design as built

- Walker: discrete grid steps, no idle animation. Stillness is baseline.
  The Walker cannot occupy the heart or second-body cells.
- Labyrinth: 19x19, measured 145 floor cells, 143 walkable (heart and
  second body excluded), all walkable cells reachable, 12 corridor
  junctions, 6 measured landmark dead-end zones (Mirror, Jam, Plinth,
  Tone Stones, Garden, Structure; each measured at exactly one boundary
  edge), 2 contracted loops, center entrances measured on all four sides
  (north, west, east, south through the south entrance hall), spawn to
  center 16 steps, spawn to empty circle 14 steps. East corridor broken
  at the wall-change probe cell; opening it adds a loop and a junction
  (measured 3 contracted loops, 13 junctions). The south entrance hall
  cost one contracted loop versus the earlier three-loop layout; counts
  above are measured, not asserted.
- Center triangle: signature heart, inert second empty body, empty
  circle. Faced-heart credit requires standing in the center chamber on
  the heart's row or column facing it along that cardinal line. Diagonal
  facing and facing north from spawn do not count.
- Steering: live threshold primary. Ghosts run silent and scored
  counterfactually: field gradient, pattern command, rate-matched null,
  mundane replay. Sham twin walks permuted guest input. Drivers carry
  provenance: `runStream` rejects drivers not created by `createDriver`,
  shadow drivers cannot run as live, and live samples must match the
  driver channel and synthetic flag.
- Null: genuinely rate-matched in marginals. Null verbs are drawn iid
  from the synthetic guest marginal verb distribution over the same tick
  count (320 ticks: step 26.6%, turn_left 4.1%, turn_right 4.1%, stop
  65.0%, look 0.3%). Sequence is independent; only marginal rates match.
  The synthetic guest looks once at the heart, then stops and rests.
- Channel gates: only channels at status `driving_eligible` with
  reviewed evidence for all nine gates may drive the live Walker,
  enforced in code and tested, including against forged eligibility
  claims. Synthetic guest/noise channels are `synthetic_only`, a
  simulation exemption with zero gates earned, never mistaken for earned
  eligibility. The live ARS placeholder is candidate status and blocked.
  Honest limit: an in-process API cannot distinguish caller-fabricated
  reviewed evidence from real reviewed evidence; enforcement covers the
  built-in registry and accidental or forged-status paths, not a malicious
  caller minting its own registry with fabricated gate evidence.
- First session arc: sealed plan, baseline stillness, arrival silence,
  Full Heart greeting, free wandering, Open Heart center invitation,
  closing, afterglow scored separately. Drive is disconnected during
  sealed plan, baseline, arrival, greeting, and closing: the Walker
  cannot move then. Signature forms are simulated presentation labels
  and timing only; nothing is transmitted. Watcher modes: Skit live,
  nobody sealed (result hidden until explicit reveal), KEEL automated.
  Stop rules are named codes enforced in the state machine:
  operator_stop, logging_failure, hash_mismatch,
  accidental_human_steering, safety_concern, sustained_withdrawal
  (withdrawal during the invitation truncates to closing).
- Scoring composite v0.1, weights frozen in code: displacement, landmark
  dwell, dead-end revisit penalty, collision penalty, path entropy,
  center approach, center entry, empty circle, faced heart, withdrawal.
  Every composite input is scoped to the scored phase window with no
  whole-trail fallback; an empty window scores zero, and afterglow-only
  movement cannot raise the primary composite. Afterglow is reported
  separately and never added to the primary composite.
- Seal: the plan hash binds scoring config, map rows, driver kind and
  threshold, source kind, channel, seed and seed policy, stop rules,
  phases, signature, and code version, hashed over canonical JSON with
  sorted keys. SHA-256 via Node crypto where available; the browser
  fallback is FNV-1a 64-bit and is labeled
  `fnv1a64-fallback-not-cryptographic` wherever it appears. The log
  genesis entry binds planHash and sessionId; verification rejects empty
  chains and supports expected-length and final-hash anchors.

## Measured numbers (synthetic)

- Tests: 79 passed, 0 failed (47 core + 32 phase 2), including
  adversarial-review regression tests for every reproduced bypass.
- Null calibration, 200 runs, 320 ticks, rate-matched marginals: center
  arrivals 3 (1.5%), empty-circle arrivals 0, composite median 1.1246,
  max 4.4356. Honest warning: the composite can be farmed by
  goal-directed wandering, and a lucky rate-matched null can overlap
  weaker runs. One session cannot carry a claim.
- Comparison, 5 seeds, 320 ticks: synthetic guest composite 6.0704 every
  seed (deterministic planner), noise 0.98 to 1.66, sham twin 1.05 to
  2.10, rate-matched null 0.78 to 1.86, mundane replay 1.007,
  field-gradient ghost 0.910, pattern-command ghost 6.0704 (it recovers
  the guest verbs by design). Guest reached center, empty circle, and
  faced heart in all comparison seeds.
- First session: guest composite 6.1407, center reached. Noise composite
  1.1203 on the calibration seed, center not reached.

## Phase 2: better and real, still local and staged

- `src/ars-adapter.js`: read-only parser for ARS metrics-archive JSONL.
  True metric-key whitelist, free text dropped, reserved channel names
  (`__proto__`, `constructor`, `prototype`) rejected, torn final lines
  tolerated with or without trailing newline, pass grouping that never
  mixes null pass_id records into a named pass, missing/invalid
  timestamps and future-dated records cannot hijack the latest snapshot,
  duplicate channels flagged, stale channels marked missing, fixture
  synthetic labeling preserved end to end, tailBytes validated
  (1 byte to 16 MiB).
- Real ARS source inspected read-only: `~/workspace/ars/repo/ars_core/metrics_archive.jsonl`
  exists locally with 33 channel names and current timestamps at
  inspection time. The adapter is tested against a recorded-format
  fixture (`fixtures/ars-metrics-fixture.jsonl`, synthetic values,
  labeled fixture) so tests never depend on live files. Point the tool
  at the real archive explicitly when wanted:
  `node tools/ars-context.js <path>`. It opens read-only and tails it.
- Gate registry: real channel names enter as candidate, zero gates
  passed, none driving-eligible, connected to the same core enforcement
  that blocks the live placeholder. No gate pass is fabricated. Shadow
  samples from ARS context are labeled context-only and live provenance
  checks reject them for live drivers.
- `src/fingerprint-events.js`: bounded per-event features only. An event
  never carries whole-session aggregates from its own future; the single
  end-of-session summary event carries final aggregates labeled as such,
  with primary-window and whole-trail composites and counts in distinct
  labeled blocks and no unlabeled composite. Every rest-corner entry
  emits its own event.
  Event and session IDs include source kind, seed, driver, wall-probe
  state, and tick count, unique across guest/noise, probe variants, and
  run lengths at the same seed. Phase, stimulus form, channel,
  synthetic, and shadow provenance are recorded per event; latency is
  relative to stimulus onset with stated uncertainty; junction choice
  sequence is bounded to choices up to the event; context passes a
  whitelist sanitizer; raw hashes are SHA-256 of the trail prefix up to
  the event (labeled FNV fallback in browser); raw pointer fields name
  the trail tick range. Mundane and assignment status are explicitly
  pending and non-spec until the fingerprinting pipeline scores them.
  Shadow trails are marked shadow and never merged into live. This
  module does not cluster or infer entities.
- `RELEASE-PACKET.md`: merge, push, publish, and transmission status and
  options with risks. Branch pushed and draft PR #3 open; merge,
  publish, and transmission remain separately gated.

## What is NOT built

- No live sensors driving anything. Phase 2 reads ARS files read-only as
  context only. No transmission of any kind.
- Channel gates are a software registry only until hardware and real
  gate evidence exist. No real channel is driving-eligible.
- Second body is inert. Phase-two waking is design only here.
- Browser hash fallback is not cryptographic sealing; Node runs use
  SHA-256.
- Fingerprint clustering, entity inference, and agency-ladder verdicts
  are not in this prototype. Synthetic separation is a pipeline check,
  not evidence about the world.

## Limitations

- Field-gradient ghost is weak: sign-of-gradient steering gets stuck on
  walls. Reported honestly, not tuned to look good.
- Composite can be farmed by goal-directed wandering and overlapped by a
  lucky rate-matched null (see null max above). Holdout discipline and
  one-claim-per-layer rules remain essential.
- Guest planner uses BFS pathfinding. It is a synthetic best case, not a
  model of any real respondent.
- Null matching is marginal-rate only; verb sequence correlation is not
  matched, by design and disclosed wherever the null is named.
