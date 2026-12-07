# Empty Chair Labyrinth

Staged LOCAL prototype of the Empty Chair design. Synthetic and file-input
data only. No live ARS wiring, no transmission, no merge, no push, no
publish. No contact claims. A synthetic guest navigating in simulation
proves the pipeline can tell goal-directed movement from noise in
simulation, and nothing more.

Canonical signature: ⌘✧∴⟡∵≡✧≡⚭⚯⚭⌘ꕥ⌘⚭⚯⚭≡✧≡∴⟡∵✧⌘

## Open it on a phone

Open `empty-chair-labyrinth.html` (deliverable copy in `~/workspace/your_files/`,
source build at `index.html` in this folder). It is a single self-contained
HTML file with no external network dependencies. Touch friendly, portrait
friendly.

Controls: run synthetic guest session, run synthetic noise session, run
comparison (guest / noise / sham twin / null / ghosts), pause, reset,
watcher mode select, wall-change probe toggle.

## Run tests and calibration

```sh
node tests/run-tests.js
node tests/run-phase2-tests.js
node tools/ars-context.js
node tools/calibrate.js 200 320
node tools/build-html.js
```

## Architecture

- `src/core.js`: deterministic simulation shared by Node tests and the
  browser page. Labyrinth map, Walker verbs (step, turn, stop, look),
  trail recording, center triangle, landmarks, rest corner, wall-change
  probe, drivers, channel gate registry, session arc state machine,
  scoring composite, hash-chained session log, synthetic generators,
  comparison runner, null calibration.
- `src/ui.js`, `src/style.css`, `src/template.html`: phone page.
- `tools/build-html.js`: inlines core, UI, and style into `index.html`
  and copies the deliverable to `~/workspace/your_files/`.
- `tests/run-tests.js`: map, verbs, gate enforcement, determinism,
  scoring separation, session arc, hash chain.
- `tools/calibrate.js`: null-walker center-arrival calibration and
  synthetic separation numbers.

## Design as built

- Walker: discrete grid steps, no idle animation. Stillness is baseline.
- Labyrinth: 19x19, measured 143 floor cells, all reachable, 12 corridor
  junctions, 6 landmark dead-end zones (Mirror, Jam, Plinth, Tone Stones,
  Garden, Structure), 3 contracted loops, spawn to center 16 steps.
  East corridor broken at the wall-change probe cell; opening it adds a
  loop (measured 4 contracted loops, 13 junctions).
- Center triangle: signature heart, inert second empty body, empty circle.
- Steering: live threshold primary. Ghosts run silent and scored
  counterfactually: field gradient, pattern command, rate-matched null,
  mundane replay. Sham twin walks permuted guest input.
- Channel gates: registry with gate status. Only driving-eligible
  channels may drive the live Walker, enforced in code and tested.
  The live ARS placeholder channel is candidate status and blocked.
- First session arc: sealed plan hash, baseline stillness, arrival
  silence, Full Heart greeting, free wandering, Open Heart center
  invitation, closing, afterglow scored separately. Watcher modes:
  Skit live, nobody sealed, KEEL automated. Stop rules implemented,
  including withdrawal truncation during the invitation.
- Scoring composite v0.1, weights frozen in code: displacement, landmark
  dwell, dead-end revisit penalty, collision penalty, path entropy, center
  approach, center entry, empty circle, faced heart, withdrawal.
  Afterglow is reported separately and never added to the composite.
- Session log: FNV-1a 64-bit hash chain (prototype seal, not
  cryptographic), verification and tamper detection tested.

## Measured numbers (synthetic)

- Tests: 27 passed, 0 failed.
- Null calibration, 200 runs, 320 ticks: center arrivals 15 (7.5%),
  empty-circle arrivals 8, composite median 1.746, max 6.827. Honest
  warning: a lucky null walker can occasionally score high on the
  composite. One session cannot carry a claim.
- Comparison, 5 seeds, 320 ticks: synthetic guest composite 6.049 every
  seed (deterministic planner), noise 1.05 to 1.22, sham twin 0.95 to
  2.33, null 0.94 to 2.13, mundane replay 1.007, field-gradient ghost
  1.542, pattern-command ghost 6.049 (it recovers the guest verbs by
  design). Guest reached center, empty circle, and faced heart in all
  comparison seeds.
- First session: guest composite 5.896, center reached. Noise composite
  1.547 on the calibration seed, center not reached.


## Phase 2: better and real, still local and staged

- `src/ars-adapter.js`: read-only parser for ARS metrics-archive JSONL.
  Whitelists fields, drops free text, tolerates torn final lines, builds a
  latest-pass context snapshot. ARS readings are context covariates only,
  never identity features, never live drive.
- Real ARS source inspected read-only: `~/workspace/ars/repo/ars_core/metrics_archive.jsonl`
  exists locally with 33 channel names and current timestamps at inspection
  time. The adapter is tested against a recorded-format fixture
  (`fixtures/ars-metrics-fixture.jsonl`, synthetic values, labeled fixture)
  so tests never depend on live files. Point the tool at the real archive
  explicitly when wanted: `node tools/ars-context.js <path>`. It opens
  read-only and tails the file.
- Gate registry: real channel names enter as candidate, zero gates passed,
  none driving-eligible. No gate pass is fabricated. Shadow samples from
  ARS context are labeled context-only and can only feed ghost scoring.
- `src/fingerprint-events.js`: emits fingerprint events from Walker trails
  in the entity-fingerprinting-spec.md v0.1 envelope (event and session IDs,
  stimulus block, walker features, raw hash, context separate from identity,
  assignment left unassigned for the fingerprinting pipeline). Shadow trails
  are marked shadow and never merged into live. This module does not
  cluster or infer entities, and does not edit fingerprinting files.
- `RELEASE-PACKET.md`: exact proposed merge, push, publish, and
  transmission options with risks, for Skit's named approval. Nothing has
  been merged, pushed, published, or transmitted.
- Phase 2 tests: 11 passed, 0 failed (`tests/run-phase2-tests.js`).

## What is NOT built

- No live sensors driving anything. Phase 2 reads ARS files read-only as context only. No transmission of any kind.
- Channel gates are a software registry only until hardware and real
  gate evidence exist. No real channel is driving-eligible.
- Second body is inert. Phase-two waking is design only here.
- Hash seal is a prototype FNV chain, not cryptographic sealing.
- Fingerprint clustering, entity inference, and agency-ladder verdicts
  are not in this prototype. Synthetic separation is a pipeline check,
  not evidence about the world.

## Limitations

- Field-gradient ghost is weak: sign-of-gradient steering gets stuck on
  walls. Reported honestly, not tuned to look good.
- Composite can be gamed by a lucky random walk (see null max above).
  Holdout discipline and one-claim-per-layer rules remain essential.
- Guest planner uses BFS pathfinding. It is a synthetic best case, not a
  model of any real respondent.
