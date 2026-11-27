// Small SVG chart kit. No dependencies. Text is always set with textContent, never as HTML.

const NS = 'http://www.w3.org/2000/svg';
let uid = 0;
const nid = (p) => `${p}${++uid}`;

export function s(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

export function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'text') e.textContent = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(e.style, v);
    else if (k.startsWith('on') && typeof v === 'function') e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c !== null && c !== undefined && c !== false) e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return e;
}

export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// ------------------------------------------------------------------ colour (OKLab mixing)
function hex2rgb(hex) {
  hex = hex.replace('#', '');
  if (hex.length === 3) hex = hex.split('').map((c) => c + c).join('');
  const n = parseInt(hex.slice(0, 6), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const toLin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
const toSrgb = (c) => { const v = c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055; return Math.round(Math.max(0, Math.min(1, v)) * 255); };
function rgb2oklab([r, g, b]) {
  r = toLin(r); g = toLin(g); b = toLin(b);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const q = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * q,
    1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * q,
    0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * q];
}
function oklab2rgb([L, a, b]) {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const q = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
  return [toSrgb(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * q),
    toSrgb(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * q),
    toSrgb(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * q)];
}
const cache = new Map();
export function mix(a, b, t) {
  t = Math.max(0, Math.min(1, t));
  const key = a + b + t.toFixed(3);
  if (cache.has(key)) return cache.get(key);
  const A = rgb2oklab(hex2rgb(a)), B = rgb2oklab(hex2rgb(b));
  const [r, g, bb] = oklab2rgb(A.map((x, i) => x + (B[i] - x) * t));
  const out = '#' + [r, g, bb].map((x) => x.toString(16).padStart(2, '0')).join('');
  cache.set(key, out);
  return out;
}
export function luminance(hex) {
  const [r, g, b] = hex2rgb(hex).map(toLin);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
export const inkOn = (bg) => (luminance(bg) > 0.3 ? '#0d1524' : '#ffffff');

// Diverging: neutral midpoint, equal arms, saturates beyond the clamp. `floor` keeps tiny values visible.
export function divScale(center, clamp, neg, mid, pos, floor = 0.12) {
  return (v) => {
    if (v === null || v === undefined || Number.isNaN(v)) return null;
    const t = (v - center) / clamp;
    if (t === 0) return mid;
    const a = Math.min(1, floor + (1 - floor) * Math.abs(t));
    return t > 0 ? mix(mid, pos, a) : mix(mid, neg, a);
  };
}
export function seqScale(min, max, low, high, floor = 0) {
  return (v) => {
    if (v === null || v === undefined || Number.isNaN(v)) return null;
    const t = (v - min) / ((max - min) || 1);
    return mix(low, high, t <= 0 ? 0 : floor + (1 - floor) * Math.min(1, t));
  };
}

// ------------------------------------------------------------------ tooltip
const tipEl = () => document.getElementById('tip');
export const tip = {
  show(ev, title, rows = [], note) {
    const el = tipEl();
    if (!el) return;
    el.replaceChildren();
    if (title) el.append(h('div', { class: 'tt-title', text: title }));
    for (const r of rows) {
      if (!r) continue;
      const row = h('div', { class: 'tt-row' });
      row.append(r.color ? h('span', { class: 'tt-key', style: { background: r.color } }) : h('span', {}));
      row.append(h('span', { class: 'tt-val', text: r.value }), h('span', { class: 'tt-lab', text: r.label }));
      el.append(row);
    }
    if (note) el.append(h('div', { class: 'tt-note', text: note }));
    el.style.display = 'block';
    const pad = 14, w = el.offsetWidth, hh = el.offsetHeight;
    let x = ev.clientX + pad, y = ev.clientY + pad;
    if (x + w > window.innerWidth - 8) x = ev.clientX - w - pad;
    if (y + hh > window.innerHeight - 8) y = ev.clientY - hh - pad;
    el.style.left = Math.max(8, x) + 'px';
    el.style.top = Math.max(8, y) + 'px';
  },
  hide() { const el = tipEl(); if (el) el.style.display = 'none'; },
};

// ------------------------------------------------------------------ scales, ticks, formats
export const lin = (d0, d1, r0, r1) => (v) => r0 + ((v - d0) / ((d1 - d0) || 1)) * (r1 - r0);
// Round tick values inside [min, max]: the 1-2-2.5-5 step whose tick count is closest to `count`, never fewer than two.
export function niceTicks(min, max, count = 5) {
  if (min === max) { min -= 1; max += 1; }
  const span = max - min, mag = 10 ** Math.floor(Math.log10(span / Math.max(1, count)));
  let step = null, best = Infinity;
  for (const k of [0.5, 1, 2, 2.5, 5, 10, 20]) {
    const st = k * mag, first = Math.ceil(min / st - 1e-9) * st;
    const n = Math.floor((max - first) / st + 1e-9) + 1;
    const score = Math.abs(n - count) + (n < 2 ? 100 : 0) + (k === 2.5 ? 0.25 : 0) + (n > count ? 0.1 : 0);
    if (score < best) { best = score; step = st; }
  }
  const out = [];
  for (let v = Math.ceil(min / step - 1e-9) * step; v <= max + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}
export const minutes = (t) => { const [a, b] = t.split(':').map(Number); return a * 60 + b; };
export const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
export const MINUS = '−';
export function fmtSigned(v, d = 2, unit = '') {
  if (v === null || v === undefined || Number.isNaN(v)) return '–';
  const r = Math.abs(v).toFixed(d);
  const zero = +r === 0;
  return (zero ? '' : v > 0 ? '+' : MINUS) + r + unit;
}
export const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? '–' : v.toFixed(d).replace('-', MINUS));

// decimals that show a tick step exactly: 0.25 -> 2, 0.5 -> 1, 2.5 -> 1, 5 -> 0
function stepDecimals(ticks) {
  if (!ticks || ticks.length < 2) return 1;
  const st = Math.abs(ticks[1] - ticks[0]);
  if (!(st > 0)) return 1;
  const k = Math.floor(Math.log10(st) + 1e-9), mant = st / 10 ** k;
  return Math.max(0, -k) + (Math.abs(mant - 2.5) < 1e-6 ? 1 : 0);
}

function timeAxis(svg, x, dom, yText, step, minGap = 34) {
  let last = -1e9;
  const start = Math.ceil((dom[0] + 1) / step) * step;
  for (let t = start; t < dom[1]; t += step) {
    const px = x(t);
    if (px - last < minGap) continue;
    last = px;
    s('text', { x: px, y: yText, class: 'tick', 'text-anchor': 'middle' }, svg).textContent = hhmm(t);
  }
}

function placeLabels(items, top, bottom, gap = 13) {
  items.sort((a, b) => a.y - b.y);
  for (let i = 0; i < items.length; i++) {
    const want = Math.min(bottom, Math.max(top, items[i].y));
    items[i].ly = i === 0 ? want : Math.max(want, items[i - 1].ly + gap);
  }
  const over = items.length ? items[items.length - 1].ly - bottom : 0;
  if (over > 0) for (let i = items.length - 1; i >= 0; i--) { items[i].ly -= over; if (i && items[i - 1].ly > items[i].ly - gap) items[i - 1].ly = items[i].ly - gap; }
  return items;
}

function futureShade(svg, x, nowX, m, W, H) {
  if (nowX == null) return;
  const nx = x(nowX);
  if (nx < W - m.r - 1) {
    s('rect', { x: nx, y: m.t, width: W - m.r - nx, height: H - m.t - m.b, class: 'future' }, svg);
    s('line', { x1: nx, x2: nx, y1: m.t, y2: H - m.b, class: 'nowline' }, svg);
  }
}

function segmentsOf(xs, vals, x, y) {
  const segs = []; let cur = [];
  vals.forEach((v, i) => { if (v == null || !isFinite(v)) { if (cur.length) segs.push(cur); cur = []; } else cur.push([x(xs[i]), y(v), i]); });
  if (cur.length) segs.push(cur);
  return segs;
}
const pathOf = (pts) => 'M' + pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join('L');

// ------------------------------------------------------------------ line chart on the session axis
// o: {xDomain, xs, series:[{name, values, color, width, dash}], height, compact, nowX,
//     y:{domain, ticks, fmt, ref, refLabel, log2, minSpan, pad, symmetric},
//     signFill:{pos, neg}  (single series: green above ref, red below), band:{lo, hi, color},
//     endLabels, endW, endFmt, tipTitle(i), tipRows(i), title}
export function lineChart(el, o) {
  el.replaceChildren();
  const W = Math.max(140, Math.floor(el.clientWidth || 600));
  const H = o.height || Math.max(56, Math.floor(el.clientHeight || 140));
  const compact = !!o.compact, Y = o.y || {};
  const endW = o.endLabels ? (o.endW || 112) : 0;
  const m = { l: compact ? 6 : 44, r: (compact ? 6 : 12) + endW, t: compact ? 8 : 10, b: o.noXAxis ? 6 : compact ? 16 : 22 };
  const svg = s('svg', { width: W, height: H, class: 'chart' + (compact ? ' compact' : ''), role: 'img', 'aria-label': o.title || 'chart' }, el);
  const x = lin(o.xDomain[0], o.xDomain[1], m.l, W - m.r);
  const T = Y.log2 ? (v) => (v != null && v > 0 ? Math.log2(v) : null) : (v) => v;
  const vals = [];
  for (const se of o.series) for (const v of se.values) { const q = v == null ? null : T(v); if (q != null && isFinite(q)) vals.push(q); }
  if (o.band) for (const arr of [o.band.lo, o.band.hi]) for (const v of arr) if (v != null) vals.push(T(v));
  const ref = Y.ref != null ? T(Y.ref) : null;
  let y0, y1;
  if (Y.domain) [y0, y1] = Y.domain.map(T);
  else {
    let lo = Math.min(...vals, ref ?? Infinity), hi = Math.max(...vals, ref ?? -Infinity);
    if (!isFinite(lo)) { lo = (ref ?? 0) - 1; hi = (ref ?? 0) + 1; }
    if (Y.symmetric && ref != null) { const e = Math.max(hi - ref, ref - lo); lo = ref - e; hi = ref + e; }
    if (Y.minSpan && hi - lo < Y.minSpan) { const c = Y.symmetric && ref != null ? ref : (hi + lo) / 2; lo = c - Y.minSpan / 2; hi = c + Y.minSpan / 2; }
    const pad = (hi - lo) * (Y.pad ?? 0.1) || 0.5;
    y0 = lo - pad; y1 = hi + pad;
  }
  const y = lin(y0, y1, H - m.b, m.t);
  const yf = Y.fmt || (Y.unit != null ? (v) => (Y.signed === false ? fmt(v, 2) + Y.unit : fmtSigned(v, 2, Y.unit)) : (v) => String(v));
  // grid and ticks
  let ticks;
  if (Y.ticks) ticks = Y.ticks.map(T);
  else if (Y.log2) {
    const cands = [0.1, 0.2, 0.25, 0.33, 0.5, 0.67, 1, 1.5, 2, 3, 4, 5, 10].map(Math.log2).filter((t) => t >= y0 && t <= y1);
    const keep = Math.max(1, Math.ceil(cands.length / (compact ? 3 : 5)));
    ticks = cands.filter((t, i) => i % keep === 0 || Math.abs(t) < 1e-9);
  } else ticks = niceTicks(y0, y1, compact ? 2 : (Y.tickCount || (H < 90 ? 2 : H < 130 ? 3 : 4)));
  const tdec = stepDecimals(ticks);
  const tickLab = Y.unit != null && !Y.log2 ? (v) => (Y.signed === false ? v.toFixed(tdec) + Y.unit : fmtSigned(v, tdec, Y.unit)) : yf;
  if (!compact) {
    let prev = null;
    for (const t of ticks) {
      const raw = Y.log2 ? 2 ** t : t;
      const lab = tickLab(raw);
      if (lab === prev) continue;
      prev = lab;
      const isRef = ref != null && Math.abs(t - ref) < 1e-9;
      if (!isRef) s('line', { x1: m.l, x2: W - m.r, y1: y(t), y2: y(t), class: 'grid' }, svg);
      s('text', { x: m.l - 8, y: y(t) + 3.5, class: 'tick', 'text-anchor': 'end' }, svg).textContent = lab;
    }
  }
  futureShade(svg, x, o.nowX, m, W, H);
  if (ref != null && ref >= y0 && ref <= y1) {
    s('line', { x1: m.l, x2: W - m.r, y1: y(ref), y2: y(ref), class: compact ? 'ref' : 'axis' }, svg);
    if (compact && Y.refLabel) s('text', { x: m.l + 1, y: y(ref) - 4, class: 'tick' }, svg).textContent = Y.refLabel;
  }
  if (!o.noXAxis) timeAxis(svg, x, o.xDomain, H - m.b + (compact ? 12 : 15), compact ? 120 : 60, compact ? 40 : 34);
  // band (interquartile range)
  if (o.band) {
    const pts = [];
    o.xs.forEach((xx, i) => { if (o.band.lo[i] != null && o.band.hi[i] != null) pts.push([x(xx), y(T(o.band.hi[i])), y(T(o.band.lo[i]))]); });
    if (pts.length > 1) {
      const d = 'M' + pts.map((p) => `${p[0]},${p[1]}`).join('L') + 'L' + pts.slice().reverse().map((p) => `${p[0]},${p[2]}`).join('L') + 'Z';
      s('path', { d, fill: o.band.color, 'fill-opacity': 0.13, stroke: 'none' }, svg);
    }
  }
  // series
  const ends = [];
  for (const se of o.series) {
    const tvals = se.values.map((v) => (v == null ? null : T(v)));
    const segs = segmentsOf(o.xs, tvals, x, y);
    const draw = (stroke, clip) => {
      for (const sg of segs) {
        if (sg.length === 1) s('circle', { cx: sg[0][0], cy: sg[0][1], r: 2.6, fill: stroke, 'clip-path': clip }, svg);
        else s('path', { d: pathOf(sg), fill: 'none', stroke, 'stroke-width': se.width || 2, 'stroke-dasharray': se.dash, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'clip-path': clip }, svg);
      }
    };
    const signed = !!(se.sign && o.signFill && ref != null);
    if (signed) {
      const yr = Math.max(m.t, Math.min(H - m.b, y(ref)));
      const defs = s('defs', {}, svg);
      const ca = nid('ca'), cb = nid('cb');
      s('rect', { x: 0, y: 0, width: W, height: yr }, s('clipPath', { id: ca }, defs));
      s('rect', { x: 0, y: yr, width: W, height: H }, s('clipPath', { id: cb }, defs));
      if (se.area !== false) for (const sg of segs) {
        if (sg.length < 2) continue;
        const d = `M${sg[0][0]},${yr}` + sg.map((p) => `L${p[0]},${p[1]}`).join('') + `L${sg[sg.length - 1][0]},${yr}Z`;
        s('path', { d, fill: o.signFill.pos, 'fill-opacity': 0.14, 'clip-path': `url(#${ca})` }, svg);
        s('path', { d, fill: o.signFill.neg, 'fill-opacity': 0.14, 'clip-path': `url(#${cb})` }, svg);
      }
      draw(o.signFill.pos, `url(#${ca})`);
      draw(o.signFill.neg, `url(#${cb})`);
    } else draw(se.color);
    const lastI = tvals.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0).pop();
    if (lastI !== undefined && !se.noEnd) {
      const raw = se.values[lastI];
      const col = signed ? (tvals[lastI] >= ref ? o.signFill.pos : o.signFill.neg) : se.color;
      s('circle', { cx: x(o.xs[lastI]), cy: y(tvals[lastI]), r: compact ? 3 : 3.5, fill: col, stroke: css('--surface'), 'stroke-width': 2 }, svg);
      if (o.endLabels) ends.push({ y: y(tvals[lastI]), x: x(o.xs[lastI]), text: `${se.name}  ${(o.endFmt || yf)(raw)}`, color: col });
    }
  }
  if (o.endLabels && ends.length) {
    placeLabels(ends, m.t + 6, H - m.b - 2, 14);
    for (const e of ends) {
      const lx = W - endW + 2;
      s('line', { x1: e.x + 5, y1: e.y, x2: lx - 4, y2: e.ly, stroke: css('--line-2'), 'stroke-width': 1 }, svg);
      s('text', { x: lx, y: e.ly + 4, class: 'endlab' }, svg).textContent = e.text;
    }
  }
  hoverLayer(svg, o, x, (i) => o.series.map((se) => (se.values[i] == null ? null : y(T(se.values[i])))), m, W, H,
    (i) => o.series.map((se) => ({ color: se.sign && o.signFill ? null : se.color, label: se.name, value: se.values[i] == null ? '–' : yf(se.values[i]) })));
  return svg;
}

function hoverLayer(svg, o, x, ysAt, m, W, H, defRows) {
  const cross = s('line', { y1: m.t, y2: H - m.b, class: 'cross', visibility: 'hidden' }, svg);
  const dots = [];
  const hit = s('rect', { x: m.l, y: 0, width: Math.max(0, W - m.l - m.r), height: H, class: 'hit' }, svg);
  const idx = o.xs.map((_, i) => i);
  hit.addEventListener('pointermove', (ev) => {
    const r = svg.getBoundingClientRect(), px = ev.clientX - r.left;
    let best = -1, bd = 1e9;
    for (const i of idx) { const d = Math.abs(x(o.xs[i]) - px); if (d < bd) { bd = d; best = i; } }
    if (best < 0) return;
    const cx = x(o.xs[best]);
    cross.setAttribute('x1', cx); cross.setAttribute('x2', cx); cross.setAttribute('visibility', 'visible');
    dots.forEach((d) => d.remove()); dots.length = 0;
    for (const yy of ysAt(best)) if (yy != null) dots.push(s('circle', { cx, cy: yy, r: 3.2, fill: 'none', stroke: css('--ink'), 'stroke-width': 1.5, 'pointer-events': 'none' }, svg));
    tip.show(ev, o.tipTitle ? o.tipTitle(best) : hhmm(o.xs[best]), o.tipRows ? o.tipRows(best) : defRows(best), o.tipNote ? o.tipNote(best) : null);
  });
  hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); dots.forEach((d) => d.remove()); dots.length = 0; tip.hide(); });
}

// ------------------------------------------------------------------ diverging columns: up above the line, down below
// o: {xDomain, xs, up, down, slot (minutes per candle), height, upColor, downColor, max, nowX, tipTitle(i), tipRows(i), title}
export function divColumns(el, o) {
  el.replaceChildren();
  const W = Math.max(200, Math.floor(el.clientWidth || 600)), H = o.height || 120;
  const m = { l: 44, r: 12, t: 8, b: 22 };
  const svg = s('svg', { width: W, height: H, class: 'chart', role: 'img', 'aria-label': o.title || 'chart' }, el);
  const x = lin(o.xDomain[0], o.xDomain[1], m.l, W - m.r);
  const maxV = o.max || Math.max(1, ...o.up.filter((v) => v != null), ...o.down.filter((v) => v != null));
  const y = lin(-maxV, maxV, H - m.b, m.t);
  for (const t of niceTicks(0, maxV, 2).filter((v) => v > 0 && v <= maxV)) {
    for (const sg of [1, -1]) {
      s('line', { x1: m.l, x2: W - m.r, y1: y(sg * t), y2: y(sg * t), class: 'grid' }, svg);
      s('text', { x: m.l - 8, y: y(sg * t) + 3.5, class: 'tick', 'text-anchor': 'end' }, svg).textContent = String(t);
    }
  }
  s('text', { x: m.l - 8, y: m.t + 3, class: 'tick', 'text-anchor': 'end', fill: o.upColor }, svg).textContent = '▲';
  s('text', { x: m.l - 8, y: H - m.b + 1, class: 'tick', 'text-anchor': 'end', fill: o.downColor }, svg).textContent = '▼';
  futureShade(svg, x, o.nowX, m, W, H);
  timeAxis(svg, x, o.xDomain, H - m.b + 15, 60);
  const slotW = x(o.xDomain[0] + (o.slot || 15)) - x(o.xDomain[0]);
  const bw = Math.max(2.5, Math.min(14, slotW * 0.62));
  const marks = [];
  o.xs.forEach((xx, i) => {
    const cx = x(xx), g = s('g', {}, svg);
    if (o.up[i] > 0) s('path', { d: roundedBar(cx - bw / 2, y(o.up[i]), bw, y(0) - y(o.up[i]) - 1, 'up'), fill: o.upColor }, g);
    if (o.down[i] > 0) s('path', { d: roundedBar(cx - bw / 2, y(0) + 1, bw, y(-o.down[i]) - y(0) - 1, 'down'), fill: o.downColor }, g);
    marks.push(g);
  });
  s('line', { x1: m.l, x2: W - m.r, y1: y(0), y2: y(0), class: 'axis' }, svg);
  const hit = s('rect', { x: m.l, y: 0, width: W - m.l - m.r, height: H, class: 'hit' }, svg);
  hit.addEventListener('pointermove', (ev) => {
    const r = svg.getBoundingClientRect(), px = ev.clientX - r.left;
    let best = -1, bd = 1e9;
    o.xs.forEach((xx, i) => { const d = Math.abs(x(xx) - px); if (d < bd) { bd = d; best = i; } });
    marks.forEach((g, i) => g.setAttribute('opacity', i === best ? 1 : 0.45));
    if (best >= 0) tip.show(ev, o.tipTitle ? o.tipTitle(best) : hhmm(o.xs[best]), o.tipRows ? o.tipRows(best) : [
      { color: o.upColor, label: 'up', value: o.up[best] ?? '–' }, { color: o.downColor, label: 'down', value: o.down[best] ?? '–' }]);
  });
  hit.addEventListener('pointerleave', () => { marks.forEach((g) => g.setAttribute('opacity', 1)); tip.hide(); });
  return svg;
}

export function roundedBar(x, y, w, hgt, dir) {
  if (!(hgt > 0) || !(w > 0)) return '';
  const r = Math.min(2.5, w / 2, hgt);
  if (dir === 'up') return `M${x},${y + hgt}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt}Z`;
  if (dir === 'right') return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt - r}Q${x + w},${y + hgt} ${x + w - r},${y + hgt}H${x}Z`;
  return `M${x},${y}V${y + hgt - r}Q${x},${y + hgt} ${x + r},${y + hgt}H${x + w - r}Q${x + w},${y + hgt} ${x + w},${y + hgt - r}V${y}Z`;
}

// ------------------------------------------------------------------ 100% stacked area (share of names in each band)
// o: {xDomain, xs, layers:[{name, values, color}] bottom to top, totals, height, nowX, endLabels, endW, tipTitle(i), title}
export function stackedArea(el, o) {
  el.replaceChildren();
  const W = Math.max(200, Math.floor(el.clientWidth || 600)), H = o.height || 140;
  const sideLabels = o.endLabels && W >= 520; // on narrow screens the labels go in a legend under the chart
  const endW = sideLabels ? (o.endW || 150) : 0;
  const m = { l: 44, r: 12 + endW, t: 8, b: 22 };
  const svg = s('svg', { width: W, height: H, class: 'chart', role: 'img', 'aria-label': o.title || 'chart' }, el);
  const x = lin(o.xDomain[0], o.xDomain[1], m.l, W - m.r);
  const y = lin(0, 100, H - m.b, m.t);
  for (const t of [0, 25, 50, 75, 100]) {
    s('line', { x1: m.l, x2: W - m.r, y1: y(t), y2: y(t), class: t === 50 ? 'ref' : 'grid' }, svg);
    s('text', { x: m.l - 8, y: y(t) + 3.5, class: 'tick', 'text-anchor': 'end' }, svg).textContent = `${t}%`;
  }
  futureShade(svg, x, o.nowX, m, W, H);
  timeAxis(svg, x, o.xDomain, H - m.b + 15, 60);
  const idx = o.xs.map((_, i) => i).filter((i) => o.totals[i] > 0);
  const cum = idx.map(() => 0);
  const bounds = [];
  o.layers.forEach((L) => {
    const lo = cum.slice();
    idx.forEach((i, k) => { cum[k] += (100 * (L.values[i] || 0)) / o.totals[i]; });
    bounds.push({ lo, hi: cum.slice() });
  });
  if (idx.length === 1) {
    const i = idx[0], cx = x(o.xs[i]);
    o.layers.forEach((L, li) => s('rect', { x: cx - 4, width: 8, y: y(bounds[li].hi[0]), height: Math.max(0, y(bounds[li].lo[0]) - y(bounds[li].hi[0])), fill: L.color }, svg));
  } else if (idx.length > 1) {
    o.layers.forEach((L, li) => {
      const top = idx.map((i, k) => [x(o.xs[i]), y(bounds[li].hi[k])]);
      const bot = idx.map((i, k) => [x(o.xs[i]), y(bounds[li].lo[k])]).reverse();
      s('path', { d: pathOf(top) + 'L' + bot.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join('L') + 'Z', fill: L.color, stroke: 'none' }, svg);
      if (li < o.layers.length - 1) s('path', { d: pathOf(top), class: 'sep' }, svg);
    });
  }
  if (o.endLabels && !sideLabels && idx.length) {
    const i = idx[idx.length - 1], lg = h('div', { class: 'legend' });
    o.layers.slice().reverse().forEach((L) => lg.append(h('span', { class: 'key' }, h('i', { style: { background: L.color } }), `${L.name} ${L.values[i] || 0} · ${Math.round((100 * (L.values[i] || 0)) / o.totals[i])}%`)));
    el.append(lg);
  }
  if (sideLabels && idx.length) {
    const k = idx.length - 1, i = idx[k], lx = W - endW + 6;
    const labs = o.layers.map((L, li) => ({ y: y((bounds[li].lo[k] + bounds[li].hi[k]) / 2), L, v: L.values[i] || 0 }));
    placeLabels(labs, m.t + 6, H - m.b - 2, 13);
    for (const lb of labs) {
      s('rect', { x: lx, y: lb.ly - 4, width: 8, height: 8, rx: 2, fill: lb.L.color }, svg);
      const t = s('text', { x: lx + 13, y: lb.ly + 4, class: 'endlab' }, svg);
      s('tspan', {}, t).textContent = `${lb.L.name}  `;
      s('tspan', { 'font-weight': 750, fill: css('--ink') }, t).textContent = String(lb.v);
      s('tspan', {}, t).textContent = ` · ${Math.round((100 * lb.v) / o.totals[i])}%`;
    }
  }
  const cross = s('line', { y1: m.t, y2: H - m.b, class: 'cross', visibility: 'hidden' }, svg);
  const hit = s('rect', { x: m.l, y: 0, width: W - m.l - m.r, height: H, class: 'hit' }, svg);
  hit.addEventListener('pointermove', (ev) => {
    const r = svg.getBoundingClientRect(), px = ev.clientX - r.left;
    let best = -1, bd = 1e9;
    for (const i of idx) { const d = Math.abs(x(o.xs[i]) - px); if (d < bd) { bd = d; best = i; } }
    if (best < 0) return;
    cross.setAttribute('x1', x(o.xs[best])); cross.setAttribute('x2', x(o.xs[best])); cross.setAttribute('visibility', 'visible');
    const rows = o.layers.slice().reverse().map((L) => ({ color: L.color, label: L.name, value: `${L.values[best] ?? 0}/${o.totals[best]} · ${Math.round((100 * (L.values[best] || 0)) / o.totals[best])}%` }));
    if (o.tipExtra) rows.push(...o.tipExtra(best));
    tip.show(ev, o.tipTitle ? o.tipTitle(best) : hhmm(o.xs[best]), rows);
  });
  hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); tip.hide(); });
  return svg;
}

// ------------------------------------------------------------------ heat grid: rows x candle columns
// o: {rows:[{key,label,sub,faded,sel}], cols:[{label, minute, major}], cell(i,j) -> null | {empty} | {fill,text,ink}
//     | {split:[{fill,text,ink},{fill,text,ink}]}, rowH, labW, valW, valHead, value(i)->{text,sub}, cursorCol,
//     onRow(i), tip(i,j,ev), title}
export function heatGrid(el, o) {
  el.replaceChildren();
  const W = Math.max(320, Math.floor(el.clientWidth || 900));
  const narrow = W < 520;
  const labW = o.labW || (narrow ? 112 : Math.min(240, Math.max(150, W * 0.2))), valW = narrow ? 62 : (o.valW ?? 92), rowH = o.rowH || 24, head = 22, gap = 2;
  const nC = o.cols.length;
  const colW = Math.max(6, Math.min(o.maxColW || 54, (W - labW - valW - 6) / Math.max(1, nC)));
  const gridW = colW * nC;
  const Wt = labW + gridW + valW + 6;
  const H = head + o.rows.length * rowH + 4;
  const svg = s('svg', { width: Wt, height: H, class: 'chart heat', role: 'img', 'aria-label': o.title || 'heatmap' }, el);
  let lastX = -1e9;
  const cursorX = o.cursorCol != null ? labW + o.cursorCol * colW + colW / 2 : null;
  o.cols.forEach((c, j) => {
    const cx = labW + j * colW + colW / 2;
    const isCur = j === o.cursorCol;
    if (!isCur && (!c.major || cx - lastX < 34 || (cursorX != null && Math.abs(cx - cursorX) < 34))) return;
    s('text', { x: cx, y: 14, class: isCur ? 'tick strong' : 'tick', 'text-anchor': 'middle' }, svg).textContent = c.label;
    if (!isCur) lastX = cx;
  });
  if (o.valHead) s('text', { x: labW + gridW + 10, y: 14, class: 'tick' }, svg).textContent = o.valHead;
  const fs = colW >= 30 ? 10 : 9;
  o.rows.forEach((r, i) => {
    const y0 = head + i * rowH;
    const g = s('g', { class: r.faded ? 'faded' : '' }, svg);
    if (r.sel) s('rect', { x: 0, y: y0, width: Wt, height: rowH, class: 'row-sel', rx: 4 }, g);
    const lt = s('text', { x: 4, y: y0 + rowH / 2 + 4, class: 'rowlab' }, g);
    const tl = s('tspan', { 'font-weight': r.bold ? 650 : null }, lt); tl.textContent = r.label;
    if (r.sub) { const st = s('tspan', { class: 'rowsub', dx: 6 }, lt); st.textContent = r.sub; }
    if (lt.getComputedTextLength && lt.getComputedTextLength() > labW - 10) {
      const full = r.label;
      let n = full.length;
      while (n > 4 && lt.getComputedTextLength() > labW - 10) { n -= 1; tl.textContent = full.slice(0, n) + '…'; }
    }
    for (let j = 0; j < nC; j++) {
      const c = o.cell(i, j);
      if (!c) continue;
      const x0 = labW + j * colW;
      if (c.empty) { s('rect', { x: x0 + gap / 2 + 0.5, y: y0 + gap / 2 + 0.5, width: colW - gap - 1, height: rowH - gap - 1, rx: 3, class: 'cell-empty' }, g); continue; }
      const parts = c.split ? [[c.split[0], y0 + gap / 2, (rowH - gap) / 2 - 0.5], [c.split[1], y0 + rowH / 2 + 0.5, (rowH - gap) / 2 - 0.5]] : [[c, y0 + gap / 2, rowH - gap]];
      for (const [p, yy, hh] of parts) {
        const rect = s('rect', { x: x0 + gap / 2, y: yy, width: colW - gap, height: hh, rx: c.split ? 2 : 3, fill: p.fill }, g);
        rect.addEventListener('pointermove', (ev) => o.tip && o.tip(i, j, ev));
        rect.addEventListener('pointerleave', () => tip.hide());
        if (o.onRow) rect.addEventListener('click', () => o.onRow(i));
        rect.style.cursor = o.onRow ? 'pointer' : 'default';
        if (p.text != null && colW >= 22 && hh >= 10) {
          const t = s('text', { x: x0 + colW / 2, y: yy + hh / 2 + fs * 0.36, class: 'celltext', 'text-anchor': 'middle', fill: p.ink || inkOn(p.fill), 'font-size': fs }, g);
          t.textContent = p.text;
        }
      }
    }
    const v = o.value ? o.value(i) : null;
    if (v) {
      const vt = s('text', { x: labW + gridW + 10, y: y0 + rowH / 2 + 4, class: 'rowval' }, g);
      vt.textContent = v.text;
      if (v.sub) { const d = s('tspan', { class: 'rowsub', dx: 5 }, vt); d.textContent = v.sub; }
    }
    if (o.onRow) {
      const hitL = s('rect', { x: 0, y: y0, width: labW, height: rowH, class: 'row-hit', rx: 4 }, g);
      hitL.addEventListener('click', () => o.onRow(i));
    }
  });
  if (o.cursorCol != null && o.cursorCol >= 0 && o.cursorCol < nC) {
    s('rect', { x: labW + o.cursorCol * colW + 0.5, y: head - 2, width: colW - 1, height: o.rows.length * rowH + 3, class: 'cursor-col' }, svg);
  }
  return svg;
}

// ------------------------------------------------------------------ sparkline
export function sparkline(values, { w = 76, hgt = 22, color, ref = null, domain } = {}) {
  const svg = s('svg', { width: w, height: hgt, class: 'chart spark' });
  const vals = values.filter((v) => v != null);
  if (!vals.length) return svg;
  let [lo, hi] = domain || [Math.min(...vals, ref ?? Infinity), Math.max(...vals, ref ?? -Infinity)];
  if (lo === hi) { lo -= 1; hi += 1; }
  const x = lin(0, Math.max(1, values.length - 1), 2, w - 4), y = lin(lo, hi, hgt - 3, 3);
  if (ref != null) s('line', { x1: 0, x2: w, y1: y(ref), y2: y(ref), class: 'ref' }, svg);
  let d = '', pen = false;
  values.forEach((v, i) => { if (v == null) { pen = false; return; } d += (pen ? 'L' : 'M') + x(i).toFixed(1) + ',' + y(v).toFixed(1); pen = true; });
  s('path', { d, fill: 'none', stroke: color || css('--ink-2'), 'stroke-width': 1.5, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }, svg);
  const li = values.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0).pop();
  if (li !== undefined) s('circle', { cx: x(li), cy: y(values[li]), r: 2.4, fill: color || css('--ink-2') }, svg);
  return svg;
}

// ------------------------------------------------------------------ session timeline (header scrubber)
// o: {open, close, scans:[{minute, time, label}], asof, now, onPick(i)}
export function scrubber(el, o) {
  el.replaceChildren();
  const W = Math.max(160, Math.floor(el.clientWidth || 400)), H = 38;
  const m = { l: 10, r: 10 };
  const svg = s('svg', { width: W, height: H, role: 'slider', 'aria-label': 'Scan', 'aria-valuenow': o.asof }, el);
  const x = lin(o.open, o.close, m.l, W - m.r);
  const ty = 13;
  s('line', { x1: x(o.open), x2: x(o.close), y1: ty, y2: ty, class: 'tl-track' }, svg);
  if (o.scans.length && o.asof >= 0) s('line', { x1: x(o.open), x2: x(o.scans[o.asof].minute), y1: ty, y2: ty, class: 'tl-done' }, svg);
  const step = W < 300 ? 120 : 60;
  let lastX = -1e9;
  for (let t = Math.ceil((o.open + 1) / step) * step; t < o.close; t += step) {
    s('line', { x1: x(t), x2: x(t), y1: ty + 5, y2: ty + 8, class: 'tl-tick' }, svg);
    if (x(t) - lastX > 32) { s('text', { x: x(t), y: 33, class: 'tl-lab', 'text-anchor': 'middle' }, svg).textContent = hhmm(t); lastX = x(t); }
  }
  if (o.now != null && o.now > o.open && o.now < o.close) s('line', { x1: x(o.now), x2: x(o.now), y1: ty - 7, y2: ty + 7, class: 'tl-now' }, svg);
  o.scans.forEach((sc, i) => { if (i !== o.asof) s('circle', { cx: x(sc.minute), cy: ty, r: 3.2, class: 'tl-dot' }, svg); });
  if (o.scans.length && o.asof >= 0) s('circle', { cx: x(o.scans[o.asof].minute), cy: ty, r: 6.5, class: 'tl-dot on' }, svg);
  el._sc = { o, x, svg };
  if (!el._wired) {
    el._wired = true;
    let dragging = false;
    const nearest = (ev) => {
      const { o: oo, x: xx, svg: sv } = el._sc;
      const r = sv.getBoundingClientRect(), px = ev.clientX - r.left;
      let best = -1, bd = 1e9;
      oo.scans.forEach((sc, i) => { const d = Math.abs(xx(sc.minute) - px); if (d < bd) { bd = d; best = i; } });
      return best;
    };
    const pick = (i) => { if (i >= 0 && i !== el._sc.o.asof) el._sc.o.onPick(i); };
    const stop = (ev) => { dragging = false; try { el.releasePointerCapture(ev.pointerId); } catch { /* not captured */ } };
    el.addEventListener('pointerdown', (ev) => { if (!el._sc.o.scans.length) return; dragging = true; try { el.setPointerCapture(ev.pointerId); } catch { /* old browser */ } tip.hide(); pick(nearest(ev)); });
    el.addEventListener('pointermove', (ev) => {
      const i = nearest(ev);
      if (i < 0) return;
      if (dragging) { pick(i); return; }
      const sc = el._sc.o.scans[i];
      tip.show(ev, sc.time, [{ label: sc.label || '', value: '' }]);
    });
    el.addEventListener('pointerup', stop);
    el.addEventListener('pointercancel', stop);
    el.addEventListener('pointerleave', () => tip.hide());
  }
  return svg;
}
