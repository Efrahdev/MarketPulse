// Expanded NIFTY 50 chart: the OI strip and time capsule (owner, 15 Dec 2026). These tests run the real
// approved-pulse.js, core.js and their imports against a small in-memory DOM (the harness of
// oi_sector_live_follow.test.mjs, plus a dialog and a plot width), so the strip is read from the same render, hover
// and dialog code the page runs. Not a browser test: layout, fonts, colours and the server's reply are outside them.
import test from 'node:test';
import assert from 'node:assert/strict';

// ---------------------------------------------------------------- a minimal DOM (copied from oi_sector_live_follow)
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
// What this file adds to that DOM: plots have a size, and <dialog> opens modally and closes with a close event.
const W = 1000, H = 300;
Object.defineProperty(FakeElement.prototype, 'clientWidth', { get() { return this.classList.contains('plot-area') ? W : 0; } });
Object.defineProperty(FakeElement.prototype, 'clientHeight', { get() { return this.classList.contains('plot-area') ? H : 0; } });
FakeElement.prototype.showModal = function () { this.open = true; };
FakeElement.prototype.close = function () { if (!this.open) return; this.open = false; this.dispatchEvent(new FakeEvent('close')); };
// An animation frame runs at once and reports itself done (0), so each pointer move paints as a browser frame would.
globalThis.requestAnimationFrame = (f) => { f(); return 0; };
Object.assign(globalThis, { scrollY: 0, scrollTo: () => {}, matchMedia: () => ({ matches: true }) });   // reduced motion: close at once
let listenerCount = 0;
const addListener = FakeNode.prototype.addEventListener;
FakeNode.prototype.addEventListener = function (...a) { listenerCount++; return addListener.apply(this, a); };

const base = '../src/market_pulse/web/static/legacy/js/';
const core = await import(base + 'core.js');
const strategy = await import(base + 'strategy.js');
const pulse = await import(base + 'approved-pulse.js');
const { slotPixel } = await import(base + 'precision-pulse.js');
const { state, hooks } = core;
const pct = (v) => core.fmtSigned(v, 2, '%');   // the Participation card's own percent format

// ---------------------------------------------------------------- a stored day: candles 1..6, candle 4 never stored
const TODAY = '2026-12-15', OPEN = 555, CLOSE = 930, TF = 15, PL = 49, PR = 44;
const hhmm = (m) => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
const start = (c) => OPEN + (c - 1) * TF;
const range = (c) => hhmm(start(c)) + '–' + hhmm(start(c) + TF);
/** Group readings per stored scan, deliberately different from scan to scan. Scan of candle 2: zero events (a
 * reading). Scan of candle 3: no OI reading at all. Candle 6 is forming. */
const READ = {
  1: { add_new: 42, red_new: 13, oi_up: 147, oi_n: 217, oi_med: 0.84 },
  2: { add_new: 0, red_new: 0, oi_up: 120, oi_n: 216, oi_med: -0.125 },
  3: { add_new: null, red_new: null },
  5: { add_new: 7, red_new: 61, oi_up: 90, oi_n: 215, oi_med: -1.5 },
  6: { add_new: 3, red_new: 2, oi_up: 100, oi_n: 210, oi_med: 0.01 },
};
function makeDay(candles = [1, 2, 3, 5, 6], { forming = 6, nifty = true } = {}) {
  const scans = candles.map((c) => ({ id: c, time: hhmm(start(c) + TF), tf: TF, candles: c, forming: c === forming, rows: 2,
    start: start(c), label: hhmm(start(c)), range: range(c), span: 1, comparable: true }));
  scans.forEach((x, t) => { x.i = t; });
  const T = scans.length, arr = (f) => candles.map(f);
  const counts = () => ({ add_new: arr(() => 0), red_new: arr(() => 0), add_k: arr(() => 0), red_k: arr(() => 0), ev_both: arr(() => 0), ev_obs: arr(() => 1),
      ev_den: arr(() => 1), ev_src: arr(() => 0), doi: arr(() => 0), bull: arr(() => 0), bear: arr(() => 0), dprice: arr(() => 0), drvol: arr(() => 0), red_pk: arr(() => null) });
  const stock = (sym) => ({ sym, desc: sym, klass: 'stock', sector: 'Financial Services', industry: 'Banks', pres: arr(() => true),
    d: counts(), m: { price_pct: arr(() => 0.1), oi_pct: arr(() => 0.2), oi_added_pct: arr(() => 0), oi_reduced_pct: arr(() => 0), close: arr(() => 100) } });
  const stocks = [stock('AAA'), stock('BBB')];
  const series = candles.map((c) => ({ n: 2, up: 1, down: 1, i_n: 2, i_up: 1, i_down: 1, ...READ[c] }));
  const pc = 25000, k = (c) => pc * (1 + c / 1000);
  const NIFTY = { sym: 'NIFTY', klass: 'index', pres: arr(() => true), d: counts(), m: {
    pd_close: arr(() => pc), candle_open: arr((c) => k(c)), candle_high: arr((c) => k(c) + 20), candle_low: arr((c) => k(c) - 20),
    close: arr((c) => (nifty || c !== 2 ? k(c) + 10 : null)) } };
  const fo = { series };
  const day = { dataset: 'live', date: TODAY, scans, stocks, benchmarks: [NIFTY], indices: [], config: {},
    layout: { sectors: [{ sector: 'Financial Services', map_n: 2 }] },
    groups: { market: { fo: { ...fo, members: ['AAA', 'BBB'] }, all: { ...fo, members: ['AAA', 'BBB'] } }, sector: {}, industry: {} } };
  day.T = T; day.open = OPEN; day.close = CLOSE; day.tf = TF; day.xs = scans.map((x) => x.start);
  day.stockBy = Object.fromEntries(stocks.map((x) => [x.sym, x])); day.benchBy = { NIFTY }; day.secLayout = {};
  day.cols = Array.from({ length: 25 }, (_, i) => OPEN + (i + 1) * TF); day.quality = scans.map(() => null); day.log = scans.map(() => null);
  return day;
}
const rendered = { host: null };
function render() {
  const later = [];
  rendered.host = pulse.approvedPulse(core.A(), later, { keyRows: () => [] });
  doc.body.replaceChildren(rendered.host);
  for (const f of later) f();
  return rendered.host;
}
const asked = [];
hooks.render = render;
hooks.setAsof = (t) => { asked.push(t); state.asof = t; render(); };
function load(day, { asof = day.T - 1, winMode = 'upto', picks = [] } = {}) {
  state.meta = { today_ist: TODAY, config: { pulse_steady_min_score: 80, vitals: {}, sector_codes: { 'Financial Services': 'FIN' }, thin_group_n: 3, rvol_active: 120 } };
  state.version = 1; state.scope = 'fo'; state.tab = 'pulse';
  state.day = day; state.dayKey = 'live|' + day.date; state.follow = true; state.asof = asof;
  state.win.mode = winMode; state.win.picks = picks; state.win.day = state.dayKey;
  if (!strategy.cache.strategy) strategy.cache.strategy = { data: { intraday: null, intraday_history: [] }, at: Date.now() + 1e9, v: 1, busy: false };
  return render();
}
const sh = () => rendered.host.shadowRoot, $ = (id) => sh().getElementById(id);
const strip = () => {
  const el = sh().querySelector('.price-oi'), q = (c) => el.querySelector(c).textContent;
  const v = el.querySelectorAll('.poi-v').map((x) => x.textContent);
  return { time: q('.poi-time'), chip: q('.poi-chip'), added: v[0], reduced: v[1], up: v[2], med: v[3] };
};
const cap = () => { const g = $('plotPrice').querySelector('.price-time-cap'); return g && { shown: g.getAttribute('visibility') === 'visible', text: g.lastChild.textContent, at: Number(g.getAttribute('transform').match(/translate\(([-\d.]+)/)?.[1]) }; };
const guide = () => Number($('plotPrice').querySelector('.plot-alignment-guide').getAttribute('x1'));
const px = (c) => slotPixel(start(c), OPEN, CLOSE, W, TF, PL, PR);   // centre of candle c's slot
const move = (c, dx = 0) => $('plotPrice').dispatchEvent(new FakeEvent('pointermove', { clientX: px(c) + dx }));
const openDlg = () => sh().querySelector('.price-expand').dispatchEvent(new FakeEvent('click'));

test('pure: slotAt is slotPixel\'s inverse across every slot, edges included; nothing outside the session', () => {
  const pitch = (W - PL - PR) * TF / (CLOSE - OPEN);
  for (let c = 1; c <= 25; c++) {
    for (const dx of [0, -pitch / 2 + 0.01, pitch / 2 - 0.01]) assert.equal(pulse.slotAt(px(c) + dx, W, OPEN, CLOSE, TF), start(c), 'candle ' + c + ' at ' + dx);
  }
  assert.equal(pulse.slotAt(PL - 1, W, OPEN, CLOSE, TF), null);
  assert.equal(pulse.slotAt(W - PR + 1, W, OPEN, CLOSE, TF), null);
  assert.equal(pulse.slotAt(500, PL + PR, OPEN, CLOSE, TF), null);
});
test('pure: a slot between drawn candles with no scan is a gap; outside the drawn span it is not', () => {
  const xs = [1, 2, 3, 5, 6].map(start), ts = [0, 1, 2, 3, 4];
  assert.equal(pulse.gapAt(start(4), ts, xs), start(4));
  for (const c of [1, 2, 3, 5, 6]) assert.equal(pulse.gapAt(start(c), ts, xs), null);
  assert.equal(pulse.gapAt(start(7), ts, xs), null);           // after the last candle drawn: keeps the nearest
  assert.equal(pulse.gapAt(start(4), [0, 1, 2], xs), null);    // Up to candle 3: candle 4's slot is after the drawn span
  assert.equal(pulse.gapAt(null, ts, xs), null);
  assert.equal(pulse.gapAt(start(4), [], xs), null);
});
test('pure: the readout is the stored scan\'s own fields; 0 stays 0, missing stays null; a gap reads nothing', () => {
  const day = makeDay(), q = (t) => day.groups.market.fo.series[t];
  assert.deepEqual(pulse.oiReadout(day, 0, q(0), null, TF), { kind: 'scan', time: '09:15', range: '09:15–09:30', forming: false, add: 42, red: 13, up: 147, n: 217, med: 0.84 });
  const zero = pulse.oiReadout(day, 1, q(1), null, TF);
  assert.equal(zero.add, 0); assert.equal(zero.red, 0);
  const none = pulse.oiReadout(day, 2, q(2), null, TF);
  assert.deepEqual([none.add, none.red, none.up, none.n, none.med], [null, null, null, null, null]);
  assert.equal(pulse.oiReadout(day, 4, q(4), null, TF).forming, true);
  assert.deepEqual(pulse.oiReadout(day, 1, q(1), start(4), TF), { kind: 'gap', time: '10:00', range: '10:00–10:15', forming: false, add: null, red: null, up: null, n: null, med: null });
  assert.equal(pulse.oiReadout(day, null, {}, null, TF).kind, 'none');
  const pre = { ...day, scans: day.scans.map((x, t) => (t === 0 ? { ...x, candles: 0 } : x)) };
  assert.equal(pulse.oiReadout(pre, 0, q(0), null, TF).add, null);   // no candle counted yet: no events, as on the card
  const last = { ...day, close: start(1) + 10 };
  assert.equal(pulse.oiReadout(last, 0, q(0), start(1), TF).range, '09:15–09:25');   // a short final slot ends at the close
});

test('compact card is unchanged: no strip in view, no capsule, guide at the candle', () => {
  load(makeDay());
  assert.equal(sh().querySelectorAll('.price-oi').length, 1);
  assert.equal(sh().querySelector('.price-oi').parentNode, $('priceDlg'), 'the strip lives in the dialog only');
  assert.equal($('priceDlg').open, undefined);
  assert.equal($('plotPrice').querySelector('.price-time-cap'), null);
  move(2);
  assert.equal(guide(), px(2));
  assert.equal($('lgAdded').textContent, '+0');
});

test('expanded: hover reads each stored candle exactly, by its start time, and rests on the last candle', () => {
  load(makeDay());
  openDlg();
  assert.equal($('priceDlg').open, true);
  assert.deepEqual(strip(), { time: range(6), chip: 'Forming', added: '+3', reduced: '−2', up: '100/210', med: pct(0.01) });
  assert.deepEqual(cap(), { shown: true, text: '10:30', at: px(6) });
  const pitch = (W - PL - PR) * TF / (CLOSE - OPEN);
  for (const dx of [0, -pitch / 2 + 0.5, pitch / 2 - 0.5]) {
    move(1, dx);
    assert.deepEqual(strip(), { time: range(1), chip: '', added: '+42', reduced: '−13', up: '147/217', med: pct(0.84) }, 'anywhere in candle 1: ' + dx);
    assert.equal(cap().text, '09:15'); assert.equal(cap().at, px(1)); assert.equal(guide(), px(1));
  }
  move(2);
  assert.deepEqual(strip(), { time: range(2), chip: '', added: '+0', reduced: '−0', up: '120/216', med: pct(-0.125) }, 'zero is a reading');
  move(3);
  assert.deepEqual(strip(), { time: range(3), chip: '', added: '—', reduced: '—', up: '—', med: '—' }, 'missing is a dash, never 0');
  move(5);
  assert.deepEqual(strip(), { time: range(5), chip: '', added: '+7', reduced: '−61', up: '90/215', med: pct(-1.5) });
  sh().querySelector('.price-dlg-body').dispatchEvent(new FakeEvent('pointerleave'));
  assert.equal(strip().time, range(6), 'pointer out: back to the candle the guide rests on');
});

test('expanded: a missing candle reads "No scan", never its neighbour, and a click there selects nothing', () => {
  load(makeDay());
  openDlg();
  move(4);
  assert.deepEqual(strip(), { time: range(4), chip: 'No scan', added: '—', reduced: '—', up: '—', med: '—' });
  assert.deepEqual(cap(), { shown: true, text: '10:00', at: px(4) });
  assert.equal(guide(), px(4), 'the guide stands on the empty slot');
  const before = asked.length;
  $('plotPrice').dispatchEvent(new FakeEvent('click', { clientX: px(4) }));
  assert.equal(asked.length, before);
  move(5);
  assert.equal(strip().time, range(5));
  for (const [key, c] of [['ArrowLeft', 3], ['ArrowRight', 5]]) {   // a key from the empty slot selects the candle on that side
    if (!$('priceDlg').open) openDlg();
    move(4);
    $('plotPrice').dispatchEvent(new FakeEvent('keydown', { key }));
    assert.equal(asked.at(-1), [1, 2, 3, 5, 6].indexOf(c), key);
    assert.equal(strip().time, range(c), key + ' reads the selected candle, not the gap');
    load(makeDay());
  }
  openDlg();
  move(8);   // past the last candle: the nearest candle, as on every chart
  assert.equal(strip().time, range(6));
});

test('expanded: a candle with OI readings but no NIFTY prices says so and still shows its readings', () => {
  load(makeDay(undefined, { nifty: false }));
  openDlg(); move(2);
  assert.deepEqual(strip(), { time: range(2), chip: 'No NIFTY candle', added: '+0', reduced: '−0', up: '120/216', med: pct(-0.125) });
});

test('Snapshot with several picked candles: the strip reads the hovered scan alone, never the combined window', () => {
  load(makeDay(), { asof: 3, winMode: 'snap', picks: [0, 3] });
  assert.equal($('lgAdded').textContent, '+' + (42 + 7), 'the Participation card shows the two picks added together');
  openDlg();
  assert.deepEqual(strip(), { time: range(5), chip: '', added: '+7', reduced: '−61', up: '90/215', med: pct(-1.5) });
  move(1);
  assert.equal(strip().added, '+42');
  move(2);
  assert.deepEqual(strip(), { time: range(2), chip: '', added: '+0', reduced: '−0', up: '120/216', med: pct(-0.125) }, 'a stored candle that was not picked still reads its own scan');
  move(6);
  assert.equal(strip().time, range(5), 'Up to the selected candle: nothing after it is drawn or read');
});

test('hover in the dialog does not redraw the hidden sector panel; closing puts everything back in step', () => {
  load(makeDay());
  const tag = $('sectorCandleTag').textContent;
  openDlg();
  const ledger = $('sectorBody'), kids = ledger.childNodes;
  move(1); move(2); move(5);
  assert.equal($('sectorCandleTag').textContent, tag);
  assert.equal(ledger.childNodes, kids, 'no sector rebuild per hover');
  $('plotPrice').dispatchEvent(new FakeEvent('keydown', { key: 'Escape' }));
  assert.equal($('priceDlg').open, false);
  assert.equal($('plotPrice').parentNode.classList.contains('band-price'), true);
  assert.equal($('sectorCandleTag').textContent, tag);
  assert.equal(guide(), px(6), 'the guide returns to the selected candle');
  assert.equal($('plotPrice').querySelector('.price-time-cap'), null, 'no capsule on the compact card');
});

test('open and close many times, and a live data render while open: one strip, no listener growth, no stale values', () => {
  load(makeDay());
  openDlg();
  sh().querySelector('.price-dlg-x').dispatchEvent(new FakeEvent('click'));
  const base = listenerCount;
  for (let i = 0; i < 5; i++) { openDlg(); move(i % 2 ? 1 : 5); sh().querySelector('.price-dlg-x').dispatchEvent(new FakeEvent('click')); }
  assert.equal(listenerCount, base, 'opening, hovering and closing add no listener');
  assert.equal(sh().querySelectorAll('.price-oi').length, 1);
  openDlg(); move(1);
  const old = rendered.host;
  // A new candle arrives: Home renders again with the dialog open (it reopens at once).
  READ[7] = { add_new: 5, red_new: 4, oi_up: 101, oi_n: 211, oi_med: 0.02 };
  load(makeDay([1, 2, 3, 5, 6, 7], { forming: 7 }));
  assert.equal(old.isConnected, false);
  assert.equal($('priceDlg').open, true, 'still expanded after the data render');
  assert.equal(sh().querySelectorAll('.price-oi').length, 1);
  assert.deepEqual(strip(), { time: range(7), chip: 'Forming', added: '+5', reduced: '−4', up: '101/211', med: pct(0.02) }, 'the new render reads the new day');
  assert.deepEqual(strip().time === range(6), false);
  move(6);
  assert.deepEqual(strip(), { time: range(6), chip: '', added: '+3', reduced: '−2', up: '100/210', med: pct(0.01) }, 'candle 6 has closed in the new day');
  delete READ[7];
});

test('source guards: the hover helpers fetch, time and listen to nothing, and the strip reads the stored scan', async () => {
  const src = pulse.oiReadout.toString() + pulse.slotAt.toString() + pulse.gapAt.toString();
  assert.ok(!/fetch|api\(|setTimeout|setInterval|addEventListener|gNow|comb|querySelector/.test(src));
  const { readFile } = await import('node:fs/promises');
  const file = await readFile(new URL(base + 'approved-pulse.js', import.meta.url), 'utf8');
  assert.match(file, /const read=t=>t>=0\?st\(group,t\):\{\};/, 'read(t) is the stored scan of the raw day');
  assert.match(file, /oiReadout\(raw,t,t==null\?\{\}:read\(t\),gap,tf\)/, 'the strip reads read(t), never the window');
});
