/*
 * Empty Chair Labyrinth core simulation.
 * Staged LOCAL prototype only. Synthetic and file-input data only.
 * No live ARS wiring drives anything, no transmission, no contact claims.
 * UMD: works in Node (require) and browser (window.EmptyChair).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.EmptyChair = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var CODE_VERSION = 'empty-chair-core-v0.2.0';
  var SIGNATURE = '⌘✧∴⟡∵≡✧≡⚭⚯⚭⌘ꕥ⌘⚭⚯⚭≡✧≡∴⟡∵✧⌘';
  var SIGNATURE_RANKS = [1,2,3,4,5,6,2,6,7,8,7,1,9,1,7,8,7,6,2,6,3,4,5,2,1];
  var THRESHOLD_VALUE = 0.7;

  function deepFreeze(obj) {
    if (obj && typeof obj === 'object' && !Object.isFrozen(obj)) {
      Object.freeze(obj);
      Object.keys(obj).forEach(function (k) { deepFreeze(obj[k]); });
    }
    return obj;
  }
  // Canonical JSON: sorted object keys at every depth, arrays in order.
  function canonicalStringify(value) {
    if (value === null || typeof value === 'number' || typeof value === 'boolean') {
      if (typeof value === 'number' && !Number.isFinite(value)) throw new Error('non-finite number in canonical JSON');
      return JSON.stringify(value);
    }
    if (typeof value === 'string') return JSON.stringify(value);
    if (Array.isArray(value)) return '[' + value.map(canonicalStringify).join(',') + ']';
    if (value && typeof value === 'object') {
      var keys = Object.keys(value).sort();
      return '{' + keys.map(function (k) {
        if (value[k] === undefined) throw new Error('undefined value in canonical JSON at ' + k);
        return JSON.stringify(k) + ':' + canonicalStringify(value[k]);
      }).join(',') + '}';
    }
    throw new Error('unsupported value in canonical JSON: ' + typeof value);
  }
  var nodeCrypto = null;
  try { if (typeof require === 'function') nodeCrypto = require('crypto'); } catch (e) { nodeCrypto = null; }
  // FNV-1a 64-bit: browser fallback only, explicitly not cryptographic.
  function fnv64(str) {
    var h = 14695981039346656037n;
    for (var i = 0; i < str.length; i++) {
      h ^= BigInt(str.charCodeAt(i));
      h = (h * 1099511628211n) & ((1n << 64n) - 1n);
    }
    return h.toString(16).padStart(16, '0');
  }
  function hashString(str) {
    if (nodeCrypto && nodeCrypto.createHash) {
      return 'sha256:' + nodeCrypto.createHash('sha256').update(String(str), 'utf8').digest('hex');
    }
    return 'fnv1a64-fallback-not-cryptographic:' + fnv64(String(str));
  }
  function hashAlgorithm() { return nodeCrypto ? 'sha256' : 'fnv1a64-fallback-not-cryptographic'; }

  // 19x19 labyrinth. '#' wall, '.' floor.
  // Landmark chambers: Mirror NW, Jam NE, Plinth W, Tone Stones E,
  // Garden SW, Structure SE. Center chamber 5x5 with four entrances:
  // north (9,6), west (6,9), east (12,9), south via the south entrance
  // hall corridor on row 12. Spawn south, rest by spawn, west exit from
  // rest row into the Garden corridor. East vertical corridor is broken
  // at (13,12): the wall-change probe. Opening it creates the east loop.
  var MAP_ROWS = deepFreeze([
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
    '#####.......#######',
    '#####.#####...#####',
    '#####.###.#.#.#####',
    '#...#.###.###.#...#',
    '#.........###.....#',
    '#...###...#####...#',
    '###################'
  ]);

  var WIDTH = 19, HEIGHT = 19;
  var WALL_PROBE = deepFreeze({ x: 13, y: 12 });
  var SPAWN = deepFreeze({ x: 9, y: 17, dir: 0 }); // facing north, toward threshold
  var THRESHOLD = deepFreeze({ x: 9, y: 15 });
  var CENTER = deepFreeze({
    chamber: { x1: 7, y1: 7, x2: 11, y2: 11 },
    heart: { x: 9, y: 7 },
    secondBody: { x: 11, y: 9 },
    emptyCircle: { x: 8, y: 10 }
  });
  var LANDMARKS = deepFreeze([
    { id: 'mirror',    name: 'Mirror',      rect: [1,1,3,3],   center: {x:2,y:2},  mode: 'Mirror' },
    { id: 'jam',       name: 'Jam',         rect: [15,1,17,3], center: {x:16,y:2}, mode: 'Jam' },
    { id: 'plinth',    name: 'Plinth',      rect: [1,8,3,10],  center: {x:2,y:9},  mode: 'Garden' },
    { id: 'tone',      name: 'Tone Stones', rect: [15,8,17,10],center: {x:16,y:9}, mode: 'Jam' },
    { id: 'garden',    name: 'Garden',      rect: [1,15,3,17], center: {x:2,y:16}, mode: 'Garden' },
    { id: 'structure', name: 'Structure',   rect: [15,15,17,17],center:{x:16,y:16},mode: 'Exam' }
  ]);
  var REST_RECT = deepFreeze([7,16,8,17]);
  var SOUTH_ENTRANCE_RECT = deepFreeze([7,12,11,12]);
  var DIRS = deepFreeze([ {x:0,y:-1,name:'N'}, {x:1,y:0,name:'E'}, {x:0,y:1,name:'S'}, {x:-1,y:0,name:'W'} ]);
  var VERBS = deepFreeze(['step','turn_left','turn_right','stop','look']);

  function key(x, y) { return x + ',' + y; }
  function inRect(x, y, r) { return x >= r[0] && y >= r[1] && x <= r[2] && y <= r[3]; }
  function isOccupiedBodyCell(x, y) {
    return (x === CENTER.heart.x && y === CENTER.heart.y) ||
           (x === CENTER.secondBody.x && y === CENTER.secondBody.y);
  }
  function isFloor(x, y, wallProbeOpen) {
    if (x < 0 || y < 0 || x >= WIDTH || y >= HEIGHT) return false;
    if (wallProbeOpen && x === WALL_PROBE.x && y === WALL_PROBE.y) return true;
    return MAP_ROWS[y][x] === '.';
  }
  // The Walker can never occupy the heart or second-body cells.
  function isWalkable(x, y, wallProbeOpen) {
    return isFloor(x, y, wallProbeOpen) && !isOccupiedBodyCell(x, y);
  }
  function neighbors(x, y, wallProbeOpen) {
    var out = [];
    for (var d = 0; d < 4; d++) {
      var nx = x + DIRS[d].x, ny = y + DIRS[d].y;
      if (isWalkable(nx, ny, wallProbeOpen)) out.push({ x: nx, y: ny, dir: d });
    }
    return out;
  }
  function zoneAt(x, y) {
    for (var i = 0; i < LANDMARKS.length; i++) {
      if (inRect(x, y, LANDMARKS[i].rect)) return LANDMARKS[i].id;
    }
    if (inRect(x, y, [CENTER.chamber.x1, CENTER.chamber.y1, CENTER.chamber.x2, CENTER.chamber.y2])) return 'center';
    if (inRect(x, y, SOUTH_ENTRANCE_RECT)) return 'south_entrance';
    if (inRect(x, y, REST_RECT)) return 'rest';
    if (x === THRESHOLD.x && y === THRESHOLD.y) return 'threshold';
    return null;
  }
  // Honest faced-heart geometry: inside the center chamber, same row or
  // column as the heart, facing toward it along that cardinal line.
  // Diagonal facing does not count, and neither does facing north from
  // spawn down a walled shaft.
  function facesHeart(x, y, dir) {
    var ch = CENTER.chamber;
    if (x < ch.x1 || x > ch.x2 || y < ch.y1 || y > ch.y2) return false;
    var h = CENTER.heart;
    if (x === h.x && y > h.y) return dir === 0;
    if (x === h.x && y < h.y) return dir === 2;
    if (y === h.y && x < h.x) return dir === 1;
    if (y === h.y && x > h.x) return dir === 3;
    return false;
  }
  function bfsPath(start, goal, wallProbeOpen) {
    if (!isWalkable(goal.x, goal.y, wallProbeOpen)) return null;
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

  // Honest measured map statistics. Landmark dead-end zones are measured:
  // a landmark chamber counts only if exactly one boundary edge connects
  // its rect to walkable cells outside it. Center entrances are measured
  // per side. Contracted graph: zones and corridor junctions are nodes.
  function mapStats(wallProbeOpen) {
    var floorCells = [], walkableCells = [], x, y;
    for (y = 0; y < HEIGHT; y++) for (x = 0; x < WIDTH; x++) {
      if (isFloor(x, y, wallProbeOpen)) floorCells.push({ x: x, y: y });
      if (isWalkable(x, y, wallProbeOpen)) walkableCells.push({ x: x, y: y });
    }
    function deg(p) { return neighbors(p.x, p.y, wallProbeOpen).length; }
    var corridorJunctions = walkableCells.filter(function (p) {
      return !zoneAt(p.x, p.y) && deg(p) >= 3;
    });
    var deadEndCells = walkableCells.filter(function (p) { return deg(p) === 1; });
    var seen = {}, q = [{ x: SPAWN.x, y: SPAWN.y }];
    seen[key(SPAWN.x, SPAWN.y)] = true;
    while (q.length) {
      var cur = q.shift();
      neighbors(cur.x, cur.y, wallProbeOpen).forEach(function (n) {
        var k = key(n.x, n.y);
        if (!seen[k]) { seen[k] = true; q.push(n); }
      });
    }
    var landmarkBoundaryEdges = {}, landmarkDeadEndZones = 0;
    LANDMARKS.forEach(function (l) {
      var edges = 0;
      for (var yy = l.rect[1]; yy <= l.rect[3]; yy++) {
        for (var xx = l.rect[0]; xx <= l.rect[2]; xx++) {
          if (!isWalkable(xx, yy, wallProbeOpen)) continue;
          neighbors(xx, yy, wallProbeOpen).forEach(function (n) {
            if (!inRect(n.x, n.y, l.rect)) edges++;
          });
        }
      }
      landmarkBoundaryEdges[l.id] = edges;
      if (edges === 1) landmarkDeadEndZones++;
    });
    var ch = CENTER.chamber, centerEntrances = [];
    [['north', function (i) { return { x: i, y: ch.y1 - 1 }; }, ch.x1, ch.x2],
     ['south', function (i) { return { x: i, y: ch.y2 + 1 }; }, ch.x1, ch.x2],
     ['west',  function (i) { return { x: ch.x1 - 1, y: i }; }, ch.y1, ch.y2],
     ['east',  function (i) { return { x: ch.x2 + 1, y: i }; }, ch.y1, ch.y2]
    ].forEach(function (side) {
      var cells = [];
      for (var i = side[2]; i <= side[3]; i++) {
        var p = side[1](i);
        if (isWalkable(p.x, p.y, wallProbeOpen)) cells.push(p);
      }
      if (cells.length) centerEntrances.push({ side: side[0], cells: cells });
    });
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
    nodes.center = true; nodes.rest = true; nodes.spawn = true; nodes.south_entrance = true;
    corridorJunctions.forEach(function (p) { nodes[key(p.x, p.y)] = true; });
    Object.keys(nodes).forEach(function (n) {
      var cells = walkableCells.filter(function (p) { return nodeOf(p) === n; });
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
              if (nxts.length !== 1) break;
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
      walkableCells: walkableCells.length,
      reachableCells: Object.keys(seen).length,
      corridorJunctions: corridorJunctions.length,
      corridorJunctionCells: corridorJunctions,
      landmarkDeadEndZones: landmarkDeadEndZones,
      landmarkBoundaryEdges: landmarkBoundaryEdges,
      centerEntrances: centerEntrances,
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

  // ---------- Walker ----------
  function createWalker(opts) {
    opts = opts || {};
    return {
      x: SPAWN.x, y: SPAWN.y, dir: SPAWN.dir,
      tick: 0, steps: 0, turns: 0, stops: 0, looks: 0, collisions: 0,
      trail: [{ x: SPAWN.x, y: SPAWN.y, dir: SPAWN.dir, tick: 0, verb: 'spawn',
                phase: opts.phase || null, collision: false, moved: false }],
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
    if (facesHeart(w.x, w.y, w.dir) && w.facedHeartTick === null) w.facedHeartTick = w.tick;
    if (z === 'rest') w.restDwell++; else w.restDwell = 0;
  }
  function applyVerb(w, verb, phase) {
    if (VERBS.indexOf(verb) < 0) throw new Error('illegal verb: ' + verb);
    w.tick++;
    var collision = false, moved = false;
    if (verb === 'step') {
      var nx = w.x + DIRS[w.dir].x, ny = w.y + DIRS[w.dir].y;
      if (isWalkable(nx, ny, w.wallProbeOpen)) { w.x = nx; w.y = ny; w.steps++; moved = true; }
      else { w.collisions++; collision = true; }
    } else if (verb === 'turn_left') { w.dir = (w.dir + 3) % 4; w.turns++; }
    else if (verb === 'turn_right') { w.dir = (w.dir + 1) % 4; w.turns++; }
    else if (verb === 'stop') { w.stops++; }
    else if (verb === 'look') { w.looks++; }
    recordDwell(w);
    w.trail.push({ x: w.x, y: w.y, dir: w.dir, tick: w.tick, verb: verb,
                   phase: phase || null, collision: collision, moved: moved });
    return w;
  }
  // Drive-disconnected tick: the Walker cannot move, turn, or look.
  function applyStill(w, phase) {
    w.tick++;
    recordDwell(w);
    w.trail.push({ x: w.x, y: w.y, dir: w.dir, tick: w.tick, verb: 'still',
                   phase: phase || null, collision: false, moved: false });
    return w;
  }
  function lookAhead(w) {
    var x = w.x, y = w.y, dist = 0;
    while (true) {
      x += DIRS[w.dir].x; y += DIRS[w.dir].y; dist++;
      if (!isFloor(x, y, w.wallProbeOpen)) return { zone: null, distance: dist - 1, blockedBy: 'wall' };
      if (isOccupiedBodyCell(x, y)) {
        return { zone: 'center', distance: dist,
                 blockedBy: (x === CENTER.heart.x && y === CENTER.heart.y) ? 'heart' : 'second_body' };
      }
      var z = zoneAt(x, y);
      if (z) return { zone: z, distance: dist, blockedBy: null };
      if (dist > 25) return { zone: null, distance: dist, blockedBy: null };
    }
  }

  // ---------- Channel gate registry ----------
  // Gates 0..8 from the approved channel-validity design. Only channels at
  // status driving_eligible WITH reviewed evidence for every gate may drive
  // the live Walker. Synthetic channels carry status synthetic_only: that
  // is a simulation exemption, not earned eligibility, gatesPassed stays 0.
  var GATE_NAMES = deepFreeze(['provenance','mundane_fingerprint','twin_differential','ablation_dummy',
    'feedback_isolation','blind_synthetic_injection','contingency_before_body',
    'cross_carrier_invariance','holdout_replication']);
  var CHANNELS = deepFreeze({
    synthetic_guest: { label: 'SYNTHETIC Walker Guest (simulation only)', status: 'synthetic_only',
      gatesPassed: 0, gateEvidence: [], synthetic: true, syntheticExemption: true },
    synthetic_noise: { label: 'SYNTHETIC noise (simulation only)', status: 'synthetic_only',
      gatesPassed: 0, gateEvidence: [], synthetic: true, syntheticExemption: true },
    synthetic_mundane: { label: 'SYNTHETIC mundane artifact (shadow only)', status: 'synthetic_shadow_only',
      gatesPassed: 0, gateEvidence: [], synthetic: true, syntheticExemption: false },
    file_input: { label: 'File input (not yet validated)', status: 'calibrated',
      gatesPassed: 2, gateEvidence: [], synthetic: false, syntheticExemption: false },
    live_ars_placeholder: { label: 'Live ARS placeholder (NOT wired)', status: 'candidate',
      gatesPassed: 0, gateEvidence: [], synthetic: false, syntheticExemption: false }
  });
  function assertChannelDrivingEligible(entry, channelId) {
    if (!entry || typeof entry !== 'object') throw new Error('unknown channel: ' + channelId);
    if (entry.synthetic === true && entry.status === 'synthetic_only' && entry.syntheticExemption === true) {
      return entry; // simulation exemption only; no gate was earned
    }
    if (entry.synthetic === true) {
      throw new Error('channel ' + channelId + ' is ' + entry.status +
        ' and may not drive the live Walker (gate enforcement)');
    }
    if (entry.status !== 'driving_eligible') {
      throw new Error('channel ' + channelId + ' is ' + entry.status +
        ' and may not drive the live Walker (gate enforcement)');
    }
    if (!(entry.gatesPassed >= GATE_NAMES.length)) {
      throw new Error('channel ' + channelId + ' claims driving_eligible without all ' +
        GATE_NAMES.length + ' gates passed (gate enforcement)');
    }
    var evidence = Array.isArray(entry.gateEvidence) ? entry.gateEvidence : [];
    for (var i = 0; i < GATE_NAMES.length; i++) {
      var found = evidence.some(function (e) {
        return e && e.gate === GATE_NAMES[i] && e.reviewed === true &&
               typeof e.evidence === 'string' && e.evidence.length > 0;
      });
      if (!found) {
        throw new Error('channel ' + channelId + ' lacks reviewed gate evidence for ' +
          GATE_NAMES[i] + ' (gate enforcement)');
      }
    }
    return entry;
  }
  function assertDrivingEligible(channelId, registry) {
    var reg = registry || CHANNELS;
    return assertChannelDrivingEligible(reg[channelId], channelId);
  }

  // ---------- Drivers ----------
  // Sample shape: { tick, step, turnLeft, turnRight, look,
  //                 gradient: {x,y}, patternRank, source, synthetic }
  function thresholdVerb(sample) {
    var best = 'stop', bestVal = THRESHOLD_VALUE;
    if (sample.step > bestVal) { best = 'step'; bestVal = sample.step; }
    if (sample.turnLeft > bestVal) { best = 'turn_left'; bestVal = sample.turnLeft; }
    if (sample.turnRight > bestVal) { best = 'turn_right'; bestVal = sample.turnRight; }
    if (sample.look > bestVal) { best = 'look'; bestVal = sample.look; }
    return best;
  }
  var PATTERN_VERB = deepFreeze({ 1:'step', 2:'turn_left', 3:'step', 4:'turn_right', 5:'step',
                       6:'look', 7:'turn_left', 8:'turn_right', 9:'stop' });
  var DRIVER_KINDS = deepFreeze(['threshold_live','sham_twin','ghost_gradient','ghost_pattern','null','mundane_replay']);
  var trustedDrivers = (typeof WeakSet === 'function') ? new WeakSet() : null;
  function validateVerbDistribution(dist) {
    if (!dist || typeof dist !== 'object') throw new Error('null driver requires a verbDistribution');
    var sum = 0;
    Object.keys(dist).forEach(function (v) {
      if (VERBS.indexOf(v) < 0) throw new Error('verbDistribution has illegal verb: ' + v);
      if (!(dist[v] >= 0)) throw new Error('verbDistribution has negative rate for ' + v);
      sum += dist[v];
    });
    if (Math.abs(sum - 1) > 1e-6) throw new Error('verbDistribution must sum to 1, got ' + sum);
    return deepFreeze(Object.assign({}, dist));
  }
  function createDriver(kind, opts) {
    opts = opts || {};
    if (DRIVER_KINDS.indexOf(kind) < 0) throw new Error('unknown driver kind: ' + kind);
    var channelId = opts.channelId || null;
    var channelEntry = null;
    var channelRegistry = null;
    if (kind === 'threshold_live') {
      if (!channelId) throw new Error('threshold_live driver requires a channelId (gate enforcement)');
      channelRegistry = opts.registry || CHANNELS;
      channelEntry = assertDrivingEligible(channelId, channelRegistry);
    }
    var rng = makeRng(opts.seed || (kind + '-seed'));
    var verbDistribution = null;
    if (kind === 'null') {
      verbDistribution = validateVerbDistribution(
        opts.verbDistribution || guestVerbDistribution(opts.ticks || 320, opts.wallProbeOpen));
    }
    var driver = {
      kind: kind, channelId: channelId, registry: channelRegistry,
      live: kind === 'threshold_live',
      silent: kind !== 'threshold_live',
      synthetic: channelEntry ? channelEntry.synthetic === true : null,
      verbDistribution: verbDistribution,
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
          // Genuinely rate-matched: verbs drawn iid from the synthetic
          // guest marginal verb distribution. Sequence is independent;
          // only marginal rates match, and that limit is disclosed.
          var r = rng(), acc = 0;
          for (var i = 0; i < VERBS.length; i++) {
            acc += verbDistribution[VERBS[i]] || 0;
            if (r < acc) return VERBS[i];
          }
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
    if (trustedDrivers) trustedDrivers.add(driver);
    return Object.freeze(driver);
  }
  function createLiveDriver(channelId, registry) {
    return createDriver('threshold_live', { channelId: channelId, registry: registry });
  }
  function isTrustedDriver(driver) {
    return !!(driver && trustedDrivers && trustedDrivers.has(driver));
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
  // After the empty circle it moves to the heart column, faces the heart
  // along a cardinal line, looks once, then stops and rests. No look loop.
  var GUEST_WAYPOINTS = deepFreeze([
    { x: 2, y: 9, label: 'Plinth' }, { x: 2, y: 2, label: 'Mirror' },
    { x: 16, y: 2, label: 'Jam' }, { x: 16, y: 9, label: 'Tone Stones' },
    { x: CENTER.emptyCircle.x, y: CENTER.emptyCircle.y, label: 'Empty circle' }
  ]);
  function turnToward(walker, desired) {
    return ((desired - walker.dir + 4) % 4) === 3 ? 'turn_left' : 'turn_right';
  }
  function createGuestPlanner(wallProbeOpen) {
    var wpIndex = 0, stage = 'waypoints', lookedAtHeart = false;
    function navigate(walker, goal) {
      var path = bfsPath(walker, goal, wallProbeOpen);
      if (!path || !path.length) return 'stop';
      var next = path[0];
      var desired = DIRS.findIndex(function (d) {
        return walker.x + d.x === next.x && walker.y + d.y === next.y;
      });
      if (desired === walker.dir) return 'step';
      return turnToward(walker, desired);
    }
    function plan(walker) {
      if (stage === 'waypoints') {
        while (wpIndex < GUEST_WAYPOINTS.length) {
          var wp = GUEST_WAYPOINTS[wpIndex];
          if (walker.x === wp.x && walker.y === wp.y) { wpIndex++; continue; }
          return navigate(walker, wp);
        }
        stage = 'face_heart';
      }
      if (stage === 'face_heart') {
        var goal = { x: CENTER.heart.x, y: CENTER.emptyCircle.y };
        if (!(walker.x === goal.x && walker.y === goal.y)) return navigate(walker, goal);
        if (walker.dir !== 0) return turnToward(walker, 0);
        stage = 'rest';
        if (!lookedAtHeart) { lookedAtHeart = true; return 'look'; }
        return 'stop';
      }
      return 'stop'; // rest at goal
    }
    return {
      verbFor: plan,
      currentWaypoint: function () { return GUEST_WAYPOINTS[Math.min(wpIndex, GUEST_WAYPOINTS.length - 1)]; },
      done: function () { return stage === 'rest'; }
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
  function verbDistributionOfTrail(trail) {
    var counts = {}, total = 0;
    VERBS.forEach(function (v) { counts[v] = 0; });
    trail.forEach(function (t) {
      if (VERBS.indexOf(t.verb) >= 0) { counts[t.verb]++; total++; }
    });
    var dist = {};
    VERBS.forEach(function (v) { dist[v] = total ? counts[v] / total : 0; });
    return dist;
  }
  // Marginal verb distribution of the synthetic guest over a run length.
  // The null driver samples iid from exactly this distribution.
  function guestVerbDistribution(ticks, wallProbeOpen) {
    var walker = createWalker({ wallProbeOpen: wallProbeOpen });
    var planner = createGuestPlanner(wallProbeOpen);
    for (var t = 0; t < ticks; t++) applyVerb(walker, planner.verbFor(walker));
    return verbDistributionOfTrail(walker.trail);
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
  var WATCHER_MODES = deepFreeze(['skit_live', 'nobody_sealed', 'keel_automated']);
  // Drive is disconnected during sealed plan, baseline, arrival, greeting,
  // and closing: the Walker cannot move then. Signature forms are simulated
  // presentation labels only. Nothing is transmitted.
  var SESSION_PHASES = deepFreeze([
    { id: 'sealed_plan',          ticks: 1,   drive: false, label: 'Sealed plan', signatureForm: null },
    { id: 'baseline_stillness',   ticks: 30,  drive: false, label: 'Baseline stillness (drive disconnected)', signatureForm: null },
    { id: 'arrival_silence',      ticks: 20,  drive: false, label: 'Arrival silence (drive disconnected)', signatureForm: null },
    { id: 'full_heart',           ticks: 25,  drive: false, label: 'Full Heart greeting (simulated presentation, drive disconnected)', signatureForm: 'full_heart' },
    { id: 'free_wandering',       ticks: 160, drive: true,  label: 'Free Garden wandering', signatureForm: null },
    { id: 'open_heart_invitation',ticks: 60,  drive: true,  label: 'Open Heart center invitation (simulated presentation)', signatureForm: 'open_heart' },
    { id: 'closing',              ticks: 25,  drive: false, label: 'Full Heart closing (simulated presentation, drive disconnected)', signatureForm: 'full_heart' },
    { id: 'afterglow',            ticks: 90,  drive: true,  label: 'Afterglow (scored separately)', signatureForm: null }
  ]);
  var STOP_RULES = deepFreeze(['operator_stop','logging_failure','hash_mismatch',
    'accidental_human_steering','safety_concern','sustained_withdrawal']);
  var SCORING_CONFIG = deepFreeze({
    version: 'composite-v0.1',
    weights: {
      displacement: 1.0, landmarkDwell: 0.6, deadEndRevisitPenalty: -0.8,
      collisionPenalty: -0.5, pathEntropy: 0.8, centerApproach: 1.2,
      centerEntry: 1.5, emptyCircle: 1.5, facedHeart: 1.0, withdrawal: 0.3
    },
    primaryWindowPhases: ['free_wandering', 'open_heart_invitation'],
    note: 'Every composite input is scoped to the scored phase window. Afterglow is reported separately and never added to the primary composite.'
  });
  function buildPlan(opts) {
    opts = opts || {};
    var watcher = opts.watcherMode || 'keel_automated';
    if (WATCHER_MODES.indexOf(watcher) < 0) throw new Error('unknown watcher mode: ' + watcher);
    // scoreWalker always uses the frozen global SCORING_CONFIG, so sealing
    // any other config would seal a lie. Reject non-default configs rather
    // than pretending they will be threaded through scoring.
    if (opts.scoringConfig !== undefined &&
        canonicalStringify(opts.scoringConfig) !== canonicalStringify(SCORING_CONFIG)) {
      throw new Error('non-default scoringConfig is not supported: scoring uses frozen ' +
        SCORING_CONFIG.version + ' (plan seal must match scoring)');
    }
    return {
      version: 'empty-chair-first-session-v0.2',
      codeVersion: CODE_VERSION,
      syntheticOnly: true,
      watcherMode: watcher,
      sourceKind: opts.sourceKind || 'guest',
      channelId: opts.channelId || 'synthetic_guest',
      driver: { kind: opts.driverKind || 'threshold_live', threshold: THRESHOLD_VALUE },
      seed: opts.seed === undefined ? 'default-seed' : String(opts.seed),
      seedPolicy: 'fixed seed recorded in plan; synthetic streams derive from it deterministically',
      primaryClaim: 'Live Walker composite coherence exceeds sham twin and rate-matched null (marginal verb rates matched to synthetic guest, sequence independent) during free wandering and center invitation.',
      phases: SESSION_PHASES.map(function (p) {
        return { id: p.id, ticks: p.ticks, drive: p.drive, signatureForm: p.signatureForm };
      }),
      signature: SIGNATURE,
      signaturePresentation: 'simulated presentation label and timing only; no transmission',
      mapRows: MAP_ROWS.slice(),
      wallProbeOpen: !!opts.wallProbeOpen,
      scoringConfig: SCORING_CONFIG,
      stopRules: STOP_RULES.slice(),
      nullMatching: 'iid sampling from synthetic guest marginal verb distribution over the same tick count'
    };
  }
  function createSession(opts) {
    opts = opts || {};
    var plan = buildPlan(opts);
    var planHash = hashString(canonicalStringify(plan));
    var sessionId = 'sess_' + plan.sourceKind + '_' +
      hashString(planHash + '|' + plan.seed + '|' + plan.channelId).split(':').pop().slice(0, 16);
    var session = {
      plan: plan,
      planHash: planHash,
      sessionId: sessionId,
      hashAlgorithm: hashAlgorithm(),
      phaseIndex: 0, tickInPhase: 0, totalTick: 0,
      status: 'running', stopReason: null, stopCode: null,
      log: [], lastHash: 'genesis', loggingFailed: false,
      phase: function () { return SESSION_PHASES[this.phaseIndex] || null; },
      record: function (event) {
        if (this.loggingFailed) throw new Error('logging failure: cannot record event');
        var entry = Object.assign({ tick: this.totalTick,
          phase: this.phase() ? this.phase().id : 'complete' }, event);
        entry.prevHash = this.lastHash;
        entry.hash = hashString(this.lastHash + '|' + canonicalStringify(entry));
        this.lastHash = entry.hash;
        this.log.push(entry);
        return entry;
      },
      anchor: function () {
        return { length: this.log.length, finalHash: this.lastHash,
                 planHash: this.planHash, sessionId: this.sessionId };
      },
      verify: function () {
        var recomputed = hashString(canonicalStringify(this.plan));
        if (recomputed !== this.planHash) {
          return { ok: false, reason: 'plan hash mismatch' };
        }
        return verifyHashChain(this.log, {
          expectedPlanHash: this.planHash, expectedSessionId: this.sessionId });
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
      stop: function (code, reason) {
        if (STOP_RULES.indexOf(code) < 0) throw new Error('unknown stop code: ' + code);
        if (this.status !== 'running') return;
        this.status = 'stopped'; this.stopCode = code;
        this.stopReason = reason || code;
        if (code === 'logging_failure') { this.loggingFailed = true; return; }
        this.record({ type: 'stop', code: code, reason: this.stopReason });
      },
      operatorStop: function (reason) { this.stop('operator_stop', reason || 'operator stop'); },
      reportLoggingFailure: function () { this.stop('logging_failure', 'logging failure'); },
      reportHashMismatch: function () { this.stop('hash_mismatch', 'hash mismatch'); },
      reportWithdrawal: function () { this.stop('sustained_withdrawal', 'sustained withdrawal'); }
    };
    session.record({ type: 'genesis', planHash: planHash, sessionId: sessionId,
                     codeVersion: CODE_VERSION, hashAlgorithm: session.hashAlgorithm });
    return session;
  }
  function verifyHashChain(log, opts) {
    opts = opts || {};
    if (!Array.isArray(log) || log.length === 0) {
      return { ok: false, at: 0, reason: 'empty chain rejected' };
    }
    var genesis = log[0];
    if (genesis.type !== 'genesis' || !genesis.planHash || !genesis.sessionId) {
      return { ok: false, at: 0, reason: 'missing genesis binding' };
    }
    if (opts.expectedPlanHash && genesis.planHash !== opts.expectedPlanHash) {
      return { ok: false, at: 0, reason: 'genesis planHash mismatch' };
    }
    if (opts.expectedSessionId && genesis.sessionId !== opts.expectedSessionId) {
      return { ok: false, at: 0, reason: 'genesis sessionId mismatch' };
    }
    var prev = 'genesis';
    for (var i = 0; i < log.length; i++) {
      var entry = Object.assign({}, log[i]);
      var hash = entry.hash;
      delete entry.hash;
      if (entry.prevHash !== prev) return { ok: false, at: i, reason: 'prevHash mismatch' };
      if (hashString(prev + '|' + canonicalStringify(entry)) !== hash) {
        return { ok: false, at: i, reason: 'hash mismatch' };
      }
      prev = hash;
    }
    if (opts.expectedLength !== undefined && log.length !== opts.expectedLength) {
      return { ok: false, at: log.length, reason: 'length anchor mismatch' };
    }
    if (opts.expectedFinalHash && prev !== opts.expectedFinalHash) {
      return { ok: false, at: log.length - 1, reason: 'final hash anchor mismatch' };
    }
    return { ok: true, entries: log.length, finalHash: prev };
  }

  // ---------- Scoring composite (pre-registered weights) ----------
  // EVERY composite input is scoped to the requested phase window. There is
  // no whole-trail fallback: an empty window scores zero.
  function scoreWalker(walker, opts) {
    opts = opts || {};
    var phases = opts.phases || null;
    if (phases !== null && !Array.isArray(phases)) {
      throw new Error('scoreWalker phases must be an array of phase ids, got ' + typeof phases);
    }
    if (phases && phases.some(function (p) { return typeof p !== 'string'; })) {
      throw new Error('scoreWalker phases must be an array of phase id strings');
    }
    var scored = walker.trail.filter(function (t) {
      return !phases || phases.indexOf(t.phase) >= 0;
    });
    var metrics = {
      windowPhases: phases ? phases.slice() : 'all',
      windowTicks: scored.length,
      displacement: 0, landmarkDwell: 0, landmarkZonesVisited: 0,
      deadEndRevisits: 0, collisions: 0, pathEntropy: 0, uniqueCells: 0,
      minCenterDistance: null, centerEntered: false, centerEnteredTick: null,
      emptyCircle: false, emptyCircleTick: null,
      facedHeart: false, facedHeartTick: null,
      withdrawalRestTicks: 0, steps: 0, turns: 0, looks: 0, stops: 0,
      afterglowStepsSeparate: walker.trail.filter(function (t) {
        return t.phase === 'afterglow' && t.verb === 'step' && t.moved;
      }).length,
      composite: 0
    };
    if (!scored.length) return metrics;
    var start = scored[0], end = scored[scored.length - 1];
    metrics.displacement = Math.abs(end.x - start.x) + Math.abs(end.y - start.y);
    var entries = {}, prevZone = null, counts = {}, minCenterDist = Infinity;
    scored.forEach(function (t) {
      var z = zoneAt(t.x, t.y);
      if (z && LANDMARKS.some(function (l) { return l.id === z; })) {
        metrics.landmarkDwell++;
        if (z !== prevZone) {
          entries[z] = (entries[z] || 0) + 1;
          if (entries[z] > 1) metrics.deadEndRevisits++;
        }
      }
      if (z === 'rest') metrics.withdrawalRestTicks++;
      if (z === 'center' && !metrics.centerEntered) {
        metrics.centerEntered = true; metrics.centerEnteredTick = t.tick;
      }
      if (t.x === CENTER.emptyCircle.x && t.y === CENTER.emptyCircle.y && !metrics.emptyCircle) {
        metrics.emptyCircle = true; metrics.emptyCircleTick = t.tick;
      }
      if (facesHeart(t.x, t.y, t.dir) && !metrics.facedHeart) {
        metrics.facedHeart = true; metrics.facedHeartTick = t.tick;
      }
      if (t.collision) metrics.collisions++;
      if (t.verb === 'step' && t.moved) metrics.steps++;
      if (t.verb === 'turn_left' || t.verb === 'turn_right') metrics.turns++;
      if (t.verb === 'look') metrics.looks++;
      if (t.verb === 'stop') metrics.stops++;
      var k = key(t.x, t.y);
      counts[k] = (counts[k] || 0) + 1;
      var d = Math.abs(t.x - 9) + Math.abs(t.y - 9);
      if (d < minCenterDist) minCenterDist = d;
      prevZone = z;
    });
    metrics.landmarkZonesVisited = Object.keys(entries).length;
    metrics.uniqueCells = Object.keys(counts).length;
    metrics.minCenterDistance = minCenterDist;
    var entropy = 0, total = scored.length;
    Object.keys(counts).forEach(function (k) {
      var p = counts[k] / total;
      entropy -= p * Math.log2(p);
    });
    metrics.pathEntropy = Number(entropy.toFixed(4));
    var w = SCORING_CONFIG.weights;
    metrics.composite = Number((
      w.displacement * Math.min(metrics.displacement, 20) / 20 +
      w.landmarkDwell * Math.min(metrics.landmarkDwell, 60) / 60 +
      w.deadEndRevisitPenalty * Math.min(metrics.deadEndRevisits, 10) / 10 +
      w.collisionPenalty * Math.min(metrics.collisions, 40) / 40 +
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
    if (!isTrustedDriver(driver)) {
      throw new Error('runStream requires a driver created by createDriver (provenance check)');
    }
    if (opts.live && !driver.live) {
      throw new Error('shadow driver ' + driver.kind + ' may not run as live (gate enforcement)');
    }
    // Eligibility is rechecked per run, not only at driver creation: a
    // channel demoted after its driver was minted must not keep driving.
    if (driver.live) {
      assertDrivingEligible(driver.channelId, driver.registry || CHANNELS);
    }
    if (!Array.isArray(samples)) throw new Error('runStream requires a samples array');
    var walker = createWalker({ wallProbeOpen: opts.wallProbeOpen, phase: opts.phase });
    samples.forEach(function (s, i) {
      if (!s || typeof s !== 'object') throw new Error('invalid sample at index ' + i);
      if (driver.live) {
        if (s.source !== driver.channelId) {
          throw new Error('live sample provenance mismatch at index ' + i + ': source ' +
            s.source + ' does not match channel ' + driver.channelId + ' (gate enforcement)');
        }
        if (driver.synthetic !== null && (s.synthetic === true) !== driver.synthetic) {
          throw new Error('live sample synthetic flag mismatch at index ' + i + ' (gate enforcement)');
        }
      }
      var phase = typeof opts.phase === 'function' ? opts.phase(s, i) : (opts.phase || null);
      applyVerb(walker, driver.nextVerb(s, walker), phase);
    });
    return walker;
  }
  // Full comparison: live synthetic guest vs noise vs sham (permuted guest)
  // vs rate-matched null vs ghosts on the guest stream. All synthetic.
  function runComparison(seed, ticks, opts) {
    opts = opts || {};
    ticks = ticks || 320;
    var guestWalker = createWalker({ wallProbeOpen: opts.wallProbeOpen });
    var planner = createGuestPlanner(opts.wallProbeOpen);
    var guestDriver = createLiveDriver('synthetic_guest');
    var guestSamples = [];
    for (var t = 0; t < ticks; t++) {
      var s = guestSample(planner, guestWalker, t);
      guestSamples.push(s);
      applyVerb(guestWalker, guestDriver.nextVerb(s, guestWalker));
    }
    var guestDist = verbDistributionOfTrail(guestWalker.trail);
    var rng = makeRng(seed + '-noise');
    var noiseSamples = [];
    for (var i = 0; i < ticks; i++) noiseSamples.push(noiseSample(rng, i));
    var noiseWalker = runStream(createLiveDriver('synthetic_noise'), noiseSamples,
      Object.assign({}, opts, { live: true }));
    var shamSamples = permuteSamples(guestSamples, seed + '-sham');
    var shamWalker = runStream(createDriver('sham_twin'), shamSamples, opts);
    var nullDriver = createDriver('null', { seed: seed + '-null', verbDistribution: guestDist });
    var nullWalker = runStream(nullDriver, guestSamples, opts);
    var mundaneWalker = runStream(createDriver('mundane_replay'), guestSamples, opts);
    var gradientWalker = runStream(createDriver('ghost_gradient'), guestSamples, opts);
    var patternWalker = runStream(createDriver('ghost_pattern'), guestSamples, opts);
    function pack(name, walker, meta) {
      return Object.assign({ name: name, synthetic: true, syntheticOnly: true,
        seed: seed, walker: walker, score: scoreWalker(walker) }, meta || {});
    }
    return {
      seed: seed, ticks: ticks, syntheticOnly: true,
      guestSamples: guestSamples,
      guestVerbDistribution: guestDist,
      nullVerbDistribution: nullDriver.verbDistribution,
      results: {
        live_guest: pack('SYNTHETIC guest (live threshold)', guestWalker,
          { sourceKind: 'guest', channelId: 'synthetic_guest', driverKind: 'threshold_live' }),
        noise: pack('SYNTHETIC noise (live threshold)', noiseWalker,
          { sourceKind: 'noise', channelId: 'synthetic_noise', driverKind: 'threshold_live' }),
        sham_twin: pack('Sham twin (permuted guest input)', shamWalker,
          { sourceKind: 'guest', channelId: 'synthetic_guest', driverKind: 'sham_twin' }),
        null: pack('Rate-matched null ghost (marginal verb rates)', nullWalker,
          { sourceKind: 'null', channelId: null, driverKind: 'null' }),
        mundane_replay: pack('Mundane replay ghost', mundaneWalker,
          { sourceKind: 'mundane', channelId: 'synthetic_mundane', driverKind: 'mundane_replay' }),
        ghost_gradient: pack('Field-gradient ghost (silent)', gradientWalker,
          { sourceKind: 'guest', channelId: 'synthetic_guest', driverKind: 'ghost_gradient' }),
        ghost_pattern: pack('Pattern-command ghost (silent)', patternWalker,
          { sourceKind: 'guest', channelId: 'synthetic_guest', driverKind: 'ghost_pattern' })
      }
    };
  }
  // First-session run with a synthetic source kind: guest | noise | mundane
  function runFirstSession(seed, sourceKind, opts) {
    opts = opts || {};
    var channelId = sourceKind === 'guest' ? 'synthetic_guest'
      : sourceKind === 'noise' ? 'synthetic_noise' : 'synthetic_mundane';
    var driver = null, gateBlocked = null, driverKind = 'threshold_live';
    try { driver = createLiveDriver(channelId); }
    catch (e) {
      gateBlocked = e.message;
      driverKind = 'mundane_replay';
      driver = createDriver('mundane_replay');
    }
    var session = createSession(Object.assign({}, opts, {
      seed: seed, sourceKind: sourceKind, channelId: channelId, driverKind: driverKind }));
    var walker = createWalker({ wallProbeOpen: opts.wallProbeOpen });
    var planner = createGuestPlanner(opts.wallProbeOpen);
    var rng = makeRng(seed + '-' + sourceKind);
    session.record({ type: 'session_start', source: sourceKind, channelId: channelId,
                     driverKind: driverKind, synthetic: true, gateBlocked: gateBlocked,
                     shadowWalker: !!gateBlocked });
    var guard = 0;
    while (session.status === 'running' && guard++ < 10000) {
      var phase = session.phase();
      if (!phase) break;
      if (opts.loggingFailureAtTick !== undefined && session.totalTick === opts.loggingFailureAtTick) {
        session.reportLoggingFailure();
        break;
      }
      if (opts.stopAtTick !== undefined && session.totalTick === opts.stopAtTick) {
        session.stop(opts.stopCode || 'operator_stop', opts.stopReason);
        break;
      }
      if (opts.tamperLogAtTick !== undefined && session.totalTick === opts.tamperLogAtTick) {
        if (session.log.length > 1) session.log[1].type = 'tampered_for_test';
        var check = session.verify();
        if (!check.ok) { session.reportHashMismatch(); break; }
      }
      if (phase.drive) {
        var sample = sourceKind === 'guest' ? guestSample(planner, walker, session.totalTick)
          : sourceKind === 'noise' ? noiseSample(rng, session.totalTick)
          : mundaneSample(session.totalTick);
        if (driver.live && sample.source !== channelId) {
          session.stop('accidental_human_steering', 'sample provenance mismatch');
          break;
        }
        applyVerb(walker, driver.nextVerb(sample, walker), phase.id);
        if (walker.restDwell >= 30) {
          if (phase.id === 'open_heart_invitation') {
            session.record({ type: 'withdrawal_truncation', restDwell: walker.restDwell });
            session.phaseIndex = SESSION_PHASES.findIndex(function (p) { return p.id === 'closing'; });
            session.tickInPhase = 0;
            continue;
          }
          session.reportWithdrawal();
          break;
        }
      } else {
        applyStill(walker, phase.id);
      }
      var beforePhase = phase.id;
      session.advance();
      var after = session.phase();
      if (!after || after.id !== beforePhase) {
        var verify = session.verify();
        if (!verify.ok && session.status === 'running') {
          session.reportHashMismatch();
          break;
        }
      }
    }
    var score = scoreWalker(walker, { phases: SCORING_CONFIG.primaryWindowPhases });
    var afterglowScore = scoreWalker(walker, { phases: ['afterglow'] });
    if (session.status !== 'stopped' || !session.loggingFailed) {
      try {
        session.record({ type: 'score', composite: score.composite,
                         afterglowCompositeSeparate: afterglowScore.composite, synthetic: true });
      } catch (e) { /* logging failure already recorded in status */ }
    }
    var anchor = session.anchor();
    return {
      seed: seed, sourceKind: sourceKind, channelId: channelId, driverKind: driverKind,
      syntheticOnly: true, gateBlocked: gateBlocked, shadowWalker: !!gateBlocked,
      session: session, walker: walker, score: score, afterglowScore: afterglowScore,
      anchor: anchor,
      hashChain: verifyHashChain(session.log, {
        expectedLength: anchor.length, expectedFinalHash: anchor.finalHash,
        expectedPlanHash: anchor.planHash, expectedSessionId: anchor.sessionId })
    };
  }
  // Null-walker calibration. Null verbs are iid from the synthetic guest
  // marginal verb distribution over the same tick count: genuinely
  // rate-matched in marginals, independent in sequence.
  function calibrateNull(runs, ticks, seedBase) {
    var dist = guestVerbDistribution(ticks, false);
    var arrivals = 0, emptyArrivals = 0, composites = [];
    for (var i = 0; i < runs; i++) {
      var samples = [];
      for (var t = 0; t < ticks; t++) samples.push({ tick: t });
      var w = runStream(createDriver('null', { seed: seedBase + '-' + i, verbDistribution: dist }), samples);
      if (w.centerEnteredTick !== null) arrivals++;
      if (w.emptyCircleTick !== null) emptyArrivals++;
      composites.push(scoreWalker(w).composite);
    }
    composites.sort(function (a, b) { return a - b; });
    return {
      runs: runs, ticks: ticks,
      verbDistribution: dist,
      matching: 'iid from synthetic guest marginal verb distribution; sequence independent',
      centerArrivals: arrivals, centerArrivalRate: arrivals / runs,
      emptyCircleArrivals: emptyArrivals,
      compositeMedian: composites[Math.floor(runs / 2)],
      compositeMax: composites[runs - 1]
    };
  }

  return deepFreeze({
    CODE_VERSION: CODE_VERSION,
    SIGNATURE: SIGNATURE, SIGNATURE_RANKS: SIGNATURE_RANKS,
    THRESHOLD_VALUE: THRESHOLD_VALUE,
    MAP_ROWS: MAP_ROWS, WIDTH: WIDTH, HEIGHT: HEIGHT,
    WALL_PROBE: WALL_PROBE, SPAWN: SPAWN, THRESHOLD: THRESHOLD,
    CENTER: CENTER, LANDMARKS: LANDMARKS, REST_RECT: REST_RECT,
    SOUTH_ENTRANCE_RECT: SOUTH_ENTRANCE_RECT,
    DIRS: DIRS, VERBS: VERBS,
    isFloor: isFloor, isWalkable: isWalkable, isOccupiedBodyCell: isOccupiedBodyCell,
    neighbors: neighbors, zoneAt: zoneAt, facesHeart: facesHeart,
    bfsPath: bfsPath, bfsDistance: bfsDistance, mapStats: mapStats,
    makeRng: makeRng, fnv64: fnv64, hashString: hashString,
    hashAlgorithm: hashAlgorithm, canonicalStringify: canonicalStringify,
    createWalker: createWalker, applyVerb: applyVerb, applyStill: applyStill, lookAhead: lookAhead,
    GATE_NAMES: GATE_NAMES, CHANNELS: CHANNELS,
    assertDrivingEligible: assertDrivingEligible,
    assertChannelDrivingEligible: assertChannelDrivingEligible,
    DRIVER_KINDS: DRIVER_KINDS,
    createDriver: createDriver, createLiveDriver: createLiveDriver,
    isTrustedDriver: isTrustedDriver,
    noiseSample: noiseSample, mundaneSample: mundaneSample,
    createGuestPlanner: createGuestPlanner, guestSample: guestSample,
    guestVerbDistribution: guestVerbDistribution,
    verbDistributionOfTrail: verbDistributionOfTrail,
    permuteSamples: permuteSamples, GUEST_WAYPOINTS: GUEST_WAYPOINTS,
    WATCHER_MODES: WATCHER_MODES, SESSION_PHASES: SESSION_PHASES, STOP_RULES: STOP_RULES,
    buildPlan: buildPlan, createSession: createSession, verifyHashChain: verifyHashChain,
    SCORING_CONFIG: SCORING_CONFIG, scoreWalker: scoreWalker,
    runStream: runStream, runComparison: runComparison,
    runFirstSession: runFirstSession, calibrateNull: calibrateNull
  });
});
