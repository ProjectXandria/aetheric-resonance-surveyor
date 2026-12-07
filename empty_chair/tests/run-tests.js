#!/usr/bin/env node
// Empty Chair Labyrinth tests. Synthetic data only.
const assert = require('assert');
const C = require('../src/core.js');

let passed = 0, failed = 0;
function test(name, fn) {
  try { fn(); passed++; console.log('PASS', name); }
  catch (e) { failed++; console.log('FAIL', name, '-', e.message); }
}

// Map
test('map is 19x19 with all rows 19 wide', () => {
  assert.strictEqual(C.MAP_ROWS.length, 19);
  C.MAP_ROWS.forEach(r => assert.strictEqual(r.length, 19));
});
test('map connectivity: every walkable cell reachable from spawn', () => {
  const s = C.mapStats(false);
  assert.strictEqual(s.floorCells, 145);
  assert.strictEqual(s.walkableCells, 143);
  assert.strictEqual(s.reachableCells, s.walkableCells);
});
test('measured counts: 12 junctions, 6 measured landmark dead ends, 2 loops', () => {
  const s = C.mapStats(false);
  assert.strictEqual(s.corridorJunctions, 12);
  assert.strictEqual(s.landmarkDeadEndZones, 6);
  Object.values(s.landmarkBoundaryEdges).forEach(e => assert.strictEqual(e, 1));
  assert.strictEqual(s.contractedLoops, 2);
});
test('center has four measured entrances', () => {
  const s = C.mapStats(false);
  assert.deepStrictEqual(s.centerEntrances.map(e => e.side).sort(),
    ['east', 'north', 'south', 'west']);
});
test('spawn to center 16 steps, empty circle 14 steps', () => {
  const s = C.mapStats(false);
  assert.strictEqual(s.spawnToCenterSteps, 16);
  assert.strictEqual(s.spawnToEmptyCircleSteps, 14);
});
test('wall probe opening adds a loop and keeps connectivity', () => {
  const closed = C.mapStats(false), open = C.mapStats(true);
  assert.strictEqual(open.reachableCells, open.walkableCells);
  assert.strictEqual(open.contractedLoops, 3);
  assert.ok(open.contractedLoops > closed.contractedLoops);
});
test('every landmark center reachable from spawn', () => {
  C.LANDMARKS.forEach(l => {
    assert.ok(Number.isFinite(C.bfsDistance(C.SPAWN, l.center, false)), l.id);
  });
});
test('center triangle: heart and second body are floor but not walkable', () => {
  [C.CENTER.heart, C.CENTER.secondBody, C.CENTER.emptyCircle].forEach(p => {
    assert.ok(C.isFloor(p.x, p.y, false));
  });
  assert.strictEqual(C.isWalkable(C.CENTER.heart.x, C.CENTER.heart.y, false), false);
  assert.strictEqual(C.isWalkable(C.CENTER.secondBody.x, C.CENTER.secondBody.y, false), false);
  assert.strictEqual(C.isWalkable(C.CENTER.emptyCircle.x, C.CENTER.emptyCircle.y, false), true);
});
test('walker cannot step onto heart or second-body cells', () => {
  const w = C.createWalker({});
  w.x = 9; w.y = 8; w.dir = 0; // south of heart, facing it
  C.applyVerb(w, 'step');
  assert.deepStrictEqual([w.x, w.y], [9, 8]);
  assert.strictEqual(w.collisions, 1);
  const w2 = C.createWalker({});
  w2.x = 10; w2.y = 9; w2.dir = 1; // west of second body, facing it
  C.applyVerb(w2, 'step');
  assert.deepStrictEqual([w2.x, w2.y], [10, 9]);
});
test('facedHeart geometry is honest', () => {
  assert.strictEqual(C.facesHeart(9, 17, 0), false); // spawn shaft does not count
  assert.strictEqual(C.facesHeart(8, 10, 0), false); // diagonal does not count
  assert.strictEqual(C.facesHeart(9, 10, 0), true);
  assert.strictEqual(C.facesHeart(8, 7, 1), true);
  assert.strictEqual(C.facesHeart(10, 7, 3), true);
  assert.strictEqual(C.facesHeart(9, 10, 2), false);
});

// Walker verbs
test('walker starts at spawn facing north, still', () => {
  const w = C.createWalker({});
  assert.strictEqual(w.x, 9); assert.strictEqual(w.y, 17); assert.strictEqual(w.dir, 0);
});
test('step moves forward, turn rotates, illegal verb throws', () => {
  const w = C.createWalker({});
  C.applyVerb(w, 'step'); assert.strictEqual(w.y, 16);
  C.applyVerb(w, 'turn_right'); assert.strictEqual(w.dir, 1);
  C.applyVerb(w, 'turn_left'); C.applyVerb(w, 'turn_left'); assert.strictEqual(w.dir, 3);
  assert.throws(() => C.applyVerb(w, 'teleport'));
});
test('step into wall counts collision and does not move', () => {
  const w = C.createWalker({});
  C.applyVerb(w, 'turn_left'); // face west, wall at (8,17)? rest is floor, use south instead
  const w2 = C.createWalker({});
  C.applyVerb(w2, 'turn_right'); C.applyVerb(w2, 'turn_right'); // face south, wall
  const y = w2.y;
  C.applyVerb(w2, 'step');
  assert.strictEqual(w2.y, y); assert.strictEqual(w2.collisions, 1);
});
test('trail records every verb', () => {
  const w = C.createWalker({});
  ['step','turn_left','look','stop'].forEach(v => C.applyVerb(w, v));
  assert.strictEqual(w.trail.length, 5); // spawn + 4
});

// Gate enforcement
test('synthetic channels are synthetic_only with zero gates earned', () => {
  ['synthetic_guest', 'synthetic_noise'].forEach(id => {
    assert.strictEqual(C.CHANNELS[id].status, 'synthetic_only', id);
    assert.strictEqual(C.CHANNELS[id].gatesPassed, 0, id);
    assert.strictEqual(C.CHANNELS[id].syntheticExemption, true, id);
  });
  assert.strictEqual(C.CHANNELS.synthetic_mundane.status, 'synthetic_shadow_only');
});
test('synthetic_only channels may drive live in simulation', () => {
  assert.ok(C.createLiveDriver('synthetic_guest'));
  assert.ok(C.createLiveDriver('synthetic_noise'));
});
test('non-eligible channels are blocked from driving live', () => {
  assert.throws(() => C.createLiveDriver('live_ars_placeholder'), /may not drive/);
  assert.throws(() => C.createLiveDriver('file_input'), /may not drive/);
  assert.throws(() => C.createLiveDriver('synthetic_mundane'), /may not drive/);
  assert.throws(() => C.createLiveDriver('nope'), /unknown channel/);
});
test('ghost drivers are silent', () => {
  ['ghost_gradient','ghost_pattern','null','mundane_replay','sham_twin'].forEach(k => {
    assert.strictEqual(C.createDriver(k).silent, true, k);
  });
});

// Determinism
test('determinism: same seed comparison gives identical scores', () => {
  const a = C.runComparison('det-seed', 320);
  const b = C.runComparison('det-seed', 320);
  Object.keys(a.results).forEach(k => {
    assert.strictEqual(a.results[k].score.composite, b.results[k].score.composite, k);
    assert.strictEqual(a.results[k].walker.x, b.results[k].walker.x, k);
  });
});
test('different seeds give different noise trails', () => {
  const a = C.runComparison('seed-a', 320), b = C.runComparison('seed-b', 320);
  assert.notDeepStrictEqual(
    a.results.noise.walker.trail.map(t => t.x + ',' + t.y),
    b.results.noise.walker.trail.map(t => t.x + ',' + t.y));
});

// Scoring separation
test('synthetic guest separates from noise, sham, and null across 5 seeds', () => {
  for (let i = 1; i <= 5; i++) {
    const cmp = C.runComparison('sep-' + i, 320);
    const g = cmp.results.live_guest.score;
    assert.ok(g.centerEntered, 'guest center seed ' + i);
    assert.ok(g.emptyCircle, 'guest empty circle seed ' + i);
    assert.ok(g.facedHeart, 'guest faced heart seed ' + i);
    ['noise','sham_twin','null','mundane_replay'].forEach(k => {
      assert.ok(g.composite > cmp.results[k].score.composite + 1.0,
        'seed ' + i + ' guest ' + g.composite + ' vs ' + k + ' ' + cmp.results[k].score.composite);
    });
  }
});
test('pattern ghost recovers guest verbs, gradient ghost is weaker (honest)', () => {
  const cmp = C.runComparison('ghost-seed', 320);
  assert.ok(cmp.results.ghost_pattern.score.centerEntered);
  assert.ok(cmp.results.ghost_pattern.score.composite > cmp.results.ghost_gradient.score.composite);
});

// Session arc
test('session arc phases run in approved order to completion', () => {
  const run = C.runFirstSession('arc-seed', 'guest', {});
  assert.strictEqual(run.session.status, 'complete');
  const completed = run.session.log.filter(e => e.type === 'phase_complete').map(e => e.completed);
  assert.deepStrictEqual(completed, C.SESSION_PHASES.map(p => p.id));
});
test('first session guest beats first session noise', () => {
  const g = C.runFirstSession('fs-seed', 'guest', {});
  const n = C.runFirstSession('fs-seed', 'noise', {});
  assert.ok(g.score.composite > n.score.composite + 1.0,
    g.score.composite + ' vs ' + n.score.composite);
  assert.ok(g.score.centerEntered);
});
test('mundane source is gate-blocked from live driving in session', () => {
  const run = C.runFirstSession('fs-seed', 'mundane', {});
  assert.ok(run.gateBlocked && /may not drive/.test(run.gateBlocked));
});
test('watcher modes validate', () => {
  C.WATCHER_MODES.forEach(m => assert.ok(C.createSession({ watcherMode: m })));
  assert.throws(() => C.createSession({ watcherMode: 'everyone' }));
});
test('stop rule halts session with reason', () => {
  const s = C.createSession({});
  s.operatorStop('operator stop');
  assert.strictEqual(s.status, 'stopped');
  assert.strictEqual(s.stopCode, 'operator_stop');
  assert.strictEqual(s.stopReason, 'operator stop');
});

// Hash chain
test('hash chain verifies and tampering is detected', () => {
  const run = C.runFirstSession('hash-seed', 'guest', {});
  assert.strictEqual(run.hashChain.ok, true);
  const tampered = run.session.log.map(e => Object.assign({}, e));
  tampered[2].type = 'forged';
  assert.strictEqual(C.verifyHashChain(tampered).ok, false);
});
test('plan hash is stable for same plan and changes with watcher', () => {
  const a = C.createSession({ watcherMode: 'keel_automated' });
  const b = C.createSession({ watcherMode: 'keel_automated' });
  const c = C.createSession({ watcherMode: 'skit_live' });
  assert.strictEqual(a.planHash, b.planHash);
  assert.notStrictEqual(a.planHash, c.planHash);
});

// Signature
test('canonical signature and ranks are intact', () => {
  assert.strictEqual(C.SIGNATURE.length, 25);
  assert.strictEqual(C.SIGNATURE_RANKS.length, 25);
  assert.strictEqual(C.SIGNATURE_RANKS[12], 9);
});

// Calibration sanity (small run; full numbers from tools/calibrate.js)
test('null calibration returns sane rates', () => {
  const cal = C.calibrateNull(20, 320, 'test-cal');
  assert.ok(cal.centerArrivalRate >= 0 && cal.centerArrivalRate <= 1);
  assert.strictEqual(cal.runs, 20);
});

// --- Adversarial review regressions ---
test('REGRESSION afterglow-only movement cannot raise primary composite', () => {
  const w = C.createWalker({});
  // Still through primary window, then tour in afterglow only.
  for (let i = 0; i < 10; i++) C.applyStill(w, 'free_wandering');
  const planner = C.createGuestPlanner(false);
  for (let i = 0; i < 200; i++) C.applyVerb(w, planner.verbFor(w), 'afterglow');
  const primary = C.scoreWalker(w, { phases: ['free_wandering', 'open_heart_invitation'] });
  const stillOnly = C.createWalker({});
  for (let i = 0; i < 10; i++) C.applyStill(stillOnly, 'free_wandering');
  const baseline = C.scoreWalker(stillOnly, { phases: ['free_wandering', 'open_heart_invitation'] });
  assert.strictEqual(primary.composite, baseline.composite);
  assert.ok(primary.composite <= 0.6, 'only spawn-distance approach baseline, got ' + primary.composite);
  assert.strictEqual(primary.centerEntered, false);
  assert.strictEqual(primary.landmarkDwell, 0);
  assert.ok(primary.afterglowStepsSeparate > 0);
  const afterglow = C.scoreWalker(w, { phases: ['afterglow'] });
  assert.ok(afterglow.composite > 3);
});
test('REGRESSION empty scoring window scores zero, no whole-trail fallback', () => {
  const run = C.runFirstSession('window-seed', 'guest', {});
  const none = C.scoreWalker(run.walker, { phases: ['no_such_phase'] });
  assert.strictEqual(none.composite, 0);
  assert.strictEqual(none.windowTicks, 0);
  assert.strictEqual(none.minCenterDistance, null);
});
test('REGRESSION threshold_live cannot be created for ineligible channel', () => {
  assert.throws(() => C.createDriver('threshold_live', { channelId: 'live_ars_placeholder' }), /may not drive/);
  assert.throws(() => C.createDriver('threshold_live', {}), /requires a channelId/);
  assert.throws(() => C.createDriver('threshold_live', { channelId: 'synthetic_mundane' }), /may not drive/);
  assert.throws(() => C.createDriver('bogus_kind'), /unknown driver kind/);
});
test('REGRESSION driving_eligible claim without gate evidence is rejected', () => {
  const fake = { status: 'driving_eligible', gatesPassed: 9, gateEvidence: [], synthetic: false };
  assert.throws(() => C.assertChannelDrivingEligible(fake, 'fake'), /lacks reviewed gate evidence/);
  const fake2 = { status: 'driving_eligible', gatesPassed: 3, gateEvidence: [], synthetic: false };
  assert.throws(() => C.assertChannelDrivingEligible(fake2, 'fake2'), /without all 9 gates/);
  const real = { status: 'driving_eligible', gatesPassed: 9, synthetic: false,
    gateEvidence: C.GATE_NAMES.map(g => ({ gate: g, reviewed: true, evidence: 'report-' + g })) };
  assert.strictEqual(C.assertChannelDrivingEligible(real, 'real'), real);
});
test('REGRESSION runStream rejects unprovenanced and shadow-as-live drivers', () => {
  const samples = [{ tick: 0, source: 'synthetic_guest', synthetic: true, step: 0.95, turnLeft: 0, turnRight: 0, look: 0 }];
  assert.throws(() => C.runStream({ kind: 'threshold_live', nextVerb: () => 'step' }, samples), /provenance/);
  assert.throws(() => C.runStream(C.createDriver('null', { seed: 'x' }), samples, { live: true }), /may not run as live/);
  assert.throws(() => C.runStream(C.createDriver('sham_twin'), samples, { live: true }), /may not run as live/);
});
test('REGRESSION runStream rejects live sample provenance mismatch', () => {
  const driver = C.createLiveDriver('synthetic_guest');
  const bad = [{ tick: 0, source: 'live_ars_placeholder', synthetic: false, step: 0.95, turnLeft: 0, turnRight: 0, look: 0 }];
  assert.throws(() => C.runStream(driver, bad, { live: true }), /provenance mismatch/);
  const badFlag = [{ tick: 0, source: 'synthetic_guest', synthetic: false, step: 0.95, turnLeft: 0, turnRight: 0, look: 0 }];
  assert.throws(() => C.runStream(driver, badFlag, { live: true }), /synthetic flag mismatch/);
});
test('REGRESSION registry, map, phases, and config exports are frozen', () => {
  assert.ok(Object.isFrozen(C.CHANNELS));
  assert.ok(Object.isFrozen(C.CHANNELS.live_ars_placeholder));
  assert.ok(Object.isFrozen(C.MAP_ROWS));
  assert.ok(Object.isFrozen(C.SESSION_PHASES));
  assert.ok(Object.isFrozen(C.SESSION_PHASES[0]));
  assert.ok(Object.isFrozen(C.SCORING_CONFIG));
  assert.ok(Object.isFrozen(C.SCORING_CONFIG.weights));
  assert.ok(Object.isFrozen(C.CENTER));
  assert.ok(Object.isFrozen(C.LANDMARKS));
  try { C.CHANNELS.live_ars_placeholder.status = 'driving_eligible'; } catch (e) {}
  assert.strictEqual(C.CHANNELS.live_ars_placeholder.status, 'candidate');
  assert.throws(() => C.createLiveDriver('live_ars_placeholder'), /may not drive/);
});
test('REGRESSION guest stops and rests at goal instead of looking forever', () => {
  const cmp = C.runComparison('rest-seed', 320);
  const g = cmp.results.live_guest;
  assert.strictEqual(g.score.looks, 1);
  assert.ok(g.score.stops > 150, 'stops ' + g.score.stops);
  const tail = g.walker.trail.slice(-50);
  assert.ok(tail.every(t => t.verb === 'stop'));
});
test('REGRESSION null is rate-matched to guest marginal verb distribution', () => {
  const cmp = C.runComparison('null-seed', 320);
  assert.deepStrictEqual(cmp.nullVerbDistribution, cmp.guestVerbDistribution);
  const dist = C.guestVerbDistribution(320, false);
  assert.ok(Math.abs(dist.step - 0.265625) < 1e-9, 'step rate ' + dist.step);
  assert.ok(dist.stop > 0.6);
  assert.throws(() => C.createDriver('null', { verbDistribution: { step: 0.5 } }), /sum to 1/);
});
test('REGRESSION drive-disconnected phases cannot move the walker', () => {
  const run = C.runFirstSession('still-seed', 'guest', {});
  const disconnected = ['sealed_plan', 'baseline_stillness', 'arrival_silence', 'full_heart', 'closing'];
  run.walker.trail.forEach(t => {
    if (disconnected.includes(t.phase)) assert.strictEqual(t.verb, 'still', t.phase);
  });
  const greeting = run.walker.trail.filter(t => t.phase === 'full_heart');
  assert.ok(greeting.every(t => t.x === 9 && t.y === 17));
  assert.strictEqual(C.SESSION_PHASES.find(p => p.id === 'arrival_silence').drive, false);
  assert.strictEqual(C.SESSION_PHASES.find(p => p.id === 'full_heart').signatureForm, 'full_heart');
  assert.strictEqual(C.SESSION_PHASES.find(p => p.id === 'open_heart_invitation').signatureForm, 'open_heart');
});
test('REGRESSION stop rules work in any phase with named codes', () => {
  const s = C.createSession({});
  s.operatorStop('test stop');
  assert.strictEqual(s.status, 'stopped');
  assert.strictEqual(s.stopCode, 'operator_stop');
  assert.throws(() => C.createSession({}).stop('bogus_code'), /unknown stop code/);
  const run = C.runFirstSession('stop-seed', 'guest', { stopAtTick: 10, stopCode: 'safety_concern' });
  assert.strictEqual(run.session.status, 'stopped');
  assert.strictEqual(run.session.stopCode, 'safety_concern');
  const logged = C.runFirstSession('log-seed', 'guest', { loggingFailureAtTick: 5 });
  assert.strictEqual(logged.session.status, 'stopped');
  assert.strictEqual(logged.session.stopCode, 'logging_failure');
  const tampered = C.runFirstSession('tamper-seed', 'guest', { tamperLogAtTick: 5 });
  assert.strictEqual(tampered.session.status, 'stopped');
  assert.strictEqual(tampered.session.stopCode, 'hash_mismatch');
});
test('REGRESSION seal binds scoring, map, driver, source, seed, stop rules, version', () => {
  const base = C.buildPlan({ seed: 's1', sourceKind: 'guest', channelId: 'synthetic_guest' });
  const hash = o => C.hashString(C.canonicalStringify(o));
  const variants = [
    Object.assign({}, base, { seed: 's2' }),
    Object.assign({}, base, { sourceKind: 'noise' }),
    Object.assign({}, base, { driver: { kind: 'mundane_replay', threshold: C.THRESHOLD_VALUE } }),
    Object.assign({}, base, { mapRows: base.mapRows.slice(0, 18).concat(['##################.']) }),
    Object.assign({}, base, { scoringConfig: Object.assign({}, base.scoringConfig, { version: 'other' }) }),
    Object.assign({}, base, { stopRules: base.stopRules.slice(1) }),
    Object.assign({}, base, { codeVersion: 'other' })
  ];
  variants.forEach(v => assert.notStrictEqual(hash(v), hash(base)));
  assert.ok(C.hashString('x').startsWith('sha256:'));
  assert.strictEqual(C.canonicalStringify({ b: 1, a: { d: 2, c: 3 } }), '{"a":{"c":3,"d":2},"b":1}');
});
test('REGRESSION hash chain genesis binding, empty rejection, anchors', () => {
  assert.strictEqual(C.verifyHashChain([]).ok, false);
  const run = C.runFirstSession('anchor-seed', 'guest', {});
  assert.strictEqual(run.session.log[0].type, 'genesis');
  assert.strictEqual(run.session.log[0].planHash, run.session.planHash);
  assert.strictEqual(run.session.log[0].sessionId, run.session.sessionId);
  assert.strictEqual(C.verifyHashChain(run.session.log, { expectedLength: 999 }).ok, false);
  assert.strictEqual(C.verifyHashChain(run.session.log, { expectedFinalHash: 'sha256:deadbeef' }).ok, false);
  assert.strictEqual(C.verifyHashChain(run.session.log, {
    expectedLength: run.anchor.length, expectedFinalHash: run.anchor.finalHash }).ok, true);
  const truncated = run.session.log.slice(0, -1);
  assert.strictEqual(C.verifyHashChain(truncated, {
    expectedLength: run.anchor.length, expectedFinalHash: run.anchor.finalHash }).ok, false);
});

// --- Fix wave 2 regressions ---
test('REGRESSION buildPlan rejects non-default scoringConfig seal', () => {
  const altered = JSON.parse(JSON.stringify(C.SCORING_CONFIG));
  altered.weights.displacement = 99;
  assert.throws(() => C.buildPlan({ scoringConfig: altered }), /non-default scoringConfig/);
  assert.throws(() => C.buildPlan({ scoringConfig: { version: 'other' } }), /non-default scoringConfig/);
  const identical = JSON.parse(JSON.stringify(C.SCORING_CONFIG));
  const plan = C.buildPlan({ scoringConfig: identical });
  assert.strictEqual(plan.scoringConfig, C.SCORING_CONFIG);
});
test('REGRESSION demotion after driver creation blocks runStream', () => {
  const registry = { chan: { label: 'x', status: 'synthetic_only', gatesPassed: 0,
    gateEvidence: [], synthetic: true, syntheticExemption: true } };
  const driver = C.createDriver('threshold_live', { channelId: 'chan', registry });
  const samples = [{ tick: 0, source: 'chan', synthetic: true, step: 0.95, turnLeft: 0, turnRight: 0, look: 0 }];
  assert.ok(C.runStream(driver, samples, { live: true }));
  registry.chan.status = 'candidate'; // demoted after creation
  registry.chan.syntheticExemption = false;
  assert.throws(() => C.runStream(driver, samples, { live: true }), /may not drive/);
  const realRegistry = { real: { label: 'r', status: 'driving_eligible', gatesPassed: 9,
    synthetic: false, gateEvidence: C.GATE_NAMES.map(g => ({ gate: g, reviewed: true, evidence: 'r-' + g })) } };
  const realDriver = C.createDriver('threshold_live', { channelId: 'real', registry: realRegistry });
  realRegistry.real.status = 'contingent';
  assert.throws(() => C.runStream(realDriver,
    [{ tick: 0, source: 'real', synthetic: false, step: 0.95, turnLeft: 0, turnRight: 0, look: 0 }],
    { live: true }), /may not drive/);
});
test('REGRESSION scoreWalker phases must be an array, not a string', () => {
  const w = C.createWalker({});
  assert.throws(() => C.scoreWalker(w, { phases: 'free_wandering' }), /must be an array/);
  assert.throws(() => C.scoreWalker(w, { phases: [42] }), /phase id strings/);
  assert.ok(C.scoreWalker(w, { phases: ['free_wandering'] }));
  assert.ok(C.scoreWalker(w, {}));
});

console.log('\n' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
process.exit(failed ? 1 : 0);
