// OI build-up: where open interest is being added hardest and most consistently.
// Score = weighted mean of three percentiles (OI %, consistency, last-candle change), see core.buildupScores.
import {
  state, D, A, cfg, val, present, code, buildupScores, buildType, TYPE_COLOR, signal, eventCells, seismo, evText, evThr, goSector, openStock, hooks, hasOV,
  section, pageHead, seg, codeChip, arrow, ladder, rvBar,
  h, v, mixc, isNum, fmtSigned, fmt, pcs, icon, ICON, clamp, hhmm,
} from './core.js';
import { treemap } from './charts.js';
import { nowCell, oiLegend } from './sectors.js';
import { tint, LOC_LABEL, LOC_LONG, downloadCSV } from './util.js';

const LEAD_COLS_OV = '26px 150px 108px 112px 86px 170px 70px 66px 96px 66px 66px 84px 108px';
const LEAD_COLS_NO = '26px 150px 108px 112px 86px 170px 70px 66px 120px 84px 108px';
let cache = { key: '', build: null, unwind: null };
function scores(mode) {
  const key = `${state.dayKey}|${A()}|${state.scope}|${D().scans.length}`;
  if (cache.key !== key) cache = { key, build: null, unwind: null };
  if (!cache[mode]) cache[mode] = buildupScores(A(), mode);
  return cache[mode];
}
const passes = (m, a) => (state.oi.filter === 'bull' ? !!m.d.bull[a] : state.oi.filter === 'bear' ? !!m.d.bear[a] : true);

export function renderOI(el, later) {
  const a = A(), base = present(a);
  const nb = base.filter((m) => m.d.bull[a]).length, ns = base.filter((m) => m.d.bear[a]).length;
  const filt = seg([{ v: 'all', t: 'All stocks' }, { v: 'bull', t: 'Bullish only', n: nb }, { v: 'bear', t: 'Bearish only', n: ns }], state.oi.filter,
    (k) => { state.oi.filter = k; state.oi.showAll = false; hooks.render(); }, 'Universe');
  el.replaceChildren(
    pageHead('OI build-up', 'Where open interest is being added hardest and most consistently. Leaders light up first; click any of them to drill into its industry.', filt),
    patternsCard(),
    criteria(),
    heatCard(later),
    leadersCard(),
  );
}

// ---------------------------------------------------------------- shocks and tremors (the four readings)
/** Screener 2's columns read together, one panel per reading. Rules live in config.json (oi_patterns) and are
 * computed in analytics.derive_stock: pat_shock, pat_steady, pat_conv, pat_unw. */
function patternsCard() {
  const d = D(), a = A(), P = { ...{ shock_min: 200, shock_max_bars: 2, steady_min_bars: 3, steady_min_share: 0.3, window_candles: 4, window_min_bars: 2 }, ...(cfg().oi_patterns || {}) };
  const names = present(a).filter((m) => passes(m, a));
  const fromScreener = names.some((m) => (m.d.ev_src || [])[a]);
  const tf = d.scans[a].tf, winMin = P.window_candles * tf;
  const since = (m) => { const c = m.d.win_from[a]; return isNum(c) ? (c === 0 ? 'the open' : hhmm(d.open + c * tf)) : '–'; };
  const startOf = (c) => hhmm(d.open + (c - 1) * tf);
  const pick = (key) => names.filter((m) => m.d[key] && m.d[key][a]);
  const strip = (m, kind) => seismo(eventCells(m, kind, a), { w: 132, h: 20 });
  const kText = (m, kind) => { const k = m.d[kind + '_k'][a], n = (m.d.ev_den || m.d.ev_obs)[a]; return `${k ?? '–'}/${n ?? '–'}`; };
  const panels = [
    { id: 'shock', title: 'One big shock', hue: 'oiadd', kind: 'add',
      rule: `Largest OI added % today at least ${(P.shock_min / 100).toFixed(1).replace('.0', '')}× the average, and no more than ${P.shock_max_bars} unusual additions (column 9).`,
      rows: pick('pat_shock').sort((p, q) => (q.d.add_pk[a] ?? 0) - (p.d.add_pk[a] ?? 0)),
      main: (m) => `${((m.d.add_pk[a] ?? 0) / 100).toFixed(1)}×`, mainCls: 'add',
      sub: (m) => `at ${isNum(m.d.add_pk_c[a]) ? startOf(m.d.add_pk_c[a]) : '–'} · ${kText(m, 'add')} bars` },
    { id: 'steady', title: 'Steady build-up', hue: 'oiadd', kind: 'add',
      rule: `At least ${Math.round(P.steady_min_share * 100)}% of today’s candles (and ${P.steady_min_bars} or more) added OI above the average, however modest each one.`,
      rows: pick('pat_steady').sort((p, q) => (q.d.add_k[a] / ((q.d.ev_den || q.d.ev_obs)[a] || 1)) - (p.d.add_k[a] / ((p.d.ev_den || p.d.ev_obs)[a] || 1)) || q.d.add_k[a] - p.d.add_k[a]),
      main: (m) => kText(m, 'add'), mainCls: 'add',
      sub: (m) => { const x = val(m, 'oi_added_pct', a); return `now ${isNum(x) ? Math.round(x) : 'n/a'} · OI ${fmtSigned(val(m, 'oi_pct', a), 1, '%')}`; } },
    { id: 'conv', title: 'Building with conviction', hue: 'oiadd', kind: 'add',
      rule: `Over the last ${P.window_candles} candles (${winMin} min): OI % rose and at least ${P.window_min_bars} more candles added OI above the average.`,
      rows: pick('pat_conv').sort((p, q) => q.d.win_dadd[a] - p.d.win_dadd[a] || q.d.win_doi[a] - p.d.win_doi[a]),
      main: (m) => `+${m.d.win_dadd[a]} adds`, mainCls: 'add',
      sub: (m) => `OI ${fmtSigned(m.d.win_doi[a], 2)} pts since ${since(m)}` },
    { id: 'unw', title: 'Unwinding', hue: 'oired', kind: 'red',
      rule: `Over the last ${P.window_candles} candles (${winMin} min): OI % fell and at least ${P.window_min_bars} more candles cut OI by more than the average (column 10).`,
      rows: pick('pat_unw').sort((p, q) => q.d.win_dred[a] - p.d.win_dred[a] || p.d.win_doi[a] - q.d.win_doi[a]),
      main: (m) => `+${m.d.win_dred[a]} cuts`, mainCls: 'red',
      sub: (m) => `OI ${fmtSigned(m.d.win_doi[a], 2)} pts since ${since(m)}` },
  ];
  const open = state.oi.patAll || (state.oi.patAll = {});
  const panel = (pn) => {
    const all = !!open[pn.id], list = all ? pn.rows : pn.rows.slice(0, 6), more = pn.rows.length - list.length;
    return h('div', { class: 'pat' },
      h('div', { class: 'pat-h' },
        h('div', {}, h('h3', {}, h('i', { class: 'pat-dot', style: { background: v(pn.hue) } }), pn.title), h('p', { text: pn.rule })),
        h('span', { class: 'pat-n', title: `${pn.rows.length} stock${pn.rows.length === 1 ? '' : 's'} at this scan`, text: String(pn.rows.length) })),
      list.length
        ? h('div', { class: 'pat-list' }, ...list.map((m) => h('a', { class: 'hrow pat-row', href: '#', title: `${evText(eventCells(m, pn.kind, a))}. Click for the stock detail.`, onclick: (ev) => { ev.preventDefault(); openStock(m.sym); } },
            h('span', { class: 'sym-l' }, h('span', { class: 'sym', text: m.sym }), codeChip(code(m.sector))),
            strip(m, pn.kind),
            h('span', { class: 'pat-v' }, h('b', { class: 'pat-m ' + pn.mainCls, text: pn.main(m) }), h('small', { text: pn.sub(m) })))))
        : h('div', { class: 'pat-empty', text: 'None at this scan.' }),
      pn.rows.length > 6 ? h('button', { type: 'button', class: 'linkbtn pat-more', onclick: () => { open[pn.id] = !all; hooks.render(); } }, all ? 'Show fewer' : `Show all ${pn.rows.length}`, icon(all ? ICON.chevD : ICON.chevR, 11)) : null);
  };
  const sub = fromScreener
    ? 'Your Screener 2 columns read together. Column 4 (OI added %) is the size of the latest candle against its average: the shock. Column 9 (OI added bars) counts today’s candles above the average: the tremors. The dashboard keeps every scan’s column 4, so a morning shock stays visible after the candle has passed.'
    : 'Column 4 (OI added %) is each candle’s size against its average: the shock. The tremor count is rebuilt from the readings your scans made, because these scans have no OI added bars column (Screener 2 before 2.05).';
  return section('Shocks and tremors', sub, null,
    h('div', { class: 'pats' }, ...panels.map(panel)),
    h('div', { class: 'card-f' }, h('span', {}, 'Strips: one bar per candle, dashed line = its average (100), tall bar = a shock, short coloured bars = tremors, dashed slot = not uploaded. Click a name for its detail. Rules are in config.json (oi_patterns).')));
}

// ---------------------------------------------------------------- the three criteria
function criteria() {
  const w = cfg().buildup_weights || {}, total = scores('build').total;
  const card = (n, title, text) => h('div', { class: 'crit' }, h('span', { class: 'crit-n', text: String(n) }), h('span', { class: 'crit-t' }, h('b', { text: title }), h('span', { text: text })));
  const ws = [w.oi_pct ?? 1, w.consistency ?? 1, w.last_candle ?? 1];
  const equal = ws.every((x) => x === ws[0]);
  return h('div', { class: 'crits' },
    card(1, 'Open interest', 'Net OI % on the day, near + next futures against the previous session'),
    card(2, 'Consistent addition', `Share of today’s candles whose OI addition was above its own average: Screener 2’s OI added bars ÷ candles so far (OI added % over ${evThr()})`),
    card(3, 'Largest increase', 'Change in OI % since the previous scan, in points: is it still building now?'),
    h('div', { class: 'crit-x' }, h('b', { text: 'Build-up score = average percentile' }),
      `Each stock is ranked on all three against the other ${Math.max(0, total - 1)} names; the score is the ${equal ? 'mean' : 'weighted mean'}. ${equal ? 'Equal weights' : `Weights ${ws.join(' : ')}`}, set in config.json. Unwinding flips all three.`));
}

// ---------------------------------------------------------------- OI heat map (treemap)
const MEASURES = [{ v: 'score', t: 'Build-up score' }, { v: 'oi', t: 'OI %' }, { v: 'cons', t: 'Consistency' }, { v: 'last', t: 'Last candle' }];
function heatCard(later) {
  const a = A(), mode = state.oi.mode, sc = scores(mode), hue = mode === 'build' ? 'oiadd' : 'oired';
  const measure = state.oi.measure, kind = mode === 'build' ? 'add' : 'red';
  const tval = (q) => {
    if (!q) return null;
    const p = measure === 'score' ? q.score : measure === 'oi' ? q.pOi : measure === 'cons' ? q.pCons : q.pLast;
    return isNum(p) ? p / 100 : null;
  };
  const kKey = mode === 'build' ? 'add_k' : 'red_k';
  const bySec = new Map();
  for (const m of present(a)) {
    if (!passes(m, a)) continue;
    const q = sc.get(m.sym), raw = tval(q), t = isNum(raw) ? Math.pow(clamp((raw - 0.35) / 0.6, 0, 1), 1.2) : null;
    const oi = val(m, 'oi_pct', a), k = m.d[kKey][a], ev = eventCells(m, kind, a), N = ev.den;
    const item = {
      sym: m.sym, m, t: t ?? 0, sortKey: raw ?? -1,
      bg: isNum(t) ? mixc(hue, 4 + 80 * t, v('mid')) : v('raised'),
      line1: isNum(oi) ? `OI ${fmtSigned(oi, 1, '%')}` : '', line2: isNum(k) && N ? ` · ${k}/${N}` : '',
      rank: q && q.rank && q.rank <= 10 ? q.rank : null, bar: isNum(k) && N ? clamp(k / N, 0, 1) : 0,
      title: `${m.sym} · ${m.sector}${q && isNum(q.score) ? ` · ${mode === 'build' ? 'build-up' : 'unwinding'} score ${q.score} (rank ${q.rank} of ${sc.total})` : ' · no OI in this scan'}\n`
        + (isNum(oi) ? `OI ${fmtSigned(oi, 2, '%')} · ${evText(ev)} · this candle ${isNum(ev.now) ? Math.round(ev.now) : 'n/a'} · Δ OI % ${fmtSigned(m.d.doi[a], 2)}` : 'Not in F&O, or OI missing'),
    };
    if (!bySec.has(m.sector)) bySec.set(m.sector, []);
    bySec.get(m.sector).push(item);
  }
  const groups = [...bySec.entries()].map(([sector, items]) => {
    items.sort((p, q) => q.sortKey - p.sortKey || p.sym.localeCompare(q.sym));
    const scored = items.map((it) => sc.get(it.sym)?.score).filter(isNum);
    const avg = scored.length ? Math.round(scored.reduce((p, q) => p + q, 0) / scored.length) : null;
    return { code: code(sector), label: sector, title: `${sector}${avg != null ? ` · average ${mode === 'build' ? 'build-up' : 'unwinding'} score ${avg}` : ''}`, thin: items.length < cfg().thin_group_n, items };
  }).sort((p, q) => q.items.length - p.items.length || p.label.localeCompare(q.label));
  const box = h('div', { class: 'tm-scroll' });
  const count = groups.reduce((p, g) => p + g.items.length, 0);
  later.push(() => treemap(box, { groups, height: 660, label: `OI heat map of ${count} stocks grouped by sector; brighter tiles have stronger, steadier ${mode === 'build' ? 'build-up' : 'unwinding'}`,
    onPick: (it) => goSector(it.m.sector, it.m.industry) }));
  const right = h('div', { class: 'ctrls' },
    seg(MEASURES, measure, (k) => { state.oi.measure = k; hooks.render(); }, 'Colour by'),
    seg([{ v: 'build', t: 'Build-up' }, { v: 'unwind', t: 'Unwinding' }], mode, (k) => { state.oi.mode = k; hooks.render(); }, 'View'));
  const rampCols = [0, 10, 26, 44, 62, 80].map((p) => (p ? mixc(hue, p, v('mid')) : v('mid')));
  const foot = h('div', { class: 'card-f' },
    h('span', { class: 'lk2' }, 'Weaker', h('span', { class: 'ramp-sq' }, ...rampCols.map((c) => h('i', { style: { background: c } }))), mode === 'build' ? 'Stronger build-up' : 'Stronger unwinding'),
    h('span', { class: 'lk2' }, h('span', { class: 'tm-rank inline', text: '1' }), 'top 10 overall'),
    h('span', { class: 'lk2' }, h('span', { class: 'bar-key' }), `bar = consistency: candles read with an unusual ${mode === 'build' ? 'addition' : 'reduction'}`),
    h('span', { text: 'Tile area is equal: one tile per stock. Sector area follows its number of names. Click a tile to drill in.' }));
  const sub = mode === 'build'
    ? 'Every F&O stock, grouped by sector, strongest first inside each group. Brighter means more OI added on the day, added more consistently, and still rising in the last candle.'
    : 'Every F&O stock, grouped by sector, strongest first inside each group. Brighter means more OI cut on the day, cut more consistently, and still falling in the last candle.';
  return section('OI heat map', sub, right, count ? box : h('div', { class: 'empty-row', text: 'No stocks match this filter at this scan.' }), foot);
}

// ---------------------------------------------------------------- leaders table
function leadersCard() {
  const d = D(), a = A(), mode = state.oi.table, sc = scores(mode), hue = mode === 'build' ? 'oiadd' : 'oired';
  const kind = mode === 'build' ? 'add' : 'red';
  const ranked = present(a).filter((m) => passes(m, a) && isNum(sc.get(m.sym)?.score)).sort((p, q) => sc.get(p.sym).rank - sc.get(q.sym).rank);
  const shown = state.oi.showAll ? ranked : ranked.slice(0, 20);
  const ov = hasOV(a), LEAD_COLS = ov ? LEAD_COLS_OV : LEAD_COLS_NO;
  const labels = ['#', 'Symbol', 'Build-up', 'Score ↓', 'OI %', mode === 'build' ? 'Unusual adds · when' : 'Unusual cuts · when', 'Δ OI %', mode === 'build' ? 'Added %' : 'Reduced %', 'RVOL', ov && 'OV fut', ov && 'OV cash', 'Price %', 'PD range'];
  const rightCols = new Set(['OI %', 'Δ OI %', 'Added %', 'Reduced %', 'OV fut', 'OV cash', 'Price %']);
  const head = h('div', { class: 'ld-head' },
    h('div', { class: 'ld-groups', style: { gridTemplateColumns: LEAD_COLS } }, h('span', { style: { gridColumn: 'span 4' } }),
      h('span', { class: 'grp', style: { gridColumn: 'span 3' }, text: 'THE THREE CRITERIA' }), h('span', { class: 'grp', text: 'THIS CANDLE' }), h('span', { class: 'grp', style: { gridColumn: `span ${ov ? 3 : 1}` }, text: 'VOLUME' }), h('span', { class: 'grp', style: { gridColumn: 'span 2' }, text: 'PRICE & LEVELS' })),
    h('div', { class: 'ld-cols', style: { gridTemplateColumns: LEAD_COLS } }, ...labels.filter(Boolean)
      .map((t) => h('span', { class: rightCols.has(t) ? 'r' : '', text: t }))));
  const rows = shown.map((m) => {
    const q = sc.get(m.sym), oi = val(m, 'oi_pct', a), k = m.d[kind + '_k'][a], dd = m.d.doi[a], p = val(m, 'price_pct', a), loc = m.d.loc[a], ty = buildType(p, oi);
    const ev = eventCells(m, kind, a), N = ev.den;
    const bar = h('span', { class: 'scbar' }, h('span', { class: 'trk' }, h('i', { style: { width: Math.round(0.66 * q.score) + 'px', background: v(hue) } })), h('b', { text: String(q.score) }));
    const sg = mode === 'build' ? 1 : -1;
    return h('a', { class: 'hrow ld-row', href: '#', style: { gridTemplateColumns: LEAD_COLS }, title: `Percentiles: OI ${Math.round(q.pOi ?? 0)} · consistency ${Math.round(q.pCons ?? 0)} · last candle ${Math.round(q.pLast ?? 0)}. Click to open ${m.industry}.`,
      onclick: (ev) => { ev.preventDefault(); goSector(m.sector, m.industry); } },
      h('span', { class: 'b', text: String(q.rank) }),
      h('span', { class: 'sym-cell' }, h('span', { class: 'sym-l' }, h('span', { class: 'sym', text: m.sym }), codeChip(code(m.sector))), h('span', { class: 'sub ell', text: m.industry })),
      h('span', { class: 'ty' }, h('i', { style: { background: TYPE_COLOR[ty] || 'transparent' } }), h('span', { text: ty || '–' })),
      bar,
      h('span', { class: 'r' }, h('span', { class: 'tag b', style: { background: tint(isNum(oi) ? oi / 12 : 0) }, text: fmtSigned(oi, 2, '%') })),
      h('span', { title: evText(ev) }, h('span', { class: 'kwrap' }, h('b', { class: 'kbadge', style: { background: tint(isNum(k) && N ? sg * Math.min(1, (2 * k) / N) : 0) }, text: `${k ?? 0}/${N}` }), seismo(ev, { w: 108, h: 22 }))),
      h('span', { class: 'r' }, h('span', { class: 'tag', style: { background: tint(isNum(dd) ? clamp(dd / 0.45, -1, 1) : 0) }, text: fmtSigned(dd, 2) })),
      nowCell(ev.now, hue),
      h('span', {}, rvBar(val(m, 'rvol_pct', a))),
      ov ? h('span', { class: 'r', text: fmtSigned(val(m, 'ov_fut_pct', a), 1, '%') }) : null,
      ov ? h('span', { class: 'r', text: fmtSigned(val(m, 'ov_cash_pct', a), 1, '%') }) : null,
      h('span', { class: 'r pc b' }, fmtSigned(p, 2, '%'), arrow(p, 'sm')),
      h('span', { class: 'pd', title: loc == null ? '' : LOC_LONG[loc] }, ladder(loc), h('span', { text: loc == null ? '–' : LOC_LABEL[loc] })));
  });
  const exp = h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
    const nm = kind === 'add' ? 'oi_added' : 'oi_reduced';
    const out = [['rank', 'symbol', 'sector', 'industry', 'build_up_type', 'score', 'pct_oi', 'pct_consistency', 'pct_last', 'oi_pct', `unusual_${kind}_candles`, 'candles_counted', `${nm}_pct_now`, `${nm}_pct_peak`, 'delta_oi_pct', 'rvol', 'ov_fut_pct', 'ov_cash_pct', 'price_pct', 'signal']];
    for (const m of ranked) {
      const q = sc.get(m.sym), p = val(m, 'price_pct', a), oi = val(m, 'oi_pct', a), sig = signal(m, a);
      out.push([q.rank, m.sym, m.sector, m.industry, buildType(p, oi) || '', q.score, Math.round(q.pOi ?? 0), Math.round(q.pCons ?? 0), Math.round(q.pLast ?? 0), oi?.toFixed(2), m.d[kind + '_k'][a], (m.d.ev_den || m.d.ev_obs)[a], (kind === 'add' ? val(m, 'oi_added_pct', a) : val(m, 'oi_reduced_pct', a))?.toFixed(2) ?? '', m.d[kind + '_pk'][a]?.toFixed(2) ?? '', m.d.doi[a]?.toFixed(2), val(m, 'rvol_pct', a)?.toFixed(0), val(m, 'ov_fut_pct', a)?.toFixed(1), val(m, 'ov_cash_pct', a)?.toFixed(1), p?.toFixed(2), sig ? sig.text : '']);
    }
    downloadCSV(`oi_${mode === 'build' ? 'buildup' : 'unwinding'}_${d.date}_${d.scans[a].time.replace(':', '')}.csv`, out);
  } }, icon(ICON.grid), 'Export CSV');
  const right = h('div', { class: 'ctrls' }, seg([{ v: 'build', t: 'Build-up leaders' }, { v: 'unwind', t: 'Unwinding' }], mode, (k) => { state.oi.table = k; state.oi.showAll = false; hooks.render(); }, 'List'), exp);
  const sub = mode === 'build' ? 'The names where open interest is building hardest, ranked. The three criteria are shaded: the stronger the shade, the stronger that criterion.'
    : 'The names where open interest is being cut hardest, ranked. The three criteria are shaded: the stronger the shade, the stronger that criterion.';
  const foot = h('div', { class: 'card-f' }, oiLegend(),
    h('span', { text: `${ranked.length > shown.length ? `Top ${shown.length} of ${ranked.length}` : `All ${ranked.length}`} by ${mode === 'build' ? 'build-up' : 'unwinding'} score at ${d.scans[a].time} · Long build-up: price and OI both up · Short build-up: price down, OI up · Short covering: price up, OI down · Long unwinding: both down` }),
    ranked.length > 20 ? h('button', { type: 'button', class: 'btn ghost', onclick: () => { state.oi.showAll = !state.oi.showAll; hooks.render(); } }, state.oi.showAll ? 'Show top 20' : `Show all ${ranked.length}`) : null);
  return section('Leaders', sub, right,
    h('div', { class: 'ld-scroll' }, h('div', { class: 'ld' }, head, ...rows, rows.length ? null : h('div', { class: 'empty-row', text: 'No names with OI data match this filter.' }))), foot);
}
