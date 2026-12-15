// Small DOM, format and colour helpers shared by every view. No external libraries.

export const SVGNS = 'http://www.w3.org/2000/svg';
export const MINUS = '−';

function applyAttrs(el, attrs, svg) {
  if (!attrs) return;
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === 'class') el.setAttribute('class', v);
    else if (k === 'text') el.textContent = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k === 'style') {
      if (typeof v === 'string') el.setAttribute('style', v);
      else for (const [p, q] of Object.entries(v)) if (q != null) { if (p.startsWith('--')) el.style.setProperty(p, q); else el.style[p] = q; }
    } else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (!svg && (k === 'value' || k === 'checked' || k === 'disabled' || k === 'selected')) el[k] = v;
    else el.setAttribute(k, v === true ? '' : String(v));
  }
}
function addKids(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    // a node is appended as it is; anything else becomes text (nodeType covers DOMs that define no Node global)
    const isNode = (typeof Node !== 'undefined' && k instanceof Node) || (typeof k === 'object' && !!k.nodeType);
    el.append(isNode ? k : document.createTextNode(String(k)));
  }
}
/** HTML element: h('div', { class, style, text, onclick }, ...children) */
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  applyAttrs(el, attrs, false);
  addKids(el, kids);
  return el;
}
/** SVG element, appended to parent when given. */
export function s(tag, attrs, parent) {
  const el = document.createElementNS(SVGNS, tag);
  applyAttrs(el, attrs, true);
  if (parent) parent.append(el);
  return el;
}
export function svgEl(w, hgt, attrs = {}) {
  return s('svg', { width: w, height: hgt, viewBox: `0 0 ${w} ${hgt}`, ...attrs });
}

// ---------------------------------------------------------------- numbers and time
export const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
export function fmt(v, d = 2) { return isNum(v) ? v.toFixed(d).replace('-', MINUS) : '–'; }
/** Signed number with a fixed number of decimals (axis ticks, points, prices). */
export function rawSigned(v, d = 2, unit = '') {
  if (!isNum(v)) return '–';
  const r = Number(v.toFixed(d));
  if (r === 0) return (0).toFixed(d) + unit;
  return (r > 0 ? '+' : MINUS) + Math.abs(r).toFixed(d) + unit;
}
/** The site's number rule for a percentage or a change in percentage points: a whole number from 1 up, one decimal
 * below 1 (12.97 → 13, 0.43 → 0.4). Price % and open → close use fmtPx instead. */
export function fmtAdapt(v, unit = '') {
  if (!isNum(v)) return '–';
  const r1 = Number(v.toFixed(1));
  return Math.abs(r1) >= 1 ? rawSigned(v, 0, unit) : rawSigned(r1, 1, unit);
}
/** Signed: a percentage follows the site's number rule; anything else keeps the decimals asked for. */
export function fmtSigned(v, d = 2, unit = '') { return unit === '%' ? fmtAdapt(v, '%') : rawSigned(v, d, unit); }
/** Price % against the previous close, and open → close: always one decimal. */
export const fmtPx = (v) => rawSigned(v, 1, '%');
export const pct = (k, n) => (n ? Math.round((100 * k) / n) : null);
export const pcs = (k, n) => (n ? `${Math.round((100 * k) / n)}%` : '–');
export function minutes(t) { const [hh, mm] = String(t).split(':').map(Number); return hh * 60 + mm; }
export function hhmm(m) { return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(Math.round(m % 60)).padStart(2, '0')}`; }
export const WORDS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve'];
export const word = (n, cap) => { const w = n >= 0 && n < WORDS.length ? WORDS[n] : String(n); return cap ? w[0].toUpperCase() + w.slice(1) : w; };
export const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`;
export function quantile(sorted, q) {
  if (!sorted.length) return null;
  const p = (sorted.length - 1) * q, lo = Math.floor(p), hi = Math.ceil(p);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (p - lo);
}
export const median = (vals) => quantile(vals.filter(isNum).sort((a, b) => a - b), 0.5);

// ---------------------------------------------------------------- colour (CSS strings; the browser resolves the theme)
export const v = (name) => `var(--${name})`;
export const mixc = (a, p, b = 'transparent') => `color-mix(in oklab, ${a.startsWith('var') || a.startsWith('#') || a.startsWith('color') ? a : v(a)} ${Math.round(p)}%, ${b.startsWith('var') || b === 'transparent' || b.startsWith('#') || b.startsWith('color') ? b : v(b)})`;
export const LOCC = [v('down'), mixc('down', 55, v('ink3')), mixc('up', 55, v('ink3')), v('up')];
export const LOCB = [v('down'), mixc('down', 42, v('mid')), mixc('up', 42, v('mid')), v('up')];
export const LOC_LABEL = ['≤ PD low', '> PD low', '> PD VWAP', '> PD high'];
export const LOC_LONG = ['At or below PD low', 'Above PD low, at or below PD VWAP', 'Above PD VWAP, at or below PD high', 'Above PD high'];
export const LOC_BAND = ['≤ PD low', 'PD low → VWAP', 'VWAP → PD high', '> PD high'];
export const PD_RANGE = ['≤ PD low', 'Inside range', 'Inside range', '> PD high'];
export const RVB = [mixc('rvol', 24, v('mid')), mixc('rvol', 48, v('mid')), mixc('rvol', 76, v('mid')), v('rvol')];
export function tint(hv) {
  if (!hv) return 'transparent';
  return mixc(hv > 0 ? 'oiadd' : 'oired', 6 + 42 * Math.min(1, Math.abs(hv)));
}

// ---------------------------------------------------------------- tooltip
const tipEl = () => document.getElementById('tip');
export const tip = {
  show(ev, title, rows = [], note = null) {
    const el = tipEl();
    if (!el) return;
    el.replaceChildren();
    if (title) el.append(h('div', { class: 'tip-t', text: title }));
    for (const r of rows || []) {
      if (!r) continue;
      el.append(h('div', { class: 'tip-r' }, r.color ? h('i', { style: { background: r.color } }) : h('i', { class: 'none' }),
        h('span', { class: 'tip-l', text: r.label }), h('b', { text: r.value })));
    }
    if (note) el.append(h('div', { class: 'tip-n', text: note }));
    el.classList.add('on');
    const pad = 14, w = el.offsetWidth, hh = el.offsetHeight;
    let x = ev.clientX + pad, y = ev.clientY + pad;
    if (x + w > window.innerWidth - 8) x = ev.clientX - w - pad;
    if (y + hh > window.innerHeight - 8) y = ev.clientY - hh - pad;
    el.style.left = Math.max(8, x) + 'px';
    el.style.top = Math.max(8, y) + 'px';
  },
  hide() { const el = tipEl(); if (el) el.classList.remove('on', 'lux', 'l', 'r', 'b', 'dock'); },
  /** A card docked in the top corner of `box` (the plot area's rect in screen pixels: {left, right, top}) away from
   * the pointer, so it never sits on the candle being read (1 Dec 2026, Arhaan): the pointer on the left half puts
   * the card top-right, on the right half top-left. It does not follow the pointer. */
  dock(ev, box, node) {
    const el = tipEl();
    if (!el) return;
    el.replaceChildren(node);
    el.classList.remove('lux', 'l', 'r', 'b');
    el.classList.add('on', 'dock');
    const w = el.offsetWidth, pad = 6, vw = window.innerWidth;
    // outside the chart, to its left, when there is room (1 Dec 2026, Arhaan: the card must not sit on the chart);
    // otherwise in the chart's top corner away from the pointer
    const out = (box.outer ?? box.left) - w - 10;
    const right = ev.clientX < (box.left + box.right) / 2;
    let x = out >= 8 ? out : right ? box.right - w - pad : box.left + pad;
    x = Math.min(Math.max(8, x), vw - w - 8);
    el.style.left = Math.round(x) + 'px';
    el.style.top = Math.round(Math.max(8, box.top + (out >= 8 ? 0 : pad))) + 'px';
  },
  /** A richer card that sits beside `anchor` (right if there is room, else left, else below) so it never covers it.
   * The small notch points at the pointer's height. */
  side(ev, anchor, node) {
    const el = tipEl();
    if (!el) return;
    el.replaceChildren(node);
    el.classList.add('on', 'lux');
    const r = anchor.getBoundingClientRect(), w = el.offsetWidth, hh = el.offsetHeight, gap = 14, vw = window.innerWidth, vh = window.innerHeight;
    let x, y, side;
    if (r.right + gap + w <= vw - 8) { x = r.right + gap; side = 'r'; }
    else if (r.left - gap - w >= 8) { x = r.left - gap - w; side = 'l'; }
    else { x = Math.min(Math.max(8, ev.clientX - w / 2), vw - w - 8); side = 'b'; }
    if (side === 'b') y = r.bottom + gap + hh <= vh - 8 ? r.bottom + gap : Math.max(8, r.top - gap - hh);
    else y = Math.min(Math.max(8, r.top, ev.clientY - hh / 2), Math.min(vh - hh - 8, r.bottom - hh));
    el.classList.remove('l', 'r', 'b'); el.classList.add(side);
    el.style.left = Math.round(x) + 'px'; el.style.top = Math.round(Math.max(8, y)) + 'px';
    el.style.setProperty('--ay', Math.round(Math.min(Math.max(ev.clientY - y, 16), hh - 16)) + 'px');
  },
};
/** Attach a tooltip to an element. rowsFn(ev) returns [title, rows, note]. */
export function hover(el, fn) {
  el.addEventListener('pointermove', (ev) => { const [t, r, n] = fn(ev); tip.show(ev, t, r, n); });
  el.addEventListener('pointerleave', () => tip.hide());
  return el;
}

// ---------------------------------------------------------------- files
export function downloadCSV(name, rows) {
  const esc = (x) => { const t = x == null ? '' : String(x); return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t; };
  const text = rows.map((r) => r.map(esc).join(',')).join('\n');
  const a = h('a', { href: URL.createObjectURL(new Blob([text], { type: 'text/csv' })), download: name });
  document.body.append(a); a.click(); a.remove();
}
export function icon(d, size = 13, extra = {}) {
  const el = s('svg', { width: size, height: size, viewBox: '0 0 16 16', 'aria-hidden': 'true', class: 'ico', ...extra });
  for (const p of String(d).split('|')) s('path', { d: p }, el);
  return el;
}
export const ICON = {
  arrowR: 'M3 8h10M9 4l4 4-4 4', alert: 'M8 2.3 14.4 13.4H1.6ZM8 6.4v3.3M8 11.5v.1', people: 'M6 7.6a2.3 2.3 0 1 0 0-4.6 2.3 2.3 0 0 0 0 4.6ZM1.8 13.4c0-2.3 1.9-3.8 4.2-3.8s4.2 1.5 4.2 3.8M11 7.3a1.9 1.9 0 1 0 0-3.8M12.2 9.8c1.2.4 2 1.5 2 3.1', clock: 'M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12ZM8 4.8V8l2.2 1.6', refresh: 'M13 8a5 5 0 1 1-1.6-3.7M13 2.8v2.7h-2.7', trendUp: 'M2.5 12 6.5 8l2.5 2.5 4.5-5M10 5.5h3.5V9', trendDown: 'M2.5 4.5l4 4 2.5-2.5 4.5 5M10 11.5h3.5V8', chevR: 'M6 3.5 10.5 8 6 12.5', chevL: 'M10 3.5 5.5 8l4.5 4.5', chevD: 'M4 6l4 4 4-4', diagUp: 'M4 12 12 4M6.5 4H12v5.5', diagDown: 'M4 4l8 8M12 6.5V12H6.5', check: 'M3.5 8.5l3 3 6-7', export: 'M9 2.5H4.5a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1V8M7.5 8.5l6-6M10 2.5h3.5V6',
  plus: 'M8 3v10M3 8h10', close: 'M4 4l8 8M12 4l-8 8', cal: 'M3 4h10v9H3zM3 7h10M6 2.5V5M10 2.5V5',
  sun: 'M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM8 1v1.5M8 13.5V15M1 8h1.5M13.5 8H15M3 3l1 1M12 12l1 1M3 13l1-1M12 4l1-1',
  moon: 'M13 9.5A5.5 5.5 0 0 1 6.5 3a5.5 5.5 0 1 0 6.5 6.5Z', info: 'M8 7v4M8 4.8v.1M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0Z',
  swap: 'M3 5h9l-2.5-2.5M13 11H4l2.5 2.5', grid: 'M2.5 2.5h4.5v4.5H2.5zM9 2.5h4.5v4.5H9zM2.5 9h4.5v4.5H2.5zM9 9h4.5v4.5H9z',
  search: 'M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10ZM14 14l-3.5-3.5', upload: 'M8 11V2.5m0 0-3.5 3.5M8 2.5l3.5 3.5M2.5 11v1.5a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V11',
  trash: 'M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5', download: 'M8 2.5V11m0 0-3.5-3.5M8 11l3.5-3.5M2.5 13.5h11',
};

/** Compact, keyboard-accessible source notes. Native popover handles Escape and outside-click dismissal. */
/* Rich, on-demand explanation behind a discreet (i). Content items: a string is a paragraph; {h:'Heading'};
   {p:[run,...]} where a run is a string, {b:'bold'}, {u:'underlined'} or {k:'key'}; {ul:[[run,...],...]}.
   Everything is built as DOM text nodes, so data and labels can never become markup. */
function infoRuns(runs) {
  return [].concat(runs).map(r => typeof r === 'string' ? r
    : r.b != null ? h('b', { text: r.b }) : r.u != null ? h('u', { text: r.u }) : r.k != null ? h('kbd', { text: r.k }) : '');
}
export function infoBlocks(content) {
  return content.map(c => typeof c === 'string' ? h('p', { text: c })
    : c && typeof c === 'object' && (c.nodeType || (typeof Node !== 'undefined' && c instanceof Node)) ? c
    : c.h != null ? h('h4', { text: c.h })
    : c.ul ? h('ul', {}, ...c.ul.map(item => h('li', {}, ...infoRuns(item))))
    : h('p', {}, ...infoRuns(c.p ?? '')));
}
/* Where an open note goes, as plain geometry so it can be tested: btn is the button's rectangle, vw x vh the viewport,
   h the note's natural height, cap the stylesheet's own max-height (Infinity if none). The note keeps EDGE px clear of
   every viewport edge. It opens below the button if it fits, else above, else on the roomier side with its height
   bounded to that room (the content scrolls); with almost no room on either side it may cover the button. */
export const INFO_EDGE = 8, INFO_GAP = 6, INFO_W = 360;
export function infoPlacement(btn, vw, vh, h, cap = Infinity) {
  const E = INFO_EDGE, G = INFO_GAP, clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const w = Math.max(0, Math.min(INFO_W, vw - 2 * E));
  const left = clamp(btn.right - w, E, Math.max(E, vw - w - E));
  const top0 = clamp(btn.top, E, vh - E), bot0 = clamp(btn.bottom, E, vh - E);   // a button scrolled out of view counts as at the edge
  const below = vh - E - (bot0 + G), above = top0 - G - E;
  let maxH = Math.max(0, Math.min(cap, vh - 2 * E)), ht = Math.min(h, maxH), top;
  if (ht <= below) top = bot0 + G;
  else if (ht <= above) top = top0 - G - ht;
  else if (Math.max(below, above) >= 120) {
    if (below >= above) { maxH = ht = below; top = bot0 + G; } else { maxH = ht = above; top = top0 - G - ht; }
  } else top = vh - E - ht;
  return { left, top: clamp(top, E, Math.max(E, vh - E - ht)), width: w, maxHeight: maxH };
}
/* Keep the open note beside its button and inside the viewport, wherever the button sits (page or shadow root).
   Inline styles win over any stylesheet placement: the page's position-area rule anchors the note to its button in
   newer Chrome, which made these left/top offsets land off screen, so it is switched off on the note itself. */
export function placeInfo(button, pop) {
  const de = document.documentElement, vw = (de && de.clientWidth) || innerWidth, vh = (de && de.clientHeight) || innerHeight, st = pop.style;
  st.setProperty('position-area', 'none'); st.setProperty('position-try-fallbacks', 'none');
  st.position = 'fixed'; st.margin = '0'; st.inset = 'auto'; st.boxSizing = 'border-box'; st.overflowY = 'auto';
  st.maxHeight = ''; const cap = parseFloat(getComputedStyle(pop).maxHeight) || Infinity;   // 'none' reads as no cap
  const w0 = Math.max(0, Math.min(INFO_W, vw - 2 * INFO_EDGE)); st.width = st.maxWidth = w0 + 'px';
  st.maxHeight = Math.max(0, Math.min(cap, vh - 2 * INFO_EDGE)) + 'px';
  const h = pop.getBoundingClientRect().height || 240;   // not laid out yet (before it opens): a first guess, corrected on toggle
  const p = infoPlacement(button.getBoundingClientRect(), vw, vh, h, cap);
  st.width = st.maxWidth = p.width + 'px'; st.maxHeight = p.maxHeight + 'px'; st.left = p.left + 'px'; st.top = p.top + 'px';
}
export function pulseInfo(id, label, ...content) {
  const button = h('button', { type: 'button', class: 'pulse-info-btn', popovertarget: id, 'aria-label': label, title: label, onclick: e => e.stopPropagation() }, 'i');
  const pop = h('div', { id, popover: 'auto', class: 'pulse-info-pop', role: 'note', 'aria-label': label, onclick: e => e.stopPropagation() },
    h('strong', { text: label }), ...infoBlocks(content));
  pop.addEventListener('beforetoggle', e => { button.setAttribute('aria-expanded', String(e.newState === 'open')); if (e.newState === 'open') placeInfo(button, pop); });
  // follow the button while open: a scroll of the page or any panel, or a resize, places the note again
  const follow = () => { if (pop.isConnected) placeInfo(button, pop); };
  pop.addEventListener('toggle', e => {
    const open = e.newState === 'open', how = open ? 'addEventListener' : 'removeEventListener';
    window[how]('scroll', follow, { capture: true, passive: true }); window[how]('resize', follow);
    if (open) placeInfo(button, pop);
  });
  button.setAttribute('aria-expanded', 'false');
  return h('span', { class: 'pulse-info' }, button, pop);
}
