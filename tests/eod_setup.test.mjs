// End of day folded into Setup (13 Dec 2026, owner): one set of run controls, old links land on Daily run, nothing runs on arrival.
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.location = { hash: '' };
const dir = new URL('../src/market_pulse/web/static/legacy/js/', import.meta.url);
const js = (f) => readFileSync(new URL(f, dir), 'utf8');
const { parseHash } = await import(new URL('links.js', dir));
const { tabOf, TABS, NAV_TABS, OWN_DATA_TABS } = await import(new URL('core.js', dir));

test('End of day is no longer a tab, and a saved or linked eod lands on Setup', () => {
  assert.equal(tabOf('eod'), 'setup');
  for (const list of [TABS, NAV_TABS, OWN_DATA_TABS]) assert.ok(!list.includes('eod'));
  assert.ok(TABS.includes('setup'));
});

test('an eod link names the Daily run section and carries no day, scan or selection to apply', () => {
  for (const hash of ['#eod', 'eod', '#eod?day=live|2026-12-11&at=14:15&sym=ABB']) {
    const r = parseHash(hash);
    assert.equal(r.tab, 'setup'); assert.equal(r.focus, 'su-run'); assert.equal(r.q.size, 0);
  }
  assert.equal(parseHash('#setup').focus, null);
  assert.equal(parseHash('#stocks?sym=ABB').tab, 'stock');
  assert.equal(parseHash('#data').tab, 'setup');
});

test('app.js mounts no End of day view and routes eod to Setup without a new history entry', () => {
  const app = js('app.js');
  assert.doesNotMatch(app, /renderEod/);
  assert.doesNotMatch(app, /\beod:\s*render/);
  const land = app.slice(app.indexOf('function landOnSetup'), app.indexOf('(async function main'));
  assert.match(land, /focusSetupGroup\(group\)/);
  assert.doesNotMatch(land, /pushState|loadDay|api\(|pipeline/);
  // hashchange: the eod route is handled before any day is loaded (also while already on Setup)
  const hc = app.slice(app.indexOf("addEventListener('hashchange'"));
  assert.ok(hc.indexOf('route.focus') > 0 && hc.indexOf('route.focus') < hc.indexOf('loadDay'));
  // boot: '/eod?…' keeps its query, and the route's section is named before the first draw
  assert.match(app, /location\.pathname === '\/eod' \? location\.search : ''/);
  assert.match(app, /if \(route\.focus\) focusSetupGroup\(route\.focus\);/);
});

test('Setup keeps one set of run controls, disabled while a run is going, and one status observer', () => {
  const su = js('setup.js');
  for (const label of ['Fetch EOD data and run strategy', 'Run strategy only', 'Fetch and carry on if a file is missing'])
    assert.equal(su.split(`'${label}'`).length - 1, 1, label);
  assert.equal((su.match(/disabled: p\.running,[^\n]*?onclick: run\(/g) || []).length, 3);
  assert.equal((su.match(/\/api\/pipeline\/run/g) || []).length, 1);
  assert.equal((su.match(/\/api\/pipeline\/status/g) || []).length, 1);
  assert.match(su, /run\('full', false\)/); assert.match(su, /run\('strategy', false\)/); assert.match(su, /run\('full', true\)/);
  assert.match(su, /Last run finished OK/); assert.match(su, /Last run stopped/);
});

test('the close shown is the saved snapshot date from /api/setup, never the picked day, and /api/eod is not fetched', () => {
  const su = js('setup.js');
  assert.match(su, /d\.snapshot_as_of \? 'NSE close · ' \+ d\.snapshot_as_of : 'No saved close'/);
  assert.doesNotMatch(su, /\/api\/eod/);
  const close = su.slice(su.indexOf("class: 'su-close'") - 20, su.indexOf("class: 'su-close'") + 140);
  assert.doesNotMatch(close, /state\.|dayKey|RD\(\)/);
});

test('arriving at Daily run only scrolls', () => {
  const su = js('setup.js');
  const f = su.slice(su.indexOf('export function focusSetupGroup'), su.indexOf('export function renderSetup'));
  assert.doesNotMatch(f, /api\(|run\(|poll\(/);
  const block = su.slice(su.indexOf('if (pendingFocus)'), su.indexOf('if (!d) {', su.indexOf('if (pendingFocus)')));
  assert.match(block, /scrollIntoView/);
  assert.doesNotMatch(block, /api\(|run\(|poll\(|refresh\(/);
});

test('shortterm.js renderEod stays on disk, mounted by nobody; the server still serves /eod', () => {
  assert.match(js('shortterm.js'), /export function renderEod/);
  for (const f of readdirSync(dir).filter((f) => f.endsWith('.js') && f !== 'shortterm.js')) assert.doesNotMatch(js(f), /renderEod/, f);
  const server = readFileSync(new URL('../src/market_pulse/web/server.py', import.meta.url), 'utf8');
  assert.match(server, /DASHBOARD_PAGES = \([^)]*"\/eod"/);
  assert.match(server, /"\/api\/eod"/);
});
