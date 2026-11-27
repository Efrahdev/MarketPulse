// OI build-up: where open interest is being added hardest and most consistently.
// Score = weighted mean of three percentiles (OI %, consistency, last-candle change), see core.buildupScores.
import {
  state, D, A, cfg, val, present, code, buildupScores, buildType, TYPE_COLOR, signal, eventCells, seismo, evText, evThr, goSector, openStock, hooks,
  section, pageHead, seg, codeChip, arrow, ladder, rvBar,
  h, v, mixc, isNum, fmtSigned, fmt, pcs, icon, ICON, clamp,
} from './core.js';
import { treemap } from './charts.js';
import { nowCell, oiLegend } from './sectors.js';
import { tint, LOC_LABEL, LOC_LONG, downloadCSV } from './util.js';

const LEAD_COLS = '26px 150px 108px 112px 86px 170px 70px 66px 96px 66px 66px 84px 108px';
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
    criteria(),
    heatCard(later),
    leadersCard(),
  );
}

// ---------------------------------------------------------------- the three criteria
function criteria() {
  const w = cfg().buildup_weights || {}, total = scores('build').total;
  const card = (n, title, text) => h('div', { class: 'crit' }, h('span', { class: 'crit-n', text: String(n) }), h('span', { class: 'crit-t' }, h('b', { text: title }), h('span', { text: text })));
  const ws = [w.oi_pct ?? 1, w.consistency ?? 1, w.last_candle ?? 1];
  const equal = ws.every((x) => x === ws[0]);
  return h('div', { class: 'crits' },
    card(1, 'Open interest', 'Net OI % on the day, near + next futures against the previous session'),
    card(2, 'Consistent addition', `Share of today’s candles read whose OI addition was above its own average (OI added % over ${evThr()})`),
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
    const oi = val(m, 'oi_pct', a), k = m.d[kKey][a], ev = eventCells(m, kind, a), N = ev.obs;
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
  const head = h('div', { class: 'ld-head' },
    h('div', { class: 'ld-groups', style: { gridTemplateColumns: LEAD_COLS } }, h('span', { style: { gridColumn: 'span 4' } }),
      h('span', { class: 'grp', style: { gridColumn: 'span 3' }, text: 'THE THREE CRITERIA' }), h('span', { class: 'grp', text: 'THIS CANDLE' }), h('span', { class: 'grp', style: { gridColumn: 'span 3' }, text: 'VOLUME' }), h('span', { class: 'grp', style: { gridColumn: 'span 2' }, text: 'PRICE & LEVELS' })),
    h('div', { class: 'ld-cols', style: { gridTemplateColumns: LEAD_COLS } }, ...['#', 'Symbol', 'Build-up', 'Score ↓', 'OI %', mode === 'build' ? 'Unusual adds · when' : 'Unusual cuts · when', 'Δ OI %', mode === 'build' ? 'Added %' : 'Reduced %', 'RVOL', 'OV fut', 'OV cash', 'Price %', 'PD range']
      .map((t, i) => h('span', { class: [4, 6, 7, 9, 10, 11].includes(i) ? 'r' : '', text: t }))));
  const rows = shown.map((m) => {
    const q = sc.get(m.sym), oi = val(m, 'oi_pct', a), k = m.d[kind + '_k'][a], dd = m.d.doi[a], p = val(m, 'price_pct', a), loc = m.d.loc[a], ty = buildType(p, oi);
    const ev = eventCells(m, kind, a), N = ev.obs;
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
      h('span', { class: 'r', text: fmtSigned(val(m, 'ov_fut_pct', a), 1, '%') }),
      h('span', { class: 'r', text: fmtSigned(val(m, 'ov_cash_pct', a), 1, '%') }),
      h('span', { class: 'r pc b' }, fmtSigned(p, 2, '%'), arrow(p, 'sm')),
      h('span', { class: 'pd', title: loc == null ? '' : LOC_LONG[loc] }, ladder(loc), h('span', { text: loc == null ? '–' : LOC_LABEL[loc] })));
  });
  const exp = h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
    const nm = kind === 'add' ? 'oi_added' : 'oi_reduced';
    const out = [['rank', 'symbol', 'sector', 'industry', 'build_up_type', 'score', 'pct_oi', 'pct_consistency', 'pct_last', 'oi_pct', `unusual_${kind}_candles`, 'candles_read', `${nm}_pct_now`, `${nm}_pct_peak`, 'delta_oi_pct', 'rvol', 'ov_fut_pct', 'ov_cash_pct', 'price_pct', 'signal']];
    for (const m of ranked) {
      const q = sc.get(m.sym), p = val(m, 'price_pct', a), oi = val(m, 'oi_pct', a), sig = signal(m, a);
      out.push([q.rank, m.sym, m.sector, m.industry, buildType(p, oi) || '', q.score, Math.round(q.pOi ?? 0), Math.round(q.pCons ?? 0), Math.round(q.pLast ?? 0), oi?.toFixed(2), m.d[kind + '_k'][a], m.d.ev_obs[a], (kind === 'add' ? val(m, 'oi_added_pct', a) : val(m, 'oi_reduced_pct', a))?.toFixed(2) ?? '', m.d[kind + '_pk'][a]?.toFixed(2) ?? '', m.d.doi[a]?.toFixed(2), val(m, 'rvol_pct', a)?.toFixed(0), val(m, 'ov_fut_pct', a)?.toFixed(1), val(m, 'ov_cash_pct', a)?.toFixed(1), p?.toFixed(2), sig ? sig.text : '']);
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
