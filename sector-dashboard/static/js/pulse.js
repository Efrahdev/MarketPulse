// Pulse: the market read, vital signs, the session, what the last candle changed, OI by sector,
// where the breadth is, and what sits beneath the surface.
import {
  state, D, A, cfg, st, val, mkt, idxs, series, xsNow, present, sectorRows, code, pill, intervalStreak, marketRead, vitals, keyMoments,
  section, eyebrow, codeChip, arrow, udPair, legendKey, ladder, chipList, seg, goSector, openStock, go, hooks,
  h, v, mixc, isNum, fmtSigned, fmt, pcs, hhmm, hover, icon, ICON,
} from './core.js';
import { sessionChart, spark, oiSectorChart, dotStrip, stack100, divCols } from './charts.js';
import { LOCC, LOCB, LOC_LABEL, LOC_LONG, LOC_BAND, RVB } from './util.js';

export function renderPulse(el, later) {
  el.replaceChildren(
    readSection(later),
    h('div', { class: 'row2' }, sessionCard(later), sinceCard()),
    oiBySectorCard(later),
    breadthCard(),
    beneath(later),
  );
}

// ---------------------------------------------------------------- market read + vital signs
function readSection() {
  const d = D(), a = A(), M = mkt(), x = st(M, a), read = marketRead(a);
  const left = h('div', { class: 'read-l' },
    eyebrow(`Market read · ${d.scans[a].time} IST · ${x.n} names`),
    h('h1', { class: 'headline', text: read.headline }),
    h('p', { class: 'lede' }, ...read.para));
  const idx = h('div', { class: 'idx-chips' });
  for (const ix of d.indices) {
    const p = ix.b.pres[a] ? val(ix.b, 'price_pct', a) : null, l = ix.b.d.loc[a];
    idx.append(h('div', { class: 'idx-chip' },
      h('div', { class: 'ic-l' }, h('span', { class: 'ic-n', text: ix.name }), h('span', { class: 'ic-v' }, fmtSigned(p, 2, '%'), arrow(p))),
      h('div', { class: 'ic-r', title: l == null ? '' : LOC_LONG[l] }, ladder(l), h('span', { text: l == null ? '–' : LOC_LABEL[l] }))));
  }
  if (d.indices.length) left.append(idx);
  const secs = sectorRows(a).filter((r) => !r.thin && !r.unmapped);
  const bucket = (dir) => {
    for (const lvl of [2, 1]) {
      const list = secs.filter((r) => r.x.score === dir * lvl).sort((p, q) => dir * ((q.x.med ?? 0) - (p.x.med ?? 0)));
      if (list.length) return { label: `${lvl === 2 ? 'Strong ' : ''}${dir > 0 ? 'up' : 'down'}`, list };
    }
    return { label: dir > 0 ? 'Up' : 'Down', list: [] };
  };
  const strong = h('div', { class: 'strong-rows' });
  for (const dir of [1, -1]) {
    const b = bucket(dir);
    const row = h('div', { class: 'sr' }, h('span', { class: 'sr-l', text: b.label[0].toUpperCase() + b.label.slice(1) }));
    if (!b.list.length) row.append(h('span', { class: 'muted small', text: `No sector scores ${dir > 0 ? 'up' : 'down'}` }));
    for (const r of b.list.slice(0, 4)) {
      row.append(h('a', { class: 'sec-chip', href: '#', onclick: (ev) => { ev.preventDefault(); goSector(r.key); } },
        h('span', { class: 'g', style: { color: dir > 0 ? v('up') : v('down') }, text: Math.abs(r.x.score) === 2 ? (dir > 0 ? '▲▲' : '▼▼') : dir > 0 ? '▲' : '▼' }), r.label));
    }
    strong.append(row);
  }
  left.append(strong);

  const right = h('div', { class: 'read-r' });
  const vs = vitals(a);
  right.append(h('div', { class: 'vs-h' }, eyebrow('Vital signs'),
    h('button', { type: 'button', class: 'linkbtn', 'aria-expanded': String(state.howOpen), onclick: () => { state.howOpen = !state.howOpen; hooks.render(); } }, icon(ICON.info), 'How these are read')));
  if (state.howOpen) {
    right.append(h('div', { class: 'how' }, ...vs.map((r) => h('div', {}, h('b', { text: r.label + ': ' }), r.rule)),
      h('div', { class: 'muted', text: 'Every threshold lives under "vitals" in reference/config.json.' })));
  }
  const M2 = M, xs = idxs();
  const sparks = {
    dir: () => spark({ kind: 'share', values: xs.map((t) => (st(M2, t).n ? (100 * st(M2, t).up) / st(M2, t).n : null)), domain: [0, 100], label: 'Share of names up through the day' }),
    mom: () => spark({ kind: 'cols', values: xs.map((t) => (st(M2, t).i_n ? [st(M2, t).i_up, st(M2, t).i_down] : null)), label: 'Last-candle breadth through the day' }),
    loc: () => spark({ kind: 'line', color: v('up'), area: true, values: xs.map((t) => (st(M2, t).pdh_n ? (100 * st(M2, t).pdh_k) / st(M2, t).pdh_n : null)), label: 'Share above PD high through the day' }),
    par: () => spark({ kind: 'line', color: v('rvol'), ref: cfg().rvol_active, values: series(M2, 'rvol_med'), minSpan: 40, label: 'Median RVOL through the day' }),
    pos: () => spark({ kind: 'line', color: v('oiadd'), values: series(M2, 'oi_med'), minSpan: 0.6, label: 'Median net OI through the day' }),
  };
  for (const r of vs) {
    const big = r.big ? udPair(r.big[0], r.big[1], 'big')
      : r.bigText ? h('span', { class: 'vs-big' }, r.bigText[0], h('span', { class: 'vs-unit', text: r.bigText[1] })) : null;
    const row = h('div', { class: 'vs-row' },
      h('span', { class: 'vs-l', text: r.label }),
      h('span', { class: 'vs-s' }, h('i', { class: 'sdot', style: { background: v(r.hue), boxShadow: `0 0 0 3px ${mixc(r.hue, 22)}` } }), r.status),
      h('span', { class: 'vs-v' }, big || '–'),
      h('span', { class: 'vs-d', text: r.desc }),
      h('span', { class: 'vs-sp' }, sparks[r.key]()));
    hover(row.querySelector('.vs-s'), () => [`${r.label}: ${r.status}`, [], r.rule]);
    right.append(row);
  }
  return h('section', { class: 'read', 'aria-label': 'Market read' }, left, right);
}

// ---------------------------------------------------------------- the session
function sessionCard(later) {
  const d = D(), a = A(), M = mkt(), xs = idxs();
  const chart = h('div', { class: 'chart-box session' });
  const legend = h('div', { class: 'legend' },
    h('span', { class: 'lk' }, h('i', { class: 'sq', style: { background: `linear-gradient(180deg, ${mixc('up', 55)} 50%, ${mixc('down', 55)} 50%)` } }), 'Share of names up'),
    ...d.indices.map((ix, k) => h('span', { class: 'lk' }, h('i', { class: 'ln', style: { background: k ? v('ink3') : v('ink') } }), ix.name)));
  const card = section('The session', `One axis from the ${cfg().market_open} open to the ${cfg().market_close} close. Hover a candle for its numbers; click to view that scan.`, legend, chart);
  const km = keyMoments(a);
  card.append(h('div', { class: 'km' }, eyebrow('Key moments'),
    km.length ? h('ol', {}, ...km.map((m) => h('li', {}, h('a', { href: '#', class: 'km-t', text: m.time, onclick: (ev) => { ev.preventDefault(); hooks.setAsof(m.t); } }), h('span', { text: m.text }))))
      : h('div', { class: 'muted small', text: 'Key moments appear from the second scan.' })));
  const share = xs.map((t) => (st(M, t).n ? (100 * st(M, t).up) / st(M, t).n : null));
  const hiIdx = share.reduce((b, q, i) => (isNum(q) && (b < 0 || q > share[b]) ? i : b), -1);
  later.push(() => sessionChart(chart, {
    open: d.open, close: d.close, tf: d.tf, xs: xsNow(), share,
    indices: d.indices.map((ix) => ({ name: ix.name, values: xs.map((t) => (ix.b.pres[t] ? val(ix.b, 'price_pct', t) : null)) })),
    iup: series(M, 'i_up'), idown: series(M, 'i_down'), n: series(M, 'n'), streak: intervalStreak(M, a),
    hiLabel: hiIdx >= 0 && d.xs[hiIdx] <= d.open + 60 ? 'Opening high' : 'Session high',
    onPick: (i) => hooks.setAsof(i),
    tip: (i) => {
      const y = st(M, i);
      const rows = [{ color: v('up'), label: 'up', value: `${y.up} · ${pcs(y.up, y.n)}` }, { color: v('down'), label: 'down', value: `${y.down} · ${pcs(y.down, y.n)}` },
        { label: 'A/D', value: y.ad != null ? y.ad.toFixed(2) : '–' },
        { label: 'last candle up / down', value: y.i_n ? `${y.i_up} / ${y.i_down}` : 'first scan' }];
      for (const ix of d.indices) rows.push({ label: ix.name, value: fmtSigned(ix.b.pres[i] ? val(ix.b, 'price_pct', i) : null, 2, '%') });
      return [`${d.scans[i].time} · ${d.scans[i].candles} candles`, rows, 'Click to view this scan.'];
    },
  }));
  card.classList.add('grow2');
  return card;
}

// ---------------------------------------------------------------- since the previous scan
function sinceCard() {
  const d = D(), a = A(), M = mkt(), x = st(M, a), p = a > 0 ? st(M, a - 1) : null, sc = d.scans[a];
  const prevT = a > 0 ? d.scans[a - 1].time : null;
  const chipTxt = a === 0 ? `${cfg().market_open} → ${sc.time}` : `${prevT} → ${sc.time}${sc.span > 1 ? ` · ${sc.span}-candle gap` : ''}`;
  const body = h('div', { class: 'since' });
  if (a > 0 && x.i_n) {
    const run = intervalStreak(M, a);
    body.append(h('div', { class: 'rf' },
      h('div', { class: 'rf-n' }, h('span', {}, h('b', { text: String(x.i_up) }), ' rose'), h('span', {}, h('b', { text: String(x.i_down) }), ' fell')),
      h('div', { class: 'rf-bar', role: 'img', 'aria-label': `${x.i_up} of ${x.i_n} matched names rose, ${x.i_down} fell` },
        x.i_up ? h('span', { style: { flex: `${x.i_up} 1 0`, background: v('up') } }) : null, x.i_down ? h('span', { style: { flex: `${x.i_down} 1 0`, background: v('down') } }) : null),
      h('span', { class: 'rf-s', text: `${pcs(x.i_up, x.i_n)} of ${x.i_n} matched names rose${run > 0 ? ` · rising candle ${run} in a row` : run < 0 ? ` · falling candle ${-run} in a row` : ''}` })));
  } else if (a === 0) {
    body.append(h('div', { class: 'rf-s', text: `First scan of the day: ${sc.candles} completed candle${sc.candles === 1 ? '' : 's'}. Changes appear from the next scan.` }));
  }
  const rows = [
    ['Above PD high', 'pdh_k', 1], ['Above PD VWAP', 'vwap_k', 1], ['At or below PD low', 'pdl_k', -1], [`RVOL above ${cfg().rvol_active}`, 'rvol_k', 0],
  ];
  const tbl = h('div', { class: 'chg-rows' });
  for (const [label, key, good] of rows) {
    const now = x[key], was = p ? p[key] : null, dlt = isNum(now) && isNum(was) ? now - was : null;
    const tone = dlt == null || dlt === 0 ? null : good === 0 ? v('rvol') : dlt * good > 0 ? v('up') : v('down');
    tbl.append(h('div', { class: 'cr' }, h('span', { class: 'cr-l', text: label }),
      was != null ? h('span', { class: 'cr-was', text: String(was) }) : null, was != null ? icon(ICON.arrowR, 11) : null,
      h('span', { class: 'cr-now', text: String(now ?? '–') }),
      h('span', { class: 'cr-d' }, dlt == null ? '' : dlt === 0 ? '0' : (dlt > 0 ? '+' : '−') + Math.abs(dlt),
        dlt ? h('span', { class: 'ar', style: { color: tone }, text: good === 0 ? (dlt > 0 ? '▲' : '▼') : dlt * good > 0 ? '▲' : '▼' }) : null)));
  }
  body.append(tbl);
  const lists = h('div', { class: 'ev-lists' });
  const block = (glyph, gcol, label, items, cls = '') => {
    if (!items || !items.length) return;
    lists.append(h('div', { class: 'evb ' + cls }, h('div', { class: 'evb-h' }, glyph ? h('span', { class: 'gl', style: { color: gcol }, text: glyph }) : null, label, h('span', { class: 'cnt', text: String(items.length) })), chipList(items, 8)));
  };
  const events = a > 0 ? d.log[a].events : [];
  const ev = (label) => (events.find((e) => e.label === label)?.items || []).filter((sym) => d.stockBy[sym] && d.stockBy[sym].pres[a] && (state.scope === 'all' || d.stockBy[sym].klass === 'stock'));
  block('▲', v('up'), 'Closed above yesterday’s high', ev('Closed above PD high'));
  block('▲', v('up'), 'Back above yesterday’s low', ev('Back above PD low'));
  block('▼', v('down'), 'Fell back below yesterday’s high', ev('Fell back to/below PD high'));
  block('▼', v('down'), 'Closed at or below yesterday’s low', ev('Closed at/below PD low'));
  const nb = ev('New bullish'), ns = ev('New bearish'), db = ev('No longer bullish'), ds = ev('No longer bearish');
  if (nb.length || ns.length || db.length || ds.length) {
    const sig = h('div', { class: 'evb' }, h('div', { class: 'evb-h' }, icon(ICON.swap, 13), 'Signal list changes'));
    const line = (label, ...kids) => sig.append(h('div', { class: 'sig-row' }, h('span', { class: 'sig-l', text: label }), h('div', { class: 'chips' }, ...kids)));
    if (nb.length) line('Now bullish', ...nb.slice(0, 8).map((q) => chipFor(q)));
    if (ns.length) line('Now bearish', ...ns.slice(0, 8).map((q) => chipFor(q)));
    if (db.length || ds.length) line('Dropped out', ...db.slice(0, 5).flatMap((q) => [chipFor(q), h('span', { class: 'was', text: 'was bullish' })]), ...ds.slice(0, 5).flatMap((q) => [chipFor(q), h('span', { class: 'was', text: 'was bearish' })]));
    lists.append(sig);
  }
  const names = present(a);
  const addList = a > 0 ? names.filter((m) => m.d.add_new[a] > 0).map((m) => m.sym) : names.filter((m) => m.d.add_k[a] > 0).map((m) => m.sym);
  const redList = a > 0 ? names.filter((m) => m.d.red_new[a] > 0).map((m) => m.sym) : names.filter((m) => m.d.red_k[a] > 0).map((m) => m.sym);
  block(null, null, a > 0 ? 'Unusual OI addition' : 'Unusual OI addition since the open', addList.sort(), 'oi-add');
  block(null, null, a > 0 ? 'Unusual OI reduction' : 'Unusual OI reduction since the open', redList.sort(), 'oi-red');
  if (!lists.childNodes.length && a > 0) lists.append(h('div', { class: 'muted small', text: 'No names crossed a level, changed list or had an unusual OI event in this candle.' }));
  body.append(lists);
  if (a > 0) {
    const earlier = [];
    for (let t = a - 1; t >= 0 && earlier.length < 3; t--) earlier.push(d.scans[t].time);
    body.append(h('a', { class: 'earlier', href: '#', onclick: (ev2) => { ev2.preventDefault(); hooks.openLog(); } }, `Earlier scans: ${earlier.join(', ')}${a > 3 ? ' …' : ''}`, icon(ICON.chevR)));
  }
  const card = section(a === 0 ? 'First scan' : `Since ${prevT}`, a === 0 ? 'What the first scan shows' : sc.span > 1 ? `What the last ${sc.span} candles changed (a scan was missed)` : 'What the last candle changed',
    h('span', { class: 'mono-chip', text: chipTxt }), body);
  card.classList.add('grow1');
  return card;
}
const chipFor = (sym) => h('a', { class: 'chip', href: '#', text: sym, onclick: (ev) => { ev.preventDefault(); openStock(sym); } });

// ---------------------------------------------------------------- OI by sector
function oiBySectorCard(later) {
  const d = D(), a = A(), names = present(a), sc = d.scans[a];
  const by = {};
  for (const m of names) (by[m.sector] = by[m.sector] || []).push(m);
  const cols = sectorRows(a).map((r) => {
    const mem = by[r.key] || [];
    const added = mem.filter((m) => (a > 0 ? m.d.add_new[a] > 0 : m.d.add_k[a] > 0)).map((m) => m.sym).sort();
    const reduced = mem.filter((m) => (a > 0 ? m.d.red_new[a] > 0 : m.d.red_k[a] > 0)).map((m) => m.sym).sort();
    const add = r.x.add_k ?? 0, red = r.x.red_k ?? 0, n = r.x.n;
    return { key: r.key, label: r.label, code: r.code, n, thin: r.thin, unmapped: r.unmapped, added, reduced, add, red,
      addV: state.oiPer10 ? (10 * add) / Math.max(1, n) : add, redV: state.oiPer10 ? (10 * red) / Math.max(1, n) : red };
  }).filter((c) => !c.unmapped || c.add || c.red || c.added.length || c.reduced.length);
  cols.sort((p, q) => (q.add - q.red) - (p.add - p.red) || q.add - p.add || p.code.localeCompare(q.code));
  const tA = cols.reduce((p, c) => p + c.added.length, 0), tR = cols.reduce((p, c) => p + c.reduced.length, 0);
  const across = new Set(cols.flatMap((c) => [...c.added, ...c.reduced])).size;
  const totA = cols.reduce((p, c) => p + c.add, 0), totR = cols.reduce((p, c) => p + c.red, 0);
  const interval = a === 0 ? `${cfg().market_open} → ${sc.time}` : `${d.scans[a - 1].time} → ${sc.time}${sc.span > 1 ? ` (${sc.span}-candle gap)` : ''}`;
  const chart = h('div', { class: 'chart-box oi-sec' });
  const right = h('div', { class: 'legend' }, legendKey(v('oiadd'), 'OI added'), legendKey(v('oired'), 'OI reduced'),
    seg([{ v: 'ev', t: 'Events' }, { v: 'p10', t: 'Per 10 names' }], state.oiPer10 ? 'p10' : 'ev', (q) => { state.oiPer10 = q === 'p10'; hooks.render(); }, 'Measure'));
  const legendGrid = h('div', { class: 'code-grid' }, ...cols.map((c) => h('span', { class: 'cg' }, codeChip(c.code), h('span', { class: 'cg-n', text: c.label }))));
  const card = section('OI by sector', 'Unusual OI additions above the line, reductions below. Top: the candle you are viewing, one block per stock. Bottom: everything since the open. Both keep the same sector order, ranked by net additions since the open, so you can read straight down.', right,
    chart, legendGrid,
    h('div', { class: 'card-f' }, h('span', { text: `An event is a completed candle with an unusually large OI addition or reduction, as the screener flags it. Faded: fewer than ${cfg().thin_group_n} names.` }),
      h('a', { href: '#', class: 'go', onclick: (ev) => { ev.preventDefault(); go('sectors'); } }, 'Drill into a sector', icon(ICON.arrowR))));
  later.push(() => oiSectorChart(chart, {
    cols, per10: state.oiPer10,
    thisCaption: ` · ${interval} · ${tA} addition${tA === 1 ? '' : 's'}, ${tR} reduction${tR === 1 ? '' : 's'} across ${across} name${across === 1 ? '' : 's'}`,
    sinceCaption: ` · ${cfg().market_open} → ${sc.time}, ${sc.candles === d.cols.length ? `all ${sc.candles}` : sc.candles} candle${sc.candles === 1 ? '' : 's'} · ${totA} additions, ${totR} reductions${state.oiPer10 ? ' · bars per 10 names' : ''}`,
    onSector: (k) => goSector(k), onStock: (sym) => openStock(sym),
  }));
  return card;
}

// ---------------------------------------------------------------- where the breadth is
function breadthCard() {
  const a = A(), steps = cfg().breadth_square_steps || [0.5, 1, 2];
  const names = present(a), by = {};
  for (const m of names) { const p = val(m, 'price_pct', a); if (isNum(p)) (by[m.sector] = by[m.sector] || []).push({ sym: m.sym, p, loc: m.d.loc[a] }); }
  const rows = sectorRows(a).map((r) => {
    const mem = by[r.key] || [];
    return { ...r, up: mem.filter((q) => q.p > 0).sort((p, q) => p.p - q.p).map((q) => ({ ...q, beyond: q.loc === 3 })),
      down: mem.filter((q) => q.p < 0).sort((p, q) => q.p - p.p).map((q) => ({ ...q, beyond: q.loc === 0 })) };
  });
  const main = rows.filter((r) => !r.thin && !r.unmapped).sort((p, q) => (q.x.up - q.x.down) / q.x.n - (p.x.up - p.x.down) / p.x.n || (q.x.med ?? 0) - (p.x.med ?? 0));
  const tail = rows.filter((r) => r.thin || r.unmapped).sort((p, q) => (p.unmapped ? 1 : 0) - (q.unmapped ? 1 : 0) || (q.x.up - q.x.down) / q.x.n - (p.x.up - p.x.down) / p.x.n || (q.x.med ?? 0) - (p.x.med ?? 0));
  const maxD = Math.max(1, ...rows.map((r) => r.down.length)), maxU = Math.max(1, ...rows.map((r) => r.up.length));
  const center = 28 + maxD * 11 + 4, stripW = center + 4 + maxU * 11 + 30;
  const gridCols = `236px 118px ${stripW}px 44px 70px 96px 66px`;
  const head = h('div', { class: 'bt-head', style: { gridTemplateColumns: gridCols } },
    h('span', { text: 'Sector · names' }), h('span', { text: 'Score' }),
    h('span', { class: 'bt-dir', style: { width: stripW + 'px' } }, h('span', { style: { width: center - 6 + 'px' }, class: 'l', text: '◀ Down' }), h('span', { class: 'r', text: 'Up ▶' })),
    h('span', { class: 'r', text: '% up' }), h('span', { class: 'r', text: 'Median' }), h('span', { text: 'Through the day' }), h('span', { text: 'Last candle' }));
  const rowEl = (r) => {
    const x = r.x;
    const el = h('a', { class: 'hrow bt-row' + (r.thin || r.unmapped ? ' faded' : ''), href: '#', style: { gridTemplateColumns: gridCols }, onclick: (ev) => { ev.preventDefault(); goSector(r.key); } },
      h('span', { class: 'bt-name' }, codeChip(r.code), h('span', { class: 'nm', text: r.label }), h('span', { class: 'nn', text: `${x.n}${r.map_n ? '/' + r.map_n : ''}` })),
      h('span', {}, pill(x, `${r.label}: sector score${r.unmapped ? ' (not in the sector map)' : ''}`, { sm: true })),
      dotStrip({ width: stripW, center, up: r.up, down: r.down, steps, label: `${r.label}: ${x.up} up, ${x.down} down`, onPick: (sym) => openStock(sym) }),
      h('span', { class: 'r muted2', text: pcs(x.up, x.n) }),
      h('span', { class: 'r b' }, fmtSigned(x.med, 2, '%')),
      h('span', {}, spark({ kind: 'zero', w: 88, h: 22, values: series(r.g, 'med'), minSpan: 0.4, label: `${r.label} median Price % through the day` })),
      h('span', { class: 'lc' }, x.i_n ? udPair(x.i_up, x.i_down, 'sm') : h('span', { class: 'muted', text: '–' })));
    return el;
  };
  const shades = [32, 54, 76, 100].map((k) => h('i', { class: 'sq', style: { background: k === 100 ? v('up') : mixc('up', k, v('surface')) } }));
  const right = h('div', { class: 'legend' }, h('span', { class: 'lk' }, ...shades, h('span', { style: { marginLeft: '4px' }, text: `${steps[0]} · ${steps[1]} · ${steps[2]}%+ move` })),
    h('span', { class: 'lk' }, h('i', { class: 'sq ring', style: { background: v('up') } }), 'beyond yesterday’s high or low'),
    h('a', { href: '#', class: 'go', onclick: (ev) => { ev.preventDefault(); go('sectors'); } }, 'Open Sectors', icon(ICON.arrowR)));
  const box = h('div', { class: 'bt-scroll' }, h('div', { class: 'bt' }, head, ...main.map(rowEl),
    tail.length ? h('div', { class: 'bt-sub', text: `Thin groups · fewer than ${cfg().thin_group_n} names · faded` }) : null, ...tail.map(rowEl)));
  return section('Where the breadth is', 'Every stock is one square: left of the line if it is down on the day, right if it is up. Sectors are ranked by net breadth; click one to drill into its industries.', right, box);
}

// ---------------------------------------------------------------- beneath the surface
function beneath(later) {
  const d = D(), a = A(), M = mkt(), x = st(M, a), xs = idxs(), act = cfg().rvol_active;
  const bar100 = (parts, tot) => h('div', { class: 'b100' }, ...parts.map((p) => (p.v ? h('span', { style: { flex: `${p.v} 1 0`, background: p.color }, title: `${p.label}: ${p.v} (${pcs(p.v, tot)})` },
    (p.v / tot) >= 0.07 ? h('b', { style: { color: p.ink || v('onstrong') }, text: pcs(p.v, tot) }) : null) : null)));
  const lc = x.loc_counts || [0, 0, 0, 0], ltot = lc.reduce((p, q) => p + q, 0) || 1;
  const locInk = [v('onstrong'), v('ink'), v('ink'), v('onstrong')];
  const locChart = h('div', { class: 'chart-box small' });
  const loc = h('div', { class: 'card sub' }, h('h3', { text: 'Location' }), h('p', { text: 'Where each close sits against yesterday’s low, VWAP and high' }),
    bar100([0, 1, 2, 3].map((i) => ({ v: lc[i], color: LOCB[i], label: LOC_BAND[i], ink: locInk[i] })), ltot),
    h('div', { class: 'legend wrap' }, ...[0, 1, 2, 3].map((i) => h('span', { class: 'lk' }, h('i', { class: 'sq', style: { background: LOCB[i] } }), LOC_BAND[i], h('b', { text: String(lc[i]) })))), locChart);
  later.push(() => stack100(locChart, { open: d.open, close: d.close, xs: xsNow(), totals: xs.map((t) => (st(M, t).loc_counts || []).reduce((p, q) => p + q, 0)),
    layers: [0, 1, 2, 3].map((i) => ({ color: LOCB[i], values: xs.map((t) => (st(M, t).loc_counts || [])[i] || 0) })),
    tip: (i) => { const y = st(M, i), tot = (y.loc_counts || []).reduce((p, q) => p + q, 0); return [d.scans[i].time, [3, 2, 1, 0].map((k) => ({ color: LOCB[k], label: LOC_BAND[k], value: `${(y.loc_counts || [])[k] ?? 0} · ${pcs((y.loc_counts || [])[k] ?? 0, tot)}` }))]; } }));
  const rb = x.rv_bands || [0, 0, 0, 0], rtot = rb.reduce((p, q) => p + q, 0) || 1;
  const bands = [`≤ ${act / 2}`, `${act / 2} → ${act}`, `${act} → ${2 * act}`, `> ${2 * act}`];
  const actChart = h('div', { class: 'chart-box small' });
  const actCard = h('div', { class: 'card sub' }, h('h3', { text: 'Activity' }), h('p', { text: `RVOL bands: volume against the usual volume by this time of day (${act} = normal)` }),
    bar100([0, 1, 2, 3].map((i) => ({ v: rb[i], color: RVB[i], label: bands[i], ink: i < 3 ? v('ink') : v('onstrong') })), rtot),
    h('div', { class: 'legend wrap' }, ...[0, 1, 2, 3].map((i) => h('span', { class: 'lk' }, h('i', { class: 'sq', style: { background: RVB[i] } }), bands[i], h('b', { text: String(rb[i]) })))), actChart);
  later.push(() => stack100(actChart, { open: d.open, close: d.close, xs: xsNow(), totals: xs.map((t) => (st(M, t).rv_bands || []).reduce((p, q) => p + q, 0)),
    layers: [0, 1, 2, 3].map((i) => ({ color: RVB[i], values: xs.map((t) => (st(M, t).rv_bands || [])[i] || 0) })),
    tip: (i) => { const y = st(M, i), tot = (y.rv_bands || []).reduce((p, q) => p + q, 0); return [d.scans[i].time, [3, 2, 1, 0].map((k) => ({ color: RVB[k], label: bands[k], value: `${(y.rv_bands || [])[k] ?? 0} · ${pcs((y.rv_bands || [])[k] ?? 0, tot)}` })).concat([{ label: 'median RVOL', value: fmt(y.rvol_med, 0) }])]; } }));
  const oiChart = h('div', { class: 'chart-box small' });
  const upS = a > 0 ? series(M, 'add_new') : series(M, 'add_k'), dnS = a > 0 ? series(M, 'red_new') : series(M, 'red_k');
  const oiCard = h('div', { class: 'card sub' }, h('h3', { text: 'Unusual OI' }), h('p', { text: 'Names with a new unusual OI addition (above) or reduction (below) in each candle' }),
    h('div', { class: 'oi-big' },
      h('div', {}, h('div', { class: 'ob' }, h('i', { class: 'dot', style: { background: v('oiadd') } }), h('b', { text: String(a > 0 ? x.add_new ?? 0 : x.add_k ?? 0) }), h('span', { text: 'added' })), h('div', { class: 'os', text: `${x.add_k ?? 0} events today` })),
      h('div', {}, h('div', { class: 'ob' }, h('i', { class: 'dot', style: { background: v('oired') } }), h('b', { text: String(a > 0 ? x.red_new ?? 0 : x.red_k ?? 0) }), h('span', { text: 'reduced' })), h('div', { class: 'os', text: `${x.red_k ?? 0} events today` }))),
    oiChart);
  later.push(() => divCols(oiChart, { open: d.open, close: d.close, tf: d.tf, xs: xsNow(), up: upS.map((q, i) => (i === 0 && a > 0 ? st(M, 0).add_k : q)), down: dnS.map((q, i) => (i === 0 && a > 0 ? st(M, 0).red_k : q)), upColor: v('oiadd'), downColor: v('oired'), height: 92,
    tip: (i) => { const y = st(M, i); return [`${d.scans[i].time}${i === 0 ? ' · since the open' : ''}`, [{ color: v('oiadd'), label: 'new OI addition events', value: String(i === 0 ? y.add_k ?? 0 : y.add_new ?? '–') }, { color: v('oired'), label: 'new OI reduction events', value: String(i === 0 ? y.red_k ?? 0 : y.red_new ?? '–') }, { label: 'events today (add / reduce)', value: `${y.add_k ?? '–'} / ${y.red_k ?? '–'}` }]]; } }));
  return h('div', { class: 'beneath' },
    h('div', { class: 'bn-h' }, h('h2', { text: 'Beneath the surface' }), h('span', { text: `Location, activity and positioning for all ${x.n} names, now and through the day` })),
    h('div', { class: 'bn-row' }, loc, actCard, oiCard));
}
