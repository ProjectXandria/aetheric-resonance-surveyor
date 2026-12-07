#!/usr/bin/env node
// Null-walker calibration and synthetic separation numbers. Synthetic only.
const C = require('../src/core.js');
const runs = Number(process.argv[2] || 200);
const ticks = Number(process.argv[3] || 320);
console.log('map', JSON.stringify(C.mapStats(false)));
console.log('map wall probe open', JSON.stringify(C.mapStats(true)));
console.log('null calibration', JSON.stringify(C.calibrateNull(runs, ticks, 'calibration')));
for (let i = 1; i <= 5; i++) {
  const cmp = C.runComparison('cal-sep-' + i, ticks);
  const row = {};
  Object.keys(cmp.results).forEach(k => { row[k] = cmp.results[k].score.composite; });
  console.log('comparison seed cal-sep-' + i, JSON.stringify(row));
}
const g = C.runFirstSession('cal-session', 'guest', {});
const n = C.runFirstSession('cal-session', 'noise', {});
console.log('first session guest composite', g.score.composite, 'center', g.score.centerEntered);
console.log('first session noise composite', n.score.composite, 'center', n.score.centerEntered);
