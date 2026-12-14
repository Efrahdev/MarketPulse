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
const RK = await import(new URL('rs-rank.js', JS)); // the routing code reads its sort and pin limits from here

// ---------------------------------------------------------------- fixtures
const FREEZE = '2026-12-11';
const COLUMNS = ['L', 'R', 'l_state', 'r_state', 'sector', 'eligible', 'l_reason', 'r_reason', 'category', 'r_diagnostic', 'r_episodes', 'x5', 'x20'];
const STATES = ['positive', 'not_positive', 'unknown', 'ineligible'];
const X5 = COLUMNS.indexOf('x5'), X20 = COLUMNS.indexOf('x20');
// cell: [L, R, lState, rState, sector, eligible, lReason, rReason, cat, rDiag, episodes, x5, x20]
const cell = (R, rState = R > 0 ? 0 : 1, sector = 'sector:banks', eligible = true, diag = null, ep = 9, x5 = 0.1, x20 = 0.1) => [0.2, R, 0, rState, sector, eligible, null, rState >= 2 ? 0 : null, 0, diag, ep, x5, x20];
// RS 5 / 20 sessions (%) published on the Atlas map: both chart axes come from one Atlas run (tracker item 14)
const withX = (c, x5, x20) => { c[X5] = x5; c[X20] = x20; return c; };
function atlas({ session = FREEZE, reference = 'verified', cells, points, sectors } = {}) {
  return {
    contract: 'MarketPulse.atlas/1', model: { version: 'atlas-v1' }, source: { fingerprint: 'fp1' }, published_at: '2026-12-11T19:00:00+05:30',
    baseline: 0, freezes: [{ session, effective: null, reference, evidence: 'reconstructed' }],
    sectors: sectors || [{ id: 'sector:banks', name: 'Banks' }, { id: 'sector:oil-gas-consumable-fuels', name: 'Oil, Gas & Consumable Fuels' }],
    stocks: [], columns: COLUMNS, states: STATES, reasons: ['too few loss episodes'], categories: ['peer'],
    cells: cells || {
      HDFCBANK: [withX(cell(0.42), 1.25, 3.5)], ICICIBANK: [withX(cell(-0.18), 0, -2.0)], AXISBANK: [withX(cell(0), null, 0.75)],
      KOTAKBANK: [withX(cell(null, 2, 'sector:banks', true, 0.9), 0.4, 0.2)], SBIN: [withX(cell(0.3, 0, 'sector:banks', false), 2, 2)],
      RELIANCE: [withX(cell(0.11, 0, 'sector:oil-gas-consumable-fuels'), -0.6, 1.1)], ONGC: [withX(cell(-0.5, 1, 'sector:oil-gas-consumable-fuels'), 0.9, -4.2)],
    },
    sector_points: points || {
      'sector:banks': [{ L: 0.2, R: 0.12, q: 'x', mix: {}, elig: 4, inel: 1, lk: 4, rk: 3, pk: 3, x5: 0.85, x5k: 4, x20: 1.8, x20k: 4 }],
      'sector:oil-gas-consumable-fuels': [{ L: 0.1, R: -0.19, q: 'x', mix: {}, elig: 2, inel: 0, lk: 2, rk: 2, pk: 2, x5: 0.05, x5k: 2, x20: -0.7, x20k: 2 }],
    },
    ranges: { sectors: { x: 0.5, y: 0.5 }, stocks: { x: 1, y: 1 } },
  };
}
const stock = (sector, rs5, rs20, industry = 'Private Banks') => ({ sector, industry, rs5_pct: rs5, rs20_pct: rs20, bucket: null });
const SNAP = 41;
function reply({ session = FREEZE, provisional = false, served = 'daily', requested = FREEZE, stocks, groups, snapshot = SNAP, meta = {} } = {}) {
  return {
    clock: { requested: 'daily', served, generation_session: session, provisional, reason: null }, requested_date: requested,
    meta: { snapshot_id: snapshot, clock: served, session, as_of: session + 'T15:30:00+05:30', provisional, replayed: false, model_version: 'rot-v9', ...meta },
    session,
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
// the Atlas status (GET /api/rotation/atlas/status → atlas) for the fixture map, naming the daily snapshot it was built for
function status({ session = FREEZE, snapshot = SNAP, state = 'ready', map = atlas(), target } = {}) {
  return { state, model_version: map.model.version, source_fingerprint: map.source.fingerprint, published_at: map.published_at,
    target: target === undefined ? { session, daily_generation: 3, warmstart: null, daily_snapshot_id: snapshot } : target };
}
const evOf = (R = reply(), st = status()) => ({ status: { data: st }, ws: { data: R } });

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
test('both axes come from one Atlas run: sector X and R are the map\'s own sector point, never the Rotation workspace', () => {
  const { m, R, P } = ready();
  for (const [id, [pt]] of Object.entries(P.sector_points)) {
    const rec = m.byId.get('sector:' + id);
    assert.equal(rec.x[20], pt.x20, id + ' X20');
    assert.equal(rec.x[5], pt.x5, id + ' X5');
    assert.equal(rec.R, pt.R, id + ' R');
  }
  // the Rotation workspace's own sector RS and the old radar's acceleration (y) are never an axis
  R.workspace.groups.sector[0].x = 99; R.workspace.groups.sector[0].rs5 = 99; R.workspace.groups.sector[0].y = 99;
  const again = M.build(P, R).byId.get('sector:sector:banks');
  assert.deepEqual([again.x[5], again.x[20]], [0.85, 1.8]);
});
test('stock points carry the Atlas cell x5 / x20 and R for the same symbol at the freeze, never the workspace RS', () => {
  const { m } = ready();
  const h = m.byId.get('stock:HDFCBANK');
  assert.deepEqual([h.x[5], h.x[20], h.R, h.rState], [1.25, 3.5, 0.42, 'positive']);
  const o = m.byId.get('stock:ONGC');
  assert.deepEqual([o.x[5], o.x[20], o.R, o.rState, o.sector], [0.9, -4.2, -0.5, 'not_positive', 'sector:oil-gas-consumable-fuels']);
  const R = reply(); R.workspace.stocks.HDFCBANK.rs20_pct = 77; R.workspace.stocks.HDFCBANK.rs5_pct = 77;
  assert.deepEqual(M.build(atlas(), R).byId.get('stock:HDFCBANK').x, { 5: 1.25, 20: 3.5 });
});
test('a map without the x5 / x20 columns is refused, not drawn from another source', () => {
  const P = atlas(); P.columns = COLUMNS.filter((c) => c !== 'x5' && c !== 'x20');
  assert.match(M.checkAtlas(P), /lacks the columns x5, x20/);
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
  for (let i = 0; i < 300; i++) { R.workspace.stocks['FILL' + i] = stock('Banks', 0.1, 0.1); P.cells['FILL' + i] = [withX(cell(0.05), 0.1, ((i % 41) - 20) / 4)]; }
  P.cells.HDFCBANK[0][X20] = 400;
  const L = M.layer(M.build(P, R), 'stocks', 20);
  const p = L.points.find((q) => q.id === 'HDFCBANK');
  assert.ok(p && p.out); assert.equal(L.beyond, 1);
  assert.equal(p.X, 400, 'the true value is kept for the reading');
});

// ---------------------------------------------------------------- one session, failing closed
test('the workspace is requested for the Atlas freeze on the completed daily clock, prepared only', () => {
  const f = M.freezeOf(atlas());
  assert.equal(M.workspaceUrl(f), '/api/rotation/workspace?clock=daily&date=2026-12-11&prepared=1');
  const g = M.gate({ atlas: { kind: 'map', map: atlas() }, picked: null, ev: {} });
  assert.equal(g.state, 'loading'); assert.match(g.text, /which daily data/);
  assert.equal(M.gate({ atlas: { kind: 'map', map: atlas() }, picked: null, ev: { status: { data: status() } } }).state, 'loading');
  assert.equal(M.gate({ atlas: { kind: 'map', map: atlas() }, picked: null, ev: evOf() }).state, 'ready');
});
test('finding 1: both axes must name the same daily snapshot, not just the same date', () => {
  const map = { kind: 'map', map: atlas() };
  // a same-day correction: Rotation wrote snapshot 42 for the same session, the map was built for 41
  let g = M.gate({ atlas: map, picked: null, ev: evOf(reply({ snapshot: 42 })) });
  assert.equal(g.state, 'refused'); assert.match(g.text, /\(42\) is not the one the Atlas map was built for \(41\)/);
  // and the other way round: the map was rebuilt for 42 but the workspace in hand is 41
  g = M.gate({ atlas: map, picked: null, ev: evOf(reply(), status({ snapshot: 42 })) });
  assert.equal(g.state, 'refused');
  // a status that does not name the daily snapshot (older server) cannot be paired, and retrying cannot help
  const none = M.checkStatus(status({ snapshot: null }), atlas());
  assert.match(none.refused, /does not name the daily Rotation snapshot/); assert.equal(none.final, true);
  assert.equal(M.checkStatus(status({ target: null }), atlas()).final, true);
  assert.equal(M.checkStatus(status({ snapshot: '41' }), atlas()).final, true, 'a string id is not an id');
  // a status for another map than the one in hand (a newer publication between the two reads), or not ready
  const other = status(); other.published_at = '2026-12-11T20:00:00+05:30';
  assert.equal(M.checkStatus(other, atlas()).final, false);
  assert.match(M.gate({ atlas: map, picked: null, ev: evOf(reply(), other) }).text, /different map/);
  assert.match(M.gate({ atlas: map, picked: null, ev: evOf(reply(), status({ state: 'pending' })) }).text, /being built/);
  assert.match(M.gate({ atlas: map, picked: null, ev: evOf(reply(), status({ session: '2026-12-10' })) }).text, /status names daily data for 2026-12-10/);
  // the two sides' fingerprints are never compared with each other: a different Rotation model changes nothing
  assert.equal(M.gate({ atlas: map, picked: null, ev: evOf(reply({ meta: { model_version: 'other' } })) }).state, 'ready');
  // the evidence key changes with the snapshot, so a model is never reused across a correction
  assert.notEqual(M.evidenceKey(atlas(), { daily_snapshot_id: 41 }), M.evidenceKey(atlas(), { daily_snapshot_id: 42 }));
  // a superseded pair is refused at once with its reason
  assert.match(M.gate({ atlas: map, picked: null, ev: { ...evOf(), superseded: 'The daily Rotation data changed' } }).text, /daily Rotation data changed/);
});
test('finding 2: every clock, date, provisional and snapshot marker must be present and typed; none defaults', () => {
  const map = { kind: 'map', map: atlas() };
  const drop = (f) => { const R = reply(); f(R); return R; };
  const cases = [
    [reply({ session: '2026-12-10', requested: FREEZE }), /2026-12-10, not for the Atlas freeze 2026-12-11/],
    [reply({ provisional: true }), /provisional/],
    [reply({ served: 'intraday' }), /intraday clock/],
    [reply({ requested: '2026-12-09' }), /request for 2026-12-09/],
    [drop((R) => { delete R.clock; }), /clock markers/],
    [drop((R) => { delete R.clock.served; }), /clock markers/],
    [drop((R) => { delete R.clock.provisional; }), /clock markers/],
    [drop((R) => { R.clock.provisional = 'false'; }), /clock markers/],
    [drop((R) => { delete R.requested_date; }), /does not echo the date/],
    [drop((R) => { delete R.meta; }), /snapshot markers/],
    [drop((R) => { delete R.meta.provisional; }), /snapshot markers/],
    [drop((R) => { delete R.meta.snapshot_id; }), /snapshot markers/],
    [drop((R) => { delete R.workspace.row.provisional; }), /row markers/],
    [drop((R) => { R.meta.session = '2026-12-10'; }), /snapshot is for 2026-12-10/],
  ];
  for (const [R, re] of cases) {
    const g = M.gate({ atlas: map, picked: null, ev: evOf(R) });
    assert.equal(g.state, 'refused', String(re)); assert.match(g.text, re);
  }
});
test('finding 2: eligibility must be a real boolean, stock and sector identities must be qualified, support coherent', () => {
  const P = atlas();
  P.cells.HDFCBANK[0][5] = 'false';                 // a string, not false: never read as eligible or ineligible
  P.cells.ICICIBANK[0][4] = 'sector:unknown';       // a sector the map does not list
  const R = reply();
  delete R.workspace.stocks.RELIANCE.sector;        // a stock with no sector in the Rotation reply
  const m = M.build(P, R), why = (s) => m.byId.get('stock:' + s).why;
  assert.equal(why('HDFCBANK'), 'bad_eligibility');
  assert.equal(why('ICICIBANK'), 'unknown_sector');
  assert.equal(why('RELIANCE'), 'no_sector');
  assert.equal(why('AXISBANK'), null, 'a qualified member still plots');
  // zero supported members with a finite R, or more supported than eligible, is not coherent support
  for (const pt of [{ rk: 0, elig: 4 }, { rk: 5, elig: 4 }, { rk: null, elig: 4 }, { rk: 2, elig: '4' }]) {
    const Q = atlas(); Object.assign(Q.sector_points['sector:banks'][0], pt);
    assert.equal(M.build(Q, reply()).byId.get('sector:sector:banks').why, 'no_support', JSON.stringify(pt));
  }
  // a row whose name does not give its id, a malformed thin flag, or no valid member
  const bad = (g) => { const Rx = reply(); Object.assign(Rx.workspace.groups.sector[0], g); return M.build(atlas(), Rx).byId.get('sector:sector:banks').why; };
  assert.equal(bad({ name: 'Bank' }), 'bad_identity');
  assert.equal(bad({ thin: 'no' }), 'bad_flags');
  assert.equal(bad({ valid: 0 }), 'thin');
  assert.equal(bad({ valid: '5' }), 'bad_flags');
  // a gate state index outside the published list
  const S = atlas(); S.cells.AXISBANK[0][3] = 9;
  assert.equal(M.build(S, reply()).byId.get('stock:AXISBANK').why, 'bad_state');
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
  const g = M.gate({ atlas: map, picked: '2026-12-05', ev: {} });
  assert.equal(g.state, 'refused'); assert.match(g.text, /latest completed session, 2026-12-11.*2026-12-05/);
  assert.equal(M.gate({ atlas: map, picked: FREEZE, ev: evOf() }).state, 'ready');
  assert.equal(M.gate({ atlas: map, picked: null, ev: evOf() }).state, 'ready');
});
test('Windows acceptance 14 Dec: the dashboard on its newest stored day, later than the freeze, shows the latest freeze like today', () => {
  const map = { kind: 'map', map: atlas() };
  // staging copy: data through 2026-12-14, Atlas freeze 2026-12-11; the dashboard lands on its newest day
  let g = M.gate({ atlas: map, picked: '2026-12-14', newest: '2026-12-14', ev: evOf() });
  assert.equal(g.state, 'ready'); assert.equal(g.lead, '2026-12-14'); assert.equal(g.freeze.session, FREEZE);
  assert.equal(M.gate({ atlas: map, picked: FREEZE, newest: '2026-12-14', ev: evOf() }).lead, null, 'the freeze day itself needs no note');
  assert.equal(M.gate({ atlas: map, picked: null, newest: '2026-12-14', ev: evOf() }).lead, null);
  // an older day chosen on purpose is still refused, and says which date to jump to
  g = M.gate({ atlas: map, picked: '2026-12-10', newest: '2026-12-14', ev: evOf() });
  assert.equal(g.state, 'refused'); assert.equal(g.mismatch, '2026-12-10'); assert.equal(g.freeze.session, FREEZE);
  // a newest day earlier than the freeze would be look-ahead: refused
  assert.equal(M.gate({ atlas: map, picked: '2026-12-10', newest: '2026-12-10', ev: evOf() }).state, 'refused');
  // no list of days (or an unknown one): the old rule stands
  assert.equal(M.gate({ atlas: map, picked: '2026-12-14', ev: evOf() }).state, 'refused');
  // the rest of the evidence checks still apply on the newest day
  assert.equal(M.gate({ atlas: map, picked: '2026-12-14', newest: '2026-12-14', ev: evOf(reply({ snapshot: 42 })) }).state, 'refused');
  assert.equal(M.gate({ atlas: map, picked: '2026-12-14', newest: '2026-12-14', ev: { ...evOf(), superseded: 'withdrawn' } }).state, 'refused');
});
test('a new freeze moves both axes together: a new workspace address, and the old reply is refused', () => {
  const next = { kind: 'map', map: atlas({ session: '2026-12-12' }) };
  const g = M.gate({ atlas: next, picked: null, ev: {} });
  assert.equal(g.url, '/api/rotation/workspace?clock=daily&date=2026-12-12&prepared=1');
  assert.equal(M.gate({ atlas: next, picked: null, ev: evOf(reply(), status({ session: '2026-12-12', map: atlas({ session: '2026-12-12' }) })) }).state, 'refused');
});
test('Rotation not yet published is unavailable, not empty; not yet prepared is waiting, not built on the request', () => {
  const map = { kind: 'map', map: atlas() };
  let g = M.gate({ atlas: map, picked: null, ev: { status: { data: status() }, ws: { error: { status: 503 } } } });
  assert.equal(g.state, 'refused'); assert.match(g.text, /X is unavailable/);
  g = M.gate({ atlas: map, picked: null, ev: { status: { data: status() }, ws: { pending: true } } });
  assert.equal(g.state, 'loading'); assert.match(g.text, /still preparing/);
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
test('Windows acceptance 14 Dec: the newest stored day and the jump use the dashboard day picker, never the card clock', () => {
  const src = cut(rot, '/** The newest stored dashboard day', '/** Stocks with a group in focus');
  assert.doesNotMatch(src, /rvState|clk|set\(/, 'no chart or card state is touched');
  const sel = { value: 'live|2026-12-14', events: [], dispatchEvent(e) { this.events.push([e.type, this.value]); } };
  const st = { meta: { days: [{ dataset: 'live', date: '2026-12-14' }, { dataset: 'demo', date: '2026-12-20' }, { dataset: 'live', date: '2026-12-11' }, { dataset: 'eod', date: '2026-12-11' }] } };
  globalThis.Event ||= class { constructor(t) { this.type = t; } };
  const mk = new Function('state', 'document', src + ';return { newestDay, jumpTo };');
  const { newestDay, jumpTo } = mk(st, { getElementById: (id) => (id === 'daySel' ? sel : null) });
  assert.equal(newestDay(), '2026-12-14', 'demo data is never the newest day');
  const j = jumpTo('2026-12-11');
  assert.equal(j.session, '2026-12-11');
  j.go();
  assert.deepEqual(sel.events, [['change', 'live|2026-12-11']], 'the picker is moved and its own change handler loads the day');
  assert.equal(jumpTo('2026-12-05'), null, 'no stored day, no jump');
  assert.equal(mk({ meta: { days: [] } }, { getElementById: () => sel }).newestDay(), null);
});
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
  const fn = (...a) => new Function('cleanSort', 'MAX_PINS', 'state', 'store', 'linkTo', 'history', 'hooks',
    cut(rot, 'const CLOCKS = [', '\n// ---------------------------------------------------------------- formatting') +
    cut(rot, 'const RV0 = ', '\n/** The date the dashboard').replaceAll('export function', 'function') + ';return {routeRotation, rvState};')(RK.cleanSort, RK.MAX_PINS, ...a);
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

test('Back and Forward: an address names the whole tab state, so a key it leaves out returns to its default', () => {
  const fn = (...a) => new Function('cleanSort', 'MAX_PINS', 'state', 'store', 'linkTo', 'history', 'hooks',
    cut(rot, 'const CLOCKS = [', '\n// ---------------------------------------------------------------- formatting') +
    cut(rot, 'const RV0 = ', '\n/** The date the dashboard').replaceAll('export function', 'function') + ';return {routeRotation, rvState};')(RK.cleanSort, RK.MAX_PINS, ...a);
  const st = {}, x = fn(st, { get: () => ({}), set: () => {} }, () => '#', { replaceState() {} }, { render() {} });
  const go = (hash) => { x.routeRotation(new URLSearchParams(hash)); return { ...st.rv }; };
  const a = go('sc=stocks&g=sector:banks&sym=HDFCBANK&hz=5');
  const b = go('sc=sectors&g=sector:it');
  assert.equal(b.sym, null, 'Forward to an address without a stock clears the stock');
  assert.equal(b.hz, 20, 'and the horizon returns to its default');
  const back = go('sc=stocks&g=sector:banks&sym=HDFCBANK&hz=5');
  for (const k of ['sc', 'sel', 'sym', 'hz', 'lvl', 'clk']) assert.equal(back[k], a[k], 'Back restores ' + k);
  // the old Rotation links still land, in the same session, one after another
  assert.equal(go('v=candidates&sym=bhel').sym, 'BHEL');
  assert.deepEqual((({ sc, sel, sym }) => ({ sc, sel, sym }))(go('v=explorer&sec=sector:banks')), { sc: 'stocks', sel: 'sector:banks', sym: null });
  // a bare #rotation (only the tab) keeps the state the user had
  const before = go('sc=stocks&g=sector:banks&sym=AXISBANK');
  assert.deepEqual(go(''), before);
});

test('explore and show group: a focused stock outside the new group is cleared; one inside it is kept', () => {
  const body = cut(rot, '/** Stocks with a group in focus', '\n// ---------------------------------------------------------------- the Leadership');
  const fn = new Function('rvState', 'RS', 'members', 'set', body + ';return {groupFocus, explore};');
  const model = M.build(atlas(), reply());
  let r = { sc: 'stocks', sel: 'sector:banks', sym: 'HDFCBANK' };
  const patches = [];
  const x = fn(() => r, { model }, M.members, (p) => { patches.push(p); Object.assign(r, p); });
  x.explore({ id: 'sector:banks' });
  assert.equal(r.sym, 'HDFCBANK', 'a member of the explored group stays in focus');
  x.explore({ id: 'sector:it' });
  assert.deepEqual(patches.at(-1), { sc: 'stocks', sel: 'sector:it', sym: null }, 'a stock outside the explored group is cleared');
  r = { sc: 'sectors', sel: null, sym: 'TCS' };
  const y = fn(() => r, { model: null }, M.members, (p) => Object.assign(r, p));
  y.explore({ id: 'sector:it' });
  assert.equal(r.sym, null, 'with no drawn reading membership cannot be checked, so the stock is cleared');
});

// ---------------------------------------------------------------- finding 3: the chart's two questions, no timer of its own
import { createEvidence } from '../src/market_pulse/web/static/legacy/js/rs-evidence.js';
function harness({ st = status(), ws = reply() } = {}) {
  const calls = [], pending = [];
  const server = { st, ws, mode: 'answer' };
  const fetchJson = (url) => {
    calls.push(url);
    if (server.mode === 'hold') return new Promise((res, rej) => pending.push({ url, res, rej }));
    if (url.startsWith('/api/rotation/atlas/status')) return Promise.resolve({ atlas: server.st });
    if (server.ws === 'pending') { const e = new Error('503'); e.status = 503; e.data = { prepared: false }; return Promise.reject(e); }
    if (server.ws === 'down') return Promise.reject(Object.assign(new Error('network'), { status: 0 }));
    return Promise.resolve(server.ws);
  };
  let renders = 0;
  const ev = createEvidence({ fetchJson, onChange: () => { renders++; } });
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const state = (P) => M.gate({ atlas: { kind: 'map', map: P }, picked: null, ev: ev.view() });
  return { ev, calls, pending, server, flush, state, renders: () => renders };
}
test('finding 3: a settled pair asks nothing more on the status tick; intraday stream events never touch it', async () => {
  const P = atlas(), H = harness();
  H.ev.setMap(P); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'ready');
  assert.deepEqual(H.calls, ['/api/rotation/atlas/status', '/api/rotation/workspace?clock=daily&date=2026-12-11&prepared=1']);
  for (let i = 0; i < 20; i++) H.ev.tick();
  // the Rotation stream fires for every publication; intraday ones carry the same daily snapshot, so nothing moves
  for (let i = 0; i < 20; i++) H.ev.daily({ daily: { snapshot_id: 41 }, intraday: { snapshot_id: 900 + i } });
  await H.flush();
  assert.equal(H.calls.length, 2, 'no request after the pair settled: no retry loop, no eviction by intraday');
  assert.equal(H.state(P).state, 'ready');
  const src = readFileSync(new URL('../src/market_pulse/web/static/legacy/js/rs-evidence.js', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /setTimeout|setInterval/, 'the evidence controller has no timer of its own');
  assert.doesNotMatch(cut(rot, 'export function chartView', '\n  return {'), /setTimeout|setInterval|load\(/, 'the chart path has no timer and no shared-cache load');
});
test('finding 3: same-day correction withdraws the chart at once, then rebinds to the new snapshot only when both agree', async () => {
  const P = atlas(), H = harness();
  H.ev.setMap(P); await H.flush(); await H.flush();
  // Rotation writes a corrected daily row (42); the map is being retargeted (status pending)
  H.server.st = status({ state: 'pending' }); H.server.ws = reply({ snapshot: 42 });
  H.ev.daily({ daily: { snapshot_id: 42 } }); await H.flush();
  let g = H.state(P); assert.equal(g.state, 'refused'); assert.match(g.text, /being built/);
  assert.equal(H.ev.stats().superseded, 1);
  // the server has the new map target (same map bytes, new snapshot); the next tick pairs 42 with 42
  H.server.st = status({ snapshot: 42 });
  H.ev.tick(); await H.flush(); await H.flush();
  g = H.state(P); assert.equal(g.state, 'ready'); assert.match(g.key, /\|42$/);
});
test('finding 3: a reply to a question asked before a newer event is discarded, never paired', async () => {
  const P = atlas(), H = harness();
  H.server.mode = 'hold';
  H.ev.setMap(P); await H.flush();
  assert.equal(H.pending.length, 1);
  // while the status question is out, the daily snapshot moves twice
  H.ev.daily({ daily: { snapshot_id: 42 } });
  H.pending.shift().res({ atlas: status() }); await H.flush(); await H.flush();
  assert.equal(H.ev.stats().discarded, 1, 'the late status answer is discarded');
  assert.equal(H.state(P).state, 'loading');
  // the re-asked status (for 42) and its workspace complete
  H.pending.shift().res({ atlas: status({ snapshot: 42 }) }); await H.flush();
  H.ev.daily({ daily: { snapshot_id: 43 } });   // a newer correction while the workspace question is out
  H.pending.shift().res(reply({ snapshot: 42 })); await H.flush(); await H.flush();
  assert.equal(H.ev.stats().discarded, 2, 'the late workspace answer is discarded too');
  assert.notEqual(H.state(P).state, 'ready');
});
test('finding 3: not prepared waits and asks on the next tick; a network failure recovers; a contract fault is not retried', async () => {
  const P = atlas(), H = harness({ ws: 'pending' });
  H.ev.setMap(P); await H.flush(); await H.flush();
  assert.match(H.state(P).text, /still preparing/);
  H.server.ws = 'down'; H.ev.tick(); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'refused');
  H.server.ws = reply(); H.ev.tick(); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'ready', 'recovers on the existing tick');
  // an older server whose status names no daily snapshot: refused and final, not asked again on ticks
  const Q = atlas({ session: '2026-12-12' }), K = harness({ st: status({ snapshot: null, session: '2026-12-12', map: Q }) });
  K.ev.setMap(Q); await K.flush();
  const n = K.calls.length;
  for (let i = 0; i < 10; i++) K.ev.tick();
  await K.flush();
  assert.equal(K.calls.length, n); assert.equal(K.ev.stats().final, true);
  // a workspace whose snapshot is not the target is a moment between publications: asked again on the tick
  const W = harness({ ws: reply({ snapshot: 40 }) });
  W.ev.setMap(P); await W.flush(); await W.flush();
  assert.equal(W.state(P).state, 'refused');
  W.server.ws = reply(); W.ev.tick(); await W.flush(); await W.flush();
  assert.equal(W.state(P).state, 'ready');
});

test('MPZ 3c59be3 re-review: after the stream announces 42, a self-consistent old pair for 41 never shows again', async () => {
  const P = atlas(), H = harness();
  H.ev.setMap(P); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'ready');
  assert.match(H.state(P).key, /\|41$/);
  // the Rotation stream announces daily snapshot 42; the chart is withdrawn at once
  H.ev.daily({ daily: { snapshot_id: 42 } }); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'refused');
  assert.equal(H.ev.stats().latest, 42);
  // the server still answers a mutually consistent old pair (status and workspace both 41) on every tick
  for (let i = 0; i < 5; i++) { H.ev.tick(); await H.flush(); await H.flush(); }
  const g = H.state(P);
  assert.equal(g.state, 'refused', 'the old pair must not settle and display again');
  assert.match(g.text, /withdrawn until the Atlas map for the new data/);
  assert.ok(!H.calls.slice(2).some((u) => u.startsWith('/api/rotation/workspace')), 'an old status is not followed by a workspace request');
  // repeated stream events for 42 neither count as new corrections nor unlock the old pair
  H.ev.daily({ daily: { snapshot_id: 42 } }); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'refused');
  // the status target moves to 42 but the workspace is still the 41 row: still refused
  H.server.st = status({ snapshot: 42 }); H.ev.tick(); await H.flush(); await H.flush();
  assert.notEqual(H.state(P).state, 'ready');
  // both name 42: the chart returns, bound to 42
  H.server.ws = reply({ snapshot: 42 }); H.ev.tick(); await H.flush(); await H.flush();
  const done = H.state(P);
  assert.equal(done.state, 'ready'); assert.match(done.key, /\|42$/);
  assert.equal(H.ev.stats().bound, 42);
});
test('MPZ 3c59be3 re-review: a snapshot announced before the map arrives is kept, so an old pair cannot settle first', async () => {
  const P = atlas(), H = harness();
  H.ev.daily({ daily: { snapshot_id: 42 } });          // the stream speaks first; no map yet
  H.ev.setMap(P); await H.flush(); await H.flush();    // the server still has the 41 pair
  assert.notEqual(H.state(P).state, 'ready');
  H.server.st = status({ snapshot: 42 }); H.server.ws = reply({ snapshot: 42 });
  H.ev.tick(); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'ready'); assert.match(H.state(P).key, /\|42$/);
  // a new map that still targets 41 (republished old map) is not shown either
  const Q = { ...atlas(), published_at: '2026-12-11T20:00:00+05:30' }, K = harness({ st: status({ map: Q }) });
  K.ev.daily({ daily: { snapshot_id: 42 } }); K.ev.setMap(Q); await K.flush(); await K.flush();
  assert.notEqual(K.state(Q).state, 'ready');
});

test('MPZ 96edd2b final review: a stream report with no published daily snapshot withdraws the chart at once', async () => {
  const P = atlas(), H = harness();
  H.ev.setMap(P); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'ready');
  const asked = H.calls.length, drawn = H.renders();
  H.ev.daily({});                                     // the engine restarted: the stream reconnects with no daily bundle
  const g = H.state(P);                               // synchronously, before any reply
  assert.equal(g.state, 'refused');
  assert.match(g.text, /no published daily data/);
  assert.equal(H.ev.stats().latest, 'none'); assert.equal(H.ev.stats().superseded, 1);
  assert.equal(H.renders(), drawn + 1, 'one redraw for the withdrawal');
  // repeated unresolved reports, in either shape, and status ticks ask nothing and redraw nothing
  for (let i = 0; i < 10; i++) { H.ev.daily({}); H.ev.daily({ daily: { snapshot_id: null } }); H.ev.daily({ daily: {} }); H.ev.tick(); }
  await H.flush(); await H.flush();
  assert.equal(H.calls.length, asked, 'no request while no daily snapshot is published');
  assert.equal(H.renders(), drawn + 1);
  assert.equal(H.state(P).state, 'refused');
  // a map shown meanwhile is refused too, without asking
  const Q = { ...atlas(), published_at: '2026-12-11T20:00:00+05:30' };
  H.ev.setMap(Q); await H.flush();
  assert.equal(H.calls.length, asked); assert.match(H.state(Q).text, /no published daily data/);
});
test('MPZ 96edd2b final review: replies asked before the unpublished report are discarded, never shown', async () => {
  const P = atlas(), H = harness();
  H.server.mode = 'hold';
  H.ev.setMap(P); await H.flush();
  H.pending.shift().res({ atlas: status() }); await H.flush(); await H.flush();   // status 41 accepted, workspace asked
  assert.equal(H.pending.length, 1);
  H.ev.daily({});                                                                 // restart reported mid-question
  H.pending.shift().res(reply()); await H.flush(); await H.flush();              // the delayed 41 workspace arrives
  assert.equal(H.ev.stats().discarded, 1);
  assert.equal(H.state(P).state, 'refused');
  // a stale pair asked before a newer snapshot, answered after the restart report: also discarded
  const K = harness(); K.ev.setMap(P); await K.flush(); await K.flush();
  K.server.mode = 'hold'; K.ev.daily({ daily: { snapshot_id: 42 } }); await K.flush();
  assert.equal(K.pending.length, 1);
  K.ev.daily({});
  K.pending.shift().res({ atlas: status({ snapshot: 42 }) }); await K.flush(); await K.flush();
  assert.equal(K.pending.length, 0, 'the late status is not followed by a workspace request');
  assert.equal(K.state(P).state, 'refused');
});
test('MPZ 96edd2b final review: recovery only after a valid publication that the pair matches', async () => {
  const P = atlas(), H = harness();
  H.ev.setMap(P); await H.flush(); await H.flush();
  H.ev.daily({}); await H.flush();
  // the engine publishes again; the stream names 43 while the server still holds the 41 pair: still refused
  H.ev.daily({ daily: { snapshot_id: 43 } }); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'refused');
  assert.equal(H.ev.stats().latest, 43);
  // the Atlas status and workspace for 43 arrive: shown on the next tick, bound to 43
  H.server.st = status({ snapshot: 43 }); H.server.ws = reply({ snapshot: 43 });
  H.ev.tick(); await H.flush(); await H.flush();
  assert.equal(H.state(P).state, 'ready'); assert.match(H.state(P).key, /\|43$/);
  // the same snapshot republished after a restart (41 again) recovers at once on the stream event, no tick needed
  const K = harness(); K.ev.setMap(P); await K.flush(); await K.flush();
  K.ev.daily({}); await K.flush();
  K.ev.daily({ daily: { snapshot_id: 41 } }); await K.flush(); await K.flush();
  assert.equal(K.state(P).state, 'ready'); assert.match(K.state(P).key, /\|41$/);
});
test('MPZ 96edd2b final review: a repeated announcement never discards the question in flight', async () => {
  const P = atlas(), H = harness();
  H.ev.setMap(P); await H.flush(); await H.flush();
  H.server.mode = 'hold';
  H.ev.daily({ daily: { snapshot_id: 42 } }); await H.flush();
  assert.equal(H.pending.length, 1);
  for (let i = 0; i < 5; i++) H.ev.daily({ daily: { snapshot_id: 42 } });       // repeats while the status is out
  assert.equal(H.pending.length, 1, 'no extra request while one is in flight');
  H.pending.shift().res({ atlas: status({ snapshot: 42 }) }); await H.flush(); await H.flush();
  assert.equal(H.ev.stats().discarded, 0, 'the in-flight answer is used, not discarded');
  H.pending.shift().res(reply({ snapshot: 42 })); await H.flush(); await H.flush();
  // the repeats coalesce into one more question after the flight, which confirms the same pair
  while (H.pending.length) { const q = H.pending.shift(); q.res(q.url.includes('/status') ? { atlas: status({ snapshot: 42 }) } : reply({ snapshot: 42 })); await H.flush(); await H.flush(); }
  assert.equal(H.state(P).state, 'ready'); assert.match(H.state(P).key, /\|42$/);
});

// ---------------------------------------------------------------- the chart, in a small document stand-in
function fakeDocument() {
  class Node {
    constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.style = {}; this.dataset = {}; this.listeners = {}; this.parentNode = null; this._text = ''; this.hidden = false;
      const self = this; this.classList = { set: new Set(), add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); }, toggle(c, on) { if (on === undefined ? !this.set.has(c) : on) this.set.add(c); else this.set.delete(c); }, contains(c) { return this.set.has(c); } }; void self; }
    append(...k) { for (const c of k) { const n = c === null || typeof c !== 'object' ? Object.assign(new Node('#text'), { _text: String(c) }) : c; n.parentNode?.removeChild(n); n.parentNode = this; this.children.push(n); } }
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
test('Windows acceptance 14 Dec: the provenance carries the session as a machine date, names a newer dashboard date, and a refusal offers the jump', () => {
  const { m } = ready(), chart = C.createChart(), { v } = view(m);
  chart.update(v);
  const t = find(chart.root, (n) => n.tagName === 'time');
  assert.equal(t.attrs.datetime, FREEZE, 'the displayed date is tied to the ISO session');
  assert.ok(!find(chart.root, (n) => n.classList.contains('rs-lead')), 'no note when the dashboard is on the freeze day or today');
  assert.ok(!/null/.test(chart.root.textContent));
  chart.update({ ...v, gate: { ...v.gate, lead: '2026-12-14' } });
  assert.match(find(chart.root, (n) => n.classList.contains('rs-lead')).textContent, /dashboard is on .*14 Dec.* no Atlas freeze yet/);
  let jumped = 0;
  chart.update({ ...v, model: null, gate: { state: 'refused', mismatch: '2026-12-10', text: 'The chart is published only for the latest completed session, 2026-12-11.' }, jump: { session: FREEZE, go: () => jumped++ } });
  const b = find(chart.root, (n) => n.classList.contains('rs-jump'));
  assert.match(b.textContent, /Show .*11 Dec/);
  b.fire('click'); assert.equal(jumped, 1);
  assert.ok(!/null/.test(chart.root.textContent), 'an absent note is left out, never written as "null" (Windows Chrome, 704c969)');
  chart.update({ ...v, model: null, gate: { state: 'refused', text: 'other' }, jump: null });
  assert.ok(!find(chart.root, (n) => n.classList.contains('rs-jump')), 'no jump without a stored day for the freeze');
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
  assert.match(find(chart.root, (n) => n.attrs.role === 'status' && n.attrs['aria-live'] === 'polite').textContent, /Relative log return/);
  chart.update({ ...v, focus: 'HDFCBANK', focusRec: m.byId.get('stock:HDFCBANK') });
  svg.fire('keydown', { key: 'Escape' });
  assert.equal(calls.at(-1)[0], 'clear');
});
test('label boxes hold the text as the browser draws it, so no two labels overlap (Windows Chrome phone sizes, 5e587fe)', () => {
  // Fonts reach further above the baseline than the old fixed 13px box allowed; here a font that reaches 15px above
  // and 4px below, as a large system font might. Each label's drawn extent must stay clear of every other label's.
  const P = doc.Node.prototype, had = P.getBBox;
  P.getBBox = function () { return { x: 0, y: -15, width: this._text.length * 6, height: 19 }; };
  try {
    const crowd = (m) => {   // fourteen sectors close together: their labels have to stack
      const r0 = m.sectors.find((r) => !r.why);
      return { ...m, sectors: Array.from({ length: 14 }, (_, i) => ({ ...r0, id: 'crowd-' + i, name: 'Sector ' + i, x: { 5: 0.004 * (i % 4), 20: 0.004 * (i % 4) }, R: 0.01 * Math.floor(i / 4) })) };
    };
    for (const scope of ['sectors', 'crowd', 'stocks']) for (const width of [820, 358, 338]) {   // desktop, and the plot on a 390 and a 360 phone
      const r = ready(), m = scope === 'crowd' ? crowd(r.m) : r.m, chart = C.createChart();
      const { v } = view(m, scope === 'crowd' ? { scope: 'sectors' } : scope === 'stocks' ? { scope, groupId: 'sector:banks', groupLabel: 'Banks', group: M.members(m, 'sector:banks'), focus: 'HDFCBANK', focusRec: m.byId.get('stock:HDFCBANK') } : { scope });
      Object.defineProperty(find(chart.root, (n) => n.classList.contains('rs-plot')), 'clientWidth', { value: width });
      chart.update(v); chart.attached();
      const labs = findAll(chart.root, (n) => n.tagName === 'text' && n.classList.contains('rs-lab'));
      assert.ok(labs.length >= 2, `${scope} ${width}: labels drawn`);
      const ext = labs.map((n) => { const x = +n.attrs.x, y = +n.attrs.y, w = n.textContent.length * 6; return [x, y - 15, x + w, y + 4, n.textContent]; });
      for (let i = 0; i < ext.length; i++) for (let j = i + 1; j < ext.length; j++) {
        const a = ext[i], c = ext[j], ov = !(a[2] <= c[0] || a[0] >= c[2] || a[3] <= c[1] || a[1] >= c[3]);
        assert.ok(!ov, `${scope} ${width}: "${a[4]}" and "${c[4]}" overlap as drawn`);
      }
    }
  } finally { if (had) P.getBBox = had; else delete P.getBBox; }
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
