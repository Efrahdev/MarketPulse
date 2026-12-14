// Relative Strength ranking, pinning and peer comparison (rs-rank.js, 15 Dec 2026): pure functions, tested on
// invented records. Run: node --test tests/rs_rank.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';

const JS = new URL('../src/market_pulse/web/static/legacy/js/', import.meta.url);
const K = await import(new URL('rs-rank.js', JS));

// a stock record as rs-model.js build() makes it: x holds the published RS by horizon, R the Atlas score
const rec = (id, rs20, rs5 = rs20, R = 0.1, why = null) => ({ kind: 'stock', id, x: { 5: rs5, 20: rs20 }, R, why });
const ids = (rows) => rows.map((r) => r.id);

test('the brief example: ascending −10, −2, 0, 2, 10, N/A; descending 10, 2, 0, −2, −10, N/A', () => {
  const rows = [rec('E', 2), rec('A', -10), rec('N', null), rec('C', 0), rec('B', -2), rec('D', 10)];
  const vals = (rs) => rs.map((r) => K.value(r, 'rs20'));
  assert.deepEqual(vals(K.sorted(rows, { key: 'rs20', dir: 'asc' })), [-10, -2, 0, 2, 10, null]);
  assert.deepEqual(vals(K.sorted(rows, { key: 'rs20', dir: 'desc' })), [10, 2, 0, -2, -10, null]);
});
test('non-finite values count as missing and go last both ways; ties and missing break on the stable id', () => {
  const rows = [rec('Z', NaN), rec('M', 1), rec('Y', Infinity), rec('B', 1), rec('X', -Infinity), rec('A', null)];
  assert.deepEqual(ids(K.sorted(rows, { key: 'rs20', dir: 'desc' })), ['B', 'M', 'A', 'X', 'Y', 'Z']);
  assert.deepEqual(ids(K.sorted(rows, { key: 'rs20', dir: 'asc' })), ['B', 'M', 'A', 'X', 'Y', 'Z']);
  const shuffled = [rows[3], rows[0], rows[5], rows[1], rows[4], rows[2]];
  assert.deepEqual(ids(K.sorted(shuffled, { key: 'rs20', dir: 'desc' })), ['B', 'M', 'A', 'X', 'Y', 'Z'], 'input order never shows');
});
test('sorting compares raw numbers, not rounded ones, and never reorders the shared array', () => {
  const rows = [rec('A', 1.0049), rec('B', 1.0041), rec('C', 1.0045)];
  const copy = rows.slice();
  assert.deepEqual(ids(K.sorted(rows, { key: 'rs20', dir: 'desc' })), ['A', 'C', 'B']);
  assert.deepEqual(rows, copy, 'the model array is untouched');
});
test('one comparator for every RS ordering: a wrapper reads the record through rec()', () => {
  const wrapped = [{ id: 'P', rec: rec('P', 3) }, { id: 'Q', rec: null }, { id: 'R', rec: rec('R', 5) }];
  assert.deepEqual(ids(K.sorted(wrapped, { key: 'rs20', dir: 'desc' }, (x) => x.rec || { id: x.id })), ['R', 'P', 'Q']);
});
test('sort state: unknown columns fall back to RS 20D descending; a header press starts descending, then flips', () => {
  assert.deepEqual(K.cleanSort(undefined), { key: 'rs20', dir: 'desc' });
  assert.deepEqual(K.cleanSort({ key: 'score', dir: 'up' }), { key: 'rs20', dir: 'desc' });
  assert.deepEqual(K.nextSort({ key: 'rs20', dir: 'desc' }, 'rs5'), { key: 'rs5', dir: 'desc' });
  assert.deepEqual(K.nextSort({ key: 'rs5', dir: 'desc' }, 'rs5'), { key: 'rs5', dir: 'asc' });
  assert.deepEqual(K.nextSort({ key: 'rs5', dir: 'asc' }, 'rs5'), { key: 'rs5', dir: 'desc' });
});
test('an Atlas-side reason withholds only R; a Rotation-side reason withholds every value', () => {
  const a = rec('A', 2, 1, null, 'not_in_atlas');
  assert.equal(K.value(a, 'rs20'), 2);
  assert.equal(K.value(a, 'rs5'), 1);
  assert.equal(K.cell(a, 'R').v, null);
  assert.match(K.cell(a, 'R').why, /Atlas/);
  const b = rec('B', 2, 1, 0.4, 'sector_mismatch');
  for (const k of K.SORTABLE) assert.equal(K.value(b, k), null, k);
  assert.equal(K.cell(null, 'rs20').why, 'not in this reading');
});
test('pins: at most four, order kept, a second press unpins', () => {
  let p = [];
  for (const id of ['A', 'B', 'C', 'D', 'E']) p = K.togglePin(p, id);
  assert.deepEqual(p, ['A', 'B', 'C', 'D'], 'a fifth is refused');
  assert.deepEqual(K.togglePin(p, 'B'), ['A', 'C', 'D']);
  assert.deepEqual(K.togglePin('junk', 'A'), ['A']);
});
const model = (stocks, session = '2026-12-11', snapshot = 41) => ({ session, rotation: { snapshot }, byId: new Map(stocks.map((s) => ['stock:' + s.id, s])) });
test('comparison: signed differences against the first pin by default, in log pp and R units; a missing side names why', () => {
  const m = model([rec('A', -2, 0.5, 0.1), rec('B', 3.5, null, 0.4), rec('C', 1, 1, null, 'not_in_atlas')]);
  const c = K.compare(m, 'stocks', ['A', 'B', 'C', 'GONE'], null);
  assert.equal(c.ref, 'A');
  const by = Object.fromEntries(c.rows.map((r) => [r.id, r]));
  assert.ok(by.A.isRef && by.A.diffs.rs20.why === 'reference');
  assert.equal(by.B.diffs.rs20.v, 5.5);
  assert.ok(Math.abs(by.B.diffs.R.v - 0.3) < 1e-12);
  assert.equal(by.B.diffs.rs5.v, null, 'no RS 5D on B: N/A, not zero');
  assert.equal(by.C.diffs.R.v, null);
  assert.match(by.C.diffs.R.why, /Atlas/);
  assert.equal(by.GONE.missing, true, 'an identity the reading lacks stays pinned and says so, never swapped');
  assert.equal(by.GONE.vals.rs20.v, null);
  assert.deepEqual([c.session, c.snapshot], ['2026-12-11', 41], 'one snapshot named for every row');
  const d = K.compare(m, 'stocks', ['A', 'B'], 'B');
  assert.equal(d.rows.find((r) => r.id === 'A').diffs.rs20.v, -5.5, 'a chosen reference flips the sign');
  const e = K.compare(m, 'stocks', ['A', 'B'], 'C');
  assert.equal(e.ref, 'A', 'a reference that is not pinned falls back to the first pin');
});
test('glance: leaders and laggards over every ranked record; R above 0 counted only where R is known', () => {
  const recs = [rec('A', 4, 4, 0.5), rec('B', 3, 3, null, 'not_in_atlas'), rec('C', 2, 2, -0.2), rec('D', -1, -1, 0.3), rec('E', -3, -3, 0.1), rec('F', null)];
  const g = K.glance(recs, 20, 3);
  assert.deepEqual(ids(g.lead), ['A', 'B', 'C'], 'B leads on RS though it has no R');
  assert.deepEqual(ids(g.lag), ['E', 'D', 'C']);
  assert.deepEqual([g.ahead, g.aheadR, g.total], [3, 1, 5]);
  assert.deepEqual(ids(g.candidates), ['A']);
  assert.equal(g.lead[1].Y, null);
  assert.equal(g.lead[0].X, 4);
  assert.equal(recs[0].X, undefined, 'records are copied, never written');
});
