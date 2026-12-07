/*
 * Fingerprint-event emission from Walker trails (phase 2, staged local).
 * Emits events compatible with entity-fingerprinting-spec.md v0.1 envelope.
 * This module does not cluster, assign, or infer entities. Assignment is
 * left unassigned for the fingerprinting pipeline owned elsewhere.
 * Shadow-driver trails must be emitted separately, never merged into live.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./core.js'));
  else root.EmptyChairFingerprint = factory(root.EmptyChair);
})(typeof self !== 'undefined' ? self : this, function (C) {
  'use strict';

  function trailHash(walker) {
    return 'fnv64:' + C.fnv64(JSON.stringify(walker.trail));
  }
  function junctionChoices(walker) {
    var stats = C.mapStats(walker.wallProbeOpen);
    var junctionKeys = {};
    stats.corridorJunctionCells.forEach(function (p) { junctionKeys[p.x + ',' + p.y] = true; });
    var choices = [];
    walker.trail.forEach(function (t, i) {
      if (junctionKeys[t.x + ',' + t.y]) {
        choices.push({ tick: t.tick, x: t.x, y: t.y, dir: t.dir, verb: t.verb, index: i });
      }
    });
    return choices;
  }
  function verbSequence(walker) {
    return walker.trail.map(function (t) { return t.verb; }).join(' ');
  }
  function emitEvents(run, opts) {
    opts = opts || {};
    var walker = run.walker;
    var sessionId = opts.sessionId || ('sess_empty_chair_' + (run.seed || 'synthetic'));
    var watcher = (run.session && run.session.plan && run.session.plan.watcherMode) || opts.watcherMode || 'keel_automated';
    var driverKind = opts.driverKind || 'threshold_live';
    var isShadow = driverKind !== 'threshold_live';
    var score = run.score || C.scoreWalker(walker);
    var events = [];
    var seq = 0;
    function baseEvent(kind, tick, phase, extraFeatures) {
      seq++;
      return {
        event_id: 'evt_empty_chair_' + String(seq).padStart(4, '0'),
        session_id: sessionId,
        event_kind: kind,
        synthetic: run.syntheticOnly !== false,
        timestamps: {
          tick: tick, clock_source: 'simulation_tick',
          uncertainty_ticks: 0,
          wall_clock_utc: opts.wallClockUtc || null
        },
        stimulus: {
          room: 'empty_chair_labyrinth',
          carrier: 'walker_world',
          tempo: null,
          signature_form: phase === 'open_heart_invitation' ? 'open_heart'
            : phase === 'full_heart' || phase === 'closing' ? 'full_heart' : 'baseline',
          presence: watcher === 'skit_live' ? 'skit_live' : 'absent',
          watcher: watcher,
          layer: phase === 'afterglow' ? 'session' : 'trial',
          primary_window: phase || null,
          primary_channel: opts.channelId || 'synthetic_guest'
        },
        driver: { kind: driverKind, shadow: isShadow, merged_into_live: false },
        features: Object.assign({
          latency_ticks: [tick, 0],
          carrier: 'walker_world',
          transform: null,
          transform_missing: true,
          walker: {
            junction_choices: junctionChoices(walker).length,
            landmark_dwell: score.landmarkDwell,
            landmark_zones_visited: score.landmarkZonesVisited,
            dead_end_revisits: score.deadEndRevisits,
            path_entropy: score.pathEntropy,
            center_entered: score.centerEntered,
            empty_circle: score.emptyCircle,
            faced_heart: score.facedHeart,
            rest_ticks: score.withdrawalRestTicks,
            collisions: score.collisions,
            composite: score.composite
          },
          missing_data: ['transform', 'carrier_amplitudes', 'mundane_library_scores']
        }, extraFeatures || {}),
        mundane_library: { scores: null, adversary_notes: 'Not scored by emitter. Pipeline owned elsewhere.' },
        assignment: {
          mundane: null, new_cluster: null, status: 'unassigned_pending_pipeline',
          note: 'No hard label. Probabilistic assignment belongs to the fingerprinting pipeline.'
        },
        context: opts.arsContext || null,
        context_is_identity: false,
        human_channel: null,
        raw_hashes: [trailHash(walker)],
        raw_pointers: [],
        pipeline: {
          emitter: 'empty-chair-fingerprint-events-v0.1',
          spec: 'entity-fingerprinting-spec.md v0.1',
          scoring_config: C.SCORING_CONFIG.version
        }
      };
    }
    // Bounded events: landmark entries, center entry, empty circle, withdrawal, summary.
    var prevZone = null;
    walker.trail.forEach(function (t) {
      var z = C.zoneAt(t.x, t.y);
      if (z && z !== prevZone && C.LANDMARKS.some(function (l) { return l.id === z; })) {
        events.push(baseEvent('landmark_entry', t.tick, t.phase, { landmark: z }));
      }
      prevZone = z;
    });
    if (walker.centerEnteredTick !== null) {
      events.push(baseEvent('center_entry', walker.centerEnteredTick, null, {}));
    }
    if (walker.emptyCircleTick !== null) {
      events.push(baseEvent('empty_circle_occupied', walker.emptyCircleTick, null, {
        orientation_faced_heart: walker.facedHeartTick !== null
      }));
    }
    if ((walker.zoneDwell.rest || 0) > 0) {
      events.push(baseEvent('rest_corner_use', walker.tick, null, {
        rest_ticks: walker.zoneDwell.rest
      }));
    }
    events.push(baseEvent('session_trail_summary', walker.tick, null, {
      verb_sequence_hash: 'fnv64:' + C.fnv64(verbSequence(walker)),
      trail_points: walker.trail.length,
      afterglow_steps_separate: score.afterglowStepsSeparate
    }));
    return events;
  }
  return { emitEvents: emitEvents, trailHash: trailHash, junctionChoices: junctionChoices };
});
