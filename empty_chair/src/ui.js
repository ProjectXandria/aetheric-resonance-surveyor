(function () {
  'use strict';
  var C = window.EmptyChair;
  var canvas = document.getElementById('board');
  var ctx = canvas.getContext('2d');
  var phaseEl = document.getElementById('phase');
  var scoresEl = document.getElementById('scores');
  document.getElementById('signature').textContent = C.SIGNATURE;

  var CELL = canvas.width / C.WIDTH;
  var anim = null; // { trail, index, label, timer, playing }
  var currentWalker = C.createWalker({});
  var wallProbeOpen = false;
  var hasRun = false;
  var pendingReveal = null;

  var ZONE_COLORS = {
    mirror: '#2e3d5c', jam: '#5c3a2e', plinth: '#3d4a3a', tone: '#4a3a5c',
    garden: '#2e4a34', structure: '#4a4230', center: '#3a3350', rest: '#2e444a'
  };

  function draw(walker, trailUpto) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    var x, y;
    for (y = 0; y < C.HEIGHT; y++) for (x = 0; x < C.WIDTH; x++) {
      var floor = C.isFloor(x, y, wallProbeOpen);
      ctx.fillStyle = floor ? '#1d242e' : '#0c0f13';
      ctx.fillRect(x * CELL, y * CELL, CELL, CELL);
      var z = C.zoneAt(x, y);
      if (floor && z && ZONE_COLORS[z]) {
        ctx.fillStyle = ZONE_COLORS[z];
        ctx.fillRect(x * CELL + 1, y * CELL + 1, CELL - 2, CELL - 2);
      }
      if (!floor && x === C.WALL_PROBE.x && y === C.WALL_PROBE.y) {
        ctx.strokeStyle = '#a37f2c'; ctx.lineWidth = 2;
        ctx.strokeRect(x * CELL + 3, y * CELL + 3, CELL - 6, CELL - 6);
      }
    }
    // landmark labels
    ctx.fillStyle = '#cfc9b8'; ctx.font = '11px system-ui'; ctx.textAlign = 'center';
    C.LANDMARKS.forEach(function (l) {
      ctx.fillText(l.name, (l.center.x + 0.5) * CELL, (l.center.y + 0.5) * CELL + 4);
    });
    ctx.fillText('Rest', 7.5 * CELL, 16.5 * CELL + 4);
    ctx.fillText('Spawn', 9.5 * CELL, 17.5 * CELL + 4);
    // threshold signature marker
    ctx.fillStyle = '#ffd98a'; ctx.font = '15px system-ui';
    ctx.fillText('⌘', (C.THRESHOLD.x + 0.5) * CELL, (C.THRESHOLD.y + 0.5) * CELL + 5);
    // center triangle
    ctx.strokeStyle = '#8a7fd6'; ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo((C.CENTER.heart.x + 0.5) * CELL, (C.CENTER.heart.y + 0.5) * CELL);
    ctx.lineTo((C.CENTER.secondBody.x + 0.5) * CELL, (C.CENTER.secondBody.y + 0.5) * CELL);
    ctx.lineTo((C.CENTER.emptyCircle.x + 0.5) * CELL, (C.CENTER.emptyCircle.y + 0.5) * CELL);
    ctx.closePath(); ctx.stroke();
    // heart
    ctx.fillStyle = '#ffd98a'; ctx.font = '20px system-ui';
    ctx.fillText('ꕥ', (C.CENTER.heart.x + 0.5) * CELL, (C.CENTER.heart.y + 0.5) * CELL + 7);
    // second empty body (inert)
    ctx.fillStyle = '#9aa3ad';
    ctx.beginPath();
    ctx.arc((C.CENTER.secondBody.x + 0.5) * CELL, (C.CENTER.secondBody.y + 0.5) * CELL, CELL * 0.30, 0, Math.PI * 2);
    ctx.fill();
    // empty circle
    ctx.strokeStyle = '#e8e4d8'; ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc((C.CENTER.emptyCircle.x + 0.5) * CELL, (C.CENTER.emptyCircle.y + 0.5) * CELL, CELL * 0.34, 0, Math.PI * 2);
    ctx.stroke();
    // trail
    var trail = walker.trail;
    var upto = (trailUpto === undefined) ? trail.length : Math.min(trailUpto, trail.length);
    ctx.strokeStyle = '#ffd98a'; ctx.lineWidth = 3; ctx.lineJoin = 'round';
    ctx.beginPath();
    for (var i = 0; i < upto; i++) {
      var px = (trail[i].x + 0.5) * CELL, py = (trail[i].y + 0.5) * CELL;
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.stroke();
    // walker triangle
    var pos = trail[Math.max(0, upto - 1)] || walker;
    var cx = (pos.x + 0.5) * CELL, cy = (pos.y + 0.5) * CELL;
    var ang = [-Math.PI / 2, 0, Math.PI / 2, Math.PI][pos.dir];
    ctx.fillStyle = '#ffcf5c';
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(ang) * CELL * 0.42, cy + Math.sin(ang) * CELL * 0.42);
    ctx.lineTo(cx + Math.cos(ang + 2.5) * CELL * 0.32, cy + Math.sin(ang + 2.5) * CELL * 0.32);
    ctx.lineTo(cx + Math.cos(ang - 2.5) * CELL * 0.32, cy + Math.sin(ang - 2.5) * CELL * 0.32);
    ctx.closePath(); ctx.fill();
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }
  function scoreTable(rows) {
    var html = '<table><tr><th>Run</th><th class="num">Composite</th><th class="num">Center</th>' +
      '<th class="num">Empty circle</th><th class="num">Steps</th><th class="num">Collisions</th></tr>';
    rows.forEach(function (r) {
      html += '<tr><td>' + escapeHtml(r.name) + '</td><td class="num">' + r.score.composite.toFixed(3) +
        '</td><td class="num">' + (r.score.centerEntered ? 'yes' : 'no') +
        '</td><td class="num">' + (r.score.emptyCircle ? 'yes' : 'no') +
        '</td><td class="num">' + r.score.steps +
        '</td><td class="num">' + r.score.collisions + '</td></tr>';
    });
    return html + '</table>';
  }

  function animate(walker, label) {
    stopAnim();
    anim = { walker: walker, index: 1, playing: true };
    document.getElementById('btnPlay').textContent = 'Pause';
    anim.timer = setInterval(function () {
      if (!anim || !anim.playing) return;
      anim.index += 2;
      var t = walker.trail[Math.min(anim.index, walker.trail.length - 1)];
      if (t && t.phase) {
        var ph = C.SESSION_PHASES.filter(function (p) { return p.id === t.phase; })[0];
        phaseEl.textContent = label + ' | phase: ' + t.phase + ' | tick ' + t.tick +
          (ph && ph.signatureForm
            ? ' | signature ' + ph.signatureForm + ' (simulated presentation, no transmission)'
            : '') +
          (ph && !ph.drive ? ' | drive disconnected' : '');
      }
      draw(walker, anim.index);
      if (anim.index >= walker.trail.length) stopAnim();
    }, 40);
    draw(walker, 1);
  }
  function stopAnim() {
    if (anim && anim.timer) clearInterval(anim.timer);
    if (anim) anim.timer = null;
  }

  function watcher() { return document.getElementById('watcher').value; }
  function seed() {
    var v = document.getElementById('seed').value.trim();
    return v || 'phone-seed-1';
  }
  function lockWallProbe() {
    hasRun = true;
    document.getElementById('wallProbe').disabled = true;
  }
  // Nobody-sealed watcher mode: result stays sealed, nothing animates or
  // scores on screen, until the explicit reveal action.
  function present(label, showFn, runWatcher) {
    // Watcher is captured at run time. Changing the select before reveal
    // must not relabel (or unseal) a run that was sealed under another mode.
    if (runWatcher === 'nobody_sealed') {
      pendingReveal = showFn;
      stopAnim();
      currentWalker = C.createWalker({ wallProbeOpen: wallProbeOpen });
      draw(currentWalker);
      phaseEl.textContent = label + ' complete and sealed (nobody watching). Result hidden until reveal.';
      scoresEl.textContent = 'Sealed. No scores shown in nobody-sealed mode.';
      document.getElementById('btnReveal').hidden = false;
      return;
    }
    showFn();
  }

  function runSession(kind) {
    wallProbeOpen = document.getElementById('wallProbe').checked;
    lockWallProbe();
    var runSeed = seed();
    var runWatcher = watcher();
    var run = C.runFirstSession(runSeed, kind, { watcherMode: runWatcher, wallProbeOpen: wallProbeOpen });
    present('SYNTHETIC ' + kind + ' session', function () {
      currentWalker = run.walker;
      phaseEl.textContent = 'SYNTHETIC ' + kind + ' session | seed ' + runSeed +
        ' | watcher: ' + runWatcher +
        ' | plan hash ' + run.session.planHash + ' | log chain ' + (run.hashChain.ok ? 'verified' : 'BROKEN');
      scoresEl.innerHTML = scoreTable([{ name: 'SYNTHETIC ' + kind + ' first session', score: run.score }]) +
        '<p class="legend">Primary window: free wandering + Open Heart invitation only. ' +
        'Afterglow composite (separate): ' + run.afterglowScore.composite.toFixed(3) +
        ' | landmark zones visited in window: ' + run.score.landmarkZonesVisited +
        ' | path entropy: ' + run.score.pathEntropy + '</p>';
      animate(run.walker, 'SYNTHETIC ' + kind + ' seed ' + runSeed);
    }, runWatcher);
  }

  document.getElementById('btnGuest').addEventListener('click', function () { runSession('guest'); });
  document.getElementById('btnNoise').addEventListener('click', function () { runSession('noise'); });
  document.getElementById('btnCompare').addEventListener('click', function () {
    wallProbeOpen = document.getElementById('wallProbe').checked;
    lockWallProbe();
    var runSeed = seed();
    var runWatcher = watcher();
    var cmp = C.runComparison(runSeed, 320, { wallProbeOpen: wallProbeOpen });
    present('Comparison', function () {
      var rows = Object.keys(cmp.results).map(function (k) { return cmp.results[k]; });
      scoresEl.innerHTML = scoreTable(rows) +
        '<p class="legend">Seed ' + escapeHtml(runSeed) + '. All runs synthetic. Ghosts are silent and scored ' +
        'counterfactually. Sham twin walks permuted guest input. Null is rate-matched in ' +
        'marginal verb rates only; a lucky null can overlap weaker runs.</p>';
      currentWalker = cmp.results.live_guest.walker;
      phaseEl.textContent = 'Comparison complete, seed ' + runSeed + '. Animating SYNTHETIC guest trail.';
      animate(currentWalker, 'SYNTHETIC guest comparison seed ' + runSeed);
    }, runWatcher);
  });
  document.getElementById('btnReveal').addEventListener('click', function () {
    this.hidden = true;
    if (pendingReveal) { var fn = pendingReveal; pendingReveal = null; fn(); }
  });
  document.getElementById('btnPlay').addEventListener('click', function () {
    if (!anim) return;
    anim.playing = !anim.playing;
    this.textContent = anim.playing ? 'Pause' : 'Play';
  });
  document.getElementById('btnReset').addEventListener('click', function () {
    stopAnim(); anim = null; pendingReveal = null; hasRun = false;
    document.getElementById('btnReveal').hidden = true;
    document.getElementById('wallProbe').disabled = false;
    wallProbeOpen = document.getElementById('wallProbe').checked;
    currentWalker = C.createWalker({ wallProbeOpen: wallProbeOpen });
    phaseEl.textContent = 'Reset. Walker at spawn, still. Stillness is baseline.';
    scoresEl.textContent = 'No run yet.';
    draw(currentWalker);
  });
  document.getElementById('wallProbe').addEventListener('change', function () {
    if (hasRun) {
      // Never redraw a completed run in a different world.
      this.checked = wallProbeOpen;
      phaseEl.textContent = 'Wall probe locked after a run. Reset before changing the world.';
      return;
    }
    wallProbeOpen = this.checked;
    currentWalker = C.createWalker({ wallProbeOpen: wallProbeOpen });
    draw(currentWalker);
    renderMapInfo();
  });

  function renderMapInfo() {
    var s = C.mapStats(wallProbeOpen);
    document.getElementById('mapinfo').innerHTML =
      'Measured map: ' + s.width + 'x' + s.height + ', ' + s.floorCells + ' floor cells, ' +
      s.walkableCells + ' walkable, ' + s.reachableCells + ' reachable, ' +
      s.corridorJunctions + ' corridor junctions, ' +
      s.landmarkDeadEndZones + ' measured landmark dead-end zones, ' + s.contractedLoops +
      ' contracted loops, center entrances ' +
      s.centerEntrances.map(function (e) { return e.side; }).join('/') +
      ', spawn to center ' + s.spawnToCenterSteps + ' steps, spawn to empty circle ' +
      s.spawnToEmptyCircleSteps + ' steps. ' +
      'Wall probe ' + (wallProbeOpen ? 'open' : 'closed') + '.';
  }
  renderMapInfo();
  draw(currentWalker);
})();
