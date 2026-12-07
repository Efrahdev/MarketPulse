// Stocks: the conviction map (Price % against RVOL), the stock detail, and the signal tables.
import {
  state, D, A, cfg, st, val, realOf, isMulti, winPicks, mNow, evCount, idxs, xsNow, present, pill, groupOf, signal, eventCells, evText, evThr, buildType, TYPE_COLOR, hasOV, hasOIK, fmtK, capsule, ocPct,
  section, pageHead, seg, code, arrow, ladder, rvBar, goSector, go, openStock, hooks, store, api,
  h, v, mixc, isNum, fmtSigned, rawSigned, fmtAdapt, fmtPx, fmt, pcs, hhmm, hover, icon, ICON,
} from './core.js';
import { scatter, oiShade, oiRvolChart } from './charts.js';
import { dayChart, rollUp, dailyPair, fmtQty } from './stockcharts.js';
import { pwmButton, board as momBoard } from './momentum.js';
import { scanStock } from './scan.js';
import { LOC_LABEL, LOC_LONG, downloadCSV } from './util.js';
import { VF, vfLabel, viewKey } from './links.js';

export function renderStocks(el, later) {
  const d = D(), a = A(), f = state.stocks, thr = cfg().rvol_active;
  const base = present(a), match = matcher(a), pool = base.filter(match);
  const side = f.side;
  let rows = pool.filter((m) => side === 'all' || m.d[side][a]);
  rows = sortRows(rows, a, side);
  if (!f.sel || !d.stockBy[f.sel] || !d.stockBy[f.sel].pres[a]) f.sel = rows[0]?.sym || base[0]?.sym || null;
  // a tight heading: just the name, with the quick filters beside it while a stock card sits between them and the list
  // (the list carries its own full filter bar, so with no card open the heading needs none)
  const head = pageHead('Stocks', null, f.panel && f.sel ? filterBar(base, pool, a, 'head') : null);
  head.classList.add('tight');
  el.replaceChildren(head);
  // the Conviction Map lives on Pulse now; the stock detail takes the full width here
  const top = h('div', { class: 'stk-top full' });
  const card = f.panel && f.sel ? detailCard(d.stockBy[f.sel], later) : null;
  if (card) top.append(card);
  const table = tableCard(rows, a, side, thr, filterBar(base, pool, a, 'table'));
  el.append(...(card ? [top] : []), table);   // no empty block (and no extra gap) when no card is open
  // where a query from elsewhere lands: one stock on its card, a group of stocks on the table
  const jump = f.jump; f.jump = null;
  // 'card~' (a pick on this page) scrolls smoothly, and only when the card's top is out of easy view
  if (jump) later.push(() => requestAnimationFrame(() => {
    const smooth = jump.endsWith('~'), tgt = jump.startsWith('table') ? table : card || table;
    if (smooth) { const r = tgt.getBoundingClientRect(), hdr = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hdr-h')) || 0; if (r.top >= hdr && r.top < innerHeight * 0.45) return; }
    tgt.scrollIntoView({ block: 'start', behavior: smooth ? 'smooth' : 'auto' });
    // a jump from the top of the page sticks the scan rail as it scrolls, and the stuck rail would cover the card's
    // name: once it has stuck, step back by its height
    if (!smooth) requestAnimationFrame(() => requestAnimationFrame(() => {
      const st = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--stick-top')) || 0, r = tgt.getBoundingClientRect();
      if (r.top < st + 2) window.scrollBy({ top: r.top - st - 8 });
    }));
    if (jump === 'table') { const hd = document.getElementById('all-stocks-h'); if (hd) hd.focus({ preventScroll: true }); }
  }));
}
/** OI pattern filters: the four readings of Screener 2's OI columns, plus this candle's unusual addition or reduction. */
const PAT_FILTERS = [['', 'Any OI pattern'], ['shock', 'Big spike'], ['steady', 'Steady build-up'], ['conv', 'Recent build-up'], ['unw', 'Recent reductions'],
  ['addnow', 'Unusual addition, this candle'], ['rednow', 'Unusual reduction, this candle']];
const TYPES = ['Long build-up', 'Short build-up', 'Short covering', 'Long unwinding'];
function patOn(m, k, a) {
  if (k === 'addnow') return evCount(m, 'add', a) > 0;
  if (k === 'rednow') return evCount(m, 'red', a) > 0;
  const x = m.d['pat_' + k];
  return !!(x && x[a]);
}
function matcher(a) {
  const f = state.stocks, q = f.q.trim().toUpperCase();
  const vf = f.vf && VF[f.vf];
  return (m) => (!f.sector || m.sector === f.sector) && (!f.industry || m.industry === f.industry) && (!f.pat || patOn(m, f.pat, a)) && (!vf || vf.test(m, a))
    && (!f.ty || buildType(val(m, 'price_pct', a), val(m, 'oi_pct', a)) === f.ty) && (!q || m.sym.includes(q) || (m.desc || '').toUpperCase().includes(q));
}
/** One set of filters, shown above the map and again on the table; both edit the same state. */
function filterBar(base, pool, a, where) {
  const f = state.stocks, full = where === 'table';
  const nb = pool.filter((m) => m.d.bull[a]).length, ns = pool.filter((m) => m.d.bear[a]).length;
  const secs = [...new Set(base.map((m) => m.sector))].sort();
  const inds = f.sector ? [...new Set(base.filter((m) => m.sector === f.sector).map((m) => m.industry))].sort() : [];
  const pick = (aria, value, opts, on, extra = {}) => h('select', { class: 'select' + (value ? ' set' : ''), 'aria-label': aria, onchange: (e) => { on(e.target.value); f.showAll = false; if (full) f.jump = 'table~'; hooks.render(); }, ...extra },
    ...opts.map(([v0, t]) => h('option', { value: v0, text: t, selected: v0 === value })));
  const search = h('label', { class: 'search' }, icon(ICON.search, 14), h('input', { type: 'search', placeholder: 'Symbol or name', value: f.q, 'aria-label': 'Search symbol or name', 'data-sk': where,
    oninput: (ev) => { f.q = ev.target.value; clearTimeout(renderStocks.tm); renderStocks.tm = setTimeout(() => { hooks.render(); const i = document.querySelector(`.search input[data-sk="${where}"]`); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 200); } }));
  const any = f.sector || f.industry || f.pat || f.ty || f.q || f.vf;
  return h('div', { class: 'ctrls fbar ' + where },
    seg([{ v: 'bull', t: 'Bullish', n: nb, dot: v('up') }, { v: 'bear', t: 'Bearish', n: ns, dot: v('down') }, { v: 'all', t: 'All stocks', n: pool.length }], f.side,
      (k) => { f.side = k; f.showAll = k === 'all'; f.sort = null; store.set('side', k); if (full) f.jump = 'table~'; hooks.render(); }, 'Signal list', full ? '' : 'lg'),
    pick('Sector filter', f.sector, [['', 'All sectors'], ...secs.map((x) => [x, x])], (x) => { f.sector = x; f.industry = ''; }),
    f.sector || full ? pick('Industry filter', f.industry, [['', f.sector ? 'All industries' : 'Industry: pick a sector'], ...inds.map((x) => [x, x])], (x) => { f.industry = x; }, { disabled: !f.sector }) : null,
    full ? pick('OI pattern filter', f.pat, PAT_FILTERS, (x) => { f.pat = x; }) : null,
    full ? pick('Build-up filter', f.ty, [['', 'Any build-up'], ...TYPES.map((x) => [x, x])], (x) => { f.ty = x; }) : null,
    search,
    any ? h('button', { type: 'button', class: 'linkbtn fclear', onclick: () => { f.sector = ''; f.industry = ''; f.pat = ''; f.ty = ''; f.q = ''; f.vf = ''; f.want = null; if (full) f.jump = 'table~'; hooks.render(); } }, icon(ICON.close, 12), 'Clear filters') : null);
}
function sortRows(rows, a, side) {
  const f = state.stocks;
  if (f.sort) {
    const c = colDefs(a, side).find((x) => x.key === f.sort.key);
    if (c) return [...rows].sort((p, q) => { const va = c.get(p), vb = c.get(q); if (va == null && vb == null) return 0; if (va == null) return 1; if (vb == null) return -1; return (typeof va === 'string' ? va.localeCompare(vb) : va - vb) * f.sort.dir; });
  }
  if (side === 'all') return [...rows].sort((p, q) => (val(q, 'price_pct', a) ?? -1e9) - (val(p, 'price_pct', a) ?? -1e9));
  return [...rows].sort((p, q) => q.d[side][a] - p.d[side][a] || q.d[side + '_streak'][a] - p.d[side + '_streak'][a] || Math.abs(val(q, 'price_pct', a) ?? 0) - Math.abs(val(p, 'price_pct', a) ?? 0));
}

// ---------------------------------------------------------------- conviction map
export function convictionCard(names, later, o = {}) {
  const a = A(), thr = cfg().rvol_active, box = h('div', { class: 'chart-box conv' });
  const pts = names.map((m) => {
    const p = val(m, 'price_pct', a), rv = val(m, 'rvol_pct', a), sg = signal(m, a);
    return { sym: m.sym, x: p, y: rv, cls: sg ? sg.side : 'none', strong: !!(sg && sg.strong), sel: m.sym === state.stocks.sel, m };
  }).filter((p) => isNum(p.x) && isNum(p.y));
  const lab = (cls) => pts.filter((p) => p.cls === cls && p.strong).sort((p, q) => q.y - p.y).slice(0, 4);
  const extreme = [...pts].sort((p, q) => q.y - p.y).slice(0, 2);
  for (const p of [...lab('bull'), ...lab('bear'), ...extreme]) p.label = true;
  const nb = pts.filter((p) => p.cls === 'bull').length, ns = pts.filter((p) => p.cls === 'bear').length;
  const card = section('Conviction map', `Each stock by its move on the day and how busy it is. Top right is up on heavy volume (RVOL above ${thr}), top left is down on heavy volume. Filled dots also pass the VWAP test.`, null, box,
    h('div', { class: 'card-f' }, h('span', { class: 'legend' },
      h('span', { class: 'lk' }, h('i', { class: 'dot', style: { background: v('up') } }), `Bullish ${nb}`),
      h('span', { class: 'lk' }, h('i', { class: 'dot', style: { background: v('down') } }), `Bearish ${ns}`),
      h('span', { class: 'lk' }, h('i', { class: 'dot hollow' }), 'Neither'),
      h('span', { class: 'lk' }, h('i', { class: 'dot ringed' }), 'Strong: beyond yesterday’s high or low'))));
  card.classList.add(o.onPick ? 'conv-card' : 'stk-map');
  later.push(() => scatter(box, { points: pts, threshold: thr, height: o.height || 360,
    onPick: o.onPick || ((sym) => openStock(sym)),
    tip: (p) => [`${p.sym} · ${p.m.sector}`, [{ label: 'Price %', value: fmtPx(p.x) }, { label: 'O→C', value: fmtPx(ocPct(p.m, a)) }, { label: 'RVOL', value: fmt(p.y, 0) }, { label: 'location', value: p.m.d.loc[a] == null ? '–' : LOC_LABEL[p.m.d.loc[a]] },
      { label: 'signal', value: p.cls === 'none' ? 'none' : signal(p.m, a).text }], 'Click to open its stock card.'] }));
  return card;
}

// ---------------------------------------------------------------- the stock card: one stock, every angle
const PAT_DEF = { shock_min: 200, shock_max_bars: 2, steady_min_bars: 3, steady_min_share: 0.3, window_candles: 4, window_min_bars: 2 };
const PAT_NAME = { shock: 'Big spike', steady: 'Steady build-up', conv: 'Recent build-up', unw: 'Recent reductions' };
const TYPE_TINT = { 'Long build-up': mixc('up', 17), 'Short build-up': mixc('down', 17), 'Short covering': mixc('up', 8), 'Long unwinding': mixc('down', 8) };
const LOC_WORDS = ['at or below yesterday’s low', 'inside yesterday’s range, below its VWAP', 'inside yesterday’s range, above its VWAP', 'above yesterday’s high'];
const pats = () => ({ ...PAT_DEF, ...(cfg().oi_patterns || {}) });
const pctOf = (q) => `${Math.round(q)}%`;
const ord = (n) => { const sf = ['th', 'st', 'nd', 'rd'], r = n % 100; return n + (sf[(r - 20) % 10] || sf[r] || sf[0]); };
/** Start time (TradingView label) of candle i, 0-based. */
const candleAt = (i) => hhmm(D().open + i * D().tf);
const patOnAt = (m, k, t) => !!(m.d['pat_' + k] && m.d['pat_' + k][t]);

/** Build-up type at every scan up to a, the type now, and the scan where the current run began. */
function typeRun(m, a) {
  const hist = [];
  for (let t = 0; t <= a; t++) hist.push(m.pres[t] ? buildType(val(m, 'price_pct', t), val(m, 'oi_pct', t)) : null);
  const now = hist[a];
  let t0 = a;
  if (now) while (t0 > 0 && hist[t0 - 1] === now) t0--;
  return { hist, now, from: t0, n: a - t0 + 1, since: now ? D().scans[t0].label : null, before: now && t0 > 0 ? hist[t0 - 1] : null };
}
/** 'in the 14:15 candle' when the previous scan was the candle before, else 'since the 13:45 candle'. */
function stepWords(a) {
  const c = D().scans[a];
  if (isMulti()) return `over the ${a + 1} picked candles`;
  if (!c || c.i < 1) return null; // per-candle change is always against the stored previous scan
  return c.candles - c.prevCandles === 1 ? `in the ${c.label} candle` : `since the ${c.prevLabel} candle`;
}
/** Up to two active OI patterns, strongest evidence first. */
function activePats(m, a) { return ['shock', 'steady', 'conv', 'unw'].filter((k) => patOnAt(m, k, a)); }

/** The plain-English read at the top of the card: the move, then the positioning. */
function readLine(m, a, run, ea) {
  const p = val(m, 'price_pct', a), rv = val(m, 'rvol_pct', a), l = m.d.loc[a], P = pats();
  let s1 = !isNum(p) ? 'No price reading in this scan' : p === 0 ? 'Flat on the day' : `${p > 0 ? 'Up' : 'Down'} ${Math.abs(p).toFixed(1)}% on the day`;
  const oc = ocPct(m, a);
  if (isNum(oc)) s1 += ` (${oc > 0 ? 'up' : oc < 0 ? 'down' : 'flat'} ${Math.abs(oc).toFixed(1)}% from the open)`;
  if (l != null) s1 += `, ${LOC_WORDS[l]}`;
  if (isNum(rv)) s1 += `, on ${(rv / 100).toFixed(1)}× its usual volume`;
  const parts = activePats(m, a).map((k) => {
    if (k === 'shock') return `one big OI spike, ${pctOf(ea.peak)} of its average at ${candleAt(ea.peakAt)}`;
    if (k === 'steady') return `OI added above its average in ${ea.total} of ${ea.den} candles`;
    if (k === 'conv') return `${m.d.win_dadd[a]} above-average additions in the last ${P.window_candles} candles`;
    return `${m.d.win_dred[a]} above-average reductions in the last ${P.window_candles} candles`;
  }).slice(0, 2);
  const s2 = (run.now ? `${run.now} since ${run.since}` : 'No build-up type: price or OI is flat') + (parts.length ? `; ${parts.join(', and ')}` : '; no OI pattern now');
  return h('p', { class: 'det-read' }, h('span', { text: s1 + '. ' }), h('span', { class: 'b', text: s2 + '.' }));
}

/** Price, net OI and RVOL against the industry and sector medians, the rank in the sector,
 * and a strip with every stock of the sector so the position is seen, not read. */
function groupBlock(m, a) {
  if (m.klass === 'unmapped') return null;
  const sx = st(groupOf(m, 'sector'), a), ix = st(groupOf(m, 'industry'), a), thr = cfg().rvol_active;
  const peers = present(a).filter((q) => q.sector === m.sector);
  const nInd = peers.filter((q) => q.industry === m.industry).length;
  const rows = [
    { label: 'Price %', key: 'price_pct', med: 'med', f: (x) => fmtPx(x), hue: (x) => (x >= 0 ? 'up' : 'down'), ref: 0 },
    { label: 'O→C %', key: 'oc', get: (q) => ocPct(q, a), med: 'oc_med', f: (x) => fmtPx(x), hue: (x) => (x >= 0 ? 'up' : 'down'), ref: 0 },
    { label: 'Net OI %', key: 'oi_pct', med: 'oi_med', f: (x) => fmtSigned(x, 2, '%'), hue: (x) => (x >= 0 ? 'oiadd' : 'oired'), ref: 0 },
    { label: 'RVOL', key: 'rvol_pct', med: 'rvol_med', f: (x) => fmt(x, 0), hue: () => 'rvol', ref: thr },
  ];
  const head = h('div', { class: 'gb-r gb-head' }, h('span'), h('span', { class: 'r' }, h('span', { class: 'gb-wide', text: m.sym }), h('span', { class: 'gb-narrow', text: 'Stock' })),
    h('span', { class: 'r', text: `Industry (${nInd})` }), h('span', { class: 'r', text: `Sector (${peers.length})` }), h('span', { class: 'r', text: 'Rank in sector' }),
    h('span', { class: 'gb-sh', text: `Where it sits among the ${peers.length} ${code(m.sector)} stocks` }));
  const body = rows.map((r) => {
    const get = r.get || ((q) => val(q, r.key, a));
    const me = get(m), im = ix[r.med], sm = sx[r.med];
    const vals = peers.map((q) => [q, get(q)]).filter((x) => isNum(x[1]));
    const rank = isNum(me) ? [...vals].sort((p, q) => q[1] - p[1]).findIndex((x) => x[0] === m) + 1 : 0;
    const all = [...vals.map((x) => x[1]), r.ref, sm].filter(isNum);
    let lo = Math.min(...all), hi = Math.max(...all);
    if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.06; lo -= pad; hi += pad;
    const L = (x) => `${((100 * (x - lo)) / (hi - lo)).toFixed(2)}%`;
    const strip = h('span', { class: 'gb-strip' },
      h('i', { class: 'gb-ref', style: { left: L(r.ref) }, title: r.key === 'rvol_pct' ? `${thr} = usual volume` : 'zero' }),
      ...vals.filter((x) => x[0] !== m).map(([q, x]) => h('i', { class: 'gb-dot' + (q.industry === m.industry ? ' ind' : ''), style: { left: L(x) }, title: `${q.sym} ${r.f(x)}` })),
      isNum(sm) ? h('i', { class: 'gb-med', style: { left: L(sm) }, title: `Sector median ${r.f(sm)}` }) : null,
      isNum(me) ? h('i', { class: 'gb-me', style: { left: L(me), background: v(r.hue(me)) }, title: `${m.sym} ${r.f(me)}` }) : null);
    const thinI = nInd < cfg().thin_group_n;
    return h('div', { class: 'gb-r' }, h('span', { class: 'gb-l', text: r.label }),
      h('b', { class: 'r', text: isNum(me) ? r.f(me) : '–' }),
      h('span', { class: 'r' + (thinI ? ' muted' : ''), title: thinI ? 'Thin industry: too few names for a steady median' : '', text: isNum(im) ? r.f(im) : '–' }),
      h('span', { class: 'r', text: isNum(sm) ? r.f(sm) : '–' }),
      h('span', { class: 'r gb-rk' }, rank ? h('b', { text: ord(rank) }) : '–', rank ? h('span', { text: ` of ${vals.length}` }) : null),
      strip);
  });
  return h('div', { class: 'dblock' },
    h('div', { class: 'dblock-h' }, h('h3', { class: 'eyebrow', text: 'Against its group' }),
      h('span', { class: 'gb-key' }, h('span', {}, h('i', { class: 'gb-me k' }), m.sym), h('span', {}, h('i', { class: 'gb-med k' }), 'sector median'),
        h('span', {}, h('i', { class: 'gb-dot ind k' }), 'same industry'), h('span', {}, h('i', { class: 'gb-dot k' }), `other ${code(m.sector)}`))),
    h('div', { class: 'gb' }, head, ...body));
}

/** What happened to this stock today, in time order: signals, yesterday's levels, build-up type, volume and OI. */
function stockMoments(m, a, ea, er) {
  const d = D(), thr = cfg().rvol_active, out = [];
  const at = (t, text, color) => out.push({ t, at: d.scans[t].start ?? d.open, time: d.scans[t].label, text, color });
  const atCandle = (i, text, color) => { const t = d.scans.findIndex((x, u) => u <= a && x.candles === i + 1); out.push({ t: t >= 0 ? t : null, at: d.open + i * d.tf, time: candleAt(i), text, color }); };
  const t0 = m.pres.findIndex((q, t) => q && t <= a);
  if (t0 < 0) return out;
  const ty = (t) => buildType(val(m, 'price_pct', t), val(m, 'oi_pct', t));
  const l0 = m.d.loc[t0], ty0 = ty(t0);
  at(t0, `First reading: ${[ty0, l0 == null ? null : LOC_WORDS[l0]].filter(Boolean).join(', ') || 'no type yet'}`, ty0 ? TYPE_COLOR[ty0] : v('ink3'));
  let busy = isNum(val(m, 'rvol_pct', t0)) && val(m, 'rvol_pct', t0) > thr;
  const seen = {};
  for (let t = t0 + 1; t <= a; t++) {
    if (!m.pres[t] || !m.pres[t - 1]) continue;
    const b0 = m.d.bull[t - 1], b1 = m.d.bull[t], s0 = m.d.bear[t - 1], s1 = m.d.bear[t];
    if (b1 && !b0) at(t, `Turned Bullish${b1 === 2 ? ', Strong' : ''}`, v('up'));
    else if (b0 && !b1) at(t, 'Bullish signal dropped', v('ink3'));
    if (s1 && !s0) at(t, `Turned Bearish${s1 === 2 ? ', Strong' : ''}`, v('down'));
    else if (s0 && !s1) at(t, 'Bearish signal dropped', v('ink3'));
    const p0 = m.d.loc[t - 1], p1 = m.d.loc[t];
    if (p0 != null && p1 != null && p0 !== p1) {
      if (p1 === 3) at(t, 'Broke above yesterday’s high', v('up'));
      else if (p1 === 0) at(t, 'Broke below yesterday’s low', v('down'));
      else if (p1 === 2) at(t, p0 < 2 ? 'Crossed above yesterday’s VWAP' : 'Fell back below yesterday’s high', p0 < 2 ? v('up') : v('down'));
      else at(t, p0 > 1 ? (p0 === 3 ? 'Fell from above yesterday’s high to below its VWAP' : 'Slipped below yesterday’s VWAP') : 'Back above yesterday’s low', p0 > 1 ? v('down') : v('up'));
    }
    const y0 = ty(t - 1), y1 = ty(t);
    if (y1 && y1 !== y0) at(t, `Turned ${y1}`, TYPE_COLOR[y1]);
    const rv = val(m, 'rvol_pct', t);
    if (!busy && isNum(rv) && rv > thr) { busy = true; at(t, `Volume turned busy: RVOL ${Math.round(rv)}`, v('rvol')); }
    for (const [k, text, hue] of [['steady', 'Steady OI build-up confirmed', 'oiadd'], ['shock', 'One big OI shock', 'oiadd'], ['conv', 'Building now: recent OI additions', 'oiadd'], ['unw', 'Cutting now: recent OI reductions', 'oired']]) {
      const on = patOnAt(m, k, t), was = patOnAt(m, k, t - 1);
      if (on && !was && (k === 'conv' || k === 'unw' || !seen[k])) { seen[k] = 1; at(t, text, v(hue)); }
    }
    if (patOnAt(m, 'steady', t - 1) && !patOnAt(m, 'steady', t)) at(t, `Steady OI build-up faded: qualifying candles fell below ${Math.round(pats().steady_min_share * 100)}% of the day`, v('ink3'));
  }
  const first = ea.cells.findIndex((x) => isNum(x) && x > ea.thr);
  if (first >= 0) atCandle(first, `First unusual OI addition: ${pctOf(ea.cells[first])} of its average`, v('oiadd'));
  if (isNum(ea.peak) && ea.peak > ea.thr && ea.peakAt >= 0 && ea.peakAt !== first) atCandle(ea.peakAt, `Largest OI addition: ${pctOf(ea.peak)} of its average`, v('oiadd'));
  if (isNum(er.peak) && er.peak > er.thr && er.peakAt >= 0) atCandle(er.peakAt, `Largest OI reduction: ${pctOf(er.peak)} of its average`, v('oired'));
  out.sort((p, q) => p.at - q.at || (p.t ?? 0) - (q.t ?? 0));
  return out.length > 9 ? [out[0], ...out.slice(-8)] : out;
}

/** Build-up type through the day (one square per scan) and the key moments list. */
function storyBlock(m, a, run, ea, er) {
  const d = D(), moms = stockMoments(m, a, ea, er);
  const sq = h('div', { class: 'ty-run', role: 'img', 'aria-label': `Build-up type at each scan: ${run.hist.map((x) => x || 'none').join(', ')}` },
    ...run.hist.map((x, t) => h('i', { class: t === a ? 'now' : '', style: x ? { background: TYPE_COLOR[x] } : { background: 'transparent', borderColor: v('line2') }, title: `${d.scans[t].range} · ${x || 'no type'}` })));
  const typeNow = h('div', { class: 'ty-now' },
    run.now ? h('span', { class: 'ty-tag', style: { background: TYPE_TINT[run.now] } }, h('i', { style: { background: TYPE_COLOR[run.now] } }), run.now) : h('span', { class: 'muted', text: 'No build-up type now: price or OI is flat' }),
    run.now ? h('span', { class: 'ty-since', text: `since ${run.since}${run.n > 1 ? ` · held ${run.n} scans` : ' · new this scan'}${run.before ? ` · was ${run.before}` : ''}` }) : null);
  const list = h('ol', { class: 'kmoms' }, ...moms.map((x) => h('li', {},
    x.t != null && x.t !== a
      ? h('a', { href: '#', class: 'km-t', title: `See the day as it was at the ${x.time} candle`, onclick: (e) => { e.preventDefault(); hooks.setAsof(realOf(x.t)); } }, x.time)
      : h('span', { class: 'km-t now', text: x.time }),
    h('i', { class: 'km-d', style: { background: x.color } }),
    h('span', { class: 'km-x', text: x.text }))));
  return [
    h('div', { class: 'dblock' }, h('h3', { class: 'eyebrow', text: 'Build-up type through the day' }), typeNow,
      h('div', { class: 'ty-w' }, sq, h('div', { class: 'ty-ax' }, h('span', { text: d.scans[0].label }), a > 0 ? h('span', { text: d.scans[a].label }) : null)),
      h('div', { class: 'ty-key' }, ...TYPES.map((x) => h('span', {}, h('i', { style: { background: TYPE_COLOR[x] } }), x))),
      h('p', { class: 'muted small', text: 'Price % on the day with net OI % against the previous session, one square per scan.' })),
    h('div', { class: 'dblock' }, h('h3', { class: 'eyebrow', text: winPicks() ? 'Key moments in the picked candles' : 'Key moments today' }),
      moms.length ? list : h('p', { class: 'muted small', text: 'Nothing has changed since the first reading.' }),
      moms.some((x) => x.t != null && x.t !== a) ? h('p', { class: 'muted small', text: 'Click a time to see the day as it was then.' }) : null)];
}

// ---------------------------------------------------------------- the last 20 sessions (NSE end of day)
// /api/daily: one row per session up to the day in view, each with its 20-session average. Cached per stock and day.
const dailyCache = new Map();
function dailyData(sym, date) {
  const key = `${sym}|${date}`;
  if (!dailyCache.has(key)) dailyCache.set(key, api(`/api/daily?sym=${encodeURIComponent(sym)}&date=${encodeURIComponent(date || '')}`).catch((e) => { dailyCache.delete(key); throw e; }));
  return dailyCache.get(key);
}
// ---------------------------------------------------------------- the OIC on the intraday chart
// /api/oic (sdash/oic.py through momentum.stock_oic): one developing OIC over the 3 sessions before the day and the day
// itself (the Momentum window, so the day opens at the board's OIC), with its state after every step. Cached per stock,
// day and data version (a new scan brings a new version).
const oicCache = new Map();
function oicData(sym, date) {
  const key = `${sym}|${date}|${state.version}`;
  if (!oicCache.has(key)) {
    if (oicCache.size > 40) oicCache.clear();
    oicCache.set(key, api(`/api/oic?sym=${encodeURIComponent(sym)}&date=${encodeURIComponent(date || '')}`).catch((e) => { oicCache.delete(key); throw e; }));
  }
  return oicCache.get(key);
}
// /api/oic_daily: the OIC at each of the last 20 sessions (the 3 sessions ending with it) for the 20-session price chart
const oicDayCache = new Map();
function oicDaily(sym, date) {
  const key = `${sym}|${date}|${state.version}`;
  if (!oicDayCache.has(key)) {
    if (oicDayCache.size > 40) oicDayCache.clear();
    oicDayCache.set(key, api(`/api/oic_daily?sym=${encodeURIComponent(sym)}&date=${encodeURIComponent(date || '')}`).catch((e) => { oicDayCache.delete(key); throw e; }));
  }
  return oicDayCache.get(key);
}
/** The OIC as it stood at the picked candle, for the intraday chart: the line's steps (the day's start, then each candle
 * where it moved) and its value now. n15 = the 15-minute candles complete by then; each 15-minute candle k lands on the
 * chart's slot for its last part (tf = the chart's candle size); prices become % against yesterday's close (pc). Null
 * when the stock has no OIC by then: the chart then simply has no OIC line. */
function oicLayer(j, tf, n15, pc) {
  if (!j || !j.found) return null;
  const steps = (j.steps || []).filter((x) => x.k <= n15 && isNum(x.oic));
  const now = steps[steps.length - 1];
  if (!now || !isNum(pc(now.oic))) return null;
  const slotOf = (k) => Math.round((k * 15) / tf) - 1;
  return { steps: steps.map((x) => ({ i: x.k ? slotOf(x.k) : -1, pct: pc(x.oic), p: x.oic })), now: { p: now.oic, pct: pc(now.oic) } };
}
const pxS = (x) => (isNum(x) ? x.toLocaleString('en-IN', { minimumFractionDigits: Math.abs(x) >= 1000 ? 1 : 2, maximumFractionDigits: Math.abs(x) >= 1000 ? 1 : 2 }) : '–');

function detailCard(m, later) {
  const d = D(), a = A(), thr = cfg().rvol_active, thrE = evThr();
  const sg = signal(m, a), rv = val(m, 'rvol_pct', a), oi = val(m, 'oi_pct', a), p = val(m, 'price_pct', a), l = m.d.loc[a];
  const ea = eventCells(m, 'add', a), er = eventCells(m, 'red', a), run = typeRun(m, a), step = stepWords(a), oikOn = hasOIK(a);
  const xs = m.m.day_open || []; let op = null;
  for (let t = a; t >= 0 && op == null; t--) if (isNum(xs[t])) op = xs[t];
  const cl = val(m, 'close', a), oc = ocPct(m, a);
  const pctTxt = (x) => (isNum(x) ? `${Math.round(x) < 0 ? '−' : ''}${Math.abs(Math.round(x))}%` : 'n/a');
  // a headline tile: label, value, one quiet line
  const kpi = (area, label, main, sub, title) => h('div', { class: `bx kpi ${area}`, title: title || null },
    h('span', { class: 'bx-l', text: label }), h('span', { class: 'bx-v' }, ...[].concat(main)), sub ? h('span', { class: 'bx-s', text: sub }) : null);
  const tone = (x, up = 'c-up', dn = 'c-down') => (!isNum(x) ? 'muted' : x > 0 ? up : x < 0 ? dn : '');
  const nowRow = (label, ev, hue) => {
    const x = ev.now, hot = isNum(x) && x > thrE;
    return h('span', { class: 'bx-now' }, h('i', { style: { background: isNum(x) && x > 0 ? oiShade(hue, x, pats().shock_min) : v('line2') } }), h('span', { class: 'bx-nl', text: label }),
      h('b', { class: hot ? 'hot' : isNum(x) && x > 0 ? '' : 'muted', text: pctTxt(x) }));
  };
  // ---- left: six small tiles (price, open to close with where it sits against yesterday, net OI; RVOL, this
  // candle's ΔOI, steady build-up), then the key moments
  const tiles = [
    kpi('k-p', 'Price %', [h('span', { class: tone(p), text: fmtPx(p) }), arrow(p)], mNow(m, 'dprice', a) != null && step ? `${rawSigned(mNow(m, 'dprice', a), 1)} pts ${step}` : 'vs previous close'),
    h('div', { class: 'bx kpi k-o' }, h('span', { class: 'bx-l', text: 'Open → close' }),
      h('span', { class: 'bx-v' }, h('span', { class: tone(oc), text: isNum(oc) ? fmtPx(oc) : '–' }), pdLoc(m, a)),
      h('span', { class: 'bx-s', text: isNum(oc) ? `open ${fmt(op, 2)} · close ${fmt(cl, 1)}` : 'needs today’s open (column 17)', title: l == null ? null : LOC_WORDS[l] })),
    kpi('k-n', 'Net OI', h('span', { class: tone(oi, 'c-add', 'c-red'), text: fmtSigned(oi, 2, '%') }), mNow(m, 'doi', a) != null && step ? `${fmtAdapt(mNow(m, 'doi', a))} pts ${step}` : 'vs the previous session'),
    kpi('k-r', 'RVOL', [h('span', { class: 'c-rvol', text: fmt(rv, 0) }), isNum(rv) ? h('span', { class: 'of', text: `${(rv / 100).toFixed(1)}×` }) : null], !isNum(rv) ? '' : rv > thr ? 'busier than usual for this time' : 'at or below usual volume'),
  ];
  // ΔOI on this candle: the change in shares (Screener 2's ΔOI column, in thousands) and each side against its own average
  const dk = oikOn ? val(m, 'doi_k', a) : null;
  tiles.push(h('div', { class: 'bx kpi k-c' }, h('span', { class: 'bx-l', text: isMulti() ? 'ΔOI, latest picked candle' : 'ΔOI this candle' }),
    oikOn ? h('span', { class: 'bx-v' }, h('span', { class: !isNum(dk) ? 'muted' : dk > 0 ? 'c-add' : dk < 0 ? 'c-red' : '', text: isNum(dk) ? fmtQty(dk * 1000, true) : 'n/a' })) : null,
    h('span', { class: 'bx-nows' }, nowRow('added', ea, 'oiadd'), nowRow('reduced', er, 'oired')),
    h('span', { class: 'bx-s', text: oikOn && !isNum(dk) ? 'ΔOI not valid in this scan · % of each one’s own average' : '% of each one’s own average' })));
  // steady build-up: candles that added OI above their own average, out of the candles read so far
  const stOn = patOnAt(m, 'steady', a), k0 = ea.total ?? 0, den = ea.den || 0, P0 = pats();
  const stTile = h('div', { class: 'bx kpi k-s' + (stOn ? ' on' : '') },
    h('span', { class: 'bx-l' }, 'Steady build-up', h('span', { class: 'st-yn' + (stOn ? ' on' : ''), text: stOn ? 'Yes' : 'No' })),
    h('span', { class: 'bx-v' }, h('span', { text: den ? `${k0}/${den}` : '–' }), den ? h('span', { class: 'of', text: pcs(k0, den) }) : null),
    h('span', { class: 'bx-s', text: 'candles that added OI above their average' }));
  hover(stTile, () => [`Steady build-up: ${stOn ? 'yes' : 'not now'}`, [],
    `${k0} of ${den} candles added OI above their own average. It counts as steady from ${P0.steady_min_bars} such candles that are also at least ${Math.round(P0.steady_min_share * 100)}% of the candles read.`]);
  tiles.push(stTile);
  // ---- right: Intraday (candles, RVOL and OI columns), then the last 20 sessions in two charts with one crosshair.
  // Small knobs on each chart, remembered in this browser (store 'sc.*').
  const K = d.scans[a].candles, at = new Array(K).fill(null), n15 = Math.floor((K * d.tf) / 15);
  for (let t = 0; t <= a; t++) { const N = d.scans[t].candles; if (m.pres[t] && N >= 1 && N <= K) at[N - 1] = t; }
  const per = (key) => at.map((t) => (t == null ? null : val(m, key, t)));
  // OI bars: Screener 2's own reading, or, where it left the cell blank (ΔOI "not valid": the thin next month had no
  // OI print in that candle), the rebuilt one from /api/day (add_fill / red_fill, the strategy's effective ΔOI).
  // A rebuilt bar is drawn lighter and says so in the tooltip; a candle with no scan stays a faint outline.
  const fillOf = (cells, key) => {
    const xs = m.d[key] || [], out = cells.slice(), rb = cells.map(() => false);
    at.forEach((t, i) => { if (t != null && out[i] == null && isNum(xs[t])) { out[i] = xs[t]; rb[i] = true; } });
    return [out, rb];
  };
  const [addC, addR] = fillOf(ea.cells, 'add_fill'), [redC, redR] = fillOf(er.cells, 'red_fill');
  const nRebuilt = addR.filter(Boolean).length;
  const noScan = at.filter((t) => t == null).length, notValid = addC.filter((x, i) => x == null && at[i] != null).length;
  // prices as % against yesterday's close, as the chart has always read
  const pdc = val(m, 'pd_close', a), base = isNum(pdc) && pdc > 0 ? pdc : isNum(cl) && isNum(p) ? cl / (1 + p / 100) : null;
  const pc = (x) => (isNum(x) && base ? 100 * (x / base - 1) : null);
  // only yesterday's high, low and VWAP on the price pane (the open line left with the 30 Nov 2026 polish)
  const levels = [['PDH', 'pd_high'], ['PDL', 'pd_low'], ['PDV', 'pd_vwap']].map(([tag, key]) => ({ tag, pct: pc(val(m, key, a)) }));
  // candles: Screener 2 v2.10 exports each candle's open (column 45); before that the open is estimated as the previous
  // candle's close (the first candle opens at the day's open, which is exact). High and low come from columns 18 and 19.
  const hiS = per('candle_high'), loS = per('candle_low'), clS = per('close'), opS = per('candle_open');
  let nEst = 0;
  const cand = clS.map((c0, i) => {
    if (![c0, hiS[i], loS[i]].every(isNum)) return null;
    let o0 = null, est = false;
    if (isNum(opS[i])) o0 = opS[i];
    else if (i === 0 && isNum(op)) o0 = op;
    else if (isNum(clS[i - 1])) { o0 = clS[i - 1]; est = true; nEst++; }
    const lo0 = Math.min(loS[i], hiS[i]), hi0 = Math.max(loS[i], hiS[i]), cc = Math.min(hi0, Math.max(lo0, c0));
    return { o: isNum(o0) ? pc(Math.min(hi0, Math.max(lo0, o0))) : null, h: pc(hi0), l: pc(lo0), c: pc(cc), est };
  });
  // The intraday chart has two switches only (30 Nov 2026, Arhaan): Candles/Line and 5m/15m. It shows price and OI bars
  // only; RVOL lives in the OI vs RVOL pop-out (the old sc.rvMode and sc.oiMode settings are simply no longer read).
  const pick = (key, ok, fb) => { const x = store.get(key, fb); return ok.includes(x) ? x : fb; };
  const pref = { dayMode: pick('sc.dayMode', ['candle', 'line'], 'candle'), dayTf: store.get('sc.dayTf', d.tf),
    pxMode: pick('sc.pxMode', ['candle', 'line'], 'candle'), dlvAvg: store.get('sc.dlvAvg', true), pxAvg: store.get('sc.pxAvg', true) };
  // a knob: a tiny segmented control, with an optional quiet name in front; each option is [value, label, disabled reason or null]
  const knob = (name, key, opts, redraw, tagName) => {
    const wrap = h('span', { class: 'knob', role: 'group', 'aria-label': name });
    const paint = () => wrap.replaceChildren(...(tagName ? [h('em', { class: 'kn-l', 'aria-hidden': 'true', text: tagName })] : []), ...opts.map(([val0, lab, off]) => h('button', {
      type: 'button', class: 'kb' + (pref[key] === val0 ? ' on' : ''), disabled: off ? true : null, title: off || `${name}: ${lab}`, 'aria-pressed': String(pref[key] === val0),
      onclick: () => { if (off || pref[key] === val0) return; pref[key] = val0; store.set('sc.' + key, val0); paint(); redraw(); } }, lab)));
    paint();
    return wrap;
  };
  const tfOpts = d.tf === 5 ? [[5, '5m', null], [15, '15m', null]]
    : d.tf === 15 ? [[5, '5m', 'Today’s scans are 15-minute candles. 5-minute candles need 5-minute uploads.'], [15, '15m', null]] : [[d.tf, `${d.tf}m`, null]];
  if (!tfOpts.some((x) => x[0] === pref.dayTf && !x[2])) pref.dayTf = d.tf;
  const big = pats().shock_min, cA = h('div', { class: 'bx-chart' });
  // the OIC (1 Dec 2026, Arhaan): only its line and price tag on the chart, nothing beside the title
  let oicJ = null;
  // OI vs RVOL (30 Nov 2026, Arhaan): hidden by default; a small button pops out a white card over the OI pane with
  // the net OI % (black) and RVOL (purple) as two lines through the day, so the two trends can be read together
  const orvC = h('div', { class: 'orv-c' });
  let dayO = null, orvBtn = null;
  const closeOrv = () => { orv.hidden = true; orvBtn?.setAttribute('aria-expanded', 'false'); orvBtn?.classList.remove('on'); document.removeEventListener('keydown', orvEsc, true); };
  const orvEsc = (e) => { if (e.key === 'Escape') { closeOrv(); orvBtn?.focus(); } };
  const orv = h('div', { class: 'orv-pop mp-light', role: 'dialog', 'aria-label': 'Net OI against RVOL through the day', hidden: true },
    h('div', { class: 'orv-h' },
      h('b', { class: 'orv-t', text: 'OI vs RVOL' }),
      h('span', { class: 'orv-k' }, h('i', { class: 'oi' }), 'Net OI %'),
      h('span', { class: 'orv-k' }, h('i', { class: 'rv' }), d.tf === 5 ? 'RVOL (vs ~5 days)' : 'RVOL'),
      h('button', { type: 'button', class: 'ipop-b orv-x', title: 'Close', 'aria-label': 'Close OI vs RVOL', onclick: () => { closeOrv(); orvBtn?.focus(); } }, icon(ICON.close, 13))),
    orvC);
  const drawOrv = () => {
    if (orv.hidden || !dayO) return;
    oiRvolChart(orvC, { K: dayO.K, open: dayO.open, close: dayO.close, tf: dayO.tf, oi: dayO.net, rvol: dayO.rvolAll, thr, height: 104 });
  };
  // what the hover card shows beside the scans (1 Dec 2026, Arhaan): the Scan score and its place in the sector, the
  // PWM score, and the latest delivery % against its 20 and 50-session averages (read when the pointer moves, so data
  // that arrives later shows on the next hover)
  const dShortS = (x) => new Date(x + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  const hoverExtra = () => {
    const sc = scanStock(m.sym), mb = momBoard(), mp = mb && mb.stocks ? mb.stocks[m.sym] : null;
    const pwm = mp ? { pwm: mp.pwm, side: mp.side } : sc && sc.score !== undefined && (sc.pwm != null || sc.side) ? { pwm: sc.pwm, side: sc.side } : mb ? { pwm: null, side: null } : null;
    const last = daily && daily.days && daily.days.length ? daily.days[daily.days.length - 1] : null;
    const dlv = daily ? (last ? { date: last.date, label: last.date === d.date ? 'today' : dShortS(last.date), dp: last.dp, dp20: last.dp_ma, dp50: last.dp_ma50 } : { label: 'none', dp: null }) : null;
    return { scan: sc, pwm, dlv };
  };
  const drawDay = () => {
    if (d.scans[a].eod) {
      cA.replaceChildren(h('div', { class: 'muted small', text: 'No Zerodha intraday candles for this session.' }));
      return;
    }
    const rvAll = per('rvol_pct');
    let o = { K, open: d.open, close: d.close, tf: d.tf, mode: pref.dayMode, price: per('price_pct'), cand, add: addC, red: redC,
      addR, redR, vol: per('volume'), rvDays: d.tf === 5 ? 5 : null,
      thr: thrE, big, levels, rvolAll: rvAll, rvThr: thr, net: per('oi_pct'), base, extra: hoverExtra };
    if (d.tf === 5 && pref.dayTf === 15) o = rollUp(o, 3);
    o.oic = oicLayer(oicJ, o.tf, n15, pc);
    dayO = o;
    dayChart(cA, o);
    drawOrv();
  };
  orvBtn = h('button', { type: 'button', class: 'ipop-b orv-b', title: 'OI vs RVOL: pop out the two trends', 'aria-label': 'Pop out OI versus RVOL', 'aria-expanded': 'false', disabled: !!d.scans[a].eod,
    onclick: () => {
      if (!orv.hidden) { closeOrv(); return; }
      orv.hidden = false; orvBtn.setAttribute('aria-expanded', 'true'); orvBtn.classList.add('on');
      document.addEventListener('keydown', orvEsc, true);
      drawOrv();
    } }, icon('M1.5 11.5C4 11.5 5 4.5 8 4.5s4 5 6.5 5M1.5 5c2.5 0 3.5 6.5 6.5 6.5S12 6 14.5 6', 15));
  // swatches for the ⓘ keys
  const lineKey = (hue, dash) => h('i', { class: 'ik ln' + (dash ? ' dotted' : ''), style: { '--c': hue } });
  const barKey = (hue) => h('i', { class: 'ik', style: { background: hue } });
  const ramp = (hue) => h('span', { class: 'ik rp', 'aria-hidden': 'true' }, ...[26, 48, 72, 100].map((q) => h('i', { style: { background: q === 100 ? v(hue) : mixc(hue, q) } })));
  const candKey = () => h('span', { class: 'ik cd', 'aria-hidden': 'true' }, h('i', { style: { background: v('cup') } }), h('i', { style: { background: v('cdn') } }));
  // ⓘ: a small button that opens the chart's key; a click outside it or Esc closes it
  const info = (title, rows) => {
    const wrap = h('span', { class: 'ipop' });
    const pop = h('div', { class: 'ipop-p', role: 'dialog', 'aria-label': `${title}: key`, hidden: true },
      h('div', { class: 'ipop-t', text: title }),
      ...rows.filter(Boolean).map(([sw, lab, txt]) => h('div', { class: 'ipop-r' }, h('span', { class: 'ipop-s' }, sw), h('div', {}, h('b', { text: lab }), h('span', { text: txt })))));
    const btn = h('button', { type: 'button', class: 'ipop-b', title: 'What this chart shows', 'aria-label': `${title}: what this chart shows`, 'aria-expanded': 'false' }, icon(ICON.info, 15));
    const out = (e) => { if (!wrap.contains(e.target)) close(); };
    const esc = (e) => { if (e.key === 'Escape') { close(); btn.focus(); } };
    const close = () => { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); wrap.classList.remove('open');
      document.removeEventListener('pointerdown', out, true); document.removeEventListener('keydown', esc, true); };
    btn.addEventListener('click', () => {
      if (!pop.hidden) { close(); return; }
      pop.hidden = false; btn.setAttribute('aria-expanded', 'true'); wrap.classList.add('open');
      document.addEventListener('pointerdown', out, true); document.addEventListener('keydown', esc, true);
    });
    wrap.append(btn, pop);
    return wrap;
  };
  // Added and Reduced, side by side on one line
  const stat = (ev, word) => (isNum(ev.peak) && ev.peak > 0 ? h('span', { class: 'bx-fv' }, h('b', { text: `${ev.den ? `${ev.total ?? 0}/${ev.den}` : '–'}` }), ' above avg · largest ', h('b', { text: pctTxt(ev.peak) }), ` at ${candleAt(ev.peakAt)}`)
    : h('span', { class: 'bx-fv', text: `no ${word === 'added' ? 'addition' : 'reduction'} read yet` }));
  const dayKey = info('Intraday', [
    [candKey(), 'Candles', 'Each candle as % against yesterday’s close: green closed at or above its open, red below. Price › Line draws the close only.'],
    [h('span', { class: 'ik lv' }, lineKey(v('up'), true), lineKey(v('down'), true), lineKey(v('ink3'), true)), 'PDH · PDL · PDV', 'Yesterday’s high, low and VWAP, as faint dotted lines for reference. The tag on the right is the last price.'],
    [h('span', { class: 'ik lv' }, ramp('oiadd'), ramp('oired')), 'OI added · OI reduced', `Each candle’s OI added (up) or reduced (down) against its own average, on a square-root scale (4× bigger stands 2× taller). Deeper = bigger, full colour from ${big}%; the largest above ${thrE}% carries its figure.`],
    [h('span', { class: 'ik lv' }, lineKey('#111827'), lineKey(v('rvol'))), 'OI vs RVOL (the crossing-lines button)', `Pops out a card over the OI pane: the net futures OI % against the previous session (black) and RVOL, cash volume since 09:15 against the usual volume to that time (purple, 100 = usual, busy from ${thr}), as two lines through the day. Hidden until you open it.`
      + (d.tf === 5 ? ' On 5-minute scans Screener 2 can only compare RVOL with about 5 earlier days (TradingView’s 500-candle limit), not 20, so it is rougher than on 15-minute scans.' : '')],
    [h('i', { class: 'ik est' }), 'Faint outline', 'A candle that was not uploaded, or whose ΔOI could not be read: its OI is unknown, not zero.'],
    nRebuilt ? [h('span', { class: 'ik lv' }, barKey(mixc('oiadd', 45)), barKey(mixc('oired', 45))), 'Lighter bar = rebuilt', 'Screener 2 marks a candle’s ΔOI not valid when either futures month has no OI print in it (after the roll the next month is thin). The app then rebuilds it month by month from each month’s own OI, the same rule the strategy uses.'] : null,
    [null, 'Hover', 'Move over any candle: its prices, OI added or reduced, the net OI so far, and its RVOL and volume.'],
    nEst ? [null, `${nEst} open${nEst === 1 ? '' : 's'} estimated`, 'Screener 2 v2.09 and older export no candle open, so each candle opens at the previous close. v2.10 uploads carry the real open.'] : null]);
  const day = h('div', { class: 'bx sc2-c k-d' },
    h('div', { class: 'bx-h' }, h('h3', { class: 'bx-t', text: 'Intraday' }),
      h('span', { class: 'knobs' },
        knob('Price', 'dayMode', [['candle', 'Candles', null], ['line', 'Line', null]], drawDay),
        knob('Candle size', 'dayTf', tfOpts, drawDay),
        h('a', { class: 'ipop-b', href: '/chart?' + new URLSearchParams({
          instrument: 'NSE:' + m.sym, interval: d.tf,
          ...(state.follow && state.win.mode !== 'snap' && d.date === state.meta.today_ist && a === d.T - 1
            ? {} : {day: d.date, ...(d.scans[a].eod ? {} : {slot: K - 1})}),
        }), target: '_blank', rel: 'noopener', title: 'Open full chart', 'aria-label': 'Open full chart' },
        icon('M9 2h5v5M14 2 8 8M7 14H2V9M2 14l6-6', 15)),
        orvBtn,
        dayKey)),
    h('div', { class: 'orv-w' }, cA, orv),
    h('div', { class: 'bx-foot one' },
      h('span', { class: 'bx-fs' }, h('i', { class: 'bx-sw', style: { background: v('oiadd') } }), h('em', { text: 'Added' }), stat(ea, 'added')),
      h('span', { class: 'bx-fs' }, h('i', { class: 'bx-sw', style: { background: v('oired') } }), h('em', { text: 'Reduced' }), stat(er, 'reduced')),
      nEst ? h('span', { class: 'bx-fe', title: 'Screener 2 v2.09 and older export no candle open, so each candle opens at the previous candle’s close. Uploads from Screener 2 v2.10 carry the real open.' }, `${nEst} open${nEst === 1 ? '' : 's'} est.`) : null));
  // the last 20 sessions: the day under the pointer reads in one line over each chart's top left
  const dHead = { dlv: h('div', { class: 'd20-h' }), px: h('div', { class: 'd20-h' }) };
  const dBox = { dlv: h('div', { class: 'bx-chart d20-c' }), px: h('div', { class: 'bx-chart d20-c' }) };
  let daily = null, oicD = null;
  const drawDaily = () => { if (daily && dBox.px.isConnected) dailyPair(dBox, dHead, daily, { ...pref, oic: oicD }); };
  const dlvC = h('div', { class: 'bx sc2-c d20 d20-dlv' },
    h('div', { class: 'bx-h' }, h('h3', { class: 'bx-t', text: 'Delivery, last 20 sessions' }),
      h('span', { class: 'knobs' }, knob('20-day average delivered', 'dlvAvg', [[true, '20-day avg', null], [false, 'Off', null]], drawDaily),
        info('Delivery, last 20 sessions', [
          [barKey(v('volc')), 'Cash volume', 'The day’s traded shares on NSE (the wide column).'],
          [barKey(v('dlvc')), 'Delivered', 'The shares taken into delivery (the narrow column inside it). The figure inside it is the day’s delivery %. Every column stands on a thin strip that holds its figure; sizes are measured from the top of that strip.'],
          [lineKey(v('ink2'), true), '20-day average delivered', 'The 20-session average of delivered shares (the 20-day avg knob).'],
          [null, 'Reading a day', 'Move over any day: its values show at the top left, on both 20-session charts at once.']]))),
    dBox.dlv);
  const pxC = h('div', { class: 'bx sc2-c d20 d20-px' },
    h('div', { class: 'bx-h' }, h('h3', { class: 'bx-t', text: 'Price and futures OI, last 20 sessions' }),
      h('span', { class: 'knobs' },
        knob('Price', 'pxMode', [['candle', 'Candles', null], ['line', 'Line', null]], drawDaily),
        knob('20-day average price', 'pxAvg', [[true, '20-day avg', null], [false, 'Off', null]], drawDaily),
        info('Price and futures OI, last 20 sessions', [
          [candKey(), 'Daily candles', 'NSE’s open, high, low and close for each session. Price › Line draws the close only. The tag on the right is the last close.'],
          [lineKey(v('amber'), true), '20-day average price', 'The 20-session average close (the 20-day avg knob).'],
          [h('span', { class: 'ik lv' }, barKey(v('oiadd')), barKey(v('oired'))), 'ΔOI', 'Each day’s change in futures OI, all expiries together: added above the zero line, cut below, on a square-root scale.'],
          [h('span', { class: 'ik lv' }, lineKey(v('oiadd'), true), lineKey(v('oired'), true)), 'Average add · average cut', 'The average addition (addition days only) and the average cut (cut days only) over these sessions.'],
          [barKey(mixc('amber', 30)), 'Expiry', 'An expiry day is shaded and left out of both averages: the expiring month’s OI leaves that day, so its cut is mechanical.']]))),
    dBox.px);
  for (const k of ['dlv', 'px']) dBox[k].append(h('span', { class: 'muted small', text: 'Loading the last 20 sessions…' }));
  later.push(() => {
    drawDay();
    oicData(m.sym, d.date).then((j) => { oicJ = j; }).catch(() => { oicJ = null; })
      .finally(() => { if (cA.isConnected) drawDay(); });
    oicDaily(m.sym, d.date).then((j) => { oicD = j; drawDaily(); }).catch(() => { oicD = null; });
    dailyData(m.sym, d.date).then((r) => { daily = r; drawDaily(); })
      .catch((e) => { for (const k of ['dlv', 'px']) dBox[k].replaceChildren(h('span', { class: 'muted small', text: `The last 20 sessions could not be loaded: ${e.message}` })); });
  });
  // the note under the chart separates the two kinds of blank: no scan for the candle, or a scan whose ΔOI was not valid
  const unread = noScan, pl = (n, one, many) => (n === 1 ? one : many);
  const warn = unread || notValid || nRebuilt || m.d.ev_both[a] ? h('div', { class: 'bx k-w' },
    unread ? h('div', { class: 'warn small', text: ea.src
      ? `${unread} candle${pl(unread, ' was', 's were')} not uploaded (dashed), so ${pl(unread, 'its size is', 'their sizes are')} unknown. Screener 2’s count still includes ${pl(unread, 'it', 'them')}.`
      : `${unread} candle${pl(unread, ' was', 's were')} not uploaded (dashed), so ${pl(unread, 'its', 'their')} OI reading${pl(unread, ' is', 's are')} unknown, not zero.` }) : null,
    nRebuilt || notValid ? h('div', { class: 'muted small', text: `${nRebuilt ? `${nRebuilt} OI bar${pl(nRebuilt, ' is', 's are')} rebuilt (lighter): Screener 2 marked ${pl(nRebuilt, 'its', 'their')} ΔOI not valid because a futures month had no OI print in the candle. ` : ''}${notValid ? `${notValid} uploaded candle${pl(notValid, '’s ΔOI', 's’ ΔOI')} could not be read (dashed).` : ''} The counts above use Screener 2’s own readings only.` }) : null,
    m.d.ev_both[a] ? h('div', { class: 'warn small', text: 'This scan shows both OI added % and OI reduced % above zero, which one candle cannot do; the reading is left out.' }) : null) : null;
  const [, momB] = storyBlock(m, a, run, ea, er);
  const grp = groupBlock(m, a);
  const act = activePats(m, a);
  const link = (t, fn) => h('a', { href: '#', onclick: (e) => { e.preventDefault(); fn(); } }, t, icon(ICON.arrowR, 13));
  const grid = h('div', { class: 'sc2' },
    h('div', { class: 'sc2-l' }, h('div', { class: 'sc2-tiles' }, ...tiles), h('div', { class: 'bx k-m' }, momB), grp ? h('div', { class: 'bx sc2-g' }, grp) : null, warn),
    h('div', { class: 'sc2-r' }, day, dlvC, pxC));
  const card = h('section', { class: 'card detail bento-card sc2-card', id: 'stock-card', 'aria-label': `${m.sym} stock card` },
    h('div', { class: 'det-h' },
      h('div', { class: 'det-id' },
        h('div', { class: 'det-t' }, h('h2', { text: m.sym }), h('span', { text: m.desc })),
        h('div', { class: 'det-caps' }, m.klass === 'unmapped' ? h('span', { class: 'det-s', text: `${m.sector} · ${m.industry} (not in the sector map)` }) : [capsule(m, 'sector', a), h('span', { class: 'det-sn', text: m.sector }), capsule(m, 'industry', a)])),
      // the Previous week button became the PWM capsule (30 Nov 2026): the last 3 sessions' momentum, opening on Momentum
      pwmButton(m.sym),
      h('div', { class: 'det-hr' },
        sg ? h('span', { class: 'sigpill', style: { background: mixc(sg.sg > 0 ? 'up' : 'down', 20), borderColor: mixc(sg.sg > 0 ? 'up' : 'down', 40) } }, h('i', { style: { background: sg.sg > 0 ? v('up') : v('down') } }), sg.long)
          : h('span', { class: 'sigpill none' }, h('i', {}), 'No signal'),
        run.now ? h('span', { class: 'sigpill ty-pill', style: { background: TYPE_TINT[run.now], borderColor: mixc(TYPE_COLOR[run.now], 45) } }, h('i', { style: { background: TYPE_COLOR[run.now] } }), `${run.now} since ${run.since}`) : null,
        h('button', { type: 'button', class: 'iconbtn', 'aria-label': 'Close stock card', title: 'Close stock card', onclick: () => { state.stocks.panel = false; hooks.render(); } }, icon(ICON.close, 15)))),
    readLine(m, a, run, ea),
    grid,
    h('div', { class: 'det-links' },
      m.klass === 'unmapped' ? null : link(`All ${m.sector} stocks`, () => goSector(m.sector)),
      m.klass === 'unmapped' ? null : link(`All ${m.industry} stocks`, () => goSector(m.sector, m.industry))));
  return card;
}


// ---------------------------------------------------------------- the signal table
/** Does this scan carry previous-day level prices, so the location can show points? */
const hasPts = (a) => present(a).some((m) => isNum(val(m, 'close', a)) && isNum(val(m, 'pd_high', a)));
function colDefs(a, side) {
  const N = D().scans[a].candles;
  const sc = (m, lvl) => (m.klass === 'unmapped' ? null : st(groupOf(m, lvl), a).score ?? null);
  // Ledger order: Symbol · Sector score · Industry score · Price % · RVOL % · OI % · Unusual adds · Unusual cuts ·
  // Avg OI add · Actual ΔOI · OV % · Last location · Build-up. Widths are minimums; spare width is shared out.
  const cols = [
    { key: 'sym', label: 'Symbol · sector', w: 132, fr: 1.4, get: (m) => m.sym },
    { key: 'ssc', label: 'Sector score', w: 106, get: (m) => sc(m, 'sector') },
    { key: 'isc', label: 'Industry score', w: 106, get: (m) => sc(m, 'industry') },
    { key: 'price', label: 'Price %', r: true, w: 72, get: (m) => val(m, 'price_pct', a) },
    { key: 'oc', label: 'O→C %', r: true, w: 64, get: (m) => ocPct(m, a) },
    { key: 'rvol', label: 'RVOL %', r: true, w: 62, get: (m) => val(m, 'rvol_pct', a) },
    { key: 'oi', label: 'OI %', r: true, w: 72, get: (m) => val(m, 'oi_pct', a) },
    { key: 'add', label: 'Unusual adds', r: true, w: 74, get: (m) => m.d.add_k[a] },
    { key: 'red', label: 'Unusual cuts', r: true, w: 74, get: (m) => m.d.red_k[a] },
    hasOIK(a) && { key: 'avgk', label: 'Avg OI add (k)', r: true, w: 80, get: (m) => val(m, 'avg_oi_added_k', a) },
    hasOIK(a) && { key: 'doik', label: 'Actual ΔOI (k)', r: true, w: 84, get: (m) => val(m, 'doi_k', a) },
    hasOIK(a) && { key: 'ovr', label: 'OV % of avg', r: true, w: 66, get: (m) => val(m, 'ov_pct_avg', a) },
    hasOV(a) && { key: 'ovf', label: 'OV % fut', r: true, w: 64, get: (m) => val(m, 'ov_fut_pct', a) },
    hasOV(a) && { key: 'ovc', label: 'OV % cash', r: true, w: 66, get: (m) => val(m, 'ov_cash_pct', a) },
    { key: 'loc', label: 'Last location', w: hasPts(a) ? 172 : 112, get: (m) => m.d.loc[a] },
    { key: 'ty', label: 'Build-up · since', w: 148, fr: 1, get: (m) => buildType(val(m, 'price_pct', a), val(m, 'oi_pct', a)) },
  ].filter(Boolean);
  if (side !== 'all') cols.push({ key: 'tier', label: 'Tier · held', w: 82, get: (m) => m.d[side][a] * 1000 + m.d[side + '_streak'][a] });
  cols.N = N;
  return cols;
}
/** Unusual events / candles read, with this candle's reading underneath (n/a when blank). */
function kCell(m, kind, a) {
  const k = m.d[kind + '_k'][a], obs = (m.d.ev_den || m.d.ev_obs)[a], x = val(m, kind === 'add' ? 'oi_added_pct' : 'oi_reduced_pct', a), thrE = evThr();
  return h('span', { class: 'r kc', title: `${evText(eventCells(m, kind, a))}. This candle: ${isNum(x) ? Math.round(x) : 'n/a'} (${thrE} = average).` },
    h('span', {}, h('b', { text: k == null ? '–' : String(k) }), h('span', { class: 'muted', text: `/${obs}` })),
    h('small', { class: isNum(x) && x > thrE ? 'hot-' + kind : '', text: `now ${isNum(x) ? Math.round(x) : 'n/a'}` }));
}
/** ΔOI (k), Avg OI added (k) and OV % of avg, side by side (Screener 2 version 2.07 or later). */
function oikCells(m, a, thrE) {
  const dk = val(m, 'doi_k', a), avk = val(m, 'avg_oi_added_k', a), ovr = val(m, 'ov_pct_avg', a);
  return [
    h('span', { class: 'r muted2', text: isNum(avk) ? fmtK(avk) : 'n/a' }),
    h('span', { class: 'r b ' + (!isNum(dk) ? 'muted' : dk > 0 ? 'c-add' : dk < 0 ? 'c-red' : ''), title: isNum(dk) && isNum(avk) && avk > 0 && dk > 0 ? `${(dk / avk).toFixed(2)}× the average addition` : '', text: isNum(dk) ? fmtK(dk, true) : 'n/a' }),
    h('span', { class: 'r kc', title: 'This candle’s OV ratio against its usual level: 100 = usual' },
      h('b', { class: isNum(ovr) ? '' : 'muted', text: isNum(ovr) ? fmt(ovr, 0) : 'n/a' }),
      isNum(ovr) ? h('small', { class: ovr > thrE ? 'hot-add' : ovr < 0 ? 'hot-red' : '', text: `${fmt(ovr / 100, 1)}×` }) : null),
  ];
}
/** Points from a previous-day level: the candle's close minus the level, when the scan carries both. */
function pdPts(m, a, key) { const c = val(m, 'close', a), lv = val(m, key, a); return isNum(c) && isNum(lv) ? c - lv : null; }
const ptsTxt = (x) => ` (${x > 0 ? '+' : x < 0 ? '−' : ''}${Math.abs(x).toFixed(1)})`;
function pdTag(ac, word, pts, tone, title) {
  return h('span', { class: 'pdt ' + tone, title },
    h('span', { class: 'pdt-a' }, h('b', { text: ac }), isNum(pts) ? h('span', { class: 'pdt-p', text: ptsTxt(pts) }) : null),
    h('span', { class: 'pdt-s', text: word }));
}
/** Where the stock closed, as one tag: the level's acronym with ABOVE or BELOW under it, and the points from the level in
 * brackets when the scan carries the level's price (left out with compact). PDL < PDV < PDH, so one level says it all:
 * above PDH is also above PDV, and at or below PDL is also below PDV. PDV shows only inside the range. */
export function pdLoc(m, a, o = {}) {
  const hi = val(m, 'above_pd_high', a), lo = val(m, 'above_pd_low', a), vw = val(m, 'above_pd_vwap', a);
  const pts = (k) => (o.compact ? null : pdPts(m, a, k)), inR = hi === 0 && lo === 1;
  const t = hi === 1 ? pdTag('PDH', 'ABOVE', pts('pd_high'), 'up', 'Closed above the previous day’s high, so also above its VWAP')
    : lo === 0 ? pdTag('PDL', 'BELOW', pts('pd_low'), 'dn', 'Closed at or below the previous day’s low, so also below its VWAP')
      : vw === 1 ? pdTag('PDV', 'ABOVE', pts('pd_vwap'), 'up', inR ? 'Inside the previous day’s range, above its VWAP' : 'Closed above the previous day’s VWAP')
        : vw === 0 ? pdTag('PDV', 'BELOW', pts('pd_vwap'), 'dn', inR ? 'Inside the previous day’s range, at or below its VWAP' : 'Closed at or below the previous day’s VWAP')
          : inR ? pdTag('PDL–PDH', 'IN RANGE', null, 'mid', 'Closed inside the previous day’s range: above its low, at or below its high') : null;
  return t ? h('span', { class: 'pdl' }, t) : h('span', { class: 'muted', text: '–' });
}
const locCell = pdLoc;
/** Build-up type now on a soft tint of its colour, since when, and the last few scans as squares (oldest left). */
function tyCell(m, a) {
  const r = typeRun(m, a);
  if (!r.now) return h('span', { class: 'tyc none', title: 'Price or OI is flat, so there is no build-up type.', text: '–' });
  const last = r.hist.slice(-8);
  return h('span', { class: 'tyc', style: { background: TYPE_TINT[r.now] }, title: `${r.now} since the ${r.since} candle, ${r.n} scan${r.n === 1 ? '' : 's'}${r.before ? `. Before that: ${r.before}` : ''}. Squares: the last ${last.length} scans, oldest left.` },
    h('span', { class: 'tyc-t' }, h('i', { style: { background: TYPE_COLOR[r.now] } }), r.now),
    h('span', { class: 'tyc-s' }, h('span', { class: 'tyc-run' }, ...last.map((x) => h('i', { style: x ? { background: TYPE_COLOR[x] } : { background: 'transparent', borderColor: v('line2') } }))),
      h('span', { text: r.n === a + 1 && a > 0 ? (winPicks() ? 'all picked' : 'all day') : `since ${r.since}` })));
}
/** A Pulse figure opened here: the list must hold exactly the names the figure counted. While the view (day, scan,
 * window) is the one the link was opened on and no other filter narrows the list, the count is checked against the
 * figure Pulse showed; a difference is said out loud rather than hidden. */
function vfCheck(a) {
  const f = state.stocks, w = f.want;
  if (!f.vf || !VF[f.vf]) return null;
  const n = present(a).filter((m) => VF[f.vf].test(m, a)).length;
  const same = w && w.key === viewKey() && isNum(w.n);
  const narrowed = f.sector || f.industry || f.pat || f.ty || f.q || f.side !== 'all';
  if (same && !narrowed && n !== w.n) return h('span', { class: 'fchk warn', title: 'Please tell Claude: the list and the Pulse figure should always agree.' }, `Pulse showed ${w.n}; ${n} match here`);
  return h('span', { class: 'fchk', title: same ? 'The same count as the figure you clicked on Pulse' : 'Names that pass this filter at the scan in view' },
    h('b', { text: String(n) }), ` name${n === 1 ? '' : 's'}${same && !narrowed ? ' · matches Pulse' : ''}`);
}
/** The filters in force, each as a label that clears itself. A drill-down from Pulse lands here as one of these. */
function activeChips(a) {
  const f = state.stocks, d = D(), sc0 = d.scans[a], out = [];
  const add = (txt, clear) => out.push(h('button', { type: 'button', class: 'fchip', 'aria-label': `Remove filter: ${txt}`, onclick: () => { clear(); f.jump = 'table~'; hooks.render(); } }, h('span', { text: txt }), icon(ICON.close, 11)));
  const PATL = { addnow: 'Unusual additions', rednow: 'Unusual reductions' };
  if (f.vf && VF[f.vf]) add(vfLabel(f.vf), () => { f.vf = ''; f.want = null; f.sort = null; });
  if (f.pat) add(PATL[f.pat] ? `${PATL[f.pat]} · ${sc0.range}` : (PAT_FILTERS.find((x) => x[0] === f.pat) || [, f.pat])[1], () => { f.pat = ''; });
  if (f.ty) add(f.ty, () => { f.ty = ''; });
  if (f.sector) add(f.sector, () => { f.sector = ''; f.industry = ''; });
  if (f.industry) add(f.industry, () => { f.industry = ''; });
  if (f.q) add(`“${f.q}”`, () => { f.q = ''; });
  return out.length ? h('div', { class: 'fchips', role: 'group', 'aria-label': 'Filters in force' }, ...out, vfCheck(a)) : null;
}
function tableCard(rows, a, side, thr, bar) {
  const d = D(), f = state.stocks, cols = colDefs(a, side), ov = hasOV(a), oik = hasOIK(a), thrE = evThr();
  const TBL = cols.map((c) => (c.fr ? `minmax(${c.w}px, ${c.fr}fr)` : c.w + 'px')).join(' ');
  const srt = f.sort;
  const head = h('div', { class: 'st-head', style: { gridTemplateColumns: TBL } }, ...cols.map((c) => {
    const on = srt ? srt.key === c.key : (side !== 'all' && c.key === 'tier') || (side === 'all' && c.key === 'price');
    const dir = srt ? srt.dir : -1;
    return h('button', { type: 'button', class: 'th' + (c.r ? ' r' : '') + (on ? ' on' : ''), onclick: () => { f.sort = { key: c.key, dir: srt && srt.key === c.key ? -srt.dir : c.key === 'sym' || c.key === 'ty' ? 1 : -1 }; hooks.render(); } },
      c.r ? (on ? (dir < 0 ? '↓ ' : '↑ ') : '') + c.label : c.label + (on ? (dir < 0 ? ' ↓' : ' ↑') : ''));
  }));
  const shown = f.showAll ? rows : rows.slice(0, 12);
  const body = shown.map((m) => {
    const p = val(m, 'price_pct', a), l = m.d.loc[a], oi = val(m, 'oi_pct', a);
    const tier = side !== 'all'
      ? h('span', {}, h('b', { text: m.d[side][a] === 2 ? 'Strong' : 'Base' }), h('span', { class: 'muted', text: ` · ${m.d[side + '_streak'][a]}` }))
      : null;
    const rv = val(m, 'rvol_pct', a);
    // every stock opens its card in a new browser tab (1 Dec 2026, Arhaan), on this same scan and window
    return h('a', { class: 'hrow st-row' + (f.panel && m.sym === f.sel ? ' sel' : ''), href: '#', style: { gridTemplateColumns: TBL }, 'aria-label': `${m.sym}: open its stock card in a new tab`,
      onclick: (ev) => { ev.preventDefault(); openStock(m.sym); } },
      h('span', { class: 'sym-cell' }, h('span', { class: 'sym', text: m.sym }), h('span', { class: 'sub' }, h('span', { text: m.sector }))),
      h('span', {}, m.klass === 'unmapped' ? h('span', { class: 'muted small', text: 'n/a' }) : pill(st(groupOf(m, 'sector'), a), `${m.sector} (sector)`, { sm: true })),
      h('span', {}, m.klass === 'unmapped' ? h('span', { class: 'muted small', text: 'n/a' }) : pill(st(groupOf(m, 'industry'), a), `${m.industry} (industry)`, { sm: true })),
      h('span', { class: 'r b ' + (!isNum(p) || p === 0 ? '' : p > 0 ? 'c-up' : 'c-dn'), title: mNow(m, 'dprice', a) == null ? '' : `${rawSigned(mNow(m, 'dprice', a), 1)} pts ${isMulti() ? 'over the picked candles' : 'in the last candle'}`, text: fmtPx(p) }),
      (() => { const q = ocPct(m, a); return h('span', { class: 'r', title: 'Open → close: today’s open to this scan’s close' }, isNum(q) ? h('span', { class: 'ocv ' + (q > 0.05 ? 'up' : q < -0.05 ? 'down' : ''), text: fmtPx(q) }) : '–'); })(),
      h('span', { class: 'r', text: isNum(rv) ? fmt(rv, 0) : '–' }),
      h('span', { class: 'r b', text: fmtSigned(oi, 2, '%') }),
      kCell(m, 'add', a), kCell(m, 'red', a),
      ...(oik ? oikCells(m, a, thrE) : []),
      ov ? h('span', { class: 'r', text: fmtSigned(val(m, 'ov_fut_pct', a), 1, '%') }) : null,
      ov ? h('span', { class: 'r', text: fmtSigned(val(m, 'ov_cash_pct', a), 1, '%') }) : null,
      locCell(m, a),
      tyCell(m, a),
      tier);
  });
  const rules = {
    bull: `Up, above PDV and RVOL above ${thr} · Strong when also above PDH · OI never decides the label`,
    bear: `Down, at or below PDV and RVOL above ${thr} · Strong when also at or below PDL · OI never decides the label`,
    all: 'Every stock in the scan · click a column to sort, a row to open its stock card in a new tab',
  };
  const title = `${side === 'bull' ? 'Bullish' : side === 'bear' ? 'Bearish' : 'All stocks'} at the ${d.scans[a].label} candle`;
  const exp = h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
    const out = [['symbol', 'sector', 'industry', 'price_pct', 'open_to_close_pct', 'last_candle_pts', 'location', 'rvol', 'oi_pct', 'delta_oi_pct', 'oi_added_pct_now', 'oi_reduced_pct_now', 'unusual_add_candles', 'unusual_cut_candles', 'candles_counted', 'oi_added_pct_peak', 'oi_reduced_pct_peak', 'doi_k', 'avg_oi_added_k', 'ov_pct_of_avg', 'ov_fut_pct', 'ov_cash_pct', 'build_up', 'build_up_since', 'signal']];
    for (const m of rows) {
      const r = typeRun(m, a);
      out.push([m.sym, m.sector, m.industry, val(m, 'price_pct', a), ocPct(m, a)?.toFixed(2) ?? '', mNow(m, 'dprice', a), m.d.loc[a] == null ? '' : LOC_LABEL[m.d.loc[a]], val(m, 'rvol_pct', a), val(m, 'oi_pct', a), mNow(m, 'doi', a),
        val(m, 'oi_added_pct', a), val(m, 'oi_reduced_pct', a), m.d.add_k[a], m.d.red_k[a], (m.d.ev_den || m.d.ev_obs)[a], m.d.add_pk[a], m.d.red_pk[a], val(m, 'doi_k', a), val(m, 'avg_oi_added_k', a), val(m, 'ov_pct_avg', a), val(m, 'ov_fut_pct', a), val(m, 'ov_cash_pct', a), r.now || '', r.since || '', signal(m, a)?.text || '']);
    }
    downloadCSV(`${side}_${d.date}_${d.scans[a].label.replace(':', '')}.csv`, out);
  } }, icon(ICON.grid), 'Export CSV');
  const order = side === 'all' ? 'sorted by Price %' : 'Strong first, then the longest run, then the largest move';
  const filtered = f.sector || f.industry || f.pat || f.ty || f.q || f.vf;
  const chips = activeChips(a);
  const card = section(title, rules[side], null,
    h('div', { class: 'tbl-bar' }, bar, exp),
    chips,
    h('div', { class: 'st-scroll' }, h('div', { class: 'st', style: { minWidth: `${cols.reduce((q, c) => q + c.w, 0) + 8 * (cols.length - 1) + 24}px` } }, head, ...body, rows.length ? null : h('div', { class: 'empty-row', text: filtered ? 'No stocks match these filters.' : side === 'all' ? 'No stocks in this scan.' : `No ${side === 'bull' ? 'bullish' : 'bearish'} stocks at the ${d.scans[a].label} candle.` }))),
    h('div', { class: 'card-f' }, h('span', { text: `Showing ${shown.length} of ${rows.length} ${side === 'bull' ? 'bullish' : side === 'bear' ? 'bearish' : ''} name${rows.length === 1 ? '' : 's'}${f.sort ? '' : ' · ' + order}` }),
      rows.length > 12 ? h('button', { type: 'button', class: 'btn ghost', onclick: () => { f.showAll = !f.showAll; hooks.render(); } }, f.showAll ? 'Show the first 12' : `Show all ${rows.length}`) : null));
  card.id = 'all-stocks';
  const ttl = card.querySelector('h2'); if (ttl) { ttl.tabIndex = -1; ttl.id = 'all-stocks-h'; }
  card.classList.add('stk-tbl');
  return card;
}
