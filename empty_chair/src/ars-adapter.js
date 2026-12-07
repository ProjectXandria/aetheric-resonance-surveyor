/*
 * Read-only ARS file adapter (phase 2, staged local).
 * Parses ARS metrics-archive JSONL text into a context snapshot.
 * ARS readings are context covariates only. They never drive the live
 * Walker: every real channel enters the gate registry as candidate with
 * zero gates passed until gate evidence exists and is reviewed.
 * No network, no credentials, no writes, no transmission.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.EmptyChairArs = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // Whitelisted numeric metric keys used for a shadow signal strength.
  var SIGNAL_KEYS = ['z', 'max_abs_z', 'rate_zscore', 'kp_jump', 'excess_db'];
  // Free-text fields are never copied into snapshots or events.
  var FORBIDDEN_KEYS = ['now_playing', 'title', 'content', 'stream_name', 'djmail'];

  function parseMetricsArchive(text, opts) {
    opts = opts || {};
    var lines = String(text).split('\n');
    var records = [], torn = 0, malformed = 0;
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (!line) continue;
      var rec;
      try { rec = JSON.parse(line); }
      catch (e) {
        // Tolerate a torn final line from a concurrent append.
        if (i === lines.length - 1) torn++; else malformed++;
        continue;
      }
      if (!rec || typeof rec.channel !== 'string') { malformed++; continue; }
      var metrics = (rec.metrics && typeof rec.metrics === 'object') ? rec.metrics : {};
      var signal = null, signalKey = null;
      for (var k = 0; k < SIGNAL_KEYS.length; k++) {
        var v = metrics[SIGNAL_KEYS[k]];
        if (typeof v === 'number' && Number.isFinite(v)) { signal = v; signalKey = SIGNAL_KEYS[k]; break; }
      }
      records.push({
        pass_id: rec.pass_id || null,
        timestamp_utc: rec.timestamp_utc || null,
        channel: rec.channel,
        anomaly_flag: !!rec.anomaly_flag,
        offline: !!rec.offline,
        stale: !!metrics.stale,
        error: !!metrics.error,
        synthetic: !!metrics.synthetic,
        signal: signal,
        signalKey: signalKey,
        metricKeys: Object.keys(metrics).filter(function (key) {
          return FORBIDDEN_KEYS.indexOf(key) < 0;
        })
      });
    }
    if (opts.maxRecords && records.length > opts.maxRecords) {
      records = records.slice(records.length - opts.maxRecords);
    }
    return { records: records, tornLines: torn, malformedLines: malformed };
  }

  function latestContextSnapshot(parsed, sourceLabel) {
    var records = parsed.records;
    if (!records.length) {
      return { source: sourceLabel || 'unknown', pass_id: null, timestamp_utc: null,
               channelCount: 0, channels: {}, tornLines: parsed.tornLines,
               malformedLines: parsed.malformedLines, contextOnly: true };
    }
    var latestTs = records.reduce(function (m, r) {
      return (r.timestamp_utc && r.timestamp_utc > m) ? r.timestamp_utc : m;
    }, '');
    var latestPass = null;
    records.forEach(function (r) { if (r.timestamp_utc === latestTs) latestPass = r.pass_id; });
    var channels = {};
    records.forEach(function (r) {
      if (latestPass && r.pass_id !== latestPass) return;
      channels[r.channel] = {
        offline: r.offline, anomaly_flag: r.anomaly_flag, stale: r.stale,
        error: r.error, synthetic: r.synthetic,
        signal: r.signal, signalKey: r.signalKey,
        missing: r.offline || r.error || r.signal === null
      };
    });
    return {
      source: sourceLabel || 'metrics_archive.jsonl',
      pass_id: latestPass, timestamp_utc: latestTs || null,
      channelCount: Object.keys(channels).length, channels: channels,
      tornLines: parsed.tornLines, malformedLines: parsed.malformedLines,
      contextOnly: true,
      note: 'ARS readings are context covariates only, never identity features, never live drive.'
    };
  }

  // Honest gate registry: real channels start candidate, zero gates passed.
  // Nothing here fabricates a gate pass. Driving eligibility requires gate
  // evidence reviewed outside this adapter.
  function gateRegistryFromSnapshot(snapshot) {
    var registry = {};
    Object.keys(snapshot.channels).sort().forEach(function (name) {
      var ch = snapshot.channels[name];
      registry['ars_' + name] = {
        label: 'ARS channel ' + name + ' (real, read-only context)',
        status: 'candidate',
        gatesPassed: 0,
        drivingEligible: false,
        synthetic: false,
        offline: ch.offline, stale: ch.stale, error: ch.error,
        evidence: 'Present in metrics archive snapshot. No gate evidence evaluated yet.'
      };
    });
    return registry;
  }
  function assertNotDrivingEligible(registry, channelId) {
    var entry = registry[channelId];
    if (!entry) throw new Error('unknown ARS channel: ' + channelId);
    if (entry.drivingEligible || entry.status === 'driving_eligible') {
      throw new Error('unexpected driving eligibility for ' + channelId);
    }
    return true;
  }
  // Shadow-only sample from context: lets ghost drivers score counterfactually
  // against real ARS context without any live drive. Labeled clearly.
  function shadowSampleFromSnapshot(snapshot, tick) {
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
    parseMetricsArchive: parseMetricsArchive,
    latestContextSnapshot: latestContextSnapshot,
    gateRegistryFromSnapshot: gateRegistryFromSnapshot,
    assertNotDrivingEligible: assertNotDrivingEligible,
    shadowSampleFromSnapshot: shadowSampleFromSnapshot
  };
});
