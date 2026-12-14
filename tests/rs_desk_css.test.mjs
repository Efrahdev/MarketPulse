// Relative Strength day/night (15 Dec 2026): static checks on rotation-desk.css. The live finding was that the
// Leadership migration card and parts of the tab stayed light under the dark app theme, because rotation.css pins
// light colours inside .view-rotation.pz. These pin the fix: every colour hangs off the one app theme class on <html>,
// the card's hard-coded light backgrounds are each replaced under the theme, and nothing reads the OS colour scheme.
// Run: node --test tests/rs_desk_css.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const ST = new URL('../src/market_pulse/web/static/legacy/', import.meta.url);
const read = (p) => readFileSync(new URL(p, ST), 'utf8');
const css = read('rotation-desk.css'), shipped = read('rotation.css'), html = read('index.html');
const tokens = (theme) => {
  const m = css.match(new RegExp(`html\\.${theme} \\.rsx-host \\{([^}]*)\\}`));
  assert.ok(m, theme);
  return [...m[1].matchAll(/(--x-[\w-]+):/g)].map((x) => x[1]).sort();
};

test('both app themes define the same colour tokens, and the app preference alone decides', () => {
  assert.deepEqual(tokens('mp-dark'), tokens('mp-light'));
  assert.ok(tokens('mp-dark').length >= 20);
  assert.doesNotMatch(css, /prefers-color-scheme/, 'the operating system theme is never read');
  assert.match(css, /html\.mp-dark \.view-rotation\.pz\.rsx-host \{ color-scheme: dark; \}/);
  assert.match(css, /html\.mp-light \.view-rotation\.pz\.rsx-host \{ color-scheme: light; \}/);
});
test('every hard-coded light background of the Leadership card has a themed replacement, and its variables are mapped', () => {
  const rail = '.view-rotation.pz.rsx-rail-themed';
  for (const sel of ['.orb-workspace > .orb-rail', '.orb-rail button.orb-sector:hover', '.orb-rail button.orb-sector[aria-pressed=true]', '.orb-rail .orb-drivers',
    '.orb-rail .orb-readout', '.orb-rail .orb-mini', '.orb-rail .orb-filters button[aria-pressed=true]', '.orb-rail .orb-rail-list', '.orb-rail button:not(:disabled):hover'])
    assert.ok(css.includes(`${rail} ${sel}`), sel);
  // the shipped light values these replace are still where they were: rotation.css is not edited
  for (const lit of ['background:#fbfcfa', 'background:#edf4ef', 'background:#f0f6f3', 'background:#f1f5f2', 'background:#f4f7f5', 'scrollbar-color:#becdc5 transparent', 'border-color:#95b4a8'])
    assert.ok(shipped.includes(lit), lit);
  const map = css.slice(css.indexOf(`${rail} .orb-workspace > .orb-rail {`)).split('}')[0];
  for (const v of ['--pz-bg', '--pz-panel', '--pz-line', '--pz-text', '--pz-muted', '--pz-btn', '--pz-btn-on', '--pz-track', '--pz-grid', '--pz-lead', '--pz-callout', '--pz-metric',
    '--ink', '--ink2', '--ink3', '--surface', '--raised', '--sunk', '--line', '--line2', '--mid'])
    assert.match(map, new RegExp(`${v}: var\\(--x-`), v);
});
test('no colour in the workspace rules is written as a literal outside the two theme token blocks', () => {
  const body = css.replace(/html\.mp-(dark|light) \.rsx-host \{[^}]*\}/g, '').replace(/html\.mp-dark \.view-rotation\.pz\.rsx-rail-themed \.orb-workspace > \.orb-rail \{[^}]*\}/, '');
  assert.deepEqual(body.match(/#[0-9a-fA-F]{3,8}\b|rgba?\(/g), null);
});
test('the page loads the new stylesheet and modules, and not the Field ones', () => {
  assert.match(html, /href="\/static\/rotation-desk\.css"/);
  for (const m of ['rs-desk.js', 'rs-plot.js', 'rs-rank.js', 'rs-field-parts.js']) assert.match(html, new RegExp(`/static/js/${m.replace('.', '\\.')}`), m);
  assert.doesNotMatch(html, /rotation-field\.css|\/rs-field\.js/);
});
test('phones stack context, rankings, chart, pinned comparison; Leadership migration goes below at the shipped breakpoint', () => {
  const phone = css.slice(css.indexOf('@media (max-width: 760px)'));
  assert.match(phone, /grid-template-areas: "glance" "ledger" "chart" "cmp"/);
  const narrow = css.slice(css.indexOf('@media (max-width: 1050px)'), css.indexOf('@media (max-width: 760px)'));
  assert.match(narrow, /\.orb-workspace > \.orb-rail \{ grid-column: 1; grid-row: 2;/);
  assert.match(css, /prefers-reduced-motion: reduce/);
});
