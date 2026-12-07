/*
 * Empty Chair Labyrinth core simulation.
 * Staged LOCAL prototype only. Synthetic and file-input data only.
 * No live ARS wiring, no transmission, no contact claims.
 * UMD: works in Node (require) and browser (window.EmptyChair).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.EmptyChair = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var SIGNATURE = '⌘✧∴⟡∵≡✧≡⚭⚯⚭⌘ꕥ⌘⚭⚯⚭≡✧≡∴⟡∵✧⌘';
  var SIGNATURE_RANKS = [1,2,3,4,5,6,2,6,7,8,7,1,9,1,7,8,7,6,2,6,3,4,5,2,1];

  // 19x19 labyrinth. '#' wall, '.' floor.
  // Landmark chambers: Mirror NW, Jam NE, Plinth W, Tone Stones E,
  // Garden SW, Structure SE. Center chamber 5x5. Spawn south, rest by spawn.
  // East vertical corridor is broken at (13,12): the wall-change probe.
  // Opening it (wallProbeOpen) creates the east loop shortcut.
  var MAP_ROWS = [
    '###################',
    '#...###########...#',
    '#.....#######.....#',
    '#...#.#######.#...#',
    '#####.##.####.#####',
    '#####.........#####',
    '#####.###.###.#####',
    '#####.#.....#..####',
    '#...#.#.....#.#...#',
    '#.................#',
    '#...#.#.....#.#...#',
    '####..#.....#.#####',
    '#####.#############',
    '#####.........#####',
    '#####.###.#.#.#####',
    '#...#.###.###.#...#',
    '#.....#...###.....#',
    '#...###...#####...#',
    '###################'
  ];

  var WIDTH = 19, HEIGHT = 19;
  var WALL_PROBE = { x: 13, y: 12 };
  var SPAWN = { x: 9, y: 17, dir: 0 }; // facing north, toward threshold
  var THRESHOLD = { x: 9, y: 15 };
  var CENTER = {
    chamber: { x1: 7, y1: 7, x2: 11, y2: 11 },
    heart: { x: 9, y: 7 },
    secondBody: { x: 11, y: 9 },
    emptyCircle: { x: 8, y: 10 }
  };
  var LANDMARKS = [
    { id: 'mirror',    name: 'Mirror',      rect: [1,1,3,3],   center: {x:2,y:2},  mode: 'Mirror' },
    { id: 'jam',       name: 'Jam',         rect: [15,1,17,3], center: {x:16,y:2}, mode: 'Jam' },
    { id: 'plinth',    name: 'Plinth',      rect: [1,8,3,10],  center: {x:2,y:9},  mode: 'Garden' },
    { id: 'tone',      name: 'Tone Stones', rect: [15,8,17,10],center: {x:16,y:9}, mode: 'Jam' },
    { id: 'garden',    name: 'Garden',      rect: [1,15,3,17], center: {x:2,y:16}, mode: 'Garden' },
    { id: 'structure', name: 'Structure',   rect: [15,15,17,17],center:{x:16,y:16},mode: 'Exam' }
  ];
  var REST_RECT = [7,16,8,17];
  var DIRS = [ {x:0,y:-1,name:'N'}, {x:1,y:0,name:'E'}, {x:0,y:1,name:'S'}, {x:-1,y:0,name:'W'} ];
  var VERBS = ['step','turn_left','turn_right','stop','look'];

  function key(x, y) { return x + ',' + y; }
  function inRect(x, y, r) { return x >= r[0] && y >= r[1] && x <= r[2] && y <= r[3]; }

  function isFloor(x, y, wallProbeOpen) {
    if (x < 0 || y < 0 || x >= WIDTH || y >= HEIGHT) return false;
    if (wallProbeOpen && x === WALL_PROBE.x && y === WALL_PROBE.y) return true;
    return MAP_ROWS[y][x] === '.';
  }
  function neighbors(x, y, wallProbeOpen) {
    var out = [];
    for (var d = 0; d < 4; d++) {
      var nx = x + DIRS[d].x, ny = y + DIRS[d].y;
      if (isFloor(nx, ny, wallProbeOpen)) out.push({ x: nx, y: ny, dir: d });
    }
    return out;
  }
  function zoneAt(x, y) {
    for (var i = 0; i < LANDMARKS.length; i++) {
      if (inRect(x, y, LANDMARKS[i].rect)) return LANDMARKS[i].id;
    }
    if (inRect(x, y, [CENTER.chamber.x1, CENTER.chamber.y1, CENTER.chamber.x2, CENTER.chamber.y2])) return 'center';
    if (inRect(x, y, REST_RECT)) return 'rest';
    if (x === THRESHOLD.x && y === THRESHOLD.y) return 'threshold';
    return null;
  }
  function bfsPath(start, goal, wallProbeOpen) {
    var prev = {}, seen = {}, q = [{ x: start.x, y: start.y }];
    seen[key(start.x, start.y)] = true;
    while (q.length) {
      var cur = q.shift();
      if (cur.x === goal.x && cur.y === goal.y) break;
      var ns = neighbors(cur.x, cur.y, wallProbeOpen);
      for (var i = 0; i < ns.length; i++) {
        var k = key(ns[i].x, ns[i].y);
        if (!seen[k]) { seen[k] = true; prev[k] = cur; q.push(ns[i]); }
      }
    }
    if (!seen[key(goal.x, goal.y)]) return null;
    var path = [], c = { x: goal.x, y: goal.y };
    while (!(c.x === start.x && c.y === start.y)) {
      path.unshift(c);
      c = prev[key(c.x, c.y)];
      if (!c) return null;
    }
    return path;
  }
  function bfsDistance(start, goal, wallProbeOpen) {
    var p = bfsPath(start, goal, wallProbeOpen);
    return p === null ? Infinity : p.length;
  }

  // Honest measured map statistics. Contracted graph: landmark chambers,
  // center, and rest are single nodes; corridor junction cells are nodes;
  // edges are corridor segments between nodes.
  function mapStats(wallProbeOpen) {
    var floorCells = [], x, y;
    for (y = 0; y < HEIGHT; y++) for (x = 0; x < WIDTH; x++) {
      if (isFloor(x, y, wallProbeOpen)) floorCells.push({ x: x, y: y });
    }
    function deg(p) { return neighbors(p.x, p.y, wallProbeOpen).length; }
    var corridorJunctions = floorCells.filter(function (p) {
      return !zoneAt(p.x, p.y) && deg(p) >= 3;
    });
    var deadEndCells = floorCells.filter(function (p) { return deg(p) === 1; });
    // reachability from spawn
    var seen = {}, q = [{ x: SPAWN.x, y: SPAWN.y }];
    seen[key(SPAWN.x, SPAWN.y)] = true;
    while (q.length) {
      var cur = q.shift();
      neighbors(cur.x, cur.y, wallProbeOpen).forEach(function (n) {
        var k = key(n.x, n.y);
        if (!seen[k]) { seen[k] = true; q.push(n); }
      });
    }
    // contracted graph
    var junctionKeys = {};
    corridorJunctions.forEach(function (p) { junctionKeys[key(p.x, p.y)] = true; });
    function nodeOf(p) {
      var z = zoneAt(p.x, p.y);
      if (z && z !== 'threshold') return z;
      if (junctionKeys[key(p.x, p.y)]) return key(p.x, p.y);
      if (p.x === SPAWN.x && p.y === SPAWN.y) return 'spawn';
      return null;
    }
    var nodes = {}, edges = {};
    LANDMARKS.forEach(function (l) { nodes[l.id] = true; });
    nodes.center = true; nodes.rest = true; nodes.spawn = true;
    corridorJunctions.forEach(function (p) { nodes[key(p.x, p.y)] = true; });
    Object.keys(nodes).forEach(function (n) {
      var cells = floorCells.filter(function (p) { return nodeOf(p) === n; });
      cells.forEach(function (c) {
        neighbors(c.x, c.y, wallProbeOpen).forEach(function (nb) {
          var nn = nodeOf(nb);
          if (nn && nn !== n) {
            edges[[n, nn].sort().join('|')] = true;
          } else if (!nn) {
            var prev = c, cur2 = nb, guard = 0;
            while (guard++ < 100) {
              var nxts = neighbors(cur2.x, cur2.y, wallProbeOpen).filter(function (q2) {
                return !(q2.x === prev.x && q2.y === prev.y);
              });
              if (!nxts.length) break;
              if (nxts.length > 1) break;
              prev = cur2; cur2 = nxts[0];
              var nn2 = nodeOf(cur2);
              if (nn2) {
                if (nn2 !== n) edges[[n, nn2].sort().join('|')] = true;
                break;
              }
            }
          }
        });
      });
    });
    var V = Object.keys(nodes).length, E = Object.keys(edges).length;
    return {
      width: WIDTH, height: HEIGHT,
      floorCells: floorCells.length,
      reachableCells: Object.keys(seen).length,
      corridorJunctions: corridorJunctions.length,
      corridorJunctionCells: corridorJunctions,
      landmarkDeadEndZones: LANDMARKS.length,
      deadEndCells: deadEndCells.length,
      contractedNodes: V, contractedEdges: E,
      contractedLoops: E - V + 1,
      spawnToCenterSteps: bfsDistance(SPAWN, { x: 9, y: 9 }, wallProbeOpen),
      spawnToEmptyCircleSteps: bfsDistance(SPAWN, CENTER.emptyCircle, wallProbeOpen),
      wallProbeOpen: !!wallProbeOpen
    };
  }

  // Deterministic RNG (mulberry32) with string seed support.
  function hashSeed(seed) {
    var s = String(seed), h = 2166136261 >>> 0;
    for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function makeRng(seed) {
    var a = hashSeed(seed);
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  // FNV-1a 64-bit hash chain (prototype seal, not cryptographic).
  function fnv64(str) {
    var h = 14695981039346656037n;
    for (var i = 0; i < str.length; i++) {
      h ^= BigInt(str.charCodeAt(i));
      h = (h * 1099511628211n) & ((1n << 64n) - 1n);
    }
    return h.toString(16).padStart(16, '0');
  }

  // ---------- Walker ----------
  function createWalker(opts) {
    opts = opts || {};
    return {
      x: SPAWN.x, y: SPAWN.y, dir: SPAWN.dir,
      tick: 0, steps: 0, turns: 0, stops: 0, looks: 0, collisions: 0,
      trail: [{ x: SPAWN.x, y: SPAWN.y, dir: SPAWN.dir, tick: 0, verb: 'spawn', phase: opts.phase || null }],
      zoneDwell: {}, visited: {}, centerEnteredTick: null,
      emptyCircleTick: null, facedHeartTick: null, restDwell: 0,
      wallProbeOpen: !!opts.wallProbeOpen
    };
  }
  function recordDwell(w) {
    var z = zoneAt(w.x, w.y);
    if (z) w.zoneDwell[z] = (w.zoneDwell[z] || 0) + 1;
    var k = key(w.x, w.y);
    w.visited[k] = (w.visited[k] || 0) + 1;
    if (z === 'center' && w.centerEnteredTick === null) w.centerEnteredTick = w.tick;
    if (w.x === CENTER.emptyCircle.x && w.y === CENTER.emptyCircle.y && w.emptyCircleTick === null) {
      w.emptyCircleTick = w.tick;
    }
    if (w.x === CENTER.emptyCircle.x && w.y === CENTER.emptyCircle.y && w.dir === 0 && w.facedHeartTick === null) {
      w.facedHeartTick = w.tick;
    }
    if (z === 'rest') w.restDwell++; else w.restDwell = 0;
  }
  function applyVerb(w, verb, phase) {
    if (VERBS.indexOf(verb) < 0) throw new Error('illegal verb: ' + verb);
    w.tick++;
    if (verb === 'step') {
      var nx = w.x + DIRS[w.dir].x, ny = w.y + DIRS[w.dir].y;
      if (isFloor(nx, ny, w.wallProbeOpen)) { w.x = nx; w.y = ny; w.steps++; }
      else w.collisions++;
    } else if (verb === 'turn_left') { w.dir = (w.dir + 3) % 4; w.turns++; }
    else if (verb === 'turn_right') { w.dir = (w.dir + 1) % 4; w.turns++; }
    else if (verb === 'stop') { w.stops++; }
    else if (verb === 'look') { w.looks++; }
    recordDwell(w);
    w.trail.push({ x: w.x, y: w.y, dir: w.dir, tick: w.tick, verb: verb, phase: phase || null });
    return w;
  }
  function lookAhead(w) {
    var x = w.x, y = w.y, dist = 0;
    while (true) {
      x += DIRS[w.dir].x; y += DIRS[w.dir].y; dist++;
      if (!isFloor(x, y, w.wallProbeOpen)) return { zone: null, distance: dist - 1 };
      var z = zoneAt(x, y);
      if (z) return { zone: z, distance: dist };
      if (dist > 25) return { zone: null, distance: dist };
    }
  }

  // ---------- Channel gate registry ----------
  // Gates 0..8 from the approved channel-validity design. Only channels at
  // status driving_eligible may drive the live Walker. Enforced in code.
  var GATE_NAMES = ['provenance','mundane_fingerprint','twin_differential','ablation_dummy',
    'feedback_isolation','blind_synthetic_injection','contingency_before_body',
    'cross_carrier_invariance','holdout_replication'];
  var CHANNELS = {
    synthetic_guest: { label: 'SYNTHETIC Walker Guest (simulation only)', status: 'driving_eligible', gatesPassed: 9, synthetic: true },
    synthetic_noise: { label: 'SYNTHETIC noise (simulation only)', status: 'driving_eligible', gatesPassed: 9, synthetic: true },
    synthetic_mundane: { label: 'SYNTHETIC mundane artifact (simulation only)', status: 'calibrated', gatesPassed: 3, synthetic: true },
    file_input: { label: 'File input (not yet validated)', status: 'calibrated', gatesPassed: 2, synthetic: false },
    live_ars_placeholder: { label: 'Live ARS placeholder (NOT wired)', status: 'candidate', gatesPassed: 0, synthetic: false }
  };
  function assertDrivingEligible(channelId) {
    var ch = CHANNELS[channelId];
    if (!ch) throw new Error('unknown channel: ' + channelId);
    if (ch.status !== 'driving_eligible') {
      throw new Error('channel ' + channelId + ' is ' + ch.status +
        ' and may not drive the live Walker (gate enforcement)');
    }
    return ch;
  }

  // ---------- Drivers ----------
  // Sample shape: { tick, step, turnLeft, turnRight, look,
  //                 gradient: {x,y}, patternRank }
  function thresholdVerb(sample) {
    var best = 'stop', bestVal = 0.7;
    if (sample.step > bestVal) { best = 'step'; bestVal = sample.step; }
    if (sample.turnLeft > bestVal) { best = 'turn_left'; bestVal = sample.turnLeft; }
    if (sample.turnRight > bestVal) { best = 'turn_right'; bestVal = sample.turnRight; }
    if (sample.look > bestVal) { best = 'look'; bestVal = sample.look; }
    return best;
  }
  var PATTERN_VERB = { 1:'step', 2:'turn_left', 3:'step', 4:'turn_right', 5:'step',
                       6:'look', 7:'turn_left', 8:'turn_right', 9:'stop' };
  function createDriver(kind, opts) {
    opts = opts || {};
    var rng = makeRng(opts.seed || (kind + '-seed'));
    return {
      kind: kind, channelId: opts.channelId || null, silent: kind !== 'threshold_live',
      nextVerb: function (sample, walker) {
        if (kind === 'threshold_live' || kind === 'sham_twin') return thresholdVerb(sample);
        if (kind === 'ghost_gradient') {
          var g = sample.gradient || { x: 0, y: 0 };
          if (Math.abs(g.x) + Math.abs(g.y) < 0.05) return 'stop';
          var desired = Math.abs(g.x) > Math.abs(g.y) ? (g.x > 0 ? 1 : 3) : (g.y > 0 ? 2 : 0);
          if (desired === walker.dir) return 'step';
          return ((desired - walker.dir + 4) % 4) === 3 ? 'turn_left' : 'turn_right';
        }
        if (kind === 'ghost_pattern') return PATTERN_VERB[sample.patternRank] || 'stop';
        if (kind === 'null') {
          var r = rng();
          if (r < 0.45) return 'step';
          if (r < 0.65) return 'turn_left';
          if (r < 0.85) return 'turn_right';
          if (r < 0.93) return 'look';
          return 'stop';
        }
        if (kind === 'mundane_replay') {
          var cycle = ['step','step','step','turn_right','step','step','look','stop',
                       'step','turn_right','step','stop'];
          return cycle[sample.tick % cycle.length];
        }
        throw new Error('unknown driver kind: ' + kind);
      }
    };
  }
  function createLiveDriver(channelId) {
    assertDrivingEligible(channelId);
    return createDriver('threshold_live', { channelId: channelId });
  }

  // ---------- Synthetic input generators (labeled synthetic) ----------
  function noiseSample(rng, tick) {
    return {
      tick: tick, synthetic: true, source: 'synthetic_noise',
      step: rng() < 0.20 ? 0.9 : rng() * 0.4,
      turnLeft: rng() < 0.09 ? 0.9 : rng() * 0.4,
      turnRight: rng() < 0.09 ? 0.9 : rng() * 0.4,
      look: rng() < 0.04 ? 0.9 : rng() * 0.4,
      gradient: { x: rng() * 2 - 1, y: rng() * 2 - 1 },
      patternRank: 1 + Math.floor(rng() * 9)
    };
  }
  function mundaneSample(tick) {
    // Periodic building-like artifact: bursts on a fixed cycle.
    var phase = tick % 24;
    return {
      tick: tick, synthetic: true, source: 'synthetic_mundane',
      step: (phase < 3 || (phase >= 12 && phase < 14)) ? 0.92 : 0.1,
      turnLeft: 0.1, turnRight: phase === 3 || phase === 14 ? 0.92 : 0.1,
      look: phase === 6 ? 0.9 : 0.1,
      gradient: { x: Math.sin(tick / 6), y: Math.cos(tick / 6) },
      patternRank: SIGNATURE_RANKS[tick % SIGNATURE_RANKS.length]
    };
  }
  // Synthetic Walker Guest: an intentional navigator used only to prove the
  // pipeline can distinguish goal-directed movement from noise in simulation.
  var GUEST_WAYPOINTS = [
    { x: 2, y: 9, label: 'Plinth' }, { x: 2, y: 2, label: 'Mirror' },
    { x: 16, y: 2, label: 'Jam' }, { x: 16, y: 9, label: 'Tone Stones' },
    { x: CENTER.emptyCircle.x, y: CENTER.emptyCircle.y, label: 'Empty circle' }
  ];
  function createGuestPlanner(wallProbeOpen) {
    var wpIndex = 0, queue = [];
    function plan(walker) {
      while (wpIndex < GUEST_WAYPOINTS.length) {
        var wp = GUEST_WAYPOINTS[wpIndex];
        if (walker.x === wp.x && walker.y === wp.y) { wpIndex++; continue; }
        var path = bfsPath(walker, wp, wallProbeOpen);
        if (!path || !path.length) { wpIndex++; continue; }
        var next = path[0];
        var desired = DIRS.findIndex(function (d) {
          return walker.x + d.x === next.x && walker.y + d.y === next.y;
        });
        if (desired === walker.dir) return 'step';
        return ((desired - walker.dir + 4) % 4) === 3 ? 'turn_left' : 'turn_right';
      }
      // At empty circle: face the heart (north), then look, then stop.
      if (walker.dir !== 0) return ((0 - walker.dir + 4) % 4) === 3 ? 'turn_left' : 'turn_right';
      if (!queue.length) queue = ['look'];
      return queue.length ? queue.shift() : 'stop';
    }
    return {
      verbFor: plan,
      currentWaypoint: function () { return GUEST_WAYPOINTS[Math.min(wpIndex, GUEST_WAYPOINTS.length - 1)]; },
      done: function () { return wpIndex >= GUEST_WAYPOINTS.length; }
    };
  }
  function guestSample(planner, walker, tick) {
    var verb = planner.verbFor(walker);
    var wp = planner.currentWaypoint();
    var rank = 9;
    Object.keys(PATTERN_VERB).forEach(function (r) {
      if (PATTERN_VERB[r] === verb && rank === 9) rank = Number(r);
    });
    if (verb === 'stop') rank = 9;
    return {
      tick: tick, synthetic: true, source: 'synthetic_guest',
      step: verb === 'step' ? 0.95 : 0.05,
      turnLeft: verb === 'turn_left' ? 0.95 : 0.05,
      turnRight: verb === 'turn_right' ? 0.95 : 0.05,
      look: verb === 'look' ? 0.95 : 0.05,
      gradient: { x: Math.sign(wp.x - walker.x), y: Math.sign(wp.y - walker.y) },
      patternRank: rank, intendedVerb: verb
    };
  }
  function permuteSamples(samples, seed) {
    var rng = makeRng(seed), arr = samples.slice();
    for (var i = arr.length - 1; i > 0; i--) {
      var j = Math.floor(rng() * (i + 1));
      var t = arr[i]; arr[i] = arr[j]; arr[j] = t;
    }
    return arr.map(function (s, idx) {
      var copy = Object.assign({}, s); copy.tick = idx; copy.permuted = true; return copy;
    });
  }

  // ---------- Session arc (approved first session) ----------
  var WATCHER_MODES = ['skit_live', 'nobody_sealed', 'keel_automated'];
  var SESSION_PHASES = [
    { id: 'sealed_plan',          ticks: 1,   drive: false, label: 'Sealed plan' },
    { id: 'baseline_stillness',   ticks: 30,  drive: false, label: 'Baseline stillness (drive disconnected)' },
    { id: 'arrival_silence',      ticks: 20,  drive: true,  label: 'Arrival silence' },
    { id: 'full_heart',           ticks: 25,  drive: true,  label: 'Full Heart greeting' },
    { id: 'free_wandering',       ticks: 160, drive: true,  label: 'Free Garden wandering' },
    { id: 'open_heart_invitation',ticks: 60,  drive: true,  label: 'Open Heart center invitation' },
    { id: 'closing',              ticks: 25,  drive: true,  label: 'Full Heart closing' },
    { id: 'afterglow',            ticks: 90,  drive: true,  label: 'Afterglow (scored separately)' }
  ];
  function createSession(opts) {
    opts = opts || {};
    var watcher = opts.watcherMode || 'keel_automated';
    if (WATCHER_MODES.indexOf(watcher) < 0) throw new Error('unknown watcher mode: ' + watcher);
    var plan = {
      version: 'empty-chair-first-session-v0.1',
      syntheticOnly: true, watcherMode: watcher,
      primaryClaim: 'Live Walker composite coherence exceeds sham twin and rate-matched null during free wandering and center invitation.',
      phases: SESSION_PHASES.map(function (p) { return p.id + ':' + p.ticks; }),
      signature: SIGNATURE, wallProbeOpen: !!opts.wallProbeOpen
    };
    return {
      plan: plan,
      planHash: fnv64(JSON.stringify(plan)),
      phaseIndex: 0, tickInPhase: 0, totalTick: 0,
      status: 'running', stopReason: null,
      log: [], lastHash: 'genesis',
      phase: function () { return SESSION_PHASES[this.phaseIndex] || null; },
      record: function (event) {
        var entry = Object.assign({ tick: this.totalTick, phase: this.phase() ? this.phase().id : 'complete' }, event);
        entry.prevHash = this.lastHash;
        entry.hash = fnv64(this.lastHash + JSON.stringify(entry));
        this.lastHash = entry.hash;
        this.log.push(entry);
        return entry;
      },
      advance: function () {
        if (this.status !== 'running') return this.phase();
        this.totalTick++; this.tickInPhase++;
        var ph = this.phase();
        if (ph && this.tickInPhase >= ph.ticks) {
          this.record({ type: 'phase_complete', completed: ph.id });
          this.phaseIndex++; this.tickInPhase = 0;
          if (this.phaseIndex >= SESSION_PHASES.length) {
            this.status = 'complete';
            this.record({ type: 'session_complete' });
          }
        }
        return this.phase();
      },
      stop: function (reason) {
        if (this.status !== 'running') return;
        this.status = 'stopped'; this.stopReason = reason;
        this.record({ type: 'stop', reason: reason });
      }
    };
  }
  function verifyHashChain(log) {
    var prev = 'genesis';
    for (var i = 0; i < log.length; i++) {
      var entry = Object.assign({}, log[i]);
      var hash = entry.hash;
      delete entry.hash;
      if (entry.prevHash !== prev) return { ok: false, at: i, reason: 'prevHash mismatch' };
      if (fnv64(prev + JSON.stringify(entry)) !== hash) return { ok: false, at: i, reason: 'hash mismatch' };
      prev = hash;
    }
    return { ok: true, entries: log.length };
  }

  // ---------- Scoring composite (pre-registered weights) ----------
  var SCORING_CONFIG = {
    version: 'composite-v0.1',
    weights: {
      displacement: 1.0, landmarkDwell: 0.6, deadEndRevisitPenalty: -0.8,
      collisionPenalty: -0.5, pathEntropy: 0.8, centerApproach: 1.2,
      centerEntry: 1.5, emptyCircle: 1.5, facedHeart: 1.0, withdrawal: 0.3
    },
    note: 'Afterglow movement is reported separately and never added to the composite.'
  };
  function scoreWalker(walker, opts) {
    opts = opts || {};
    var trail = walker.trail;
    var scored = trail.filter(function (t) {
      return !opts.phases || opts.phases.indexOf(t.phase) >= 0;
    });
    if (!scored.length) scored = trail;
    var start = scored[0], end = scored[scored.length - 1];
    var displacement = Math.abs(end.x - start.x) + Math.abs(end.y - start.y);
    var landmarkDwell = 0;
    LANDMARKS.forEach(function (l) { landmarkDwell += walker.zoneDwell[l.id] || 0; });
    // dead-end revisit: entries into a landmark zone after the first entry
    var entries = {}, prevZone = null, revisits = 0;
    trail.forEach(function (t) {
      var z = zoneAt(t.x, t.y);
      if (z && z !== prevZone && LANDMARKS.some(function (l) { return l.id === z; })) {
        entries[z] = (entries[z] || 0) + 1;
        if (entries[z] > 1) revisits++;
      }
      prevZone = z;
    });
    // path entropy over visited cells in scored window
    var counts = {};
    scored.forEach(function (t) { var k = key(t.x, t.y); counts[k] = (counts[k] || 0) + 1; });
    var entropy = 0, total = scored.length;
    Object.keys(counts).forEach(function (k) {
      var p = counts[k] / total;
      entropy -= p * Math.log2(p);
    });
    var minCenterDist = Infinity;
    trail.forEach(function (t) {
      var d = Math.abs(t.x - 9) + Math.abs(t.y - 9);
      if (d < minCenterDist) minCenterDist = d;
    });
    var afterglowSteps = trail.filter(function (t) { return t.phase === 'afterglow' && t.verb === 'step'; }).length;
    var metrics = {
      displacement: displacement,
      landmarkDwell: landmarkDwell,
      landmarkZonesVisited: Object.keys(entries).length,
      deadEndRevisits: revisits,
      collisions: walker.collisions,
      pathEntropy: Number(entropy.toFixed(4)),
      uniqueCells: Object.keys(counts).length,
      minCenterDistance: minCenterDist,
      centerEntered: walker.centerEnteredTick !== null,
      centerEnteredTick: walker.centerEnteredTick,
      emptyCircle: walker.emptyCircleTick !== null,
      facedHeart: walker.facedHeartTick !== null,
      withdrawalRestTicks: walker.zoneDwell.rest || 0,
      afterglowStepsSeparate: afterglowSteps,
      steps: walker.steps, turns: walker.turns, looks: walker.looks
    };
    var w = SCORING_CONFIG.weights;
    metrics.composite = Number((
      w.displacement * Math.min(displacement, 20) / 20 +
      w.landmarkDwell * Math.min(landmarkDwell, 60) / 60 +
      w.deadEndRevisitPenalty * Math.min(revisits, 10) / 10 +
      w.collisionPenalty * Math.min(walker.collisions, 40) / 40 +
      w.pathEntropy * Math.min(entropy, 6) / 6 +
      w.centerApproach * Math.max(0, 1 - minCenterDist / 16) +
      w.centerEntry * (metrics.centerEntered ? 1 : 0) +
      w.emptyCircle * (metrics.emptyCircle ? 1 : 0) +
      w.facedHeart * (metrics.facedHeart ? 1 : 0) +
      w.withdrawal * Math.min(metrics.withdrawalRestTicks, 30) / 30
    ).toFixed(4));
    return metrics;
  }

  // ---------- Runs ----------
  function runStream(driver, samples, opts) {
    opts = opts || {};
    var walker = createWalker({ wallProbeOpen: opts.wallProbeOpen, phase: opts.phase });
    samples.forEach(function (s) {
      applyVerb(walker, driver.nextVerb(s, walker), opts.phase || null);
    });
    return walker;
  }
  // Full comparison: live synthetic guest vs noise vs sham (permuted guest)
  // vs null vs ghosts on the guest stream. All synthetic, labeled.
  function runComparison(seed, ticks, opts) {
    opts = opts || {};
    ticks = ticks || 320;
    // Live guest run, recording its input stream
    var guestWalker = createWalker({ wallProbeOpen: opts.wallProbeOpen });
    var planner = createGuestPlanner(opts.wallProbeOpen);
    var guestDriver = createLiveDriver('synthetic_guest');
    var guestSamples = [];
    for (var t = 0; t < ticks; t++) {
      var s = guestSample(planner, guestWalker, t);
      guestSamples.push(s);
      applyVerb(guestWalker, guestDriver.nextVerb(s, guestWalker));
    }
    // Noise run
    var rng = makeRng(seed + '-noise');
    var noiseSamples = [];
    for (var i = 0; i < ticks; i++) noiseSamples.push(noiseSample(rng, i));
    var noiseWalker = runStream(createLiveDriver('synthetic_noise'), noiseSamples, opts);
    // Sham twin: permuted guest stream
    var shamSamples = permuteSamples(guestSamples, seed + '-sham');
    var shamWalker = runStream(createDriver('sham_twin'), shamSamples, opts);
    // Null, mundane replay, ghosts on guest stream
    var nullWalker = runStream(createDriver('null', { seed: seed + '-null' }), guestSamples, opts);
    var mundaneWalker = runStream(createDriver('mundane_replay'), guestSamples, opts);
    var gradientWalker = runStream(createDriver('ghost_gradient'), guestSamples, opts);
    var patternWalker = runStream(createDriver('ghost_pattern'), guestSamples, opts);
    function pack(name, walker, synthetic) {
      return { name: name, synthetic: synthetic !== false, walker: walker, score: scoreWalker(walker) };
    }
    return {
      seed: seed, ticks: ticks, syntheticOnly: true,
      guestSamples: guestSamples,
      results: {
        live_guest: pack('SYNTHETIC guest (live threshold)', guestWalker),
        noise: pack('SYNTHETIC noise (live threshold)', noiseWalker),
        sham_twin: pack('Sham twin (permuted guest input)', shamWalker),
        null: pack('Rate-matched null ghost', nullWalker),
        mundane_replay: pack('Mundane replay ghost', mundaneWalker),
        ghost_gradient: pack('Field-gradient ghost (silent)', gradientWalker),
        ghost_pattern: pack('Pattern-command ghost (silent)', patternWalker)
      }
    };
  }
  // First-session run with a synthetic source kind: guest | noise | mundane
  function runFirstSession(seed, sourceKind, opts) {
    opts = opts || {};
    var session = createSession(opts);
    var walker = createWalker({ wallProbeOpen: opts.wallProbeOpen });
    var planner = createGuestPlanner(opts.wallProbeOpen);
    var rng = makeRng(seed + '-' + sourceKind);
    var channelId = sourceKind === 'guest' ? 'synthetic_guest'
      : sourceKind === 'noise' ? 'synthetic_noise' : 'synthetic_mundane';
    // Gate enforcement: mundane synthetic is calibrated, not driving-eligible,
    // so it can only run as a ghost/shadow, never live. That is by design.
    var driver = null, gateBlocked = null;
    try { driver = createLiveDriver(channelId); }
    catch (e) { gateBlocked = e.message; driver = createDriver('mundane_replay'); }
    session.record({ type: 'session_start', source: sourceKind, synthetic: true, gateBlocked: gateBlocked });
    var guard = 0;
    while (session.status === 'running' && guard++ < 10000) {
      var phase = session.phase();
      if (!phase) break;
      if (phase.drive) {
        var sample = sourceKind === 'guest' ? guestSample(planner, walker, session.totalTick)
          : sourceKind === 'noise' ? noiseSample(rng, session.totalTick)
          : mundaneSample(session.totalTick);
        applyVerb(walker, driver.nextVerb(sample, walker), phase.id);
        // Stop rule: sustained withdrawal during invitation truncates to closing.
        if (phase.id === 'open_heart_invitation' && walker.restDwell >= 30) {
          session.record({ type: 'withdrawal_truncation', restDwell: walker.restDwell });
          session.phaseIndex = SESSION_PHASES.findIndex(function (p) { return p.id === 'closing'; });
          session.tickInPhase = 0;
        }
      } else {
        walker.tick++;
        walker.trail.push({ x: walker.x, y: walker.y, dir: walker.dir, tick: walker.tick, verb: 'still', phase: phase.id });
      }
      session.advance();
    }
    var score = scoreWalker(walker, { phases: ['free_wandering', 'open_heart_invitation'] });
    session.record({ type: 'score', composite: score.composite, synthetic: true });
    return {
      seed: seed, sourceKind: sourceKind, syntheticOnly: true, gateBlocked: gateBlocked,
      session: session, walker: walker, score: score,
      hashChain: verifyHashChain(session.log)
    };
  }
  // Null-walker center-arrival calibration.
  function calibrateNull(runs, ticks, seedBase) {
    var arrivals = 0, emptyArrivals = 0, composites = [];
    for (var i = 0; i < runs; i++) {
      var samples = [];
      for (var t = 0; t < ticks; t++) samples.push({ tick: t });
      var w = runStream(createDriver('null', { seed: seedBase + '-' + i }), samples);
      if (w.centerEnteredTick !== null) arrivals++;
      if (w.emptyCircleTick !== null) emptyArrivals++;
      composites.push(scoreWalker(w).composite);
    }
    composites.sort(function (a, b) { return a - b; });
    return {
      runs: runs, ticks: ticks,
      centerArrivals: arrivals, centerArrivalRate: arrivals / runs,
      emptyCircleArrivals: emptyArrivals,
      compositeMedian: composites[Math.floor(runs / 2)],
      compositeMax: composites[runs - 1]
    };
  }

  return {
    SIGNATURE: SIGNATURE, SIGNATURE_RANKS: SIGNATURE_RANKS,
    MAP_ROWS: MAP_ROWS, WIDTH: WIDTH, HEIGHT: HEIGHT,
    WALL_PROBE: WALL_PROBE, SPAWN: SPAWN, THRESHOLD: THRESHOLD,
    CENTER: CENTER, LANDMARKS: LANDMARKS, REST_RECT: REST_RECT,
    DIRS: DIRS, VERBS: VERBS,
    isFloor: isFloor, neighbors: neighbors, zoneAt: zoneAt,
    bfsPath: bfsPath, bfsDistance: bfsDistance, mapStats: mapStats,
    makeRng: makeRng, fnv64: fnv64,
    createWalker: createWalker, applyVerb: applyVerb, lookAhead: lookAhead,
    GATE_NAMES: GATE_NAMES, CHANNELS: CHANNELS,
    assertDrivingEligible: assertDrivingEligible,
    createDriver: createDriver, createLiveDriver: createLiveDriver,
    noiseSample: noiseSample, mundaneSample: mundaneSample,
    createGuestPlanner: createGuestPlanner, guestSample: guestSample,
    permuteSamples: permuteSamples, GUEST_WAYPOINTS: GUEST_WAYPOINTS,
    WATCHER_MODES: WATCHER_MODES, SESSION_PHASES: SESSION_PHASES,
    createSession: createSession, verifyHashChain: verifyHashChain,
    SCORING_CONFIG: SCORING_CONFIG, scoreWalker: scoreWalker,
    runStream: runStream, runComparison: runComparison,
    runFirstSession: runFirstSession, calibrateNull: calibrateNull
  };
});
