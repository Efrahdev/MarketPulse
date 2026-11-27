// Flows: where volume is unusual, and whether OI is building beside it. Violet is always volume;
// the OI colours (green/red or blue/orange) are always open interest.
import {
  state, D, A, cfg, st, val, mkt, idxs, series, present, sectorRows, code, goSector, openStock, hooks, store,
  section, pageHead, seg, codeChip, arrow, udPair,
  h, v, mixc, isNum, fmtSigned, fmt, pcs, hover, clamp,
} from './core.js';
import { spark, bubbles } from './charts.js';
import { heatGrid, rankRows } from './sectors.js';
import { s, svgEl } from './util.js';

export function renderFlows(el, later) {
  const oiWords = document.documentElement.classList.contains('oi-bo') ? 'blue and orange' : 'green and red, as for price,';
  el.replaceChildren(
    pageHead('Flows', `Where is volume unusual, and is OI building beside it? Violet is volume; ${oiWords} are OI added and reduced.`),
    kpiStrip(later),
    h('div', { class: 'row2' }, participationCard(later), h('div', { class: 'col growd' }, highestCard(), pickingUpCard())),
    volumeCard(),
  );
}

// ---------------------------------------------------------------- the five numbers at the top
function twoLines(a, b, w, hgt) {
  const svg = svgEl(w, hgt, { class: 'spark', role: 'img', 'aria-label': 'OI events added and reduced through the day' });
  svg.style.overflow = 'visible';
  const all = [...a, ...b].filter(isNum), mx = Math.max(1, ...all), n = Math.max(a.length, b.length), pad = 2;
  const X = (i) => pad + (n <= 1 ? 0 : (i / (n - 1)) * (w - pad * 2)), Y = (q) => pad + (1 - q / mx) * (hgt - pad * 2);
  for (const [vals, col] of [[b, v('oired')], [a, v('oiadd')]]) {
    const pts = vals.map((q, i) => (isNum(q) ? `${X(i).toFixed(1)},${Y(q).toFixed(1)}` : null)).filter(Boolean);
    if (pts.length > 1) s('path', { d: 'M' + pts.join('L'), style: `fill:none;stroke:${col};stroke-width:1.5;stroke-linejoin:round;stroke-linecap:round` }, svg);
    const last = vals.length - 1;
    if (isNum(vals[last])) s('circle', { cx: X(last), cy: Y(vals[last]), r: 2.2, style: `fill:${col}` }, svg);
  }
  return svg;
}
function kpiStrip(later) {
  const d = D(), a = A(), M = mkt(), x = st(M, a), thr = cfg().rvol_active;
  const prev = a > 0 ? d.scans[a - 1].time : null;
  const tile = (label, big, unit, desc, mk) => {
    const sp = h('div', { class: 'kpi-sp' });
    later.push(() => { const w = Math.max(120, Math.min(200, sp.clientWidth || 190)); sp.replaceChildren(mk(w)); });
    return h('div', { class: 'kpi' }, h('div', { class: 'eyebrow', text: label }), h('div', { class: 'kpi-v' }, ...[].concat(big), unit ? h('span', { class: 'kpi-u', text: unit }) : null),
      h('div', { class: 'kpi-d', text: desc }), sp);
  };
  const rv = x.rvol_med;
  const rvDesc = !isNum(rv) ? 'No RVOL in this scan' : rv < thr ? 'Half the names trade below their usual pace for this time of day' : 'Half the names trade above their usual pace for this time of day';
  const ln = (key, color, ref) => (w) => spark({ kind: 'line', values: series(M, key), color, w, h: 26, ref, label: key });
  const evBig = [h('span', { class: 'kpi-pair' }, String(x.add_k ?? 0), h('i', { class: 'sq', style: { background: v('oiadd') } })),
    h('span', { class: 'kpi-pair' }, String(x.red_k ?? 0), h('i', { class: 'sq', style: { background: v('oired') } }))];
  return h('div', { class: 'kpis' },
    tile('Median RVOL', fmt(rv, 0), `of ${thr} normal`, rvDesc, ln('rvol_med', v('rvol'), thr)),
    tile(`RVOL above ${thr}`, String(x.rvol_k ?? '–'), x.rvol_n ? `${pcs(x.rvol_k, x.rvol_n)} of ${x.rvol_n}` : '', 'Names busier than normal right now', ln('rvol_k', v('rvol'))),
    tile('RVOL rising', a > 0 ? String(x.rv_up ?? '–') : '–', a > 0 && x.rv_in ? pcs(x.rv_up, x.rv_in) : '',
      a > 0 ? `${x.rv_dn} falling since ${prev} · matched names` : 'Starts with the second scan', ln('rv_up', v('rvol'))),
    tile('Net OI up', String(x.oi_up ?? '–'), x.oi_n ? pcs(x.oi_up, x.oi_n) : '', x.oi_n ? `${x.oi_down} with OI down · median ${fmtSigned(x.oi_med, 2, '%')}` : 'No OI in this scan', ln('oi_up', v('oiadd'))),
    tile('Unusual OI events today', evBig, '', `added · reduced · +${x.add_new ?? 0} / +${x.red_new ?? 0} ${a > 0 ? 'in the last candle' : 'so far'}`,
      (w) => twoLines(series(M, 'add_k'), series(M, 'red_k'), w, 26)),
  );
}

// ---------------------------------------------------------------- sector participation (bubbles)
function participationCard(later) {
  const d = D(), a = A(), c = cfg(), oiGuide = (c.vitals || {}).positioning_building_pct ?? 1.5;
  const rows = sectorRows(a).filter((r) => !r.thin && !r.unmapped);
  const chart = h('div', { class: 'chart-box bub' });
  later.push(() => bubbles(chart, {
    points: rows.map((r) => ({ key: r.key, label: r.label, x: r.x.oi_med, y: r.x.rvol_med, n: r.x.n, tone: Math.sign((r.x.up || 0) - (r.x.down || 0)) })),
    xGuide: oiGuide, yGuide: c.rvol_active, height: 430, onPick: (k) => goSector(k),
    tip: (p) => { const x = rows.find((r) => r.key === p.key).x; return [p.label, [{ color: v('rvol'), label: 'median RVOL', value: fmt(x.rvol_med, 0) }, { color: v('oiadd'), label: 'median net OI', value: fmtSigned(x.oi_med, 2, '%') },
      { color: v('up'), label: 'up', value: String(x.up) }, { color: v('down'), label: 'down', value: String(x.down) }, { label: 'names', value: String(x.n) }], 'Click to open this sector.']; },
  }));
  return h('section', { class: 'card grow145' },
    h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: 'Sector participation' }),
      h('p', { text: 'Is volume unusual where OI is building? Each sector by its median RVOL and its median net OI. Thin groups are left out.' }))),
    rows.length ? chart : h('div', { class: 'empty-row', text: 'No sector has enough names in this scan.' }),
    h('div', { class: 'card-f col' }, h('span', { class: 'legend' }, h('span', { class: 'lk' }, h('i', { class: 'ring', style: { borderColor: v('up'), background: mixc('up', 30) } }), 'More names up'),
      h('span', { class: 'lk' }, h('i', { class: 'ring', style: { borderColor: v('down'), background: mixc('down', 30) } }), 'More names down')),
    h('span', { text: `Grey when even · bubble area = names in the sector · guides at RVOL ${c.rvol_active} and the ${fmtSigned(oiGuide, 1, '%')} OI-building threshold` })));
}

// ---------------------------------------------------------------- two short ranked lists
function rankList(title, sub, valHead, rows, valText, max, emptyText) {
  const a = A();
  const head = h('div', { class: 'rl-row rl-head' }, h('span', { text: '#' }), h('span', { text: 'Symbol' }), h('span', { text: 'Sector' }), h('span', { class: 'r', text: valHead }), h('span', { class: 'r', text: 'Price %' }));
  const body = rows.map((r, i) => {
    const p = val(r.m, 'price_pct', a);
    return h('a', { class: 'rl-row hrow', href: '#', onclick: (ev) => { ev.preventDefault(); openStock(r.m.sym); } },
      h('span', { class: 'muted', text: String(i + 1) }), h('span', { class: 'sym', text: r.m.sym }), h('span', { class: 'muted2 ell', text: r.m.sector }),
      h('span', { class: 'rl-v' }, h('span', { class: 'trk' }, h('i', { style: { width: Math.round(40 * clamp(r.v / (max || 1), 0, 1)) + 'px', background: v('rvol') } })), h('b', { text: valText(r.v) })),
      h('span', { class: 'r pc' }, fmtSigned(p, 2, '%'), arrow(p, 'sm')));
  });
  return h('section', { class: 'card' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: title }), h('p', { text: sub }))),
    h('div', { class: 'rl' }, head, ...body, rows.length ? null : h('div', { class: 'empty-row', text: emptyText })));
}
function highestCard() {
  const a = A();
  const rows = present(a).map((m) => ({ m, v: val(m, 'rvol_pct', a) })).filter((r) => isNum(r.v)).sort((p, q) => q.v - p.v || p.m.sym.localeCompare(q.m.sym)).slice(0, 8);
  return rankList('Highest RVOL now', 'Volume against the usual volume by this time of day', 'RVOL', rows, (q) => fmt(q, 0), rows[0]?.v, 'No RVOL in this scan.');
}
function pickingUpCard() {
  const d = D(), a = A();
  const rows = a > 0 ? present(a).map((m) => ({ m, v: m.d.drvol[a] })).filter((r) => isNum(r.v) && r.v > 0).sort((p, q) => q.v - p.v || p.m.sym.localeCompare(q.m.sym)).slice(0, 8) : [];
  return rankList('Volume picking up', a > 0 ? `Largest rise in RVOL since ${d.scans[a - 1].time}, in points` : 'Largest rise in RVOL since the previous scan, in points', 'Rise', rows, (q) => fmtSigned(q, 1), rows[0]?.v,
    a > 0 ? 'No name’s RVOL rose since the previous scan.' : 'Starts with the second scan of the day.');
}

// ---------------------------------------------------------------- volume (and OI) through the day, sector by sector
function flowDefs() {
  const c = cfg(), thr = c.rvol_active, top = c.heat_rvol_max || 200;
  const sq = (q, lo, hi, hue) => (isNum(q) ? mixc(hue, 8 + 92 * clamp((q - lo) / (hi - lo), 0, 1), v('mid')) : null);
  const dv = (q, lim, pos, neg) => (isNum(q) ? (Math.abs(q) < 1e-9 ? v('mid') : mixc(q > 0 ? pos : neg, 12 + 88 * Math.min(1, Math.abs(q) / lim), v('mid'))) : null);
  const bar = (k, n, hue = 'rvol') => h('span', { class: 'hx' }, h('span', { class: 'trk' }, h('i', { style: { width: n ? Math.round((60 * k) / n) + 'px' : 0, background: v(hue) } })), h('span', { text: n ? `${k}/${n}` : '–' }));
  return {
    rvmed: { label: 'Median RVOL', get: (x) => x.rvol_med, color: (q) => sq(q, 40, top, 'rvol'), nowHead: 'Median', now: (x) => h('b', { text: fmt(x.rvol_med, 0) }), extraHead: `Above ${thr}`, extra: (x) => bar(x.rvol_k, x.rvol_n),
      rows: (x) => [{ color: v('rvol'), label: 'median RVOL', value: fmt(x.rvol_med, 0) }, { label: `RVOL above ${thr}`, value: x.rvol_n ? `${x.rvol_k}/${x.rvol_n}` : '–' }],
      legend: ['40', `${top}+`, 'rvol'], note: 'Median RVOL of the sector’s names at each candle.' },
    rv100: { label: `RVOL > ${thr}`, get: (x) => (x.rvol_n ? (100 * x.rvol_k) / x.rvol_n : null), color: (q) => sq(q, 0, 100, 'rvol'), nowHead: 'Share', now: (x) => h('b', { text: x.rvol_n ? pcs(x.rvol_k, x.rvol_n) : '–' }), extraHead: `Above ${thr}`, extra: (x) => bar(x.rvol_k, x.rvol_n),
      rows: (x) => [{ color: v('rvol'), label: `RVOL above ${thr}`, value: x.rvol_n ? `${x.rvol_k}/${x.rvol_n} · ${pcs(x.rvol_k, x.rvol_n)}` : '–' }],
      legend: ['0%', '100%', 'rvol'], note: `Share of the sector’s names trading above RVOL ${thr} at each candle.` },
    rvup: { label: 'RVOL rising', get: (x) => (x.rv_in ? (100 * (x.rv_up - x.rv_dn)) / x.rv_in : null), color: (q) => dv(q, 70, 'rvol', 'ink3'), nowHead: 'Rising', now: (x) => h('b', { text: x.rv_in ? `${x.rv_up}/${x.rv_in}` : '–' }), extraHead: 'Falling', extra: (x) => bar(x.rv_dn, x.rv_in, 'ink3'),
      rows: (x) => [{ color: v('rvol'), label: 'RVOL rose', value: x.rv_in ? `${x.rv_up}/${x.rv_in}` : '–' }, { color: v('ink3'), label: 'RVOL fell', value: x.rv_in ? `${x.rv_dn}/${x.rv_in}` : '–' }],
      legend: ['More falling', 'More rising', 'ink3', 'rvol'], note: 'Names whose RVOL rose minus names whose RVOL fell since the previous scan, matched names only.' },
    oiud: { label: 'Net OI ↑ / ↓', get: (x) => (x.oi_n ? (100 * (x.oi_up - x.oi_down)) / x.oi_n : null), color: (q) => dv(q, 70, 'oiadd', 'oired'), nowHead: 'OI up', now: (x) => h('b', { text: x.oi_n ? `${x.oi_up}/${x.oi_n}` : '–' }), extraHead: 'Median OI', extra: (x) => h('span', { text: fmtSigned(x.oi_med, 2, '%') }),
      rows: (x) => [{ color: v('oiadd'), label: 'net OI up', value: x.oi_n ? `${x.oi_up}/${x.oi_n}` : '–' }, { color: v('oired'), label: 'net OI down', value: x.oi_n ? `${x.oi_down}/${x.oi_n}` : '–' }, { label: 'median net OI', value: fmtSigned(x.oi_med, 2, '%') }],
      legend: ['More OI down', 'More OI up', 'oired', 'oiadd'], note: 'Names with net OI up minus names with net OI down, on the day.' },
    adds: { label: 'OI added', get: (x) => (x.n && isNum(x.add_new_names) ? (100 * x.add_new_names) / x.n : null), color: (q) => sq(q, 0, 30, 'oiadd'), nowHead: 'This candle', now: (x) => h('b', { text: String(x.add_new_names ?? '–') }), extraHead: 'Today', extra: (x) => h('span', { text: `${x.add_k ?? 0} events` }),
      rows: (x) => [{ color: v('oiadd'), label: 'names with an unusual addition', value: `${x.add_new_names ?? 0} of ${x.n}` }],
      legend: ['0%', '30%+', 'oiadd'], note: 'Share of the sector’s names with an unusual OI addition in that candle.' },
    cuts: { label: 'OI reduced', get: (x) => (x.n && isNum(x.red_new_names) ? (100 * x.red_new_names) / x.n : null), color: (q) => sq(q, 0, 30, 'oired'), nowHead: 'This candle', now: (x) => h('b', { text: String(x.red_new_names ?? '–') }), extraHead: 'Today', extra: (x) => h('span', { text: `${x.red_k ?? 0} events` }),
      rows: (x) => [{ color: v('oired'), label: 'names with an unusual reduction', value: `${x.red_new_names ?? 0} of ${x.n}` }],
      legend: ['0%', '30%+', 'oired'], note: 'Share of the sector’s names with an unusual OI reduction in that candle.' },
  };
}
function ramp(def) {
  const [lo, hi, a1, b1] = def.legend;
  const cols = b1 ? [...[100, 70, 40].map((k) => mixc(a1, k, v('mid'))), v('mid'), ...[40, 70, 100].map((k) => mixc(b1, k, v('mid')))]
    : [8, 30, 55, 78, 100].map((k) => mixc(a1, k, v('mid')));
  return h('div', { class: 'ramp' }, h('span', { text: lo }), ...cols.map((c) => h('i', { style: { background: c } })), h('span', { text: hi }));
}
function volumeCard() {
  const a = A(), defs = flowDefs(), key = defs[state.flows.measure] ? state.flows.measure : 'rvmed', def = defs[key], M = mkt();
  const rows = sectorRows(a);
  const rank = (p, q) => (def.get(q.x) ?? -1e9) - (def.get(p.x) ?? -1e9);
  // main sectors ranked by the measure; thin ones keep the page's usual order beneath them; Unmapped is left out
  const main = rows.filter((r) => !r.thin && !r.unmapped).sort(rank), tail = rankRows(rows.filter((r) => r.thin && !r.unmapped));
  const grid = heatGrid({ def, nowHead: def.nowHead, extraHead: def.extraHead, nowW: 80, extraW: 130,
    rows: [{ pin: true, label: state.scope === 'fo' ? 'F&O map' : 'All stocks', g: M, nText: String(st(M, a).n), extra: def.extra(st(M, a)) },
      ...[...main, ...tail].map((r) => ({ code: r.code, label: r.label, g: r.g, nText: `${r.x.n}${r.map_n ? '/' + r.map_n : ''}`, faded: r.thin, extra: def.extra(r.x), onClick: () => goSector(r.key) }))] });
  const ctrl = seg(Object.entries(defs).map(([k, q]) => ({ v: k, t: q.label })), key, (k) => { state.flows.measure = k; store.set('flowMeasure', k); hooks.render(); }, 'Measure');
  return section('Volume through the day', 'Where activity has been building, sector by sector. Switch the measure to see OI on the same grid.', ctrl, grid,
    h('div', { class: 'card-f' }, h('span', { class: 'legend' }, ramp(def), h('span', { text: `${def.note} Ranked by ${def.label.toLowerCase()} now. Faded rows have fewer than ${cfg().thin_group_n} names. Click a row to open the sector; click a cell to view that scan.` }))));
}
