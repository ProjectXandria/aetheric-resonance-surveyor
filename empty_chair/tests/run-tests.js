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
test('map connectivity: every floor cell reachable from spawn', () => {
  const s = C.mapStats(false);
  assert.strictEqual(s.reachableCells, s.floorCells);
});
test('measured counts: 12 corridor junctions, 6 landmark dead ends, 3 loops', () => {
  const s = C.mapStats(false);
  assert.strictEqual(s.corridorJunctions, 12);
  assert.strictEqual(s.landmarkDeadEndZones, 6);
  assert.strictEqual(s.contractedLoops, 3);
});
test('spawn to center and empty circle are 16 steps', () => {
  const s = C.mapStats(false);
  assert.strictEqual(s.spawnToCenterSteps, 16);
  assert.strictEqual(s.spawnToEmptyCircleSteps, 16);
});
test('wall probe opening adds a loop and keeps connectivity', () => {
  const closed = C.mapStats(false), open = C.mapStats(true);
  assert.strictEqual(open.reachableCells, open.floorCells);
  assert.ok(open.contractedLoops > closed.contractedLoops);
});
test('every landmark center reachable from spawn', () => {
  C.LANDMARKS.forEach(l => {
    assert.ok(Number.isFinite(C.bfsDistance(C.SPAWN, l.center, false)), l.id);
  });
});
test('center triangle cells are floor', () => {
  [C.CENTER.heart, C.CENTER.secondBody, C.CENTER.emptyCircle].forEach(p => {
    assert.ok(C.isFloor(p.x, p.y, false));
  });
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
test('driving-eligible synthetic channels may drive live', () => {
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
  s.stop('operator stop');
  assert.strictEqual(s.status, 'stopped');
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

console.log('\n' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
process.exit(failed ? 1 : 0);
