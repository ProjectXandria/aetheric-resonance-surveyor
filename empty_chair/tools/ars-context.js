#!/usr/bin/env node
/*
 * Read-only ARS context snapshot tool.
 * Usage: node tools/ars-context.js [path-to-metrics_archive.jsonl] [tailBytes]
 * Default path is the bundled fixture. Opens the file read-only, tails it,
 * tolerates a torn final line, prints a context snapshot and gate registry.
 * Never writes, never transmits, never drives the Walker.
 */
const fs = require('fs');
const A = require('../src/ars-adapter.js');

const file = process.argv[2] || require('path').join(__dirname, '..', 'fixtures', 'ars-metrics-fixture.jsonl');
const tailBytes = A.validateTailBytes(Number(process.argv[3] || 262144));
const fd = fs.openSync(file, 'r');
try {
  const stat = fs.fstatSync(fd);
  const start = Math.max(0, stat.size - tailBytes);
  const buf = Buffer.alloc(stat.size - start);
  fs.readSync(fd, buf, 0, buf.length, start);
  let text = buf.toString('utf8');
  if (start > 0) text = text.slice(text.indexOf('\n') + 1); // drop partial first line
  const parsed = A.parseMetricsArchive(text);
  const snapshot = A.latestContextSnapshot(parsed, file);
  const registry = A.gateRegistryFromSnapshot(snapshot);
  console.log(JSON.stringify({ snapshot, gateRegistry: registry }, null, 2));
} finally {
  fs.closeSync(fd);
}
