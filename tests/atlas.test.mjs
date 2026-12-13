// Forward Atlas tab: the map arithmetic on the producer's own output (synthetic panel, no real data),
// plus static checks that the view's markup, styles and dashboard wiring are complete.
// Run: node --test tests/atlas.test.mjs
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { model, ticks, quad, prettySector, Q } from '../src/market_pulse/web/static/legacy/js/atlas-model.js';

const here = p => new URL(p, import.meta.url);
const read = p => readFileSync(here(p), 'utf8');
const fixture = () => JSON.parse(read('./fixtures/atlas_synthetic_payload.json'));
const STAGE = { 'positive|positive': 'lead', 'not_positive|positive': 'emer', 'positive|not_positive': 'frag', 'not_positive|not_positive': 'none' };

test('rejects a payload of another contract', () => {
  assert.throws(() => model({ contract: 'other' }), /contract/);
});

test('the stepper shows the latest ten freezes and keeps the earlier ones for drift and trails', () => {
  const M = model(fixture());
  assert.equal(M.IN - M.I0 + 1, 10);
  assert.equal(M.N, 15);
  assert.equal(M.dateOf(M.IN), M.P.source.last);
});

test('a stock is coloured by its gate states, not by the sign of its score', () => {
  const M = model(fixture());
  let signDiffers = 0, plotted = 0;
  for (const sym of M.SYMS) for (let i = 0; i < M.N; i++) {
    const c = M.cell(sym, i), p = M.stk(sym, i);
    if (!c[5]) { assert.equal(p, null); continue; }
    const want = STAGE[M.P.states[c[2]] + '|' + M.P.states[c[3]]] || null;
    assert.equal(p.q, want, `${sym} ${i}`);
    if (p.q) { plotted++; assert.notEqual(p.L, null); assert.notEqual(p.R, null); if (quad(p.L, p.R) !== p.q) signDiffers++; }
  }
  assert.ok(plotted > 0);
  assert.ok(signDiffers > 0, 'fixture shows stocks whose score sign differs from their gate stage');
});

test('sector rings and coverage agree with the stocks behind them at every freeze', () => {
  const M = model(fixture());
  for (const s of M.SECTORS) for (let i = 0; i < M.N; i++) {
    const p = M.sp(s.id, i), mix = { lead: 0, emer: 0, frag: 0, none: 0, unk: 0 }; let el = 0, lk = 0, rk = 0, pk = 0;
    for (const sym of M.SYMS) { if (M.secOf(sym, i) !== s.id || !M.elig(sym, i)) continue; const x = M.stk(sym, i), c = M.cell(sym, i);
      el++; mix[x.q || 'unk']++; lk += c[0] != null; rk += c[1] != null; pk += c[0] != null && c[1] != null; }
    assert.deepEqual(p.mix, mix, `${s.id} ${i}`);
    assert.deepEqual([p.elig, p.lk, p.rk, p.pk], [el, lk, rk, pk]);
    assert.equal(p.q, quad(p.L, p.R));
  }
});

test('totals are the sum of the sector rings', () => {
  const M = model(fixture()), t = M.totals(M.IN);
  assert.equal(Object.values(t.all).reduce((a, b) => a + b, 0), t.tot);
});

test('unknown gates are listed as not plotted with their reason; nothing is invented', () => {
  const P = fixture(), sym = Object.keys(P.cells)[3], i = P.freezes.length - 1;
  const c = P.cells[sym][i]; c[1] = null; c[3] = P.states.indexOf('unknown'); c[7] = 0;
  const M = model(P);
  assert.equal(M.stk(sym, i).q, null);
  assert.match(M.whyNot(sym, i), /^resilience unknown: /);
  assert.equal(M.crossOf(sym, i), null);
  P.cells[sym][i][5] = false;
  assert.equal(model(P).whyNot(sym, i), 'not eligible');
});

test('a sector with a missing median has no point and says which side is missing', () => {
  const P = fixture(), id = P.sectors[0].id, i = P.freezes.length - 1;
  P.sector_points[id][i] = { ...P.sector_points[id][i], L: null, q: null, lk: 0, pk: 0 };
  const M = model(P);
  assert.equal(M.sp(id, i).q, null);
  assert.equal(M.secWhy(M.sp(id, i)), 'no stock with known strength');
  assert.doesNotMatch(M.headline(i), /undefined/);
});

test('crossings only count consecutive known stages within the last five freezes', () => {
  const M = model(fixture());
  let n = 0;
  for (const sym of M.SYMS) { const c = M.crossOf(sym, M.IN); if (!c) continue; n++;
    assert.ok(c.k > M.IN - 5 && c.k <= M.IN); assert.notEqual(c.a, c.b);
    assert.equal(M.stk(sym, c.k).q, c.b); assert.equal(M.stk(sym, c.k - 1).q, c.a);
    for (let k = c.k; k <= M.IN; k++) assert.equal(M.stk(sym, k).q, c.b); }
  assert.ok(n > 0);
});

test('axis ranges are per axis and ticks are tidy', () => {
  const M = model(fixture());
  assert.notDeepEqual(M.range('sectors', null), M.range('stocks', null));
  assert.deepEqual(M.range('sectors', 'sector:s0'), M.P.ranges.stocks);
  assert.deepEqual(ticks(0.35), { step: 0.1, dec: 1, values: [-0.3, -0.2, -0.1, 0.1, 0.2, 0.3] });
  assert.deepEqual(ticks(2.5).values, [-2.5, -2, -1.5, -1, -0.5, 0.5, 1, 1.5, 2, 2.5]);
  assert.equal(ticks(0.2).dec, 2);
});

test('drift uses each axis in its own units', () => {
  const M = model(fixture()), dom = { x: 0.4, y: 4 };
  assert.equal(M.drift({ L: 1, R: 0.1, q: 'lead' }, { L: 1, R: 0.1 }, dom).txt, 'steady');
  assert.match(M.drift({ L: 1, R: 0.1, q: 'lead' }, { L: 1, R: 0.2 }, dom).txt, /edging|heading|strength|weak/);
  assert.equal(M.drift({ L: 1, R: 0.1, q: 'lead' }, { L: 0.95, R: 0.1 }, dom).txt, 'steady');  // 0.05 of 4 is small
});

test('dates, effective times and labels', () => {
  const M = model(fixture());
  assert.match(M.dl(M.IN, true), /^(Mon|Tue|Wed|Thu|Fri) \d+ [A-Z][a-z]{2}$/);
  assert.match(M.effectiveLabel(M.IN), / 09:15$/);
  assert.equal(prettySector('sector:oil-gas', 'sector:oil-gas'), 'Oil gas');
  assert.equal(prettySector('sector:x', 'Power'), 'Power');
  assert.equal(Object.keys(Q).length, 4);
});

// ---------------------------------------------------------------- static checks of the view and its wiring
const view = read('../src/market_pulse/web/static/legacy/js/atlas.js');
const css = read('../src/market_pulse/web/static/legacy/atlas.css');
const shell = view.slice(view.indexOf('const SHELL = `'), view.indexOf('</dialog>`;'));

test('every element the view looks up exists in its markup', () => {
  const ids = [...view.matchAll(/\$\('#([A-Za-z][\w-]*)/g)].map(m => m[1]);
  assert.ok(ids.length > 30);
  for (const id of new Set(ids)) assert.ok(shell.includes(`id="${id}"`), `#${id} missing from the shell`);
});

test('the stylesheet is scoped, loads nothing from outside and follows the dashboard theme', () => {
  const rules = css.replace(/\/\*[\s\S]*?\*\//g, '').split('}').map(r => r.split('{')[0].trim()).filter(r => r && !r.startsWith('@') && !/^(from|to|\d+%)$/.test(r));
  for (const r of rules) for (const sel of r.split(',')) assert.match(sel.trim(), /^(\.atlas|dialog\.atlas-dlg|html\.mp-(dark|light) (\.atlas|dialog\.atlas-dlg))/, sel);
  assert.doesNotMatch(css, /@import|url\(\s*['"]?https?:/);
  assert.match(css, /html\.mp-dark \.atlas[^{]*\{color-scheme:dark\}/);
});

test('classes used by the view are styled by the approved stylesheet', () => {
  const used = new Set();
  for (const m of view.matchAll(/class="([^"$]+)"/g)) for (const c of m[1].split(/\s+/)) if (/^[a-z][\w-]*$/.test(c)) used.add(c);
  const missing = [...used].filter(c => !new RegExp(`\\.${c}(?![\\w-])`).test(css));
  assert.deepEqual(missing.filter(c => !['atlas-dlg', 'r', 'n', 'c0', 'k', 'a', 'mode', 'latest', 'cur', 'on', 'hl', 'sel', 'dim', 'diag', 'stp'].includes(c)), []);
});

test('the dashboard wires the tab behind its rollback switch', () => {
  const core = read('../src/market_pulse/web/static/legacy/js/core.js');
  const app = read('../src/market_pulse/web/static/legacy/js/app.js');
  const index = read('../src/market_pulse/web/static/legacy/index.html');
  assert.match(core, /export const ATLAS_ENABLED = (true|false);/);
  assert.match(core, /\.\.\.\(ATLAS_ENABLED \? \['atlas'\] : \[\]\)/);
  assert.match(core, /t === 'atlas' && !ATLAS_ENABLED \? 'rotation'/);
  assert.match(app, /atlas: renderAtlas/);
  assert.match(index, /href="\/static\/js\/atlas\.js"/);
  assert.match(index, /href="\/static\/atlas\.css"/);
  assert.doesNotMatch(view, /fonts\.googleapis|fictional|Math\.random/i);
});

test('a refused map (503) is dropped, never kept on screen as current', () => {
  assert.match(view, /e\.status === 503\) \{ M = null; KEY = null; LAYER = null; ERR = notCurrent\(e\.data\?\.atlas\); \}/);
  for (const s of ['disabled', 'pending', 'stale', 'failed']) assert.match(view, new RegExp(`case '${s}'`));
  assert.match(view, /It is not shown because it is not current\./);
  assert.match(view, /loaded earlier · could not refresh · may not be current/);
});
