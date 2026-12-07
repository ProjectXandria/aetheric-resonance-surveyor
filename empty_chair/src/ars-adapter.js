/*
 * Read-only ARS file adapter (phase 2, staged local).
 * Parses ARS metrics-archive JSONL text into a context snapshot.
 * ARS readings are context covariates only. They never drive the live
 * Walker: every real channel enters the gate registry as candidate with
 * zero gates passed, and the same core gate enforcement that blocks the
 * live placeholder blocks these registry entries too.
 * No network, no credentials, no writes, no transmission.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory(require('./core.js'));
  } else {
    root.EmptyChairArs = factory(root.EmptyChair || null);
  }
})(typeof self !== 'undefined' ? self : this, function (C) {
  'use strict';

  var SIGNAL_KEYS = Object.freeze(['z', 'max_abs_z', 'rate_zscore', 'kp_jump', 'excess_db']);
  // True whitelist: only these metric keys are ever named in output.
  var METRIC_KEY_WHITELIST = Object.freeze(SIGNAL_KEYS.concat(
    ['kp_latest', 'recent_count', 'stale', 'error', 'synthetic', 'fixture']));
  var RESERVED_CHANNELS = { '__proto__': true, 'constructor': true, 'prototype': true };
  var MAX_TAIL_BYTES = 16 * 1024 * 1024;

  function validateTailBytes(n) {
    if (!Number.isInteger(n) || n < 1 || n > MAX_TAIL_BYTES) {
      throw new Error('tailBytes must be an integer between 1 and ' + MAX_TAIL_BYTES + ', got ' + n);
    }
    return n;
  }
  function parseTimestamp(v) {
    if (typeof v !== 'string') return null;
    var ms = Date.parse(v);
    return Number.isFinite(ms) ? ms : null;
  }

  function parseMetricsArchive(text, opts) {
    opts = opts || {};
    var lines = String(text).split('\n');
    var lastNonEmpty = -1;
    for (var j = lines.length - 1; j >= 0; j--) {
      if (lines[j].trim()) { lastNonEmpty = j; break; }
    }
    var records = [], torn = 0, malformed = 0;
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (!line) continue;
      var rec;
      try { rec = JSON.parse(line); }
      catch (e) {
        // Torn final line from a concurrent append, with or without a
        // trailing newline after it. Earlier bad lines are malformed.
        if (i === lastNonEmpty) torn++; else malformed++;
        continue;
      }
      if (!rec || typeof rec.channel !== 'string' || !rec.channel ||
          RESERVED_CHANNELS[rec.channel]) { malformed++; continue; }
      var metrics = (rec.metrics && typeof rec.metrics === 'object' && !Array.isArray(rec.metrics))
        ? rec.metrics : {};
      var signal = null, signalKey = null;
      for (var k = 0; k < SIGNAL_KEYS.length; k++) {
        var v = metrics[SIGNAL_KEYS[k]];
        if (typeof v === 'number' && Number.isFinite(v)) { signal = v; signalKey = SIGNAL_KEYS[k]; break; }
      }
      var tsMs = parseTimestamp(rec.timestamp_utc);
      var fixture = metrics.fixture === true;
      records.push({
        pass_id: typeof rec.pass_id === 'string' && rec.pass_id ? rec.pass_id : null,
        timestamp_utc: tsMs === null ? null : rec.timestamp_utc,
        timestamp_ms: tsMs,
        channel: rec.channel,
        anomaly_flag: rec.anomaly_flag === true,
        offline: rec.offline === true,
        stale: metrics.stale === true,
        error: metrics.error === true || typeof metrics.error === 'string',
        fixture: fixture,
        // Fixture labeling is preserved as synthetic so fixture data can
        // never masquerade as real readings downstream.
        synthetic: metrics.synthetic === true || fixture,
        signal: signal,
        signalKey: signalKey,
        metricKeys: METRIC_KEY_WHITELIST.filter(function (key) {
          return Object.prototype.hasOwnProperty.call(metrics, key);
        })
      });
    }
    if (opts.maxRecords && records.length > opts.maxRecords) {
      records = records.slice(records.length - opts.maxRecords);
    }
    return { records: records, tornLines: torn, malformedLines: malformed };
  }

  // Latest-pass snapshot. Records group by pass_id; records without a
  // pass_id group only with records sharing their exact timestamp, never
  // mixed into a named pass. Records with neither are ungrouped and
  // excluded. Future-dated records (beyond a small skew allowance) cannot
  // hijack the latest snapshot. Duplicate channels in the selected group
  // are flagged, last record wins.
  function latestContextSnapshot(parsed, sourceLabel, opts) {
    opts = opts || {};
    var nowMs = opts.nowUtc ? parseTimestamp(opts.nowUtc)
      : (typeof opts.nowMs === 'number' ? opts.nowMs : Date.now());
    var maxFutureSkewMs = typeof opts.maxFutureSkewMs === 'number' ? opts.maxFutureSkewMs : 5 * 60 * 1000;
    var groups = Object.create(null);
    var ungrouped = 0, futureDated = 0;
    parsed.records.forEach(function (r) {
      if (r.timestamp_ms !== null && nowMs !== null && r.timestamp_ms > nowMs + maxFutureSkewMs) {
        futureDated++;
        return;
      }
      var groupKey = r.pass_id ? 'pass:' + r.pass_id
        : (r.timestamp_ms !== null ? 'ts:' + r.timestamp_ms : null);
      if (!groupKey) { ungrouped++; return; }
      if (!groups[groupKey]) {
        groups[groupKey] = { pass_id: r.pass_id, maxTs: null, records: [] };
      }
      var g = groups[groupKey];
      g.records.push(r);
      if (r.timestamp_ms !== null && (g.maxTs === null || r.timestamp_ms > g.maxTs)) {
        g.maxTs = r.timestamp_ms;
      }
    });
    var best = null;
    Object.keys(groups).forEach(function (k) {
      var g = groups[k];
      if (g.maxTs === null) return;
      if (!best || g.maxTs > best.maxTs) best = g;
    });
    var channels = Object.create(null);
    var duplicateChannels = [];
    var undatedChannels = [];
    var syntheticFixture = false;
    if (best) {
      best.records.forEach(function (r) {
        if (r.fixture) syntheticFixture = true;
        var prev = channels[r.channel];
        var duplicateCount = prev ? (prev.duplicateCount || 1) + 1 : 1;
        if (prev && duplicateChannels.indexOf(r.channel) < 0) duplicateChannels.push(r.channel);
        // An undated record can join a dated pass by pass_id; it must be
        // flagged, never silently presented as timestamped.
        var undated = r.timestamp_ms === null;
        if (undated && undatedChannels.indexOf(r.channel) < 0) undatedChannels.push(r.channel);
        channels[r.channel] = {
          offline: r.offline, anomaly_flag: r.anomaly_flag, stale: r.stale,
          error: r.error, synthetic: r.synthetic, fixture: r.fixture,
          signal: r.signal, signalKey: r.signalKey,
          timestamp_utc: r.timestamp_utc,
          undated: undated, missingTimestamp: undated,
          duplicate: duplicateCount > 1, duplicateCount: duplicateCount,
          missing: r.offline || r.error || r.stale || r.signal === null || undated
        };
      });
    }
    return {
      source: sourceLabel || 'metrics_archive.jsonl',
      pass_id: best ? best.pass_id : null,
      timestamp_utc: best && best.maxTs !== null ? new Date(best.maxTs).toISOString() : null,
      channelCount: Object.keys(channels).length,
      channels: channels,
      duplicateChannels: duplicateChannels,
      undatedChannels: undatedChannels,
      ungroupedRecords: ungrouped,
      futureDatedRecords: futureDated,
      syntheticFixture: syntheticFixture,
      tornLines: parsed.tornLines,
      malformedLines: parsed.malformedLines,
      contextOnly: true,
      note: 'ARS readings are context covariates only, never identity features, never live drive.'
    };
  }

  // Honest gate registry: real channels start candidate, zero gates passed,
  // no evidence. Connected to core enforcement: assertDrivingEligible on
  // any of these entries throws through the same code path as the live
  // placeholder.
  function gateRegistryFromSnapshot(snapshot) {
    var registry = Object.create(null);
    Object.keys(snapshot.channels).sort().forEach(function (name) {
      var ch = snapshot.channels[name];
      registry['ars_' + name] = {
        label: 'ARS channel ' + name + ' (real, read-only context)',
        status: 'candidate',
        gatesPassed: 0,
        gateEvidence: [],
        drivingEligible: false,
        synthetic: false,
        syntheticFixture: snapshot.syntheticFixture === true,
        offline: ch.offline, stale: ch.stale, error: ch.error, missing: ch.missing,
        undated: ch.undated === true, missingTimestamp: ch.missingTimestamp === true,
        evidence: 'Present in metrics archive snapshot. No gate evidence evaluated yet.'
      };
    });
    return registry;
  }
  function assertDrivingEligible(registry, channelId) {
    if (C && C.assertChannelDrivingEligible) {
      return C.assertChannelDrivingEligible(registry[channelId], channelId);
    }
    var entry = registry[channelId];
    if (!entry) throw new Error('unknown channel: ' + channelId);
    throw new Error('channel ' + channelId + ' is ' + entry.status +
      ' and may not drive the live Walker (gate enforcement)');
  }
  function assertNotDrivingEligible(registry, channelId) {
    try {
      assertDrivingEligible(registry, channelId);
    } catch (e) {
      if (/unknown channel/.test(e.message)) throw e;
      return true;
    }
    throw new Error('unexpected driving eligibility for ' + channelId);
  }
  // Shadow-only sample from context: ghost drivers may score it
  // counterfactually. It is never a live sample and runStream provenance
  // checks reject it for live drivers.
  function shadowSampleFromSnapshot(snapshot, tick) {
    if (!Number.isInteger(tick) || tick < 0) throw new Error('tick must be a nonnegative integer');
    var names = Object.keys(snapshot.channels).sort();
    function pulseFor(index) {
      var ch = snapshot.channels[names[index % names.length]];
      if (!ch || ch.missing || ch.signal === null) return 0.05;
      return Math.min(0.95, Math.abs(ch.signal) / 4);
    }
    return {
      tick: tick, synthetic: false, source: 'ars_context_shadow_only',
      contextOnly: true, drivingEligible: false,
      step: names.length ? pulseFor(tick) : 0.05,
      turnLeft: names.length ? pulseFor(tick + 7) : 0.05,
      turnRight: names.length ? pulseFor(tick + 13) : 0.05,
      look: names.length ? pulseFor(tick + 19) : 0.05,
      gradient: { x: 0, y: 0 }, patternRank: 9
    };
  }

  return {
    SIGNAL_KEYS: SIGNAL_KEYS,
    METRIC_KEY_WHITELIST: METRIC_KEY_WHITELIST,
    MAX_TAIL_BYTES: MAX_TAIL_BYTES,
    validateTailBytes: validateTailBytes,
    parseMetricsArchive: parseMetricsArchive,
    latestContextSnapshot: latestContextSnapshot,
    gateRegistryFromSnapshot: gateRegistryFromSnapshot,
    assertDrivingEligible: assertDrivingEligible,
    assertNotDrivingEligible: assertNotDrivingEligible,
    shadowSampleFromSnapshot: shadowSampleFromSnapshot
  };
});
