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
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture');
  assert.strictEqual(snap.pass_id, 'fixture-pass-2');
  assert.strictEqual(snap.channelCount, 4);
  assert.strictEqual(snap.contextOnly, true);
  assert.strictEqual(snap.channels.tomsk_schumann.stale, true);
  assert.strictEqual(snap.channels.noaa_geomag.signal, 2.8);
});
test('gate registry: real channels candidate, zero gates, none driving-eligible', () => {
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture');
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
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture');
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
  const snap = A.latestContextSnapshot(A.parseMetricsArchive(fixtureText), 'fixture');
  const events = F.emitEvents(run, { arsContext: snap });
  assert.ok(events.length >= 5);
  events.forEach(ev => {
    assert.ok(ev.event_id && ev.session_id);
    assert.ok(ev.stimulus && ev.stimulus.carrier === 'walker_world');
    assert.ok(ev.stimulus.watcher);
    assert.ok(ev.features && ev.features.walker);
    assert.ok(Array.isArray(ev.raw_hashes) && ev.raw_hashes.length === 1);
    assert.strictEqual(ev.assignment.status, 'unassigned_pending_pipeline');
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

console.log('\n' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
process.exit(failed ? 1 : 0);
