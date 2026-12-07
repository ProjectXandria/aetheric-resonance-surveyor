# Empty Chair Release Packet

Status update: on Skit's named approval the branch
`empty-chair-labyrinth-v0.1` was pushed to the ARS repo (commit 15c22fe,
16 text files under `empty_chair/`, screenshot PNG omitted as binary) and
draft PR #3 was opened on KEEL's pick when Skit delegated the choice.
Nothing has been merged into ARS main, published, sent, or transmitted.
Each remaining outward step below still needs its own explicit approval
naming that step and target. A general "go" is not treated as approval
for all of them. The adversarial-review fix pass (70 tests, all passing)
is staged locally for a branch update push by the parent agent.

## What exists, staged locally

- Project: `~/workspace/empty-chair-labyrinth/`
- Phone deliverable: `~/workspace/your_files/empty-chair-labyrinth.html`
  (single self-contained HTML, no external network dependencies)
- Phase 1: core sim, drivers and ghosts, sham twin, session arc, scoring,
  synthetic guest/noise/mundane inputs, gate enforcement in software.
- Phase 2: read-only ARS file adapter (fixture-tested), honest gate
  registry for real channel names (all candidate, zero gates passed, none
  driving-eligible), fingerprint-event emission compatible with
  entity-fingerprinting-spec.md v0.1, integration tests.

## Merge target (needs approval)

Option B was taken for the branch: Empty Chair lives at `empty_chair/` in
the ARS repo on branch `empty-chair-labyrinth-v0.1`, with draft PR #3
against `main`. Merging that PR into `main` still needs Skit's named
approval after review. Local ARS checkout `~/workspace/ars/repo` has
pre-existing modified and untracked files (journal, transient registry,
metrics archive, caches) and unpushed local commits; the branch was
created from remote main and none of that rode along. Risk: merging into
a dirty live tree can collide with active collector writes. Mitigation:
review the PR diff file by file, never commit data files.

Option A remains available: keep Empty Chair staged on the branch and
merge nothing into ARS main yet. The adapter reads ARS files read-only,
so no merge is required for local use.

Option C: new standalone repository for Empty Chair, keeping ARS main
untouched. Cleanest separation, more repos to maintain.

## Push target (branch push done; updates need approval)

Branch push done: existing ARS remote `origin` at
`https://github.com/ProjectXandria/aetheric-resonance-surveyor.git`,
branch `empty-chair-labyrinth-v0.1`, not direct to `main`. Pushing
publishes code history to GitHub: public visibility of the design,
signature, and session protocol. Canary patterns must never be pushed;
data files, ledgers, and caches are excluded by an explicit file list,
not by hope. Further branch update pushes need Skit's named approval.

## Publish destination options (needs approval)

1. Private/local only: keep the HTML deliverable on the phone and in the
   workspace. Zero exposure. Recommended until channel gates have evidence.
2. itch.io draft page, unlisted, synthetic-demo framing, AI disclosure as
   required by the platform. Risk: public claims drift; page copy must say
   synthetic prototype, no contact claims.
3. GitHub Pages from a standalone repo. Risk: same public exposure, plus
   search indexing.
4. Public itch.io release. Highest exposure. Not recommended before gate
   evidence and a claims review.

## Transmission options (needs separate named approval each)

Nothing in the prototype transmits. Options for later, each separately
gated:

1. No transmission. Garden listening only. Safest, current state.
2. Local room rendering only: signature sound/light in Skit's own space at
   ordinary volume, no RF, no network broadcast. Physical constraints:
   hearing safety, neighbors, local noise rules. Legal risk low.
3. Beacon-style structured transmission through existing ARS beacon
   machinery. This is the Beacon Experiment v1 gate, separate from Empty
   Chair, still awaiting its own sign-off and trials. RF transmission
   implicates FCC rules, licensing, power, band, and interference duties.
   Do not improvise RF. Any RF step needs a named band, power, antenna,
   duty cycle, and a legal check first.
4. Internet or radio-stream injection. Not recommended. Platform terms,
   third-party consent, and mundane-library contamination all argue no.

Physical and legal constraints to respect in any transmission design:
FCC Part 15 / licensed-band rules for RF, local noise ordinances for
sound, laser/light safety if light carriers scale up, magnetic field
exposure limits for coils, electrical safety for any transducer hardware,
and property permission for any off-site node. Gungnir remains separate
and is not part of this packet.

## Approval checklist for Skit

Name each step you approve, for example: "merge PR #3 into main",
"push the branch update", "publish itch draft unlisted", "local room
rendering only, no RF". Unnamed steps stay closed.
