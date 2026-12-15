// Owner brief 05-07 (release blockers, 15 Dec 2026): explanatory commentary on the live tabs sits behind (i) notes,
// while labels, metrics and data or error notices stay in view.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const read = (f) => fs.readFileSync(new URL('../src/market_pulse/web/static/legacy/js/' + f, import.meta.url), 'utf8');

test('Setup: section explanations move into notes beside the headings; the status key stays', () => {
  const s = read('setup.js');
  assert.ok(s.includes("pulseInfo(id + '-info', title, sub, ...more)"));
  assert.ok(!s.includes("h('p', { text: sub })"));
  assert.ok(s.includes("text: '✓ received · ✗ missing · H holiday · by hand' }"));
  assert.ok(s.includes("'Today shows missing until NSE publishes, usually after 19:30.'"));
});
test('OI cards: the legend keys stay; the reading and click hints are a note', () => {
  const s = read('oi.js');
  assert.ok(!s.includes("class: 'oc-lnote'"));
  assert.ok(s.includes("pulseInfo('oi-legend-info', 'Reading these cards'"));
  assert.ok(s.includes("'Above addition average'"));
});
test('Relative Strength: provenance stays in view; definitions and how-to are notes; the caveat stays', () => {
  const s = read('rs-desk.js');
  assert.ok(s.includes("text: `All values from daily snapshot ${C.snapshot} of ${dayLong(C.session)}, against the equal-weight market.` }"));
  assert.ok(s.includes("pulseInfo('rsv-cmp-info', 'Reading the differences'"));
  assert.ok(s.includes("pulseInfo('rsv-focus-info', 'Selecting and pinning'"));
  assert.ok(s.includes("text: 'Positions are descriptive, not signals.'"));
});
test('Stock detail: the Rotation Impulse reading stays; its calibration explanation is a note', () => {
  const s = read('stockintel.js');
  assert.ok(s.includes("pulseInfo('si-impulse-info', 'Rotation Impulse'"));
  assert.ok(s.includes("h('b', { text: `Rotation Impulse ${nf(imp.score)}` })"));
  assert.ok(s.includes('data coverage is input completeness, not a probability'));   // a caveat, kept
});
