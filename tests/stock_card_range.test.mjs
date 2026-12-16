// Stock card "Price & futures OI" range switch (20D / 7D), restored 16 Dec 2026 on the current card.
// dailyPair runs here against a small document stand-in (not a browser): it records elements, attributes, text and
// listeners, enough to read what each chart drew and to move the shared crosshair. Fixtures are invented.
// Run: node --test tests/stock_card_range.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const legacy = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src/market_pulse/web/static/legacy');

class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.style = { setProperty() {} }; this.dataset = {}; this._text = ''; this.nodeType = 1; this.clientWidth = 0; }
  setAttribute(k, x) { this.attrs[k] = String(x); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }
  append(...ks) { for (const k of ks) this.children.push(typeof k === 'string' ? Object.assign(new El('#text'), { _text: k }) : k); }
  replaceChildren(...ks) { this.children = []; this.append(...ks); }
  set textContent(x) { this.children = []; this._text = String(x); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  getBoundingClientRect() { return { top: 0, left: 0, width: 620, height: 150 }; }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
  fire(t, ev = {}) { for (const fn of this.listeners[t] || []) fn(ev); }
}
globalThis.document = { createElement: (t) => new El(t), createElementNS: (_, t) => new El(t), createTextNode: (t) => Object.assign(new El('#text'), { _text: t }), getElementById: () => null };

const { dailyPair } = await import(pathToFileURL(path.join(legacy, 'js/stockcharts.js')).href);

// 20 sessions: 2026-11-17 .. 2026-12-14 weekdays; ΔOI alternates add/cut so both averages exist
const days = Array.from({ length: 20 }, (_, i) => {
  const dt = new Date(Date.UTC(2026, 10, 17)); let k = 0;
  while (k < i) { dt.setUTCDate(dt.getUTCDate() + 1); if (dt.getUTCDay() % 6) k++; }
  return { date: dt.toISOString().slice(0, 10), open: 100 + i, high: 102 + i, low: 99 + i, close: 101 + i, prev_close: 100 + i,
    close_ma: 100 + i, vol: 1000 + i, dq: 400 + i, dp: 40, dq_ma: 420, doi: i % 2 ? -(100 + i) : 200 + i * 10, oi: 50000 + i };
});

function draw(pxSessions) {
  const els = { dlv: new El('div'), px: new El('div') }, heads = { dlv: new El('div'), px: new El('div') };
  els.px.clientWidth = 620;
  dailyPair(els, heads, { days, has_ohl: true }, { pxMode: 'line', pxAvg: true, dlvAvg: true, compact: true, ...(pxSessions ? { pxSessions } : {}) });
  const svg = (k) => els[k].children[0];
  const hits = (k) => svg(k).children.filter((c) => c.tagName === 'rect' && c.attrs.style === 'fill:transparent');
  const dates = (k) => svg(k).children.filter((c) => c.tagName === 'text' && /^\d+ \w+|^\w+ \d+/.test(c.textContent)).length;
  return { els, heads, svg, hits, dates };
}

test('default (no range given) draws every session in both charts, as before the switch', () => {
  const c = draw();
  assert.equal(c.hits('dlv').length, 20);
  assert.equal(c.hits('px').length, 20);
  assert.match(c.svg('px').attrs['aria-label'], /last 20 sessions/);
  assert.equal(draw(20).hits('px').length, 20);
});

test('7D draws only the newest 7 sessions in the price chart; delivery keeps all 20', () => {
  const c = draw(7);
  assert.equal(c.hits('dlv').length, 20);
  assert.equal(c.hits('px').length, 7);
  assert.match(c.svg('px').attrs['aria-label'], /last 7 sessions/);
  // the newest day is the one read at rest, on both charts
  const want = c.heads.dlv.children[0].textContent;
  assert.equal(c.heads.px.children[0].textContent, want);
});

test('the ΔOI average lines are the 20-session averages in either range', () => {
  const labels = (c) => c.svg('px').children.filter((t) => t.tagName === 'text' && /^[+−-]/.test(t.textContent)).map((t) => t.textContent);
  assert.equal(labels(draw(20)).length, 2);                    // average add and average cut
  assert.deepEqual(labels(draw(7)), labels(draw(20)));
});

test('the shared crosshair: a day outside the 7D range leaves the price chart on its newest day', () => {
  const c = draw(7);
  const rest = c.heads.px.children[0].textContent;
  c.hits('dlv')[2].fire('pointermove');                       // session 3 of 20: not in the 7D price chart
  assert.equal(c.heads.px.children[0].textContent, rest);
  assert.notEqual(c.heads.dlv.children[0].textContent, rest);
  c.hits('dlv')[15].fire('pointermove');                      // session 16 of 20 = the 2nd of the newest 7
  assert.equal(c.heads.px.children[0].textContent, c.heads.dlv.children[0].textContent);
  c.hits('px')[0].fire('pointermove');                        // the 1st of the 7 = session 14 of 20 on delivery
  assert.equal(c.heads.dlv.children[0].textContent, c.heads.px.children[0].textContent);
  assert.notEqual(c.heads.px.children[0].textContent, rest);
});

test('the card wires the 20D / 7D knob: default 20, remembered, title follows, chart redraws', () => {
  const s = fs.readFileSync(path.join(legacy, 'js/stocks.js'), 'utf8');
  const card = s.slice(s.indexOf('function detailCard('), s.indexOf('const ROT ='));
  assert.match(card, /pxSessions: pick\('sc\.pxSessions', \[20, 7\], 20\)/);
  assert.match(card, /knob\('Price and futures OI chart range', 'pxSessions', \[\[20, '20D', null\], \[7, '7D', null\]\], \(\) => \{ paintPxTitle\(\); drawDaily\(\); \}\)/);
  assert.match(card, /`Price & futures OI · Last \$\{pref\.pxSessions\} sessions`/);
  assert.match(card, /h\('div', \{ class: 'bx-h' \}, pxTitle,/);
  assert.match(card, /dailyPair\(dBox, dHead, daily, \{ \.\.\.pref, oic: oicD, compact: true \}\)/);
});

test('dark stock card follows the theme tokens; light card unchanged; compact close line uses the card colour', () => {
  const css = fs.readFileSync(path.join(legacy, 'stockcard.css'), 'utf8').replace(/\r\n/g, '\n');
  const dark = css.slice(css.indexOf('.mp-dark .detail.bento-card.sc2-card {'), css.indexOf('}', css.indexOf('.mp-dark .detail.bento-card.sc2-card {')));
  assert.match(dark, /--sc-paper:var\(--bg\); --sc-white:var\(--surface\); --sc-edge:var\(--line2\); --sc-ink:var\(--ink\);/);
  assert.match(dark, /--sc-d20-price-line:#f3f6fb;/);
  assert.match(css, /--sc-paper: #edf1f6; --sc-white: #fff; --sc-edge: #d9e1eb; --sc-ink: #26374c;/);   // light theme as before
  assert.equal((css.match(/--sc-d20-price-line/g) || []).length, 1);                                        // set only in the dark card
  const c = draw(20);
  const strokes = c.svg('px').all().map((n) => n.attrs.style || '').filter((st) => st.includes('--sc-d20-price-line'));
  assert.ok(strokes.length >= 1);
  assert.ok(strokes.every((st) => st.includes('var(--sc-d20-price-line, var(--up))')));
});
