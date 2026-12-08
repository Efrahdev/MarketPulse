// Stocks: the conviction map (Price % against RVOL), the stock detail, and the signal tables.
import {
  state, D, A, cfg, st, val, realOf, isMulti, winPicks, mNow, evCount, idxs, xsNow, present, pill, groupOf, signal, eventCells, evText, evThr, candleLabel, buildType, TYPE_COLOR, hasOV, hasOIK, fmtK, capsule, ocPct,
  section, pageHead, seg, code, arrow, ladder, rvBar, goSector, go, openStock, hooks, store, api,
  h, s, v, mixc, isNum, fmtSigned, rawSigned, fmtAdapt, fmtPx, fmt, pcs, hhmm, hover, icon, ICON,
} from './core.js';
import { scatter, oiShade, oiRvolChart } from './charts.js';
import { dayChart, rollUp, dailyPair, fmtQty } from './stockcharts.js';
import { board as momBoard } from './momentum.js';
import { bucketCapsule, intelModule, compactIntelTiles } from './stockintel.js';
import { scanStock } from './scan.js';
import { LOC_LABEL, LOC_LONG, downloadCSV } from './util.js';
import { VF, vfLabel, viewKey, linkTo } from './links.js';
import { renderTray } from './tray.js';
import { matchesRanges, rangeControls, rangeChips, rotationQuery, readRotation, virtualRange, oiPulseState, oiPulsePaths } from './stockfilters.js';

let ledgerView = null, ledgerStamp = null;
const rotationFields = ['gem','mom','rs5','rs20'];
const compactLedger=()=>matchMedia('(max-width:760px)').matches;
const ledgerRowHeight=side=>compactLedger()?(side==='all'?180:214):40;
function ledgerFilterKey(f){return JSON.stringify([state.scope,f.side,f.sector,f.industry,f.pat,f.ty,f.q,f.vf,f.ranges,f.sort]);}
function redrawStocks() {
  if (state.tab !== 'stocks' || !ledgerView?.isConnected) return;
  const later=[]; renderStocks(ledgerView,later);
  for(const fn of later) fn();
}
export function renderStocks(el, later) {
  const started=performance.now(), d=D(), a=A(), f=state.stocks, thr=cfg().rvol_active;
  rotScores();
  const filterKey=ledgerFilterKey(f);
  const compact=compactLedger(), rowHeight=ledgerRowHeight(f.side);
  const stamp=JSON.stringify([a,filterKey,ROT.rev,compact]);
  if(el===ledgerView && ledgerStamp?.day===d && ledgerStamp.stamp===stamp && !f.jump && el.querySelector('.mp-terminal')) {el.querySelector('.st-scroll')?._paint?.();return;}
  const previous=el.querySelector('.st-scroll');
  const jump=f.jump;
  const keep=ledgerStamp?.filterKey===filterKey;
  const x=compact?0:previous?.scrollLeft||0, y=keep?(previous?.scrollTop||0)*rowHeight/(ledgerStamp?.rowHeight||rowHeight):0;
  const base=present(a), side=f.side, cols=colDefs(a,side);
  const getters=Object.fromEntries(filterColumns(cols,a).map(c=>[c.key,c.get]));
  const pool=base.filter(matcher(a)).filter(m=>matchesRanges(m,f.ranges,getters));
  const rows=sortRows(pool.filter(m=>side==='all'||m.d[side][a]),a,side);
  const table=tableCard(rows,a,side,thr,filterBar(base,pool,a,'table'),base.length);
  el.replaceChildren(table);
  ledgerView=el;ledgerStamp={day:d,a,stamp,filterKey,compact,rowHeight};
  const scroller=table.querySelector('.st-scroll');
  scroller.scrollLeft=x;scroller.scrollTop=y;scroller._paint?.();
  f.jump=null;
  later.push(()=>{scroller._paint?.();if(jump){scroller.scrollTop=0;scroller._paint?.();}});
  window.mpPerf?.note('stocks ledger render',performance.now()-started,{rows:rows.length});
}

export function renderStockPage(el, later) {
  const d = D(), a = A(), sym = state.stock.sym, m = d?.stockBy?.[sym];
  const head = pageHead(sym || 'Stock', 'Individual stock intelligence', null);
  if (!sym) { el.replaceChildren(head, h('p', {class:'muted',text:'Choose a stock from any market view.'})); return; }
  if (m && m.pres[a]) { el.replaceChildren(head, h('div', {class:'stk-top full'}, detailCard(m,later))); return; }
  const body = h('div', {class:'card pad'}, h('p', {class:'muted',text:'No intraday observation for this stock at the selected time.'}));
  el.replaceChildren(head, body);
  // /api/card is latest-only: never silently mix it into historical or fixed-candle views.
  if (d && state.follow && d.date === state.meta.today_ist && state.win.mode !== 'snap' && a === d.T-1) {
    const weeklyHead = h('div', {}), weeklyBody = h('div', {});
    body.append(weeklyHead, weeklyBody);
    later.push(() => renderTray(sym, weeklyBody, weeklyHead, {standalone:true}));
  }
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
    && (!f.ty || buildType(val(m, 'price_pct', a), val(m, 'oi_pct', a)) === f.ty) && (!q || [m.sym,m.desc,m.sector,m.industry].some(x=>String(x||'').toUpperCase().includes(q)));
}
/** One set of filters, shown above the map and again on the table; both edit the same state. */
function filterBar(base, pool, a, where) {
  const f = state.stocks, full = where === 'table';
  const nb = pool.filter((m) => m.d.bull[a]).length, ns = pool.filter((m) => m.d.bear[a]).length;
  const secs = [...new Set(base.map((m) => m.sector))].sort();
  const inds = f.sector ? [...new Set(base.filter((m) => m.sector === f.sector).map((m) => m.industry))].sort() : [];
  const pick = (aria, value, opts, on, extra = {}) => h('select', { class: 'select' + (value ? ' set' : ''), 'aria-label': aria, onchange: (e) => { on(e.target.value); f.showAll = true; redrawStocks(); }, ...extra },
    ...opts.map(([v0, t]) => h('option', { value: v0, text: t, selected: v0 === value })));
  const search = h('label', { class: 'search' }, icon(ICON.search, 14), h('input', { type: 'search', placeholder: 'Symbol or name', value: f.q, 'aria-label': 'Search symbol or name', 'data-sk': where,
    oninput: (ev) => { f.q = ev.target.value; clearTimeout(renderStocks.tm); renderStocks.tm = setTimeout(() => { redrawStocks(); const i = document.querySelector(`.search input[data-sk="${where}"]`); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 100); } }));
  const any = f.sector || f.industry || f.pat || f.ty || f.q || f.vf || Object.keys(f.ranges || {}).length;
  return h('div', { class: 'ctrls fbar ' + where },
    seg([{ v: 'bull', t: 'Bullish', n: nb, dot: v('up') }, { v: 'bear', t: 'Bearish', n: ns, dot: v('down') }, { v: 'all', t: 'All stocks', n: pool.length }], f.side,
      (k) => { f.side = k; f.showAll = true; f.sort = null; store.set('side', k); redrawStocks(); }, 'Signal list', full ? '' : 'lg'),
    pick('Sector filter', f.sector, [['', 'All sectors'], ...secs.map((x) => [x, x])], (x) => { f.sector = x; f.industry = ''; }),
    f.sector || full ? pick('Industry filter', f.industry, [['', f.sector ? 'All industries' : 'Industry: pick a sector'], ...inds.map((x) => [x, x])], (x) => { f.industry = x; }, { disabled: !f.sector }) : null,
    search,
    full ? h('details',{class:'mp-more'},h('summary',{class:'mp-tool-btn'},'More'),
      h('div',{class:'mp-filter-pop'},
        pick('OI pattern filter', f.pat, PAT_FILTERS, (x)=>{f.pat=x;}),
        pick('Build-up filter',f.ty,[['','Any build-up'],...TYPES.map(x=>[x,x])],x=>{f.ty=x;}))) : null,
    any ? h('button', { type: 'button', class: 'linkbtn fclear', onclick: () => { f.sector = ''; f.industry = ''; f.pat = ''; f.ty = ''; f.q = ''; f.vf = ''; f.want = null; f.ranges = {}; redrawStocks(); } }, icon(ICON.close, 12), 'Clear filters') : null);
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

// The "Against its group" panel was removed on 7 Dec 2026 (Arhaan, rotation rebuild): the momentum intelligence
// module below the chart grid carries the group context; the peer-relative maths stays on the server.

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
  const sg = signal(m, a), oi = val(m, 'oi_pct', a), p = val(m, 'price_pct', a);
  const ea = eventCells(m, 'add', a), er = eventCells(m, 'red', a), run = typeRun(m, a), step = stepWords(a);
  const xs = m.m.day_open || []; let op = null;
  for (let t = a; t >= 0 && op == null; t--) if (isNum(xs[t])) op = xs[t];
  const cl = val(m, 'close', a), oc = ocPct(m, a);
  const pctTxt = (x) => (isNum(x) ? `${Math.round(x) < 0 ? '−' : ''}${Math.abs(Math.round(x))}%` : 'n/a');
  // a headline tile: label, value, one quiet line
  const kpi = (area, label, main, sub, title) => h('div', { class: `bx kpi ${area}`, title: title || null },
    h('span', { class: 'bx-l', text: label }), h('span', { class: 'bx-v' }, ...[].concat(main)), sub ? h('span', { class: 'bx-s', text: sub }) : null);
  const tone = (x, up = 'c-up', dn = 'c-down') => (!isNum(x) ? 'muted' : x > 0 ? up : x < 0 ? dn : '');
  // Six tiles: price with open-to-current-close, rotation quality, net OI; momentum, RS5/RS20,
  // steady OI build-up. Rotation tiles use the published session snapshot, not a selected candle.
  const intel = compactIntelTiles(m.sym);
  const tiles = [
    h('div', { class: 'bx kpi k-p', title: 'Price change against the previous session close; open-to-close is the change from today’s open to the selected reading.' },
      h('span', { class: 'bx-l', text: 'Price' }),
      h('span', { class: 'sc2-price-actual', text: isNum(cl) ? '₹' + pxS(cl) : '–' }),
      h('span', { class: 'sc2-price-change' }, h('b', { class: tone(p), text: fmtPx(p) }), h('span', { class: 'muted', text: 'vs prev. close' })),
      h('span', { class: 'sc2-price-change sc2-price-oc' }, h('b', { class: tone(oc), text: isNum(oc) ? fmtPx(oc) : '–' }), h('span', { class: 'muted', text: 'open → close' })),
      pdLoc(m, a, { compact: true }),
      h('span', { class: 'bx-s' }, isNum(op) ? `Open ₹${pxS(op)}` : 'Open unavailable',
        mNow(m, 'dprice', a) != null && step ? ` · ${rawSigned(mNow(m, 'dprice', a), 1)} pts ${step}` : null)),
    intel.quality,
    kpi('k-n', 'Net OI', h('span', { class: tone(oi, 'c-add', 'c-red'), text: fmtSigned(oi, 2, '%') }), mNow(m, 'doi', a) != null && step ? `${fmtAdapt(mNow(m, 'doi', a))} pts ${step}` : 'vs the previous session'),
    intel.momentum,
    intel.relative,
  ];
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
  const act = activePats(m, a);
  const link = (t, fn) => h('a', { href: '#', onclick: (e) => { e.preventDefault(); fn(); } }, t, icon(ICON.arrowR, 13));
  const grid = h('div', { class: 'sc2' },
    h('div', { class: 'sc2-l' }, h('div', { class: 'sc2-tiles' }, ...tiles), h('div', { class: 'bx k-m' }, momB), warn),
    h('div', { class: 'sc2-r' }, day, dlvC, pxC));
  const card = h('section', { class: 'card detail bento-card sc2-card', id: 'stock-card', 'aria-label': `${m.sym} stock card` },
    h('div', { class: 'det-h' },
      h('div', { class: 'det-id' },
        h('div', { class: 'det-t' }, h('h2', { text: m.sym }), h('span', { text: m.desc })),
        h('div', { class: 'det-caps' }, m.klass === 'unmapped' ? h('span', { class: 'det-s', text: `${m.sector} · ${m.industry} (not in the sector map)` }) : [capsule(m, 'sector', a), h('span', { class: 'det-sn', text: m.sector }), capsule(m, 'industry', a)])),
      // the PWM capsule (30 Nov 2026) became the Rotation capsule (7 Dec 2026): the stock's bucket, opening Rotation
      bucketCapsule(m.sym),
      h('div', { class: 'det-hr' },
        sg ? h('span', { class: 'sigpill', style: { background: mixc(sg.sg > 0 ? 'up' : 'down', 20), borderColor: mixc(sg.sg > 0 ? 'up' : 'down', 40) } }, h('i', { style: { background: sg.sg > 0 ? v('up') : v('down') } }), sg.long)
          : h('span', { class: 'sigpill none' }, h('i', {}), 'No signal'),
        run.now ? h('span', { class: 'sigpill ty-pill', style: { background: TYPE_TINT[run.now], borderColor: mixc(TYPE_COLOR[run.now], 45) } }, h('i', { style: { background: TYPE_COLOR[run.now] } }), `${run.now} since ${run.since}`) : null,
        h('button', { type: 'button', class: 'iconbtn', 'aria-label': 'Return to All Stocks', title: 'Return to All Stocks', onclick: () => { go('stocks'); } }, icon(ICON.close, 15)))),
    readLine(m, a, run, ea),
    grid,
    // full width, after the whole chart grid (7 Dec 2026, Arhaan): the rotation reading for the day in view
    intelModule(m.sym),
    h('div', { class: 'det-links' },
      m.klass === 'unmapped' ? null : link(`All ${m.sector} stocks`, () => goSector(m.sector)),
      m.klass === 'unmapped' ? null : link(`All ${m.industry} stocks`, () => goSector(m.sector, m.industry))));
  return card;
}


// ---------------------------------------------------------------- the signal table
/** Rotation scores for every stock (8 Dec 2026, Arhaan): /api/rotation/workspace for the day in the date picker
 * (Auto clock: today's intraday reading, else the last completed session). One request per day and two minutes;
 * the table paints without them and repaints once they arrive. Nothing here computes a score. */
const ROT = {url:null, at:0, map:null, snapshot:null, error:null, pending:false, rev:0, token:0, timer:null};
function rotScores() {
  const day=D(),a=A(),scan=day?.scans?.[a],date=day?.date,today=state.meta?.today_ist;
  const liveLatest=!!(scan&&date===today&&state.follow&&state.win.mode!=='snap'&&a===day.T-1);
  const atClose=!!(scan&&(scan.eod||(!scan.forming&&scan.candles*scan.tf>=day.close-day.open)));
  const complete=!!(scan&&(scan.eod||(!liveLatest&&atClose)));
  const req=rotationQuery({date,today,complete,liveLatest,atClose,demo:day?.dataset==='demo'});
  if(ROT.url!==(req?.url||null)){
    clearTimeout(ROT.timer);ROT.timer=null;ROT.token++;ROT.url=req?.url||null;ROT.at=0;ROT.map=null;ROT.snapshot=null;ROT.error=null;ROT.pending=false;ROT.rev++;
  }
  if(!req||ROT.pending)return ROT.map;
  const remaining=(ROT.error?10000:30000)-(Date.now()-ROT.at);
  if(remaining>0){
    if(!ROT.timer)ROT.timer=setTimeout(()=>{ROT.timer=null;if(state.tab==='stocks')rotScores();},remaining+50);
    return ROT.map;
  }
  const token=++ROT.token;ROT.pending=true;
  api(req.url).then(j=>{
    if(token!==ROT.token)return;
    const snap=readRotation(j,req);
    const signature=JSON.stringify([snap.session,snap.provisional,snap.clock,snap.reason,Object.entries(snap.map).map(([sym,r])=>[sym,r.group_emergence,r.momentum,r.rs5_pct,r.rs20_pct])]);
    const changed=signature!==ROT.signature||!!ROT.error||!ROT.map;
    ROT.signature=signature;ROT.map=snap.map;ROT.snapshot=snap;ROT.error=null;
    if(changed)ROT.rev++;
  }).catch(e=>{
    if(token!==ROT.token)return;
    ROT.error=String(e?.message||e);ROT.rev++;
    console.warn('All Stocks rotation:',ROT.error);
  }).finally(()=>{
    if(token!==ROT.token)return;
    ROT.pending=false;ROT.at=Date.now();
    if(state.tab==='stocks'&&!patchRotationCells())redrawStocks();
    clearTimeout(ROT.timer);
    ROT.timer=setTimeout(()=>{ROT.timer=null;if(state.tab==='stocks'&&token===ROT.token)rotScores();},ROT.error?10050:30050);
  });
  return ROT.map;
}
function rotationStatus(){
  const r=ROT.snapshot;
  if(r){
    const label=r.session+(r.provisional?' · provisional':' · completed');
    return h('span',{class:'mp-clock mp-rotation-clock'+(ROT.error?' stale':''),title:ROT.error||r.reason||'Published rotation snapshot','data-rotation-session':r.session},'Rotation ',h('b',{text:label}),ROT.error?' · refresh failed':null);
  }
  return h('span',{class:'mp-clock mp-rotation-clock'+(ROT.error?' stale':''),role:'status'},ROT.error?'Rotation unavailable · '+ROT.error:ROT.url?'Rotation · loading…':'Rotation · unavailable');
}
const rot=(m,k)=>{const r=ROT.map?.[String(m.sym).trim().toUpperCase()];return r&&isNum(r[k])?r[k]:null;};
/** A 0-100 score: the number over a thin meter, green from 60, red under 40. */
function scoreCell(x,title,field) {
  const attrs={'data-rotation-field':field,'data-value':isNum(x)?String(x):'',title};
  if(!isNum(x))return h('span',{...attrs,class:'r muted',text:ROT.map||!ROT.url||ROT.error?'–':'…'});
  const tone=x>=60?'up':x<40?'dn':'mid';
  return h('span',{...attrs,class:'rsc '+tone},h('b',{text:fmt(x,1)}),
    h('span',{class:'rsc-m'},h('i',{style:{width:Math.max(0,Math.min(100,x))+'%'}})));
}
function rsCell(x,n,field){
  return h('span',{class:'r b '+(!isNum(x)||x===0?'muted':x>0?'c-up':'c-dn'),'data-rotation-field':field,'data-value':isNum(x)?String(x):'',
    title:n+'-session return relative to the tracked-universe equal-weight index',
    text:isNum(x)?rawSigned(x,2,'%'):ROT.map||!ROT.url||ROT.error?'–':'…'});
}
function rotationCells(m){
  const r=ROT.map?.[String(m.sym).trim().toUpperCase()];
  return [scoreCell(rot(m,'group_emergence'),r?'Emergence of '+(r.group_name||'its group')+': group score, not stock score':'Group emergence','gem'),
    scoreCell(rot(m,'momentum'),'Stock momentum score (0 to 100)','mom'),
    rsCell(rot(m,'rs5_pct'),5,'rs5'),rsCell(rot(m,'rs20_pct'),20,'rs20')];
}
function patchRotationCells(){
  const d=D(),a=A(),f=state.stocks,filterKey=ledgerFilterKey(f);
  if(!ledgerView?.isConnected||ledgerStamp?.day!==d||ledgerStamp.a!==a||ledgerStamp.filterKey!==filterKey||ledgerStamp.compact!==compactLedger()||
    rotationFields.includes(f.sort?.key)||rotationFields.some(k=>f.ranges?.[k]))return false;
  const clock=ledgerView.querySelector('.mp-rotation-clock');
  if(!clock)return false;
  clock.replaceWith(rotationStatus());
  for(const row of ledgerView.querySelectorAll('.st-row[data-symbol]')){
    const m=d.stockBy[row.dataset.symbol];if(!m)continue;
    for(const cell of rotationCells(m)){
      const before=row.querySelector('[data-rotation-field="'+cell.dataset.rotationField+'"]');
      if(before&&(before.dataset.value!==cell.dataset.value||before.textContent!==cell.textContent||before.title!==cell.title)){cell.dataset.label=before.dataset.label;cell.setAttribute('role','cell');before.replaceWith(cell);}
    }
  }
  ledgerStamp.stamp=JSON.stringify([a,filterKey,ROT.rev,ledgerStamp.compact]);
  return true;
}
/** Does this scan carry previous-day level prices, so the location can show points? */
function colDefs(a, side) {
  const sc = (m, lvl) => (m.klass === 'unmapped' ? null : st(groupOf(m, lvl), a).score ?? null);
  // Compact numeric tracks are fixed; categorical/score tracks have bounded growth. OI owns remaining width.
  const cols = [
    { key: 'sym', label: 'Symbol', w: 154, fixed: true, get: (m) => m.sym },
    { key: 'ssc', label: 'Sector', w: 82, max: 100, get: (m) => sc(m, 'sector') },
    { key: 'isc', label: 'Industry', w: 84, max: 104, get: (m) => sc(m, 'industry') },
    { key: 'price', label: 'Price %', short: 'Price', r: true, w: 60, fixed: true, get: (m) => val(m, 'price_pct', a) },
    { key: 'oc', label: 'O→C %', short: 'O→C', r: true, w: 60, fixed: true, get: (m) => ocPct(m, a) },
    { key: 'oi', label: 'Net OI %', short: 'Net OI', r: true, w: 66, fixed: true, get: (m) => val(m, 'oi_pct', a) },
    { key: 'gem', label: 'Emergence', r: true, w: 82, max: 104, get: (m) => rot(m, 'group_emergence') },
    { key: 'mom', label: 'Momentum', r: true, w: 82, max: 104, get: (m) => rot(m, 'momentum') },
    { key: 'rs5', label: 'RS5 %', short: 'RS5', r: true, w: 64, fixed: true, get: (m) => rot(m, 'rs5_pct') },
    { key: 'rs20', label: 'RS20 %', short: 'RS20', r: true, w: 68, fixed: true, get: (m) => rot(m, 'rs20_pct') },
    { key: 'loc', label: 'Location', w: 76, max: 90, get: (m) => m.d.loc[a] },
    // 8 Dec 2026 (Arhaan): the long/short Build-up column gave way to the day's OI strip, sorted by unusual adds minus cuts
    { key: 'oid', label: 'OI pulse', w: 184, fr: 1, get: (m) => isNum(m.d.add_k[a]) && isNum(m.d.red_k[a]) ? m.d.add_k[a] - m.d.red_k[a] : null },
  ].filter(Boolean);
  if (side !== 'all') cols.push({ key: 'tier', label: 'Tier · held', w: 82, max: 96, get: (m) => m.d[side][a] * 1000 + m.d[side + '_streak'][a] });
  return cols;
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
// Compact ledger only; preserve full detail-card location diagnostics elsewhere.
const locCell = (m,a)=>pdLoc(m,a,{compact:true});
// Cached, equal-sized squares, grouped into at most seven SVG paths (not one DOM node per candle).
const PULSE_LABELS={add:'Qualifying addition','add-soft':'Ordinary addition',red:'Qualifying reduction','red-soft':'Ordinary reduction',flat:'Flat OI',missing:'Not observed',future:'Future candle'};
let oiCacheDay=null,oiCache=new WeakMap();
function oiDayCell(m,a){
  const d=D(),tf=d.scans[a].tf;
  if(oiCacheDay!==d){oiCacheDay=d;oiCache=new WeakMap();}
  let cached=oiCache.get(m);
  if(!cached||cached.a!==a){
    const ea=eventCells(m,'add',a),er=eventCells(m,'red',a),thr=ea.thr;
    const total=Math.max(1,ea.K,Math.round((d.close-d.open)/tf)||0);
    const states=[],tips=[];
    for(let c=0;c<total;c++){
      const x=ea.cells[c],y=er.cells[c],cls=oiPulseState(x,y,thr,c<ea.K);
      states.push(cls);
      const value=cls.startsWith('add')?x:cls.startsWith('red')?y:null;
      tips.push(candleLabel(c+1,tf)+' · '+PULSE_LABELS[cls]+(isNum(value)?' · '+fmt(value,1)+'% of average':''));
    }
    cached={a,total,paths:oiPulsePaths(states),tips,thr,nAdd:m.d.add_k[a],nRed:m.d.red_k[a],steady:!!m.d.pat_steady?.[a]};
    oiCache.set(m,cached);
  }
  const {total,paths,tips,thr,nAdd,nRed,steady}=cached;
  const svg=s('svg',{class:'mp-oi-plot',width:total*10,height:10,viewBox:'0 0 '+total*10+' 10',preserveAspectRatio:'xMinYMid meet',
    style:{maxWidth:total*11+'px'},role:'img','aria-label':tips.join('; ')});
  for(const [cls,path] of Object.entries(paths))if(path)s('path',{d:path,class:'mp-oi-'+cls},svg);
  const title=s('title',{},svg);title.textContent='OI by candle · qualifying threshold '+thr+'% of average';
  svg.addEventListener('pointermove',e=>{
    const b=svg.getBoundingClientRect();
    if(!b.width)return;
    const i=Math.min(total-1,Math.max(0,Math.floor((e.clientX-b.left)/b.width*total)));
    title.textContent=tips[i];
  });
  const count=(x,prefix)=>isNum(x)?prefix+x:'–';
  return h('span',{class:'oid',title:'Brighter squares exceed the configured average threshold. Green adds OI; red reduces OI. Counts are the published qualifying counts.'},
    svg,h('span',{class:'oid-s'},
      h('b',{class:'oid-n add','aria-label':'Qualifying additions: '+count(nAdd,''),text:count(nAdd,'+')}),
      h('b',{class:'oid-n red','aria-label':'Qualifying reductions: '+count(nRed,''),text:count(nRed,'−')}),
      steady?h('span',{class:'oid-tag',text:'Steady',title:'Existing steady build-up indicator'}):null));
}
function pulseLegend(){
  return h('div',{class:'mp-pulse-legend','aria-label':'OI pulse legend'},
    h('span',{class:'mp-legend-title',text:'OI pulse'}),
    ...Object.entries(PULSE_LABELS).map(([cls,label])=>h('span',{class:'mp-legend-item'},h('i',{class:'mp-swatch mp-oi-'+cls,'aria-hidden':'true'}),label)));
}
/** A Pulse figure opened here: the list must hold exactly the names the figure counted. While the view (day, scan,
 * window) is the one the link was opened on and no other filter narrows the list, the count is checked against the
 * figure Pulse showed; a difference is said out loud rather than hidden. */
function vfCheck(a) {
  const f = state.stocks, w = f.want;
  if (!f.vf || !VF[f.vf]) return null;
  const n = present(a).filter((m) => VF[f.vf].test(m, a)).length;
  const same = w && w.key === viewKey() && isNum(w.n);
  const narrowed = f.sector || f.industry || f.pat || f.ty || f.q || f.side !== 'all' || Object.keys(f.ranges || {}).length;
  if (same && !narrowed && n !== w.n) return h('span', { class: 'fchk warn', title: 'Please tell Claude: the list and the Pulse figure should always agree.' }, `Pulse showed ${w.n}; ${n} match here`);
  return h('span', { class: 'fchk', title: same ? 'The same count as the figure you clicked on Pulse' : 'Names that pass this filter at the scan in view' },
    h('b', { text: String(n) }), ` name${n === 1 ? '' : 's'}${same && !narrowed ? ' · matches Pulse' : ''}`);
}
/** The filters in force, each as a label that clears itself. A drill-down from Pulse lands here as one of these. */
function activeChips(a) {
  const f = state.stocks, d = D(), sc0 = d.scans[a], out = [];
  const add = (txt, clear) => out.push(h('button', { type: 'button', class: 'fchip', 'aria-label': `Remove filter: ${txt}`, onclick: () => { clear(); redrawStocks(); } }, h('span', { text: txt }), icon(ICON.close, 11)));
  const PATL = { addnow: 'Unusual additions', rednow: 'Unusual reductions' };
  if (f.vf && VF[f.vf]) add(vfLabel(f.vf), () => { f.vf = ''; f.want = null; f.sort = null; });
  if (f.pat) add(PATL[f.pat] ? `${PATL[f.pat]} · ${sc0.range}` : (PAT_FILTERS.find((x) => x[0] === f.pat) || [, f.pat])[1], () => { f.pat = ''; });
  if (f.ty) add(f.ty, () => { f.ty = ''; });
  if (f.sector) add(f.sector, () => { f.sector = ''; f.industry = ''; });
  if (f.industry) add(f.industry, () => { f.industry = ''; });
  if (f.q) add(`“${f.q}”`, () => { f.q = ''; });
  return out.length ? h('div', { class: 'fchips', role: 'group', 'aria-label': 'Filters in force' }, ...out, vfCheck(a)) : null;
}
function filterColumns(cols,a) {
  return [...cols,
    {key:'adds',label:'OI additions',get:m=>m.d.add_k[a]},
    {key:'reds',label:'OI reductions',get:m=>m.d.red_k[a]},
    {key:'steady',label:'Steady OI',get:m=>m.d.pat_steady?.[a] == null ? null : Number(!!m.d.pat_steady[a])},
    {key:'location',label:'Price location',get:m=>val(m,'above_pd_high',a)===1?'Above PDH':val(m,'above_pd_low',a)===0?'Below PDL':val(m,'above_pd_vwap',a)===1?'Above PDV':val(m,'above_pd_vwap',a)===0?'Below PDV':null},
  ];
}
function tableCard(rows, a, side, thr, bar, universeCount) {
  const d = D(), f = state.stocks, cols = colDefs(a, side);
  const TBL = cols.map(c=>c.fixed?c.w+'px':`minmax(${c.w}px, ${c.max?c.max+'px':(c.fr||1)+'fr'})`).join(' ');
  const srt = f.sort;
  const head = h('div', { class: 'st-head', role:'row', style: { gridTemplateColumns: TBL } }, ...cols.map((c) => {
    const on = srt ? srt.key === c.key : (side !== 'all' && c.key === 'tier') || (side === 'all' && c.key === 'price');
    const dir = srt ? srt.dir : -1;
    return h('div',{class:'mp-colhead '+(c.r?'mp-num-head':c.key==='sym'?'mp-symbol-head':'mp-cat-head'),'data-column':c.key,role:'columnheader','aria-sort':on?(dir<0?'descending':'ascending'):'none'},h('button', { type:'button', class:'th'+(c.r?' r':'')+(on?' on':''),title:c.label,'aria-label':'Sort '+c.label,onclick:()=>{f.sort={key:c.key,dir:on?-dir:c.key==='sym'?1:-1};redrawStocks();}},
      h('span',{class:'mp-head-label',text:c.short||c.label}),on?h('span',{class:'mp-sort-mark','aria-hidden':'true',text:dir<0?'↓':'↑'}):null),
      h('button',{type:'button',class:'mp-colfilter'+(f.ranges?.[c.key==='loc'?'location':c.key]?' active':''),title:'Filter '+c.label,'aria-label':'Filter '+c.label,onclick:()=>{const sel=document.querySelector('.mp-filter-builder select[aria-label="Filter metric"]');if(sel){const panel=sel.closest('details');if(panel)panel.open=true;f.filterOpen=true;sel.value=c.key==='loc'?'location':c.key;sel.dispatchEvent(new Event('change'));sel.focus();}}},icon('M2 3h12L9 8v5l-2 1V8z',12)));
  }));
  const rowNode = (m,index) => {
    const p = val(m, 'price_pct', a), l = m.d.loc[a], oi = val(m, 'oi_pct', a);
    const tier = side !== 'all'
      ? h('span', {}, h('b', { text: m.d[side][a] === 2 ? 'Strong' : 'Base' }), h('span', { class: 'muted', text: ` · ${m.d[side + '_streak'][a]}` }))
      : null;
    // every stock opens its card in a new browser tab (1 Dec 2026, Arhaan), on this same scan and window
    const row=h('div', { class: 'hrow st-row', style: { gridTemplateColumns: TBL }, role:'row','data-symbol':m.sym,'data-alt':String(index%2),'aria-rowindex':index+3, onclick: ev => { if (!ev.target.closest('a,button')) openStock(m.sym); } },
      h('span', {class:'sym-cell'}, h('span',{class:'mp-symbol-line'},
        h('a',{class:'sym',href:linkTo('stock',{sym:m.sym}),target:'_blank',rel:'noopener',text:m.sym}),
        h('a',{class:'mp-chart-link',href:'/chart?'+new URLSearchParams({instrument:'NSE:'+m.sym,interval:d.tf,...(state.follow&&state.win.mode!=='snap'&&d.date===state.meta.today_ist&&a===d.T-1?{}:{day:d.date,...(d.scans[a].eod?{}:{slot:d.scans[a].candles-1})})}),target:'_blank',rel:'noopener',title:'Open full chart','aria-label':'Open '+m.sym+' chart'},icon('M2 2v12h12M4 10l3-4 3 2 4-5',14))),
        h('span',{class:'sub',title:m.sector,text:m.sector})),
      h('span', {}, m.klass === 'unmapped' ? h('span', { class: 'muted small', text: 'n/a' }) : pill(st(groupOf(m, 'sector'), a), `${m.sector} (sector)`, { sm: true })),
      h('span', {}, m.klass === 'unmapped' ? h('span', { class: 'muted small', text: 'n/a' }) : pill(st(groupOf(m, 'industry'), a), `${m.industry} (industry)`, { sm: true })),
      h('span', { class: 'r b ' + (!isNum(p) || p === 0 ? '' : p > 0 ? 'c-up' : 'c-dn'), title: mNow(m, 'dprice', a) == null ? '' : `${rawSigned(mNow(m, 'dprice', a), 1)} pts ${isMulti() ? 'over the picked candles' : 'in the last candle'}`, text: fmtPx(p) }),
      (() => { const q = ocPct(m, a); return h('span', { class: 'r', title: 'Open → close: today’s open to this scan’s close' }, isNum(q) ? h('span', { class: 'ocv ' + (q > 0.05 ? 'up' : q < -0.05 ? 'down' : ''), text: fmtPx(q) }) : '–'); })(),
      h('span', {class:'r b mp-net-oi '+(!isNum(oi)||oi===0?'muted':oi>0?'c-up':'c-dn'),title:'Net OI change: positive = additions, negative = reductions; not a price-direction signal',text:rawSigned(oi,2,'%')}),
      ...rotationCells(m),
      locCell(m, a),
      oiDayCell(m, a),
      tier);
    for(let i=0;i<row.children.length;i++){row.children[i].dataset.label=cols[i].short||cols[i].label;row.children[i].setAttribute('role',i===0?'rowheader':'cell');}
    return row;
  };
  /* Signal predicates remain the existing backend-defined rules. */
  const exp = h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
    const out = [['symbol', 'sector', 'industry', 'price_pct', 'open_to_close_pct', 'last_candle_pts', 'location', 'rvol', 'oi_pct', 'delta_oi_pct', 'oi_added_pct_now', 'oi_reduced_pct_now', 'unusual_add_candles', 'unusual_cut_candles', 'candles_counted', 'oi_added_pct_peak', 'oi_reduced_pct_peak', 'doi_k', 'avg_oi_added_k', 'ov_pct_of_avg', 'ov_fut_pct', 'ov_cash_pct', 'build_up', 'build_up_since', 'signal', 'group_emergence', 'momentum', 'rs20_pct', 'rs5_pct', 'rotation_session']];
    for (const m of rows) {
      const r = typeRun(m, a);
      out.push([m.sym, m.sector, m.industry, val(m, 'price_pct', a), ocPct(m, a)?.toFixed(2) ?? '', mNow(m, 'dprice', a), m.d.loc[a] == null ? '' : LOC_LABEL[m.d.loc[a]], val(m, 'rvol_pct', a), val(m, 'oi_pct', a), mNow(m, 'doi', a),
        val(m, 'oi_added_pct', a), val(m, 'oi_reduced_pct', a), m.d.add_k[a], m.d.red_k[a], (m.d.ev_den || m.d.ev_obs)[a], m.d.add_pk[a], m.d.red_pk[a], val(m, 'doi_k', a), val(m, 'avg_oi_added_k', a), val(m, 'ov_pct_avg', a), val(m, 'ov_fut_pct', a), val(m, 'ov_cash_pct', a), r.now || '', r.since || '', signal(m, a)?.text || '', rot(m, 'group_emergence') ?? '', rot(m, 'momentum') ?? '', rot(m, 'rs20_pct') ?? '', rot(m, 'rs5_pct') ?? '', ROT.snapshot?.session || '']);
    }
    downloadCSV(`${side}_${d.date}_${d.scans[a].label.replace(':', '')}.csv`, out);
  } }, icon(ICON.grid), 'Export CSV');
  const chips=activeChips(a), ROW=ledgerRowHeight(side), compact=compactLedger(), groups=[['Instrument',1],['Intraday regime',2],['Price & OI',3],['Leadership · Rotation',4],['Location & participation',2]];
  if(side!=='all')groups.push(['Signal',1]);
  const groupHead=h('div',{class:'mp-group-head',role:'row',style:{gridTemplateColumns:TBL}},
    ...groups.map(([label,n])=>h('span',{style:{gridColumn:'span '+n},role:'columnheader','aria-colspan':n,text:label})));
  const sticky=h('div',{class:'mp-ledger-head'},groupHead,head);
  const layer=h('div',{class:'mp-virtual-layer',style:{height:rows.length*ROW+'px'}});
  const inner=h('div',{class:'st',style:{minWidth:compact?'0':(cols.reduce((q,c)=>q+c.w,0)+5*(cols.length-1)+16)+'px','--mp-row-height':ROW+'px'},role:'table','aria-rowcount':rows.length+2},
    sticky,layer,rows.length?null:h('div',{class:'empty-row',text:'No stocks match this view.'}));
  const scroll=h('div',{class:'st-scroll mp-ledger-scroll',tabindex:0,'aria-label':'Stock ledger'},inner);
  let range={first:-1,end:-1}, nodes=new Map(), raf=0;
  const paint=()=>{
    const next=virtualRange(rows.length,scroll.scrollTop,Math.max(0,(scroll.clientHeight||600)-(compact?0:58)),ROW,compact?2:6);
    if(next.first===range.first&&next.end===range.end)return;
    range=next;const visible=new Map();
    for(let i=range.first;i<range.end;i++){
      let node=nodes.get(i);
      if(!node){node=rowNode(rows[i],i);node.style.top=i*ROW+'px';}
      visible.set(i,node);
    }
    for(const [i,node] of nodes)if(!visible.has(i))node.remove();
    // Preserve visual and keyboard order while retaining overlapping row nodes.
    let cursor=layer.firstElementChild;
    for(const node of visible.values()){
      if(node===cursor)cursor=cursor.nextElementSibling;
      else layer.insertBefore(node,cursor);
    }
    nodes=visible;
    scroll.dataset.renderedRows=String(nodes.size);
  };
  scroll._paint=paint;
  scroll.addEventListener('scroll',()=>{if(!raf)raf=requestAnimationFrame(()=>{raf=0;paint();});},{passive:true});
  // The first paint happens while detached; subsequent paint uses actual viewport.
  paint();
  const sortKey=f.sort?.key||(side==='all'?'price':'tier'), sortDir=f.sort?.dir||-1;
  const mobileSort=h('div',{class:'mp-mobile-sort'},h('label',{class:'mp-field-label'},'Sort by',
    h('select',{class:'select','aria-label':'Mobile sort metric',onchange:e=>{f.sort={key:e.target.value,dir:sortDir};redrawStocks();}},
      ...cols.map(c=>h('option',{value:c.key,selected:c.key===sortKey,text:c.label})))),
    h('button',{type:'button',class:'mp-tool-btn','aria-label':sortDir<0?'Switch to ascending sort':'Switch to descending sort',onclick:()=>{f.sort={key:sortKey,dir:-sortDir};redrawStocks();}},sortDir<0?'↓ Descending':'↑ Ascending'));
  const card=h('section',{class:'card stk-tbl mp-terminal'+(compact?' mp-terminal-mobile':''),id:'all-stocks','aria-labelledby':'all-stocks-h'},
    h('div',{class:'mp-terminal-title'},h('div',{class:'mp-title-lockup'},h('span',{class:'mp-kicker',text:'NSE / EQUITY MONITOR'}),h('div',{class:'mp-title-line'},h('h1',{id:'all-stocks-h',text:'All Stocks'}),h('span',{class:'mp-count'},h('b',{text:String(rows.length)}),' / '+universeCount+' instruments'))),
      h('div',{class:'mp-clocks'},h('span',{class:'mp-clock'},'Market ',h('b',{text:d.date+' · '+d.scans[a].range+' IST'})),rotationStatus())),
    h('div',{class:'tbl-bar mp-terminal-tools'},bar,rangeControls({h,f,cols:filterColumns(cols,a),store,render:redrawStocks}),exp,mobileSort),
    chips,rangeChips({h,f,cols:filterColumns(cols,a),render:redrawStocks}),
    scroll,h('div',{class:'mp-terminal-footer'},pulseLegend(),h('span',{class:'mp-footer-note',text:'OI direction ≠ price direction · select a stock for detail'})));
  return card;
}
