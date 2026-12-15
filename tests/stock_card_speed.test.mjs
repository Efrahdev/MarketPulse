// The stock card opened from a link (15 Dec 2026): its own reads start at boot, beside /api/meta and the day, and the
// card records click-to-usable timing for scripts/stock_card_timing.py. Server side: tests/test_stock_card_speed.py.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src/market_pulse/web/static/legacy');
const js = (f) => fs.readFileSync(path.join(root, 'js', f), 'utf8');
const between = (s, a, b) => { const i = s.indexOf(a), j = s.indexOf(b, i); assert.ok(i >= 0 && j > i, `${a} … ${b}`); return s.slice(i, j); };

function earlyModule({ now = () => 0 } = {}) {
  const asked = [], daily = [];
  const api = (url) => { asked.push(url); return Promise.resolve({ url }); };
  const code = between(js('stocks.js'), 'const early = new Map();', '// Click-to-usable timing');
  const make = new Function('api', 'dailyData', 'window', 'Date',
    code.replace(/export function/g, 'function') + '\nreturn { askStockEarly, takeEarly };');
  const mod = make(api, (sym, date) => daily.push(`${sym}|${date}`), {}, { now });
  return { ...mod, asked, daily };
}

test('a stock-card link asks the stock’s reads at boot, before /api/meta', () => {
  const app = js('app.js');
  const boot = between(app, '(async function main() {', 'await loadMeta();');
  assert.match(boot, /if \(route\.tab === 'stock'\) askStockEarly\(route\.q\.get\('sym'\), String\(route\.q\.get\('day'\) \|\| ''\)\.split\('\|'\)\[1\]\);/);
  assert.match(app, /import \{ renderStocks, renderStockPage, askStockEarly \} from '\.\/stocks\.js';/);
});

test('early replies are taken once, for the same stock and day, within a minute', async () => {
  let clock = 1000;
  const m = earlyModule({ now: () => clock });
  assert.equal(m.askStockEarly('techm', '2026-12-15'), true);
  assert.deepEqual(m.daily, ['TECHM|2026-12-15']);
  assert.deepEqual(m.asked, ['/api/oic?sym=TECHM&date=2026-12-15', '/api/oic_daily?sym=TECHM&date=2026-12-15']);
  assert.equal(m.takeEarly('oic', 'INFY', '2026-12-15'), null);        // another stock
  assert.equal(m.takeEarly('oic', 'TECHM', '2026-12-14'), null);       // another day
  assert.deepEqual(await m.takeEarly('oic', 'TECHM', '2026-12-15'), { url: '/api/oic?sym=TECHM&date=2026-12-15' });
  assert.equal(m.takeEarly('oic', 'TECHM', '2026-12-15'), null);       // once only: later renders ask again
  clock += 60001;
  assert.equal(m.takeEarly('oic_daily', 'TECHM', '2026-12-15'), null); // too old: asked again, never stale
});

test('no day or no symbol in the link: nothing is asked early', () => {
  const m = earlyModule();
  assert.equal(m.askStockEarly('TECHM', undefined), false);
  assert.equal(m.askStockEarly('', '2026-12-15'), false);
  assert.equal(m.askStockEarly('TECHM', 'live'), false);
  assert.deepEqual(m.asked, []);
  assert.deepEqual(m.daily, []);
});

test('the OIC caches take the early reply first and keep their version key', () => {
  const s = js('stocks.js');
  assert.match(between(s, 'function oicData(', '// /api/oic_daily'), /const key = `\$\{sym\}\|\$\{date\}\|\$\{state\.version\}`;[\s\S]*takeEarly\('oic', sym, date\) \|\| api\(`\/api\/oic\?/);
  assert.match(between(s, 'function oicDaily(', '/** The OIC as it stood'), /takeEarly\('oic_daily', sym, date\) \|\| api\(`\/api\/oic_daily\?/);
  // a failed early ask is not an unhandled rejection; the card asks again and shows its own message
  assert.match(between(s, 'export function askStockEarly(', 'function takeEarly('), /p\.catch\(\(\) => \{\}\);/);
});

test('the card records painted, each read and usable, without sending anything', () => {
  const s = js('stocks.js');
  const timing = between(s, 'function cardTiming(sym) {', '// ---------------------------------------------------------------- the OIC on the intraday chart');
  assert.doesNotMatch(timing, /fetch|api\(|sendBeacon/);
  assert.match(timing, /new Set\(\['oic', 'oic_daily', 'daily', 'intel'\]\)/);
  const card = between(s, 'function detailCard(m, later) {', 'function rotScores(');
  assert.match(card, /const timing = cardTiming\(m\.sym\);/);
  assert.match(card, /intel\.snapshot\.then\(\(\) => timing\('intel'\), \(\) => timing\('intel', false\)\);/);
  for (const part of ['oic', 'oic_daily', 'daily']) assert.match(card, new RegExp(`timing\\('${part}', false\\)`));
  assert.match(card, /drawDay\(\);\r?\n    timing\('painted'\);/);
  assert.match(card, /timing\('built'\);\r?\n  return h\('div', \{ class: 'sc2-frame' \}/);
});

test('the recorder keeps the last 40 cards and marks usable once all four reads have settled', () => {
  const s = js('stocks.js');
  const code = between(s, 'function cardTiming(sym) {', '// ---------------------------------------------------------------- the OIC on the intraday chart');
  let t = 0;
  const win = {};
  const make = new Function('window', 'performance', 'RD', 'state', code + '\nreturn cardTiming;');
  const cardTiming = make(win, { timeOrigin: 1e12, now: () => t }, () => ({ overview: true }), { version: 'v1' });
  const mark = cardTiming('TECHM');
  t = 5; mark('built'); t = 6; mark('painted');
  for (const [at, part] of [[10, 'oic'], [20, 'daily'], [30, 'intel']]) { t = at; mark(part); }
  assert.equal(win.mpCardTiming[0].usable, null);
  t = 40; mark('oic_daily', false);
  const rec = win.mpCardTiming[0];
  assert.equal(rec.usable, 1e12 + 40);
  assert.equal(rec.parts.oic_daily.ok, false);
  assert.equal(rec.overview, true);
  assert.equal(rec.painted, 1e12 + 6);
  t = 50; mark('oic'); mark('painted');
  assert.equal(rec.parts.oic.at, 1e12 + 10);      // first settle only
  assert.equal(rec.painted, 1e12 + 6);
  for (let i = 0; i < 45; i++) cardTiming('X' + i);
  assert.equal(win.mpCardTiming.length, 40);
});

test('the timing script’s page probe: painted, usable once the four reads are in and the stock’s own placeholders are gone, full after the redraw', () => {
  const src = fs.readFileSync(path.resolve(root, '../../../../../scripts/stock_card_timing.py'), 'utf8');
  const probe = between(src, 'PROBE = r"""', '})();"""').slice('PROBE = r"""'.length) + '})();';
  let t = 0, observer = null, frame = null, card = null;
  const win = { addEventListener() {} };
  const doc = { getElementById: (id) => (id === 'stock-card' ? card : null) };
  const run = new Function('window', 'location', 'performance', 'PerformanceObserver', 'document', 'requestAnimationFrame', probe);
  run(win, { hash: '#stock?day=live|2026-12-15&sym=m%26m', origin: 'http://127.0.0.1:8768' }, { timeOrigin: 1000, now: () => t },
    class { constructor(cb) { observer = cb; } observe() {} }, doc, (f) => { frame = f; });
  const P = win.__cardProbe;
  assert.equal(P.sym, 'M&M');
  const entry = (name, end, status = 200) => ({ name: 'http://127.0.0.1:8768' + name, startTime: end - 5, requestStart: end - 4,
    responseStart: end - 1, responseEnd: end, responseStatus: status, serverTiming: [{ name: 'sql', duration: 2 }, { name: 'total', duration: 3 }] });
  const step = (at) => { t = at; const f = frame; frame = null; f && f(); };
  // a card whose text and three tiles can be changed; the Rotation group header's text is part of textContent
  const makeCard = (text, tiles) => ({ get textContent() { return text(); }, closest: () => null,
    querySelectorAll: (sel) => (sel === '.sc2-intel-body' ? tiles.map((x) => ({ textContent: x })) : []) });
  let body = 'Loading the last 20 sessions… Loading published group reading';
  const tiles = ['Loading…', 'Loading…', 'Loading…'];
  observer({ getEntries: () => [entry('/api/meta', 10), entry('/api/day?dataset=live&date=2026-12-15&overview=1', 20)] });
  const first = makeCard(() => body, tiles);
  card = first; step(30);
  assert.equal(P.painted, 1030);
  observer({ getEntries: () => ['/api/oic?sym=M%26M&date=x', '/api/oic_daily?sym=M%26M&date=x', '/api/daily?sym=M%26M&date=x'].map((n, i) => entry(n, 40 + i)) });
  step(50);
  assert.equal(P.usable, null);                     // the rotation tiles have not answered
  assert.deepEqual(win.__cardProbeState().missing, ['intel']);
  observer({ getEntries: () => [entry('/api/rotation/stock-intel/M%26M?clock=auto', 60)] });
  step(70);
  assert.equal(P.usable, null);                     // the 20 sessions and the tiles still read Loading
  assert.deepEqual(win.__cardProbeState().waiting_on, ['.sc2-intel-body', '.sc2-intel-body', '.sc2-intel-body', '20 sessions']);
  tiles.splice(0, 3, '12.3', '0.8', '71'); body = 'M&M drawn · Loading published group reading'; step(80);
  assert.equal(P.usable, 1080);                     // the group header is not the stock's: it does not hold usable back
  assert.equal(P.group, null);
  assert.equal(P.reads.oic.server.sql, 2);
  assert.equal(P.reads.oic.request_start, 1000 + 36);
  assert.equal(P.full, null);                       // the day came as the overview: wait for the full redraw
  observer({ getEntries: () => [entry('/api/day?dataset=live&date=2026-12-15', 90), entry('/api/rotation/workspace', 92, 503)] });
  assert.deepEqual(P.errors.map((e) => [e.kind, e.text]), [['http', '503 /api/rotation/workspace']]);
  step(95);
  assert.equal(P.full, null);                       // the same card element: not redrawn yet
  card = makeCard(() => 'M&M full · Published group reading', []); step(100);
  assert.equal(P.full, 1100);
  assert.equal(P.group, 1100);
  assert.equal(frame, null);                        // stops watching once all are known
});

test('the experiment arm holds only the stock’s three reads in the page until the first paint', async () => {
  const src = fs.readFileSync(path.resolve(root, '../../../../../scripts/stock_card_timing.py'), 'utf8');
  const probe = between(src, 'PROBE = r"""', '})();"""').slice('PROBE = r"""'.length) + '})();';
  let frame = null, card = null;
  const sent = [];
  const win = { addEventListener() {}, __deferEarly: true, fetch: (url) => { sent.push(url); return Promise.resolve(url); } };
  const doc = { getElementById: (id) => (id === 'stock-card' ? card : null) };
  const run = new Function('window', 'location', 'performance', 'PerformanceObserver', 'document', 'requestAnimationFrame', probe);
  run(win, { hash: '#stock?day=live|2026-12-14&sym=HDFCBANK', origin: 'http://127.0.0.1:8768' }, { timeOrigin: 0, now: () => 5 },
    class { observe() {} }, doc, (f) => { frame = f; });
  const held = ['/api/oic?sym=HDFCBANK&date=2026-12-14', '/api/oic_daily?sym=HDFCBANK&date=2026-12-14',
    '/api/daily?sym=HDFCBANK&date=2026-12-14'].map((u) => win.fetch(u));
  const meta = win.fetch('/api/meta');
  win.fetch('/api/rotation/stock-intel/HDFCBANK?clock=auto&date=2026-12-14');
  await meta;
  assert.deepEqual(sent, ['/api/meta', '/api/rotation/stock-intel/HDFCBANK?clock=auto&date=2026-12-14']);
  assert.equal(win.__cardProbe.deferred, 3);
  card = { textContent: '', closest: () => null, querySelectorAll: () => [] };
  const f = frame; frame = null; f();
  await Promise.all(held);
  assert.deepEqual(sent.slice(2), ['/api/oic?sym=HDFCBANK&date=2026-12-14', '/api/oic_daily?sym=HDFCBANK&date=2026-12-14',
    '/api/daily?sym=HDFCBANK&date=2026-12-14']);
  win.fetch('/api/oic?sym=HDFCBANK&date=2026-12-14');
  assert.equal(sent.length, 6);                     // after the paint nothing is held
});

test('without the experiment flag the probe leaves fetch alone', () => {
  const src = fs.readFileSync(path.resolve(root, '../../../../../scripts/stock_card_timing.py'), 'utf8');
  const probe = between(src, 'PROBE = r"""', '})();"""').slice('PROBE = r"""'.length) + '})();';
  const fetch = () => {};
  const win = { addEventListener() {}, fetch };
  const run = new Function('window', 'location', 'performance', 'PerformanceObserver', 'document', 'requestAnimationFrame', probe);
  run(win, { hash: '#stock?sym=TECHM', origin: 'x' }, { timeOrigin: 0, now: () => 0 }, class { observe() {} },
    { getElementById: () => null }, () => {});
  assert.equal(win.fetch, fetch);
});
