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

// Owner brief 15/16: an open (i) note stays wholly inside the viewport, wherever its button sits and however long it is.
import { infoPlacement, INFO_EDGE } from '../src/market_pulse/web/static/legacy/js/util.js';
test('an (i) note is placed inside the viewport at desktop and phone sizes, for any button position and length', () => {
  const views = [[1440, 900], [1920, 1080], [390, 844], [320, 568]];
  for (const [vw, vh] of views) {
    for (const bx of [0, 12, vw / 2, vw - 30, vw - 17]) {
      for (const by of [-200, -8, 0, 40, vh / 2, vh - 60, vh - 17, vh + 150]) {   // off the top, at the edges, past the bottom (scrolled)
        for (const h of [60, 240, 700, 1600]) {
          for (const cap of [Infinity, Math.min(vh * .7, 520)]) {
            const btn = { left: bx, right: bx + 17, top: by, bottom: by + 17 };
            const p = infoPlacement(btn, vw, vh, h, cap), shown = Math.min(h, p.maxHeight);
            const at = `${vw}x${vh} button ${bx},${by} h ${h} cap ${cap}`;
            assert.ok(p.left >= INFO_EDGE && p.left + p.width <= vw - INFO_EDGE + 0.5, `horizontal ${at}`);
            assert.ok(p.top >= INFO_EDGE && p.top + shown <= vh - INFO_EDGE + 0.5, `vertical ${at} -> ${JSON.stringify(p)}`);
            assert.ok(p.maxHeight <= Math.min(cap, vh - 2 * INFO_EDGE), `bounded height ${at}`);
          }
        }
      }
    }
  }
});

test('a short note opens just below its button, and above it when there is no room below', () => {
  const below = infoPlacement({ left: 1300, right: 1317, top: 100, bottom: 117 }, 1440, 900, 200);
  assert.equal(below.top, 123);
  assert.equal(below.left, 1317 - 360);
  const above = infoPlacement({ left: 200, right: 217, top: 800, bottom: 817 }, 390, 844, 200);
  assert.equal(above.top, 800 - 6 - 200);
  assert.equal(above.left, 8);
  assert.equal(above.width, 360);
  assert.equal(infoPlacement({ left: 0, right: 17, top: 40, bottom: 57 }, 320, 568, 100).width, 320 - 16);
});

test('a note too tall for either side scrolls inside the roomier side instead of leaving the screen', () => {
  const p = infoPlacement({ left: 300, right: 317, top: 300, bottom: 317 }, 390, 844, 1600);
  assert.equal(p.top, 323);
  assert.equal(p.maxHeight, 844 - 8 - 323);
  const util = read('util.js');
  assert.match(util, /st\.setProperty\('position-area', 'none'\); st\.setProperty\('position-try-fallbacks', 'none'\);/);   // the stylesheet's anchor rule cannot move it
  assert.match(util, /st\.overflowY = 'auto'/);
  assert.match(util, /window\[how\]\('scroll', follow, \{ capture: true, passive: true \}\); window\[how\]\('resize', follow\);/);
});
