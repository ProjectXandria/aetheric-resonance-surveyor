#!/usr/bin/env node
// Builds single self-contained index.html (no external network dependencies)
// and copies the deliverable to ~/workspace/your_files/empty-chair-labyrinth.html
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
if (/https?:\/\//.test(html)) throw new Error('external network reference found in built HTML');
const out = path.join(root, 'index.html');
fs.writeFileSync(out, html);
const deliverable = path.join(process.env.HOME, 'workspace/your_files/empty-chair-labyrinth.html');
fs.mkdirSync(path.dirname(deliverable), { recursive: true });
fs.writeFileSync(deliverable, html);
console.log('built', out, html.length, 'bytes');
console.log('deliverable', deliverable, html.length, 'bytes');
