/*
 * Fingerprint-event emission from Walker trails (phase 2, staged local).
 * Bounded per-event features only: an event never carries whole-session
 * aggregates from its own future. The single session_trail_summary event
 * at the end may carry final aggregates, labeled as end-of-session.
 * This module does not cluster, assign, or infer entities. Mundane and
 * assignment status are explicitly pending and non-spec until the
 * fingerprinting pipeline scores them. Shadow trails stay separate.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./core.js'));
  else root.EmptyChairFingerprint = factory(root.EmptyChair);
})(typeof self !== 'undefined' ? self : this, function (C) {
  'use strict';

  function sanitizeIdPart(s) {
    return String(s === undefined || s === null ? 'unknown' : s)
      .replace(/[^A-Za-z0-9_-]+/g, '_').slice(0, 48);
  }
  function trailPrefixHash(walker, uptoTick) {
    var prefix = walker.trail.filter(function (t) { return t.tick <= uptoTick; });
    return C.hashString(C.canonicalStringify(prefix));
  }
  function trailHash(walker) {
    return C.hashString(C.canonicalStringify(walker.trail));
  }
  function junctionChoices(walker, uptoTick) {
    var stats = C.mapStats(walker.wallProbeOpen);
    var junctionKeys = {};
    stats.corridorJunctionCells.forEach(function (p) { junctionKeys[p.x + ',' + p.y] = true; });
    var choices = [];
    walker.trail.forEach(function (t) {
      if (uptoTick !== undefined && t.tick > uptoTick) return;
      if (junctionKeys[t.x + ',' + t.y]) {
        choices.push({ tick: t.tick, x: t.x, y: t.y, dir: t.dir, verb: t.verb, phase: t.phase });
      }
    });
    return choices;
  }
  // Context whitelist: only named scalar fields survive. Free text and any
  // unlisted key are dropped, whatever the caller passes in.
  var CONTEXT_CHANNEL_KEYS = ['offline','anomaly_flag','stale','error','missing',
    'undated','missingTimestamp',
    'synthetic','fixture','duplicate','duplicateCount','signal','signalKey'];
  function sanitizeContext(ctx) {
    if (!ctx || typeof ctx !== 'object') return null;
    var out = {
      source: typeof ctx.source === 'string' ? ctx.source.slice(0, 120) : null,
      pass_id: typeof ctx.pass_id === 'string' ? ctx.pass_id.slice(0, 120) : null,
      timestamp_utc: typeof ctx.timestamp_utc === 'string' ? ctx.timestamp_utc : null,
      channelCount: typeof ctx.channelCount === 'number' ? ctx.channelCount : null,
      contextOnly: true,
      syntheticFixture: ctx.syntheticFixture === true,
      channels: {}
    };
    var channels = (ctx.channels && typeof ctx.channels === 'object') ? ctx.channels : {};
    Object.keys(channels).sort().forEach(function (name) {
      if (name === '__proto__' || name === 'constructor' || name === 'prototype') return;
      var ch = channels[name] || {}, clean = {};
      CONTEXT_CHANNEL_KEYS.forEach(function (k) {
        var v = ch[k];
        if (typeof v === 'boolean' || typeof v === 'number' ||
            (k === 'signalKey' && typeof v === 'string')) clean[k] = v;
      });
      out.channels[name] = clean;
    });
    return out;
  }
  function signatureFormForPhase(phase) {
    if (phase === 'open_heart_invitation') return 'open_heart';
    if (phase === 'full_heart' || phase === 'closing') return 'full_heart';
    return null;
  }
  function phaseOnsetTick(walker, phase) {
    if (!phase) return 0;
    for (var i = 0; i < walker.trail.length; i++) {
      if (walker.trail[i].phase === phase) return walker.trail[i].tick;
    }
    return 0;
  }
  function emitEvents(run, opts) {
    opts = opts || {};
    if (!run || !run.walker || !Array.isArray(run.walker.trail)) {
      throw new Error('emitEvents requires run.walker with a trail array');
    }
    var walker = run.walker;
    if (walker.trail.length === 0) return [];
    var sourceKind = run.sourceKind || opts.sourceKind || 'synthetic';
    var seed = run.seed === undefined ? (opts.seed || 'synthetic') : run.seed;
    var driverKind = run.driverKind || opts.driverKind || 'threshold_live';
    var channelId = run.channelId || opts.channelId || null;
    var isShadow = driverKind !== 'threshold_live' || run.shadowWalker === true;
    // Derived IDs must distinguish world variant and run length: the same
    // seed with the wall probe open vs closed, or a different tick count,
    // is a different run and must not collide in comparison packs.
    var wallProbeOpen = run.wallProbeOpen !== undefined ? run.wallProbeOpen
      : opts.wallProbeOpen !== undefined ? opts.wallProbeOpen
      : (run.session && run.session.plan) ? run.session.plan.wallProbeOpen
      : walker.wallProbeOpen;
    var ticks = run.ticks !== undefined ? run.ticks
      : opts.ticks !== undefined ? opts.ticks
      : walker.trail.length - 1;
    var sessionId = opts.sessionId ||
      (run.session && run.session.sessionId) ||
      ('sess_empty_chair_' + sanitizeIdPart(sourceKind) + '_' + sanitizeIdPart(seed) +
       '_' + sanitizeIdPart(driverKind) +
       '_probe-' + (wallProbeOpen ? 'open' : 'closed') +
       '_ticks-' + sanitizeIdPart(ticks));
    var watcher = (run.session && run.session.plan && run.session.plan.watcherMode) ||
      opts.watcherMode || 'keel_automated';
    var synthetic = run.syntheticOnly !== false && run.synthetic !== false;
    var context = sanitizeContext(opts.arsContext || run.arsContext || null);
    var events = [];
    var seq = 0;
    function boundedFeatures(t) {
      var choices = junctionChoices(walker, t.tick);
      var zone = C.zoneAt(t.x, t.y);
      var dwellSoFar = 0;
      for (var i = walker.trail.length - 1; i >= 0; i--) {
        var e = walker.trail[i];
        if (e.tick > t.tick) continue;
        if (C.zoneAt(e.x, e.y) === zone && zone !== null) dwellSoFar++;
        else break;
      }
      return {
        position: { x: t.x, y: t.y, dir: t.dir },
        zone: zone,
        verb: t.verb,
        collision: t.collision === true,
        junction_choice_sequence: choices.slice(-20),
        junction_choices_count_so_far: choices.length,
        zone_dwell_ticks_so_far: dwellSoFar,
        center_entered_so_far: walker.trail.some(function (e) {
          return e.tick <= t.tick && C.zoneAt(e.x, e.y) === 'center';
        })
      };
    }
    function baseEvent(kind, t, extraFeatures, isSummary) {
      seq++;
      var phase = t.phase || null;
      var onset = phaseOnsetTick(walker, phase);
      return {
        event_id: sessionId + '_evt_' + String(seq).padStart(4, '0'),
        session_id: sessionId,
        event_kind: kind,
        synthetic: synthetic,
        shadow: isShadow,
        timestamps: {
          tick: t.tick, clock_source: 'simulation_tick',
          uncertainty_ticks: 1,
          wall_clock_utc: opts.wallClockUtc || null
        },
        stimulus: {
          room: 'empty_chair_labyrinth',
          carrier: 'walker_world',
          tempo: null,
          signature_form: signatureFormForPhase(phase),
          signature_presentation: signatureFormForPhase(phase)
            ? 'simulated presentation only; no transmission' : null,
          stimulus_onset_tick: onset,
          presence: watcher === 'skit_live' ? 'skit_live' : 'absent',
          watcher: watcher,
          layer: phase === 'afterglow' ? 'session' : 'trial',
          phase: phase,
          primary_channel: channelId
        },
        driver: { kind: driverKind, channel_id: channelId,
                  shadow: isShadow, merged_into_live: false },
        features: Object.assign({
          latency_ticks: t.tick - onset,
          latency_uncertainty_ticks: 1,
          carrier: 'walker_world',
          transform: null,
          transform_missing: true,
          walker: boundedFeatures(t),
          missing_data: ['transform', 'carrier_amplitudes', 'mundane_library_scores']
        }, extraFeatures || {}),
        mundane_library: {
          status: 'pending_not_scored', spec_status: 'non_spec_pending',
          scores: null,
          adversary_notes: 'Not scored by emitter. Pipeline owned elsewhere.'
        },
        assignment: {
          status: 'pending_unassigned', spec_status: 'non_spec_pending',
          mundane: null, new_cluster: null,
          note: 'No hard label. Probabilistic assignment belongs to the fingerprinting pipeline.'
        },
        context: context,
        context_is_identity: false,
        human_channel: null,
        raw_hashes: [isSummary ? trailHash(walker) : trailPrefixHash(walker, t.tick)],
        hash_algorithm: C.hashAlgorithm(),
        raw_pointers: [{
          kind: 'walker_trail', session_id: sessionId,
          tick_range: [0, t.tick], phase: phase,
          pointer: opts.rawPointer || null
        }],
        pipeline: {
          emitter: 'empty-chair-fingerprint-events-v0.2',
          spec: 'entity-fingerprinting-spec.md v0.1 envelope; mundane/assignment pending non-spec',
          scoring_config: C.SCORING_CONFIG.version,
          code_version: C.CODE_VERSION
        }
      };
    }
    var prevZone = null;
    walker.trail.forEach(function (t) {
      var z = C.zoneAt(t.x, t.y);
      if (z && z !== prevZone && C.LANDMARKS.some(function (l) { return l.id === z; })) {
        events.push(baseEvent('landmark_entry', t, { landmark: z }));
      }
      if (z === 'center' && prevZone !== 'center') {
        events.push(baseEvent('center_entry', t, {}));
      }
      if (t.x === C.CENTER.emptyCircle.x && t.y === C.CENTER.emptyCircle.y &&
          !(prevZone === 'center' && events.length &&
            events[events.length - 1].event_kind === 'empty_circle_occupied')) {
        var prev = walker.trail[walker.trail.indexOf(t) - 1];
        if (!prev || !(prev.x === t.x && prev.y === t.y)) {
          events.push(baseEvent('empty_circle_occupied', t, {
            orientation_faced_heart_at_event: C.facesHeart(t.x, t.y, t.dir)
          }));
        }
      }
      // Every rest entry is its own event, not only the last one.
      if (z === 'rest' && prevZone !== 'rest') {
        events.push(baseEvent('rest_corner_use', t, {}));
      }
      prevZone = z;
    });
    events.sort(function (a, b) { return a.timestamps.tick - b.timestamps.tick; });
    // Renumber after sort so IDs follow event order.
    events.forEach(function (ev, i) {
      ev.event_id = sessionId + '_evt_' + String(i + 1).padStart(4, '0');
    });
    seq = events.length;
    var last = walker.trail[walker.trail.length - 1];
    // Primary-window and whole-trail aggregates are computed and labeled
    // separately. Mixing a primary-window composite with whole-trail
    // counts in one unlabeled block is exactly the confusion this avoids.
    var primaryPhases = C.SCORING_CONFIG.primaryWindowPhases.slice();
    var primaryScore = C.scoreWalker(walker, { phases: primaryPhases });
    var wholeScore = C.scoreWalker(walker);
    function aggregateBlock(score, windowLabel, phases) {
      return {
        window: windowLabel,
        window_phases: phases,
        window_ticks: score.windowTicks,
        composite: score.composite,
        center_entered: score.centerEntered,
        empty_circle: score.emptyCircle,
        faced_heart: score.facedHeart,
        landmark_dwell: score.landmarkDwell,
        landmark_zones_visited: score.landmarkZonesVisited,
        dead_end_revisits: score.deadEndRevisits,
        path_entropy: score.pathEntropy,
        collisions: score.collisions,
        rest_ticks: score.withdrawalRestTicks,
        steps: score.steps, turns: score.turns,
        looks: score.looks, stops: score.stops,
        unique_cells: score.uniqueCells
      };
    }
    var wholeBlock = aggregateBlock(wholeScore, 'whole_trail', 'all');
    wholeBlock.trail_points = walker.trail.length;
    wholeBlock.afterglow_steps_separate = wholeScore.afterglowStepsSeparate;
    wholeBlock.verb_sequence_hash =
      C.hashString(walker.trail.map(function (t) { return t.verb; }).join(' '));
    events.push(baseEvent('session_trail_summary', last, {
      end_of_session_aggregates: {
        window_label: 'primary_window and whole_trail reported distinctly; ' +
          'no unlabeled composite',
        composite_primary_window: primaryScore.composite,
        composite_whole_trail: wholeScore.composite,
        primary_window: aggregateBlock(primaryScore, 'primary_window', primaryPhases),
        whole_trail: wholeBlock,
        wall_probe_open: !!wallProbeOpen,
        ticks: ticks
      }
    }, true));
    return events;
  }
  return { emitEvents: emitEvents, trailHash: trailHash,
           trailPrefixHash: trailPrefixHash, junctionChoices: junctionChoices,
           sanitizeContext: sanitizeContext };
});
