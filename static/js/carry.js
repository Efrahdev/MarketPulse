// Carry-over: yesterday's close, summed up per stock, read against today. One clean line per stock: who the stock is,
// yesterday's price through the day beside its close and O→C, each of yesterday's factors scored out of 100, delivery,
// then today's leader score and move. Tap a line and it opens into a raised white card that lays out the detail behind
// every score, one roomy tile per factor, each with its chart of yesterday on a shared time axis (09:15 to 15:30), and
// today so far underneath.
// The summary comes from the server (/api/carry, sdash/carry.py); today's figures from the day already loaded.
import {
  state, D, A, RD, val, buildupScores, buildType, ocPct, openStock, loadDay, hooks, section, pageHead, seg,
  h, s, v, mixc, isNum, fmtSigned, fmtAdapt, fmtPx, icon, ICON, clamp, scoreMeta, code, hover, tip,
} from './core.js';
import { downloadCSV } from './util.js';
import { eodChart, eodRead } from './eod3.js';

const TY_RULE = { 'Long build-up': 'price and OI both up', 'Short build-up': 'price down, OI up', 'Short covering': 'price up, OI down', 'Long unwinding': 'price and OI both down' };
const TY_AC = { 'Long build-up': 'LB', 'Short build-up': 'SB', 'Short covering': 'SC', 'Long unwinding': 'LU' };
const LOC_T = ['PDL ↓', 'PDV ↓', 'PDV ↑', 'PDH ↑'];
const LOC_L = ['At or below the day before’s low (PDL)', 'Inside the range, below the day before’s VWAP (PDV)', 'Inside the range, above the day before’s VWAP (PDV)', 'Above the day before’s high (PDH)'];
const LOC_Z = ['Below PDL', 'PDL to PDV', 'PDV to PDH', 'Above PDH'];
const sideOf = (ty) => (ty === 'Long build-up' || ty === 'Short covering' ? 1 : ty === 'Short build-up' || ty === 'Long unwinding' ? -1 : 0);
const sky = (p) => `color-mix(in oklab, var(--sky) ${isNum(p) ? Math.round(3 + 39 * Math.pow(clamp((p - 40) / 60, 0, 1), 1.3)) : 0}%, var(--surface))`;
const tone = (x) => (!isNum(x) || Math.abs(x) < 0.05 ? '' : x > 0 ? ' c-up' : ' c-down');
const fmtQty = (q) => (!isNum(q) ? '–' : q >= 1e7 ? `${(q / 1e7).toFixed(2)} Cr` : q >= 1e5 ? `${(q / 1e5).toFixed(1)} L` : q >= 1e3 ? `${Math.round(q / 1e3)}k` : String(Math.round(q)));
const fmtX = (r) => (!isNum(r) ? '–' : `${r >= 10 ? Math.round(r) : r.toFixed(1)}×`);
const fmtRv = (x) => (isNum(x) ? String(Math.round(x)) : '–');
const fmtDayShort = (s0) => { if (!s0) return ''; const d = new Date(s0 + 'T00:00:00'); return d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' }); };
const hm = (t) => { const [a, b] = String(t).split(':').map(Number); return a * 60 + b; };
const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
const GAP = 6, PAD = 13;   // the gap between columns; a row's side padding

// ---------------------------------------------------------------- the day's clock
/** One time axis for every chart: the open, then the close of each candle (09:15, 09:30 … 15:30). A price series gets
 * the open in front (worked out from the close and the open-to-close move); OI and RVOL start at the first close. */
function clock(cy) {
  const t = cy.times || [], step = t.length > 1 ? hm(t[1]) - hm(t[0]) : 15;
  return t.length ? [hhmm(hm(t[0]) - step), ...t] : [];
}
const openOf = (c, oc) => (isNum(c) && isNum(oc) ? ((1 + c / 100) / (1 + oc / 100) - 1) * 100 : null);
const dayPx = (y) => [openOf(y.close_pct, y.oc_pct), ...(y.series?.px || [])];
const atClose = (arr) => [null, ...(arr || [])];
/** Tick marks: the open, the close, and the half-hours nearest a quarter, half and three quarters of the way. */
function ticks(L) {
  const n = L.length - 1; if (n < 1) return [0];
  const out = [0];
  for (const f of [0.25, 0.5, 0.75]) {
    let best = -1;
    L.forEach((t, j) => { if (/:(00|30)$/.test(t) && j > 0 && j < n && (best < 0 || Math.abs(j - f * n) < Math.abs(best - f * n))) best = j; });
    if (best > 0 && !out.includes(best)) out.push(best);
  }
  out.push(n);
  return out;
}

// ---------------------------------------------------------------- small pieces
/** A score: its number in black over a thin line, green on the long side and red on the short side. */
function scoreCell(score, side, title) {
  if (!isNum(score)) return h('span', { class: 'muted', text: '–' });
  return h('span', { class: `lsc ${side > 0 ? 'lng' : side < 0 ? 'sht' : 'na'}`, title }, h('b', { text: String(score) }),
    h('span', { class: 'ln' }, h('i', { style: { width: `${clamp(score, 0, 100)}%` } })));
}
/** A sector or industry capsule tinted by yesterday's close: green up, red down, deeper when strong, amber when mixed. */
function yCap(text, g, ind, title) {
  const has = g && isNum(g.score), dd = has ? g.score_d || 0 : 0, strong = has && Math.abs(g.score) === 2;
  const t = !has ? v('ink3') : dd > 0 ? v('up') : dd < 0 ? v('down') : v('amber');
  const meta = has ? scoreMeta(g.score) : null;
  return h('span', { class: `cap ${ind ? 'ind' : 'sec'}${strong ? ' strong' : ''}${has ? '' : ' na'}`, style: { '--t': t }, text,
    title: `${title} · yesterday’s close${has ? `: ${meta.label} · median ${fmtPx(g.med)} · O→C ${fmtPx(g.oc_med)} · net OI ${fmtSigned(g.oi_med, 2, '%')} · ${g.up} up, ${g.down} down of ${g.n}` : ': no score'}` });
}
/** O→C on its soft tint, so it never reads as the price beside it; labelled where no heading sits above it. */
const ocv = (x, lab) => (isNum(x) ? h('span', { class: `ocv${lab ? ' lab' : ''} ${x > 0.05 ? 'up' : x < -0.05 ? 'down' : ''}` }, lab ? h('small', { text: 'O→C' }) : null, fmtPx(x)) : h('span', { class: 'muted', text: '–' }));
/** A factor score: the score out of 100 on a sky pill, deeper when higher. Hovering gives the reading behind it. */
function pill(score, name, lines, note) {
  const el = isNum(score) ? h('span', { class: 'ldp b cxp', style: { background: sky(score) }, text: String(score) }) : h('span', { class: 'cxp none', text: '–' });
  hover(el, () => [`${name}${isNum(score) ? ` · ${score} of 100` : ''}`, lines.filter(Boolean).map(([label, value]) => ({ label, value })), note || null]);
  return el;
}
/** A labelled pill for a tile's heading. */
const lg = (cls, text) => h('span', { class: 'cx-lg' }, h('i', { class: cls }), text);
const tpill = (label, score) => h('span', { class: 'cxt-p' }, label ? h('small', { text: label }) : null,
  isNum(score) ? h('span', { class: 'ldp b cxp', style: { background: sky(score) }, text: String(score) }) : h('span', { class: 'cxp none', text: '–' }));

// ---------------------------------------------------------------- charts (black and grey only)
const INK = () => v('ink'), SOFT = () => mixc('ink3', 32), REF = () => v('line2'), BAND = () => mixc('ink3', 7);
function svgBox(W, H, label) { const el = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: 'cxc', role: 'img', 'aria-label': label }); el.style.overflow = 'visible'; return el; }
function pathOf(pts) { let d = '', pen = false; for (const p of pts) { if (!p) { pen = false; continue; } d += `${pen ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`; pen = true; } return d; }
const txt = (svg, x, y, t, cls, anchor = 'start') => { const e = s('text', { x, y, 'text-anchor': anchor, class: cls }, svg); e.textContent = t; return e; };

/** A sparkline through the day around a dashed zero, for the row. */
function spark(vals, W, H, label, tipFn) {
  const svg = svgBox(W, H, label), n = vals.length, pad = 2.5, num = vals.filter(isNum);
  if (!num.length) { s('line', { x1: 0, x2: W, y1: H / 2, y2: H / 2, style: `stroke:${REF()};stroke-dasharray:2 3` }, svg); return svg; }
  let lo = Math.min(0, ...num), hi = Math.max(0, ...num); const sp = Math.max(hi - lo, 1.2), c = (hi + lo) / 2; lo = c - sp / 2; hi = c + sp / 2;
  const X = (i) => pad + (n <= 1 ? 0 : (i / (n - 1)) * (W - 2 * pad)), Y = (q) => pad + (1 - (q - lo) / (hi - lo)) * (H - 2 * pad);
  s('line', { x1: pad, x2: W - pad, y1: Y(0), y2: Y(0), style: `stroke:${REF()};stroke-width:1;stroke-dasharray:2 2.5` }, svg);
  const pts = vals.map((q, i) => (isNum(q) ? [X(i), Y(q)] : null));
  s('path', { d: pathOf(pts), style: `fill:none;stroke:${INK()};stroke-width:1.5;stroke-linejoin:round;stroke-linecap:round` }, svg);
  const last = [...pts].reverse().find(Boolean);
  if (last) s('circle', { cx: last[0], cy: last[1], r: 2.3, style: `fill:${INK()}` }, svg);
  if (tipFn) hover(svg, (e) => { const r = svg.getBoundingClientRect(); return tipFn(clamp(Math.round(((e.clientX - r.left) / r.width) * (n - 1)), 0, n - 1)); });
  return svg;
}

/** The frame every big chart shares: a plot area over a row of time labels, a hover guide, and a tooltip per slot. */
function frame(W, H, L, label, o = {}) {
  const AX = o.noAxis ? 0 : 16, top = o.top ?? 12, bot = H - AX - 4, px = 6, n = L.length;
  const svg = svgBox(W, H, label);
  const X = (j) => px + (n <= 1 ? 0 : (j / (n - 1)) * (W - 2 * px));
  if (isNum(o.band)) s('rect', { x: X(o.band), y: 2, width: W - px - X(o.band) + 2, height: bot - 2 + 3, rx: 4, style: `fill:${BAND()}` }, svg);
  if (!o.noAxis) {
    const tk = o.ticks || ticks(L);
    for (const j of tk) {
      s('line', { x1: X(j), x2: X(j), y1: bot + 3, y2: bot + 6, style: `stroke:${REF()};stroke-width:1` }, svg);
      txt(svg, X(j), H - 3, L[j], 'cxc-ax', j === 0 ? 'start' : j === n - 1 ? 'end' : 'middle');
    }
  }
  return { svg, X, top, bot, px, n };
}
function guide(F, rowsFn, snap) {
  const { svg, X, top, bot, n } = F;
  const g = s('line', { x1: 0, x2: 0, y1: top - 4, y2: bot, style: `stroke:${v('ink3')};stroke-width:1;stroke-dasharray:3 3;opacity:0;pointer-events:none` }, svg);
  const at = (e) => { const r = svg.getBoundingClientRect(), W = +svg.getAttribute('width'); const x = ((e.clientX - r.left) / r.width) * W; let j = clamp(Math.round(((x - X(0)) / (X(n - 1) - X(0) || 1)) * (n - 1)), 0, n - 1); return snap ? snap(j) : j; };
  svg.addEventListener('pointermove', (e) => { const j = at(e); g.setAttribute('x1', X(j)); g.setAttribute('x2', X(j)); g.style.opacity = '.6'; });
  svg.addEventListener('pointerleave', () => { g.style.opacity = '0'; });
  hover(svg, (e) => rowsFn(at(e)));
}

/** A line through the day around a dashed reference: zero for price and net OI, 100 for RVOL. */
function bigLine(vals, W, H, L, o) {
  const F = frame(W, H, L, o.label, o), { svg, X, top, bot } = F;
  const num = vals.filter(isNum);
  if (!num.length) { txt(svg, W / 2, (top + bot) / 2, 'Not read', 'cxc-ax', 'middle'); return svg; }
  let lo = Math.min(o.ref, ...num), hi = Math.max(o.ref, ...num);
  const sp = Math.max(hi - lo, o.minSpan || 1) * 1.16, c = (hi + lo) / 2; lo = c - sp / 2; hi = c + sp / 2;   // a little air above and below
  const Y = (q) => top + (1 - (q - lo) / (hi - lo || 1)) * (bot - top);
  s('line', { x1: X(0), x2: X(vals.length - 1), y1: Y(o.ref), y2: Y(o.ref), style: `stroke:${REF()};stroke-width:1;stroke-dasharray:3 3` }, svg);
  const pts = vals.map((q, i) => (isNum(q) ? [X(i), Y(q)] : null));
  if (o.fill) {
    const run = pts.filter(Boolean);
    if (run.length > 1) s('path', { d: `${pathOf(run)}L${run[run.length - 1][0].toFixed(1)},${Y(o.ref).toFixed(1)}L${run[0][0].toFixed(1)},${Y(o.ref).toFixed(1)}Z`, style: `fill:${mixc('ink3', 12)}` }, svg);
  }
  s('path', { d: pathOf(pts), style: `fill:none;stroke:${INK()};stroke-width:1.75;stroke-linejoin:round;stroke-linecap:round` }, svg);
  for (const [j, cls] of o.marks || []) {
    if (!pts[j]) continue;
    s('circle', { cx: pts[j][0], cy: pts[j][1], r: 2.6, style: `fill:${v('surface')};stroke:${INK()};stroke-width:1.3` }, svg);
    if (cls) txt(svg, pts[j][0], pts[j][1] + (cls === 'hi' ? -6 : 13), cls === 'hi' ? 'H' : 'L', 'cxc-lb', 'middle');
  }
  const li = pts.length - 1 - [...pts].reverse().findIndex(Boolean), last = pts[li];
  if (last) {
    s('circle', { cx: last[0], cy: last[1], r: 3, style: `fill:${INK()}` }, svg);
    const up = last[1] > (top + bot) / 2;
    txt(svg, last[0] - 5, last[1] + (up ? -7 : 14), o.fmt(vals[li]), 'cxc-v', 'end');
  }
  guide(F, (j) => [`${o.when}${L[j]}`, [{ color: INK(), label: o.name, value: isNum(vals[j]) ? o.fmt(vals[j]) : 'not read' }], o.note ? o.note(j) : null]);
  return svg;
}

/** Yesterday's candles: OI added above the line, OI cut below it. Black: above its own average (the dashed line);
 * grey: below. The day's largest addition carries a cap when it was a big spike. The shaded stretch is the last 90
 * minutes. Candle k sits between the clock's ticks k and k+1, so it lines up with the other charts. */
function bigCandles(y, cy, W, H, L) {
  const add = y.series.add, red = y.series.red, n = add.length, ev = cy.event_above || 100, cap = Math.max(300, (cy.shock_min || 200) * 1.25);
  const b = cy.late_start;
  const F = frame(W, H, L, `OI added and cut, candle by candle: ${y.steady_k} of ${y.steady_n} additions above their own average; largest ${Math.round(y.spike ?? 0)}% of its average`, { band: isNum(b) ? b + 1 : null });
  const { svg, X, top, bot } = F;
  const mid = Math.round(top + (bot - top) * 0.68), up = mid - top - 1, dn = bot - mid - 1, slot = X(1) - X(0), bw = Math.max(2, slot * 0.62);
  const Yu = (x) => mid - (up * Math.min(x, cap)) / cap;
  let pk = -1;
  add.forEach((x, i) => { if (isNum(x) && (pk < 0 || x > add[pk])) pk = i; });
  for (let i = 0; i < n; i++) {
    const x0 = X(i) + (slot - bw) / 2, a = add[i], r = red[i];
    if (isNum(a) && a > 0) {
      s('rect', { x: x0, y: Yu(a), width: bw, height: mid - Yu(a), rx: Math.min(1.5, bw / 2), style: `fill:${a > ev ? INK() : SOFT()}` }, svg);
      if (i === pk && y.spike_big) s('rect', { x: x0 - 1, y: Yu(a) - 4, width: bw + 2, height: 2, rx: 1, style: `fill:${INK()}` }, svg);
    }
    if (isNum(r) && r > 0) {
      const hh = (dn * Math.min(r, cap)) / cap;
      s('rect', { x: x0, y: mid + 1, width: bw, height: hh, rx: Math.min(1.5, bw / 2), style: `fill:${r > ev ? mixc('ink', 58) : SOFT()}` }, svg);
    }
  }
  s('line', { x1: X(0), x2: X(n), y1: mid + 0.5, y2: mid + 0.5, style: `stroke:${REF()};stroke-width:1` }, svg);
  s('line', { x1: X(0), x2: X(n), y1: Yu(ev), y2: Yu(ev), style: `stroke:${v('ink3')};stroke-width:.9;stroke-dasharray:3 3;opacity:.8` }, svg);
  // hover reads the candle under the pointer, between two ticks
  const { svg: el } = F;
  const g = s('rect', { x: 0, y: top - 4, width: slot, height: bot - top + 4, rx: 2, style: `fill:${mixc('ink3', 10)};opacity:0;pointer-events:none` }, el);
  const at = (e) => { const r = el.getBoundingClientRect(), x = ((e.clientX - r.left) / r.width) * W; return clamp(Math.floor((x - X(0)) / slot), 0, n - 1); };
  el.addEventListener('pointermove', (e) => { const i = at(e); g.setAttribute('x', X(i)); g.style.opacity = '1'; });
  el.addEventListener('pointerleave', () => { g.style.opacity = '0'; });
  hover(el, (e) => {
    const i = at(e), a = add[i], r = red[i];
    return [`Yesterday, ${L[i]}–${L[i + 1]} candle`, [
      { color: isNum(a) && a > ev ? INK() : SOFT(), label: 'OI added', value: isNum(a) ? `${Math.round(a)}% of its average` : 'not read' },
      { color: isNum(r) && r > ev ? mixc('ink', 58) : SOFT(), label: 'OI cut', value: isNum(r) ? `${Math.round(r)}% of its average` : 'not read' }],
      i === pk ? `The day’s largest addition${y.spike_big ? ', a big spike' : ''}.` : isNum(a) && a > ev ? 'Above its own average: counts as a persistent addition.' : null];
  });
  return svg;
}

/** The last 90 minutes on their own: each candle's OI added (up) and cut (down), black when above its average, under
 * the price line from 14:00, so the price's reaction to the fresh OI reads at a glance. */
function bigLate(y, cy, W, H, L) {
  const b = cy.late_start, px = y.series.px, add = y.series.add, red = y.series.red, T = px.length;
  const LL = L.slice(b + 1), n = T - b;   // the clock from 14:00 (the close of the candle before the stretch)
  const F = frame(W, H, LL, `From ${cy.late_from} to the close: price ${fmtPx(y.late_dprice)}, net OI ${fmtAdapt(y.late_doi)} points`, { ticks: LL.map((t, j) => j).filter((j) => /:(00|30)$/.test(LL[j]) || j === 0 || j === LL.length - 1) });
  const { svg, X, top, bot } = F;
  if (n < 2) return svg;
  const ev = cy.event_above || 100, cap = 300, slot = X(1) - X(0), bw = Math.max(4, slot * 0.44);
  const pTop = top, pBot = top + (bot - top) * 0.52, bTop = pBot + 10, mid = bTop + (bot - bTop) * 0.64;
  for (let j = 1; j < n; j++) {
    const a = add[b + j], r = red[b + j], x = X(j) - slot / 2 - bw / 2;
    if (isNum(a) && a > 0) { const hh = ((mid - bTop) * Math.min(a, cap)) / cap; s('rect', { x, y: mid - hh, width: bw, height: hh, rx: 1.5, style: `fill:${a > ev ? INK() : SOFT()}` }, svg); }
    if (isNum(r) && r > 0) { const hh = ((bot - mid - 1) * Math.min(r, cap)) / cap; s('rect', { x, y: mid + 1, width: bw, height: hh, rx: 1.5, style: `fill:${r > ev ? mixc('ink', 58) : SOFT()}` }, svg); }
  }
  s('line', { x1: X(0), x2: X(n - 1), y1: mid + 0.5, y2: mid + 0.5, style: `stroke:${REF()};stroke-width:1` }, svg);
  const p0 = px[b], rel = px.slice(b).map((q) => (isNum(q) && isNum(p0) ? q - p0 : null)), num = rel.filter(isNum);
  if (num.length) {
    let lo = Math.min(0, ...num), hi = Math.max(0, ...num); const sp = Math.max(hi - lo, 0.8), c = (hi + lo) / 2; lo = c - sp / 2; hi = c + sp / 2;
    const Y = (q) => pTop + (1 - (q - lo) / (hi - lo)) * (pBot - pTop);
    s('line', { x1: X(0), x2: X(n - 1), y1: Y(0), y2: Y(0), style: `stroke:${REF()};stroke-width:1;stroke-dasharray:3 3` }, svg);
    const pts = rel.map((q, j) => (isNum(q) ? [X(j), Y(q)] : null));
    s('path', { d: pathOf(pts), style: `fill:none;stroke:${INK()};stroke-width:1.75;stroke-linejoin:round;stroke-linecap:round` }, svg);
    if (pts[0]) s('circle', { cx: pts[0][0], cy: pts[0][1], r: 2.6, style: `fill:${v('surface')};stroke:${INK()};stroke-width:1.3` }, svg);
    const last = [...pts].reverse().find(Boolean);
    if (last) { s('circle', { cx: last[0], cy: last[1], r: 3, style: `fill:${INK()}` }, svg); txt(svg, last[0] - 5, last[1] + (last[1] > (pTop + pBot) / 2 ? -7 : 14), fmtPx(rel[rel.length - 1]), 'cxc-v', 'end'); }
  }
  guide(F, (j) => [j === 0 ? `Yesterday ${LL[0]}: the start of the stretch` : `Yesterday, ${LL[j - 1]}–${LL[j]} candle`, [
    { color: INK(), label: `Price since ${cy.late_from}`, value: fmtPx(rel[j]) },
    j ? { color: isNum(add[b + j]) && add[b + j] > ev ? INK() : SOFT(), label: 'OI added', value: isNum(add[b + j]) ? `${Math.round(add[b + j])}% of its average` : 'not read' } : null,
    j ? { color: isNum(red[b + j]) && red[b + j] > ev ? mixc('ink', 58) : SOFT(), label: 'OI cut', value: isNum(red[b + j]) ? `${Math.round(red[b + j])}% of its average` : 'not read' } : null], null]);
  return svg;
}

/** Where it closed against the day before's levels: four zones, the one it closed in filled black. */
function zones(loc) {
  return h('div', { class: 'cxl', role: 'img', 'aria-label': loc == null ? 'Location not known' : LOC_L[loc] },
    h('div', { class: 'cxl-z' }, ...LOC_Z.map((t, k) => h('span', { class: k === loc ? 'on' : '', text: t }))),
    h('div', { class: 'cxl-t' }, ...['PDL', 'PDV', 'PDH'].map((t, k) => h('span', { style: { left: `${(k + 1) * 25}%` }, text: t }))));
}

/** Delivery against its own 40 days: the quantity and the delivery %, each as a multiple of the larger of its 40-day
 * mean and median. The tick is that baseline (1×); black when the reading beat it, grey when it did not. */
function delivBlock(dl) {
  const M = 4, bar = (label, r, ok, sub) => h('div', { class: 'cxv-r' },
    h('div', { class: 'cxv-h' }, h('span', { text: label }), h('b', { class: ok ? 'ok' : '', text: fmtX(r) })),
    h('div', { class: 'cxv-b' }, h('i', { class: ok ? 'ok' : '', style: { width: `${isNum(r) ? Math.max(1.5, (Math.min(r, M) / M) * 100) : 0}%` } }), h('em', { style: { left: `${100 / M}%` } })),
    h('div', { class: 'cxv-n', text: sub }));
  return h('div', { class: 'cxv' },
    bar('Delivered quantity', dl.rq, dl.q_ok, `${fmtQty(dl.qty)} · 40-day mean ${fmtQty(dl.q_mean)}, median ${fmtQty(dl.q_med)}`),
    bar('Delivery %', dl.rp, dl.p_ok, `${Math.round(dl.pct)}% · 40-day mean ${Math.round(dl.p_mean)}%, median ${Math.round(dl.p_med)}%`));
}
const delivState = (dl) => (!dl ? 'No data' : !isNum(dl.score) ? 'Too little history' : dl.thin ? 'Too thin' : dl.q_ok && dl.p_ok ? 'Above both' : !dl.q_ok ? 'Qty below' : 'Del% below');
const delivWhy = (dl) => (dl.thin ? 'Under 1 lakh shares traded, so it is too thin to score well.' : dl.q_ok && dl.p_ok ? 'Both beat the larger of their 40-day mean and median.' : !dl.q_ok ? 'The quantity did not beat its 40-day mean and median, so the score is held under 45.' : 'The delivery % did not beat its 40-day mean and median, so the score is held under 60.');

// ---------------------------------------------------------------- columns
/** Columns: heading, width, alignment (r right, c centre), group, sort value, frozen pane. */
function cols() {
  const sc = (n) => (r) => r.y.scores?.[n];
  const Y = 'YESTERDAY’S CLOSE', O = 'YESTERDAY’S OI', L = 'LAST 90 MIN', VL = 'VOLUME · LEVELS', DL = 'DELIVERY', TD = 'TODAY';
  return [
    { k: 'rk', t: '#', w: 22, r: 1, fz: 'l0', gk: 'L' },
    { k: 'sym', t: 'Stock', w: 96, s: (r) => r.sym, alpha: 1, fz: 'l1 gap', gk: 'L' },
    { k: 'sec', t: 'Sector', w: 48, s: (r) => r.sector, alpha: 1 },
    { k: 'ind', t: 'Industry', w: 204, s: (r) => r.industry, alpha: 1 },
    { k: 'ypx', t: 'Through the day', w: 76, g: Y },
    { k: 'close', t: 'Close %', w: 56, r: 1, g: Y, s: (r) => r.y.close_pct },
    { k: 'yoc', t: 'O→C', w: 62, r: 1, g: Y, s: (r) => r.y.oc_pct },
    { k: 'persist', t: 'Persistent adds', w: 72, c: 1, g: O, s: sc('persist') },
    { k: 'spike', t: 'Big spike', w: 52, c: 1, g: O, s: sc('spike') },
    { k: 'net', t: 'Net OI', w: 52, c: 1, g: O, s: sc('net') },
    { k: 'fresh', t: 'Fresh OI', w: 52, c: 1, g: L, s: sc('fresh') },
    { k: 'react', t: 'Price reaction', w: 58, c: 1, g: L, s: sc('react') },
    { k: 'rv', t: 'RVOL', w: 52, c: 1, g: VL, s: sc('rvol') },
    { k: 'loc', t: 'Location', w: 58, c: 1, g: VL, s: sc('loc') },
    { k: 'dl', t: 'vs 40 days', w: 54, c: 1, g: DL, s: sc('deliv') },
    { k: 'ls', t: 'Leader score', w: 56, c: 1, g: TD, s: (r) => r.t.score, fz: 'r3 gap' },
    { k: 'tpx', t: 'Price %', w: 56, r: 1, g: TD, s: (r) => r.t.p, fz: 'r2 gap' },
    { k: 'toc', t: 'O→C', w: 62, r: 1, g: TD, s: (r) => r.t.oc, fz: 'r1 gap' },
    { k: 'go', t: '', w: 60, r: 1, fz: 'r0 gap', gk: 'R' },
  ];
}

export function renderCarry(el, later) {
  const d = D(), a = A(), cy = state.carry, cs = state.cx || (state.cx = { side: 'all', sort: null, all: false });
  const open = cs.open || (cs.open = new Set());
  const head = pageHead('Carry-over', null, null);
  if (!cy || cy.date !== d.date || cy.dataset !== d.dataset) { el.replaceChildren(head, section('Yesterday into today', 'Loading the previous day…', null)); return; }
  if (!cy.prev_date) {
    el.replaceChildren(head, section('Yesterday into today', 'There is no earlier day stored for this dataset yet. Once two trading days are stored, this tab joins each stock’s previous close to today.', null));
    return;
  }
  const sc = buildupScores(a, 'build');
  const rows = [];
  for (const m of d.stocks) {
    const y = cy.stocks[m.sym];
    if (!y || !m.pres[a] && !isNum(y.order)) continue;
    const p = val(m, 'price_pct', a), oi = val(m, 'oi_pct', a), q = sc.get(m.sym);
    const tty = buildType(p, oi);
    rows.push({ sym: m.sym, m, sector: m.sector, industry: m.industry, y,
      t: { p, oc: ocPct(m, a), score: q?.score ?? null, rank: q?.rank ?? null, type: tty, side: sideOf(tty), pres: !!m.pres[a] } });
  }
  const side = cs.side;
  const list = rows.filter((r) => side === 'all' || (side === 'long' ? r.y.side > 0 : side === 'short' ? r.y.side < 0 : r.t.side && r.y.side && r.t.side === r.y.side));
  const C = cols();
  const S = cs.sort || { k: 'order', dir: -1 };
  const col = C.find((c) => c.k === S.k && c.s) || { s: (r) => r.y.order };
  list.sort((p, q) => {
    const x = col.s(p), y = col.s(q);
    if (x == null && y == null) return p.sym.localeCompare(q.sym);
    if (x == null) return 1; if (y == null) return -1;
    return (col.alpha ? String(x).localeCompare(String(y)) : x - y) * S.dir || p.sym.localeCompare(q.sym);
  });
  const shown = cs.all ? list : list.slice(0, 30);
  const grid = C.map((c) => c.w + 'px').join(' ');
  const W = Object.fromEntries(C.map((c) => [c.k, c.w]));
  // frozen-pane offsets, from the column widths: the stock after the rank; today's columns before the last one
  const r1 = W.go + GAP + PAD, r2 = r1 + W.toc + GAP, r3 = r2 + W.tpx + GAP;
  const fz = { '--cx-l1': `${PAD + W.rk}px`, '--cx-r1': `${r1}px`, '--cx-r2': `${r2}px`, '--cx-r3': `${r3}px`, '--cx-gl': `${PAD + W.rk + GAP + W.sym + 8}px` };
  const al = (c) => (c.r ? ' r' : c.c ? ' c' : '');
  const runs = [];
  for (const c of C) { const gk = c.gk || c.g || ''; const last = runs[runs.length - 1]; if (last && last.gk === gk && (gk || !c.g)) last.n++; else runs.push({ gk, g: c.g || '', n: 1 }); }
  const runFz = (x) => (x.gk === 'L' ? 'cx-fz l0' : x.gk === 'R' ? 'cx-fz r0' : x.g === 'TODAY' ? 'cx-fz r1x' : '');
  const th = (c) => {
    if (!c.s) return h('span', { class: `cx-th static lc-${c.k}${al(c)}`, text: c.t });
    const on = S.k === c.k, arrow = on ? (S.dir < 0 ? '↓' : '↑') : '';
    return h('button', { type: 'button', class: `cx-th lc-${c.k}${al(c)}${on ? ' on' : ''}`, title: `Sort by ${c.t}`, 'aria-sort': on ? (S.dir < 0 ? 'descending' : 'ascending') : 'none',
      onclick: () => { cs.sort = on ? { k: c.k, dir: -S.dir } : { k: c.k, dir: c.alpha ? 1 : -1 }; hooks.render(); } },
    c.r && arrow ? `${arrow} ${c.t}` : arrow ? `${c.t} ${arrow}` : c.t);
  };
  const cell = (c, node) => h('div', { class: `cxc-cell${c.fz ? ` cx-fz ${c.fz}` : ''}${al(c)}` }, node);
  const hd = h('div', { class: 'ld-head cx-head' },
    h('div', { class: 'ld-groups', style: { gridTemplateColumns: grid } }, ...runs.map((x) => h('span', { class: [x.g ? 'grp' : '', runFz(x)].filter(Boolean).join(' '), style: x.n > 1 ? { gridColumn: `span ${x.n}` } : null, title: x.g === 'LAST 90 MIN' ? `${cy.late_from} to ${cy.close_time}` : null }, x.g ? h('span', { class: 'gl', text: x.g }) : null))),
    h('div', { class: 'ld-cols', style: { gridTemplateColumns: grid } }, ...C.map((c) => cell(c, th(c)))));
  const prevKey = `${d.dataset}|${cy.prev_date}`;
  const openPrev = async (sym) => { state.follow = false; await loadDay(prevKey); state.asof = RD().T - 1; openStock(sym); };
  const L = clock(cy), T0 = d.scans.length;
  const LATE = `${cy.late_from}–${cy.close_time}`;

  // ---- the detail card under a row, built the first time it opens
  const panel = (r) => {
    const y = r.y, f = y.scores || {}, dl = y.delivery;
    const draws = [];
    const chart = (fn) => { const slot = h('div', { class: 'cxt-c' }); slot._draw = fn; draws.push(slot); return slot; };
    const tile = (cls, k, pills, reading, body, foot) => h('section', { class: `cxt${cls ? ' ' + cls : ''}` },
      h('div', { class: 'cxt-h' }, h('h4', { class: 'cxt-k', text: k }), pills ? h('div', { class: 'cxt-s' }, ...[].concat(pills)) : null),
      reading ? h('p', { class: 'cxt-r' }, ...[].concat(reading)) : null, body, foot ? h('div', { class: 'cxt-f' }, ...[].concat(foot)) : null);
    const B = (t) => h('b', { text: t });
    // price
    const px = dayPx(y);
    let hi = -1, lo = -1;
    px.forEach((q, j) => { if (!isNum(q)) return; if (hi < 0 || q > px[hi]) hi = j; if (lo < 0 || q < px[lo]) lo = j; });
    const pxTile = tile('', 'Price through the day', h('span', { class: 'cx-px' }, h('b', { class: tone(y.close_pct).trim(), text: fmtPx(y.close_pct) }), ocv(y.oc_pct, true)),
      [isNum(px[0]) ? ['Opened ', B(fmtPx(px[0])), ', '] : '', hi >= 0 ? ['high ', B(fmtPx(px[hi])), ` at ${L[hi]}, low `, B(fmtPx(px[lo])), ` at ${L[lo]}, `] : '', 'closed ', B(fmtPx(y.close_pct)), '.'].flat(),
      chart((w) => bigLine(px, w, 116, L, { ref: 0, refLabel: 'previous close', minSpan: 1.5, fmt: fmtPx, name: 'Price', when: 'Yesterday ', label: `Yesterday’s price through the day, closing ${fmtPx(y.close_pct)}`, marks: [[0, null], [hi, 'hi'], [lo, 'lo']].filter(([j, k]) => j >= 0 && (!k || (j > 2 && j < px.length - 3))) })),
      [lg('dash', 'Previous close'), lg('ring', 'Open'), lg('txt', 'H, L: the day’s high and low')]);
    // candles: persistent adds and the big spike
    const cdTile = tile('w2', 'OI added and cut, candle by candle', [tpill('Persistent adds', f.persist), tpill('Big spike', f.spike)],
      [B(`${y.steady_k} of ${y.steady_n}`), ' candles added OI above their own average.', isNum(y.spike) ? [' The largest addition was ', B(`${Math.round(y.spike)}%`), ` of its average, at ${y.spike_at}${y.spike_big ? ', a big spike' : ''}.`] : ''].flat(),
      chart((w) => bigCandles(y, cy, w, 116, L)),
      [lg('txt', 'Up: OI added · down: OI cut'), lg('k', 'Above its own average'), lg('g', 'Below'), lg('dash', 'Its average'), lg('cap', 'Big spike'), lg('band', `Last 90 minutes`)]);
    // net OI
    const netTile = tile('', 'Net OI through the day', tpill('', f.net),
      ['Closed ', B(fmtAdapt(y.oi_pct, '%')), ' against the session before', y.type ? ['. With the price, a ', B(y.type.toLowerCase()), ` (${TY_AC[y.type]}): ${TY_RULE[y.type]}.`] : '.'].flat(),
      chart((w) => bigLine(atClose(y.series.oi), w, 116, L, { ref: 0, refLabel: '0', minSpan: 2, fill: true, fmt: (x) => fmtAdapt(x, '%'), name: 'Net OI', when: 'Yesterday ', label: `Net OI through yesterday, closing ${fmtAdapt(y.oi_pct, '%')}` })),
      [lg('dash', 'Previous close'), lg('area', 'Net OI change since')]);
    // last 90 minutes
    const lateLt = isNum(y.late_doi) && isNum(y.late_dprice) && y.late_doi !== 0 && y.late_dprice !== 0 ? (y.late_dprice > 0 ? (y.late_doi > 0 ? 'Long build-up' : 'Short covering') : (y.late_doi > 0 ? 'Short build-up' : 'Long unwinding')) : null;
    const lateTile = tile('r3', 'Last 90 min', [tpill('Fresh OI', f.fresh), tpill('Reaction', f.react)],
      [`From ${cy.late_from} to ${cy.close_time}, net OI moved `, B(`${fmtAdapt(y.late_doi)} pts`), ' and price ', B(fmtPx(y.late_dprice)), lateLt ? `: a late ${lateLt.toLowerCase()}. ` : '. ', `${y.late_k} of ${y.late_n} candles added above their average, ${y.late_red_k} cut above it.`],
      chart((w) => bigLate(y, cy, w, 116, L)),
      [lg('ln', `Price since ${cy.late_from}`), lg('txt', 'Bars: OI added ↑ cut ↓'), lg('k', 'Above its average'), lg('g', 'Below')]);
    // RVOL
    const rvTile = tile('r3', 'RVOL through the day', tpill('', f.rvol),
      ['Closed at ', B(fmtRv(y.rvol)), isNum(y.rvol) ? `, ${fmtX(y.rvol / 100)} the usual volume for the time of day.` : '.'],
      chart((w) => bigLine(atClose(y.series.rv), w, 116, L, { ref: 100, refLabel: 'usual (100)', minSpan: 80, fmt: fmtRv, name: 'RVOL', when: 'Yesterday ', label: `RVOL through yesterday, closing ${fmtRv(y.rvol)}` })),
      [lg('dash', '100: the usual volume for the time of day')]);
    // location
    const locTile = tile('r3 loc', 'Where it closed', tpill('', f.loc),
      y.loc == null ? 'Not known.' : [B(LOC_L[y.loc]), '. L, V and H are the day before’s low, VWAP and high.'],
      h('div', { class: 'cxt-c' }, zones(y.loc)));
    // the last three sessions: volume with its delivered part, delivery %, futures OI and VWAP, each against its
    // own 40-day normal (replaces the one-day delivery tile; the delivery score and its reason stay here)
    const e3 = y.eod3;
    const dlWhy = dl && isNum(dl.score) ? [delivWhy(dl), isNum(dl.traded) ? ` Traded ${fmtQty(dl.traded)}.` : ''].join('') : dl ? 'Needs 10 or more earlier days of delivery data.' : cy.delivery ? 'No delivery figures for this stock.' : 'Awaiting the delivery file.';
    const dlTile = tile('wf e3', `Last ${e3 ? e3.days.length : 3} sessions · volume, delivery and futures OI against their 40-day normal, with VWAP`, tpill('Delivery score', f.deliv),
      null,
      e3 && e3.days.length ? h('div', { class: 'e3-b' }, chart((w) => eodChart(e3, w)),
        eodRead(e3, h('p', { class: 'e3-dw' }, h('b', { text: `Delivery score ${isNum(f.deliv) ? f.deliv : '–'}: ` }), dlWhy)))
        : h('div', { class: 'cxt-c' }, h('span', { class: 'cx-nodl', text: cy.eod3 ? 'No end-of-day rows for this stock yet' : 'Awaiting the nightly run (NSE end-of-day files)' })),
      e3 ? [lg('vol', 'Traded shares (capsule)'), lg('dlv', 'Delivered part, with its % inside'), lg('tk', 'Normal delivery %'),
        lg('lb', 'OI added (LB, SB)'), lg('lu', 'OI cut (SC, LU)'), lg('ln', 'VWAP'), lg('cl', 'Close'), lg('bd', 'All three above normal'),
        h('span', { text: 'Normal = the larger of the 40-day mean and median. Futures OI: every expiry added up; a faded OI bar is an expiry day (the expiring month settles) and is left out of the reading.' })] : null);
    // today so far, on the same clock
    const tpx = L.map(() => null);
    if (isNum(r.t.p) && isNum(r.t.oc)) tpx[0] = openOf(r.t.p, r.t.oc);
    for (let j = 0; j <= Math.min(a, T0 - 1); j++) { const k = L.indexOf(d.scans[j].label); if (k >= 0 && r.m.pres[j]) tpx[k] = val(r.m, 'price_pct', j); }
    let kl = -1; tpx.forEach((q, k) => { if (isNum(q)) kl = k; });
    const tL = L.slice(0, kl + 1), tv = tpx.slice(0, kl + 1);
    const today = h('div', { class: 'cxd-today' },
      h('h4', { class: 'cxt-k', text: `Today so far · ${d.scans[a].label}` }),
      kl > 0 ? chart((w) => bigLine(tv, Math.min(w, 300), 70, tL, { ref: 0, minSpan: 1, fmt: fmtPx, name: 'Price', when: 'Today ', top: 9, ticks: [0, kl], label: `Today’s price so far, ${fmtPx(r.t.p)}`, marks: [[0, null]] })) : null,
      h('span', { class: 'cx-px' }, h('b', { class: tone(r.t.p).trim(), text: isNum(r.t.p) ? fmtPx(r.t.p) : '–' }), ocv(r.t.oc, true)),
      r.t.pres ? h('span', { class: 'cxd-ls' }, h('small', { text: 'Leader score' }), scoreCell(r.t.score, r.t.side, ''), h('span', { class: 'cx-rank', text: [r.t.type, r.t.rank ? `rank ${r.t.rank}` : ''].filter(Boolean).join(' · ') })) : h('span', { class: 'muted', text: 'Not in this scan' }),
      h('div', { class: 'cxd-act' },
        h('button', { type: 'button', class: 'btn ghost sm', title: `Open ${r.sym}’s stock card for today`, onclick: (e) => { e.stopPropagation(); openStock(r.sym); } }, 'Stock card today', icon(ICON.arrowR, 12)),
        h('button', { type: 'button', class: 'btn ghost sm', title: `Open ${r.sym}’s stock card on ${fmtDayShort(cy.prev_date)}`, onclick: (e) => { e.stopPropagation(); openPrev(r.sym); } }, `Stock card ${fmtDayShort(cy.prev_date)}`, icon(ICON.arrowR, 12))));
    const body = h('div', { class: 'cxd' },
      h('div', { class: 'cxd-grid' }, pxTile, cdTile, netTile, lateTile, rvTile, locTile, dlTile), today);
    const outer = h('div', { class: 'cxd-o' }, h('div', { class: 'cxd-clip' }, body));
    outer._draws = draws;
    outer.addEventListener('click', (e) => e.stopPropagation());
    return outer;
  };
  const draw = (outer) => { for (const slot of outer._draws) { const w = Math.floor(slot.clientWidth); if (w > 0 && w !== slot._w) { slot._w = w; slot.replaceChildren(slot._draw(w)); } } };
  const toggle = (wrap, r, row) => {
    const on = !wrap.classList.contains('open');
    tip.hide();
    if (on) open.add(r.sym); else open.delete(r.sym);
    row.setAttribute('aria-expanded', String(on));
    if (on && !wrap._panel) { wrap._panel = panel(r); wrap.append(wrap._panel); }
    if (on) { void wrap.offsetHeight; draw(wrap._panel); }
    wrap.classList.toggle('open', on);
  };

  // the delivery score opens the card straight at the three-session picture
  const dlCell = (el, r) => {
    el.style.cursor = 'pointer';
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const wrap = el.closest('.cxw'), row = wrap && wrap.querySelector('.cx-row');
      if (!wrap) return;
      if (!wrap.classList.contains('open')) toggle(wrap, r, row);
      const go = () => { const t3 = wrap.querySelector('.cxt.e3'); if (!t3) return; t3.scrollIntoView({ behavior: 'smooth', block: 'center' }); t3.classList.remove('flash'); void t3.offsetWidth; t3.classList.add('flash'); };
      setTimeout(go, 320);
    });
    return el;
  };
  const body = shown.map((r, i) => {
    const y = r.y, f = y.scores || {}, dl = y.delivery;
    const px = dayPx(y);
    const lateLt = isNum(y.late_doi) && isNum(y.late_dprice) && y.late_doi !== 0 && y.late_dprice !== 0 ? (y.late_dprice > 0 ? (y.late_doi > 0 ? 'Long build-up' : 'Short covering') : (y.late_doi > 0 ? 'Short build-up' : 'Long unwinding')) : null;
    const content = {
      rk: h('span', { class: 'ld-rk', text: String(i + 1) }),
      sym: h('span', { class: 'ld-sym', text: r.sym, title: r.m.desc || r.sym }),
      sec: h('span', { class: 'ld-cap' }, yCap(code(r.sector), cy.sectors[r.sector], false, r.sector)),
      ind: h('span', { class: 'ld-cap' }, yCap(r.industry, cy.industries[`${r.sector}|${r.industry}`], true, r.industry)),
      ypx: spark(px, W.ypx, 26, `Yesterday’s price through the day, closing ${fmtPx(y.close_pct)}`, (j) => [`Yesterday ${L[j]}`, [{ color: INK(), label: 'Price %', value: fmtPx(px[j]) }], j === 0 ? 'The open' : null]),
      close: h('b', { class: 'cx-n' + tone(y.close_pct), title: `Closed ${fmtPx(y.close_pct)} against the session before`, text: fmtPx(y.close_pct) }),
      yoc: ocv(y.oc_pct),
      persist: pill(f.persist, 'Persistent adds', [['Candles adding OI above their average', `${y.steady_k} of ${y.steady_n}`]]),
      spike: pill(f.spike, 'Big spike', [['Largest addition', isNum(y.spike) ? `${Math.round(y.spike)}% of its average` : '–'], ['At', y.spike_at || '–']], y.spike_big ? 'A big spike.' : null),
      net: pill(f.net, 'Net OI', [['At the close', fmtAdapt(y.oi_pct, '%')], y.type ? ['Type', `${y.type} (${TY_AC[y.type]})`] : null]),
      fresh: pill(f.fresh, `Fresh OI · ${LATE}`, [['Net OI change', `${fmtAdapt(y.late_doi)} pts`], ['Candles adding above average', `${y.late_k} of ${y.late_n}`], ['Cutting above average', String(y.late_red_k)]]),
      react: pill(f.react, `Price reaction · ${LATE}`, [['Price change', fmtPx(y.late_dprice)], lateLt ? ['With the OI', `a late ${lateLt.toLowerCase()}`] : null], 'Scored in the direction of the stock’s own side.'),
      rv: pill(f.rvol, 'RVOL', [['At the close', fmtRv(y.rvol)]], '100 = the usual volume for the time of day.'),
      loc: pill(f.loc, 'Location', [['Closed', y.loc == null ? '–' : LOC_T[y.loc]]], y.loc == null ? null : `${LOC_L[y.loc]}.`),
      dl: dlCell(pill(f.deliv, 'Delivery against its 40 days', dl && isNum(dl.rq) ? [['Delivered quantity', `${fmtQty(dl.qty)} · ${fmtX(dl.rq)}`], ['Delivery %', `${Math.round(dl.pct)}% · ${fmtX(dl.rp)}`]] : [['Status', delivState(dl)]], [dl && isNum(dl.score) ? delivWhy(dl) : null, 'Click for the last 3 sessions: volume, delivery, futures OI and VWAP.'].filter(Boolean).join(' ')), r),
      ls: r.t.pres ? scoreCell(r.t.score, r.t.side, `Today’s build-up leader score ${r.t.score} of 100, rank ${r.t.rank}${r.t.type ? ` · now ${r.t.type}` : ''}`) : h('span', { class: 'muted sm', text: 'not in scan' }),
      tpx: h('b', { class: 'cx-n' + tone(r.t.p), title: 'Today’s price against yesterday’s close', text: isNum(r.t.p) ? fmtPx(r.t.p) : '–' }),
      toc: ocv(r.t.oc),
      go: h('span', { class: 'cx-acts' },
        h('button', { type: 'button', class: 'cx-go', title: `Open ${r.sym}’s stock card on ${fmtDayShort(cy.prev_date)}`, 'aria-label': `Open ${r.sym}’s stock card on ${fmtDayShort(cy.prev_date)}`, onclick: (e) => { e.stopPropagation(); openPrev(r.sym); } }, icon(ICON.clock, 13)),
        h('span', { class: 'cx-ex', 'aria-hidden': 'true' }, icon(ICON.chevD, 14))),
    };
    const isOpen = open.has(r.sym);
    const row = h('div', { class: 'cx-row', role: 'row', tabindex: '0', 'aria-expanded': String(isOpen), style: { gridTemplateColumns: grid } }, ...C.map((x) => cell(x, content[x.k])));
    const wrap = h('div', { class: 'cxw' + (isOpen ? ' open' : '') }, row);
    row.addEventListener('click', () => toggle(wrap, r, row));
    row.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(wrap, r, row); } });
    if (isOpen) { wrap._panel = panel(r); wrap.append(wrap._panel); }
    return wrap;
  });
  const n = (fn) => rows.filter(fn).length;
  const right = h('div', { class: 'ctrls' },
    seg([{ v: 'all', t: 'All', n: rows.length }, { v: 'long', t: 'Long side', n: n((r) => r.y.side > 0) }, { v: 'short', t: 'Short side', n: n((r) => r.y.side < 0) },
      { v: 'same', t: 'Carrying on today', n: n((r) => r.t.side && r.y.side && r.t.side === r.y.side) }], side, (k) => { cs.side = k; cs.all = false; hooks.render(); }, 'Show'),
    h('button', { type: 'button', class: 'btn ghost sm', onclick: () => exportCsv(cy, list) }, icon(ICON.grid), 'Export CSV'));
  const sub = `${fmtDayShort(cy.prev_date)} close (${cy.close_time}) carried into ${fmtDayShort(d.date)} at ${d.scans[a].label}. Tap a row for the detail and charts behind each score.`;
  const key = h('div', { class: 'card-f' },
    h('span', { class: 'ld-key' },
      h('span', {}, h('span', { class: 'lsc lng mini' }, h('span', { class: 'ln' }, h('i', { style: { width: '100%' } }))), h('span', { class: 'lsc sht mini' }, h('span', { class: 'ln' }, h('i', { style: { width: '100%' } }))),
        'Leader score line: green on the long side, red on the short side'),
      h('span', {}, h('span', { class: 'ld-skyramp' }, ...[40, 60, 80, 100].map((p) => h('i', { style: { background: sky(p) } }))), 'Each factor out of 100; deeper blue scores higher')),
    h('span', { text: `Each factor is scored against every F&O stock, in the direction of the stock’s own side. Default order: persistent additions and fresh OI from ${cy.late_from} weigh most. Delivery: the delivered quantity and the delivery % each against the larger of their 40-day mean and median; both must beat it to score above 60, and a weak quantity holds the score under 45.${cy.delivery_demo ? ' The delivery figures here are made-up demo data.' : cy.delivery ? '' : ' Load delivery with: python app.py delivery FILE.csv.'}` }),
    list.length > 30 ? h('button', { type: 'button', class: 'btn ghost', onclick: () => { cs.all = !cs.all; hooks.render(); } }, cs.all ? 'Show top 30' : `Show all ${list.length}`) : null);
  const listEl = h('div', { class: 'ld cx-list', style: fz }, hd, ...body, body.length ? null : h('div', { class: 'empty-row', text: 'No stocks match.' }));
  const card = section('Yesterday into today', sub, right, h('div', { class: 'ld-scroll cx-scroll' }, listEl), key);
  card.classList.add('ld-card', 'cx-card');
  el.replaceChildren(head, card);
  const sc2 = card.querySelector('.cx-scroll');
  const edge = () => { sc2.classList.toggle('sl', sc2.scrollLeft > 2); sc2.classList.toggle('sr', sc2.scrollLeft + sc2.clientWidth < sc2.scrollWidth - 2); };
  sc2.addEventListener('scroll', () => { cs.x = sc2.scrollLeft; edge(); }, { passive: true });
  // the list scrolls sideways only when it is wider than the card; an open card's detail always spans what is in view
  const fit = () => {
    const wide = listEl.scrollWidth > sc2.clientWidth + 1;
    sc2.classList.toggle('scrolls', wide);
    listEl.style.setProperty('--cx-vw', `${sc2.clientWidth}px`);
    if (wide && cs.x) sc2.scrollLeft = cs.x;
    edge();
    for (const w of listEl.querySelectorAll('.cxw.open')) if (w._panel) draw(w._panel);
  };
  if (later) later.push(fit); else requestAnimationFrame(fit);
}

function exportCsv(cy, list) {
  const F = ['persist', 'spike', 'net', 'fresh', 'react', 'rvol', 'loc', 'deliv'];
  const out = [['symbol', 'sector', 'industry', 'side', 'type', 'close_pct', 'open_to_close_pct', 'net_oi_pct',
    ...F.map((f) => `score_${f}`), 'largest_spike_pct', 'spike_at', 'persistent_k', 'candles_read', 'late_adds_k', 'late_cuts_k', 'late_candles',
    'late_net_oi_change', 'late_price_change', 'rvol', 'location', 'delivery_qty', 'delivery_pct', 'traded_qty', 'delivery_qty_x_baseline', 'delivery_pct_x_baseline',
    'today_leader_score', 'today_rank', 'today_type', 'today_price_pct', 'today_open_to_close_pct']];
  const LOC = ['at or below PDL', 'below PDV', 'above PDV', 'above PDH'];
  for (const r of list) {
    const y = r.y, s0 = y.scores || {}, dl = y.delivery || {};
    out.push([r.sym, r.sector, r.industry, y.side > 0 ? 'long' : y.side < 0 ? 'short' : '', y.type ? TY_AC[y.type] : '', y.close_pct ?? '', y.oc_pct ?? '', y.oi_pct ?? '',
      ...F.map((f) => s0[f] ?? ''), y.spike ?? '', y.spike_at ?? '', y.steady_k, y.steady_n, y.late_k, y.late_red_k, y.late_n,
      y.late_doi ?? '', y.late_dprice ?? '', y.rvol ?? '', y.loc == null ? '' : LOC[y.loc], dl.qty ?? '', dl.pct ?? '', dl.traded ?? '', dl.rq ?? '', dl.rp ?? '',
      r.t.score ?? '', r.t.rank ?? '', r.t.type ? TY_AC[r.t.type] : '', isNum(r.t.p) ? r.t.p.toFixed(1) : '', isNum(r.t.oc) ? r.t.oc.toFixed(1) : '']);
  }
  downloadCSV(`carry_${cy.prev_date}_into_${cy.date}.csv`, out);
}
