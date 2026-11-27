// Sectors: drill down (sector -> industry -> every stock, OI first), rotation through the day,
// the scorecard, and one card per sector.
import {
  state, D, A, cfg, st, val, mkt, idxs, series, xsNow, present, sectorRows, industryRows, code, pill, scoreMeta, whyText, buildType, TYPE_COLOR, signal, eventCells, seismo, evText, oiReading, evThr, hasOV,
  section, pageHead, seg, codeChip, arrow, udPair, legendKey, ladder, rvBar, goSector, openStock, hooks, store,
  h, v, mixc, isNum, fmtSigned, fmt, pcs, hhmm, hover, icon, ICON, clamp,
} from './core.js';
import { miniLine, spark } from './charts.js';
import { tint, PD_RANGE, LOC_LONG, downloadCSV } from './util.js';

/** Sectors in the order every view on this page uses: net breadth share, then median Price %;
 * thin sectors after the main ones, Unmapped last. `get` swaps in another measure. */
export function rankRows(rows, get = (x) => (x.n ? (x.up - x.down) / x.n : null)) {
  const k = (r) => (r.unmapped ? 2 : r.thin ? 1 : 0);
  return [...rows].sort((p, q) => k(p) - k(q) || (get(q.x) ?? -1e9) - (get(p.x) ?? -1e9) || (q.x.med ?? -1e9) - (p.x.med ?? -1e9));
}
export function renderSectors(el, later) {
  const rows = rankRows(sectorRows());
  if (!state.sector || !rows.some((r) => r.key === state.sector)) { state.sector = rows[0]?.key || null; state.industry = ''; }
  el.replaceChildren(
    pageHead('Sectors', 'Pick a sector, open an industry, decide. Then see which groups move together, which are turning, and whether OI is building there.'),
    h('div', { id: 'drill' }, drillCard(rows)),
    rotationCard(rows),
    scorecard(rows),
    cardsSection(rows, later),
  );
}

// ---------------------------------------------------------------- drill down
const SORTS = { sym: 'Symbol', oi: 'OI %', k: 'unusual additions', ax: 'OI added % now', rx: 'OI reduced % now', r: 'unusual reductions', d: 'OI change since the previous scan', rv: 'RVOL', ovf: 'OV % futures', ovc: 'OV % cash', p: 'Price %', vw: 'VWAP', loc: 'PD range', ty: 'Build-up' };
const DRILL_COLS_OV = '146px 76px 170px 64px 70px 52px 62px 88px 62px 64px 82px 64px 104px 104px';
const DRILL_COLS_NO = '146px 76px 170px 64px 70px 52px 62px 110px 82px 64px 104px 104px';
let DRILL_COLS = DRILL_COLS_OV;
function drillCard(rows) {
  const d = D(), a = A(), N = d.scans[a].candles;
  const cur = rows.find((r) => r.key === state.sector);
  if (!cur) return section('Drill down', 'No sectors in this scan.', null);
  const inds = industryRows(cur.key, a);
  if (state.industry && !inds.some((i) => i.key === state.industry)) state.industry = '';
  const ind = inds.find((i) => i.key === state.industry);
  const g = ind || cur, x = g.x, pm = scoreMeta(x.score);
  const chips = h('div', { class: 'sec-chips', role: 'group', 'aria-label': 'Sector' }, ...rows.map((r) => {
    const on = r.key === cur.key;
    return h('button', { type: 'button', class: 'secb' + (on ? ' on' : '') + (r.thin || r.unmapped ? ' faded' : ''), 'aria-pressed': String(on), title: r.label,
      onclick: () => { state.sector = r.key; state.industry = ''; store.set('sector', r.key); hooks.render(); } },
    h('i', { style: { background: scoreMeta(r.x.score).gc } }), h('span', { class: 'c', text: r.code }), h('span', { class: 'n', text: String(r.x.n) }));
  }));
  const stat = (label, ...val2) => h('span', { class: 'stat' }, h('span', { class: 'stat-l', text: label }), h('span', { class: 'stat-v' }, ...val2));
  const head = h('div', { class: 'drill-h' },
    h('div', {}, h('div', { class: 'crumb' }, codeChip(cur.code), ind ? cur.label : 'Sector · all industries'), h('h3', { text: ind ? ind.label : cur.label })),
    h('div', { class: 'drill-stats' },
      cur.unmapped ? h('span', { class: 'muted small', text: 'not in the sector map' }) : pill(x, `${ind ? ind.label : cur.label}`, {}),
      stat('Names', String(x.n), h('span', { class: 'of', text: ` of ${g.map_n || x.n}` })),
      stat('Up · down', udPair(x.up, x.down)),
      stat('Median price', fmtSigned(x.med, 2, '%')),
      stat('Median net OI', fmtSigned(x.oi_med, 2, '%'))),
    h('p', { class: 'why', text: whyText(x) }));
  const opts = [{ key: '', label: 'All industries', x: cur.x }, ...inds];
  const indChips = h('div', { class: 'ind-chips', role: 'group', 'aria-label': 'Industry' }, ...opts.map((i) => {
    const on = i.key === state.industry, m = scoreMeta(i.x.score);
    return h('button', { type: 'button', class: 'indb' + (on ? ' on' : '') + (i.thin ? ' faded' : ''), 'aria-pressed': String(on), onclick: () => { state.industry = i.key; hooks.render(); } },
      h('span', { class: 'g', style: { color: m.gc }, text: m.g }), i.label, h('span', { class: 'n', text: String(i.x.n) }), h('span', { class: 'n', text: `OI ${fmtSigned(i.x.oi_med, 2, '%')}` }));
  }));
  // the stocks
  const list = present(a).filter((m) => m.sector === cur.key && (!state.industry || m.industry === state.industry));
  const rowsData = list.map((m) => {
    const p = val(m, 'price_pct', a), oi = val(m, 'oi_pct', a), k = m.d.add_k[a], r = m.d.red_k[a], dd = m.d.doi[a], rv = val(m, 'rvol_pct', a);
    const vw = val(m, 'above_pd_vwap', a), loc = m.d.loc[a], ea = eventCells(m, 'add', a), er = eventCells(m, 'red', a);
    return { m, sym: m.sym, oi, k, r, ax: ea.now, rx: er.now, ea, er, d: dd, rv, ovf: val(m, 'ov_fut_pct', a), ovc: val(m, 'ov_cash_pct', a), p, vw, loc, ty: buildType(p, oi) };
  });
  const { key, dir } = state.drillSort;
  rowsData.sort((p, q) => {
    const va = p[key], vb = q[key];
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    if (typeof va === 'string') return va.localeCompare(vb) * dir;
    return (va - vb) * dir || ((q.oi ?? -99) - (p.oi ?? -99));
  });
  const hdr = (k, label, right) => h('button', { type: 'button', class: 'th' + (right ? ' r' : '') + (k === key ? ' on' : ''),
    onclick: () => { state.drillSort = { key: k, dir: k === key ? -dir : (k === 'sym' || k === 'ty' ? 1 : -1) }; hooks.render(); } }, label + (k === key ? (dir < 0 ? ' ↓' : ' ↑') : ''));
  const ov = hasOV(a);
  DRILL_COLS = ov ? DRILL_COLS_OV : DRILL_COLS_NO;
  const table = h('div', { class: 'dt-scroll' }, h('div', { class: 'dt' },
    h('div', { class: 'sticky dt-head' },
      h('div', { class: 'dt-groups', style: { gridTemplateColumns: DRILL_COLS } }, h('span', {}), h('span', { class: 'grp', style: { gridColumn: 'span 6' }, text: 'OPEN INTEREST' }),
        h('span', { class: 'grp', style: { gridColumn: `span ${ov ? 3 : 1}` }, text: 'VOLUME' }), h('span', { class: 'grp', style: { gridColumn: 'span 3' }, text: 'PRICE & LEVELS' }), h('span', {})),
      h('div', { class: 'dt-cols', style: { gridTemplateColumns: DRILL_COLS } }, hdr('sym', 'Symbol'), hdr('oi', 'OI %', true), hdr('k', 'Unusual adds · when'),
        hdr('ax', 'Added %', true), hdr('rx', 'Reduced %', true), hdr('r', 'Cuts', true), hdr('d', 'Δ OI %', true),
        hdr('rv', 'RVOL'), ov ? hdr('ovf', 'OV fut', true) : null, ov ? hdr('ovc', 'OV cash', true) : null, hdr('p', 'Price %', true), hdr('vw', 'VWAP'), hdr('loc', 'PD range'), hdr('ty', 'Build-up'))),
    ...rowsData.map((r) => drillRow(r, N, a)),
    rowsData.length ? null : h('div', { class: 'empty-row', text: 'No stocks in this group at this scan.' })));
  const foot = h('div', { class: 'card-f' },
    h('span', {}, h('b', { text: `${rowsData.length} ${rowsData.length === 1 ? 'stock' : 'stocks'}` }), ` · sorted by ${SORTS[key]}${key === 'sym' || key === 'ty' ? (dir > 0 ? ', A to Z' : ', Z to A') : dir < 0 ? ', highest first' : ', lowest first'} · click any column to re-sort`),
    oiLegend());
  return section('Drill down', 'Pick a sector, then an industry. Every stock, with open interest first: how much OI was added, how consistently, and how busy it is, then price against VWAP and yesterday’s range.',
    h('div', { class: 'legend' }, legendKey(v('oiadd'), 'OI added'), legendKey(v('oired'), 'OI reduced')), chips, head, indChips, table, foot);
}
/** The key under every table that shows the OI readings. */
export function oiLegend() {
  const thr = evThr();
  return h('span', { class: 'legend' },
    h('span', { class: 'lk' }, h('span', { class: 'mini-seis' }, h('i', { style: { height: '5px', background: mixc('ink3', 45) } }), h('i', { style: { height: '9px', background: v('oiadd') } }), h('i', { style: { height: '14px', background: v('oiadd') } }), h('i', { class: 'unk' })),
      `one bar per candle: its OI addition against its average; coloured above ${thr} (unusual), dashed = not uploaded`),
    h('span', { class: 'lk' }, h('b', { text: 'Added % · Reduced %' }), ` this candle’s reading, ${thr} = average, n/a = blank in the scan`),
    h('span', { class: 'lk' }, h('b', { text: 'Δ OI %' }), deltaWindow()));
}
/** What the Δ OI % column covers at the selected scan. */
export function deltaWindow() {
  const d = D(), a = A(), sc = d.scans[a];
  if (a === 0) return 'change in OI % since the previous scan; starts with the second scan';
  if (!sc.comparable) return 'not shown: the previous scan used another timeframe';
  return `change in OI % since the ${d.scans[a - 1].time} scan${sc.span === 1 ? ' (one candle)' : ` (${sc.span} candles: a scan was missed)`}`;
}
const nowCell = (x, hue) => {
  const thr = evThr();
  if (!isNum(x)) return h('span', { class: 'r muted', text: 'n/a', title: 'Blank in this scan: no valid ΔOI or no average yet' });
  return h('span', { class: 'r' + (x > thr ? '' : ' muted2'), title: x === 0 ? 'This candle did not ' + (hue === 'oiadd' ? 'add' : 'cut') + ' OI' : `${(x / 100).toFixed(2)}× the average` },
    x > thr ? h('b', { style: { color: v(hue) }, text: String(Math.round(x)) }) : String(Math.round(x)));
};
export { nowCell };
function drillRow(r, N, a) {
  const m = r.m, sig = signal(m, a), ev = r.ea;
  const el = h('a', { class: 'hrow dt-row' + (state.stocks.sel === m.sym ? ' sel' : ''), href: '#', style: { gridTemplateColumns: DRILL_COLS }, onclick: (ev) => { ev.preventDefault(); openStock(m.sym); } },
    h('span', { class: 'sym-cell' }, h('span', { class: 'sym', text: m.sym }),
      h('span', { class: 'sub' }, h('i', { style: { background: sig ? (sig.sg > 0 ? v('up') : v('down')) : 'transparent' } }), h('span', { class: sig ? 'on' : '', text: sig ? sig.text : m.desc }))),
    h('span', { class: 'r' }, h('span', { class: 'tag b', style: { background: tint(isNum(r.oi) ? r.oi / 12 : 0) }, text: fmtSigned(r.oi, 2, '%') })),
    h('span', { title: evText(ev) }, h('span', { class: 'kwrap' },
      h('b', { class: 'kbadge', style: { background: tint(isNum(r.k) && ev.den ? Math.min(1, (2 * r.k) / ev.den) : 0) }, title: evText(ev), text: r.k == null ? '–' : `${r.k}/${ev.den}` }), seismo(ev, { w: 108, h: 22 }))),
    nowCell(r.ax, 'oiadd'), nowCell(r.rx, 'oired'),
    h('span', { class: 'r muted2', title: evText(r.er), text: r.r == null ? '–' : `${r.r}/${r.er.den}` }),
    h('span', { class: 'r' }, h('span', { class: 'tag', style: { background: tint(isNum(r.d) ? clamp(r.d / 0.45, -1, 1) : 0) }, text: r.d == null ? '–' : fmtSigned(r.d, 2) })),
    h('span', {}, rvBar(r.rv)),
    DRILL_COLS === DRILL_COLS_OV ? h('span', { class: 'r', text: fmtSigned(r.ovf, 1, '%') }) : null,
    DRILL_COLS === DRILL_COLS_OV ? h('span', { class: 'r', text: fmtSigned(r.ovc, 1, '%') }) : null,
    h('span', { class: 'r' }, h('b', { text: fmtSigned(r.p, 2, '%') }), arrow(r.p, 'sm')),
    h('span', {}, r.vw == null ? h('span', { class: 'muted', text: '–' }) : h('span', { class: 'vw', style: { background: mixc(r.vw ? 'up' : 'down', 16) }, text: r.vw ? 'Above' : 'Below' })),
    h('span', { class: 'pd', title: r.loc == null ? '' : LOC_LONG[r.loc] }, ladder(r.loc), h('span', { text: r.loc == null ? '–' : PD_RANGE[r.loc] })),
    h('span', { class: 'ty' }, h('i', { style: { background: TYPE_COLOR[r.ty] || 'transparent' } }), h('span', { text: r.ty || '–' })));
  return el;
}

// ---------------------------------------------------------------- rotation through the day
export function heatDefs() {
  const c = cfg(), full = c.rotation_full_gap_pts || 70;
  const dv = (q, lim, pos = 'up', neg = 'down') => (isNum(q) ? (Math.abs(q) < 1e-9 ? v('mid') : mixc(q > 0 ? pos : neg, 12 + 88 * Math.min(1, Math.abs(q) / lim), v('mid'))) : null);
  const sq = (q, lo, hi, hue) => (isNum(q) ? mixc(hue, 8 + 92 * clamp((q - lo) / (hi - lo), 0, 1), v('mid')) : null);
  return {
    net: { label: 'Net breadth', get: (x) => (x.n ? (100 * (x.up - x.down)) / x.n : null), color: (q) => dv(q, full), now: (x) => (x.n ? udPair(x.up, x.down, 'sm') : '–'),
      rows: (x) => [{ color: v('up'), label: 'up', value: `${x.up}/${x.n} · ${pcs(x.up, x.n)}` }, { color: v('down'), label: 'down', value: `${x.down}/${x.n} · ${pcs(x.down, x.n)}` }],
      legend: ['More names down', 'More names up', 'down', 'up'], note: `Full colour at a ${full}-point gap between up and down.` },
    med: { label: 'Median %', get: (x) => x.med, color: (q) => dv(q, c.heat_clamp_price_pct), now: (x) => fmtSigned(x.med, 2, '%'),
      rows: (x) => [{ label: 'median Price %', value: fmtSigned(x.med, 2, '%') }], legend: [fmtSigned(-c.heat_clamp_price_pct, 1, '%'), fmtSigned(c.heat_clamp_price_pct, 1, '%'), 'down', 'up'], note: 'Median Price % of the names in the group.' },
    last: { label: 'Last candle', get: (x) => x.i_med, color: (q) => dv(q, c.heat_clamp_interval_pp), now: (x) => (x.i_n ? udPair(x.i_up, x.i_down, 'sm') : '–'),
      rows: (x) => [{ label: 'median change, pts', value: fmtSigned(x.i_med, 2) }, { color: v('up'), label: 'rose', value: x.i_n ? `${x.i_up}/${x.i_n}` : '–' }, { color: v('down'), label: 'fell', value: x.i_n ? `${x.i_down}/${x.i_n}` : '–' }],
      legend: [fmtSigned(-c.heat_clamp_interval_pp, 1), fmtSigned(c.heat_clamp_interval_pp, 1), 'down', 'up'], note: 'Median change since the previous scan, matched names, in points of the previous close.' },
    vwap: { label: '> PD VWAP', get: (x) => (x.vwap_n ? (100 * x.vwap_k) / x.vwap_n : null), color: (q) => dv(isNum(q) ? q - 50 : null, 50), now: (x) => (x.vwap_n ? `${x.vwap_k} · ${pcs(x.vwap_k, x.vwap_n)}` : '–'),
      rows: (x) => [{ label: 'above PD VWAP', value: `${x.vwap_k}/${x.vwap_n} · ${pcs(x.vwap_k, x.vwap_n)}` }], legend: ['None above', 'All above', 'down', 'up'], note: 'Share of names above the previous day’s VWAP; grey at half.' },
    oi: { label: 'Net OI', get: (x) => x.oi_med, color: (q) => dv(q, c.heat_clamp_oi_pct, 'oiadd', 'oired'), now: (x) => fmtSigned(x.oi_med, 2, '%'),
      rows: (x) => [{ label: 'median net OI %', value: fmtSigned(x.oi_med, 2, '%') }, { color: v('oiadd'), label: 'net OI up', value: x.oi_n ? `${x.oi_up}/${x.oi_n}` : '–' }, { color: v('oired'), label: 'net OI down', value: x.oi_n ? `${x.oi_down}/${x.oi_n}` : '–' }],
      legend: [fmtSigned(-c.heat_clamp_oi_pct, 0, '%'), fmtSigned(c.heat_clamp_oi_pct, 0, '%'), 'oired', 'oiadd'], note: 'Median net OI % (near + next futures) of the names in the group.' },
    rvol: { label: 'RVOL', get: (x) => x.rvol_med, color: (q) => sq(q, 40, c.heat_rvol_max, 'rvol'), now: (x) => fmt(x.rvol_med, 0),
      rows: (x) => [{ color: v('rvol'), label: 'median RVOL', value: fmt(x.rvol_med, 0) }, { label: `RVOL above ${c.rvol_active}`, value: x.rvol_n ? `${x.rvol_k}/${x.rvol_n}` : '–' }],
      legend: ['40', `${c.heat_rvol_max}+`, 'mid', 'rvol'], note: 'Median RVOL of the group’s names (100 = usual volume for this time).' },
  };
}
/** Shared HTML heat grid: one row per group, one cell per candle, then a value column and an extra column. */
export function heatGrid(opts) {
  const d = D(), a = A(), C = d.cols.length;
  const tmpl = `236px 56px repeat(${C}, minmax(14px, 1fr)) ${opts.nowW || 96}px ${opts.extraW || 130}px`;
  const lowCol = opts.lowCol;
  const axis = h('div', { class: 'hg-row hg-axis', style: { gridTemplateColumns: tmpl } }, h('span', { class: 'hl', text: 'Sector' }), h('span', { class: 'hl r', text: 'Names' }),
    ...d.cols.map((m, j) => {
      const isCur = d.colScan[j] === a, hour = m % 60 === 0 && m < d.close;
      return h('span', { class: 'hg-tick' + (isCur ? ' cur' : '') }, isCur ? h('b', { text: d.scans[a].time }) : hour ? h('span', { class: 'tt', text: hhmm(m) }) : null, j === lowCol ? h('span', { class: 'low', text: 'market low' }) : null);
    }), h('span', { class: 'hl', text: opts.nowHead || 'Now' }), h('span', { class: 'hl', text: opts.extraHead || '' }));
  const box = h('div', { class: 'hg' }, axis);
  for (const r of opts.rows) {
    const row = h('div', { class: 'hg-row' + (r.pin ? ' pin' : '') + (r.faded ? ' faded' : '') + (r.onClick ? ' click' : ''), style: { gridTemplateColumns: tmpl }, onclick: r.onClick || null },
      h('span', { class: 'hg-name' }, r.pin ? null : codeChip(r.code), h('span', { class: 'nm' + (r.pin ? ' b' : ''), text: r.label })),
      h('span', { class: 'hg-n', text: r.nText }));
    d.cols.forEach((m, j) => {
      const t = d.colScan[j];
      if (t === undefined || t > a) { row.append(h('span', { class: 'hc empty' + (t === undefined && j < (d.scans[a].candles) ? ' gap' : '') })); return; }
      const x = st(r.g, t), q = x.n ? opts.def.get(x) : null, col = opts.def.color(q);
      const cell = h('span', { class: 'hc' + (t === a ? ' cur' : ''), style: { background: col || v('sunk') } });
      hover(cell, () => {
        const movers = [...(x.top_up || []), ...(x.top_down || [])].map((mm) => `${mm[0]} ${fmtSigned(mm[1], 2, '%')}`);
        return [`${r.label} · ${d.scans[t].time}`, x.n ? [...opts.def.rows(x), { label: 'names up / down', value: `${x.up} / ${x.down} of ${x.n}` }] : [{ label: '', value: 'no names' }], movers.length ? 'Largest moves: ' + movers.join(', ') : null];
      });
      cell.addEventListener('click', (ev) => { ev.stopPropagation(); hooks.setAsof(t); });
      row.append(cell);
    });
    row.append(h('span', { class: 'hg-now' }, opts.def.now(st(r.g, a))), h('span', { class: 'hg-x' }, r.extra || ''));
    box.append(row);
  }
  return h('div', { class: 'hg-scroll' }, box);
}
function legendRamp(def) {
  const [lo, hi, neg, pos] = def.legend;
  const ramp = neg === 'mid' ? [8, 30, 55, 78, 100].map((k) => mixc(pos, k, v('mid')))
    : [...[100, 70, 40].map((k) => mixc(neg, k, v('mid'))), v('mid'), ...[40, 70, 100].map((k) => mixc(pos, k, v('mid')))];
  return h('div', { class: 'ramp' }, h('span', { text: lo }), ...ramp.map((c) => h('i', { style: { background: c } })), h('span', { text: hi }));
}
function rotationCard(rows) {
  const d = D(), a = A(), defs = heatDefs(), key = defs[state.rot.measure] ? state.rot.measure : 'net', def = defs[key];
  const M = mkt();
  const mapped = rows.filter((r) => !r.unmapped);
  const list = state.rot.ranked ? rankRows(mapped, def.get) : mapped;
  const shares = idxs().map((t) => (st(M, t).n ? st(M, t).up / st(M, t).n : null));
  let lowT = -1; shares.forEach((q, t) => { if (isNum(q) && (lowT < 0 || q < shares[lowT])) lowT = t; });
  const lowCol = lowT >= 0 && lowT !== a ? d.scans[lowT].candles - 1 : null;
  const grid = heatGrid({ def, lowCol, nowHead: 'Now', extraHead: 'Score',
    rows: [{ pin: true, label: state.scope === 'fo' ? 'F&O map' : 'All stocks', g: M, nText: String(st(M, a).n), extra: '' },
      ...list.map((r) => ({ code: r.code, label: r.label, g: r.g, nText: `${r.x.n}${r.map_n ? '/' + r.map_n : ''}`, faded: r.thin,
        extra: pill(r.x, r.label, { sm: true }), onClick: () => { goSector(r.key); document.getElementById('drill')?.scrollIntoView({ behavior: 'smooth' }); } }))] });
  const right = h('div', { class: 'ctrls' },
    seg(Object.entries(defs).map(([k, q]) => ({ v: k, t: q.label })), key, (k) => { state.rot.measure = k; store.set('rot', state.rot); hooks.render(); }, 'Measure'),
    seg([{ v: 'rank', t: `Ranked at ${d.scans[a].time}` }, { v: 'fixed', t: 'Fixed order' }], state.rot.ranked ? 'rank' : 'fixed', (k) => { state.rot.ranked = k === 'rank'; store.set('rot', state.rot); hooks.render(); }, 'Order'));
  return section('Rotation through the day', `One row per sector, one cell per ${d.tf}-minute candle. Green when more of its names are up, red when more are down. Read across to see who turned, and when.`, null,
    h('div', { class: 'ctrl-row' }, right), grid,
    h('div', { class: 'card-f' }, h('span', { class: 'legend' }, legendRamp(def), h('span', { text: `${def.note} Faded rows have fewer than ${cfg().thin_group_n} names; Unmapped names are left out here. Hover a cell for counts and the largest movers; click it to view that scan.` }))));
}

// ---------------------------------------------------------------- scorecard
const SC_COLS = '250px 122px 170px 130px 84px 130px 136px 136px 112px';
function scorecard(rows) {
  const d = D(), a = A(), M = mkt(), c = cfg();
  const all = { key: '__all', label: state.scope === 'fo' ? 'F&O map' : 'All stocks', g: M, x: st(M, a), pin: true };
  const list = rows.filter((r) => !r.unmapped);
  const getters = {
    breadth: (x) => (x.n ? (x.up - x.down) / x.n : null), med: (x) => x.med, last: (x) => (x.i_n ? (x.i_up - x.i_down) / x.i_n : null),
    vwap: (x) => (x.vwap_n ? x.vwap_k / x.vwap_n : null), oi: (x) => x.oi_med, rvol: (x) => x.rvol_med, ev: (x) => x.add_k, score: (x) => x.score,
  };
  const { key, dir } = state.scSort;
  list.sort((p, q) => (p.thin ? 1 : 0) - (q.thin ? 1 : 0) || ((getters[key](p.x) ?? -1e9) - (getters[key](q.x) ?? -1e9)) * dir || ((p.x.med ?? -1e9) - (q.x.med ?? -1e9)) * dir);
  const body = [all, ...list];
  const maxC = Math.max(1, ...body.map((r) => Math.max(r.x.up || 0, r.x.down || 0)));
  const maxMed = Math.max(0.5, ...body.map((r) => Math.abs(r.x.med ?? 0)));
  const maxOi = Math.max(0.5, ...body.map((r) => Math.abs(r.x.oi_med ?? 0)));
  const maxRv = Math.max(150, ...body.map((r) => r.x.rvol_med ?? 0));
  const th = (k, a1, b1, right) => h('button', { type: 'button', class: 'th2' + (right ? ' r' : '') + (k === key ? ' on' : ''), onclick: k ? () => { state.scSort = { key: k, dir: k === key ? -dir : -1 }; hooks.render(); } : null },
    h('span', { text: a1 + (k === key ? (dir < 0 ? ' ↓' : ' ↑') : '') }), h('small', { text: b1 }));
  const head = h('div', { class: 'sc-head', style: { gridTemplateColumns: SC_COLS } }, th(null, 'Sector', 'names in scan'), th('score', 'Score', 'direction + OI'), th('breadth', 'Breadth', 'down · up'),
    th('med', 'Median', 'price %'), th('last', 'Last', 'candle'), th('vwap', 'Above VWAP', 'yesterday’s'), th('oi', 'Net OI', 'median %'), th('rvol', 'RVOL', `median · ${c.rvol_active} tick`), th('ev', 'OI events', 'added · reduced'));
  const bar = (w, color, left) => h('i', { style: { width: Math.max(0, w).toFixed(1) + 'px', background: color, marginLeft: left ? 'auto' : null } });
  const row = (r) => {
    const x = r.x, med = x.med ?? 0, oi = x.oi_med ?? 0, vs = x.vwap_n ? x.vwap_k / x.vwap_n : 0, rv = x.rvol_med ?? 0;
    const el = h('div', { class: 'sc-row' + (r.pin ? ' pin' : '') + (r.thin || r.unmapped ? ' faded' : '') + (r.pin ? '' : ' click'), style: { gridTemplateColumns: SC_COLS }, onclick: r.pin ? null : () => { goSector(r.key); } },
      h('span', { class: 'bt-name' }, r.pin ? null : codeChip(r.code), h('span', { class: 'nm' + (r.pin ? ' b' : ''), text: r.label }), h('span', { class: 'nn', text: r.pin ? String(x.n) : `${x.n}${r.map_n ? '/' + r.map_n : ''}` })),
      h('span', {}, r.pin || r.unmapped ? '' : pill(x, r.label, { sm: true })),
      h('span', { class: 'brd' }, h('span', { class: 'r n', text: String(x.down ?? 0) }), h('span', { class: 'half l' }, bar((48 * (x.down || 0)) / maxC, v('down'), true)), h('span', { class: 'half' }, bar((48 * (x.up || 0)) / maxC, v('up'))), h('span', { class: 'n', text: String(x.up ?? 0) })),
      h('span', { class: 'mb' }, h('span', { class: 'cbar' }, h('span', { class: 'half l' }, med < 0 ? bar((28 * -med) / maxMed, v('down'), true) : null), h('span', { class: 'half' }, med > 0 ? bar((28 * med) / maxMed, v('up')) : null)), h('span', { class: 'r', text: fmtSigned(x.med, 2, '%') })),
      h('span', {}, x.i_n ? udPair(x.i_up, x.i_down, 'sm') : h('span', { class: 'muted', text: '–' })),
      h('span', { class: 'mb' }, h('span', { class: 'tbar' }, bar(56 * vs, mixc('up', 55, v('ink3'))), h('b', { class: 'tick', style: { left: '28px' } })), h('span', { class: 'r', text: x.vwap_n ? pcs(x.vwap_k, x.vwap_n) : '–' })),
      h('span', { class: 'mb' }, h('span', { class: 'cbar' }, h('span', { class: 'half l' }, oi < 0 ? bar((28 * -oi) / maxOi, v('oired'), true) : null), h('span', { class: 'half' }, oi > 0 ? bar((28 * oi) / maxOi, v('oiadd')) : null)), h('span', { class: 'r', text: fmtSigned(x.oi_med, 2, '%') })),
      h('span', { class: 'mb' }, h('span', { class: 'tbar' }, bar((56 * rv) / maxRv, rv > c.rvol_active ? v('rvol') : mixc('rvol', 50, v('mid'))), h('b', { class: 'tick', style: { left: ((56 * c.rvol_active) / maxRv).toFixed(1) + 'px' } })), h('span', { class: 'r', text: fmt(x.rvol_med, 0) })),
      h('span', { class: 'evs' }, h('i', { style: { background: v('oiadd') } }), h('b', { text: String(x.add_k ?? 0) }), h('i', { style: { background: v('oired') } }), h('b', { text: String(x.red_k ?? 0) })));
    return el;
  };
  const exp = h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
    const out = [['sector', 'names', 'score', 'up', 'down', 'median_price_pct', 'last_candle_up', 'last_candle_down', 'above_pd_vwap', 'median_net_oi_pct', 'median_rvol', 'oi_added_events', 'oi_reduced_events']];
    for (const r of body) { const x = r.x; out.push([r.label, x.n, r.pin ? '' : x.score, x.up, x.down, x.med?.toFixed(2), x.i_up ?? '', x.i_down ?? '', x.vwap_k, x.oi_med?.toFixed(2), x.rvol_med?.toFixed(0), x.add_k, x.red_k]); }
    downloadCSV(`scorecard_${d.date}_${d.scans[a].time.replace(':', '')}.csv`, out);
  } }, icon(ICON.grid), 'Export CSV');
  const mode = document.documentElement.classList.contains('oi-bo') ? 'blue/orange' : 'green/red';
  return section(`Scorecard at ${d.scans[a].time}`, `Every measure for each sector, side by side. Colour keeps one meaning in each column: green/red price, ${mode} OI, violet volume.`, exp,
    h('div', { class: 'sc-scroll' }, h('div', { class: 'sc' }, head, ...body.map(row))),
    h('div', { class: 'card-f' }, h('span', {}, h('b', { text: 'Score: ' }), `Up or Down when at least ${Math.round(c.score_breadth_share * 100)}% of the names agree and the median agrees; otherwise Mixed. `, h('b', { text: 'Strong' }),
      ` when OI is also building (median net OI at least +${c.score_oi_high_pct}%, or up ${c.score_oi_rise_pp} pts since the previous scan). Bars share one scale per column, so lengths compare straight down.`)));
}

// ---------------------------------------------------------------- sector cards
function cardsSection(rows, later) {
  const d = D(), a = A(), M = mkt();
  const grid = h('div', { class: 'scards' });
  // one card per main sector; thin sectors and Unmapped stay in the drill down and the scorecard
  for (const r of rows.filter((q) => !q.thin && !q.unmapped)) {
    const x = r.x, c1 = h('div', { class: 'sc-chart' }), c2 = h('div', { class: 'sc-oi' });
    const card = h('div', { class: 'scard', role: 'button', tabindex: '0', onclick: () => { goSector(r.key); }, onkeydown: (ev) => { if (ev.key === 'Enter') goSector(r.key); } },
      h('div', { class: 'scard-h' }, h('div', { class: 'scard-t' }, codeChip(r.code), h('span', { text: r.label })), pill(x, r.label, { sm: true })),
      h('div', { class: 'scard-n', text: `${x.n} of ${r.map_n || x.n}` }),
      h('div', { class: 'scard-ud' }, udPair(x.up, x.down, 'lg'), h('span', { class: 'med' }, 'median ', h('b', { text: fmtSigned(x.med, 2, '%') }))),
      h('div', { class: 'split' }, x.up ? h('span', { style: { flex: `${x.up} 1 0`, background: v('up') } }) : null, x.down ? h('span', { style: { flex: `${x.down} 1 0`, background: v('down') } }) : null),
      c1,
      h('div', { class: 'scard-oi' }, h('span', { text: `Net OI ${fmtSigned(x.oi_med, 2, '%')}` }), h('span', { text: x.oi_n ? `${x.oi_up} adding · ${x.oi_down} cutting` : '' })),
      c2);
    grid.append(card);
    later.push(() => {
      miniLine(c1, { open: d.open, close: d.close, xs: xsNow(), values: series(r.g, 'med'), ghost: series(M, 'med'), ref: 0, signed: true, height: 78, minSpan: 0.6,
        tickFmt: (t) => (t === 0 ? '0' : fmtSigned(t, Math.abs(t) < 1 ? 1 : 0, '%')),
        tip: (i) => { const y = st(r.g, i); return [`${r.label} · ${d.scans[i].time}`, [{ label: 'median Price %', value: fmtSigned(y.med, 2, '%') }, { color: v('up'), label: 'up', value: String(y.up ?? '–') }, { color: v('down'), label: 'down', value: String(y.down ?? '–') }, { color: v('ink3'), label: 'all stocks median', value: fmtSigned(st(M, i).med, 2, '%') }]]; } });
      const w = Math.max(160, c2.clientWidth || 260);
      c2.replaceChildren(spark({ kind: 'line', color: v('oiadd'), values: series(r.g, 'oi_med'), w, h: 22, minSpan: 0.6, ref: 0, label: `${r.label} median net OI through the day` }));
    });
  }
  return h('div', { class: 'cards-sec' },
    h('div', { class: 'bn-h' }, h('div', {}, h('h2', { text: 'Sector cards' }), h('p', { text: 'Median Price % against all stocks, then median net OI, through the day. Each chart has its own scale: read the axis before comparing two cards.' })),
      h('div', { class: 'legend' }, h('span', { class: 'lk' }, h('i', { class: 'ln', style: { background: v('up') } }), 'Sector median (red below zero)'), h('span', { class: 'lk' }, h('i', { class: 'ln', style: { background: v('ink3') } }), 'All stocks'), h('span', { class: 'lk' }, h('i', { class: 'ln', style: { background: v('oiadd') } }), 'Median net OI'))),
    grid);
}
