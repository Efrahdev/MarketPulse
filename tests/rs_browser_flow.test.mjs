// Relative Strength in a page that behaves like Windows Chrome (14 Dec 2026, Windows acceptance of 704c969).
// Three defects found in native Chrome at 1440x900, reproduced here and fixed:
//   1. Enter in the chart's search field threw NotFoundError ("node moved in blur event"): drawing the tab moves the
//      chart into the new page; Chrome fires change and blur on the focused field during that move; the change ran a
//      second search and a nested redraw moved the chart again, so the first move failed.
//   2. A day picked on the dashboard left the previous chart on screen until the whole day had loaded, and the
//      address kept the old day; Show moved the picker but the chart waited the same way.
//   3. The DOM writes a null child as the text "null", so an absent note showed as "null".
// The page model below is a small stand-in written for this test, not a browser: it moves nodes, fires change then
// blur synchronously on a focused field taken out of the document, throws NotFoundError when a node is moved again
// inside that event, and writes null children as "null". The dashboard shell mirrors app.js render() and the day
// picker's change handler (checked against app.js below). Fixtures are invented. Run: node --test tests/rs_browser_flow.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// A small document stand-in that behaves like Chrome where it matters here.
function chromeDocument() {
  const doc = { activeElement: null, listeners: {} };
  class Ev { constructor(type, o = {}) { this.type = type; this.bubbles = !!o.bubbles; this.defaultPrevented = false; this.key = o.key; this.inputType = o.inputType; } preventDefault() { this.defaultPrevented = true; } }
  class Node {
    constructor(tag) { this.tagName = tag; this.nodeName = tag; this.children = []; this.attrs = {}; this.style = { setProperty() {} }; this.dataset = {}; this.listeners = {}; this.parentNode = null; this._text = ''; this.hidden = false; this.disabled = false; this._value = '';
      this.classList = { set: new Set(), add: (...c) => c.forEach((x) => this.classList.set.add(x)), remove: (c) => this.classList.set.delete(c), toggle: (c, on) => { if (on === undefined ? !this.classList.set.has(c) : on) this.classList.set.add(c); else this.classList.set.delete(c); }, contains: (c) => this.classList.set.has(c) };
    }
    get value() { if (this.tagName === 'select') { return this._value; } return this._value; }
    set value(v) { if (this.tagName === 'select') { const o = this.all().find((n) => n.tagName === 'option' && (n._value || n.attrs.value || n.textContent) === String(v)); this._value = o ? String(v) : ''; } else this._value = String(v); }
    get id() { return this.attrs.id; } set id(v) { this.attrs.id = v; }
    get root() { let n = this; while (n.parentNode) n = n.parentNode; return n; }
    get isConnected() { return this.root === doc.documentElement; }
    contains(n) { for (let x = n; x; x = x.parentNode) if (x === this) return true; return false; }
    // Chrome: taking a subtree that holds the focused element out of the document fires change (an edited field) and
    // blur on that element synchronously, before the node is inserted at its new place.
    _detach(n) {
      const a = doc.activeElement;
      const p = n.parentNode;
      if (p) { p.children = p.children.filter((c) => c !== n); n.parentNode = null; }
      if (a && n.contains(a) && p && (p.isConnected || p === doc.documentElement)) {
        doc.activeElement = null;
        if (a._focusValue !== undefined && a._focusValue !== a._value) { a._focusValue = undefined; a.dispatchEvent(new Ev('change', { bubbles: true })); }
        a._focusValue = undefined;
        a.dispatchEvent(new Ev('blur'));
      }
    }
    _insert(n) {
      const k = n === null || n === undefined || typeof n !== 'object' ? doc.createTextNode(String(n)) : n;   // the DOM writes null as "null"
      if (k.parentNode) {
        this._detach(k);
        if (k.parentNode) { const e = new Error("Failed to execute 'append' on 'Element': The node to be inserted is not a child of this node (moved in a blur event)."); e.name = 'NotFoundError'; throw e; }
      }
      k.parentNode = this; this.children.push(k);
    }
    append(...k) { for (const c of k) this._insert(c); }
    appendChild(c) { this._insert(c); return c; }
    removeChild(n) { this._detach(n); return n; }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    replaceChildren(...k) { for (const c of [...this.children]) this._detach(c); this.append(...k); }
    replaceWith(n) { const p = this.parentNode; if (!p) return; const i = p.children.indexOf(this); this._detach(this); p.children.splice(i, 0, n); n.parentNode = p; }
    insertBefore(n, ref) { if (!ref) return this.appendChild(n); if (n.parentNode) this._detach(n); const i = this.children.indexOf(ref); this.children.splice(i, 0, n); n.parentNode = this; return n; }
    get firstChild() { return this.children[0] || null; } get lastChild() { return this.children.at(-1) || null; }
    setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') { this.classList.set.clear(); for (const c of String(v).split(/\s+/)) if (c) this.classList.add(c); } if (k === 'value' && this.tagName !== 'option') this._value = String(v); }
    getAttribute(k) { return this.attrs[k] ?? null; } removeAttribute(k) { delete this.attrs[k]; } hasAttribute(k) { return k in this.attrs; }
    addEventListener(t, f) { (this.listeners[t] ||= []).push(f); } removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter((x) => x !== f); }
    dispatchEvent(e) { e.target ||= this; for (let n = this; n; n = e.bubbles ? n.parentNode : null) { e.currentTarget = n; for (const f of [...(n.listeners[e.type] || [])]) f.call(n, e); if (n === doc.documentElement && e.bubbles) for (const f of doc.listeners[e.type] || []) f(e); } return !e.defaultPrevented; }
    focus() { if (!this.isConnected) return; if (doc.activeElement && doc.activeElement !== this) { const a = doc.activeElement; doc.activeElement = null; if (a._focusValue !== undefined && a._focusValue !== a._value) a.dispatchEvent(new Ev('change', { bubbles: true })); a._focusValue = undefined; a.dispatchEvent(new Ev('blur')); } doc.activeElement = this; this._focusValue = this._value; }
    blur() { if (doc.activeElement === this) { doc.activeElement = null; if (this._focusValue !== undefined && this._focusValue !== this._value) this.dispatchEvent(new Ev('change', { bubbles: true })); this._focusValue = undefined; this.dispatchEvent(new Ev('blur')); } }
    set textContent(t) { for (const c of [...this.children]) this._detach(c); this._text = String(t); } get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
    set innerHTML(t) { this.textContent = ''; } set className(c) { this.setAttribute('class', c); } get className() { return this.attrs.class || ''; }
    get clientWidth() { return 820; } get offsetWidth() { return 200; } get offsetHeight() { return 80; } get scrollWidth() { return 0; }
    getBoundingClientRect() { return { left: 0, top: 0, width: 820, height: 492, right: 820, bottom: 492 }; }
    getComputedTextLength() { return this._text.length * 6; }
    closest(sel) { for (let n = this; n; n = n.parentNode) if (n.matches && n.matches(sel)) return n; return null; }
    matches(sel) { return sel.split(',').some((s) => { s = s.trim(); if (s.startsWith('.')) return this.classList.contains(s.slice(1)); if (s.startsWith('#')) return this.attrs.id === s.slice(1); return this.tagName === s; }); }
    all() { return [this, ...this.children.flatMap((c) => c.all())]; }
    querySelectorAll(sel) { return this.all().slice(1).filter((n) => n.matches(sel)); }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    cloneNode() { return new Node(this.tagName); }
    scrollIntoView() {}
  }
  doc.Node = Node; doc.Event = Ev;
  doc.createElement = (t) => new Node(t); doc.createElementNS = (_, t) => new Node(t);
  doc.createTextNode = (t) => Object.assign(new Node('#text'), { _text: String(t) });
  doc.documentElement = new Node('html'); doc.body = new Node('body'); doc.documentElement.append(doc.body);
  doc.getElementById = (id) => doc.documentElement.all().find((n) => n.attrs.id === id) || null;
  doc.querySelectorAll = (s) => doc.documentElement.querySelectorAll(s); doc.querySelector = (s) => doc.documentElement.querySelector(s);
  doc.addEventListener = (t, f) => (doc.listeners[t] ||= []).push(f);
  doc.visibilityState = 'visible'; doc.readyState = 'complete';
  return doc;
}
const doc = chromeDocument();
globalThis.document = doc; globalThis.Node = doc.Node; globalThis.Event = doc.Event;
const loc = { pathname: '/', search: '', hash: '#rotation' };
globalThis.location = loc;
globalThis.history = { replaceState: (_, __, u) => { loc.hash = u.slice(u.indexOf('#')); }, pushState: (_, __, u) => { loc.hash = u.slice(u.indexOf('#')); } };
const LS = new Map();
globalThis.localStorage = { getItem: (k) => (LS.has(k) ? LS.get(k) : null), setItem: (k, v) => LS.set(k, v), removeItem: (k) => LS.delete(k) };
const JS = new URL('../src/market_pulse/web/static/legacy/js/', import.meta.url);
const read = (name) => readFileSync(new URL(name, JS), 'utf8');
const M = await import(new URL('rs-model.js', JS));

// ---------------------------------------------------------------- fixtures (as in rs_workspace.test.mjs)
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

const asked = [];
globalThis.window = { addEventListener() {}, scrollY: 0, scrollTo() {}, innerWidth: 1440, open: () => null,
  MP_SNAPSHOT: { api: async (path) => {
    asked.push(path);
    const u = new URL(path, 'https://sample.invalid');
    if (u.pathname === '/api/rotation/atlas') return atlas();
    if (u.pathname === '/api/rotation/atlas/status') return { atlas: status() };
    if (u.pathname === '/api/rotation/workspace' && u.searchParams.get('prepared') === '1') return reply();
    return new Promise(() => {});       // the Leadership migration card's own reply stays loading: not under test here
  } } };
globalThis.requestAnimationFrame = (f) => { f(); return 1; }; globalThis.cancelAnimationFrame = () => {};
const core = await import(new URL('core.js', JS)), R = await import(new URL('rotation.js', JS)), { h } = await import(new URL('util.js', JS));
const { state, hooks } = core;
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); };

// ---------------------------------------------------------------- the dashboard shell (app.js render and day picker)
const DAYS = ['2026-12-14', '2026-12-11', '2026-12-10'];          // newest stored day later than the freeze 2026-12-11
state.meta = { config: {}, today_ist: '2026-12-15', version: 1, days: DAYS.map((date) => ({ dataset: 'live', date, scans: 1, eod: true })) };
state.tab = 'rotation'; state.scope = 'fo';
const daySel = h('select', { id: 'daySel' }, ...DAYS.map((d) => h('option', { value: 'live|' + d, text: d })));
const main = h('main', { id: 'main' });
doc.body.append(daySel, main);
const errors = [];
let renders = 0, pickingDay = null;
function render() {
  renders++;
  daySel.value = pickingDay || state.dayKey;                       // renderHeader: the picker shows the pick while it loads
  const el = h('div', { class: 'view view-' + state.tab });
  const later = [];
  try { R.renderRotation(el, later); } catch (e) {
    errors.push(e);
    el.replaceChildren(h('div', { class: 'card pad' }, h('h2', { text: 'This view could not be drawn' }), h('p', { class: 'muted', text: String(e.message) })));
  }
  main.replaceChildren(el);
  for (const f of later) f();
}
hooks.render = render;
const loads = {}, pending = [];
const dayOf = (date) => ({ T: 1, date, dataset: 'live', scans: [{ time: '15:30', label: 'EOD', eod: true }] });
let dayRequest = 0;
function loadDay(key) {      // as core.js loadDay: an answer to a request that is no longer the newest is dropped
  const date = key.split('|')[1], request = ++dayRequest;
  return new Promise((res, rej) => { pending.push(loads[date] = { date, ok: () => { if (request !== dayRequest) return res(false); state.day = dayOf(date); state.dayKey = key; state.asof = 0; res(true); }, fail: () => rej(new Error('busy')) }); });
}
daySel.addEventListener('change', async (ev) => {
  const key = ev.target.value;
  if (!key.includes('|')) return;
  state.follow = false;
  state.requestedDay = key; pickingDay = key;
  try { if (await loadDay(key)) render(); }
  catch (e) { if (state.requestedDay === key) { pickingDay = null; render(); } }
  finally { if (state.requestedDay === key) state.requestedDay = null; if (pickingDay === key) pickingDay = null; }
});
const by = (cls) => main.all().find((n) => n.classList.contains(cls));
const shown = () => { const p = by('rsx-a-stage'); return !!p && !p.hidden && !!by('rsx-plot'); };   // Field hides the chart stage on refusal
const dots = () => main.all().filter((n) => n.tagName === 'circle' && n.classList.contains('rsx-dot')).length;
const pick = async (date) => { daySel.value = 'live|' + date; daySel.dispatchEvent(new Event('change', { bubbles: true })); await flush(); };
const land = async (date) => { loads[date].ok(); await flush(); };
async function start(day = '2026-12-14') {
  state.dayKey = 'live|' + day; state.day = dayOf(day); pickingDay = null; state.requestedDay = null;
  Object.assign(R.rvState(), { sc: 'sectors', hz: 20, sym: null, sel: null, query: '', match: '', clk: 'daily' });
  render(); await flush(); render(); await flush();
  errors.length = 0;
}

// ---------------------------------------------------------------- the stand-in behaves like Chrome where it matters
test('the page stand-in: a moved focused field fires change then blur at once; moving the node again inside throws', () => {
  const a = h('div', {}), b = h('div', {}), c = h('div', {}), box = h('div', {}), field = h('input', {});
  doc.body.append(a, c); box.append(field); a.append(box);
  const seen = [];
  field.addEventListener('change', () => { seen.push('change'); b.append(box); });
  field.addEventListener('blur', () => seen.push('blur'));
  field.focus(); field.value = 'X';
  assert.throws(() => c.append(box), (e) => e.name === 'NotFoundError');
  assert.deepEqual(seen, ['change', 'blur']);
  const n = h('p', {}); n.append(null);
  assert.equal(n.textContent, 'null', 'like the DOM, a null child is written as "null"');
  a.remove(); c.remove();
});
test('the shell mirrors app.js: a new view each render inside a guard, then into #main; the picker notes the pick before loading', () => {
  const app = read('app.js');
  assert.match(app, /const el = existingLedger \|\| h\('div', \{ class: 'view view-' \+ state\.tab \}\);\s*try \{/);
  assert.match(app, /catch \(e\) \{\s*console\.error\(e\);\s*el\.replaceChildren\(h\('div', \{ class: 'card pad' \}, h\('h2', \{ text: 'This view could not be drawn' \}\)/);
  assert.match(app, /if \(!existingLedger\) \$\('main'\)\.replaceChildren\(el\);/);
  assert.match(app, /RENDER\[state\.tab\]\(el, later\)[\s\S]{0,600}replaceChildren\(el\);\s*for \(const f of later\)/, 'the view\'s after-insertion steps run once the new view is in #main');
  assert.match(app, /const sel = \$\('daySel'\), shownKey = pickingDay \|\| state\.dayKey;/);
  assert.match(read('core.js'), /const request = \+\+dayRequest;[\s\S]{0,900}if \(request !== dayRequest\) return false;/, 'core.js drops an answer that is no longer the newest request');
  assert.match(app, /state\.requestedDay = key;\s*pickingDay = key; dayNote = '';[\s\S]{0,400}if \(await loadDay\(key\)\) \{\s*state\.asof = Math\.max\(0, RD\(\)\.T - 1\);\s*render\(\);/);
});

// ---------------------------------------------------------------- 1. search Enter while the page is redrawn
test('Windows Chrome 704c969: Enter in the focused search field finds the stock once, with no NotFoundError', async () => {
  await start();
  R.rvState().sc = 'stocks'; render(); await flush();
  const field = by('rsx-a-search-input');
  field.focus(); field.value = 'HDFCBANK';
  const before = renders;
  field.dispatchEvent(Object.assign(new Event('keydown', { bubbles: true }), { key: 'Enter' }));
  await flush();
  assert.deepEqual(errors.map((e) => e.name), [], 'no error while the chart moves into the new page');
  assert.ok(!/could not be drawn/.test(main.textContent));
  assert.equal(renders - before, 1, 'one redraw: the change Chrome fires for the same text neither searches again nor redraws inside the redraw');
  assert.equal(R.rvState().sym, 'HDFCBANK');
  assert.match(by('rsx-a-insp-name').textContent, /^HDFCBANK/, 'its card is open');
  assert.equal(main.all().filter((n) => n.tagName === 'circle' && n.classList.contains('rsx-on')).length, 1, 'exactly one point focused');
  assert.ok(by('rsx-a') ? by('rsx-a').isConnected : main.querySelector('.rsx-plot').isConnected, 'the chart stays in the page');
});
test('a redraw asked for while the tab is being drawn runs once, after it', async () => {
  await start();
  R.rvState().sc = 'stocks'; render(); await flush();
  const field = by('rsx-a-search-input');
  field.focus(); field.value = 'HDF';                                // a partial name: the change finds matches
  const before = renders;
  render();                                                          // the page redraws around the edited field
  await flush();
  assert.deepEqual(errors, []);
  assert.equal(renders - before, 2, 'the redraw, then the one the field asked for');
  assert.equal(R.rvState().match, 'HDF');
});

// ---------------------------------------------------------------- 2. the dashboard date
test('Windows Chrome 704c969: a picked older day withdraws the chart at once, refuses after loading, and the address follows', async () => {
  await start();
  assert.ok(shown() && dots() === 2, 'the newest stored day shows the latest freeze');
  const clk = R.rvState().clk;
  await pick('2026-12-10');
  assert.ok(!shown(), 'withdrawn as soon as the day is picked, before the day has loaded');
  assert.equal(dots(), 0);
  assert.match(by('rsx-gate').textContent, /published only for the latest completed session, 2026-12-11.*2026-12-10/);
  await land('2026-12-10');
  assert.ok(!shown());
  assert.ok(by('rsx-jump'), 'Show is offered');
  assert.match(loc.hash, /day=live\|2026-12-10/, 'the address carries the loaded day');
  assert.equal(R.rvState().clk, clk, 'the Leadership migration clock is unchanged');
  assert.deepEqual(errors, []);
});
test('Windows Chrome 704c969: Show moves the picker and draws the freeze with no extra click; the address and clock follow', async () => {
  await start();
  await pick('2026-12-10'); await land('2026-12-10');
  const clk = R.rvState().clk, button = by('rsx-jump');
  button.focus();
  button.dispatchEvent(new Event('click', { bubbles: true }));
  await flush();
  assert.equal(daySel.value, 'live|2026-12-11', 'the picker is on the freeze day');
  assert.ok(shown(), 'drawn at once, while the day loads');
  assert.equal(dots(), 2);
  await land('2026-12-11');
  assert.ok(shown());
  assert.match(loc.hash, /day=live\|2026-12-11/);
  assert.equal(R.rvState().clk, clk);
  assert.deepEqual(errors, []);
});
test('a pick that fails to load puts the chart back with the picker on the loaded day', async () => {
  await start();
  await pick('2026-12-10');
  assert.ok(!shown());
  loads['2026-12-10'].fail(); await flush();
  assert.equal(daySel.value, 'live|2026-12-14');
  assert.ok(shown(), 'the loaded day’s chart again');
  assert.match(main.textContent, /no Atlas freeze yet/);
});

// ---------------------------------------------------------------- 3. no "null" on the page
test('Windows Chrome 704c969: no "null" text, on the freeze day, on a newer day, refused, or loading', async () => {
  await start('2026-12-11');
  assert.ok(shown());
  assert.ok(!/null/.test(main.textContent), 'freeze day: no note, no "null"');
  await start('2026-12-14');
  assert.match(main.textContent, /no Atlas freeze yet/);
  assert.ok(!/null/.test(main.textContent));
  await pick('2026-12-10'); await land('2026-12-10');
  assert.ok(!/null/.test(main.textContent), 'refused: no "null"');
  R.rvState().sc = 'stocks'; await start('2026-12-11');
  R.rvState().sc = 'stocks'; render(); await flush();
  assert.ok(!/null/.test(main.textContent), 'stocks footer: no "null"');
});

// ---------------------------------------------------------------- 4. keyboard focus across redraws (Windows Chrome, 5e587fe)
// Native harness: after Explore group, focus the chart, ArrowRight, Enter: expected one focused point, got none (7/8).
// Every redraw moves the chart into the new page, and Chrome takes focus off a moved element, so a redraw between
// focusing the chart and the key presses (an answer arriving) sent the keys to the page body. Keys here go to whatever
// holds focus, as in a browser.
const key = (k) => { const t = doc.activeElement || doc.body; t.dispatchEvent(Object.assign(new Event('keydown', { bubbles: true }), { key: k })); };
const count = (cls) => main.all().filter((n) => n.tagName === 'circle' && n.classList.contains(cls)).length;   // points and rings are circles; a focused fact row also carries rsx-on
test('Windows Chrome 5e587fe: the focused chart keeps focus across redraws, so ArrowRight then Enter focus one point', async () => {
  await start();
  Object.assign(R.rvState(), { sc: 'stocks', sel: 'sector:banks', sym: null }); render(); await flush();   // Explore group
  const svg = by('rsx-svg');
  svg.focus();
  render(); await flush();                                           // a background redraw before the keys
  assert.equal(doc.activeElement, svg, 'the chart still holds keyboard focus after a redraw');
  key('ArrowRight');
  assert.equal(count('rsx-active'), 1, 'the arrow rings one point');
  key('Enter'); await flush();
  assert.deepEqual(errors.map((e) => e.message), []);
  assert.equal(count('rsx-on'), 1, 'Enter focuses exactly one point');
  assert.ok(R.rvState().sym, 'its card opens');
  assert.equal(doc.activeElement, by('rsx-svg'), 'focus stays on the chart after the redraw Enter asks for');
  const was = R.rvState().sym;
  key('ArrowRight'); key('Enter'); await flush();
  assert.equal(count('rsx-on'), 1, 'arrows keep working after Enter');
  assert.notEqual(R.rvState().sym, was, 'the next point is focused');
});
test('focus is put back only inside the chart, and never taken from a control focused meanwhile', async () => {
  await start();
  R.rvState().sc = 'stocks'; render(); await flush();
  const field = by('rsx-a-search-input');
  field.focus(); field.value = 'HDFCBANK';
  key('Enter'); await flush();
  assert.equal(doc.activeElement, by('rsx-a-search-input'), 'the search field keeps focus after its search redraws the tab');
  assert.equal(R.rvState().sym, 'HDFCBANK');
  daySel.focus(); render(); await flush();
  assert.equal(doc.activeElement, daySel, 'a control outside the chart keeps focus');
  doc.activeElement = null; render(); await flush();
  assert.equal(doc.activeElement, null, 'nothing focused before the redraw: nothing focused after');
});

// ---------------------------------------------------------------- 5. rapid switching with the day answers held back
test('rapid date switching with every day answer held, then released newest request first: no old coordinates survive or return', async () => {
  await start();
  const pos = () => Object.fromEntries(main.all().filter((n) => n.tagName === 'circle' && n.classList.contains('rsx-dot')).map((c) => [c.attrs['data-key'], c.style.transform]));
  const base = pos();
  assert.ok(Object.keys(base).length > 0);
  pending.length = 0;
  const seen = [];
  const look = (label) => { const d = daySel.value.split('|')[1], p = pos(); seen.push(label); return { d, p }; };
  for (const date of ['2026-12-10', '2026-12-11', '2026-12-10', '2026-12-14']) {
    await pick(date);
    const { d, p } = look('pick ' + date);
    if (d < '2026-12-11') { assert.equal(Object.keys(p).length, 0, `picked ${d}: nothing drawn before its answer`); assert.ok(!shown()); }
    else assert.deepEqual(p, base, `picked ${d}: drawn at once at the freeze's own positions`);
  }
  assert.equal(pending.length, 4, 'four day answers held');
  for (const ld of [...pending].reverse()) {                        // newest request first: the stale answers land last
    ld.ok(); await flush();
    const { d, p } = look('release ' + ld.date);
    assert.equal(d, '2026-12-14', 'the picker stays on the last pick');
    assert.deepEqual(p, base, `after the ${ld.date} answer: the freeze's own positions, nothing older`);
  }
  assert.equal(state.dayKey, 'live|2026-12-14', 'the stale answers did not replace the loaded day');
  assert.deepEqual(errors.map((e) => e.message), []);
  assert.equal(seen.length, 8);
});

// ---------------------------------------------------------------- 6. the Field presentation (14 Dec 2026), on the same shell
// Field replaces only how the chart is drawn. These pin what the visual review approved: the takeaway before the
// provenance, the chart's session and the dashboard day as two separate dates, the refusal in place of the chart, the
// search shortcut only while the chart is on the page, and the Leadership migration card beside it as shipped.
const field = () => by('rsx-a');
const dates = () => main.all().filter((n) => n.tagName === 'time' && n.classList.contains('rsx-prov-date')).map((n) => n.attrs.datetime);
test('Field: the plain-language takeaway comes before the provenance, and the two clocks stay separate', async () => {
  await start('2026-12-14');
  const kids = field().children.map((n) => n.className);
  assert.ok(kids.indexOf('rsx-a-take') >= 0 && kids.indexOf('rsx-a-take') < kids.indexOf('rsx-a-meta'), 'takeaway first: ' + kids.join(' > '));
  assert.match(by('rsx-a-take').textContent, /ahead of the market with Atlas R above 0/);
  assert.deepEqual(dates(), ['2026-12-11', '2026-12-14'], 'chart session, then dashboard day');
  assert.match(by('rsx-prov-lead').textContent, /no Atlas freeze yet/);
  assert.match(by('rsx-prov-btn').textContent, /Chart data.*completed session.*snapshot/);
  await start('2026-12-11');
  assert.deepEqual(dates(), ['2026-12-11', '2026-12-11']);
  assert.equal(by('rsx-prov-lead'), undefined, 'the same day needs no note');
});
test('Field: a refused day shows the gate in place of the chart, with search off and Show offered', async () => {
  await start();
  await pick('2026-12-10'); await land('2026-12-10');
  assert.ok(by('rsx-gate-refused'), 'refused, not loading');
  assert.ok(by('rsx-a-stage').hidden && dots() === 0, 'nothing drawn');
  assert.match(by('rsx-gate-title').textContent, /^No reading for /);
  assert.equal(by('rsx-a-search-input').disabled, true);
  assert.equal(by('rsx-a-take').textContent, '', 'no takeaway without a reading');
  assert.ok(by('rsx-jump'));
});
test('Field: "/" focuses the search only while the chart is on the page and no field holds focus', async () => {
  await start();
  doc.activeElement = null; key('/');
  assert.equal(doc.activeElement, by('rsx-a-search-input'));
  daySel.focus(); key('/');
  assert.equal(doc.activeElement, daySel, 'a focused select keeps the key');
  const input = by('rsx-a-search-input');
  main.replaceChildren(); doc.activeElement = null; key('/');
  assert.equal(doc.activeElement, null, 'another tab keeps the key');
  assert.equal(input.isConnected, false);
});
test('Field: horizon and scope buttons keep their names and handlers, and a focused stock offers its card', async () => {
  await start();
  const button = (name) => main.all().find((n) => n.tagName === 'button' && (n.attrs['aria-label'] === name || n.textContent === name));
  for (const name of ['Sectors', 'Stocks', '5 sessions', '20 sessions']) assert.ok(button(name), name);
  button('5 sessions').dispatchEvent(new Event('click', { bubbles: true })); await flush();
  assert.equal(R.rvState().hz, 5);
  assert.equal(button('5 sessions').attrs['aria-pressed'], 'true');
  button('Stocks').dispatchEvent(new Event('click', { bubbles: true })); await flush();
  assert.equal(R.rvState().sc, 'stocks');
  const f = by('rsx-a-search-input'); f.focus(); f.value = 'HDFCBANK'; key('Enter'); await flush();
  assert.equal(R.rvState().sym, 'HDFCBANK');
  assert.ok(button('Open stock card'), 'the inspector offers the stock card');
  key('Escape'); await flush();
  assert.deepEqual(errors, []);
});
test('Field: the host classes are set and Leadership migration sits beside the chart as shipped; no sample data', async () => {
  await start();
  const view = main.children[0];
  for (const c of ['pz', 'rsx-host', 'rsx-host-a', 'rsx-rail-shipped']) assert.ok(view.classList.contains(c), c);
  const ws = by('orb-workspace');
  assert.ok(ws && ws.children[0] === field() && ws.children[1].classList.contains('orb-rail'), 'chart, then the shipped card');
  assert.match(ws.children[1].textContent, /Leadership migration/);
  assert.ok(!/fixture|sample data|seeded/i.test(main.textContent));
});
