// Renders the Strategy page (legacy/js/plans.js) in a tiny stand-in DOM with a made-up payload, so a change that
// breaks the page at load, drops a server value or loses the phone labels fails here rather than in the browser.
// The real util.js is used; core.js, strategy.js and data.js are replaced by stubs that hold only what the page reads.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdtempSync, copyFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const JS = join(ROOT, 'src', 'market_pulse', 'web', 'static', 'legacy', 'js');
const FX = JSON.parse(readFileSync(join(ROOT, 'tests', 'fixtures', 'strategy_synthetic_payload.json'), 'utf8'));

// ---- stand-in DOM: enough of Node/Element for h(), the page's listeners and a text/HTML dump ----
class Nd { constructor() { this.childNodes = []; this.parentNode = null; }
  append(...ks) { for (const k of ks) { const n = typeof k === 'string' ? new Tx(k) : k; if (n.parentNode) n.remove(); n.parentNode = this; this.childNodes.push(n); } }
  appendChild(n) { this.append(n); return n; }
  remove() { const p = this.parentNode; if (p) { p.childNodes = p.childNodes.filter((x) => x !== this); this.parentNode = null; } }
  replaceChildren(...ks) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...ks); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) { this.replaceChildren(String(v)); } }
class Tx extends Nd { constructor(t) { super(); this.data = t; this.nodeType = 3; } get textContent() { return this.data; } }
class El extends Nd {
  constructor(tag) { super(); this.nodeType = 1; this.tagName = tag.toUpperCase(); this.attrs = {}; this.on = {}; const me = this;
    this.style = { setProperty(k, v) { me.attrs['style:' + k] = v; } };
    this.dataset = new Proxy({}, { set(_, k, v) { me.attrs['data-' + k] = String(v); return true; } });
    this.classList = { contains: (c) => me.cls().includes(c),
      toggle: (c, f) => { const on = f === undefined ? !me.cls().includes(c) : f; me.attrs.class = [...me.cls().filter((x) => x !== c), ...(on ? [c] : [])].join(' '); return on; },
      add: (c) => me.classList.toggle(c, true), remove: (c) => me.classList.toggle(c, false) }; }
  cls() { return (this.attrs.class || '').split(/\s+/).filter(Boolean); }
  get className() { return this.attrs.class || ''; } set className(v) { this.attrs.class = v; }
  get id() { return this.attrs.id || ''; } set id(v) { this.attrs.id = v; }
  get hidden() { return 'hidden' in this.attrs; } set hidden(v) { if (v) this.attrs.hidden = ''; else delete this.attrs.hidden; }
  set innerHTML(v) { this.replaceChildren(); this.raw = v; }
  setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; } hasAttribute(k) { return k in this.attrs; }
  addEventListener(t, f) { (this.on[t] ||= []).push(f); } removeEventListener() {}
  fire(t, ev = {}) { const e = { preventDefault() {}, stopPropagation() {}, target: this, currentTarget: this, ...ev };
    for (const f of [...(this.on[t] || []), this['on' + t]]) if (typeof f === 'function') f(e); }
  scrollIntoView() { this.scrolled = true; } focus() {} closest() { return null; }
  getBoundingClientRect() { return { top: 0, left: 0, width: 0, height: 0 }; }
  all(pred) { const out = []; const walk = (n) => { for (const c of n.childNodes) if (c instanceof El) { if (pred(c)) out.push(c); walk(c); } }; walk(this); return out; }
  q(tag, cls) { return this.all((c) => (!tag || c.tagName === tag.toUpperCase()) && (!cls || c.classList.contains(cls))); } }
const body = new El('body');
globalThis.Node = Nd;
globalThis.document = { createElement: (t) => new El(t), createElementNS: (_, t) => new El(t), createTextNode: (t) => new Tx(t), body,
  getElementById: (id) => body.all((c) => c.id === id)[0] || null, documentElement: { clientWidth: 1280, clientHeight: 800 } };
globalThis.innerWidth = 1280; globalThis.innerHeight = 800;

// ---- the page, loaded beside stubs for the modules it imports ----
const dir = mkdtempSync(join(tmpdir(), 'mp-strategy-'));
copyFileSync(join(JS, 'plans.js'), join(dir, 'plans.js'));
copyFileSync(join(JS, 'util.js'), join(dir, 'util.js'));
writeFileSync(join(dir, 'core.js'), "export { h, isNum } from './util.js';\nexport const state = { requestedDay: null, dayKey: null, meta: {} };\n");
writeFileSync(join(dir, 'strategy.js'), 'export const cache = {};\nexport const load = (key, url, ttl, cb) => { globalThis.__loads = (globalThis.__loads || []).concat([[key, url]]); };\n');
const dataSrc = readFileSync(join(JS, 'data.js'), 'utf8');
const fmtDay = dataSrc.slice(dataSrc.indexOf('export function fmtDay'), dataSrc.indexOf('\n}\n', dataSrc.indexOf('export function fmtDay')) + 3);
assert.ok(fmtDay.length > 40, 'fmtDay found in data.js');
writeFileSync(join(dir, 'data.js'), fmtDay);
const core = await import(pathToFileURL(join(dir, 'core.js')));
const strat = await import(pathToFileURL(join(dir, 'strategy.js')));
const { renderPlans } = await import(pathToFileURL(join(dir, 'plans.js')));

function draw(data, { loading = false } = {}) {
  for (const k of Object.keys(strat.cache)) delete strat.cache[k];
  core.state.requestedDay = 'live|' + data.session;
  if (!loading) strat.cache['plans:' + data.session] = { data };
  const el = new El('div'); el.className = 'view view-plans'; body.replaceChildren(el);
  renderPlans(el);
  return el;
}
const txt = (el) => el.textContent.replace(/\s+/g, ' ');

test('a run renders every server value without blanks', () => {
  const el = draw(FX.run), t = txt(el);
  assert.doesNotMatch(t, /undefined|NaN|null|\[object/);
  assert.match(t, /Plans made after the close of Wednesday, 16 December 2026/);
  for (const k of FX.run.plans) assert.ok(t.includes(k.symbol), k.symbol);
  for (const k of [...FX.run.setups, ...FX.run.vetoed]) assert.ok(t.includes(k.symbol), k.symbol);
  const ta = FX.run.plans[0];
  for (const v of ['412.35', '398.10', '441.60', '2.05', '58%', '46%–69%', '+0.41R', '10 d', 'Filled 414.00']) assert.ok(t.includes(v), v);
  assert.equal(ta.symbol, 'TATAPOWER');
  assert.ok(t.includes('618.40 / 597.10'), 'second target shown after the first');
  assert.ok(t.includes('Act frozen · watch only'));
  assert.ok(t.includes('1.4-provisional') && t.includes('418'), 'run and rules version');
});

test('the overview tiles show the server counts and jump to their section', () => {
  const el = draw(FX.run), tiles = el.q('button', 'pl-tile');
  const c = FX.run.counts;
  assert.deepEqual(tiles.map((b) => txt(b).match(/\d+/)[0]), [c.plans, c.passed, c.setups, c.vetoed, c.wrong_side_target].map(String));
  tiles[1].fire('click');
  assert.ok(body.all((x) => x.scrolled).length === 1, 'one section scrolled into view');
});

test('every plan opens its detail row and says so to screen readers', () => {
  const el = draw(FX.run), btns = el.q('button', 'pl-more'), rows = el.q('tr', 'pl-detail');
  assert.equal(btns.length, FX.run.plans.length); assert.equal(rows.length, FX.run.plans.length);
  rows.forEach((r) => assert.ok(r.hidden));
  btns[0].fire('click');
  assert.equal(rows[0].hidden, false); assert.equal(btns[0].getAttribute('aria-expanded'), 'true');
  assert.equal(btns[0].getAttribute('aria-controls'), rows[0].id);
  btns[0].fire('click');
  assert.ok(rows[0].hidden); assert.equal(btns[0].getAttribute('aria-expanded'), 'false');
});

test('every body cell carries its column name for the phone layout', () => {
  const el = draw(FX.run);
  for (const tb of el.q('tbody')) for (const tr of tb.q('tr')) {
    if (tr.classList.contains('pl-detail')) continue;
    for (const td of tr.q('td')) assert.ok(td.getAttribute('data-l'), `cell without data-l in ${tr.className}`);
  }
});

test('the track record marks the open session and keeps its rows', () => {
  const el = draw(FX.run), rows = el.q('table', 'pl-track')[0].q('tbody')[0].q('tr');
  assert.equal(rows.length, FX.run.track.length);
  assert.deepEqual(rows.filter((r) => r.getAttribute('aria-current') === 'date').length, 1);
});

test('a session with no run says so and offers the earlier run', () => {
  const el = draw(FX.none), t = txt(el);
  assert.match(t, /No strategy run for Thursday, 17 December 2026\./);
  assert.match(t, /Open Wed 16 Dec/);
  assert.doesNotMatch(t, /undefined|NaN|null|\[object/);
});

test('while loading it asks for the plans once and draws a placeholder', () => {
  globalThis.__loads = [];
  const el = draw(FX.run, { loading: true });
  assert.ok(el.q('', 'pl-loading').length === 1);
  assert.deepEqual(globalThis.__loads.map((x) => x[1]), ['/api/plans?date=2026-12-16']);
});
