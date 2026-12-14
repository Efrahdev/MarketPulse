// Relative Strength workspace (14 Dec 2026): the join, the checks and the chart, on synthetic fixtures shaped exactly
// like the two published replies (/api/rotation/atlas, contract MarketPulse.atlas/1, and /api/rotation/workspace).
// The fixtures are made up for the test; no real market data is in this file. Real-data parity runs on the PC
// (scripts/rs_check.py). Run with: node --test tests/rs_workspace.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';

const JS = new URL('../src/market_pulse/web/static/legacy/js/', import.meta.url);
const read = (name) => readFileSync(new URL(name, JS), 'utf8');
const M = await import(new URL('rs-model.js', JS));

// ---------------------------------------------------------------- fixtures
const FREEZE = '2026-12-11';
const COLUMNS = ['L', 'R', 'l_state', 'r_state', 'sector', 'eligible', 'l_reason', 'r_reason', 'category', 'r_diagnostic', 'r_episodes'];
const STATES = ['positive', 'not_positive', 'unknown', 'ineligible'];
// cell: [L, R, lState, rState, sector, eligible, lReason, rReason, cat, rDiag, episodes]
const cell = (R, rState = R > 0 ? 0 : 1, sector = 'sector:banks', eligible = true, diag = null, ep = 9) => [0.2, R, 0, rState, sector, eligible, null, rState >= 2 ? 0 : null, 0, diag, ep];
function atlas({ session = FREEZE, reference = 'verified', cells, points, sectors } = {}) {
  return {
    contract: 'MarketPulse.atlas/1', model: { version: 'atlas-v1' }, source: { fingerprint: 'fp1' }, published_at: '2026-12-11T19:00:00+05:30',
    baseline: 0, freezes: [{ session, effective: null, reference, evidence: 'reconstructed' }],
    sectors: sectors || [{ id: 'sector:banks', name: 'Banks' }, { id: 'sector:oil-gas-consumable-fuels', name: 'Oil, Gas & Consumable Fuels' }],
    stocks: [], columns: COLUMNS, states: STATES, reasons: ['too few loss episodes'], categories: ['peer'],
    cells: cells || {
      HDFCBANK: [cell(0.42)], ICICIBANK: [cell(-0.18)], AXISBANK: [cell(0)], KOTAKBANK: [cell(null, 2, 'sector:banks', true, 0.9)],
      SBIN: [cell(0.3, 0, 'sector:banks', false)], RELIANCE: [cell(0.11, 0, 'sector:oil-gas-consumable-fuels')], ONGC: [cell(-0.5, 1, 'sector:oil-gas-consumable-fuels')],
    },
    sector_points: points || {
      'sector:banks': [{ L: 0.2, R: 0.12, q: 'x', mix: {}, elig: 4, inel: 1, lk: 4, rk: 3, pk: 3 }],
      'sector:oil-gas-consumable-fuels': [{ L: 0.1, R: -0.19, q: 'x', mix: {}, elig: 2, inel: 0, lk: 2, rk: 2, pk: 2 }],
    },
    ranges: { sectors: { x: 0.5, y: 0.5 }, stocks: { x: 1, y: 1 } },
  };
}
const stock = (sector, rs5, rs20, industry = 'Private Banks') => ({ sector, industry, rs5_pct: rs5, rs20_pct: rs20, bucket: null });
function reply({ session = FREEZE, provisional = false, served = 'daily', requested = FREEZE, stocks, groups } = {}) {
  return {
    clock: { requested: 'daily', served, generation_session: session, provisional, reason: null }, requested_date: requested,
    workspace: {
      row: { session, provisional, pre_session: '2026-12-10' }, versions: { model: 'rot-v9' }, snapshot: { snapshot_id: 41, replayed: false },
      stocks: stocks || {
        HDFCBANK: stock('Banks', 1.25, 3.5), ICICIBANK: stock('Banks', 0, -2.0), AXISBANK: stock('Banks', null, 0.75),
        KOTAKBANK: stock('Banks', 0.4, 0.2), SBIN: stock('Banks', 2, 2), RELIANCE: stock('Oil, Gas & Consumable Fuels', -0.6, 1.1, 'Refineries'),
        ONGC: stock('Oil, Gas & Consumable Fuels', 0.9, -4.2, 'Exploration'), NEWCO: stock('Banks', 0.1, 0.1),
      },
      groups: { sector: groups || [
        { id: 'sector:banks', name: 'Banks', x: 1.8, y: 0.4, rs5: 0.85, valid: 5, eligible: 6, thin: false },
        { id: 'sector:oil-gas-consumable-fuels', name: 'Oil, Gas & Consumable Fuels', x: -0.7, y: -0.1, rs5: 0.05, valid: 2, eligible: 2, thin: false },
      ], industry: [] },
    },
  };
}
const ready = (P = atlas(), R = reply()) => ({ P, R, m: M.build(P, R) });

// ---------------------------------------------------------------- identity and scales
test('the slug and sector id follow the server rule (benchmarks.slug), so canonical ids join, not display names', () => {
  // expected values produced by market_pulse.intelligence.benchmarks.slug on 14 Dec 2026
  for (const [name, id] of [['Oil, Gas & Consumable Fuels', 'oil-gas-consumable-fuels'], ['Information Technology', 'information-technology'],
    ['Fast Moving Consumer Goods', 'fast-moving-consumer-goods'], ['Capital  Goods', 'capital-goods'], ['Metals & Mining', 'metals-mining']]) assert.equal(M.slug(name), id);
  assert.equal(M.sectorId('Banks'), 'sector:banks');
  assert.equal(M.sectorId(null), null);
  assert.equal(M.sectorId('&&'), null);
});
test('the R scale half-width matches the server (atlas.domain) on the same values', () => {
  // expected values produced by market_pulse.intelligence.atlas.domain (numpy linear quantile) on 14 Dec 2026
  const gen = (div) => Array.from({ length: 300 }, (_, k) => (((k * 7919) % 1000) - 500) / div);
  assert.equal(M.domain(gen(97)), 6);
  assert.equal(M.domain(gen(9700)), 0.1);
  assert.equal(M.domain(gen(1.3)), 419);
  assert.equal(M.domain([0.03, -0.2, 0.41]), 0.5);
  assert.equal(M.domain([]), 0.1);
  assert.equal(M.domain([55, -3, 2]), 60);
  assert.deepEqual(M.ticks(0.5).values.includes(0), true);
});

// ---------------------------------------------------------------- source parity
test('sector points carry the published sector return (x, rs5) and the published sector R, never a stock average', () => {
  const { m, R, P } = ready();
  for (const g of R.workspace.groups.sector) {
    const rec = m.byId.get('sector:' + g.id);
    assert.equal(rec.x[20], g.x, g.name + ' X20');
    assert.equal(rec.x[5], g.rs5, g.name + ' X5');
    assert.equal(rec.R, P.sector_points[g.id][0].R, g.name + ' R');
  }
  // the old radar's acceleration (y) is never an axis
  const L20 = M.layer(m, 'sectors', 20);
  assert.ok(L20.points.every((p) => p.Y !== R.workspace.groups.sector.find((g) => g.id === p.id).y));
  // a sector X differs from the mean of its members' X: it is the sector's own published return
  const banks = m.stocks.filter((s) => s.sector === 'sector:banks' && s.x[20] !== null);
  const mean = banks.reduce((a, s) => a + s.x[20], 0) / banks.length;
  assert.notEqual(m.byId.get('sector:sector:banks').x[20], mean);
});
test('stock points carry rs5_pct / rs20_pct and the Atlas cell R for the same symbol at the freeze', () => {
  const { m } = ready();
  const h = m.byId.get('stock:HDFCBANK');
  assert.deepEqual([h.x[5], h.x[20], h.R, h.rState], [1.25, 3.5, 0.42, 'positive']);
  const o = m.byId.get('stock:ONGC');
  assert.deepEqual([o.x[5], o.x[20], o.R, o.rState, o.sector], [0.9, -4.2, -0.5, 'not_positive', 'sector:oil-gas-consumable-fuels']);
});
test('switching 5 and 20 sessions changes X only: R, the date and the set of identities stay', () => {
  const { m } = ready();
  for (const scope of ['sectors', 'stocks']) {
    const a = M.layer(m, scope, 5), b = M.layer(m, scope, 20);
    const ya = new Map(a.points.map((p) => [p.id, p.Y])), yb = new Map(b.points.map((p) => [p.id, p.Y]));
    for (const [id, y] of ya) if (yb.has(id)) assert.equal(yb.get(id), y, `${scope} ${id} R unchanged`);
    assert.equal(a.yHalf, b.yHalf, 'R scale unchanged');
  }
  assert.equal(m.session, FREEZE);
});

// ---------------------------------------------------------------- missing is not zero
test('zero is plotted at zero; missing is counted as unavailable, never drawn as zero', () => {
  const { m } = ready();
  const s5 = M.layer(m, 'stocks', 5), s20 = M.layer(m, 'stocks', 20);
  const at = (L, id) => L.points.find((p) => p.id === id);
  assert.equal(at(s5, 'ICICIBANK').X, 0);                  // a real zero return
  assert.equal(at(s20, 'AXISBANK').Y, 0);                  // a real zero R
  assert.equal(at(s5, 'AXISBANK'), undefined);              // no 5-session return: not drawn at 0
  assert.equal(s5.excluded.no_x, 1);
  assert.ok(at(s20, 'AXISBANK'));
  // unsupported R is never a coordinate, even with a diagnostic value
  const k = m.byId.get('stock:KOTAKBANK');
  assert.equal(k.R, null); assert.equal(k.why, 'r_unknown');
  assert.equal(at(s20, 'KOTAKBANK'), undefined);
  // ineligible at the freeze, and a symbol Atlas does not cover
  assert.equal(m.byId.get('stock:SBIN').why, 'ineligible');
  assert.equal(m.byId.get('stock:NEWCO').why, 'not_in_atlas');
  // every record is either plotted or counted, once
  for (const L of [s5, s20]) assert.equal(L.points.length + Object.values(L.excluded).reduce((a, b) => a + b, 0), L.total);
});
test('a known R gate with no score is contradictory and unavailable', () => {
  const P = atlas(); P.cells.HDFCBANK = [cell(null, 0)];
  const m = M.build(P, reply());
  assert.equal(m.byId.get('stock:HDFCBANK').why, 'r_contradictory');
});
test('thin, unscored and one-sided sectors are unavailable with their reason', () => {
  const P = atlas({ points: { 'sector:banks': [{ L: 0.2, R: null, q: 'x', mix: {}, elig: 4, inel: 0, lk: 4, rk: 0, pk: 0 }], 'sector:oil-gas-consumable-fuels': [{ L: 0.1, R: -0.19, q: 'x', mix: {}, elig: 2, inel: 0, lk: 2, rk: 2, pk: 2 }] } });
  const R = reply(); R.workspace.groups.sector[1].thin = true;
  R.workspace.groups.sector.push({ id: 'sector:metals-mining', name: 'Metals & Mining', x: 1, rs5: 1, valid: 3, eligible: 3, thin: false });
  const m = M.build(P, R);
  assert.equal(m.byId.get('sector:sector:banks').why, 'no_r');
  assert.equal(m.byId.get('sector:sector:oil-gas-consumable-fuels').why, 'thin');
  assert.equal(m.byId.get('sector:sector:metals-mining').why, 'not_in_atlas');
  const L = M.layer(m, 'sectors', 20);
  assert.equal(L.points.length, 0);
  assert.deepEqual(L.excluded, { no_r: 1, thin: 1, not_in_atlas: 1 });
});
test('a stock classified into different sectors by the two replies makes it and both sectors unavailable', () => {
  const R = reply(); R.workspace.stocks.RELIANCE.sector = 'Banks';
  const m = M.build(atlas(), R);
  assert.equal(m.byId.get('stock:RELIANCE').why, 'sector_mismatch');
  assert.equal(m.byId.get('sector:sector:banks').why, 'membership_mismatch');
  assert.equal(m.byId.get('sector:sector:oil-gas-consumable-fuels').why, 'membership_mismatch');
});
test('a duplicated sector id is refused rather than picked', () => {
  const R = reply(); R.workspace.groups.sector.push({ ...R.workspace.groups.sector[0] });
  const m = M.build(atlas(), R);
  assert.equal(m.byId.get('sector:sector:banks').why, 'duplicate');
});
test('values beyond the scale are pinned to the edge and counted, not dropped', () => {
  const R = reply(), P = atlas();
  for (let i = 0; i < 300; i++) { R.workspace.stocks['FILL' + i] = stock('Banks', 0.1, ((i % 41) - 20) / 4); P.cells['FILL' + i] = [cell(0.05)]; }
  R.workspace.stocks.HDFCBANK.rs20_pct = 400;
  const L = M.layer(M.build(P, R), 'stocks', 20);
  const p = L.points.find((q) => q.id === 'HDFCBANK');
  assert.ok(p && p.out); assert.equal(L.beyond, 1);
  assert.equal(p.X, 400, 'the true value is kept for the reading');
});

// ---------------------------------------------------------------- one session, failing closed
test('the workspace is requested for the Atlas freeze on the completed daily clock', () => {
  const f = M.freezeOf(atlas());
  assert.equal(M.workspaceUrl(f), '/api/rotation/workspace?clock=daily&date=2026-12-11');
  const g = M.gate({ atlas: { kind: 'map', map: atlas() }, picked: null, ws: null });
  assert.equal(g.state, 'loading'); assert.equal(g.url, M.workspaceUrl(f));
});
test('a reply for another session (silent fallback), a provisional row, an intraday clock or another requested date is refused', () => {
  const map = { kind: 'map', map: atlas() };
  const cases = [
    [reply({ session: '2026-12-10' }), /2026-12-10, not for the Atlas freeze 2026-12-11/],
    [reply({ provisional: true }), /provisional/],
    [reply({ served: 'intraday' }), /intraday clock/],
    [reply({ requested: '2026-12-09' }), /request for 2026-12-09/],
  ];
  for (const [R, re] of cases) {
    const g = M.gate({ atlas: map, picked: null, ws: { data: R } });
    assert.equal(g.state, 'refused'); assert.match(g.text, re);
  }
  assert.equal(M.gate({ atlas: map, picked: null, ws: { data: reply() } }).state, 'ready');
});
test('an Atlas map that is not current, not this contract, or malformed is refused with its reason', () => {
  assert.match(M.gate({ atlas: { kind: 'notReady', status: { state: 'pending', last_good: { last_session: '2026-12-10' } } } }).text, /being built.*2026-12-10.*not used/);
  assert.match(M.gate({ atlas: { kind: 'notReady', status: { state: 'disabled' } } }).text, /switched off/);
  assert.match(M.gate({ atlas: { kind: 'notReady', status: { state: 'unavailable' } } }).text, /did not report/);
  assert.match(M.gate({ atlas: { kind: 'error', error: new Error('boom') } }).text, /boom/);
  const wrong = atlas(); wrong.contract = 'MarketPulse.atlas/2';
  assert.match(M.gate({ atlas: { kind: 'map', map: wrong } }).text, /contract MarketPulse.atlas\/2/);
  const noR = atlas(); noR.columns = COLUMNS.filter((c) => c !== 'R');
  assert.match(M.gate({ atlas: { kind: 'map', map: noR } }).text, /lacks the column R/);
  const ragged = atlas(); ragged.cells.HDFCBANK = [];
  assert.match(M.gate({ atlas: { kind: 'map', map: ragged } }).text, /HDFCBANK/);
});
test('a past dashboard date is refused rather than mixed with the latest freeze; today shows the latest freeze', () => {
  const map = { kind: 'map', map: atlas() };
  const g = M.gate({ atlas: map, picked: '2026-12-05', ws: null });
  assert.equal(g.state, 'refused'); assert.match(g.text, /latest completed session, 2026-12-11.*2026-12-05/);
  assert.equal(M.gate({ atlas: map, picked: FREEZE, ws: { data: reply() } }).state, 'ready');
  assert.equal(M.gate({ atlas: map, picked: null, ws: { data: reply() } }).state, 'ready');
});
test('a new freeze moves both axes together: a new workspace address, and the old reply is refused', () => {
  const next = { kind: 'map', map: atlas({ session: '2026-12-12' }) };
  const g = M.gate({ atlas: next, picked: null, ws: null });
  assert.equal(g.url, '/api/rotation/workspace?clock=daily&date=2026-12-12');
  assert.equal(M.gate({ atlas: next, picked: null, ws: { data: reply() } }).state, 'refused');
});
test('Rotation not yet published is unavailable, not empty', () => {
  const g = M.gate({ atlas: { kind: 'map', map: atlas() }, picked: null, ws: { error: { status: 503 } } });
  assert.equal(g.state, 'refused'); assert.match(g.text, /X is unavailable/);
});
test('provenance: the freeze reference is reported as observed, assumed or unknown, and the evidence as reconstructed', () => {
  for (const ref of ['verified', 'assumed', 'unknown']) {
    const m = M.build(atlas({ reference: ref }), reply());
    assert.equal(m.reference, ref); assert.equal(m.evidence, 'reconstructed');
    assert.ok(M.REFERENCE[ref]);
  }
  assert.match(M.REFERENCE.verified, /^Observed/); assert.match(M.REFERENCE.assumed, /^Assumed/);
});
test('group focus uses the Rotation reply’s own classification (sector or industry)', () => {
  const { m } = ready();
  assert.deepEqual([...M.members(m, 'sector:banks')].sort(), ['AXISBANK', 'HDFCBANK', 'ICICIBANK', 'KOTAKBANK', 'NEWCO', 'SBIN']);
  assert.deepEqual([...M.members(m, 'industry:refineries')], ['RELIANCE']);
  assert.equal(M.members(m, null).size, 0);
});

// ---------------------------------------------------------------- the page around the chart (source checks)
const rot = read('rotation.js');
const cut = (s, a, b) => { const i = s.indexOf(a), j = b ? s.indexOf(b, i) : s.length; assert.ok(i >= 0 && j > i, a); return s.slice(i, j); };
const sha = (x) => createHash('sha256').update(x).digest('hex');
test('the Leadership migration card is byte-identical to production c2e6333 apart from the one controls slot', () => {
  const now = cut(rot, 'function migrationPanel(', '\n// ---------------------------------------------------------------- stock card')
    .replace('function migrationPanel(groups, sel, w, controls = null) {', 'function migrationPanel(groups, sel, w) {')
    .replace("count),controls,search,list);", "count),search,list);");
  assert.equal(sha(now), 'e1dbc44416815c568a04568fcb9a757bb53427705e757a6f657d47417188d1ba');
  // its colours (quadrants on RS20 and acceleration) and its stock-card links are unchanged too
  assert.equal(sha(cut(rot, 'const ORB_QUADS = [', '/** The Leadership migration card')), 'c53c103680bdbaacc8e85ed95d4b91e597b5b1c159d9b186b53bba3ef7ee8e80');
  assert.equal(sha(cut(rot, 'function rotationStock(sym,w) {')), '2cec84b4605dd302f2b29472c8b2a4b40397adfa2c0c53db98d151b5636abab2');
});
test('the retired panels are gone from the page and the shared exports other tabs import are kept', () => {
  for (const gone of ['function radarPanel', 'function radarSvg', 'function rotationLedger', 'function sectorsView', 'function candidatesView', 'function drawer', 'function replayControls', "text: 'Orbital Capital Radar'"])
    assert.ok(!rot.includes(gone), gone);
  for (const kept of ['export const GROUP_STATE', 'export const BUCKET', 'export const LABEL', 'export const humanReasons', 'export const reasonText', 'export const sg', 'export const nf',
    'export const chip', 'export const bucketChip', 'export function rvState', 'export function routeRotation', 'export function pickedDate', 'export function sectorRotationContext',
    'export const BUCKET_C', 'export const toneC', 'export const esc', 'export const bar', 'export function plotSeries', 'export function renderRotation'])
    assert.ok(rot.includes(kept), kept);
  assert.match(read('core.js'), /rotation: 'Relative Strength'/);
  assert.match(read('core.js'), /t === 'scan' \? 'rotation'/);
  assert.match(read('app.js'), /const r = await api\('\/api\/version'\);\n\s*atlasReadiness\(r\.atlas\); relativeStrengthReadiness\(r\.atlas\);[^\n]*\n\s*if \(!force && r\.version === renderedVersion\)/);
});
test('old addresses land on the chart with their group, stock and context kept', () => {
  const fn = new Function('state', 'store', 'linkTo', 'history', 'hooks',
    cut(rot, 'const CLOCKS = [', '\n// ---------------------------------------------------------------- formatting') +
    cut(rot, 'const RV0 = ', '\n/** The date the dashboard').replaceAll('export function', 'function') + ';return {routeRotation, rvState};');
  const route = (hash) => {
    const st = {}, x = fn(st, { get: () => ({}), set: () => {} }, () => '#', { replaceState() {} }, { render() {} });
    x.routeRotation(new URLSearchParams(hash)); return st.rv;
  };
  assert.deepEqual((({ sc, sel, lvl }) => ({ sc, sel, lvl }))(route('v=explorer&sec=sector:banks')), { sc: 'stocks', sel: 'sector:banks', lvl: 'sector' });
  assert.deepEqual((({ sc, sel, lvl }) => ({ sc, sel, lvl }))(route('v=explorer&sec=sector:banks&ind=industry:private-banks')), { sc: 'stocks', sel: 'industry:private-banks', lvl: 'industry' });
  assert.deepEqual((({ sc, sym }) => ({ sc, sym }))(route('v=candidates&sym=bhel')), { sc: 'stocks', sym: 'BHEL' });
  assert.deepEqual((({ sc, sel, clk, lvl }) => ({ sc, sel, clk, lvl }))(route('v=radar&g=sector:it&clk=daily&lvl=sector')), { sc: 'sectors', sel: 'sector:it', clk: 'daily', lvl: 'sector' });
  assert.deepEqual((({ sc, hz }) => ({ sc, hz }))(route('sc=stocks&hz=5')), { sc: 'stocks', hz: 5 });
  assert.equal(route('hz=7').hz, 20, 'only 5 or 20 sessions');
  assert.equal(route('sym=TCS').sc, 'stocks');
  assert.equal(route('v=radar').view, 'workspace');
});

// ---------------------------------------------------------------- the chart, in a small document stand-in
function fakeDocument() {
  class Node {
    constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.style = {}; this.dataset = {}; this.listeners = {}; this.parentNode = null; this._text = ''; this.hidden = false;
      const self = this; this.classList = { set: new Set(), add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); }, toggle(c, on) { if (on === undefined ? !this.set.has(c) : on) this.set.add(c); else this.set.delete(c); }, contains(c) { return this.set.has(c); } }; void self; }
    append(...k) { for (const c of k) { if (c === null || c === undefined || c === false) continue; const n = typeof c === 'string' ? Object.assign(new Node('#text'), { _text: c }) : c; n.parentNode?.removeChild(n); n.parentNode = this; this.children.push(n); } }
    removeChild(n) { this.children = this.children.filter((c) => c !== n); n.parentNode = null; }
    remove() { this.parentNode?.removeChild(this); }
    replaceChildren(...k) { for (const c of this.children) c.parentNode = null; this.children = []; this.append(...k); }
    setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') for (const c of String(v).split(/\s+/)) if (c) this.classList.add(c); }
    getAttribute(k) { return this.attrs[k]; }
    addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
    fire(t, e = {}) { for (const f of this.listeners[t] || []) f({ preventDefault() {}, ...e }); }
    set textContent(t) { this.children = []; this._text = String(t); } get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
    set className(c) { this.setAttribute('class', c); }
    get isConnected() { return false; }
    get clientWidth() { return 820; } get offsetWidth() { return 200; } get offsetHeight() { return 80; }
    getBoundingClientRect() { return { left: 0, top: 0, width: 820, height: 492 }; }
    getComputedTextLength() { return this._text.length * 6; }
    closest() { return null; }
    all() { return [this, ...this.children.flatMap((c) => c.all())]; }
    querySelectorAll(sel) { const cls = sel.startsWith('.') ? sel.slice(1) : null; return this.all().slice(1).filter((n) => cls && n.classList.contains(cls)); }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  }
  return { Node, createElement: (t) => new Node(t), createElementNS: (_, t) => new Node(t), createTextNode: (t) => Object.assign(new Node('#text'), { _text: String(t) }) };
}
const doc = fakeDocument();
globalThis.document = doc; globalThis.Node = doc.Node;
globalThis.requestAnimationFrame = (f) => { f(); return 1; }; globalThis.cancelAnimationFrame = () => {};
const C = await import(new URL('rs-chart.js', JS));
const find = (n, pred) => n.all().find(pred);
const findAll = (n, pred) => n.all().filter(pred);
function view(m, over = {}) {
  const calls = [];
  const rec = (name) => (...a) => calls.push([name, ...a]);
  return { calls, v: { gate: { state: 'ready', freeze: m.freeze }, model: m, scope: 'sectors', horizon: 20, groupId: null, groupLabel: null, group: null, focus: null, focusRec: null, match: '', query: '',
    setScope: rec('scope'), setHorizon: rec('horizon'), pick: rec('pick'), clear: rec('clear'), clearGroup: rec('clearGroup'), showGroup: rec('showGroup'), openStock: rec('openStock'), type: rec('type'), find: rec('find'), ...over } };
}
const dots = (chart) => findAll(chart.root, (n) => n.tagName === 'circle' && n.classList.contains('rs-dot'));
const xy = (c) => c.style.transform.match(/translate\(([-\d.]+)px, ([-\d.]+)px\)/).slice(1).map(Number);

test('the chart draws every plottable point once, by identity, with zero lines and the excluded counts', () => {
  const { m } = ready(), chart = C.createChart(), { v } = view(m);
  chart.update(v);
  const d = dots(chart);
  assert.equal(d.length, 2);
  assert.deepEqual(d.map((c) => c.dataset.group).sort(), ['sector:banks', 'sector:oil-gas-consumable-fuels'], 'sector marks carry data-group for the card’s hover sync');
  assert.equal(findAll(chart.root, (n) => n.classList.contains('rs-zero')).length, 2);
  assert.match(chart.root.textContent, /2 of 2 sectors plotted/);
  assert.match(chart.root.textContent, /Observed reference/);
  assert.match(chart.root.textContent, /Reconstructed/);
  assert.match(chart.root.textContent, /not signals or admissions/);
});
test('switching the horizon moves points across only: the same nodes, the same heights', () => {
  const { m } = ready(), chart = C.createChart(), { v } = view(m, { scope: 'stocks' });
  chart.update(v);
  const before = new Map(dots(chart).map((c) => [c.attrs['data-key'], c]));
  const yBefore = new Map([...before].map(([k, c]) => [k, xy(c)[1]]));
  chart.update({ ...v, horizon: 5 });
  const after = dots(chart);
  for (const c of after) {
    const k = c.attrs['data-key'];
    assert.equal(before.get(k), c, `${k} is the same node`);
    assert.equal(xy(c)[1], yBefore.get(k), `${k} keeps its height`);
  }
  assert.ok(!after.some((c) => c.attrs['data-key'] === 'stock:AXISBANK'), 'no 5-session return: removed, not drawn at zero');
  assert.match(chart.root.textContent, /1 no return over 5 sessions/);
});
test('a refused gate draws nothing and says why', () => {
  const { m } = ready(), chart = C.createChart(), { v } = view(m);
  chart.update(v);
  chart.update({ ...v, model: null, gate: { state: 'refused', text: 'Rotation answered for 2026-12-10, not for the Atlas freeze 2026-12-11.' } });
  assert.equal(dots(chart).length, 0);
  assert.match(chart.root.textContent, /not for the Atlas freeze/);
  assert.match(chart.root.textContent, /keeps its own clock/);
});
test('focus and group: the focused stock is labelled, others outside the group are dimmed, and the card offers the stock card', () => {
  const { m } = ready(), chart = C.createChart();
  const group = M.members(m, 'sector:banks'), rec = m.byId.get('stock:ONGC');
  const { v, calls } = view(m, { scope: 'stocks', groupId: 'sector:banks', groupLabel: 'Banks', group, focus: 'ONGC', focusRec: rec });
  chart.update(v);
  const on = dots(chart).find((c) => c.classList.contains('rs-on'));
  assert.equal(on.attrs['data-key'], 'stock:ONGC');
  assert.ok(dots(chart).find((c) => c.attrs['data-key'] === 'stock:RELIANCE').classList.contains('rs-dim'));
  assert.ok(findAll(chart.root, (n) => n.tagName === 'text' && n.textContent === 'ONGC').length === 1, 'focused stock labelled');
  assert.match(chart.root.textContent, /Showing constituents of Banks/);
  find(chart.root, (n) => n.tagName === 'button' && n.textContent === 'Open stock card').fire('click');
  assert.deepEqual(calls.at(-1), ['openStock', 'ONGC']);
  // a focused stock that is not plottable is explained, not hidden
  chart.update({ ...v, focus: 'KOTAKBANK', focusRec: m.byId.get('stock:KOTAKBANK') });
  assert.match(chart.root.textContent, /Not on this chart: R not supported at the freeze/);
});
test('keyboard: arrows move between points, Enter picks, Escape clears', () => {
  const { m } = ready(), chart = C.createChart(), { v, calls } = view(m, { scope: 'stocks' });
  chart.update(v);
  const svg = find(chart.root, (n) => n.tagName === 'svg');
  svg.fire('keydown', { key: 'ArrowRight' });
  svg.fire('keydown', { key: 'ArrowRight' });
  svg.fire('keydown', { key: 'Enter' });
  assert.equal(calls.at(-1)[0], 'pick');
  assert.ok(calls.at(-1)[1].id, 'a point was picked');
  assert.match(find(chart.root, (n) => n.attrs.role === 'status' && n.attrs['aria-live'] === 'polite').textContent, /Return vs market/);
  chart.update({ ...v, focus: 'HDFCBANK', focusRec: m.byId.get('stock:HDFCBANK') });
  svg.fire('keydown', { key: 'Escape' });
  assert.equal(calls.at(-1)[0], 'clear');
});
test('labels are deliberate: few for dense stocks, every sector asks for one, the focus is forced', () => {
  const pts = Array.from({ length: 400 }, (_, i) => ({ id: 'S' + i, kind: 'stock', X: (i % 40) - 20, Y: ((i * 7) % 40) / 20 - 1 }));
  const L = { scope: 'stocks', points: pts, xHalf: 20, yHalf: 1 };
  const plan = C.labelPlan(L, { focus: 'S3' });
  assert.ok(plan.length <= 18); assert.equal(plan[0].p.id, 'S3'); assert.equal(plan[0].must, true);
  const sec = C.labelPlan({ scope: 'sectors', points: pts.slice(0, 12), xHalf: 20, yHalf: 1 }, { focus: 'S5' });
  assert.equal(sec.length, 12); assert.equal(sec[0].p.id, 'S5');
});
test('positions are descriptive words, with level and zero handled', () => {
  assert.equal(C.position(1, 1), 'Ahead of the market, R above 0');
  assert.equal(C.position(-1, -0.2), 'Behind the market, R below 0');
  assert.equal(C.position(0, 0), 'Level with the market, R at 0');
  assert.equal(C.position(null, 1), '');
});
