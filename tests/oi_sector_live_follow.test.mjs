// Home OI by Sector, automatic live-follow (14 Dec 2026, Arhaan): the panel shows the newest completed
// 15-minute scan of today with ready readings, never the forming slot. These tests run the real
// approved-pulse.js, participation-ruler.js, core.js and strategy.js modules against a small in-memory DOM,
// so the Home panel's own render path (tag, scope, sector model and drill-down rows) is exercised. They are
// not a browser test: layout, fonts and the server's /api/day reply are outside them.
import test from 'node:test';
import assert from 'node:assert/strict';

// ---------------------------------------------------------------- a minimal DOM, enough for the panel
const VOID = new Set(['input', 'br', 'img', 'hr', 'meta', 'link', 'path', 'circle', 'line', 'rect', 'polyline', 'polygon']);
const decode = (s) => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(+n)).replace(/&amp;/g, '&');
class FakeNode {
  constructor(type) { this.nodeType = type; this.childNodes = []; this.parentNode = null; this.listeners = {}; }
  get children() { return this.childNodes.filter((n) => n.nodeType === 1); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes.at(-1) || null; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get isConnected() { let n = this; while (n) { if (n === doc) return true; n = n.parentNode || n.host || null; } return false; }
  get textContent() { return this.nodeType === 3 ? this.data : this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) { if (this.nodeType === 3) this.data = String(v); else this.replaceChildren(...(String(v) ? [new FakeText(String(v))] : [])); }
  _adopt(list) {
    const out = [];
    for (const x of list) {
      if (x == null) continue;
      const n = typeof x === 'object' ? x : new FakeText(String(x));
      if (n.nodeType === 11 && !n.host) { out.push(...n.childNodes); n.childNodes = []; } else out.push(n);
    }
    for (const n of out) { if (n.parentNode) n.parentNode.childNodes = n.parentNode.childNodes.filter((c) => c !== n); n.parentNode = this; }
    return out;
  }
  append(...xs) { this.childNodes.push(...this._adopt(xs)); }
  prepend(...xs) { this.childNodes.unshift(...this._adopt(xs)); }
  replaceChildren(...xs) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...xs); }
  replaceWith(...xs) { const p = this.parentNode; if (!p) return; const i = p.childNodes.indexOf(this); const ns = p._adopt(xs); p.childNodes.splice(p.childNodes.indexOf(this), 1, ...ns); this.parentNode = null; void i; }
  after(...xs) { const p = this.parentNode; if (!p) return; const ns = p._adopt(xs); p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, ...ns); }
  remove() { if (this.parentNode) { this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); this.parentNode = null; } }
  addEventListener(type, fn, opts) { const capture = opts === true || !!opts?.capture; (this.listeners[type] ||= []).push({ fn, capture }); }
  removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((l) => l.fn !== fn); }
  dispatchEvent(e) {
    const path = []; let n = this;
    while (n) { path.push(n); n = n.parentNode || n.host || null; }
    e.target ||= this; e.composedPath = () => path;
    const run = (node, capture) => { for (const l of node.listeners[e.type] || []) if (l.capture === capture && !e._stop) { e.currentTarget = node; l.fn(e); } };
    for (const node of [...path].reverse()) run(node, true);
    for (const node of path) { run(node, false); if (e._stop) break; }
    return true;
  }
  cloneNode(deep) {
    const c = this.nodeType === 3 ? new FakeText(this.data) : this.nodeType === 11 ? new FakeFragment() : new FakeElement(this.tagName.toLowerCase(), this.ns);
    if (this.nodeType === 1) c.attrs = new Map(this.attrs);
    if (deep) c.append(...this.childNodes.map((n) => n.cloneNode(true)));
    return c;
  }
  querySelectorAll(sel) { const out = []; const walk = (n) => { for (const c of n.children) { if (matches(c, sel, this)) out.push(c); walk(c); } }; walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  getElementById(id) { return this.querySelector('#' + id); }
}
class FakeText extends FakeNode { constructor(data) { super(3); this.data = data; } }
class FakeFragment extends FakeNode { constructor() { super(11); } }
class FakeElement extends FakeNode {
  constructor(tag, ns = null) {
    super(1); this.tagName = tag.toUpperCase(); this.ns = ns; this.attrs = new Map(); this.style = {}; this.value = ''; this.disabled = false; this.inert = false; this.scrollTop = 0; this.tabIndex = -1;
    const el = this;
    this.classList = {
      list: () => (el.getAttribute('class') || '').split(/\s+/).filter(Boolean),
      add(...c) { el.setAttribute('class', [...new Set([...this.list(), ...c])].join(' ')); },
      remove(...c) { el.setAttribute('class', this.list().filter((x) => !c.includes(x)).join(' ')); },
      contains(c) { return this.list().includes(c); },
      toggle(c, on) { const want = on === undefined ? !this.contains(c) : !!on; if (want) this.add(c); else this.remove(c); return want; },
    };
    this.dataset = new Proxy({}, { get: (_, k) => el.getAttribute('data-' + String(k).replace(/[A-Z]/g, (m) => '-' + m.toLowerCase())) ?? undefined, set: (_, k, v) => { el.setAttribute('data-' + String(k).replace(/[A-Z]/g, (m) => '-' + m.toLowerCase()), v); return true; } });
  }
  get id() { return this.getAttribute('id') || ''; }
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', v); }
  get clientWidth() { return 0; } get clientHeight() { return 0; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) { this.attrs.delete(k); }
  hasAttribute(k) { return this.attrs.has(k); }
  matches(sel) { return matches(this, sel); }
  closest(sel) { let n = this; while (n && n.nodeType === 1) { if (matches(n, sel)) return n; n = n.parentNode; } return null; }
  getBoundingClientRect() { return { left: 0, top: 0, right: 1000, bottom: 100, width: 1000, height: 100, x: 0, y: 0 }; }
  getBBox() { return { x: 0, y: 0, width: 0, height: 0 }; }
  focus() {} blur() {}
  click() { this.dispatchEvent(new FakeEvent('click')); }
  attachShadow() { const r = new FakeFragment(); r.host = this; r.activeElement = null; this.shadowRoot = r; return r; }
  get content() { return this._content ||= new FakeFragment(); }
  set innerHTML(html) { const f = parseHTML(html); if (this.tagName === 'TEMPLATE') this._content = f; else this.replaceChildren(f); }
}
class FakeEvent { constructor(type, init = {}) { this.type = type; Object.assign(this, init); } preventDefault() {} stopPropagation() { this._stop = true; } }
function parseHTML(html) {
  const root = new FakeFragment(), stack = [root];
  const re = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s=/>]+(?:\s*=\s*"[^"]*")?)*)\s*(\/?)>|([^<]+)/g;
  for (const m of html.matchAll(re)) {
    if (m[1]) { while (stack.length > 1 && stack.at(-1).tagName !== m[1].toUpperCase()) stack.pop(); if (stack.length > 1) stack.pop(); }
    else if (m[2]) {
      const el = new FakeElement(m[2]);
      for (const a of (m[3] || '').matchAll(/([^\s=/>]+)(?:\s*=\s*"([^"]*)")?/g)) el.setAttribute(a[1], decode(a[2] ?? ''));
      stack.at(-1).append(el);
      if (!m[4] && !VOID.has(m[2].toLowerCase())) stack.push(el);
    } else if (m[5] && m[5].trim()) stack.at(-1).append(new FakeText(decode(m[5])));
  }
  return root;
}
// Selectors: lists, descendant and child combinators, tag, #id, .class, [attr], [attr=value], :nth-child(n).
function splitList(sel) { const out = []; let depth = 0, cur = ''; for (const ch of sel) { if (ch === '(' || ch === '[') depth++; if (ch === ')' || ch === ']') depth--; if (ch === ',' && !depth) { out.push(cur.trim()); cur = ''; } else cur += ch; } if (cur.trim()) out.push(cur.trim()); return out; }
function compound(el, part) {
  if (!el || el.nodeType !== 1) return false;
  const re = /^[a-zA-Z*][\w-]*|#[\w-]+|\.[\w-]+|\[[^\]]+\]|:nth-child\((\d+)\)/g;
  const tokens = part.match(re) || [];
  if (tokens.join('') !== part) return false;
  for (const t of tokens) {
    if (t[0] === '#') { if (el.id !== t.slice(1)) return false; }
    else if (t[0] === '.') { if (!el.classList.contains(t.slice(1))) return false; }
    else if (t[0] === '[') { const [k, v] = t.slice(1, -1).split('='); if (!el.hasAttribute(k) || (v !== undefined && el.getAttribute(k) !== v.replace(/^"|"$/g, ''))) return false; }
    else if (t.startsWith(':nth-child')) { const p = el.parentNode; if (!p || p.children.indexOf(el) + 1 !== Number(t.match(/\d+/)[0])) return false; }
    else if (t !== '*' && el.tagName.toLowerCase() !== t.toLowerCase()) return false;
  }
  return true;
}
function matchComplex(el, sel) {
  const parts = sel.replace(/\s*>\s*/g, ' > ').trim().split(/\s+/);
  const test = (node, i) => {
    if (!compound(node, parts[i])) return false;
    if (i === 0) return true;
    if (parts[i - 1] === '>') return test(node.parentNode, i - 2);
    for (let p = node.parentNode; p && p.nodeType === 1; p = p.parentNode) if (test(p, i - 1)) return true;
    return false;
  };
  return test(el, parts.length - 1);
}
function matches(el, sel) { return splitList(sel).some((s) => matchComplex(el, s)); }

const doc = new FakeNode(9);
Object.assign(doc, {
  createElement: (t) => new FakeElement(t),
  createElementNS: (ns, t) => new FakeElement(t, ns),
  createTextNode: (t) => new FakeText(t),
  createDocumentFragment: () => new FakeFragment(),
  createTreeWalker(root) {
    const texts = []; const walk = (n) => { for (const c of n.childNodes) { if (c.nodeType === 3) texts.push(c); else walk(c); } }; walk(root);
    let i = -1; return { get currentNode() { return texts[i]; }, nextNode() { i++; return i < texts.length ? texts[i] : null; } };
  },
  activeElement: null,
});
doc.documentElement = new FakeElement('html'); doc.append(doc.documentElement);
doc.head = new FakeElement('head'); doc.body = new FakeElement('body'); doc.documentElement.append(doc.head, doc.body);
const storage = new Map();
Object.assign(globalThis, {
  document: doc, window: globalThis, NodeFilter: { SHOW_TEXT: 4 },
  localStorage: { getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)) },
  requestAnimationFrame: (f) => { f(); return 1; }, cancelAnimationFrame: () => {},
  addEventListener: () => {}, removeEventListener: () => {}, innerWidth: 1440, innerHeight: 900,
  location: { pathname: '/', search: '', hash: '' },
  open: (url) => { opened.push(url); return {}; },
});
const opened = [];

// The real modules, unchanged. app.js is not loaded: the timeline controls are reproduced below.
const base = '../src/market_pulse/web/static/legacy/js/';
const core = await import(base + 'core.js');
const strategy = await import(base + 'strategy.js');
const pulse = await import(base + 'approved-pulse.js');
const { state, hooks } = core;
const capture = (c) => hhmm(555 + c * 15); // candle c's capture (end) time

// ---------------------------------------------------------------- the day the server would send
const TODAY = '2026-12-14', OPEN = 555, CLOSE = 930, TF = 15;
const hhmm = (m) => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
const STOCKS = [['AAA', 'Financial Services'], ['BBB', 'Financial Services'], ['CCC', 'Information Technology'], ['DDD', 'Information Technology']];
/** slots: [{c: candle number, obs: 'finite'|'zero'|'null', forming}] in time order. */
function makeDay(slots, { date = TODAY } = {}) {
  const scans = slots.map((s) => {
    const start = OPEN + (s.c - 1) * TF;
    return { id: s.c, time: hhmm(start + TF), tf: TF, candles: s.c, forming: !!s.forming, rows: 4, start, label: hhmm(start), range: hhmm(start) + '–' + hhmm(Math.min(CLOSE, start + TF)) };
  });
  scans.forEach((x, t) => { x.i = t; });
  const cell = (s, sym, kind) => (s.obs === 'null' ? null : s.obs === 'zero' ? 0 : (sym === 'AAA' && kind === 'add') || (sym === 'CCC' && kind === 'red') ? 1 : 0);
  const stocks = STOCKS.map(([sym, sector]) => {
    const T = slots.length, d = { add_new: [], red_new: [], add_k: [], red_k: [], ev_both: Array(T).fill(0), ev_obs: Array(T).fill(1), ev_den: Array(T).fill(1), ev_src: Array(T).fill(0), doi: Array(T).fill(0), bull: Array(T).fill(0), bear: Array(T).fill(0), dprice: Array(T).fill(0), drvol: Array(T).fill(0), red_pk: Array(T).fill(null) };
    const m = { price_pct: [], oi_pct: [], oi_added_pct: [], oi_reduced_pct: [], close: [] };
    slots.forEach((s, t) => {
      const add = cell(s, sym, 'add'), red = cell(s, sym, 'red');
      d.add_new.push(add); d.red_new.push(red); d.add_k.push(add); d.red_k.push(red);
      m.price_pct.push(s.c + 0.25); m.oi_pct.push(s.c / 10); m.oi_added_pct.push(add ? 150 : 0); m.oi_reduced_pct.push(red ? 150 : 0); m.close.push(100 + s.c);
    });
    return { sym, desc: sym + ' Ltd', klass: 'stock', sector, industry: sector, pres: slots.map(() => true), d, m };
  });
  const series = slots.map(() => ({ n: 4, up: 2, down: 2, i_n: 4, i_up: 2, i_down: 2, oi_n: 4, oi_up: 2 }));
  const day = {
    dataset: 'live', date, scans, stocks, benchmarks: [], indices: [], config: {}, layout: { sectors: [{ sector: 'Financial Services', map_n: 2 }, { sector: 'Information Technology', map_n: 2 }] },
    groups: { market: { fo: { series }, all: { series } }, sector: {}, industry: {} },
  };
  day.T = scans.length; day.open = OPEN; day.close = CLOSE; day.tf = TF; day.xs = scans.map((x) => x.start);
  day.stockBy = Object.fromEntries(stocks.map((x) => [x.sym, x])); day.benchBy = {}; day.secLayout = {};
  day.cols = Array.from({ length: 25 }, (_, k) => OPEN + (k + 1) * TF); day.quality = scans.map(() => null); day.log = scans.map(() => null);
  return day;
}
/** Strategy runs (the /api/strategy cache): steady readings at each listed capture time. */
function strategyRuns(runs) {
  const row = (usable) => usable === 'empty' ? [] : [{ symbol: 'BBB', usable_candles: usable ? 4 : 0, provisional: !usable, strong: !!usable, score: usable ? 91 : 0, added_candles: usable ? 3 : 0 }];
  const list = runs.map(({ time, roll = false, date = TODAY, usable = true }) => ({ as_of: date, scan_time: time, roll_window: roll, steady: row(usable) }));
  strategy.cache.strategy = { data: { intraday: list.at(-1) || null, intraday_history: list.slice(0, -1) }, at: Date.now() + 1e9, v: state.version, busy: false };
}

// ---------------------------------------------------------------- the app around the panel
const rendered = { host: null };
function render() {
  const later = [];
  rendered.host = pulse.approvedPulse(core.A(), later, { keyRows: () => [] });
  doc.body.replaceChildren(chips, liveBtn, rendered.host);
  return rendered.host;
}
// app.js's setAsof, reproduced: a user selection of the last scan of today turns following back on.
function appSetAsof(t) {
  const d = core.RD(); state.win.picks = []; state.asof = Math.max(0, Math.min(d.T - 1, t));
  state.follow = state.asof === d.T - 1 && d.date === state.meta.today_ist;
  render();
}
hooks.render = render;
const appHook = (t) => appSetAsof(t);
hooks.setAsof = appHook;
const chips = new FakeElement('div'); chips.setAttribute('id', 'chips');
const chip = new FakeElement('button'); chips.append(chip);
chip.addEventListener('click', () => appSetAsof(core.RD().T - 1));
const liveBtn = new FakeElement('button'); liveBtn.setAttribute('id', 'liveBtn');
liveBtn.addEventListener('click', () => { const d = core.RD(); if (!state.follow && state.asof < d.T - 1) { appSetAsof(d.T - 1); return; } state.follow = !state.follow; render(); });
const flush = () => new Promise((r) => setTimeout(r, 5));

function load(day, { follow = true, asof = day.T - 1, mode = 'unusual', picks = [], winMode = 'upto' } = {}) {
  state.meta = { today_ist: TODAY, config: { pulse_steady_min_score: 80, vitals: {}, sector_codes: { 'Financial Services': 'FIN', 'Information Technology': 'IT' }, thin_group_n: 3, rvol_active: 120 } };
  state.version = 1; state.scope = 'fo'; state.tab = 'pulse';
  state.day = day; state.dayKey = day.dataset + '|' + day.date; state.follow = follow; state.asof = asof;
  state.win.mode = winMode; state.win.picks = picks; state.win.day = state.dayKey;
  storage.clear();
  if (!strategy.cache.strategy) strategyRuns([]);
  const host = render();
  const select = host.shadowRoot.querySelector('.mode-select');
  if (select.value !== mode) { select.value = mode; select.dispatchEvent(new FakeEvent('change', { target: select })); }
  return view();
}
function view() {
  const sh = rendered.host.shadowRoot, $ = (id) => sh.getElementById(id);
  const rows = sh.querySelectorAll('.sector-item').map((b) => ({ code: b.getAttribute('data-code'), text: b.textContent }));
  return { tag: $('sectorCandleTag').textContent, sub: $('sectorSummarySub').textContent, body: $('sectorBody').textContent, rows, shadow: sh };
}
function expand(code) {
  const sh = rendered.host.shadowRoot, block = sh.querySelectorAll('.sector-item').find((b) => b.getAttribute('data-code') === code);
  block.querySelector('.sector-row').dispatchEvent(new FakeEvent('click', { target: block.querySelector('.sector-row') }));
  return block;
}
const prices = (block) => block.querySelectorAll('li.rd-item').map((li) => li.children[2].textContent.replace(/\s+/g, ''));
// Shorthands: candle c's range, and a day of n closed slots plus an optional forming slot.
const range = (c) => hhmm(OPEN + (c - 1) * TF) + '–' + hhmm(OPEN + c * TF);
const closed = (n, obs = 'finite') => Array.from({ length: n }, (_, i) => ({ c: i + 1, obs }));

test.beforeEach(() => { pulse.liveFollowState().pin = null; strategyRuns([]); });

test('first forming slot alone waits; first ready slot is shown', async () => {
  let v = load(makeDay([{ c: 1, obs: 'zero', forming: true }]));
  assert.match(v.sub, /Waiting for the first completed 15-minute scan/);
  assert.match(v.body, /09:15–09:30 candle is still forming/);
  assert.equal(v.rows.length, 0);
  assert.match(v.tag, /Waiting/);
  v = load(makeDay([{ c: 1, obs: 'null' }, { c: 2, obs: 'zero', forming: true }]));
  assert.match(v.sub, /Waiting for the first completed 15-minute scan/, 'a closed slot without readings is not ready');
  v = load(makeDay([{ c: 1 }, { c: 2, obs: 'zero', forming: true }]));
  assert.equal(v.tag, range(1));
  assert.match(v.sub, /2 of 2 sectors active · 09:15–09:30 candle · latest completed/);
  assert.doesNotMatch(v.sub, /preview/i);
});

test('at 10:17 the 10:00–10:15 scan is shown once published, else the latest earlier ready one, then promoted', async () => {
  const forming = { c: 5, obs: 'zero', forming: true };
  let v = load(makeDay([...closed(4), forming]));
  assert.equal(v.tag, '10:00–10:15');
  assert.match(v.sub, /10:00–10:15 candle · latest completed/);
  v = load(makeDay([...closed(3), { c: 4, obs: 'null' }, forming]));
  assert.equal(v.tag, '09:45–10:00', 'published late: keep the latest earlier ready scan');
  v = load(makeDay([...closed(4), forming]));
  assert.equal(v.tag, '10:00–10:15', 'promoted once its readings arrive');
});

test('no blind subtraction: with no forming row, or after the close, the last completed scan is shown', () => {
  let v = load(makeDay(closed(4)));
  assert.equal(v.tag, '10:00–10:15');
  assert.match(v.sub, /2 of 2 sectors active · 10:00–10:15 candle$/, 'the selected scan itself, with its usual label');
  v = load(makeDay([...closed(24), { c: 25, obs: 'zero', forming: true }]));
  assert.equal(v.tag, '15:00–15:15', 'last market candle still forming');
  v = load(makeDay(closed(25)));
  assert.equal(v.tag, '15:15–15:30', 'last market candle closed');
});

test('stale, backfilled and gapped slots resolve to the newest ready scan', () => {
  let v = load(makeDay([{ c: 1 }, { c: 2 }, { c: 4 }, { c: 5, obs: 'zero', forming: true }]));
  assert.equal(v.tag, range(4), 'a missing slot is skipped, not filled');
  v = load(makeDay([{ c: 1 }, { c: 2 }, { c: 3, obs: 'null' }, { c: 4, obs: 'null' }, { c: 5, obs: 'zero', forming: true }]));
  assert.equal(v.tag, range(2), 'stale closed slots without readings are not ready');
  v = load(makeDay([{ c: 1 }, { c: 2 }, { c: 3 }, { c: 4, obs: 'null' }, { c: 5, obs: 'zero', forming: true }]));
  assert.equal(v.tag, range(3), 'a backfilled earlier slot becomes the newest ready one');
});

test('observed zero activity is ready and quiet; unknown readings are not', () => {
  let v = load(makeDay([...closed(3), { c: 4, obs: 'zero' }, { c: 5, obs: 'zero', forming: true }]));
  assert.equal(v.tag, range(4));
  assert.match(v.sub, /0 of 2 sectors active/);
  assert.equal(v.rows.filter((r) => /Quiet in this reading/.test(r.text)).length, 2);
  assert.ok(!v.rows.some((r) => /Reading unavailable/.test(r.text)));
  v = load(makeDay([...closed(3), { c: 4, obs: 'null' }, { c: 5, obs: 'zero', forming: true }]));
  assert.equal(v.tag, range(3));
});

test('drill-down rows read the displayed scan, not the forming one', () => {
  load(makeDay([...closed(4), { c: 5, obs: 'zero', forming: true }]));
  const block = expand('Financial Services');
  assert.deepEqual(prices(block), ['+4%'], 'AAA price at candle 4 (the forming candle would read +5%)');
  assert.match(block.textContent, /OI Additions/);
});

test('steady mode waits for its own exact, usable, non-rollover result and never borrows Unusual readiness', () => {
  const day = makeDay([...closed(4), { c: 5, obs: 'zero', forming: true }]);
  strategyRuns([{ time: '10:00' }]);
  let v = load(day, { mode: 'steady' });
  assert.equal(v.tag, range(3), 'steady run published for the 09:45–10:00 capture only');
  assert.match(v.sub, /Through 10:00 · Score 80\+/);
  strategyRuns([{ time: '10:00' }, { time: '10:15', roll: true }]);
  assert.equal(load(day, { mode: 'steady' }).tag, range(3), 'a rollover run is not trusted');
  const waits = (runs, why) => {
    if (runs) strategyRuns(runs);
    const w = load(day, { mode: 'steady' });
    assert.equal(w.tag, 'Waiting', why);
    assert.equal(w.sub, 'Waiting for the first completed scan with a usable steady OI result', why);
    assert.equal(w.rows.length, 0, why + ': no sector looks selected');
    return w;
  };
  assert.match(waits([{ time: '10:15', roll: true }], 'rollover only').body, /Rollover session: steady OI is not trusted/);
  assert.match(waits([{ time: '10:30' }], 'a run for the forming capture').body, /No completed scan of today has a usable steady OI result yet/);
  waits([{ time: '10:15', usable: false }], 'a present but provisional payload');
  waits([{ time: '10:15', usable: 'empty' }], 'a present but empty payload');
  waits([{ time: '10:15', date: '2026-12-11' }], 'another day\'s run');
  strategy.cache.strategy = { error: 'boom', at: Date.now() + 1e9, v: state.version, busy: false };
  assert.match(waits(null, 'strategy fetch failed').body, /Strategy run unavailable: boom/);
  strategyRuns([]);
  const sh = load(day, { mode: 'steady' }).shadow, select = sh.querySelector('.mode-select');
  select.value = 'unusual'; select.dispatchEvent(new FakeEvent('change', { target: select }));
  assert.equal(view().tag, range(4), 'Unusual OI keeps its own readiness');
});

test('replays, earlier dates, paused views and picked windows keep the selected scan', () => {
  const forming = [...closed(4), { c: 5, obs: 'zero', forming: true }];
  let v = load(makeDay(forming, { date: '2026-12-11' }), { follow: false });
  assert.equal(v.tag, range(5), 'an earlier date is never auto-shifted');
  v = load(makeDay(forming), { follow: false });
  assert.equal(v.tag, range(5), 'paused on the latest scan');
  v = load(makeDay(forming), { asof: 2, follow: false });
  assert.equal(v.tag, range(3), 'a manual earlier scan');
  v = load(makeDay(forming), { winMode: 'snap', picks: [3, 4] });
  assert.equal(v.tag, 'Snapshot · 2 picked', 'explicitly picked candles stay a fixed window');
  v = load(makeDay(forming), { winMode: 'snap', picks: [] });
  assert.equal(v.tag, range(4), 'Snapshot mode with no pick still follows the latest completed scan');
});

test('stock links open the displayed day and capture, never live=1, and keep snapshot links as before', () => {
  const opens = (fn) => { opened.length = 0; fn(); assert.equal(opened.length, 1); return opened[0]; };
  const q = (url) => new URLSearchParams(url.slice(url.indexOf('?') + 1));
  const both = () => {
    const block = expand('Financial Services');
    const a = opens(() => rendered.host.shadowRoot.querySelectorAll('.c-token').find((b) => b.textContent.includes('AAA')).click());
    const b = opens(() => block.querySelector('.rd-stock-sym').click());
    assert.equal(a, b, 'sector token and drill-down row open the same view');
    return q(a);
  };
  load(makeDay([...closed(4), { c: 5, obs: 'zero', forming: true }]));
  let p = both();
  assert.equal(p.get('day'), 'live|' + TODAY); assert.equal(p.get('at'), capture(4)); assert.equal(p.get('sym'), 'AAA');
  assert.equal(p.get('live'), null, 'a completed-window display never follows into the forming window');
  load(makeDay(closed(4)));
  p = both();
  assert.equal(p.get('at'), capture(4), 'the followed completed scan is pinned to its capture too');
  assert.equal(p.get('live'), null);
  load(makeDay([...closed(4), { c: 5, obs: 'zero', forming: true }]), { asof: 2, follow: false });
  p = both();
  assert.equal(p.get('at'), capture(3), 'a manual earlier scan, unchanged');
  load(makeDay([...closed(4), { c: 5, obs: 'finite' }]), { winMode: 'snap', picks: [3, 4] });
  p = both();
  assert.equal(p.get('w'), 'snap'); assert.equal(p.get('p'), capture(4) + ',' + capture(5), 'picked windows keep their snapshot link');
  load(makeDay([...closed(4), { c: 5, obs: 'zero', forming: true }]), { winMode: 'snap', picks: [] });
  p = both();
  assert.equal(p.get('at'), capture(4)); assert.equal(p.get('w'), 'snap'); assert.equal(p.get('p'), capture(4));
});

test('a manual pin holds by capture time across new scans and backfill until Resume Live, a day or a mode change', async () => {
  const forming = (n) => [...closed(n), { c: n + 1, obs: 'zero', forming: true }];
  const follow = (slots) => { state.day = makeDay(slots); state.asof = state.day.T - 1; render(); return view(); }; // app follows a new scan
  let v = load(makeDay(forming(4)));
  assert.equal(v.tag, range(4));
  chip.click(); // the user clicks the current last chip: app.js sets follow=true again
  v = view();
  assert.equal(state.follow, true);
  assert.equal(v.tag, range(5), 'pinned on the forming slot');
  assert.doesNotMatch(v.sub, /latest completed|preview/);
  state.day = makeDay(forming(4)); render(); // a refresh with the same scans
  assert.equal(view().tag, range(5), 'pin survives an unrelated re-render');
  liveBtn.click(); liveBtn.click(); // pause, then resume
  assert.equal(state.follow, true);
  assert.equal(view().tag, range(4), 'Resume Live returns to automatic resolution');
  chip.click();
  assert.equal(view().tag, range(5));
  v = follow(forming(5));
  assert.equal(v.tag, range(5) + ' · pinned', 'first new scan: still the pinned capture');
  assert.match(v.sub, new RegExp(range(5) + ' candle · pinned'));
  v = follow(forming(6));
  assert.equal(v.tag, range(5) + ' · pinned', 'second new scan, now distinguishable from the newest completed one');
  assert.deepEqual(prices(expand('Financial Services')), ['+5%'], 'drill-down rows read the pinned capture');
  opened.length = 0; rendered.host.shadowRoot.querySelector('.rd-stock-sym').click();
  const link = new URLSearchParams(opened[0].slice(opened[0].indexOf('?') + 1));
  assert.equal(link.get('at'), capture(5)); assert.equal(link.get('live'), null, 'pinned links carry the pinned capture');
  liveBtn.click(); liveBtn.click();
  assert.equal(view().tag, range(6), 'Resume Live: back to the newest completed scan');

  // Backfill shifts positions: candle 3 arrives late, so the pinned scan moves from index 3 to index 4.
  load(makeDay([...closed(2), { c: 4, obs: 'finite' }, { c: 5, obs: 'zero', forming: true }]));
  chip.click();
  assert.equal(view().tag, range(5));
  v = follow(forming(5));
  assert.equal(v.tag, range(5) + ' · pinned', 'backfill and a new scan: the same capture stays shown');

  state.win.mode = 'snap'; render();
  assert.equal(pulse.liveFollowState().pin, null, 'a window-mode change ends the pin');
  state.win.mode = 'upto'; chip.click();
  load(makeDay(forming(4), { date: '2026-12-11' }), { follow: false });
  assert.equal(pulse.liveFollowState().pin, null, 'another day ends the pin');
  assert.equal(load(makeDay(forming(4))).tag, range(4), 'and today resolves automatically again');
});

test('a chart click and a hover preview on the panel stay explicit, with no shared hook replaced', () => {
  load(makeDay([...closed(4), { c: 5, obs: 'zero', forming: true }]));
  const plot = () => rendered.host.shadowRoot.getElementById('plotMomentum');
  plot().dispatchEvent(new FakeEvent('click', { clientX: 999 }));
  assert.equal(view().tag, range(5), 'the panel\'s own chart click on the last candle is a manual pin');
  assert.equal(hooks.setAsof, appHook, 'hooks.setAsof is not wrapped or replaced');
  liveBtn.click(); liveBtn.click();
  assert.equal(view().tag, range(4));
  plot().dispatchEvent(new FakeEvent('pointermove', { clientX: 999 }));
  let v = view();
  assert.equal(v.tag, range(5), 'hovering the forming candle previews it');
  assert.match(v.sub, /· preview$/);
  rendered.host.shadowRoot.getElementById('syncStack').dispatchEvent(new FakeEvent('pointerleave'));
  v = view();
  assert.equal(v.tag, range(4), 'leaving the chart returns to the latest completed scan');
  assert.doesNotMatch(v.sub, /preview/);
});

test('pure resolver: never a forming slot, never a blind step back', () => {
  const day = (slots) => makeDay(slots);
  const ready = (d) => (t) => d.stocks.some((m) => Number.isFinite(m.d.add_new[t]) && Number.isFinite(m.d.red_new[t]));
  let d = day([...closed(4), { c: 5, obs: 'zero', forming: true }]);
  assert.equal(pulse.sectorDisplayIndex(d, 4, ready(d)), 3);
  d = day(closed(4));
  assert.equal(pulse.sectorDisplayIndex(d, 3, ready(d)), 3);
  d = day([{ c: 1, forming: true, obs: 'zero' }]);
  assert.equal(pulse.sectorDisplayIndex(d, 0, ready(d)), null);
});
