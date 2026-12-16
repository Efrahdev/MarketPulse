// The stock card's charts (polish pass, 30 Nov 2026: no grid lines, no dotted guides, shorter, so the three charts fit
// one screen at 1536 x 800).
//   dayChart    Intraday, price and OI only: sharp candles (TradingView style) as % on the day, with yesterday's high,
//               low and VWAP as faint dotted lines and a last-price tag; the OIC (open interest control, sdash/oic.py:
//               the OI-weighted average VWAP of the big additions) as one thin dashed step line with its price tag,
//               and nothing else of the OIC; each candle's OI added and reduced as tall bars below. Net OI against RVOL
//               opens on demand in a pop-out card (charts.js oiRvolChart).
//   dailyPair   the last 20 NSE end-of-day sessions in two charts that share one date axis and one crosshair:
//               delivery (cash volume with the delivered part inside it, the delivery % inside that inner column) and
//               sharp daily candles with the OIC of each session as a dashed step line, and the futures OI change of
//               every expiry around a zero line (square-root scale).
//               The day under the pointer reads in one line at the top left of each chart.
// Every chart draws from the numbers handed to it. A blank stays a gap; nothing is filled in.
import { s, h, svgEl, v, mixc, isNum, clamp, hhmm, fmt, fmtPx, rawSigned, tip } from './util.js';

const MONO = 'Rubik, Inter, sans-serif';
const widthOf = (el, fb = 600) => Math.max(240, Math.floor(el.clientWidth || el.getBoundingClientRect().width || fb));
function text(parent, x, y, str, style = {}, attrs = {}) {
  const t = s('text', { x, y, ...attrs }, parent);
  t.textContent = str;
  const st = { fill: v('ink3'), font: `500 9.5px/1 ${MONO}`, ...style };
  t.setAttribute('style', Object.entries(st).map(([k, q]) => `${k.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase())}:${q}`).join(';'));
  return t;
}
const P = (pts) => pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join('');
function line(g, pts, color, width = 1.6, extra = '') {
  let run = [];
  const flush = () => { if (run.length > 1) s('path', { d: P(run), style: `fill:none;stroke:${color};stroke-width:${width};stroke-linejoin:round;stroke-linecap:round;${extra}` }, g); run = []; };
  for (const p of pts) { if (!p) flush(); else run.push(p); }
  flush();
}
function niceStep(span, count = 3) {
  const raw = span / Math.max(1, count), mag = 10 ** Math.floor(Math.log10(raw || 1));
  const opts = [1, 2, 2.5, 5, 10].map((m) => m * mag);
  return opts.reduce((b, q) => (Math.abs(q - raw) < Math.abs(b - raw) ? q : b), opts[0]);
}
function ticks(lo, hi, n = 3) { const st = niceStep(hi - lo, n), out = []; for (let t = Math.ceil(lo / st) * st; t <= hi + 1e-9; t += st) out.push(Number(t.toFixed(8))); return out; }
/** Shares in Indian units: 2.08 Cr, 66.6 L, 76.0 K. */
export function fmtQty(x, signed = false) {
  if (!isNum(x)) return '–';
  const a = Math.abs(x), sg = x < 0 ? '−' : signed && x > 0 ? '+' : '';
  const body = a >= 1e7 ? `${(a / 1e7).toFixed(2)} Cr` : a >= 1e5 ? `${(a / 1e5).toFixed(a >= 1e6 ? 1 : 2)} L` : a >= 1e3 ? `${(a / 1e3).toFixed(1)} K` : `${Math.round(a)}`;
  return sg + body;
}
/** Axis labels for shares: one unit for the whole axis (Cr, L or K, from its largest value) and enough decimals for
 * the step, so a narrow range does not print the same label twice. */
function qtyAxis(lo, hi, n = 3) {
  const st = niceStep(hi - lo, n), big = Math.max(Math.abs(lo), Math.abs(hi));
  const [u, tag] = big >= 1e7 ? [1e7, 'Cr'] : big >= 1e5 ? [1e5, 'L'] : big >= 1e3 ? [1e3, 'K'] : [1, ''];
  let dp = 0; const q = st / u;
  while (dp < 3 && Math.abs(q * 10 ** dp - Math.round(q * 10 ** dp)) > 1e-6) dp++;
  return (x) => (Math.abs(x) < 1e-9 ? '0' : `${x < 0 ? '−' : ''}${(Math.abs(x) / u).toFixed(dp)}${tag}`);
}
const pxFmt = (x) => (isNum(x) ? x.toFixed(Math.abs(x) >= 1000 ? 1 : 2) : '–');
const times = (x, b) => (isNum(x) && isNum(b) && b > 0 ? `${(x / b).toFixed(2)}×` : '–');
const D_MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const dShort = (d) => `${+d.slice(8, 10)} ${D_MON[+d.slice(5, 7) - 1]}`;
const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const dLong = (d) => `${DOW[new Date(d + 'T00:00:00Z').getUTCDay()]} ${dShort(d)}`;
export const oiShade = (hue, x, big = 200) => (!isNum(x) || x <= 0 ? 'transparent' : x >= big ? v(hue) : mixc(hue, 18 + 82 * Math.pow(clamp(x / big, 0, 1), 0.9)));
const range = (vals, padPct = 0.08, minSpan = 0) => {
  const xs = vals.filter(isNum);
  if (!xs.length) return [0, 1];
  const lo = Math.min(...xs), hi = Math.max(...xs), sp = Math.max(hi - lo, minSpan, 1e-9), pad = sp * padPct;
  return [lo - pad, hi + pad];
};
let CLIP_N = 0;
/** One candle, drawn sharp as on TradingView: a solid body from open to close and a 1 px wick from high to low, deep
 * green when it closes at or above its open and deep red below, square corners, snapped to whole pixels (the body width
 * is made odd so the wick sits in its middle). Without an open it is a high-low-close bar. */
function candle(g, x, w, Y, c) {
  const { o, h: hi, l: lo, c: cl } = c, up = isNum(o) ? cl >= o : true, col = v(up ? 'cup' : 'cdn');
  const xc = Math.round(x), bw = Math.max(1, Math.round(w) | 1), x0 = xc - (bw - 1) / 2, crisp = { 'shape-rendering': 'crispEdges' };
  const yH = Math.round(Y(hi)), yL = Math.round(Y(lo));
  s('rect', { x: xc, y: yH, width: 1, height: Math.max(1, yL - yH), style: `fill:${col}`, ...crisp }, g);
  if (!isNum(o)) { s('rect', { x: xc, y: Math.round(Y(cl)), width: Math.max(2, (bw + 1) / 2), height: 2, style: `fill:${col}`, ...crisp }, g); return; }
  const yT = Math.round(Y(Math.max(o, cl))), yB = Math.round(Y(Math.min(o, cl)));
  s('rect', { x: x0, y: yT, width: bw, height: Math.max(1, yB - yT), style: `fill:${col}`, ...crisp }, g);
}
/** A small tag on an axis (1 Dec 2026, Arhaan: values only, in very small figures): a filled box just wide enough for
 * its text (w fixes the width) with the text in the middle: the last price, the OIC, the crosshair's price and time. */
function tag(g, x, y, w, str, fill, ink) {
  const t = s('g', {}, g), tw = w ?? Math.ceil(String(str).length * 5.1 + 8);
  s('rect', { x, y: y - 6.5, width: tw, height: 13, rx: 2, style: `fill:${fill}` }, t);
  text(t, x + tw / 2, y + 3, str, { textAnchor: 'middle', font: `600 8.5px/1 ${MONO}`, fill: ink });
  return t;
}
/** Rupees as the tags write them: 1,389.5 from ₹1,000 (one decimal), 165.50 below. */
const pxT = (x) => (isNum(x) ? x.toLocaleString('en-IN', { minimumFractionDigits: Math.abs(x) >= 1000 ? 1 : 2, maximumFractionDigits: Math.abs(x) >= 1000 ? 1 : 2 }) : '–');
/** The OIC on every chart (1 Dec 2026, Arhaan): its own blue, a thin dashed line with square corners, and the only OIC
 * mark: no zone lines, no labels, only its price tag. */
export const OIC_LINE = () => `fill:none;stroke:${v('sky')};stroke-width:1.2;stroke-dasharray:4 2.5;stroke-linejoin:miter;stroke-linecap:butt`;

// ================================================================ today, candle by candle
/** Roll 5-minute candles into 15-minute ones (three to one, from 09:15): open of the first, highest high, lowest low,
 * close of the last; OI added and reduced take the largest of the three (each is against its own average, so they
 * cannot be added up); price %, RVOL and net OI take the last (Screener 2's RVOL runs from 09:15, so the last is the group's). A group with no candle stays empty. */
export function rollUp(o, k = 3) {
  const K = Math.ceil(o.K / k), out = { ...o, K, tf: o.tf * k, cand: [], price: [], add: [], red: [], addR: [], redR: [], vol: [], rvolAll: [], net: [] };
  const lastOf = (arr, a, b) => { for (let i = b; i >= a; i--) if (arr[i] != null) return arr[i]; return null; };
  // the largest reading of the three and where it came from (so a rebuilt one stays marked as rebuilt)
  const maxAt = (arr, a, b) => { let j = -1; for (let i = a; i <= b; i++) if (isNum(arr[i]) && (j < 0 || arr[i] > arr[j])) j = i; return j; };
  // volume adds up: the group's volume is the sum of its candles (empty when none of the three was uploaded)
  const sumOf = (arr, a, b) => { let t = null; for (let i = a; i <= b; i++) if (isNum(arr[i])) t = (t ?? 0) + arr[i]; return t; };
  for (let g = 0; g < K; g++) {
    const a = g * k, b = Math.min(o.K - 1, a + k - 1), cs = o.cand.slice(a, b + 1).filter(Boolean);
    out.cand.push(cs.length ? { o: cs[0].o, h: Math.max(...cs.map((c) => c.h).filter(isNum)), l: Math.min(...cs.map((c) => c.l).filter(isNum)), c: cs[cs.length - 1].c, est: cs[0].est } : null);
    out.price.push(lastOf(o.price, a, b)); out.rvolAll.push(lastOf(o.rvolAll, a, b)); out.net.push(lastOf(o.net || [], a, b));
    out.vol.push(sumOf(o.vol || [], a, b));
    for (const [key, rk] of [['add', 'addR'], ['red', 'redR']]) {
      const j = maxAt(o[key], a, b);
      out[key].push(j < 0 ? null : o[key][j]); out[rk].push(j >= 0 && !!(o[rk] || [])[j]);
    }
  }
  return out;
}

/** The intraday hover card's body. o.extra() (from the stock card) returns what is not in the scans:
 *   scan  {score, sector, secScore, rank, of} the stock's score on the Scan tab (sdash/breadth.py) and its place in
 *         its sector, or null while that loads
 *   pwm   {pwm, side} the last 3 sessions' momentum (sdash/momentum.py), or null
 *   dlv   {date, dp, dp20, dp50} the latest end-of-day delivery % on or before the day, with its 20 and 50-session
 *         averages (NSE end of day: it exists only after the session's close), or null
 * A blank stays a dash; nothing is filled in. */
function hoverCard(o, i, title, rv, pctAvg) {
  const x = (typeof o.extra === 'function' ? o.extra() : null) || {};
  const sc = x.scan, pw = x.pwm, dl = x.dlv;
  // the two scores as two tiny number-only tags, the size of the delivery % figure in the delivery columns, coloured
  // by the score (1 Dec 2026, Arhaan): 60 and up green, 40 to 59 amber, under 40 red, grey when not scored.
  // Order: Scan score first, PWM second (their names show on a hover title only).
  const band = (x) => (!isNum(x) ? 'na' : x >= 60 ? 'hi' : x >= 40 ? 'mid' : 'lo');
  const chip = (lab, x) => h('span', { class: 'hvc-b ' + band(x), title: lab, text: isNum(x) ? String(Math.round(x)) : '–' });
  const badges = h('span', { class: 'hvc-bs' }, chip('Scan', sc ? sc.score : null), chip('PWM', pw ? pw.pwm : null));
  const row = (lab, val, cls = '') => h('div', { class: 'hvc-r ' + cls }, h('span', { text: lab }), h('b', { text: val }));
  const sg = (y) => (isNum(y) ? rawSigned(y, 2, '%') : '–');
  const net = o.net?.[i];
  const vs = (a, b) => (isNum(a) && isNum(b) && b > 0 ? `${(a / b).toFixed(2)}× (${b.toFixed(1)}%)` : 'n/a');
  const rows = [
    row(o.rvDays ? `RVOL (vs ~${o.rvDays} days)` : 'RVOL, day so far', isNum(rv[i]) ? `${(rv[i] / 100).toFixed(2)}× · ${Math.round(rv[i])}` : 'n/a'),
    row('OI added', pctAvg(o.add[i], o.addR?.[i]), isNum(o.add[i]) && o.add[i] > 0 ? 'add' : ''),
    row('OI reduced', pctAvg(o.red[i], o.redR?.[i]), isNum(o.red[i]) && o.red[i] > 0 ? 'red' : ''),
    row('Net OI so far', sg(net), isNum(net) ? (net >= 0 ? 'add' : 'red') : ''),
    h('div', { class: 'hvc-sep' }),
    row(dl ? `Delivery % (${dl.label})` : 'Delivery %', dl && isNum(dl.dp) ? `${dl.dp.toFixed(1)}%` : dl ? 'n/a' : 'loading…', 'dl'),
    row('vs 20-day avg', dl ? vs(dl.dp, dl.dp20) : '–', 'sub' + (dl && isNum(dl.dp) && isNum(dl.dp20) ? (dl.dp >= dl.dp20 ? ' hi' : ' lo') : '')),
    row('vs 50-day avg', dl ? vs(dl.dp, dl.dp50) : '–', 'sub' + (dl && isNum(dl.dp) && isNum(dl.dp50) ? (dl.dp >= dl.dp50 ? ' hi' : ' lo') : ''))];
  const note = o.addR?.[i] || o.redR?.[i] ? h('div', { class: 'hvc-n', text: 'OI rebuilt: a futures month had no OI print in this candle.' }) : null;
  return h('div', { class: 'hvc' }, h('div', { class: 'hvc-t' }, h('b', { text: title }), badges), h('div', { class: 'hvc-rs' }, ...rows), note);
}

/** o: { K, open, close, tf, mode: 'candle' | 'line', price[K] (%), cand[K] {o,h,l,c,est} (%) | null, add[K], red[K],
 *       thr, big, levels [{tag,pct}] (PDH, PDL, PDV), rvolAll[K] (Screener 2's RVOL: cash volume from 09:15 to the
 *       candle against the usual volume to the same time), vol[K], net[K] (net futures OI % against the previous
 *       session, after each candle), base (yesterday's close, for the last price's tag), oic (optional, as it stood at
 *       the picked candle: steps [{i slot (-1 = the day's start), pct, p price}], now {p, pct}) }
 * The OIC is an estimated cash VWAP weighted by qualifying increases in futures OI over the 3 sessions before the day
 * and the day so far (each big addition at its own candle VWAP, weighted by the OI it added), the same line
 * as on Momentum: one thin dashed step line in its own blue with its value in a small tag, and nothing else of the OIC
 * on the chart (1 Dec 2026, Arhaan: no zone lines, no labels, no notes in the tooltip). Kept in range when it lies
 * within 0.6 of the day's span, else its tag waits at the edge with an arrow.
 * The intraday chart is price and OI only. The taller price pane uses a restrained time/price grid; the lower pane
 * shows OI additions and reductions on the existing square-root scale. RVOL remains in the Net OI tile and tooltip;
 * the OIC overlay remains a step line. No legend or commentary is rendered around the plot. */
export function dayChart(el, o) {
  const W = Math.max(260, widthOf(el, 560)), ml = o.compact ? 41 : 46, mr = o.compact ? 44 : 52;
  const PT = o.compact ? 4 : 8, PH = o.compact ? clamp(Math.round(W * .192), 68, 175) : 188;
  const G = o.compact ? 5 : 10, OB = o.compact ? clamp(Math.round(W * .031), 10, 24) : 44, AX = o.compact ? 13 : 18;
  const PB = PT + PH;                                // the foot of the price pane
  const BT = PB + G, mid = BT + OB + 2, BB = mid + OB + 2, H = BB + AX;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Intraday: candles with yesterday’s high, low and VWAP, the OIC step line, and each candle’s OI added and reduced below' });
  const N = Math.max(1, Math.round((o.close - o.open) / o.tf)), slot = (W - ml - mr) / N, X = (i) => ml + slot * (i + 0.5);
  const XM = (m) => ml + ((m - o.open) / (o.close - o.open)) * (W - ml - mr);
  for (let m = Math.ceil((o.open + 1) / 60) * 60; m < o.close; m += 60) {
    const x = Math.round(XM(m)) + 0.5;
    s('line', { x1: x, y1: PT, x2: x, y2: BB, style: `stroke:${mixc('ink3', 13)};stroke-width:1;opacity:.55` }, svg);
    text(svg, XM(m), H - 3, hhmm(m), { textAnchor: 'middle', font: `500 9px/1 ${MONO}` });
  }
  // ---- one column scale for OI added and OI reduced
  const C = clamp(Math.max(200, ...[...o.add, ...o.red].filter(isNum)), 200, 1000);
  const colH = (x, hb) => (isNum(x) && x > 0 ? hb * Math.sqrt(Math.min(x, C) / C) : 0);
  const rv = o.rvolAll || [];
  const bw = Math.max(3, Math.round(clamp(slot * 0.5, 3, 11)));
  const cw = clamp(slot * 0.6, 3, 15);
  const crisp = { 'shape-rendering': 'crispEdges' };
  // ---- price pane
  const candles = o.mode === 'candle';
  const pv = candles ? o.cand.flatMap((c) => (c ? [c.h, c.l, c.o] : [])).filter(isNum) : o.price.filter(isNum);
  let lo = Math.min(0, ...pv), hi = Math.max(0, ...pv);
  const span0 = Math.max(hi - lo, 1), near = (q) => isNum(q) && q > lo - span0 * 0.6 && q < hi + span0 * 0.6;
  const lv = (o.levels || []).filter((q) => near(q.pct));
  // the last price (% on the day): its tag on the right scale reads in rupees
  let lastI = -1;
  for (let i = o.K - 1; i >= 0; i--) if (candles ? o.cand[i] && isNum(o.cand[i].c) : isNum(o.price[i])) { lastI = i; break; }
  const lastQ = lastI >= 0 ? (candles ? o.cand[lastI].c : o.price[lastI]) : null;
  // the OIC's levels join the range like yesterday's levels: only those within 0.6 of the day's span
  const oc = o.oic && o.oic.now && isNum(o.oic.now.pct) ? o.oic : null;
  const ocq = oc ? oc.steps.map((x) => x.pct).filter(near) : [];
  for (const q of lv) { lo = Math.min(lo, q.pct); hi = Math.max(hi, q.pct); }
  for (const q of ocq) { lo = Math.min(lo, q); hi = Math.max(hi, q); }
  const sp = Math.max(hi - lo, 1), pad = sp * 0.07; lo -= pad; hi += pad;
  const Yp = (q) => PT + (1 - (q - lo) / (hi - lo)) * PH, Yinv = (y) => lo + (1 - (y - PT) / PH) * (hi - lo);
  const step = niceStep(hi - lo, 4), dp = Math.abs(step) < 1 ? 1 : 0;
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
    const tt = Number(t.toFixed(6));
    const y = Math.round(Yp(tt)) + 0.5;
    s('line', { x1: ml, y1: y, x2: W - mr, y2: y, style: `stroke:${mixc('ink3', 13)};stroke-width:1;opacity:.55` }, svg);
    text(svg, ml - 7, Yp(tt) + 3, tt === 0 ? '0' : rawSigned(tt, dp, '%'), { textAnchor: 'end' });
  }
  const used = [];
  let last = null;
  if (lastI >= 0) {
    const c = o.cand[lastI], up = candles && c && isNum(c.o) ? c.c >= c.o : lastQ >= 0;
    last = { y: Yp(lastQ), q: lastQ, col: v(up ? 'cup' : 'cdn') };
  }
  // the OIC: its tag on the right scale (an arrow at the edge when it is off the scale), pushed apart from the last
  // price's tag when the two nearly meet
  let ocTag = null, lg = null;
  if (oc) {
    const cid = `dc-oic-${++CLIP_N}`, cp = s('clipPath', { id: cid }, s('defs', {}, svg));
    s('rect', { x: ml, y: PT, width: W - ml - mr, height: PH }, cp);
    const yN = Yp(oc.now.pct), off = yN < PT ? -1 : yN > PT + PH ? 1 : 0;
    ocTag = { y: clamp(yN, PT + 7, PT + PH - 7), str: `${off < 0 ? '▲ ' : off > 0 ? '▼ ' : ''}${pxT(oc.now.p)}` };
    if (last && Math.abs(ocTag.y - last.y) < 14) {
      const mid = (ocTag.y + last.y) / 2, dn = ocTag.y >= last.y ? 1 : -1;
      ocTag.y = mid + dn * 7; last.ty = mid - dn * 7;
    }
    lg = s('g', { 'clip-path': `url(#${cid})` });
    used.push({ y: ocTag.y, gap: 13 });
  }
  if (last) used.push({ y: last.ty ?? last.y, gap: 13 });
  // yesterday's high, low and VWAP: very faint dotted reference lines (30 Nov 2026), quiet labels on the right that
  // never overlap the tag or each other
  for (const q of [...lv].sort((x, y) => y.pct - x.pct)) {
    const y = Math.round(Yp(q.pct)) + 0.5, c = q.tag === 'PDV' ? v('ink3') : q.tag === 'PDH' ? v('up') : v('down');
    s('line', { x1: ml, y1: y, x2: W - mr + 3, y2: y, style: `stroke:${c};stroke-width:1;stroke-dasharray:1 3;opacity:.4` }, svg);
    let ty = y + 3.2;
    for (let k = 0; k < 12 && used.some((u) => Math.abs(u.y - (ty - 3.2)) < (u.gap || 9.5)); k++) ty += 9.5;
    used.push({ y: ty - 3.2 });
    text(svg, W - mr + 6, ty, q.tag, { font: `600 8px/1 ${MONO}`, fill: c, opacity: 0.6 });
  }
  if (candles) {
    o.cand.forEach((c, i) => { if (c && isNum(c.h) && isNum(c.l) && isNum(c.c)) candle(svg, X(i), cw, Yp, c); });
  } else {
    line(svg, o.price.map((q, i) => (isNum(q) ? [X(i), Yp(q)] : null)), v('ink'), 1.5);
  }
  // the OIC over the candles: one sharp dashed step line from the day's start, stepping at each candle where it moved
  // (a big addition counted), on to the scale
  if (oc) {
    svg.append(lg);
    let d = '';
    oc.steps.forEach((st, q) => {
      const x = Math.round(st.i < 0 ? ml : X(st.i)), y = Math.round(Yp(st.pct)) + 0.5;
      d += q ? `H${x}V${y}` : `M${x},${y}`;
    });
    s('path', { d: d + `H${W - mr}`, style: o.compact ? OIC_LINE() + ';stroke-dasharray:none' : OIC_LINE() }, lg);
    tag(svg, W - mr + 2, ocTag.y, null, ocTag.str, v('sky'), v('onstrong'));
  }
  if (last) tag(svg, W - mr + 2, last.ty ?? last.y, null, isNum(o.base) && o.base > 0 ? pxT(o.base * (1 + last.q / 100)) : rawSigned(last.q, 2, '%'), last.col, '#FFFFFF');
  const vol = o.vol || [];
  // ---- OI pane: each candle's OI added (up) and reduced (down) on their square-root scale (the Bars/Line switch was
  // removed on 30 Nov 2026; the running net OI is read in the tooltip)
  {
    s('line', { x1: ml, y1: mid + 0.5, x2: W - mr, y2: mid + 0.5, style: `stroke:${v('line2')};stroke-width:1`, ...crisp }, svg);
    if (!o.compact) text(svg, ml - 7, BT + 10, 'added', { textAnchor: 'end', font: `600 9px/1 ${MONO}`, fill: v('oiadd') });
    if (!o.compact) text(svg, ml - 7, BB - 3, 'reduced', { textAnchor: 'end', font: `600 9px/1 ${MONO}`, fill: v('oired') });
    for (let i = 0; i < o.K; i++) for (const up of [true, false]) {
      const x = up ? o.add[i] : o.red[i], x0 = Math.round(X(i) - bw / 2);
      if (x == null) {
        // not uploaded: a faint outline the height of a usual candle, so the gap is seen and never read as zero
        const hg = Math.round(colH(100, OB));
        s('rect', { x: x0 + 0.5, y: up ? mid - hg + 0.5 : mid + 1.5, width: bw - 1, height: hg - 1, style: `fill:none;stroke:${mixc('ink3', 45)};stroke-width:1` }, svg);
        continue;
      }
      const hg = Math.round(colH(x, OB));
      if (hg <= 0) continue;
      // a rebuilt reading (Screener 2 left it blank) is drawn at half strength so it never passes for Screener 2's own
      const rb = !!(up ? o.addR : o.redR)?.[i];
      s('rect', { x: x0, y: up ? mid - hg : mid + 1, width: bw, height: hg, ...crisp, style: `fill:${oiShade(up ? 'oiadd' : 'oired', x, o.big)}${rb ? ';opacity:.5' : ''}` }, svg);
    }
    // the largest addition and reduction above the threshold, called out
    const callout = (arr, up) => {
      let k = -1; arr.forEach((x, i) => { if (isNum(x) && x > o.thr && (k < 0 || x > arr[k])) k = i; });
      if (k < 0) return;
      const lab = `${Math.round(arr[k])}%`, w = lab.length * 6 + 8, x = clamp(X(k) + bw / 2 + 3, ml, W - mr - w), hg = colH(arr[k], OB);
      const y = up ? clamp(mid - hg - 1, BT + 1, mid - 15) : clamp(mid + hg - 13, mid + 2, BB - 15);
      s('rect', { x, y, width: w, height: 14, rx: 2, style: `fill:${v(up ? 'oiadd' : 'oired')}` }, svg);
      text(svg, x + w / 2, y + 10.5, lab, { textAnchor: 'middle', font: `700 9.5px/1 ${MONO}`, fill: v('onstrong') });
    };
    callout(o.add, true); callout(o.red, false);
  }
  // ---- crosshair (only while the pointer is over the chart): snaps to each candle; over the price pane a level line
  // with its % on the left scale; the candle's start time on the time axis
  const cross = s('g', { style: 'pointer-events:none;opacity:0' }, svg);
  const vx = s('line', { y1: PT, y2: BB, style: `stroke:${v('ink2')};stroke-width:1;stroke-dasharray:3 3;opacity:.7` }, cross);
  const hy = s('line', { x1: ml, x2: W - mr, style: `stroke:${v('ink2')};stroke-width:1;stroke-dasharray:3 3;opacity:.7` }, cross);
  let yTag = null, xTag = null;
  const name = (i) => `${hhmm(o.open + i * o.tf)}–${hhmm(Math.min(o.close, o.open + (i + 1) * o.tf))}`;
  const pctAvg = (x, rb) => (x == null ? 'not read' : `${Math.round(x)}% of average${rb ? ' (rebuilt)' : ''}`);
  const hit = s('rect', { x: ml, y: 0, width: W - ml - mr, height: H, style: 'fill:transparent' }, svg);
  hit.addEventListener('pointermove', (ev) => {
    const r = svg.getBoundingClientRect(), sx = (ev.clientX - r.left) * (W / r.width), sy = (ev.clientY - r.top) * (H / r.height);
    const i = clamp(Math.floor((sx - ml) / slot), 0, N - 1), xi = Math.round(X(i)) + 0.5;
    vx.setAttribute('x1', xi); vx.setAttribute('x2', xi); cross.style.opacity = '1';
    const inPx = sy >= PT && sy <= PT + PH;
    hy.style.display = inPx ? '' : 'none';
    if (yTag) yTag.remove();
    yTag = null;
    if (inPx) { const yy = Math.round(sy) + 0.5; hy.setAttribute('y1', yy); hy.setAttribute('y2', yy); yTag = tag(cross, 1, yy, ml - 4, rawSigned(Yinv(sy), 2, '%'), v('line2'), v('ink')); }
    if (xTag) xTag.remove();
    xTag = tag(cross, clamp(xi - 18, ml, W - mr - 36), H - 8, 36, hhmm(o.open + i * o.tf), v('line2'), v('ink'));
    if (i >= o.K) { tip.hide(); return; }
    // the hover card (1 Dec 2026, Arhaan): docked in the top corner away from the pointer, white with a thin tinted
    // border; the two scores first as dark badges, then RVOL, OI added and reduced, net OI so far and delivery %.
    // No open, high, low, close or volume.
    const k = r.width / W, box = { left: r.left + ml * k, right: r.right - mr * k, top: r.top, outer: r.left };
    tip.dock(ev, box, hoverCard(o, i, name(i), rv, pctAvg));
  });
  hit.addEventListener('pointerleave', () => { cross.style.opacity = '0'; tip.hide(); });
  el.replaceChildren(svg);
  return { oiTop: BT, height: H, ml, mr };          // where the OI pane starts, so a pop-out card can sit over it
}

// ================================================================ the last 20 sessions: two charts, one crosshair
const ML = 50, MR = 46;
function dayFrame(W, n) { const slot = (W - ML - MR) / n; return { slot, X: (i) => ML + slot * (i + 0.5) }; }
function dateAxis(svg, f, days, y) {
  const every = days.length > 14 ? 3 : days.length > 8 ? 2 : 1, last = days.length - 1;
  days.forEach((d, i) => {
    if ((last - i) % every) return;
    text(svg, f.X(i), y, dShort(d.date), { textAnchor: 'middle', font: `500 9px/1 ${MONO}`, fill: i === last ? v('ink2') : v('ink3') });
  });
}
/** The left scale: labels only (no grid lines, 30 Nov 2026); a label under the top strip is left out. */
function yLabels(svg, Y, lo, hi, fmtY, n = 3, top = 2) {
  for (const t of ticks(lo, hi, n)) {
    if (Y(t) < top) continue;
    text(svg, ML - 7, Y(t) + 3, fmtY(t), { textAnchor: 'end' });
  }
}
const mean = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);

/** els/heads: { dlv, px }. data: /api/daily. o: { pxMode: 'candle' | 'line', dlvAvg, pxAvg: show the 20-session average lines,
 *   oic: /api/oic_daily (optional), pxSessions: 20 (default, every stored session) or 7 (the price and futures OI chart
 *   draws only the newest 7; delivery and the ΔOI averages still use every session) } */
export function dailyPair(els, heads, data, o = {}) {
  const days = data.days || [], n = days.length;
  if (!n) { for (const k of ['dlv', 'px']) els[k].replaceChildren(h('p', { class: 'muted small', text: 'No NSE end-of-day sessions are stored for this stock yet.' })); return; }
  const W = widthOf(els.px, 620), f = dayFrame(W, n), charts = [];
  const allDays = days;
  // ---- delivery: cash volume (deep slate outer column) with the delivered part inside it (muted steel blue). The
  // delivery % of every day sits inside its inner column, in a regular (not bold) face, all on one line at the foot
  // (30 Nov 2026, Arhaan). The columns are sized from the start so the widest figure fits every inner column, with the
  // same width for every day, and every column stands on a strip just tall enough for its figure, so even a quiet day
  // holds it. The 20-session average delivered is a very faint dotted line.
  {
    const H = o.compact ? clamp(Math.round(W * .124), 55, 125) : 184, PT = o.compact ? 10 : 16, AX = 15, PH = H - PT - AX, svg = svgEl(W, H, { role: 'img', 'aria-label': 'Cash volume with the delivered part inside it, last 20 sessions, with the delivery % inside each day’s delivered column' });
    // the font and widths: the widest figure (in characters) must fit the inner column with 2 px either side
    const chars = Math.max(1, ...days.map((d) => (isNum(d.dp) ? String(Math.round(d.dp)).length + 1 : 0)));
    const room = f.slot - 4, fs = chars * 5.6 + 4 <= room * 0.8 ? 8.5 : 7.5, cw0 = fs * 0.6;
    const iw = Math.round(Math.min(room - 2, Math.max(chars * cw0 + 5, f.slot * 0.62))) | 1;
    const ow = Math.round(Math.min(room, Math.max(iw + 4, f.slot * 0.86))) | 1, FS = Math.ceil(fs + 5);
    // every column stands on a strip FS px tall that holds its figure; the quantities are measured from the top of that
    // strip, so a quiet day keeps its true size against the others and still holds its figure
    const top = Math.max(1, ...days.flatMap((d) => [d.vol, d.dq, o.dlvAvg ? d.dq_ma : null]).filter(isNum)) * 1.06;
    const base = PT + PH, Y = (q) => PT + (1 - q / top) * (PH - FS);
    yLabels(svg, Y, 0, top, qtyAxis(0, top, 2), 2, PT + 4);
    const crisp = { 'shape-rendering': 'crispEdges' };
    days.forEach((d, i) => {
      const xc = Math.round(f.X(i)), hasD = isNum(d.dq) && d.dq > 0, hasP = hasD && isNum(d.dp);
      if (isNum(d.vol) && d.vol > 0) { const y = Math.round(Y(d.vol)); s('rect', { x: xc - (ow - 1) / 2, y, width: ow, height: base - y, style: `fill:${v('volc')}`, ...crisp }, svg); }
      if (!hasD) return;
      const y = Math.round(Y(d.dq));
      s('rect', { x: xc - (iw - 1) / 2, y, width: iw, height: base - y, style: `fill:${v('dlvc')}`, ...crisp }, svg);
      if (!hasP) return;
      const t = text(svg, xc + 0.5, base - 3.5, String(Math.round(d.dp)) + '%', { textAnchor: 'middle', font: `400 ${fs}px/1 ${MONO}`, fill: '#FFFFFF' });
      t.setAttribute('aria-hidden', 'true');
    });
    s('line', { x1: ML, y1: base + 0.5, x2: W - MR, y2: base + 0.5, style: `stroke:${v('line2')};stroke-width:1` }, svg);
    if (o.dlvAvg) line(svg, days.map((d, i) => (isNum(d.dq_ma) ? [f.X(i), Y(d.dq_ma)] : null)), v('ink2'), 1.1, 'stroke-dasharray:1.5 3.5;opacity:.5');
    dateAxis(svg, f, days, H - 3);
    charts.push({ svg, H, PT, AX, f, days, offset: 0, el: els.dlv, head: heads.dlv, read: (d) => [
      ['Vol', fmtQty(d.vol), null], ['Delivered', fmtQty(d.dq), null], ['Dlv', isNum(d.dp) ? `${Math.round(d.dp)}%` : '–', null],
      ['vs avg', times(d.dq, d.dq_ma), null]] });
  }
  // ---- price and futures OI: daily candles (or the close as a line) on top, the last close tagged on the right; the
  // day's futures OI change of every expiry as columns around a zero line below (added above, cut below), on a square-
  // root scale (a change 4× bigger stands 2× taller, so a small day stays visible beside a big one), with the average
  // addition (addition days only) and the average cut (cut days only) over these sessions as two faint dotted lines. An
  // expiry day is shaded and left out of both averages: the expiring month's OI leaves that day, so its cut is mechanical.
  {
    // the range switch (20D / 7D): 7D draws the newest 7 sessions across the full width; the crosshair still follows
    // the delivery chart whenever that day is on screen
    const offset = o.pxSessions === 7 ? Math.max(0, n - 7) : 0;
    const days = offset ? allDays.slice(offset) : allDays, last = days.length - 1, f = offset ? dayFrame(W, days.length) : dayFrame(W, n);
    const H = o.compact ? clamp(Math.round(W * .140), 65, 150) : 178, PT = o.compact ? 9 : 16, G = o.compact ? 4 : 8, AX = 14;
    const LH = o.compact ? Math.round((H - PT - G - AX) * .59) : 86, BH = o.compact ? H - PT - LH - G - AX : 54, BT = PT + LH + G;
    const svg = svgEl(W, H, { role: 'img', 'aria-label': `Daily price with the OIC step line, and each day’s futures OI change, last ${days.length} sessions` });
    days.forEach((d, i) => { if (d.expiry) s('rect', { x: f.X(i) - f.slot / 2, y: PT, width: f.slot, height: BT + BH - PT, style: `fill:${mixc('amber', 7)}` }, svg); });
    const ohl = !!data.has_ohl && o.pxMode !== 'line';
    // the OIC (1 Dec 2026, Arhaan): at each session, the OIC of the 3 sessions ending with it (/api/oic_daily), so the
    // level the next session opens with. Only the line and its price tag: no zones, no labels, nothing in the readout
    const oi = o.oic && o.oic.found ? o.oic : null, ocBy = {};
    if (oi) for (const x of oi.days || []) if (isNum(x.oic)) ocBy[x.date] = x.oic;
    const pv = days.flatMap((d) => [d.close, o.pxAvg ? d.close_ma : null, ocBy[d.date], ...(ohl ? [d.high, d.low] : [])]).filter(isNum);
    const [plo, phi] = range(pv, 0.06, 0.5), Yp = (q) => PT + (1 - (q - plo) / (phi - plo)) * LH, Yinv = (y) => plo + (1 - (y - PT) / LH) * (phi - plo);
    yLabels(svg, Yp, plo, phi, (t) => (Math.abs(t) >= 1000 ? t.toFixed(0) : String(Number(t.toFixed(2)))), 3, PT + 4);
    if (o.pxAvg) line(svg, days.map((d, i) => (isNum(d.close_ma) ? [f.X(i), Yp(d.close_ma)] : null)), v('amber'), 1.2, 'stroke-dasharray:4 3;opacity:.75');
    if (ohl) {
      const cw = clamp(f.slot * 0.56, 3, 15);
      days.forEach((d, i) => {
        if ([d.open, d.high, d.low, d.close].every(isNum)) candle(svg, f.X(i), cw, Yp, { o: d.open, h: d.high, l: d.low, c: d.close });
        else if (isNum(d.close)) s('circle', { cx: f.X(i), cy: Yp(d.close), r: 2.2, style: `fill:${v('ink2')}` }, svg);
      });
    } else {
      const pts = days.map((d, i) => (isNum(d.close) ? [f.X(i), Yp(d.close)] : null));
      // the card's close line: --sc-d20-price-line in the dark card (stockcard.css), the up colour otherwise
      line(svg, pts, o.compact ? 'var(--sc-d20-price-line, var(--up))' : v('ink'), 1.6);
      if (!o.compact) pts.forEach((p) => { if (p) s('circle', { cx: p[0], cy: p[1], r: 2, style: `fill:${v('surface')};stroke:${v('ink')};stroke-width:1.3` }, svg); });
    }
    // the OIC: one sharp dashed step line across the sessions (a gap where those 3 sessions held no big addition), on
    // to the scale
    let dO = '', prevI = -2;
    days.forEach((d, i) => {
      const val = ocBy[d.date];
      if (!isNum(val)) return;
      const x0 = Math.round(f.X(i) - f.slot / 2), x1 = Math.round(f.X(i) + f.slot / 2), y = Math.round(Yp(val)) + 0.5;
      dO += prevI === i - 1 ? `H${x0}V${y}H${x1}` : `M${x0},${y}H${x1}`;
      prevI = i;
    });
    if (dO) s('path', { d: prevI === last ? dO + `H${W - MR}` : dO, style: OIC_LINE() }, svg);
    // the last close and the OIC after it: small tags on the right scale, pushed apart when they nearly meet
    const ld = days[last], oN = ocBy[ld.date];
    let yc = isNum(ld.close) ? Yp(ld.close) : null, yo = isNum(oN) ? Yp(oN) : null;
    if (yc != null && yo != null && Math.abs(yc - yo) < 14) { const m0 = (yc + yo) / 2, dn = yo >= yc ? 1 : -1; yo = m0 + dn * 7; yc = m0 - dn * 7; }
    if (yo != null) tag(svg, W - MR + 2, clamp(yo, PT + 7, PT + LH - 7), null, pxT(oN), v('sky'), v('onstrong'));
    if (yc != null) {
      const up = ohl && isNum(ld.open) ? ld.close >= ld.open : isNum(ld.prev_close) ? ld.close >= ld.prev_close : true;
      tag(svg, W - MR + 2, clamp(yc, PT + 7, PT + LH - 7), null, pxT(ld.close), v(up ? 'cup' : 'cdn'), '#FFFFFF');
    }
    // OI change around zero, square-root scale
    const plain = allDays.filter((d) => !d.expiry && isNum(d.doi));   // averages over every session, whatever the range
    const avgAdd = mean(plain.filter((d) => d.doi > 0).map((d) => d.doi)), avgCut = mean(plain.filter((d) => d.doi < 0).map((d) => d.doi));
    const pos = Math.max(0, ...days.map((d) => d.doi ?? 0), avgAdd ?? 0), neg = Math.max(0, ...days.map((d) => -(d.doi ?? 0)), -(avgCut ?? 0));
    const sP = Math.sqrt(pos), sN = Math.sqrt(neg), share = sP + sN > 0 ? clamp(sP / (sP + sN), 0.3, 0.72) : 0.5, zero = Math.round(BT + BH * share);
    const Yd = (x) => (x >= 0 ? zero - (pos > 0 ? Math.sqrt(x / pos) : 0) * (zero - BT - 3) : zero + (neg > 0 ? Math.sqrt(-x / neg) : 0) * (BT + BH - 3 - zero));
    s('rect', { x: ML, y: BT, width: W - ML - MR, height: BH, rx: 3, style: `fill:${mixc('ink3', 4)}` }, svg);
    const bw = Math.max(3, Math.round(clamp(f.slot * 0.34, 3, 9)));
    days.forEach((d, i) => {
      if (!isNum(d.doi) || d.doi === 0) return;
      const up = d.doi > 0, y = Math.round(Yd(d.doi)), x0 = Math.round(f.X(i) - bw / 2);
      s('rect', { x: x0, y: up ? y : zero + 1, width: bw, height: Math.max(1, up ? zero - y : y - zero), 'shape-rendering': 'crispEdges',
        style: `fill:${v(up ? 'oiadd' : 'oired')};opacity:${d.expiry ? 0.4 : 1}` }, svg);
    });
    s('line', { x1: ML, y1: zero + 0.5, x2: W - MR, y2: zero + 0.5, style: `stroke:${v('ink3')};stroke-width:1` }, svg);
    text(svg, ML - 7, zero + 3.5, '0', { textAnchor: 'end' });
    for (const [val, hue] of [[avgAdd, 'oiadd'], [avgCut, 'oired']]) {
      if (!isNum(val)) continue;
      const y = Math.round(Yd(val)) + 0.5;
      s('line', { x1: ML, y1: y, x2: W - MR, y2: y, style: `stroke:${v(hue)};stroke-width:1;stroke-dasharray:1.5 3;opacity:.7` }, svg);
      text(svg, W - MR + 5, y + 3, fmtQty(val, true).replace(' ', ''), { fill: v(hue), font: `600 8.5px/1 ${MONO}` });
    }
    text(svg, ML - 7, BT + 10, 'added', { textAnchor: 'end', font: `600 8.5px/1 ${MONO}`, fill: v('oiadd') });
    text(svg, ML - 7, BT + BH - 3, 'cut', { textAnchor: 'end', font: `600 8.5px/1 ${MONO}`, fill: v('oired') });
    days.forEach((d, i) => { if (d.expiry) text(svg, f.X(i), BT - 3, 'exp', { textAnchor: 'middle', font: `600 8px/1 ${MONO}`, fill: v('amber') }); });
    dateAxis(svg, f, days, H - 3);
    // over the price pane the crosshair also gets a level line, with its price on the left scale
    const hy = s('line', { x1: ML, x2: W - MR, style: `stroke:${v('ink2')};stroke-width:1;stroke-dasharray:3 3;opacity:0;pointer-events:none` }, svg);
    const yg = s('g', { style: 'pointer-events:none' }, svg);
    const probe = (ev) => {
      yg.replaceChildren();
      if (!ev) { hy.style.opacity = '0'; return; }
      const r = svg.getBoundingClientRect(), sy = (ev.clientY - r.top) * (H / r.height);
      if (sy < PT || sy > PT + LH) { hy.style.opacity = '0'; return; }
      const yy = Math.round(sy) + 0.5;
      hy.setAttribute('y1', yy); hy.setAttribute('y2', yy); hy.style.opacity = '.8';
      tag(yg, 1, yy, ML - 4, pxFmt(Yinv(sy)), v('line2'), v('ink'));
    };
    charts.push({ svg, H, PT, AX, f, days, offset, probe, el: els.px, head: heads.px, read: (d) => [
      ...(isNum(d.open) && o.pxMode !== 'line' ? [['O', pxFmt(d.open), null], ['H', pxFmt(d.high), null], ['L', pxFmt(d.low), null]] : []),
      ['C', pxFmt(d.close), isNum(d.close) && isNum(d.prev_close) ? (d.close >= d.prev_close ? 'up' : 'down') : null],
      ['ΔOI', fmtQty(d.doi, true) + (d.expiry ? ' (expiry)' : ''), isNum(d.doi) ? (d.doi >= 0 ? 'oiadd' : 'oired') : null],
      ['vs avg', !isNum(d.doi) || d.expiry ? '–' : d.doi >= 0 ? times(d.doi, avgAdd) : times(-d.doi, -avgCut), null],
      ['Fut. OI', fmtQty(d.oi), null]] });
  }
  // ---- the shared crosshair: a move on either chart moves both, and both headers read that day
  const paintHead = (c, i) => {
    const d = c.days[i];
    c.head.replaceChildren(h('span', { class: 'd20-date' + (i === c.days.length - 1 ? ' now' : '') }, dLong(d.date)),
      ...c.read(d).map(([l, val, hue]) => h('span', { class: 'd20-r' }, h('em', { text: l }), h('b', { style: hue ? { color: v(hue) } : null, text: val }))));
  };
  for (const c of charts) {
    c.band = s('rect', { y: c.PT, height: c.H - c.AX - c.PT, width: c.f.slot, rx: 2, style: `fill:${mixc('ink', 7)};opacity:0;pointer-events:none` }, c.svg);
    c.xh = s('line', { y1: c.PT, y2: c.H - c.AX, style: `stroke:${v('ink2')};stroke-width:1;opacity:0;pointer-events:none;stroke-dasharray:2 2` }, c.svg);
  }
  // index = the session's place among all sessions; a chart whose range leaves that day out rests on its newest day
  const rest = (c) => { c.xh.style.opacity = '0'; c.band.style.opacity = '0'; paintHead(c, c.days.length - 1); };
  const show = (index) => {
    for (const c of charts) {
      const i = index - c.offset;
      if (i < 0 || i >= c.days.length) { rest(c); continue; }
      const x = c.f.X(i);
      c.xh.setAttribute('x1', x); c.xh.setAttribute('x2', x); c.xh.style.opacity = '.8';
      c.band.setAttribute('x', x - c.f.slot / 2); c.band.style.opacity = '1'; paintHead(c, i);
    }
  };
  const reset = () => { for (const c of charts) rest(c); };
  for (const c of charts) {
    const f = c.f;
    for (let i = 0; i < c.days.length; i++) {
      const hit = s('rect', { x: f.X(i) - f.slot / 2, y: 0, width: f.slot, height: c.H, style: 'fill:transparent' }, c.svg);
      hit.addEventListener('pointermove', (ev) => { show(i + c.offset); if (c.probe) c.probe(ev); });
      hit.addEventListener('pointerleave', () => { reset(); if (c.probe) c.probe(null); });
    }
    c.el.replaceChildren(c.svg, c.head);   // the day's values sit over the chart's top left
  }
  reset();
}
