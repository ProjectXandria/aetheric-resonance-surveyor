#!/usr/bin/env node
// Builds single self-contained index.html with no external references and
// no network calls. The ~/workspace/your_files deliverable copy is opt-in
// (--deliverable flag or EMPTY_CHAIR_DELIVERABLE=1) so running this inside
// the ARS repo never writes outside the repo by surprise.
const fs = require('fs');
const path = require('path');
const root = path.join(__dirname, '..');
const template = fs.readFileSync(path.join(root, 'src/template.html'), 'utf8');
const style = fs.readFileSync(path.join(root, 'src/style.css'), 'utf8');
const core = fs.readFileSync(path.join(root, 'src/core.js'), 'utf8');
const ui = fs.readFileSync(path.join(root, 'src/ui.js'), 'utf8');
const html = template
  .replace('/*__STYLE__*/', () => style)
  .replace('/*__CORE__*/', () => core)
  .replace('/*__UI__*/', () => ui);
if (/\/\*__(STYLE|CORE|UI)__\*\//.test(html)) throw new Error('unreplaced template placeholder in built HTML');
const externalPatterns = [
  [/https?:\/\//i, 'http(s) URL'],
  [/(?:src|href)\s*=\s*["']\/\//i, 'protocol-relative src/href'],
  [/url\(\s*["']?(?:https?:)?\/\//i, 'external CSS url()'],
  [/@import\b/i, 'CSS @import'],
  [/\bfetch\s*\(/, 'fetch() call'],
  [/\bXMLHttpRequest\b/, 'XMLHttpRequest'],
  [/\bWebSocket\b/, 'WebSocket'],
  [/\bEventSource\b/, 'EventSource'],
  [/navigator\.sendBeacon\b/, 'sendBeacon'],
  [/\bimportScripts\s*\(/, 'importScripts'],
  [/<script[^>]+src\s*=/i, 'external script tag'],
  [/<link\b/i, 'link tag'],
  [/<img\b/i, 'img tag'],
  [/<form[^>]+action\s*=\s*["']?(?:https?:)?\/\//i, 'external form action'],
  [/<form[^>]+action\s*=\s*["']?\s*javascript:/i, 'javascript: form action'],
  [/<meta[^>]+http-equiv\s*=\s*["']?\s*refresh/i, 'meta refresh'],
  [/\bimport\s*\(/, 'dynamic import()'],
  [/\bnew\s+(?:Shared)?Worker\s*\(/, 'Worker construction'],
  [/<a[^>]+href\s*=\s*["'](?:https?:)?\/\//i, 'external anchor href'],
  [/<a[^>]+href\s*=\s*["']?\s*javascript:/i, 'javascript: anchor href']
];
for (const [pattern, label] of externalPatterns) {
  if (pattern.test(html)) throw new Error('external reference found in built HTML: ' + label);
}
const out = path.join(root, 'index.html');
fs.writeFileSync(out, html);
console.log('built', out, html.length, 'bytes');
const wantDeliverable = process.argv.includes('--deliverable') ||
  process.env.EMPTY_CHAIR_DELIVERABLE === '1';
if (wantDeliverable) {
  const deliverable = path.join(process.env.HOME, 'workspace/your_files/empty-chair-labyrinth.html');
  fs.mkdirSync(path.dirname(deliverable), { recursive: true });
  fs.writeFileSync(deliverable, html);
  console.log('deliverable', deliverable, html.length, 'bytes');
} else {
  console.log('deliverable copy skipped (opt in with --deliverable)');
}
