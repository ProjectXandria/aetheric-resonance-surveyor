#!/usr/bin/env node
// Phase 2 integration tests: ARS adapter, gate registry, fingerprint events.
// Fixture data only in tests. No network, no credentials, no transmission.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const C = require('../src/core.js');
const A = require('../src/ars-adapter.js');
const F = require('../src/fingerprint-events.js');

let passed = 0, failed = 0;
function test(name, fn) {
  try { fn(); passed++; console.log('PASS', name); }
  catch (e) { failed++; console.log('FAIL', name, '-', e.message); }
}

const NOW = { nowUtc: '2026-12-07T09:00:00Z' };
const fixtureText = fs.readFileSync(
  path.join(__dirname, '..', 'fixtures', 'ars-metrics-fixture.jsonl'), 'utf8');

test('adapter parses ARS-format fixture records', () => {
  const parsed = A.parseMetricsArchive(fixtureText);
  assert.strictEqual(parsed.records.length, 8);
  assert.strictEqual(parsed.malformedLines, 0);
});
test('adapter tolerates torn final line', () => {
  const parsed = A.parseMetricsArchive(fixtureText + '{"pass_id":"x","chan');
  assert.strictEqual(parsed.records.length, 8);
  assert.strictEqual(parsed.tornLines, 1);
});
test('adapter whitelists fields and drops free text', () => {
  const parsed = A.parseMetricsArchive(fixtureText);
  const radio = parsed.records.find(r => r.channel === 'radio_stream');
  assert.ok(radio);
  assert.ok(!radio.metricKeys.includes('now_playing'));
  assert.ok(!JSON.stringify(parsed).includes('FIXTURE TITLE'));
});
test('latest snapshot picks latest pass and marks missing honestly', () => {
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture', NOW);
  assert.strictEqual(snap.pass_id, 'fixture-pass-2');
  assert.strictEqual(snap.channelCount, 4);
  assert.strictEqual(snap.contextOnly, true);
  assert.strictEqual(snap.channels.tomsk_schumann.stale, true);
  assert.strictEqual(snap.channels.noaa_geomag.signal, 2.8);
});
test('gate registry: real channels candidate, zero gates, none driving-eligible', () => {
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture', NOW);
  const reg = A.gateRegistryFromSnapshot(snap);
  const names = Object.keys(reg);
  assert.ok(names.length >= 4);
  names.forEach(n => {
    assert.strictEqual(reg[n].status, 'candidate', n);
    assert.strictEqual(reg[n].gatesPassed, 0, n);
    assert.strictEqual(reg[n].drivingEligible, false, n);
    assert.strictEqual(A.assertNotDrivingEligible(reg, n), true);
  });
});
test('core gate enforcement still blocks live ARS placeholder', () => {
  assert.throws(() => C.createLiveDriver('live_ars_placeholder'), /may not drive/);
});
test('shadow sample from ARS context is labeled not driving-eligible', () => {
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture', NOW);
  const s = A.shadowSampleFromSnapshot(snap, 3);
  assert.strictEqual(s.contextOnly, true);
  assert.strictEqual(s.drivingEligible, false);
  assert.strictEqual(s.source, 'ars_context_shadow_only');
  // Ghost can score it counterfactually; live threshold driver is not used.
  const w = C.runStream(C.createDriver('ghost_gradient'), [s, s, s]);
  assert.ok(w.trail.length === 4);
});
test('fingerprint events carry spec envelope fields', () => {
  const run = C.runFirstSession('fp-seed', 'guest', {});
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture', NOW);
  const events = F.emitEvents(run, { arsContext: snap });
  assert.ok(events.length >= 5);
  events.forEach(ev => {
    assert.ok(ev.event_id && ev.session_id);
    assert.ok(ev.stimulus && ev.stimulus.carrier === 'walker_world');
    assert.ok(ev.stimulus.watcher);
    assert.ok(ev.features && ev.features.walker);
    assert.ok(Array.isArray(ev.raw_hashes) && ev.raw_hashes.length === 1);
    assert.strictEqual(ev.assignment.status, 'pending_unassigned');
    assert.strictEqual(ev.assignment.spec_status, 'non_spec_pending');
    assert.strictEqual(ev.mundane_library.status, 'pending_not_scored');
    assert.strictEqual(ev.assignment.mundane, null);
    assert.strictEqual(ev.context_is_identity, false);
    assert.strictEqual(ev.driver.merged_into_live, false);
    assert.strictEqual(ev.synthetic, true);
  });
  const kinds = events.map(e => e.event_kind);
  assert.ok(kinds.includes('center_entry'));
  assert.ok(kinds.includes('empty_circle_occupied'));
  assert.ok(kinds.includes('session_trail_summary'));
});
test('shadow trail events are marked shadow and separate', () => {
  const cmp = C.runComparison('fp-shadow', 320);
  const run = { walker: cmp.results.ghost_pattern.walker, score: cmp.results.ghost_pattern.score, seed: 'fp-shadow', syntheticOnly: true };
  const events = F.emitEvents(run, { driverKind: 'ghost_pattern' });
  events.forEach(ev => {
    assert.strictEqual(ev.driver.shadow, true);
    assert.strictEqual(ev.driver.merged_into_live, false);
  });
});
test('noise session emits events without center claims', () => {
  const run = C.runFirstSession('fp-noise', 'noise', {});
  const events = F.emitEvents(run, {});
  const kinds = events.map(e => e.event_kind);
  if (!run.score.centerEntered) assert.ok(!kinds.includes('center_entry'));
  assert.ok(kinds.includes('session_trail_summary'));
});
test('event emission is deterministic for same run', () => {
  const run = C.runFirstSession('fp-det', 'guest', {});
  const a = JSON.stringify(F.emitEvents(run, {}));
  const b = JSON.stringify(F.emitEvents(run, {}));
  assert.strictEqual(a, b);
});

// --- Adversarial review regressions: adapter hardening ---
function snapOf(lines, opts) {
  return A.latestContextSnapshot(
    A.parseMetricsArchive(lines.join('\n')), 'test', Object.assign({}, NOW, opts || {}));
}
test('REGRESSION adapter does not mix null pass_id into named pass', () => {
  const snap = snapOf([
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"a","metrics":{"z":1}}',
    '{"timestamp_utc":"2026-12-07T08:45:00Z","channel":"b","metrics":{"z":2}}',
    '{"channel":"c","metrics":{"z":3}}'
  ]);
  // Latest group is the null-pass timestamp group alone; a is not mixed in.
  assert.strictEqual(snap.pass_id, null);
  assert.deepStrictEqual(Object.keys(snap.channels), ['b']);
  assert.strictEqual(snap.ungroupedRecords, 1);
});
test('REGRESSION adapter missing timestamps cannot hijack latest pass', () => {
  const snap = snapOf([
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"a","metrics":{"z":1}}',
    '{"pass_id":"p2","channel":"b","metrics":{"z":2}}',
    '{"pass_id":"p3","timestamp_utc":"not-a-date","channel":"c","metrics":{"z":3}}'
  ]);
  assert.strictEqual(snap.pass_id, 'p1');
  assert.deepStrictEqual(Object.keys(snap.channels), ['a']);
});
test('REGRESSION adapter future-dated records cannot hijack snapshot', () => {
  const snap = snapOf([
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"a","metrics":{"z":1}}',
    '{"pass_id":"future","timestamp_utc":"2027-01-01T00:00:00Z","channel":"b","metrics":{"z":9}}'
  ]);
  assert.strictEqual(snap.pass_id, 'p1');
  assert.strictEqual(snap.futureDatedRecords, 1);
  assert.ok(!snap.channels.b);
});
test('REGRESSION adapter duplicate channel flagged, last wins', () => {
  const snap = snapOf([
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"a","metrics":{"z":1}}',
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"a","metrics":{"z":5}}'
  ]);
  assert.strictEqual(snap.channels.a.signal, 5);
  assert.strictEqual(snap.channels.a.duplicate, true);
  assert.strictEqual(snap.channels.a.duplicateCount, 2);
  assert.deepStrictEqual(snap.duplicateChannels, ['a']);
});
test('REGRESSION adapter rejects __proto__ channel, no prototype pollution', () => {
  const parsed = A.parseMetricsArchive(
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"__proto__","metrics":{"z":1}}\n' +
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"constructor","metrics":{"z":1}}');
  assert.strictEqual(parsed.records.length, 0);
  assert.strictEqual(parsed.malformedLines, 2);
  assert.strictEqual({}.polluted, undefined);
});
test('REGRESSION adapter metricKeys is a true whitelist', () => {
  const parsed = A.parseMetricsArchive(
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"a","metrics":{"z":1,"secret_note":"x","now_playing":"y","custom_metric":3}}');
  assert.deepStrictEqual(parsed.records[0].metricKeys, ['z']);
  assert.ok(!JSON.stringify(parsed).includes('secret_note'));
});
test('REGRESSION adapter stale channels are missing', () => {
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture', NOW);
  assert.strictEqual(snap.channels.tomsk_schumann.stale, true);
  assert.strictEqual(snap.channels.tomsk_schumann.missing, true);
});
test('REGRESSION adapter fixture synthetic labeling preserved', () => {
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture', NOW);
  assert.strictEqual(snap.syntheticFixture, true);
  Object.values(snap.channels).forEach(ch => {
    assert.strictEqual(ch.fixture, true);
    assert.strictEqual(ch.synthetic, true);
  });
  const reg = A.gateRegistryFromSnapshot(snap);
  Object.values(reg).forEach(e => assert.strictEqual(e.syntheticFixture, true));
});
test('REGRESSION adapter torn line with trailing newline counted torn', () => {
  const parsed = A.parseMetricsArchive(fixtureText + '{"pass_id":"x","chan\n');
  assert.strictEqual(parsed.tornLines, 1);
  assert.strictEqual(parsed.malformedLines, 0);
  const mid = A.parseMetricsArchive('{"bad\n' + fixtureText);
  assert.strictEqual(mid.malformedLines, 1);
  assert.strictEqual(mid.tornLines, 0);
});
test('REGRESSION adapter tailBytes validation', () => {
  assert.strictEqual(A.validateTailBytes(262144), 262144);
  [0, -1, 1.5, NaN, Infinity, 17 * 1024 * 1024, 'big'].forEach(v => {
    assert.throws(() => A.validateTailBytes(v), /tailBytes/);
  });
});
test('REGRESSION ARS registry connects to core gate enforcement', () => {
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture', NOW);
  const reg = A.gateRegistryFromSnapshot(snap);
  const id = Object.keys(reg)[0];
  assert.throws(() => A.assertDrivingEligible(reg, id), /may not drive/);
  assert.throws(() => C.createDriver('threshold_live', { channelId: id, registry: reg }), /may not drive/);
  assert.throws(() => C.assertDrivingEligible(id, reg), /may not drive/);
  const shadow = A.shadowSampleFromSnapshot(snap, 0);
  const live = C.createLiveDriver('synthetic_guest');
  assert.throws(() => C.runStream(live, [shadow], { live: true }), /provenance mismatch/);
});

// --- Adversarial review regressions: fingerprint events ---
test('REGRESSION first fingerprint event contains no future aggregates', () => {
  const run = C.runFirstSession('fp-leak', 'guest', {});
  const events = F.emitEvents(run, {});
  const first = events[0];
  const text = JSON.stringify(first.features);
  assert.ok(!text.includes('composite'), text);
  assert.ok(!('center_entered' in first.features.walker));
  assert.ok(!('empty_circle' in first.features.walker));
  assert.ok(!('faced_heart' in first.features.walker));
  assert.strictEqual(first.features.walker.center_entered_so_far, false);
  const summary = events[events.length - 1];
  assert.strictEqual(summary.event_kind, 'session_trail_summary');
  assert.ok(summary.features.end_of_session_aggregates.composite_primary_window > 0);
  assert.ok(summary.features.end_of_session_aggregates.composite_whole_trail > 0);
  assert.ok(first.raw_hashes[0].startsWith('sha256:'));
  assert.notStrictEqual(first.raw_hashes[0], summary.raw_hashes[0]);
});
test('REGRESSION fingerprint IDs unique across guest/noise same seed', () => {
  const g = F.emitEvents(C.runFirstSession('same-seed', 'guest', {}), {});
  const n = F.emitEvents(C.runFirstSession('same-seed', 'noise', {}), {});
  assert.notStrictEqual(g[0].session_id, n[0].session_id);
  const ids = g.concat(n).map(e => e.event_id);
  assert.strictEqual(new Set(ids).size, ids.length);
  assert.ok(g[0].session_id.includes('guest'));
  assert.ok(n[0].session_id.includes('noise'));
});
test('REGRESSION fingerprint provenance: phase, stimulus, channel, latency', () => {
  const run = C.runFirstSession('fp-prov', 'guest', { watcherMode: 'skit_live' });
  const events = F.emitEvents(run, {});
  events.forEach(ev => {
    assert.strictEqual(ev.driver.channel_id, 'synthetic_guest');
    assert.strictEqual(ev.stimulus.primary_channel, 'synthetic_guest');
    assert.strictEqual(ev.stimulus.watcher, 'skit_live');
    assert.strictEqual(ev.synthetic, true);
    assert.strictEqual(ev.shadow, false);
    assert.ok(ev.features.latency_ticks >= 0);
    assert.strictEqual(ev.features.latency_uncertainty_ticks, 1);
    assert.ok(Array.isArray(ev.features.walker.junction_choice_sequence));
    assert.ok(ev.raw_pointers[0].tick_range[1] === ev.timestamps.tick);
  });
  const center = events.find(e => e.event_kind === 'center_entry');
  assert.ok(center);
  assert.ok(['free_wandering', 'open_heart_invitation'].includes(center.stimulus.phase));
});
test('REGRESSION fingerprint context whitelist drops unlisted keys', () => {
  const run = C.runFirstSession('fp-ctx', 'guest', {});
  const dirty = { source: 'fixture', pass_id: 'p', timestamp_utc: '2026-12-07T08:45:00Z',
    channelCount: 1, syntheticFixture: true, secret: 'drop-me',
    channels: { a: { signal: 1, signalKey: 'z', missing: false, now_playing: 'drop', evil: 1 },
                '__proto__': { signal: 9 } } };
  const events = F.emitEvents(run, { arsContext: dirty });
  const text = JSON.stringify(events[0].context);
  assert.ok(!text.includes('drop-me') && !text.includes('now_playing') && !text.includes('evil'));
  assert.strictEqual(events[0].context.channels.a.signal, 1);
  assert.strictEqual(events[0].context.syntheticFixture, true);
});

// --- Fix wave 2 regressions ---
test('REGRESSION summary labels primary window vs whole trail distinctly', () => {
  const run = C.runFirstSession('fp-window', 'guest', {});
  const events = F.emitEvents(run, {});
  const agg = events[events.length - 1].features.end_of_session_aggregates;
  assert.ok(!('composite' in agg), 'no unlabeled composite');
  assert.strictEqual(agg.composite_primary_window, run.score.composite);
  assert.strictEqual(agg.primary_window.window, 'primary_window');
  assert.deepStrictEqual(agg.primary_window.window_phases,
    ['free_wandering', 'open_heart_invitation']);
  assert.strictEqual(agg.primary_window.composite, agg.composite_primary_window);
  assert.strictEqual(agg.whole_trail.window, 'whole_trail');
  assert.strictEqual(agg.whole_trail.window_phases, 'all');
  assert.strictEqual(agg.whole_trail.composite, agg.composite_whole_trail);
  assert.strictEqual(agg.whole_trail.trail_points, run.walker.trail.length);
  assert.ok(agg.whole_trail.window_ticks > agg.primary_window.window_ticks);
  assert.ok(!('trail_points' in agg.primary_window));
});
test('REGRESSION fingerprint IDs disjoint across wall-probe variants same seed', () => {
  const closed = C.runComparison('probe-seed', 320, { wallProbeOpen: false });
  const open = C.runComparison('probe-seed', 320, { wallProbeOpen: true });
  const a = F.emitEvents(closed.results.live_guest, {});
  const b = F.emitEvents(open.results.live_guest, {});
  assert.notStrictEqual(a[0].session_id, b[0].session_id);
  assert.ok(a[0].session_id.includes('probe-closed'), a[0].session_id);
  assert.ok(b[0].session_id.includes('probe-open'), b[0].session_id);
  assert.ok(a[0].session_id.includes('ticks-320'), a[0].session_id);
  const ids = a.concat(b).map(e => e.event_id);
  assert.strictEqual(new Set(ids).size, ids.length);
  const shorter = C.runComparison('probe-seed', 160, { wallProbeOpen: false });
  const c = F.emitEvents(shorter.results.live_guest, {});
  assert.notStrictEqual(a[0].session_id, c[0].session_id);
  assert.ok(c[0].session_id.includes('ticks-160'), c[0].session_id);
});
test('REGRESSION rest_corner_use emits every rest entry', () => {
  const walker = C.createWalker({});
  walker.trail = [
    { x: 9, y: 17, dir: 0, tick: 0, verb: 'spawn', phase: null, collision: false, moved: false },
    { x: 8, y: 17, dir: 3, tick: 1, verb: 'step', phase: null, collision: false, moved: true },
    { x: 9, y: 17, dir: 1, tick: 2, verb: 'step', phase: null, collision: false, moved: true },
    { x: 8, y: 17, dir: 3, tick: 3, verb: 'step', phase: null, collision: false, moved: true },
    { x: 8, y: 16, dir: 0, tick: 4, verb: 'step', phase: null, collision: false, moved: true }
  ];
  const events = F.emitEvents(
    { walker, seed: 'rest-seed', sourceKind: 'guest', driverKind: 'threshold_live',
      channelId: 'synthetic_guest', syntheticOnly: true }, {});
  const rests = events.filter(e => e.event_kind === 'rest_corner_use');
  assert.strictEqual(rests.length, 2);
  assert.deepStrictEqual(rests.map(e => e.timestamps.tick), [1, 3]);
});
test('REGRESSION undated record joining dated snapshot is flagged', () => {
  const snap = snapOf([
    '{"pass_id":"p1","timestamp_utc":"2026-12-07T08:40:00Z","channel":"dated","metrics":{"z":1}}',
    '{"pass_id":"p1","channel":"undated","metrics":{"z":2}}',
    '{"pass_id":"p1","timestamp_utc":"not-a-date","channel":"baddate","metrics":{"z":3}}'
  ]);
  assert.strictEqual(snap.pass_id, 'p1');
  assert.strictEqual(snap.channels.dated.undated, false);
  assert.strictEqual(snap.channels.dated.missing, false);
  assert.strictEqual(snap.channels.undated.undated, true);
  assert.strictEqual(snap.channels.undated.missingTimestamp, true);
  assert.strictEqual(snap.channels.undated.missing, true);
  assert.strictEqual(snap.channels.undated.timestamp_utc, null);
  assert.strictEqual(snap.channels.baddate.undated, true);
  assert.deepStrictEqual(snap.undatedChannels.sort(), ['baddate', 'undated']);
  const reg = A.gateRegistryFromSnapshot(snap);
  assert.strictEqual(reg.ars_undated.undated, true);
  assert.strictEqual(reg.ars_dated.undated, false);
});
test('REGRESSION emitEvents empty trail returns empty array', () => {
  assert.deepStrictEqual(F.emitEvents({ walker: { trail: [] } }, {}), []);
  assert.throws(() => F.emitEvents({}, {}), /requires run\.walker/);
  assert.throws(() => F.emitEvents(null, {}), /requires run\.walker/);
});
test('REGRESSION build-html external patterns and UI seed/watcher hardening', () => {
  const build = fs.readFileSync(path.join(__dirname, '..', 'tools', 'build-html.js'), 'utf8');
  ['external form action', 'meta refresh', 'dynamic import()',
   'Worker construction', 'external anchor href'].forEach(label => {
    assert.ok(build.includes(label), label);
  });
  const ui = fs.readFileSync(path.join(__dirname, '..', 'src', 'ui.js'), 'utf8');
  assert.ok(ui.includes('escapeHtml(runSeed)'), 'seed escaped before innerHTML');
  assert.ok(ui.includes('runWatcher'), 'watcher captured at run time');
  assert.ok(!ui.includes("' | watcher: ' + watcher()"), 'reveal label uses captured watcher');
  assert.ok(ui.includes('runWatcher === \'nobody_sealed\''), 'seal check uses captured watcher');
});

console.log('\n' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
process.exit(failed ? 1 : 0);
