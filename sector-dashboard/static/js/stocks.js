// Stocks: the conviction map (Price % against RVOL), the stock detail, and the signal tables.
import {
  state, D, A, cfg, st, val, idxs, xsNow, present, code, pill, groupOf, signal, eventCells, seismo, evText, evThr, candleLabel, buildType, TYPE_COLOR, hasOV,
  section, pageHead, seg, codeChip, arrow, ladder, rvBar, openStock, goSector, hooks, store,
  h, v, mixc, isNum, fmtSigned, fmt, pcs, hhmm, hover, icon, ICON, clamp,
} from './core.js';
import { scatter, miniLine } from './charts.js';
import { LOC_LABEL, LOC_LONG, downloadCSV, s, svgEl } from './util.js';

const TBL_OV = '150px 100px 100px 112px 52px 92px 80px 72px 88px 88px 64px 68px 88px';
const TBL_NO = '150px 100px 100px 112px 52px 92px 96px 80px 104px 104px 96px';
let TBL = TBL_OV;
export function renderStocks(el, later) {
  const d = D(), a = A(), f = state.stocks, thr = cfg().rvol_active;
  const base = present(a);
  const nb = base.filter((m) => m.d.bull[a]).length, ns = base.filter((m) => m.d.bear[a]).length;
  const secs = [...new Set(base.map((m) => m.sector))].sort();
  const q = f.q.trim().toUpperCase();
  const match = (m) => (!f.sector || m.sector === f.sector) && (!q || m.sym.includes(q) || (m.desc || '').toUpperCase().includes(q));
  const side = f.side;
  let rows = base.filter((m) => (side === 'all' || m.d[side][a]) && match(m));
  rows = sortRows(rows, a, side);
  if (!f.sel || !d.stockBy[f.sel] || !d.stockBy[f.sel].pres[a]) f.sel = rows[0]?.sym || base[0]?.sym || null;
  const search = h('label', { class: 'search' }, icon(ICON.search, 14), h('input', { type: 'search', placeholder: 'Symbol or name', value: f.q, 'aria-label': 'Search symbol or name',
    oninput: (ev) => { f.q = ev.target.value; clearTimeout(renderStocks.tm); renderStocks.tm = setTimeout(() => { hooks.render(); const i = document.querySelector('.search input'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 200); } }));
  const sel = h('select', { class: 'select', 'aria-label': 'Sector filter', onchange: (ev) => { f.sector = ev.target.value; hooks.render(); } },
    h('option', { value: '', text: 'All sectors' }), ...secs.map((x) => h('option', { value: x, text: x, selected: x === f.sector })));
  const controls = h('div', { class: 'ctrls' },
    seg([{ v: 'bull', t: 'Bullish', n: nb, dot: v('up') }, { v: 'bear', t: 'Bearish', n: ns, dot: v('down') }, { v: 'all', t: 'All stocks', n: base.length }], side,
      (k) => { f.side = k; f.showAll = false; f.sort = null; store.set('side', k); hooks.render(); }, 'Signal list', 'lg'), sel, search);
  el.replaceChildren(pageHead('Stocks', 'Which names have direction, location and activity agreeing?', controls));
  const top = h('div', { class: 'row2' });
  top.append(convictionCard(base.filter(match), later));
  if (f.panel && f.sel) top.append(detailCard(d.stockBy[f.sel], later));
  el.append(top, tableCard(rows, a, side, thr));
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
function convictionCard(names, later) {
  const a = A(), thr = cfg().rvol_active, box = h('div', { class: 'chart-box conv' });
  const pts = names.map((m) => {
    const p = val(m, 'price_pct', a), rv = val(m, 'rvol_pct', a), sg = signal(m, a);
    return { sym: m.sym, x: p, y: rv, cls: sg ? sg.side : 'none', strong: !!(sg && sg.strong), sel: m.sym === state.stocks.sel, m };
  }).filter((p) => isNum(p.x) && isNum(p.y));
  const lab = (cls) => pts.filter((p) => p.cls === cls && p.strong).sort((p, q) => q.y - p.y).slice(0, 5);
  const extreme = [...pts].sort((p, q) => q.y - p.y).slice(0, 2);
  for (const p of [...lab('bull'), ...lab('bear'), ...extreme]) p.label = true;
  const nb = pts.filter((p) => p.cls === 'bull').length, ns = pts.filter((p) => p.cls === 'bear').length;
  const card = section('Conviction map', `Every stock by its move on the day and how busy it is. The rule is the picture: top right is up on heavy volume, top left is down on heavy volume. Filled dots also pass the VWAP test.`, null, box,
    h('div', { class: 'card-f' }, h('span', { class: 'legend' },
      h('span', { class: 'lk' }, h('i', { class: 'dot', style: { background: v('up') } }), `Bullish ${nb}`),
      h('span', { class: 'lk' }, h('i', { class: 'dot', style: { background: v('down') } }), `Bearish ${ns}`),
      h('span', { class: 'lk' }, h('i', { class: 'dot hollow' }), 'Neither: direction, VWAP and RVOL disagree'),
      h('span', { class: 'lk' }, h('i', { class: 'dot ringed' }), 'Strong: beyond yesterday’s high or low'))));
  card.classList.add('grow15');
  later.push(() => scatter(box, { points: pts, threshold: thr, height: 440,
    onPick: (sym) => { state.stocks.sel = sym; state.stocks.panel = true; hooks.render(); },
    tip: (p) => [`${p.sym} · ${p.m.sector}`, [{ label: 'Price %', value: fmtSigned(p.x, 2, '%') }, { label: 'RVOL', value: fmt(p.y, 0) }, { label: 'location', value: p.m.d.loc[a] == null ? '–' : LOC_LABEL[p.m.d.loc[a]] },
      { label: 'signal', value: p.cls === 'none' ? 'none' : signal(p.m, a).text }], 'Click for the stock detail.'] }));
  return card;
}

// ---------------------------------------------------------------- stock detail
function detailCard(m, later) {
  const d = D(), a = A(), N = d.scans[a].candles, thr = cfg().rvol_active;
  const sg = signal(m, a), sx = st(groupOf(m, 'sector'), a), ix = st(groupOf(m, 'industry'), a);
  const p = val(m, 'price_pct', a), rv = val(m, 'rvol_pct', a), oi = val(m, 'oi_pct', a), l = m.d.loc[a];
  const tile = (label, main, sub) => h('div', { class: 'dtile' }, h('span', { class: 'dt-l', text: label }), h('span', { class: 'dt-v' }, ...[].concat(main)), sub ? h('span', { class: 'dt-s', text: sub }) : null);
  const ea = eventCells(m, 'add', a), er = eventCells(m, 'red', a), thrE = evThr();
  const reading = (x, word2) => (!isNum(x) ? 'blank in this scan: no valid ΔOI or no average yet' : x === 0 ? `this candle did not ${word2} OI`
    : `${(x / 100).toFixed(2)}× its average${x > thrE ? ': unusual' : ''}`);
  const nowTile = (label, ev, word2, hue) => tile(label, isNum(ev.now) ? h('span', { style: { color: ev.now > thrE ? v(hue) : null }, text: String(Math.round(ev.now)) }) : h('span', { class: 'muted', text: 'n/a' }), reading(ev.now, word2));
  const kTile = (label, ev) => tile(label, [ev.total == null ? '–' : String(ev.total), h('span', { class: 'of', text: ` /${ev.den}` })],
    !ev.den ? 'no readings yet' : `${pcs(ev.total ?? 0, ev.den)} of ${ev.src ? "today's candles" : 'candles read'}${isNum(ev.peak) && ev.peak > thrE ? ` · largest ${(ev.peak / 100).toFixed(1)}×` : ''}`);
  const tiles = h('div', { class: 'dtiles' },
    tile('Price %', [fmtSigned(p, 2, '%'), arrow(p)], m.d.dprice[a] != null ? `${fmtSigned(m.d.dprice[a], 2)} pts in the last candle` : 'vs previous close'),
    tile('RVOL', fmt(rv, 0), !isNum(rv) ? '' : rv > thr ? 'busier than normal' : 'at or below normal'),
    tile('Location', [ladder(l), l == null ? '–' : LOC_LABEL[l]], l == null ? '' : ['at or below yesterday’s low', 'inside yesterday’s range, below its VWAP', 'inside yesterday’s range, above its VWAP', 'above yesterday’s high'][l]),
    tile('OI %', fmtSigned(oi, 2, '%'), m.d.doi[a] != null ? `${fmtSigned(m.d.doi[a], 2)} pts since the previous scan` : 'net, near + next futures, vs the previous session'),
    nowTile('OI added %', ea, 'add', 'oiadd'),
    nowTile('OI reduced %', er, 'cut', 'oired'),
    kTile('Unusual adds', ea),
    kTile('Unusual cuts', er),
    hasOV(a) ? tile('OV % futures', fmtSigned(val(m, 'ov_fut_pct', a), 1, '%'), 'OI change ÷ futures volume') : null,
    hasOV(a) ? tile('OV % cash', fmtSigned(val(m, 'ov_cash_pct', a), 1, '%'), 'OI change ÷ cash volume') : null);
  const c1 = h('div', {}), c2 = h('div', {}), c3 = h('div', {});
  const through = h('div', { class: 'dblock' }, h('div', { class: 'eyebrow', text: 'Through the day' }),
    h('div', { class: 'tri' }, h('div', {}, h('div', { class: 'eyebrow sm', text: 'Price %' }), c1), h('div', {}, h('div', { class: 'eyebrow sm', text: 'RVOL' }), c2), h('div', {}, h('div', { class: 'eyebrow sm', text: 'OI %' }), c3)));
  const slots = Math.max(1, d.cols.length);
  const axisTicks = h('div', { class: 'eaxis' }, ...[1, 3, 5].map((hr) => { const mm = d.open + 45 + (hr - 1) * 60; return h('span', { style: { left: `${(100 * (mm - d.open)) / (d.close - d.open)}%` }, text: hhmm(mm) }); }));
  const unread = ea.cells.filter((x) => x == null).length;
  const rec = h('div', { class: 'dblock' }, h('div', { class: 'dblock-h' }, h('div', { class: 'eyebrow', text: 'OI recurrence' }), h('span', { class: 'muted small', text: `how often and how big · one bar per candle · dashed line = its average (${thrE})` })),
    h('div', { class: 'erow' }, h('span', { text: 'Added' }), seismo(ea, { w: 350, h: 30, slots }), h('b', { title: evText(ea), text: ea.total == null ? '–' : `${ea.total}/${ea.den}` })),
    h('div', { class: 'erow' }, h('span', { text: 'Reduced' }), seismo(er, { w: 350, h: 30, slots }), h('b', { title: evText(er), text: er.total == null ? '–' : `${er.total}/${er.den}` })),
    h('div', { class: 'erow axis' }, h('span'), axisTicks, h('span')),
    h('div', { class: 'muted small', text: `${evText(ea)}.` }),
    unread ? h('div', { class: 'warn small', text: ea.src
      ? `${unread} candle${unread === 1 ? ' was' : 's were'} not uploaded (dashed), so ${unread === 1 ? 'its size is' : 'their sizes are'} unknown. Screener 2's count still includes ${unread === 1 ? 'it' : 'them'}; a tinted slot means its run held an unusual candle.`
      : `${unread} candle${unread === 1 ? ' was' : 's were'} not uploaded (dashed), so ${unread === 1 ? 'its' : 'their'} OI reading${unread === 1 ? ' is' : 's are'} unknown, not zero.` }) : null,
    m.d.ev_both[a] ? h('div', { class: 'warn small', text: 'This scan shows both OI added % and OI reduced % above zero, which one candle cannot do; the reading is left out.' }) : null);
  const ty = buildType(p, oi);
  const card = h('section', { class: 'card detail growd' },
    h('div', { class: 'det-h' }, h('div', {}, h('div', { class: 'det-t' }, h('h2', { text: m.sym }), h('span', { text: m.desc })),
      h('div', { class: 'det-s', text: `${m.sector} · ${m.industry}${m.klass === 'unmapped' ? ' (not in the sector map)' : ''}` })),
    h('button', { type: 'button', class: 'iconbtn', 'aria-label': 'Close stock detail', title: 'Close stock detail', onclick: () => { state.stocks.panel = false; hooks.render(); } }, icon(ICON.close, 15))),
    h('div', { class: 'det-pills' },
      sg ? h('span', { class: 'sigpill', style: { background: mixc(sg.sg > 0 ? 'up' : 'down', 20), borderColor: mixc(sg.sg > 0 ? 'up' : 'down', 40) } }, h('i', { style: { background: sg.sg > 0 ? v('up') : v('down') } }), sg.long)
        : h('span', { class: 'sigpill none' }, h('i', {}), 'No signal: direction, VWAP and RVOL disagree'),
      m.klass === 'unmapped' ? null : h('span', { class: 'pl', text: 'Sector' }), m.klass === 'unmapped' ? null : pill(sx, `${m.sector} (sector)`, { sm: true }),
      m.klass === 'unmapped' ? null : h('span', { class: 'pl', text: 'Industry' }), m.klass === 'unmapped' ? null : pill(ix, `${m.industry} (industry)`, { sm: true }),
      ty ? h('span', { class: 'ty' }, h('i', { style: { background: TYPE_COLOR[ty] } }), h('span', { text: ty })) : null),
    h('div', { class: 'det-body' }, tiles, a > 0 ? through : null, rec));
  if (a > 0) {
    const xs = idxs(), vals = (key) => xs.map((t) => (m.pres[t] ? val(m, key, t) : null));
    later.push(() => {
      const base = { open: d.open, close: d.close, xs: xsNow(), height: 74, ml: 30 };
      miniLine(c1, { ...base, values: vals('price_pct'), ref: 0, signed: true, minSpan: 1, tickFmt: (t) => (t === 0 ? '0' : fmtSigned(t, Math.abs(t) < 1 ? 1 : 0, '%')) });
      miniLine(c2, { ...base, values: vals('rvol_pct'), ref: thr, color: v('rvol'), area: false, minSpan: 60, tickFmt: (t) => String(Math.round(t)) });
      miniLine(c3, { ...base, values: vals('oi_pct'), ref: 0, signed: true, up: v('oiadd'), down: v('oired'), minSpan: 1, tickFmt: (t) => (t === 0 ? '0' : fmtSigned(t, Math.abs(t) < 1 ? 1 : 0, '%')) });
    });
  }
  return card;
}

// ---------------------------------------------------------------- the signal table
function colDefs(a, side) {
  const N = D().scans[a].candles;
  const sc = (m, lvl) => (m.klass === 'unmapped' ? null : st(groupOf(m, lvl), a).score ?? null);
  const cols = [
    { key: 'sym', label: 'Symbol · sector', get: (m) => m.sym },
    { key: 'ssc', label: 'Sector score', get: (m) => sc(m, 'sector') },
    { key: 'isc', label: 'Industry score', get: (m) => sc(m, 'industry') },
    { key: 'price', label: 'Price %', r: true, get: (m) => val(m, 'price_pct', a) },
    { key: 'dp', label: 'Last', r: true, get: (m) => m.d.dprice[a] },
    { key: 'loc', label: 'Location', get: (m) => m.d.loc[a] },
    { key: 'rvol', label: 'RVOL', get: (m) => val(m, 'rvol_pct', a) },
    { key: 'oi', label: 'OI %', r: true, get: (m) => val(m, 'oi_pct', a) },
    { key: 'add', label: 'Unusual adds', r: true, get: (m) => m.d.add_k[a] },
    { key: 'red', label: 'Unusual cuts', r: true, get: (m) => m.d.red_k[a] },
    hasOV(a) && { key: 'ovf', label: 'OV fut', r: true, get: (m) => val(m, 'ov_fut_pct', a) },
    hasOV(a) && { key: 'ovc', label: 'OV cash', r: true, get: (m) => val(m, 'ov_cash_pct', a) },
  ].filter(Boolean);
  if (side === 'all') cols.push({ key: 'ty', label: 'Build-up', get: (m) => buildType(val(m, 'price_pct', a), val(m, 'oi_pct', a)) });
  else cols.push({ key: 'tier', label: 'Tier · held', get: (m) => m.d[side][a] * 1000 + m.d[side + '_streak'][a] });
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
function tableCard(rows, a, side, thr) {
  const d = D(), f = state.stocks, cols = colDefs(a, side), N = cols.N, ov = hasOV(a);
  TBL = ov ? TBL_OV : TBL_NO;
  const maxP = Math.max(1, ...rows.map((m) => Math.abs(val(m, 'price_pct', a) ?? 0)));
  const srt = f.sort;
  const head = h('div', { class: 'st-head', style: { gridTemplateColumns: TBL } }, ...cols.map((c) => {
    const on = srt ? srt.key === c.key : (side !== 'all' && c.key === 'tier') || (side === 'all' && c.key === 'price');
    const dir = srt ? srt.dir : -1;
    return h('button', { type: 'button', class: 'th' + (c.r ? ' r' : '') + (on ? ' on' : ''), onclick: () => { f.sort = { key: c.key, dir: srt && srt.key === c.key ? -srt.dir : c.key === 'sym' || c.key === 'ty' ? 1 : -1 }; hooks.render(); } },
      c.label + (on ? (dir < 0 ? ' ↓' : ' ↑') : ''));
  }));
  const shown = f.showAll ? rows : rows.slice(0, 12);
  const body = shown.map((m) => {
    const p = val(m, 'price_pct', a), l = m.d.loc[a], oi = val(m, 'oi_pct', a);
    const last = cols[cols.length - 1];
    const tail = last.key === 'tier'
      ? h('span', {}, h('b', { text: m.d[side][a] === 2 ? 'Strong' : 'Base' }), h('span', { class: 'muted', text: ` · ${m.d[side + '_streak'][a]}` }))
      : h('span', { class: 'ty' }, h('i', { style: { background: TYPE_COLOR[last.get(m)] || 'transparent' } }), h('span', { text: last.get(m) || '–' }));
    const w = (54 * Math.abs(p ?? 0)) / maxP;
    return h('a', { class: 'hrow st-row' + (m.sym === f.sel ? ' sel' : ''), href: '#', style: { gridTemplateColumns: TBL }, onclick: (ev) => { ev.preventDefault(); f.sel = m.sym; f.panel = true; hooks.render(); window.scrollTo({ top: 0, behavior: 'smooth' }); } },
      h('span', { class: 'sym-cell' }, h('span', { class: 'sym', text: m.sym }), h('span', { class: 'sub' }, h('span', { text: m.sector }))),
      h('span', {}, m.klass === 'unmapped' ? h('span', { class: 'muted small', text: 'n/a' }) : pill(st(groupOf(m, 'sector'), a), `${m.sector} (sector)`, { sm: true })),
      h('span', {}, m.klass === 'unmapped' ? h('span', { class: 'muted small', text: 'n/a' }) : pill(st(groupOf(m, 'industry'), a), `${m.industry} (industry)`, { sm: true })),
      h('span', { class: 'pbar' }, h('span', { class: 'trk' }, h('i', { style: { width: w.toFixed(1) + 'px', background: (p ?? 0) >= 0 ? v('up') : v('down') } })), h('b', { text: fmtSigned(p, 2, '%') })),
      h('span', { class: 'r muted2', text: m.d.dprice[a] == null ? '–' : fmtSigned(m.d.dprice[a], 2) }),
      h('span', { class: 'pd', title: l == null ? '' : LOC_LONG[l] }, ladder(l), h('span', { text: l == null ? '–' : LOC_LABEL[l] })),
      h('span', {}, rvBar(val(m, 'rvol_pct', a), 40)),
      h('span', { class: 'r b', text: fmtSigned(oi, 2, '%') }),
      kCell(m, 'add', a), kCell(m, 'red', a),
      ov ? h('span', { class: 'r', text: fmtSigned(val(m, 'ov_fut_pct', a), 1, '%') }) : null,
      ov ? h('span', { class: 'r', text: fmtSigned(val(m, 'ov_cash_pct', a), 1, '%') }) : null,
      tail);
  });
  const rules = {
    bull: `Up on the day, above yesterday’s VWAP and RVOL above ${thr}. Strong when also above yesterday’s high. OI sits beside it but never decides the label.`,
    bear: `Down on the day, at or below yesterday’s VWAP and RVOL above ${thr}. Strong when also at or below yesterday’s low. OI sits beside it but never decides the label.`,
    all: 'Every stock in the scan. Click a column to sort, a row for the stock detail.',
  };
  const title = `${side === 'bull' ? 'Bullish' : side === 'bear' ? 'Bearish' : 'All stocks'} at ${d.scans[a].time}`;
  const exp = h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
    const out = [['symbol', 'sector', 'industry', 'price_pct', 'last_candle_pts', 'location', 'rvol', 'oi_pct', 'delta_oi_pct', 'oi_added_pct_now', 'oi_reduced_pct_now', 'unusual_add_candles', 'unusual_cut_candles', 'candles_counted', 'oi_added_pct_peak', 'oi_reduced_pct_peak', 'ov_fut_pct', 'ov_cash_pct', 'signal']];
    for (const m of rows) out.push([m.sym, m.sector, m.industry, val(m, 'price_pct', a), m.d.dprice[a], m.d.loc[a] == null ? '' : LOC_LABEL[m.d.loc[a]], val(m, 'rvol_pct', a), val(m, 'oi_pct', a), m.d.doi[a],
      val(m, 'oi_added_pct', a), val(m, 'oi_reduced_pct', a), m.d.add_k[a], m.d.red_k[a], (m.d.ev_den || m.d.ev_obs)[a], m.d.add_pk[a], m.d.red_pk[a], val(m, 'ov_fut_pct', a), val(m, 'ov_cash_pct', a), signal(m, a)?.text || '']);
    downloadCSV(`${side}_${d.date}_${d.scans[a].time.replace(':', '')}.csv`, out);
  } }, icon(ICON.grid), 'Export CSV');
  const order = side === 'all' ? 'sorted by Price %' : 'Strong first, then the longest run, then the largest move';
  return section(title, rules[side], exp,
    h('div', { class: 'st-scroll' }, h('div', { class: 'st' }, head, ...body, rows.length ? null : h('div', { class: 'empty-row', text: side === 'all' ? 'No stocks match.' : `No ${side === 'bull' ? 'bullish' : 'bearish'} stocks at ${d.scans[a].time}.` }))),
    h('div', { class: 'card-f' }, h('span', { text: `Showing ${shown.length} of ${rows.length} ${side === 'bull' ? 'bullish' : side === 'bear' ? 'bearish' : ''} name${rows.length === 1 ? '' : 's'}${f.sort ? '' : ' · ' + order}` }),
      rows.length > 12 ? h('button', { type: 'button', class: 'btn ghost', onclick: () => { f.showAll = !f.showAll; hooks.render(); } }, f.showAll ? 'Show the first 12' : `Show all ${rows.length}`) : null));
}
