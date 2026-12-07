// Momentum (30 Nov 2026): the 3 sessions before the day in view, scored. PWM for a stock, PWI for an industry and PWS
// for a sector, each from 0 to 100, with its side shown apart: green long, red short, amber neutral. A strong short
// scores as high as a strong long. This tab replaces Carry-over (whose code stays on disk in carry.js, unused).
//   The board   sector → industry → stock, folded and unfolded; or every stock in one list. Every column heading sorts
//               (click again to flip). One line per stock: the PWM capsule, each session's price through the day (price
//               only, one scale across the three, the session's % in its corner), the 3-session move, and each factor's
//               points as a number on a soft tint. A sector or industry line shows each session's average move and how
//               many of its stocks are long, neutral and short. Click a stock's line for the detail: the three sessions
//               candle by candle with the OIC (open interest control, sdash/oic.py: the OI-weighted average VWAP of
//               the big additions) as one thin dashed step line with its price tag and nothing else of the OIC, the
//               OI change under them, and every factor's reading.
//   The capsule the stock page shows the same capsule; clicking it lands here with that stock open, and the detail's
//               "current week" button at the top goes back to the stock's page.
// Data: /api/momentum (sdash/momentum.py); one stock's candles and OIC: /api/momentum?sym=. Nothing is filled in:
// a factor that cannot be read is named and left out, and the weights are re-shared.
import { state, D, hooks, api, store, go, pageHead, seg, code, openStock, h, s, v, mixc, isNum, clamp, hover, tip, icon, ICON } from './core.js';
import { svgEl, rawSigned } from './util.js';
import { fmtQty } from './stockcharts.js';

const F = ['oi_close', 'price', 'vwap', 'oi_price', 'build', 'delivery'];
const F_T = { oi_close: 'Close vs OIC', price: 'Price', vwap: 'VWAP', oi_price: 'OI change', build: 'Steady OI', delivery: 'Delivery' };
const F_WHAT = {
  oi_close: 'Where the last close sits against the OIC (open interest control): a cash-price reference that weights each candle’s estimated cash VWAP by the qualifying addition in futures open interest. Only big additions count, against the stock’s clean average addition per 15-minute candle: a chunk (4 or more above-average additions within 6 back-to-back candles of one session) or one big print (2× the average or more). Every one moves the line, by its size. Cuts never move it. Full at 0.75 ATR away.',
  price: 'The 3-session move: the last close against the close before the window, in ATRs (the stock’s normal daily range). Full at 1.5 ATR.',
  vwap: 'The window’s volume-weighted average price against the 3 sessions before it, in ATRs. Full at 1 ATR.',
  oi_price: 'Futures OI over the window, read with price: long build-up and short covering back the long side, short build-up and long unwinding the short side (a cut counts half). Full at twice the stock’s usual 3-session OI change.',
  build: 'Candles that added more OI than the stock’s own average addition (unusual ones, twice the average or more, count double). Up candles back the long side, down candles the short side. Full when they reach 30% of the candles read.',
  delivery: 'Delivery % over the window against the 3 sessions before, read in the direction of the move: more delivery backs the move (full at +8 points), less weakens it (counts half).',
};
/** The Close vs OIC text with the board's own OIC settings (sdash/oic.py; the app config's "oic" block). */
function oicWhat(b) {
  const o = (b && b.cfg && b.cfg.oic) || {}, need = o.chunk_need ?? 4, win = o.chunk_window ?? 6, x2 = o.print_x ?? 2;
  const full = (b && b.cfg && b.cfg.oi_close_full_atr) ?? 0.75;
  const chunk = `a chunk (${need} or more above-average additions within ${win} back-to-back candles of one session)`, print = `one big print (${x2}× the average or more)`;
  const which = o.rule === 'chunk' ? chunk : o.rule === 'print' ? print : `${chunk} or ${print}`;
  return `Where the last close sits against the OIC (open interest control): an estimated cash VWAP weighted by qualifying additions in futures open interest. The five-minute cash candles provide the prices where available. Only big additions count, against the stock’s clean average addition per 15-minute candle: ${which}. Every one moves the line, by its size. Cuts never move it. Full at ${full} ATR away.`;
}
const what = (k, b) => (k === 'oi_close' && b ? oicWhat(b) : F_WHAT[k]);
const SIDE = { long: { g: '▲', t: 'Long', c: 'up' }, short: { g: '▼', t: 'Short', c: 'down' }, neutral: { g: '◆', t: 'Neutral', c: 'amber' } };
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const dS = (d) => `${+d.slice(8, 10)} ${MON[+d.slice(5, 7) - 1]}`;
const dDow = (d) => DOW[new Date(d + 'T00:00:00Z').getUTCDay()];
const dL = (d) => `${dDow(d)} ${dS(d)}`;
const px = (x) => (!isNum(x) ? '–' : x.toLocaleString('en-IN', { minimumFractionDigits: Math.abs(x) >= 1000 ? 1 : 2, maximumFractionDigits: Math.abs(x) >= 1000 ? 1 : 2 }));
const pc = (x, d = 1) => rawSigned(x, d, '%');
const atr = (x) => (isNum(x) ? `${Math.abs(x).toFixed(2)} ATR` : '–');
const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
const sum = (xs) => xs.reduce((a, c) => a + c, 0);
const mean = (xs) => { const y = xs.filter(isNum); return y.length ? sum(y) / y.length : null; };

// ---------------------------------------------------------------- state and loading
const M = () => state.mom || (state.mom = {
  key: null, data: null, loading: null, errKey: null, err: null, det: {}, detLoading: {},
  open: new Set(store.get('mom.open', [])), side: store.get('mom.side', 'all'), view: store.get('mom.view', 'tree'),
  sk: store.get('mom.sk', 'score'), sd: store.get('mom.sd', -1), q: '', sel: null, focus: null, how: false,
});
const dayOf = () => (D() ? D().date : state.meta && state.meta.today_ist);

/** The board for the day in view: from memory, or fetched once (the page draws again when it arrives). */
export function board(date = dayOf()) {
  const m = M();
  if (!date) return null;
  const key = `${date}|${state.version}`;
  if (m.key === key && m.data) return m.data;
  if (m.loading !== key && m.errKey !== key) {
    m.loading = key;
    api(`/api/momentum?date=${encodeURIComponent(date)}`)
      .then((j) => { if (m.loading !== key) return; m.data = j; m.key = key; m.err = null; m.loading = null; m.det = {}; hooks.render(); })
      .catch((e) => { if (m.loading !== key) return; m.err = String((e && e.message) || e); m.errKey = key; m.loading = null; hooks.render(); });
  }
  return m.data && m.data.day === date ? m.data : null;
}
function loadDetail(sym, date) {
  const m = M(), k = `${date}|${sym}`;
  if (m.det[k] || m.detLoading[k]) return m.det[k] || null;
  m.detLoading[k] = true;
  api(`/api/momentum?date=${encodeURIComponent(date)}&sym=${encodeURIComponent(sym)}`)
    .then((j) => { m.det[k] = j; }).catch((e) => { m.det[k] = { error: String((e && e.message) || e) }; })
    .finally(() => { delete m.detLoading[k]; if (m.repaint) m.repaint(); else hooks.render(); });
  return null;
}

// ---------------------------------------------------------------- small pieces
/** The capsule: a solid pill in the side's colour (green long, red short, amber neutral) with black text: the side's
 * glyph and the score in Inter semi-bold, tabular figures, so every capsule reads the same. o.label adds PWS or PWI. */
export function capsule(side, score, o = {}) {
  if (!side || !isNum(score)) return h('span', { class: 'mo-cap na' + (o.big ? ' big' : ''), text: o.label ? `${o.label} –` : '–' });
  const S = SIDE[side];
  return h('span', { class: `mo-cap ${side}${o.big ? ' big' : ''}` }, o.label ? h('em', { text: o.label }) : null, h('i', { 'aria-hidden': 'true', text: S.g }), h('b', { text: String(score) }));
}
function sideWords(r) {
  if (!r.side) return 'Not scored';
  const S = SIDE[r.side];
  if (r.side === 'neutral') return `Neutral${r.lean > 0 ? ', leaning long' : r.lean < 0 ? ', leaning short' : ''}`;
  const against = (r.side === 'long' && r.S < 0) || (r.side === 'short' && r.S > 0);
  return against ? `${S.t}, but the factors lean the other way` : S.t;
}
/** One factor's points as a number on a soft tint: green for the long side, red for the short side, the tint deeper
 * the closer the points come to the factor's full share. */
function fcell(pts, full, title) {
  const el = h('span', { class: 'mo-fc' + (isNum(pts) ? (Math.round(pts) > 0 ? ' up' : Math.round(pts) < 0 ? ' down' : ' zero') : ' na'),
    text: isNum(pts) ? (Math.round(pts) === 0 ? '0' : rawSigned(Math.round(pts), 0)) : '–' });
  if (isNum(pts) && Math.round(pts) !== 0 && full > 0) el.style.setProperty('--a', `${Math.round(7 + 19 * clamp(Math.abs(pts) / full, 0, 1))}%`);
  if (title) hover(el, title);
  return el;
}
/** One factor's evidence as a small bar from a centre line (the detail table): right and green for the long side,
 * left and red for the short side. */
function fbar(x, title) {
  const el = h('span', { class: 'mo-fb' + (isNum(x) ? '' : ' na') });
  if (isNum(x) && Math.abs(x) >= 0.005) el.append(h('i', { class: x >= 0 ? 'p' : 'n', style: { width: `${(Math.abs(x) * 50).toFixed(1)}%` } }));
  if (title) hover(el, title);
  return el;
}
function reading(k, r) {
  switch (k) {
    case 'oi_close':
      return isNum(r.oic) ? `Close ${px(r.close)} against the OIC ${px(r.oic)}: ${atr(r.dist_atr)} ${r.dist_atr >= 0 ? 'above' : 'below'}`
        : r.oic_src === 'eod' ? 'No session added OI in the window, so there is no OIC' : 'No big addition in the window (no chunk and no big print), so there is no OIC';
    case 'price':
      return isNum(r.move_pct) ? `${pc(r.move_pct, 2)} (${px(r.base_close)} → ${px(r.close)}), ${atr(r.move_atr)}` : 'No close before the window';
    case 'vwap':
      return isNum(r.vwap_w) && isNum(r.vwap_b) ? `${px(r.vwap_w)} against ${px(r.vwap_b)} (${pc(100 * (r.vwap_w / r.vwap_b - 1), 2)})` : 'VWAP missing for a session';
    case 'oi_price':
      return isNum(r.oi_chg_pct) ? `${pc(r.oi_chg_pct)} futures OI · ${r.oi_type || 'price flat, so neither side'} · usual ${isNum(r.oi_usual_pct) ? r.oi_usual_pct.toFixed(1) + '%' : 'not known (3% used)'}`
        : 'No futures OI stored before the window';
    case 'build': {
      const b = r.build;
      if (!b) return 'Needs 15-minute scans';
      if (!b.steady && !b.unusual) return `No candle added more OI than usual (${b.read} candles read)`;
      return `${b.steady} steady and ${b.unusual} unusual of ${b.read} candles · ${b.long} long, ${b.short} short (unusual counts 2)`;
    }
    case 'delivery':
      return isNum(r.dlv_w) && isNum(r.dlv_b) ? `${r.dlv_w.toFixed(1)}% against ${r.dlv_b.toFixed(1)}% (${rawSigned(r.dlv_w - r.dlv_b, 1)} points)` : 'Delivery missing for a session';
    default: return '';
  }
}
const ptsMax = (k, r, b) => { const w = b.weights; const sw = sum(F.filter((f) => isNum(r.f[f])).map((f) => w[f])); return sw ? (w[k] * 100) / sw : 0; };
function factorTip(k, r, b) {
  return () => [`${r.sym} · ${F_T[k]} (weight ${b.weights[k]})`,
    [{ color: isNum(r.f[k]) ? (r.f[k] >= 0 ? v('up') : v('down')) : null, label: 'Evidence', value: isNum(r.f[k]) ? rawSigned(r.f[k], 2) : 'not read' },
      isNum(r.pts[k]) ? { label: 'Points', value: `${rawSigned(r.pts[k], 1)} of ${ptsMax(k, r, b).toFixed(0)}` } : null],
    `${reading(k, r)}. ${what(k, b)}`];
}
function groupFactorTip(k, name, p, n, b) {
  return () => [`${name} · ${F_T[k]}`, [{ color: isNum(p) ? (p >= 0 ? v('up') : v('down')) : null, label: 'Average points', value: isNum(p) ? rawSigned(p, 1) : '–' }],
    `The average of its ${n} scored stock${n === 1 ? '' : 's'}. ${what(k, b)}`];
}
function moveCell(x) {
  return h('span', { class: 'mo-mv' + (!isNum(x) || Math.abs(x) < 0.05 ? '' : x > 0 ? ' up' : ' down'), text: isNum(x) ? pc(x) : '–' });
}

// ---------------------------------------------------------------- the three small charts: price only
const MW = 118, MH = 50, MT = 13;
/** One scale for a stock's three sessions, so the three read as one story. */
function miniScale(r) {
  const all = ((r.mini && r.mini.c) || []).flat().filter(isNum);
  if (!all.length) return null;
  let lo = Math.min(...all), hi = Math.max(...all);
  const pad = Math.max((hi - lo) * 0.08, hi * 0.0008);
  return { lo: lo - pad, hi: hi + pad };
}
/** One session's price through the day as a sharp line (green when it closed at or above the session before, red
 * below), its % move in the corner, and a dot on the window's last close. Price only: no OI, no grid. A stock with
 * end-of-day data only gets a line from the session's open to its close. */
function miniDay(r, b, j, sc) {
  const svg = svgEl(MW, MH, { class: 'mo-mini', 'aria-hidden': 'true' });
  s('rect', { x: 0, y: 0, width: MW, height: MH, rx: 4, class: 'mo-pan' }, svg);
  const day = ((r.mini && r.mini.c) || [])[j] || [], chg = r.day_chg ? r.day_chg[j] : null;
  const tone = !isNum(chg) || Math.abs(chg) < 0.005 ? 'flat' : chg > 0 ? 'up' : 'dn';
  const lab = s('text', { x: MW - 5, y: 10, 'text-anchor': 'end', class: 'mo-mp ' + tone }, svg);
  lab.textContent = isNum(chg) ? pc(chg, 1) : '–';
  if (!sc || !day.some(isNum)) return svg;
  const Y = (p) => MT + 2 + (MH - MT - 5) * (1 - (p - sc.lo) / (sc.hi - sc.lo)), K = day.length;
  const X = (k) => 4 + (K > 1 ? (k / (K - 1)) * (MW - 8) : (MW - 8) / 2);
  let d = '', pen = false;
  day.forEach((c, k) => { if (!isNum(c)) { pen = false; return; } d += `${pen ? 'L' : 'M'}${X(k).toFixed(1)},${Y(c).toFixed(1)}`; pen = true; });
  if (d) s('path', { d, class: 'mo-ln ' + (tone === 'dn' ? 'dn' : 'up') }, svg);
  const lk = day.length - 1;
  if (j === b.window.length - 1 && isNum(r.close) && lk >= 0) s('circle', { cx: X(lk), cy: Y(clamp(r.close, sc.lo, sc.hi)), r: 2.4, class: 'mo-dot ' + (r.side || 'na') }, svg);
  hover(svg, () => {
    const last = [...day].reverse().find(isNum);
    return [`${r.sym} · ${dL(b.window[j])}`, [
      { color: isNum(chg) ? (chg >= 0 ? v('cup') : v('cdn')) : null, label: 'Close', value: isNum(last) ? `${px(last)} (${isNum(chg) ? pc(chg, 2) : '–'})` : '–' },
      { label: 'Range shown', value: `${px(sc.lo)} – ${px(sc.hi)}` }],
    r.src === 'eod' ? 'End-of-day data only: a line from the open to the close.' : 'Price through the day, every 15-minute close. The three sessions share one scale.'];
  });
  return svg;
}
/** A sector's or industry's session: the average move of its scored stocks, on a soft tint. */
function dayCell(x) {
  const el = h('span', { class: 'mo-dc' + (!isNum(x) || Math.abs(x) < 0.005 ? '' : x > 0 ? ' up' : ' down'), text: isNum(x) ? pc(x, 1) : '–' });
  if (isNum(x) && Math.abs(x) >= 0.005) el.style.setProperty('--a', `${Math.round(7 + 19 * clamp(Math.abs(x) / 2.5, 0, 1))}%`);
  return el;
}
/** How many of a group's scored stocks are long, neutral and short. */
function breadth(g) {
  const el = h('span', { class: 'mo-bd' }, h('b', { class: 'up', text: `▲${g.long}` }), h('b', { class: 'am', text: `◆${g.neutral}` }), h('b', { class: 'down', text: `▼${g.short}` }));
  hover(el, () => [`${g.n} scored stock${g.n === 1 ? '' : 's'}`, [{ color: v('up'), label: 'Long', value: String(g.long) }, { color: v('amber'), label: 'Neutral', value: String(g.neutral) }, { color: v('down'), label: 'Short', value: String(g.short) }], null]);
  return el;
}

// ---------------------------------------------------------------- the detail chart: three sessions, candle by candle
function candle(g, x, w, Y, c) {
  const up = isNum(c.o) ? c.c >= c.o : true, col = v(up ? 'cup' : 'cdn');
  const xc = Math.round(x), bw = Math.max(1, Math.round(w) | 1), x0 = xc - (bw - 1) / 2, crisp = { 'shape-rendering': 'crispEdges' };
  const yH = Math.round(Y(isNum(c.h) ? c.h : c.c)), yL = Math.round(Y(isNum(c.l) ? c.l : c.c));
  s('rect', { x: xc, y: yH, width: 1, height: Math.max(1, yL - yH), style: `fill:${col}`, ...crisp }, g);
  if (!isNum(c.o)) { s('rect', { x: x0, y: Math.round(Y(c.c)), width: bw, height: 2, style: `fill:${col}`, ...crisp }, g); return; }
  const yT = Math.round(Y(Math.max(c.o, c.c))), yB = Math.round(Y(Math.min(c.o, c.c)));
  s('rect', { x: x0, y: yT, width: bw, height: Math.max(1, yB - yT), style: `fill:${col}`, ...crisp }, g);
}
function txt(g, x, y, str, cls, anchor = 'start') { const t = s('text', { x, y, class: cls, 'text-anchor': anchor }, g); t.textContent = str; return t; }
function niceTicks(lo, hi, n = 4) {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw || 1));
  const st = [1, 2, 2.5, 5, 10].map((q) => q * mag).reduce((b, q) => (Math.abs(q - raw) < Math.abs(b - raw) ? q : b));
  const out = []; for (let t = Math.ceil(lo / st) * st; t <= hi + 1e-9; t += st) out.push(Number(t.toFixed(8)));
  return out;
}
function bigChart(el, det, r, b) {
  const W = Math.max(320, Math.floor(el.clientWidth || 640));
  const ML = 6, MR = 70, PT = 12, PH = 196, G = 14, OH = 62, AX = 22, H = PT + PH + G + OH + AX;
  const dt = det.detail, days = dt.days, tf = b.candle_tf || 15, open = dt.open_min || 555;
  const eodOnly = r.src === 'eod' || days.every((d) => !d.candles.length);
  // candles drawn, but the OIC read from NSE's end of day (the candles carry no OI change): each session's point sits
  // on its last candle
  const eodLine = !eodOnly && r.oic_src === 'eod';
  const eodRow = (d) => (d.eod && isNum(d.eod.close) ? { o: d.eod.open, h: d.eod.high, l: d.eod.low, c: d.eod.close, vw: d.eod.vwap, doi: d.eod.doi,
    oic: d.eod.oic, cnt: d.eod.cnt, cp: d.eod.cp, ca: d.eod.ca, cm: d.eod.cm, k: null } : null);
  const items = days.map((d) => (eodOnly ? [eodRow(d)] : d.candles));
  const GAPS = eodOnly ? 1 : 3;
  const nSlots = sum(items.map((x) => x.length)) + GAPS * (items.length - 1);
  const slot = (W - ML - MR) / Math.max(1, nSlots);
  const pos = [];
  let i = 0;
  const spans = [];
  items.forEach((arr, j) => {
    const a = i;
    arr.forEach((c, q) => { pos.push({ j, q, x: ML + (i + 0.5) * slot, c }); i++; });
    spans.push([ML + a * slot, ML + i * slot]);
    if (j < items.length - 1) i += GAPS;
  });
  // the OIC after each candle (L)
  const lastQ = items.map((arr) => arr.reduce((m, c, q) => (c ? q : m), -1));
  let cur = null;
  for (const p of pos) {
    p.L = null;
    if (!p.c) continue;
    if (eodLine) {
      const src = p.q === lastQ[p.j] ? eodRow(days[p.j]) || {} : {};
      if (isNum(src.oic)) cur = src.oic;
      p.L = cur;
    } else p.L = isNum(p.c.oic) ? p.c.oic : null;
  }
  const vals = pos.flatMap((p) => (p.c ? [isNum(p.c.h) ? p.c.h : p.c.c, isNum(p.c.l) ? p.c.l : p.c.c, p.L] : []))
    .concat([r.oic, r.base_close, r.close]).filter(isNum);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = Math.max((hi - lo) * 0.06, hi * 0.001); lo -= pad; hi += pad;
  const Y = (p) => PT + PH * (1 - (p - lo) / (hi - lo));
  const svg = svgEl(W, H, { class: 'mo-big', role: 'img', 'aria-label': `${r.sym}: the three sessions candle by candle, with the OIC step line and the OI change under them` });
  const xR = W - MR;
  // the price axis, no grid (a label that would sit under the OIC's or the close's tag is left out)
  const tagYs = [r.oic, r.close].filter(isNum).map(Y);
  for (const t of niceTicks(lo, hi, 4)) {
    const y = Math.round(Y(t)) + 0.5;
    if (!tagYs.some((ty) => Math.abs(ty - y) < 14)) txt(svg, xR + 8, y + 3.5, px(t), 'mo-ax');
  }
  // the sessions: a soft band behind each, and its date
  spans.forEach(([a, z], j) => {
    s('rect', { x: a, y: PT, width: z - a, height: PH + G + OH, class: 'mo-band' + (j % 2 ? ' alt' : '') }, svg);
    const d = days[j].date;
    txt(svg, (a + z) / 2, H - 6, z - a >= 110 ? dL(d) : dS(d), 'mo-dl', 'middle');
  });
  // the close before the window (a faint line), and small value tags on the right: the OIC and the last close
  const tag = (y, str, cls) => { const g = s('g', { class: 'mo-tag ' + cls }, svg), w = Math.ceil(str.length * 5.6 + 9); s('rect', { x: xR + 2, y: y - 7, width: w, height: 14, rx: 2 }, g); txt(g, xR + 2 + w / 2, y + 3.2, str, '', 'middle'); };
  if (isNum(r.base_close)) {
    const y = Math.round(Y(r.base_close)) + 0.5;
    s('line', { x1: ML, x2: xR, y1: y, y2: y, class: 'mo-base' }, svg);
    txt(svg, ML + 4, y - 4, `${b.base.length ? dS(b.base[b.base.length - 1]) : 'Previous'} close ${px(r.base_close)}`, 'mo-lab');
  }
  // candles
  const cw = clamp(slot * 0.62, 1, eodOnly ? 26 : 7);
  const g = s('g', {}, svg);
  for (const p of pos) if (p.c && isNum(p.c.c)) candle(g, p.x, cw, Y, p.c);
  // the OIC: a step line that moves on every big addition, towards its price and by its size; from its last value it
  // runs on to the axis
  let dOic = '', pen = false, lastL = null;
  for (const p of pos) {
    if (!p.c) continue;
    if (!isNum(p.L)) { pen = false; continue; }
    const x = Math.round(p.x), y = Math.round(Y(p.L)) + 0.5;
    dOic += pen ? `H${x}V${y}` : `M${x},${y}`;
    pen = true; lastL = p;
  }
  // one sharp dashed step line, on from its last value to the axis, and its price tag: nothing else of the OIC on the
  // chart (1 Dec 2026, Arhaan)
  if (dOic) s('path', { d: lastL && isNum(r.oic) ? dOic + `H${xR}` : dOic, class: 'mo-oicl' }, svg);
  let yo = isNum(r.oic) ? Math.round(Y(r.oic)) + 0.5 : null, yc = isNum(r.close) ? Math.round(Y(r.close)) + 0.5 : null;
  // the OIC and the last close each get a small value tag on the axis; when they nearly meet, the two are pushed apart
  if (yo != null && yc != null && Math.abs(yo - yc) < 15) {
    const mid = (yo + yc) / 2, up = yc <= yo ? -1 : 1;
    yc = mid + up * 7.5; yo = mid - up * 7.5;
  }
  if (yo != null) tag(clamp(yo, PT + 7, PT + PH - 7), px(r.oic), 'oic');
  if (yc != null) tag(clamp(yc, PT + 7, PT + PH - 7), px(r.close), r.side || 'na');
  // OI change per candle around a zero line, square-root scale: additions up, cuts down, as Screener 2 (or NSE) read them
  const top = PT + PH + G, y0 = Math.round(top + OH * 0.62) + 0.5, upH = y0 - top - 2, dnH = top + OH - y0 - 1;
  const dois = pos.map((p) => (p.c && isNum(p.c.doi) ? p.c.doi : null));
  const big = Math.max(1, ...dois.filter(isNum).map(Math.abs));
  s('line', { x1: ML, x2: xR, y1: y0, y2: y0, class: 'mo-zero' }, svg);
  txt(svg, xR + 8, top + 8, '+' + fmtQty(big), 'mo-ax');
  txt(svg, xR + 8, top + OH, 'OI change', 'mo-ax sm');
  const bw = Math.max(1, Math.round(clamp(slot * 0.62, 1, eodOnly ? 26 : 7)) | 1);
  pos.forEach((p, q) => {
    const d = dois[q];
    if (!isNum(d) || d === 0) return;
    const hh = Math.max(1, Math.sqrt(Math.abs(d) / big) * (d > 0 ? upH : dnH));
    s('rect', { x: Math.round(p.x) - (bw - 1) / 2, y: d > 0 ? Math.round(y0 - hh) : Math.round(y0) + 1, width: bw, height: Math.round(hh),
      class: d > 0 ? 'mo-add' : 'mo-cut', 'shape-rendering': 'crispEdges' }, svg);
  });
  // crosshair: the candle under the pointer
  const cx = s('line', { x1: 0, x2: 0, y1: PT, y2: top + OH, class: 'mo-cx', visibility: 'hidden' }, svg);
  const ov = s('rect', { x: ML, y: PT, width: xR - ML, height: PH + G + OH, class: 'mo-ov' }, svg);
  ov.addEventListener('pointermove', (ev) => {
    const bx = svg.getBoundingClientRect(), x = ev.clientX - bx.left, y = ev.clientY - bx.top;
    let best = null; for (const p of pos) if (p.c && (!best || Math.abs(p.x - x) < Math.abs(best.x - x))) best = p;
    if (!best) return;
    cx.setAttribute('x1', Math.round(best.x) + 0.5); cx.setAttribute('x2', Math.round(best.x) + 0.5); cx.setAttribute('visibility', 'visible');
    const c = best.c, when = eodOnly ? dL(days[best.j].date) : `${dL(days[best.j].date)} · ${hhmm(open + (c.k - 1) * tf)}–${hhmm(open + c.k * tf)}`;
    tip.show(ev, `${r.sym} · ${when}`, [
      { color: isNum(c.o) && c.c >= c.o ? v('cup') : v('cdn'), label: 'Open · close', value: `${px(c.o)}${c.est ? ' (est.)' : ''} → ${px(c.c)}` },
      { label: 'High · low', value: `${px(c.h)} · ${px(c.l)}` },
      isNum(c.vw) ? { label: 'VWAP', value: px(c.vw) } : null,
      { color: isNum(c.doi) ? (c.doi > 0 ? v('sky') : v('oired')) : null, label: 'Futures OI change', value: isNum(c.doi) ? `${fmtQty(c.doi, true)}${c.rb ? ' (rebuilt)' : ''}` : 'not read' }],
    [c.est ? 'Screener 2 v2.09 and older carry no candle open: this one opens at the previous candle’s close.' : null,
      c.rb ? 'ΔOI rebuilt month by month from each month’s OI (Screener 2 marked it not valid).' : null].filter(Boolean).join(' ') || null);
  });
  ov.addEventListener('pointerleave', () => { cx.setAttribute('visibility', 'hidden'); tip.hide(); });
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- the detail panel
function detailPanel(r, b, later) {
  const date = b.day, det = loadDetail(r.sym, date);
  const box = h('div', { class: 'mo-det', role: 'region', 'aria-label': `${r.sym}: momentum detail` });
  const chartBox = h('div', { class: 'mo-chart' });
  if (!det) chartBox.append(h('div', { class: 'mo-wait', text: 'Reading the three sessions…' }));
  else if (det.error || !det.found) chartBox.append(h('div', { class: 'mo-wait', text: det.error ? `Could not read the candles: ${det.error}` : 'No candles stored for this stock.' }));
  else later.push(() => bigChart(chartBox, det, r, b));
  const w = b.weights;
  const rows = F.map((k) => h('div', { class: 'mo-ft-r' + (isNum(r.f[k]) ? '' : ' na') },
    h('div', { class: 'mo-ft-k' }, h('b', { text: F_T[k] }), h('span', { text: `weight ${w[k]}` })),
    h('div', { class: 'mo-ft-v', text: reading(k, r) }),
    h('div', { class: 'mo-ft-b' }, fbar(r.f[k], null)),
    h('div', { class: 'mo-ft-p' + (isNum(r.pts[k]) ? (r.pts[k] >= 0 ? ' up' : ' down') : ''), text: isNum(r.pts[k]) ? rawSigned(r.pts[k], 1) : 'n/a' })));
  const conflict = r.side && r.side !== 'neutral' && ((r.side === 'long' && r.S < 0) || (r.side === 'short' && r.S > 0));
  const tot = h('div', { class: 'mo-ft-r tot' },
    h('div', { class: 'mo-ft-k' }, h('b', { text: 'Sum' }), h('span', { text: '−100 to +100' })),
    h('div', { class: 'mo-ft-v' }, isNum(r.S) ? `${rawSigned(r.S, 1)} · side ${rawSigned(r.bias, 2)} → ${sideWords(r)}` : `Not scored: ${r.unscored || 'too little data'}`,
      isNum(r.S) ? h('small', { text: conflict ? ` PWM is 0: nothing backs the ${r.side} side.` : r.side === 'neutral' ? ' PWM is the size of the sum.' : ` PWM is the sum on the ${r.side} side.` }) : null),
    h('div', { class: 'mo-ft-b' }),
    h('div', { class: 'mo-ft-p' }, capsule(r.side, r.pwm)));
  // the notes: the ATR and what could not be read (nothing about the OIC: 1 Dec 2026, Arhaan)
  const notes = [];
  notes.push(`ATR ${px(r.atr)}${r.atr_fallback ? ': fewer than 5 sessions of high and low are stored, so 1.5% of the price stands in' : ' (the average daily range of the last 14 sessions): every distance here is measured in it, so a ₹50 stock and a ₹5,000 stock read alike'}.`);
  if (r.src === 'eod') notes.push('No 15-minute scans for this stock, so Steady OI cannot be read.');
  if (r.missing && r.missing.length) notes.push(`Not read: ${r.missing.map((k) => F_T[k]).join(', ')}. ${r.missing.length === 1 ? 'Its weight is' : 'Their weights are'} shared among the rest.`);
  const d = D(), onPage = d && d.stockBy && d.stockBy[r.sym];
  // the way back to the stock's current week sits at the top, beside the title (30 Nov 2026, Arhaan)
  const back = h('button', { type: 'button', class: 'btn sm mo-cw', title: onPage ? `${r.sym}’s page for ${dL(b.day)}` : `${r.sym} is not in the day in view’s scans: its weekly card opens`,
    onclick: (e) => { e.stopPropagation(); openStock(r.sym); } }, onPage ? `${r.sym} · current week` : `${r.sym}’s card`, icon(ICON.arrowR, 13));
  box.append(
    h('div', { class: 'mo-det-top' },
      h('div', { class: 'mo-det-tt' }, h('b', { text: `${r.sym} · ${b.window.map(dS).join(', ')}` }),
        h('span', { class: 'mo-keys' },
          h('span', { class: 'k' }, h('i', { class: 'ln base' }), 'close before'),
          h('span', { class: 'k' }, h('i', { class: 'sq add' }), 'OI added'),
          h('span', { class: 'k' }, h('i', { class: 'sq cut' }), 'OI cut'))),
      back),
    h('div', { class: 'mo-det-l' },
      chartBox,
      h('ul', { class: 'mo-notes' }, ...notes.map((t) => h('li', { text: t })))),
    h('div', { class: 'mo-det-r' },
      h('div', { class: 'mo-ft' }, h('div', { class: 'mo-ft-r hd' }, h('div', { text: 'Factor' }), h('div', { text: 'Reading' }), h('div', { class: 'mo-ft-b', text: 'Evidence' }), h('div', { class: 'r', text: 'Points' })), ...rows, tot)));
  return box;
}

// ---------------------------------------------------------------- how it is scored
function howPanel(b) {
  const w = b.weights, o = (b.cfg && b.cfg.oic) || {};
  return h('section', { class: 'card mo-how' },
    h('div', { class: 'mo-how-t' },
      h('h2', { text: 'How momentum is scored' }),
      h('p', {}, 'PWM asks one question about the last three sessions: ', h('b', { text: 'is the stock holding above or below the cash-price levels associated with new futures positions?' })),
      h('p', {}, h('b', { text: 'The side (the colour). ' }), 'Most of it (70%) is where the last close sits against the ', h('em', { text: 'OIC' }),
        ` (open interest control): the estimated cash VWAP weighted by qualifying futures OI additions over the last three sessions. Each new futures contract has a buyer and seller. The direction shown is inferred from price, and the cash price is a proxy for the underlying level. Only big additions count, measured against the stock’s clean average addition per 15-minute candle (its last 19 clean sessions, rollover sessions left out): ${o.rule === 'print' ? '' : `a chunk, ${o.chunk_need ?? 4} or more above-average additions within ${o.chunk_window ?? 6} back-to-back candles`}${o.rule === 'chunk' || o.rule === 'print' ? '' : ', or '}${o.rule === 'chunk' ? '' : `one big print of ${o.print_x ?? 2}× the average`}. Each counted candle is priced at its own VWAP (its 5-minute candles’ VWAPs where they are scanned), and the OIC is the average of those prices weighted by the OI each one added, so every big addition moves it, by its size. Cuts never move it. A close well above the OIC: green. Well below: red. Close to it: amber. The 3-session price move is the other 30%.`),
      h('p', {}, h('b', { text: 'The score (0 to 100). ' }), 'Six readings each give evidence from −1 to +1. Weighted and added up they make a sum from −100 to +100. PWM is that sum on the capsule’s side, so a strong short scores as high as a strong long. When the readings disagree with the side, PWM is low; an amber capsule shows the size of the sum and which way it leans.'),
      h('p', {}, h('b', { text: 'Sectors and industries. ' }), 'PWS (a sector) and PWI (an industry) average their stocks’ sums and sides the same way, and count how many stocks are long, neutral and short.')),
    h('div', { class: 'mo-how-f' }, ...F.map((k) => h('div', { class: 'mo-how-r' }, h('b', { text: String(w[k]) }), h('div', {}, h('strong', { text: F_T[k] }), h('span', { text: what(k, b) }))))));
}

// ---------------------------------------------------------------- the board
// every column heading sorts; a click on the sorted column flips it. Blanks always go last.
const COLS = (b) => [
  { k: 'name', t: 'Sector · industry · stock', tl: 'Stock', dir: 1, title: 'A to Z' },
  { k: 'score', t: 'Score', dir: -1, title: 'PWM for a stock, PWI for an industry, PWS for a sector: 0 to 100, coloured by side' },
  ...b.window.map((d, j) => ({ k: 'd' + j, t: dL(d), dir: -1, cls: 'mo-dh', title: `${dL(d)}: the close against the session before` })),
  { k: 'move', t: '3 sessions', dir: -1, cls: 'r', title: 'Last close against the close before the window' },
  ...F.map((f) => ({ k: 'f:' + f, t: F_T[f], w: b.weights[f], dir: -1, cls: 'c mo-fh', title: `${F_T[f]} (weight ${b.weights[f]}): ${what(f, b)}` })),
];
function sortVal(k, x, grp) {
  if (k === 'name') return grp ? (x.__n || x.name || '') : x.sym;
  if (k === 'score') return grp ? x.score : x.pwm;
  if (k === 'move') return x.move_pct;
  if (k[0] === 'd') return (x.day_chg || [])[+k.slice(1)];
  if (k.startsWith('f:')) return (x.pts || {})[k.slice(2)];
  return null;
}
function sorter(m, grp, nameOf) {
  return (a, z) => {
    const va = sortVal(m.sk, a, grp), vz = sortVal(m.sk, z, grp);
    if (m.sk === 'name') return m.sd * String(grp ? nameOf(a) : va).localeCompare(String(grp ? nameOf(z) : vz));
    const na = !isNum(va), nz = !isNum(vz);
    if (na || nz) return na === nz ? 0 : na ? 1 : -1;
    return m.sd * (va - vz);
  };
}

function windowChip(b) {
  const all = new Set([...b.base, ...b.window]);
  const out = [], d0 = new Date(b.base[0] + 'T00:00:00Z'), d1 = new Date(b.window[b.window.length - 1] + 'T00:00:00Z');
  for (let d = new Date(d0); d <= d1; d.setUTCDate(d.getUTCDate() + 1)) {
    const iso = d.toISOString().slice(0, 10);
    if (d.getUTCDay() % 6 !== 0 && !all.has(iso)) out.push(dL(iso));
  }
  const span = (xs) => (xs.length ? `${dS(xs[0]).split(' ')[0]}–${dS(xs[xs.length - 1])}` : '');
  const el = h('span', { class: 'mo-win' }, h('b', { text: span(b.window) }), h('span', { text: `against ${span(b.base)}` }));
  hover(el, () => ['The window', [
    { label: 'Scored', value: b.window.map(dL).join(', ') },
    { label: 'Against', value: b.base.map(dL).join(', ') },
    out.length ? { label: 'No session', value: out.join(', ') } : null],
  `The three sessions before ${dL(b.day)}, the day in view. Pick another day at the top to move the window.`]);
  return el;
}

export function renderMomentum(el, later) {
  const m = M(), date = dayOf(), b = board(date);
  const how = h('button', { type: 'button', class: 'btn ghost sm' + (m.how ? ' on' : ''), 'aria-expanded': String(m.how), onclick: () => { m.how = !m.how; hooks.render(); } }, icon(ICON.info, 14), 'How it’s scored');
  const q = h('label', { class: 'mo-q' }, icon(ICON.search, 14), h('input', { type: 'search', placeholder: 'Find a stock', value: m.q, 'aria-label': 'Find a stock', oninput: (e) => { m.q = e.target.value; paint(); } }));
  const head = pageHead('Momentum', null, h('div', { class: 'mo-hr' }, b && b.window.length ? windowChip(b) : null, q, how));
  head.classList.add('tight', 'mo-ph');
  if (!b) {
    el.replaceChildren(head, h('section', { class: 'card pad mo-empty', text: m.err ? `Momentum could not be read: ${m.err}` : 'Scoring the last three sessions…' }));
    return;
  }
  if (!b.window.length || !Object.keys(b.stocks).length) {
    el.replaceChildren(head, h('section', { class: 'card pad mo-empty', text: b.note || 'No stock could be scored for this window.' }));
    return;
  }
  const scored = Object.values(b.stocks).filter((r) => r.side);
  const cnt = { all: scored.length, long: 0, short: 0, neutral: 0 };
  scored.forEach((r) => { cnt[r.side]++; });
  const card = h('section', { class: 'card mo-card' });
  const body = h('div', { class: 'mo-body', role: 'table', 'aria-label': 'Momentum by sector, industry and stock' });

  // focus from the stock page: open its sector and industry, open its detail, and bring its line into view
  if (m.focus && b.stocks[m.focus]) {
    const r = b.stocks[m.focus];
    if (m.view === 'tree') { m.open.add('s:' + r.sector); m.open.add('i:' + r.sector + '|' + r.industry); }
    if (m.side !== 'all' && r.side !== m.side) m.side = 'all';
    m.sel = r.sym; m.q = '';
    const sym = r.sym;
    // wait one frame: the page redraw restores the old scroll position right after this runs, and would undo the jump
    later.push(() => requestAnimationFrame(() => {
      const row = el.querySelector(`.mo-s[data-sym="${CSS.escape(sym)}"]`);
      if (row) {
        row.scrollIntoView({ block: 'start' });
        requestAnimationFrame(() => requestAnimationFrame(() => { const top = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--stick-top')) || 0; const y = row.getBoundingClientRect().top; if (y < top + 40) window.scrollBy(0, y - top - 40); }));
      }
    }));
    m.focus = null;
  }
  const saveOpen = () => store.set('mom.open', [...m.open]);

  function paint() {
    const qq = m.q.trim().toLowerCase();
    const okS = (r) => r.side && (m.side === 'all' || r.side === m.side) && (!qq || r.sym.toLowerCase().includes(qq) || String(r.name || '').toLowerCase().includes(qq));
    const tools = h('div', { class: 'mo-tools' },
      seg([{ v: 'all', t: 'All', n: cnt.all }, { v: 'long', t: '▲ Long', n: cnt.long }, { v: 'short', t: '▼ Short', n: cnt.short }, { v: 'neutral', t: '◆ Neutral', n: cnt.neutral }],
        m.side, (x) => { m.side = x; store.set('mom.side', x); paint(); }, 'Side', 'mo-side'),
      seg([{ v: 'tree', t: 'By sector', title: 'Sectors, their industries and their stocks, folded' }, { v: 'list', t: 'All stocks', title: 'Every stock in one list' }],
        m.view, (x) => { m.view = x; store.set('mom.view', x); paint(); }, 'View'),
      h('div', { class: 'grow' }),
      m.view === 'tree' ? h('button', { type: 'button', class: 'btn ghost sm', onclick: () => { const all = Object.keys(b.sectors).map((x) => 's:' + x).concat(Object.keys(b.industries).map((x) => 'i:' + x)); const anyOpen = [...m.open].length > 0; m.open = new Set(anyOpen ? [] : all); saveOpen(); paint(); } },
        [...m.open].length ? 'Fold all' : 'Unfold all') : null);
    // the column headings: each one a button that sorts; the sorted one shows ▼ (high first) or ▲ (low first)
    const pick = (c) => { if (m.sk === c.k) m.sd = -m.sd; else { m.sk = c.k; m.sd = c.dir; } store.set('mom.sk', m.sk); store.set('mom.sd', m.sd); paint(); };
    const colHead = h('div', { class: 'mo-head mo-g', role: 'row' },
      ...COLS(b).map((c) => {
        const on = m.sk === c.k, lab = c.k === 'name' && m.view === 'list' ? c.tl : c.t;
        return h('div', { class: `mo-c ${c.cls || ''}`, role: 'columnheader', 'aria-sort': on ? (m.sd < 0 ? 'descending' : 'ascending') : 'none' },
          h('button', { type: 'button', class: 'mo-sb' + (on ? ' on' : ''), title: `${c.title}. Click to sort${on ? ', again to flip' : ''}.`, onclick: () => pick(c) },
            h('span', { class: 'mo-sl' }, lab, isNum(c.w) ? h('em', { text: String(c.w) }) : null),
            h('i', { class: 'mo-sa', 'aria-hidden': 'true', text: on ? (m.sd < 0 ? '▼' : '▲') : '' })));
      }),
      h('div', { class: 'mo-c', role: 'columnheader' }));
    const fullOf = (r) => { const w = b.weights, sw = sum(F.filter((f) => isNum(r.f && r.f[f]) || isNum(r.pts && r.pts[f])).map((f) => w[f])); return (k) => (sw ? (w[k] * 100) / sw : w[k]); };

    const rowsOut = [];
    const stockRow = (r, depth) => {
      const open = m.sel === r.sym, sc = miniScale(r), full = fullOf(r);
      const row = h('div', { class: `mo-r mo-s mo-g d${depth}${open ? ' open' : ''}`, role: 'row', tabindex: '0', 'data-sym': r.sym, 'aria-expanded': String(open),
        onclick: () => { m.sel = open ? null : r.sym; paint(); },
        onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); m.sel = open ? null : r.sym; paint(); } } },
      h('div', { class: 'mo-c mo-nm' },
        h('span', { class: 'mo-id' }, h('b', { text: r.sym }), r.src === 'eod' ? h('span', { class: 'mo-eod', title: 'No 15-minute scans for this stock: NSE end-of-day data only', text: 'EOD' }) : null),
        h('span', { class: 'mo-co', text: m.view === 'list' ? `${code(r.sector)} · ${r.industry}` : r.name })),
      h('div', { class: 'mo-c' }, (() => { const c = capsule(r.side, r.pwm); hover(c, () => [`${r.sym} · PWM ${r.pwm}`, [{ color: v(SIDE[r.side].c), label: 'Side', value: sideWords(r) }, { label: 'Sum of the factors', value: rawSigned(r.S, 1) }], 'Click the line for the detail behind the score.']); return c; })()),
      ...b.window.map((_, j) => h('div', { class: 'mo-c mo-minic' }, miniDay(r, b, j, sc))),
      h('div', { class: 'mo-c r' }, moveCell(r.move_pct)),
      ...F.map((k) => h('div', { class: 'mo-c c' }, fcell(r.pts[k], full(k), factorTip(k, r, b)))),
      h('div', { class: 'mo-c mo-chev' }, icon(ICON.chevD, 14)));
      rowsOut.push(row);
      if (open) rowsOut.push(detailPanel(r, b, later));
    };
    const groupRow = (kind, key, name, g, depth, open) => {
      const n = g.n, gname = kind === 's' ? name : g.name;
      const label = kind === 's' ? 'PWS' : 'PWI';
      const toggle = () => { if (m.open.has(key)) m.open.delete(key); else m.open.add(key); saveOpen(); paint(); };
      const row = h('div', { class: `mo-r mo-grp mo-g ${kind === 's' ? 'sec' : 'ind'} d${depth}${open ? ' open' : ''}`, role: 'row', tabindex: '0', 'aria-expanded': String(open), onclick: toggle,
        onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } } },
      h('div', { class: 'mo-c mo-nm' },
        h('span', { class: 'mo-tw', 'aria-hidden': 'true' }, icon(open ? ICON.chevD : ICON.chevR, 13)),
        kind === 's' ? h('span', { class: 'code', text: code(name) }) : null,
        h('b', { class: 'mo-gn', text: gname }),
        breadth(g)),
      h('div', { class: 'mo-c' }, (() => { const c = capsule(g.side, g.score, { label }); hover(c, () => [`${gname} · ${label} ${g.score}`, [{ color: v(SIDE[g.side].c), label: 'Side', value: sideWords({ side: g.side, S: g.S, lean: g.lean }) }, { label: 'Average sum', value: rawSigned(g.S, 1) }, { label: 'Average 3-session move', value: pc(g.move_pct) }], `The average of its ${n} scored stock${n === 1 ? '' : 's'}.`]); return c; })()),
      ...b.window.map((_, j) => h('div', { class: 'mo-c mo-dcc' }, dayCell((g.day_chg || [])[j]))),
      h('div', { class: 'mo-c r' }, moveCell(g.move_pct)),
      ...F.map((k) => h('div', { class: 'mo-c c' }, fcell((g.pts || {})[k], b.weights[k], groupFactorTip(k, gname, (g.pts || {})[k], n, b)))),
      h('div', { class: 'mo-c mo-chev' }));
      rowsOut.push(row);
    };

    const byS = sorter(m, false), byG = (nameOf) => sorter(m, true, nameOf);
    const tie = (x, y) => x.sym.localeCompare(y.sym);
    if (m.view === 'list') {
      const list = scored.filter(okS).sort((x, y) => byS(x, y) || tie(x, y));
      list.forEach((r) => stockRow(r, 0));
      if (!list.length) rowsOut.push(h('div', { class: 'mo-none', text: 'No stock matches.' }));
    } else {
      const sg0 = byG((e) => e.__n);
      const secs = Object.entries(b.sectors).map(([k, g]) => ({ ...g, __k: k, __n: k })).sort((x, y) => sg0(x, y) || x.__k.localeCompare(y.__k));
      let shown = 0;
      for (const sg of secs) {
        const sn = sg.__k;
        const vis = sg.members.filter((x) => okS(b.stocks[x]));
        if (!vis.length) continue;
        shown++;
        const sOpen = m.open.has('s:' + sn) || !!qq;
        groupRow('s', 's:' + sn, sn, sg, 0, sOpen);
        if (!sOpen) continue;
        const inds = Object.entries(b.industries).filter(([, g]) => g.sector === sn).map(([k, g]) => ({ ...g, __k: k, __n: g.name }))
          .sort((x, y) => sg0(x, y) || x.__k.localeCompare(y.__k));
        for (const ig of inds) {
          const iv = ig.members.filter((x) => okS(b.stocks[x]));
          if (!iv.length) continue;
          const iOpen = m.open.has('i:' + ig.__k) || !!qq;
          groupRow('i', 'i:' + ig.__k, sn, ig, 1, iOpen);
          if (!iOpen) continue;
          iv.map((x) => b.stocks[x]).sort((x, y) => byS(x, y) || tie(x, y)).forEach((r) => stockRow(r, 2));
        }
      }
      if (!shown) rowsOut.push(h('div', { class: 'mo-none', text: 'No stock matches.' }));
    }
    const foot = [];
    if (b.unscored && b.unscored.length) foot.push(`Not scored (${b.unscored.length}): ${b.unscored.map((x) => `${x} (${b.stocks[x].unscored || 'too little data'})`).join(', ')}.`);
    const eod = scored.filter((r) => r.src === 'eod').length;
    if (eod) foot.push(`${eod} stock${eod === 1 ? ' has' : 's have'} no 15-minute scans and are read from NSE’s end-of-day figures only (marked EOD).`);
    body.replaceChildren(colHead, ...rowsOut, ...(foot.length ? [h('div', { class: 'mo-foot' }, ...foot.map((t) => h('p', { text: t })))] : []));
    card.replaceChildren(tools, body);
    // a fresh paint after the first one draws its own charts
    if (painted) for (const f of later.splice(0)) { try { f(); } catch (e) { console.error(e); } }
  }
  let painted = false;
  m.repaint = paint;
  paint();
  painted = true;
  el.replaceChildren(...[head, m.how ? howPanel(b) : null, card].filter(Boolean));
}

/** The PWM capsule for the stock page. */
export function pwmButton(sym) {
  const b = board(), r = b && b.stocks[sym];
  const el = h('button', { type: 'button', class: 'mo-pwm' + (r && r.side ? ' ' + r.side : ' na'), 'aria-label': r && r.side ? `PWM ${r.pwm}, ${sideWords(r)}` : 'Momentum score' },
    capsule(r ? r.side : null, r ? r.pwm : null, { label: 'PWM', big: true }),
    h('span', { class: 'mo-pwm-t', text: !b ? 'Last 3 sessions…' : r && r.side ? `${sideWords(r)} · ${b.window.length} sessions` : r ? 'Not scored' : 'No momentum score' }));
  if (b && r) {
    hover(el, () => [`${sym} · PWM, the last ${b.window.length} sessions`, [
      r.side ? { color: v(SIDE[r.side].c), label: 'Side', value: sideWords(r) } : null,
      ...F.map((k) => ({ color: isNum(r.f[k]) ? (r.f[k] >= 0 ? v('up') : v('down')) : null, label: F_T[k], value: isNum(r.pts[k]) ? rawSigned(r.pts[k], 1) : 'n/a' }))],
    b.window.map(dS).join(', ')]);
  }
  return el;
}

// Reuse the exact Momentum price charts inside Scan.
export function scanPriceHistory(sym) {
  const b = board(), r = b && b.stocks && b.stocks[sym];
  if (!r) return h('span', { text: b ? 'No price history available.' : 'Loading price history…' });
  const scale = miniScale(r);
  return h('div', { class: 'sbx-price-history' }, ...b.window.map((date, j) =>
    h('div', {}, h('span', { text: date }), miniDay(r, b, j, scale))));
}
