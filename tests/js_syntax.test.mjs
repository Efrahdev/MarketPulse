// Gate: every JavaScript file the app serves must parse, in the mode the browser loads it in.
// `node --check file.js` can pass an ES module with a duplicate binding, so each file is checked through stdin with
// an explicit input type (module for the dashboard's ES modules and any file with import/export; script otherwise).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, dirname, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'market_pulse', 'web', 'static');
const files = [];
(function walk(d) { for (const n of readdirSync(d)) { const p = join(d, n); if (statSync(p).isDirectory()) walk(p); else if (/\.m?js$/.test(n)) files.push(p); } })(STATIC);

const isModule = (p, src) => p.endsWith('.mjs') || relative(STATIC, p).split(sep).slice(0, 2).join('/') === 'legacy/js'
  || /^\s*(import|export)\b/m.test(src);

test('the static tree has JavaScript to check', () => assert.ok(files.length > 30, `${files.length} files`));

for (const p of files) {
  test(`parses: ${relative(STATIC, p)}`, () => {
    const src = readFileSync(p, 'utf8');
    const type = isModule(p, src) ? 'module' : 'commonjs';
    const r = spawnSync(process.execPath, [`--input-type=${type}`, '--check'], { input: src, encoding: 'utf8' });
    assert.equal(r.status, 0, `${relative(STATIC, p)} (${type}):\n${r.stderr}`);
  });
}
