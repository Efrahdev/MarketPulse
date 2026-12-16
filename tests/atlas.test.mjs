// Forward Atlas tab: the map arithmetic on the producer's own output (synthetic panel, no real data),
// plus static checks that the view's markup, styles and dashboard wiring are complete.
// Run: node --test tests/atlas.test.mjs
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { model, ticks, quad, prettySector, Q, runs, trailSegments, placeLabels, shortName, useSectorCodes, freezeDayKey, frozenCardHref } from '../src/market_pulse/web/static/legacy/js/atlas-model.js';
import { createFollower, statusKey, MAX_TRIES, validStatus, UNAVAILABLE } from '../src/market_pulse/web/static/legacy/js/atlas-poll.js';

const here = p => new URL(p, import.meta.url);
const read = p => readFileSync(here(p), 'utf8');
const fixture = () => JSON.parse(read('./fixtures/atlas_synthetic_payload.json'));
// The app hands the approved sector codes in once its config loads (core.js loadMeta); the tests do the same.
const CODES = JSON.parse(read('../src/market_pulse/web/legacy_reference/config.json')).sector_codes;
useSectorCodes(CODES);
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
  // the map note's own parts are made by mapNotes() inside the (i) note, not by the shell
  const madeByNote = new Set(['atlas-map-availability', 'atlas-map-provenance', 'atlas-map-info']);
  for (const id of madeByNote) assert.ok(view.includes(`'${id}'`), `#${id} made somewhere`);
  for (const id of new Set(ids)) if (!madeByNote.has(id)) assert.ok(shell.includes(`id="${id}"`), `#${id} missing from the shell`);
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
  assert.deepEqual(missing.filter(c => !['atlas-dlg', 'r', 'n', 'c0', 'c1', 'c2', 'c3', 'c4', 'k', 'a', 'mode', 'latest', 'cur', 'on', 'ax-key', 'sel', 'dim', 'diag', 'stp'].includes(c)), []);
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
  for (const s of ['disabled', 'pending', 'stale', 'failed']) assert.match(view, new RegExp(`case '${s}'`));
  assert.match(view, /It is not shown because it is not current\./);
  assert.match(view, /loaded earlier · could not refresh · may not be current/);
});

test('trails break at an unknown freeze: known-known-unknown-known-known', () => {
  const tr = [[0, 0, 0], [10, 10, 1], [30, 30, 3], [40, 40, 4]];       // freeze 2 unknown, so no point
  assert.deepEqual(runs(tr).map(r => r.map(p => p[2])), [[0, 1], [3, 4]]);
  const segs = trailSegments(tr);
  assert.equal(segs.length, 2);
  assert.deepEqual(segs.map(s => [s[0][2], s[3][2]]), [[0, 1], [3, 4]]);   // nothing drawn from freeze 1 to 3
  for (const [p1, c1, c2, p2] of segs) for (const c of [c1, c2]) {        // controls stay inside their own run
    assert.ok(c[0] >= Math.min(p1[0], p2[0]) && c[0] <= Math.max(p1[0], p2[0]), JSON.stringify(c));
  }
  assert.equal(trailSegments([[0, 0, 0], [5, 5, 2]]).length, 0);
  assert.equal(trailSegments([[0, 0, 0], [5, 5, 1], [9, 9, 2]]).length, 2);
  assert.match(view, /for \(const \[p1, c1, c2, p2\] of trailSegments\(tr\)\)/);
});

test('no comparable history is not reported as no change', () => {
  const P = fixture(), unknown = P.states.findIndex(x => x !== 'positive' && x !== 'not_positive');
  for (const pts of Object.values(P.sector_points)) for (const p of pts) { p.L = null; p.R = null; p.q = null; }
  for (const seq of Object.values(P.cells)) for (const c of seq) { c[0] = null; c[1] = null; c[2] = unknown; c[3] = unknown; }
  const M = model(P);
  assert.equal(M.comparable(M.SECTORS.map(s => k => M.sp(s.id, k)?.q), M.IN), 0);
  assert.equal(M.comparable(M.SYMS.map(sym => k => M.stk(sym, k)?.q), M.IN), 0);
  assert.match(M.headline(M.IN), /^Not enough comparable history/);
  assert.doesNotMatch(M.headline(M.IN), /No sector changed/);
  const real = model(fixture());
  assert.doesNotMatch(real.headline(real.IN), /^Not enough comparable history/);
  assert.match(view, /Not enough comparable history\$\{where\}: no stock has a known stage/);
});

function harness() {
  const log = [];
  let maps = 0, visible = true, served = null, netFail = false;
  const P = key => ({ model: { version: 'v' }, source: { fingerprint: key }, published_at: 't' });
  const follow = createFollower({
    getMap: async () => { maps++;
                          if (netFail) throw new Error('network');
                          if (!served || served.state !== 'ready') throw Object.assign(new Error('503'), { status: 503, data: { atlas: served || { state: 'waiting' } } });
                          return P(served.source_fingerprint); },
    show: r => log.push(r.kind === 'map' ? 'map:' + r.map.source.fingerprint : r.kind === 'notReady' ? 'not:' + r.status.state : 'error' + (r.final ? ':final' : '')),
    active: () => visible,
  });
  return { follow, log, get maps() { return maps; }, serve(s) { served = s; }, hide() { visible = false; }, show() { visible = true; },
           fail(on) { netFail = on; } };
}
const ready = fp => ({ state: 'ready', model_version: 'v', source_fingerprint: fp, published_at: 't' });

test('an open tab follows waiting, pending, ready and a replacement on the existing tick, without navigating', async () => {
  const h = harness();
  const tick = async s => { h.serve(s); await h.follow.status(s); };
  for (const s of [{ state: 'waiting' }, { state: 'pending' }, ready('a'), ready('a'), { state: 'pending' }, ready('b'), ready('b')]) await tick(s);
  assert.deepEqual(h.log, ['not:waiting', 'not:pending', 'map:a', 'not:pending', 'map:b']);
  assert.equal(h.maps, 2);                                     // the map is fetched once per published map, at once
  assert.equal(statusKey({ state: 'stale', model_version: 'v' }), null);
});

test('the follower has no timer or status request of its own', () => {
  const src = read('../src/market_pulse/web/static/legacy/js/atlas-poll.js');
  assert.doesNotMatch(src, /setTimeout|setInterval|fetch\(|EventSource|WebSocket/);
  assert.doesNotMatch(view, /atlas\/status|setTimeout\(\s*\(?\)?\s*=>\s*FOLLOW|setInterval\([^)]*FOLLOW/);
  const app = read('../src/market_pulse/web/static/legacy/js/app.js');
  // readiness is read from the existing /api/version tick, before its unchanged-version return
  assert.match(app, /const r = await api\('\/api\/version'\);\n\s*atlasReadiness\(r\.atlas\);[^\n]*\n\s*if \(!force && r\.version === renderedVersion\)/);
});

test('a failed map fetch is retried on later ticks only, and at most MAX_TRIES times per published map', async () => {
  const h = harness();
  h.serve(ready('a')); h.fail(true);
  for (let i = 0; i < MAX_TRIES + 3; i++) await h.follow.status(ready('a'));
  assert.equal(h.maps, MAX_TRIES);
  assert.equal(h.log.at(-1), 'error:final');
  h.fail(false);
  h.serve(ready('b')); await h.follow.status(ready('b'));      // a new published map gets fresh tries
  assert.equal(h.log.at(-1), 'map:b');
});

test('a hidden tab ignores ticks; showing it again acts on the last status', async () => {
  const h = harness();
  h.hide();
  h.serve(ready('a')); await h.follow.status(ready('a'));
  assert.equal(h.maps, 0);
  h.show(); await h.follow.enter();
  assert.deepEqual(h.log, ['map:a']);
  await h.follow.enter();
  assert.equal(h.maps, 1);                                     // nothing new: no request
});

test('entering before any tick fetches the map once; a refusal carries its status', async () => {
  const h = harness();
  h.serve({ state: 'disabled' });
  await h.follow.enter();
  assert.deepEqual(h.log, ['not:disabled']);
  assert.equal(h.maps, 1);
  await h.follow.status({ state: 'disabled' });
  assert.equal(h.maps, 1);                                     // the same refusal is neither refetched nor redrawn
  assert.deepEqual(h.log, ['not:disabled']);
});

test('a map refused between status and fetch is dropped, not shown', async () => {
  const h = harness();
  h.serve({ state: 'disabled' });
  await h.follow.status(ready('a'));
  assert.deepEqual(h.log, ['not:disabled']);
  assert.equal(h.follow.loaded, null);
});

// Deferred map requests: each getMap() call waits until the test resolves or rejects it.
function deferredHarness() {
  const log = [], calls = [];
  let visible = true;
  const P = key => ({ model: { version: 'v' }, source: { fingerprint: key }, published_at: 't' });
  const follow = createFollower({
    getMap: () => new Promise((resolve, reject) => calls.push({
      ok: fp => resolve(P(fp)),
      refuse: st => reject(Object.assign(new Error('503'), { status: 503, data: { atlas: st } })),
    })),
    show: r => log.push(r.kind === 'map' ? 'map:' + r.map.source.fingerprint : r.kind === 'notReady' ? 'not:' + r.status.state : 'error' + (r.final ? ':final' : '')),
    active: () => visible,
  });
  const settle = () => new Promise(r => setImmediate(r));
  return { follow, log, calls, settle };
}

test('a map that a newer status superseded while in flight is discarded, and the newer map is fetched by the same flight', async () => {
  const h = deferredHarness();
  const first = h.follow.status(ready('a'));
  await h.settle();
  assert.equal(h.calls.length, 1);                             // request A in flight
  const second = h.follow.status(ready('b'));                  // status B arrives while A is busy
  assert.equal(second, first);                                 // one flight, no second request yet
  assert.equal(h.calls.length, 1);
  h.calls[0].ok('a');                                          // body A arrives after status B
  await h.settle();
  assert.deepEqual(h.log, []);                                 // A is never painted
  assert.equal(h.calls.length, 2);                             // B is fetched without waiting for the next tick
  h.calls[1].ok('b');
  await first;
  assert.deepEqual(h.log, ['map:b']);
  assert.equal(h.follow.loaded, 'v|b|t');
  assert.equal(h.follow.discarded, 1);
});

for (const state of ['disabled', 'pending']) {
  test(`a map completing after a ${state} status is discarded and the ${state} reason shown`, async () => {
    const h = deferredHarness();
    const run = h.follow.status(ready('a'));
    await h.settle();
    h.follow.status({ state });
    h.calls[0].ok('a');
    await run;
    assert.deepEqual(h.log, ['not:' + state]);
    assert.equal(h.follow.loaded, null);
    assert.equal(h.calls.length, 1);                           // nothing to fetch while not ready
  });
}

test('a refusal overtaken by a newer ready status does not hide the newer map', async () => {
  const h = deferredHarness();
  const run = h.follow.status(ready('a'));
  await h.settle();
  h.follow.status(ready('b'));
  h.calls[0].refuse({ state: 'pending' });                     // the old answer: refused before B was published
  await h.settle();
  assert.equal(h.calls.length, 2);
  h.calls[1].ok('b');
  await run;
  assert.deepEqual(h.log, ['map:b']);
});

test('a body newer than the latest status is not shown until a status names it', async () => {
  const h = deferredHarness();
  const run = h.follow.status(ready('a'));
  await h.settle();
  h.calls[0].ok('b');                                          // published between the status and the request
  await run;
  assert.deepEqual(h.log, []);
  const next = h.follow.status(ready('b'));
  await h.settle();
  h.calls[1].ok('b');
  await next;
  assert.deepEqual(h.log, ['map:b']);
});

test('statuses arriving during a flight never start a second request; retries stay bounded per map', async () => {
  const h = deferredHarness();
  const run = h.follow.status(ready('a'));
  await h.settle();
  for (let i = 0; i < 5; i++) h.follow.status(ready('a'));
  assert.equal(h.calls.length, 1);
  h.calls[0].refuse({ state: 'ready', model_version: 'v', source_fingerprint: 'a', published_at: 't' });
  await h.settle();
  // a refusal under a newer (identical) status is discarded; the same flight retries, within MAX_TRIES
  for (let i = 1; i < h.calls.length; i++) h.calls[i].ok('a');
  await h.settle();
  for (let i = 1; i < h.calls.length; i++) h.calls[i].ok('a');
  await run;
  assert.ok(h.calls.length <= MAX_TRIES);
  assert.deepEqual(h.log, ['map:a']);
});

// ---- fe66a5e8 QA (Maayaan): a map that is ALREADY shown must not stay on screen as current
async function loadedA() {
  const h = deferredHarness();
  const run = h.follow.status(ready('a'));
  await h.settle();
  h.calls[0].ok('a');
  await run;
  assert.deepEqual(h.log, ['map:a']);
  assert.equal(h.follow.loaded, 'v|a|t');
  return h;
}

for (const state of ['disabled', 'pending']) {
  test(`shown map A is withdrawn at once when ready B is pending and ${state} follows, even while B's request hangs`, async () => {
    const h = await loadedA();
    const run = h.follow.status(ready('b'));
    assert.deepEqual(h.log, ['map:a', 'not:ready']);           // withdrawn before any request settles
    assert.equal(h.follow.loaded, null);
    await h.settle();
    assert.equal(h.calls.length, 2);                           // one request for B, unresolved
    h.follow.status({ state });
    assert.deepEqual(h.log, ['map:a', 'not:ready', 'not:' + state]);   // shown at once, not after B settles
    assert.equal(h.calls.length, 2);                           // still one request
    h.calls[1].ok('b');                                        // B lands after the state changed: discarded
    await run;
    assert.deepEqual(h.log, ['map:a', 'not:ready', 'not:' + state]);
    assert.equal(h.follow.loaded, null);
  });
}

test('wrong bodies for a newer ready key never leave the old map current; tries stay bounded and end in a final error', async () => {
  const h = await loadedA();
  for (let i = 0; i < 4; i++) {
    const run = h.follow.status(ready('b'));
    await h.settle();
    const pending = h.calls.length - 1;
    if (pending >= 1 && !h.calls[pending].done) { h.calls[pending].done = true; h.calls[pending].ok('a'); }
    await run;
  }
  assert.equal(h.calls.length, 1 + MAX_TRIES);                 // bounded: no fourth request for B
  assert.equal(h.follow.discarded, MAX_TRIES);
  assert.equal(h.follow.loaded, null);
  assert.deepEqual(h.log, ['map:a', 'not:ready', 'error:final']);
});

test('an unchanged ready key does not withdraw or redraw the shown map', async () => {
  const h = await loadedA();
  for (let i = 0; i < 3; i++) await h.follow.status(ready('a'));
  assert.deepEqual(h.log, ['map:a']);
  assert.equal(h.calls.length, 1);
});

test('a hidden tab still withdraws a shown map that a newer status supersedes', async () => {
  const log = [], calls = [];
  let visible = true;
  const P = key => ({ model: { version: 'v' }, source: { fingerprint: key }, published_at: 't' });
  const follow = createFollower({
    getMap: () => new Promise(resolve => calls.push(fp => resolve(P(fp)))),
    show: r => log.push(r.kind === 'map' ? 'map:' + r.map.source.fingerprint : r.kind === 'notReady' ? 'not:' + r.status.state : 'error'),
    active: () => visible,
  });
  const run = follow.status(ready('a'));
  await new Promise(r => setImmediate(r));
  calls[0]('a'); await run;
  visible = false;
  await follow.status(ready('b'));
  assert.deepEqual(log, ['map:a', 'not:ready']);
  assert.equal(calls.length, 1);                               // no request while hidden
});

test('the view explains a withdrawn map without inventing a reason', () => {
  assert.match(view, /case 'ready': return 'A newer Atlas map has been published and is loading\. The map shown before is withdrawn because it is no longer current\.';/);
});

test('the tab follows only while visible and clears refused maps', () => {
  assert.match(view, /document\.visibilityState !== 'hidden'/);
  assert.match(view, /r\.kind === 'notReady'\) \{ stopPlay\(\); M = null;/);
});

test('Evidence keeps the approved structure: four inspector tabs, five record tabs, replay bar, chart area', () => {
  for (const [k, l] of [['discovery', 'Discovery'], ['swing', 'Swing'], ['intraday', 'Intraday'], ['record', 'Record']]) assert.match(view, new RegExp(`\\['${k}', '${l}'\\]`));
  assert.match(view, /<kbd>\$\{n \+ 1\}<\/kbd>/);
  for (const [k, l] of [['tape', 'Session'], ['ledger', 'Ledger'], ['score', 'Scorecard'], ['contract', 'Open contract items'], ['about', 'Sources']]) assert.match(view, new RegExp(`data-r="${k}"[^>]*>${l}<`));
  for (const id of ['slider', 'rail', 'knob', 'hours', 'b5', 'f5', 'evPrev', 'evNext', 'evLatest', 'insp', 'rtabs', 'rbody']) assert.ok(view.includes(`id="${id}"`), id);
  for (const h of ['Inputs at this freeze', 'Last ten freezes', 'Frozen union watch', 'Delayed breakout', 'Immediate next-open comparator',
                   'Opening range high', 'peer-confirmed (aligned)', 'Append-only record', 'Manual note', 'Discovery shortlist']) assert.ok(view.includes(h), h);
  for (const id of ['C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8']) assert.ok(view.includes(`['${id}',`), id);
});

test('unsupported Evidence controls are disabled and say why; nothing is invented', () => {
  assert.match(view, /id="b5"[^>]*disabled/); assert.match(view, /id="f5"[^>]*disabled/); assert.match(view, /id="slider"[^>]*disabled/);
  assert.match(view, /data-f="changed" disabled/);
  assert.match(view, /id="nt"[^>]*disabled/); assert.match(view, /id="addnote" disabled/); assert.match(view, /id="hind" disabled/);
  assert.doesNotMatch(view, /<path d="\$\{path\(|<circle cx="\$\{X\(|localStorage\.setItem\([^)]*note/i);   // no drawn chart, no note store
  assert.doesNotMatch(view, /The demo /);                                                                   // demo conventions dropped from contract items
  assert.match(view, /Minute chart unavailable/);
});

test('Discovery reads the gate states, not the sign of a score', () => {
  const P = fixture(), m = model(P), C = P.columns, ST = P.states;
  let checked = 0;
  for (const sym of m.SYMS) for (let i = m.FW0; i <= m.IN; i++) {
    const c = m.cell(sym, i), x = m.disc(sym, i); if (!c) continue;
    const sg = k => (ST[c[k]] === 'positive' ? '+' : ST[c[k]] === 'not_positive' ? '-' : '?');
    assert.equal(x.L, sg(C.indexOf('l_state'))); assert.equal(x.R, sg(C.indexOf('r_state')));
    assert.equal(x.union, !!c[C.indexOf('eligible')] && (x.L === '+' || x.R === '+'));
    if (x.cohort) assert.equal(x.R, '+');
    if (x.freshUnion) assert.deepEqual([x.prev.L, x.prev.R], ['-', '-']);
    checked++;
  }
  assert.ok(checked > 100);
});

// Every NSE sector name, from the same file the server reads (config/nse_industries.csv: industry_code,sector,industry).
const NSE_SECTORS = [...new Set(read('../config/nse_industries.csv').split(/\r?\n/).slice(1).filter(Boolean)
  .map((line) => (line.match(/^[^,]*,("([^"]*)"|[^,]*)/) || [])[2] ?? line.split(',')[1]))].sort();

test('sector short labels are the approved sector codes: one per NSE sector, unique; ids and full names are kept', () => {
  assert.equal(NSE_SECTORS.length, 22);
  for (const name of NSE_SECTORS) assert.ok(CODES[name], `no approved code for ${name}`);
  const shorts = NSE_SECTORS.map(shortName);
  assert.deepEqual(shorts, NSE_SECTORS.map((n) => CODES[n]));
  assert.equal(new Set(Object.values(CODES)).size, Object.keys(CODES).length, 'a code never stands for two sectors');
  for (const x of shorts) assert.ok(x.length <= 5, x);
  assert.equal(shortName('Fast Moving Consumer Goods'), 'FMCG'); assert.equal(shortName('Information Technology'), 'IT');
  assert.equal(shortName('Automobile and Auto Components'), 'AUTO'); assert.equal(shortName('Oil, Gas & Consumable Fuels'), 'OIL');
  assert.equal(shortName('Unmapped'), 'UNMP'); assert.equal(shortName('Banks'), 'Banks');   // no code: shown in full
  const P = fixture(); P.sectors[0].name = 'Fast Moving Consumer Goods';
  const m = model(P);
  assert.equal(m.SECTORS[0].id, P.sectors[0].id); assert.equal(m.SECN[P.sectors[0].id], 'Fast Moving Consumer Goods'); assert.equal(m.SECS[P.sectors[0].id], 'FMCG');
  assert.match(view, /title="\$\{esc\(s\.name\)\}">\$\{esc\(s\.short\)\}/);           // ladder: code shown, full name in the title
  assert.match(view, /<title>\$\{esc\(it\.name\)\}<\/title>/);                        // field label: full name in its title
  // No tab keeps its own aliases: the app loads the codes into the one map, from the config every tab reads.
  assert.match(read('../src/market_pulse/web/static/legacy/js/core.js'), /useSectorCodes\(state\.meta\.config\?\.sector_codes\)/);
  assert.match(read('../src/market_pulse/web/static/legacy/js/app.js'), /useSectorCodes\(day\.config\?\.sector_codes\)/);
});

function crowd(seed, n, spread) {   // a dense cluster of sector points, some on top of each other
  let x = seed; const rnd = () => (x = (x * 16807) % 2147483647) / 2147483647;
  return Array.from({ length: n }, (_, k) => { const name = shortName(NSE_SECTORS[k % NSE_SECTORS.length]);
    return { id: 's' + k, x: 450 + (rnd() - 0.5) * spread, y: 380 + (rnd() - 0.5) * spread, r: 17, w: name.length * 7.6 + 4, h: 15, must: true }; });
}
const overlap = (a, b) => !(a[2] <= b[0] || a[0] >= b[2] || a[3] <= b[1] || a[1] >= b[3]);

test('labels never overlap each other or any point, even for coincident points; points do not move', () => {
  for (const [seed, n, spread] of [[7, 13, 160], [11, 18, 220], [3, 13, 60], [5, 6, 300]]) {
    const pts = crowd(seed, n, spread);
    pts[1].x = pts[0].x; pts[1].y = pts[0].y;                                   // two sectors at the same position
    const before = JSON.stringify(pts.map(p => [p.x, p.y]));
    const obstacles = pts.map(p => [p.x - p.r, p.y - p.r, p.x + p.r, p.y + p.r]);
    const res = placeLabels(pts, [46, 14, 886, 722], obstacles);
    assert.equal(JSON.stringify(pts.map(p => [p.x, p.y])), before);
    assert.equal(res.placed.length, n, `seed ${seed}: every sector keeps a label`);
    assert.equal(res.overlaps, 0, `seed ${seed}`);
    for (let a = 0; a < res.placed.length; a++) {
      for (let b = a + 1; b < res.placed.length; b++) assert.ok(!overlap(res.placed[a].box, res.placed[b].box), `seed ${seed} labels ${a} ${b}`);
      for (const o of obstacles) assert.ok(!overlap(res.placed[a].box, o), `seed ${seed} label ${a} on a point`);
    }
    for (const pl of res.placed) if (pl.leader) {                                // a leader starts on its own point's edge
      const p = pts.find(q => q.id === pl.id); assert.ok(Math.abs(Math.hypot(pl.leader[0] - p.x, pl.leader[1] - p.y) - p.r) < 1e-6);
    }
  }
});

test('a click or label always resolves to the point it names', () => {
  assert.match(view, /data-lk="\$\{esc\(it\.k\)\}"/);
  assert.match(view, /function fieldTarget\(e\)/);
  assert.match(view, /const n = LAYER && fieldTarget\(e\); if \(n\)/);
  assert.doesNotMatch(view, /field\.addEventListener\('pointerover'/);
});

// Owner brief (15 Dec 2026), points 18 to 24: Sectors by stage is a primary panel beside the map, shows every sector
// at once with no inner scroll in either direction, and the map shares its top and bottom edges.
test('Sectors by stage shows every sector with no inner scroll, beside the map with matching edges', () => {
  const plain = css.replace(/\/\*[\s\S]*?\*\//g, '');
  assert.match(plain, /\.atlas #ladder\{max-height:none;overflow:visible\}/);
  assert.doesNotMatch(plain, /#ladder\{[^}]*overflow-(x|y):(auto|scroll)/);
  assert.doesNotMatch(plain, /\.atlas \.lad\{[^}]*overflow/);
  assert.doesNotMatch(plain, /\.atlas \.lr\{[^}]*width:calc\(100% \+/);           // the old row overhang that caused a sideways scroll
  assert.match(plain, /\.atlas \.lad\{display:grid;grid-template-columns:repeat\(auto-fill,minmax\(228px,1fr\)\)/);
  assert.match(plain, /\.atlas \.rgrid\{display:grid;grid-template-columns:minmax\(0,1fr\) minmax\(0,1fr\);[^}]*align-items:stretch\}/);
  assert.match(plain, /\.atlas \.fwrap\{[^}]*display:flex;flex-direction:column/);
  assert.match(plain, /\.atlas \.field\{[^}]*flex:1 1 0/);
  assert.match(shell, /<aside class="side stagep">[\s\S]*?id="ladder"[\s\S]*?<\/aside>/);
  assert.doesNotMatch(shell.slice(shell.indexOf('<aside class="side stagep">'), shell.indexOf('</aside>')), /id="pick"|id="cross"/);
  assert.match(view, /function fitLadder\(\) \{ const lad = \$\('#ladder'\); if \(lad\) lad\.style\.removeProperty\('--lad-max'\); \}/);
});

test('the expanded map is an accessible dialog of about 90% of the viewport that hands focus back', () => {
  assert.match(shell, /<button class="fx" id="fExpand" type="button" aria-haspopup="dialog" aria-controls="radarDlg" aria-expanded="false" aria-label="Expand the map"/);
  assert.match(shell, /<dialog id="radarDlg" class="atlas-dlg radar-dlg" aria-labelledby="radarT">/);
  assert.match(shell, /<button id="radarX" type="button" aria-label="Close the expanded map">Close<\/button>/);
  assert.match(css, /dialog\.atlas-dlg\.radar-dlg\{width:90vw;height:90vh;max-width:none;max-height:none\}/);
  assert.match(view, /d\.showModal\(\); drawField\(\); \$\('#radarX'\)\.focus\(\);/);
  assert.match(view, /radar\.addEventListener\('close', \(\) => restoreMap\(true\)\)/);
  assert.match(view, /if \(focus\) \$\('#fExpand'\)\.focus\(\);/);
  assert.match(view, /if \(\$\('#radarDlg'\)\.open && e\.key === 'Escape'\) return;/);     // Esc closes the dialog, not "back to sectors"
  assert.match(view, /if \(RADAR_HOME && !\$\('#radarDlg'\)\.open\) restoreMap\(false\);/); // leaving the tab never strands the map
  assert.match(view, /if \(!r\) \{ stopPlay\(\); hideTip\(\); if \(\$\('#radarDlg'\)\.open\) \$\('#radarDlg'\)\.close\(\); \} paint\(\); \}/); // switching to Evidence shuts the expanded map
});

test('Esc on an open (i) note closes only the note, before the dialog and back-out cases', () => {
  const kd = view.slice(view.indexOf("document.addEventListener('keydown'"));
  const guard = kd.indexOf("if (e.key === 'Escape' && closeOpenNote(ROOT)) { e.preventDefault(); e.stopImmediatePropagation(); return; }");
  assert.ok(guard > 0, 'the capture-phase key handler checks for an open note');
  assert.ok(guard < kd.indexOf("if ($('#radarDlg').open && e.key === 'Escape') return;"), 'the note comes before the expanded-map dialog');
  assert.ok(guard < kd.indexOf("case 'Escape':"), 'the note comes before clearing the stock or going back to sectors');
  assert.ok(guard < kd.indexOf("ev.sheet) return own("), 'the note comes before closing the Evidence sheet');
  // run the helper itself against a stand-in root: one open note, its button, and a selection that must not move
  const src = view.match(/function closeOpenNote\(root\) \{[\s\S]*?\n\}/)[0];
  const closeOpenNote = new Function(src + '; return closeOpenNote;')();
  const log = [];
  const pop = { id: 'atlas-ladder-info', hidePopover: () => log.push('hide') };
  const btn = { focus: () => log.push('focus') };
  const root = { querySelector: q => q === '.pulse-info-pop:popover-open' ? pop : q === '[popovertarget="atlas-ladder-info"]' ? btn : null };
  assert.equal(closeOpenNote(root), true);
  assert.deepEqual(log, ['hide', 'focus']);
  assert.equal(closeOpenNote({ querySelector: () => null }), false);                                   // nothing open: Esc goes on as before
  assert.equal(closeOpenNote({ querySelector: () => { throw new SyntaxError(':popover-open'); } }), false); // older engine
});

test('Atlas commentary lives in (i) notes, not under the map; data gaps stay visible', () => {
  assert.doesNotMatch(view, /id="rfoot"|\$\('#rfoot'\)/);
  assert.doesNotMatch(view, /<p class="empty">Click a sector to see its stocks/);
  assert.doesNotMatch(view, /<p class="empty">Pick a stock on the map/);
  assert.doesNotMatch(view, /'Every eligible stock with both gates known' : 'Sector medians/);
  assert.doesNotMatch(view, /<span>Every freeze is reconstructed/);
  assert.match(view, /pulseInfo\('atlas-map-info', 'Reading the map'/);
  assert.match(view, /pulseInfo\('atlas-ladder-info', 'Reading Sectors by stage'/);
  for (const t of ['Resilience (x)', 'Peer strength (y)', 'gate stage', 'Every freeze is reconstructed from stored daily data; none is a decision recorded at the time. No orders.', 'not a rule'])
    assert.ok(view.includes(t), t);
  // Not plotted moved into the map's own (i) note (laptop release, 15 Dec 2026): a list of clickable names
  assert.doesNotMatch(view, /id="fleg"|\$\('#fleg'\)/);
  assert.match(view, /function renderMapAvailability\(\)/);
  assert.match(view, /availability\.id = 'atlas-map-availability'/);
  assert.match(view, /title\.textContent = 'Not plotted'/);
  assert.match(view, /if \(u\.sec\) drill\(u\.sec\); else pickStock\(u\.sym\);/);
  assert.match(view, /panel\.hidden = rows\.length === 0 && notices\.length === 0/);
});
test('Atlas model and source footer shows on Evidence only; its text is copied into the map note', () => {
  assert.match(view, /<footer id="afoot" hidden><\/footer>/);
  assert.match(view, /footer\.hidden = rot\.view !== 'ev'/);
  assert.match(view, /\$\('#afoot'\)\.hidden = r;/);
  assert.match(view, /provenance\.id = 'atlas-map-provenance'/);
  assert.match(view, /source\.textContent = footer\.textContent/);
});

// ---- 35b1a6dd / 078073d9 PC review (13 Dec): phone replay bar, copy, sector tiles, quadrant labels as obstacles
test('next-session copy never reads "the the next session" or "Session the next session"', () => {
  const a = read('../src/market_pulse/web/static/legacy/js/atlas.js');
  assert.doesNotMatch(a, /the \$\{(esc\()?(d|nextSession\(i\))\)?\}/);
  assert.doesNotMatch(a, /Session \$\{esc\(d\)\}/);
  assert.match(a, /const sessionTitle = i => \(i < M\.N - 1 \? `Session \$\{M\.dl\(i \+ 1\)\}` : 'Next session'\)/);
  assert.match(a, /Not in the R\+ cohort for \$\{esc\(d\)\}/);
});
test('sector tiles keep the approved rows and scroll sideways; intraday breadth is one note, not one per tile', () => {
  const a = read('../src/market_pulse/web/static/legacy/js/atlas.js'), css = readFileSync(here('../src/market_pulse/web/static/legacy/atlas.css'), 'utf8');
  const tile = a.slice(a.indexOf("$('#secs').innerHTML"), a.indexOf("$$('#filters .pill')"));
  assert.doesNotMatch(tile, /NA\.intraday/);
  assert.match(tile, /\$\{esc\(s\.short\)\}/); assert.match(tile, /class="vh">\$\{esc\(s\.name\)\}/);
  assert.match(a, /Intraday sector breadth unavailable: \$\{esc\(NA\.intraday\)\}/);
  assert.match(css, /\.atlas \.secs\{grid-template-columns:none;grid-auto-flow:column;grid-template-rows:auto;grid-auto-columns:calc\(100% \/ 6\);overflow-x:auto/);
  assert.match(css, /max-width:1200px\)\{\.atlas \.secs\{grid-template-rows:repeat\(2,auto\);grid-auto-columns:calc\(100% \/ 3\)\}/);
  assert.match(css, /max-width:600px\)\{\.atlas \.secs\{grid-template-rows:repeat\(3,auto\);grid-auto-columns:calc\(100% \/ 2\)\}/);
});
test('phone replay bar is compact: one column, full-width track, dates scroll on one line, not sticky', () => {
  const css = readFileSync(here('../src/market_pulse/web/static/legacy/atlas.css'), 'utf8');
  const ph = css.slice(css.lastIndexOf('@media(max-width:600px){.atlas .secs'));
  for (const r of ['.atlas .bar{grid-template-columns:minmax(0,1fr);position:static', '.atlas .track{min-width:0;width:100%}', '.atlas .days{flex-wrap:nowrap;overflow-x:auto', '.atlas .days button{flex:none}'])
    assert.ok(ph.includes(r), r);
  assert.match(read('../src/market_pulse/web/static/legacy/js/atlas.js'), /<span class="na">Minute replay unavailable/);
  assert.match(css, /\.atlas \.hours span\.na\{position:static;transform:none;white-space:normal\}/);
});
test('quadrant names and subtitles are fixed obstacles for labels, measured once per layout', () => {
  const a = read('../src/market_pulse/web/static/legacy/js/atlas.js');
  assert.match(a, /LAYER\.fixed = staticBoxes\(\)/);
  assert.match(a, /querySelectorAll\('text\.ql, text\.qs'\)/);
  assert.match(a, /const obstacles = \[\.\.\.\(LAYER\.fixed \|\| \[\]\), \.\.\.its\.map/);
  // a label next to a quadrant name goes elsewhere rather than over it
  const quad = [100, 40, 220, 70];
  const r = placeLabels([{ id: 'a', x: 160, y: 80, r: 17, w: 60, h: 15, must: true }], [0, 0, 400, 400], [quad, [143, 63, 177, 97]]);
  assert.equal(r.overlaps, 0);
  const b = r.placed[0].box; assert.ok(b[2] <= quad[0] || b[0] >= quad[2] || b[3] <= quad[1] || b[1] >= quad[3]);
});

// ---- 98b38c7 PC review: the Atlas stock card must open the selected freeze's own day, never the latest
test('stock card day is the freeze\'s own stored day: 1 Dec stays 1 Dec, 11 Dec is 11 Dec, a missing day is null', () => {
  const days = [{ dataset: 'live', date: '2026-12-11' }, { dataset: 'demo', date: '2026-12-01' }, { dataset: 'live_5m', date: '2026-12-01' }, { dataset: 'live', date: '2026-12-01' }];
  assert.equal(freezeDayKey(days, '2026-12-11'), 'live|2026-12-11');
  assert.equal(freezeDayKey(days, '2026-12-01'), 'live_5m|2026-12-01');   // first non-demo, as the dashboard's default day
  assert.equal(freezeDayKey(days, '2026-12-04'), null);
  assert.equal(freezeDayKey([{ dataset: 'demo', date: '2026-12-04' }], '2026-12-04'), null);
  assert.equal(freezeDayKey(null, '2026-12-01'), null); assert.equal(freezeDayKey(days, undefined), null);
  const href = frozenCardHref('/', 'live|2026-12-01', 'nse:infy');
  assert.equal(href, '/#stock?day=live|2026-12-01&sym=INFY');
  assert.doesNotMatch(href, /live=1|[?&]at=|[?&]w=|[?&]p=/);
});
test('both Atlas stock-card buttons are pinned to the freeze in view and disabled, not redirected, when its day is missing', () => {
  const a = read('../src/market_pulse/web/static/legacy/js/atlas.js');
  assert.doesNotMatch(a, /openStockPage|openTab\(/);
  assert.equal((a.match(/\$\{cardButton\(sym, i\)\}/g) || []).length, 2);
  assert.doesNotMatch(a, /data-card="\$\{esc\(sym\)\}">Stock card/);
  const fn = a.slice(a.indexOf('function cardButton'), a.indexOf('const nextSession'));
  assert.match(fn, /freezeDayKey\(state\.meta\?\.days, iso\)/);
  assert.match(fn, /data-fi="\$\{i\}"/);
  assert.match(fn, /disabled title="The dashboard has no stored day for/);
  const click = a.slice(a.indexOf('if (d.card)'), a.indexOf('if (d.mode)'));
  assert.match(click, /freezeDayKey\(state\.meta\?\.days, M\.dateOf\(\+d\.fi\)\)/);
  assert.match(click, /if \(!key\) \{ b\.disabled = true; return; \}/);
  assert.match(click, /frozenCardHref\(location\.pathname \+ location\.search, key, d\.card\)/);
  assert.match(click, /w\.opener = null/);
});
test('containment: tiles and inspector content stay inside their own box (scoped CSS, nothing hidden)', () => {
  const css = read('../src/market_pulse/web/static/legacy/atlas.css');
  const tail = css.slice(css.indexOf('/* Containment (PC review of 9818582)'), css.indexOf('/* Legacy app.css styles a global .hl'));
  for (const r of ['.atlas .secs{position:relative}', '.atlas .secs .sec{position:relative;min-width:0}', '.atlas .secs .sec>*{min-width:0;max-width:100%}',
    '.atlas .secs .mix,.atlas .secs .ibar{width:100%;max-width:100%}', '.atlas .insp .ck{grid-template-columns:42px minmax(0,1fr)}',
    '.atlas .insp .g.na,.atlas .insp .cn,.atlas .insp .btnl,.atlas .insp .na-why{white-space:normal'])
    assert.ok(tail.includes(r), r);
  assert.doesNotMatch(tail, /overflow(-x)?:hidden|display:none|visibility:hidden|clip/);
});

// ---- 225328f PC review: legacy global classes (.hl, .nm, .mix) must not leak label styles into Atlas
test('Atlas uses no legacy .hl class and neutralises legacy wrapping styles it shares a name with', () => {
  const a = read('../src/market_pulse/web/static/legacy/js/atlas.js');
  const css = read('../src/market_pulse/web/static/legacy/atlas.css');
  const legacy = read('../src/market_pulse/web/static/legacy/app.css').replace(/\/\*[\s\S]*?\*\//g, '');
  assert.doesNotMatch(a, /class="[^"]*(?<![.\w-])hl\b/); assert.doesNotMatch(a, /'hl'/);
  assert.match(a, /class="box ax-key"/); assert.match(a, /classList\.toggle\('ax-hov'/);
  assert.match(css, /\.atlas \.lr\.ax-hov\{background:var\(--bg2\)\}/);
  const WRAP = ['white-space', 'text-transform', 'overflow', 'text-overflow', 'letter-spacing'];
  for (const cls of ['hl', 'nm', 'mix']) {
    const rule = new RegExp(`(?:^|\\})\\s*\\.${cls}\\s*\\{([^}]*)\\}`, 'm').exec(legacy);
    assert.ok(rule, `legacy .${cls} rule found`);
    const props = WRAP.filter(p => new RegExp(`(^|;)\\s*${p}\\s*:`).test(rule[1]));
    const mine = [...css.matchAll(new RegExp(`\\.atlas \\.${cls}\\{([^}]*)\\}`, 'g'))].map(m => m[1]).join(';');
    for (const p of props) assert.match(mine, new RegExp(`(^|;)${p}:`), `.atlas .${cls} resets ${p}`);
  }
  for (const sel of ['.atlas .insp .box,.atlas .insp .box h3,.atlas .insp .box p,.atlas .insp .ck>div,.atlas .insp .ck small{white-space:normal;text-transform:none;letter-spacing:normal}',
    '.atlas .secs .sec .hd .nm{white-space:normal}']) assert.ok(css.includes(sel), sel);
  const tail = css.slice(css.indexOf('/* Legacy app.css styles a global .hl'));
  assert.doesNotMatch(tail, /display:none|visibility:hidden|overflow(-x)?:hidden/);
});

// ---- c0a0a7df PC review at 360 px: the nowrap quadrant badge poked past three sector tiles
test('sector tile badge wraps or drops below the name inside the tile (scoped, nothing hidden)', () => {
  const css = read('../src/market_pulse/web/static/legacy/atlas.css');
  const tail = css.slice(css.indexOf('/* Sector tile badge (PC review of c0a0a7df'));
  assert.ok(tail.length > 0);
  assert.ok(tail.includes('.atlas .secs .sec .hd{flex-wrap:wrap;row-gap:1px}'));
  assert.ok(tail.includes('.atlas .secs .sec .hd .q{white-space:normal;overflow-wrap:anywhere;min-width:0;max-width:100%}'));
  assert.doesNotMatch(tail.replace(/\/\*[\s\S]*?\*\//g, ''), /overflow(-x)?:hidden|display:none|visibility:hidden|clip|text-overflow|font-size/);
  // the global badge rule is untouched; only the tile header overrides it
  assert.match(css, /\.atlas \.q\{font-size:10\.5px;font-weight:600;white-space:nowrap\}/);
  // the badge is still the tile header's second child, so the override applies to it
  const a = read('../src/market_pulse/web/static/legacy/js/atlas.js');
  assert.match(a, /<div class="hd"><span class="nm"[^]*?<\/span><\/span><span class="q /);
});

// ---- offline-view proof: one explicit publication id distinguishes publications with equal code, source and clock
test('publication id in readiness and body tells equal-clock publications apart; reordered replies are discarded', async () => {
  const log = [], calls = [];
  const P = id => ({ model: { version: 'v' }, source: { fingerprint: 'same' }, published_at: 't', publication: { id } });
  const st = id => ({ state: 'ready', model_version: 'v', source_fingerprint: 'same', published_at: 't', publication_id: id });
  const follow = createFollower({
    getMap: () => new Promise(resolve => calls.push(resolve)),
    show: r => log.push(r.kind === 'map' ? 'map:' + r.map.publication.id : r.kind === 'notReady' ? 'not:' + r.status.state : 'error'),
    active: () => true,
  });
  const run = follow.status(st(1));
  await new Promise(r => setImmediate(r));
  follow.status(st(2));                                        // a newer publication, same code, source and clock
  calls[0](P(1));                                              // the older reply lands after the newer status
  await new Promise(r => setImmediate(r));
  assert.equal(calls.length, 2);
  calls[1](P(2));
  await run;
  assert.deepEqual(log, ['map:2']);
  assert.equal(follow.loaded, 'v|same|t|p2');
  assert.equal(follow.discarded, 1);
});

test('without a publication id the live keys are unchanged', () => {
  assert.equal(statusKey({ state: 'ready', model_version: 'v', source_fingerprint: 'a', published_at: 't' }), 'v|a|t');
  assert.equal(statusKey({ state: 'ready', model_version: 'v', source_fingerprint: 'a', published_at: 't', publication_id: 3 }), 'v|a|t|p3');
});

// ---- rollback: a successful feed reply without valid Atlas readiness (a server without the Atlas service) fails closed
test('a feed reply with no valid Atlas status withdraws a shown map and recovers on the next valid one', async () => {
  const h = harness();
  h.serve(ready('a')); await h.follow.status(ready('a'));
  assert.deepEqual(h.log, ['map:a']);
  h.serve(null); await h.follow.status(undefined);             // the server was rolled back: {version} only
  assert.deepEqual(h.log, ['map:a', 'not:unavailable']);
  assert.equal(h.follow.loaded, null);
  assert.equal(h.maps, 1);                                     // withdrawn without a request
  await h.follow.status(undefined);
  assert.deepEqual(h.log, ['map:a', 'not:unavailable']);       // unchanged: no redraw, no request
  assert.equal(h.maps, 1);
  h.serve(ready('a')); await h.follow.status(ready('a'));      // the service is back: the same map is fetched again
  assert.deepEqual(h.log, ['map:a', 'not:unavailable', 'map:a']);
  assert.equal(h.maps, 2);
});

test('a map request in flight when the Atlas status disappears is discarded, then recovery fetches it again', async () => {
  const h = deferredHarness();
  const run = h.follow.status(ready('a'));
  await h.settle();
  assert.equal(h.calls.length, 1);                             // request A paused in flight
  h.follow.status(undefined);                                  // rolled-back server: version reply without atlas
  assert.deepEqual(h.log, ['not:unavailable']);                // reason shown at once, before the request ends
  h.calls[0].ok('a');                                          // A resumes after the rollback
  await run;
  assert.deepEqual(h.log, ['not:unavailable']);                // A is never painted
  assert.equal(h.follow.loaded, null);
  assert.equal(h.follow.discarded, 1);
  assert.equal(h.calls.length, 1);
  const back = h.follow.status(ready('a'));
  await h.settle();
  h.calls[1].ok('a');
  await back;
  assert.deepEqual(h.log, ['not:unavailable', 'map:a']);
});

test('a shown map with a ready request in flight is withdrawn by a missing status, then by an explicit disabled one', async () => {
  const h = deferredHarness();
  const first = h.follow.status(ready('a'));
  await h.settle(); h.calls[0].ok('a'); await first;
  assert.deepEqual(h.log, ['map:a']);
  const run = h.follow.status(ready('b'));                     // a newer map is loading
  await h.settle();
  h.follow.status(undefined);
  h.calls[1].ok('b');
  await run;
  assert.deepEqual(h.log, ['map:a', 'not:ready', 'not:unavailable']);
  assert.equal(h.follow.loaded, null);
  await h.follow.status({ state: 'disabled' });                // an explicit disabled state withdraws too
  assert.deepEqual(h.log.at(-1), 'not:disabled');
});

test('only a valid status passes; anything else on a successful reply is unavailable', () => {
  for (const bad of [undefined, null, 'ready', 7, [], {}, { state: '' }, { state: 3 }, { state: 'ready' },
                     { state: 'ready', model_version: 'v', source_fingerprint: 'a' }])
    assert.equal(validStatus(bad), UNAVAILABLE, JSON.stringify(bad));
  for (const ok of [ready('a'), { state: 'disabled' }, { state: 'waiting' }, { state: 'stale', detail: 'x' }])
    assert.equal(validStatus(ok), ok);
  assert.equal(statusKey(UNAVAILABLE), null);
  assert.match(view, /case 'unavailable': return 'The server did not report the Atlas map\\'s status, so no map is shown\.[^']*rollback\. Refresh this page once the server is updated/);
});

test('a refused map without an Atlas status fails closed as unavailable', async () => {
  const h = deferredHarness();
  const run = h.follow.enter();                                // entry before any feed reply still fetches once
  await h.settle();
  assert.equal(h.calls.length, 1);
  h.calls[0].refuse(undefined);
  await run;
  assert.deepEqual(h.log, ['not:unavailable']);
});

// ---------------------------------------------------------------- latest-only release (atlas_latest.py)
/** The one-freeze map the server publishes in the latest-only release (tests/test_atlas_latest.py checks the server
 *  output is exactly this cut of the ten-freeze map). */
function latestOnly(P) {
  const k = P.freezes.length - 1, cells = {};
  for (const [s, seq] of Object.entries(P.cells)) if (seq[k][4]) cells[s] = [seq[k]];
  const ids = new Set(Object.values(cells).map(seq => seq[0][4]));
  return { ...P, baseline: 0, freezes: [P.freezes[k]], cells, sectors: P.sectors.filter(s => ids.has(s.id)),
           stocks: P.stocks.filter(s => cells[s.sym]),
           sector_points: Object.fromEntries(Object.entries(P.sector_points).filter(([g]) => ids.has(g)).map(([g, v]) => [g, [v[k]]])) };
}

test('latest-only: exactly one freeze, the latest, and no stepping', () => {
  const F = model(fixture()), M = model(latestOnly(fixture()));
  assert.equal(M.latestOnly, true); assert.equal(F.latestOnly, false);
  assert.equal(M.N, 1); assert.equal(M.I0, 0); assert.equal(M.IN, 0);
  assert.equal(M.dateOf(M.IN), F.dateOf(F.IN));
  assert.deepEqual(M.totals(M.IN), F.totals(F.IN));
  for (const s of M.SECTORS) assert.deepEqual(M.sp(s.id, 0), F.sp(s.id, F.IN));
});

test('latest-only: readings that need an earlier freeze are unavailable, never invented', () => {
  const F = model(fixture()), M = model(latestOnly(fixture()));
  for (const sym of M.SYMS) {
    assert.equal(M.crossOf(sym, 0), null); assert.equal(M.stkSince(sym, 0), null);
    const x = M.disc(sym, 0), y = F.disc(sym, F.IN);
    assert.equal(x.prev, null); assert.equal(x.freshUnion, false); assert.equal(x.freshRes, false);
    assert.deepEqual([x.L, x.R, x.eligible, x.union, x.cohort, x.joint], [y.L, y.R, y.eligible, y.union, y.cohort, y.joint]);
  }
  for (const s of M.SECTORS) { assert.equal(M.secSince(s.id, 0), null); assert.equal(M.drift(M.sp(s.id, 0), M.sp(s.id, -5), M.P.ranges.sectors), null); }
  const h = M.headline(0);
  assert.match(h, /^Latest freeze only, so stage changes over time are not shown/);
  assert.doesNotMatch(h, /moved into|slipped to|turned|flipping|this week/);
});

test('latest-only: the view disables replay and shows time-dependent panels as unavailable', () => {
  assert.match(view, /\$\('#fzPlay'\)\.disabled = M\.latestOnly/);
  assert.match(view, /function togglePlay\(\) \{ if \(rot\.play\) return stopPlay\(\); if \(M\.latestOnly\) return;/);
  assert.match(view, /earlier: 'this release shows only the latest completed EOD freeze'/);
  assert.match(view, /if \(M\.latestOnly\) return `Unavailable: \$\{NA\.earlier\}, so no stage change can be seen\.`/);
  assert.match(view, /const gaps = M\.latestOnly \? \['Latest freeze only: no trails or crossings'\] : \[\];/);   // one concise notice
  assert.doesNotMatch(view, /Trail: unavailable \(latest freeze only\)|Crossed this week: unavailable/);
  assert.match(view, /5-day drift: unavailable/);
  // the crossings panel can never fill in a latest-only release, so it is hidden, and the row under the map with it
  // when nothing is picked; Sectors by stage and the picked sector or stock stay
  assert.match(shell, /<section id="crossSec"><div class="sh"><h2 id="crossT">Crossed this week<\/h2>/);
  assert.match(view, /\$\('#crossSec'\)\.hidden = M\.latestOnly; \$\('\.rlow'\)\.hidden = \$\('#pickSec'\)\.hidden && M\.latestOnly;/);
  assert.match(view, /if \(M\.latestOnly\) \{ \$\('#cross'\)\.replaceChildren\(\); return; \}/);
  assert.match(view, /A release that holds only the latest completed freeze has no trails, replay, drift or crossings/);
  assert.match(css.replace(/\/\*[\s\S]*?\*\//g, ''), /\.atlas \.rlow:has\(>#crossSec\[hidden\]\)\{grid-template-columns:1fr\}/);   // a picked card alone takes the full row
  assert.match(view, /Fresh union watch unknown: \$\{esc\(NA\.earlier\)\}/);
  assert.match(view, /M\.latestOnly \? 'Latest freeze only' : 'Last five freezes'/);
  assert.match(view, /function setI\(i\) \{ rot\.i = Math\.max\(M\.I0, Math\.min\(M\.IN, i\)\)/);   // arrows clamp to the one freeze
});
