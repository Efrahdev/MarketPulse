// Scan (rebuilt 1 Dec 2026, Arhaan): a top-down breadth scan over the current futures series (expiry to expiry).
//   Sectors view   sector -> industry -> stock, folded and unfolded. Stocks view: one flat list.
//   The frozen part: name, score (0 to 100) and each factor's reading with a bar for its share of the points.
//   The full-width board pages through as many comfortably spaced sessions as fit. Each session shows
//   session (newest first), five numbers per session: OI candles above average, delivery qty and delivery % against
//   the baseline, the day's net OI change, and price against its 20-day average. Sessions sit on alternate bands.
//   Every metric heading sorts (within each level in the Sectors view). Click a stock to open its card.
// Data: /api/scan (sdash/breadth.py, where every rule is written down).
import { state, D, hooks, api, store, pageHead, seg, code, openStock, h, isNum, hover, icon, ICON } from './core.js';
import { capsule as pwmCap, scanPriceHistory } from './momentum.js';
import { fmtQty } from './stockcharts.js';

// the factors, in the order the score bar stacks them; each colour is shared by its column, its bar and its segment
const FX = [
  { k: 'fresh', t: 'Fresh OI', s: 'OI candles above average', c: 'var(--sbx-fresh)' },
  { k: 'noi', t: 'Net OI', s: 'Futures OI over the series', c: 'var(--sbx-noi)' },
  { k: 'dq', t: 'Dlv qty', s: 'Delivered quantity vs baseline', c: 'var(--sbx-dq)' },
  { k: 'dp', t: 'Dlv %', s: 'Delivery % vs baseline', c: 'var(--sbx-dp)' },
  { k: 'trend', t: 'Trend', s: 'Price vs 20 and 50-day averages', c: 'var(--sbx-trend)' },
  { k: 'part', t: 'Breadth', s: 'Members carrying the group', c: 'var(--sbx-part)' },
];
const COLS = ['fresh', 'dq', 'dp', 'trend', 'noi', 'part', 'pwm'];
const FXBY = Object.fromEntries(FX.map((f) => [f.k, f]));

const S = () => state.sbx || (state.sbx = {
  key: null, data: null, loading: null, err: null, errKey: null,
  view: store.get('bx.view', 'tree'), sk: store.get('bx.sk', 'score'), sd: store.get('bx.sd', -1),
  open: new Set(store.get('bx.open', [])), q: '', how: false, scroll: null,
  offset: 0, factors: store.get('bx.factors', true),
});
const dayOf = () => (D() ? D().date : state.meta?.days?.[0]?.date || state.meta?.today_ist);

// quiet: load without drawing the page again when it arrives (the stock card's hover card reads it on the next hover);
// a normal call while a quiet load runs still gets its redraw
function board(quiet = false) {
  const m = S(), date = dayOf();
  if (!date) return null;
  const key = `${date}|${state.version}`;
  if (m.key === key && m.data) return m.data;
  if (!quiet) m.loud = true;
  if (!m.loading && (m.errKey !== key || Date.now() >= m.retryAt)) {
    m.loading = key;
    const done = () => { const loud = m.loud; m.loud = false; if (loud) hooks.render(); };
    api(`/api/scan?date=${encodeURIComponent(date)}&revision=${encodeURIComponent(state.version)}`)
      .then((j) => { if (m.loading !== key) return; m.data = j; m.key = key; m.errKey = null; m.err = null; m.loading = null; done(); })
      .catch((e) => { if (m.loading !== key) return; m.err = String((e && e.message) || e); m.errKey = key; m.retryAt = Date.now() + 4000; m.loading = null; done();
        if (!quiet) setTimeout(() => { if (state.tab === "scan" && m.errKey === key) hooks.render(); }, 4100); });
  }
  return m.key?.startsWith(date + "|") ? m.data : null;
}

/** One stock on the Scan tab for the day in view, for the stock card's hover card (1 Dec 2026, Arhaan):
 * {score, sector, secScore, rank, of} (rank: its place by score among the scored stocks of its sector), or null while
 * the scan loads. Loads quietly. */
export function scanStock(sym) {
  const b = board(true);
  if (!b || S().key !== `${dayOf()}|${state.version}`) return null;
  const r = (b.stocks || []).find((x) => x.sym === sym);
  if (!r) return { score: null, sector: null };
  const peers = (b.stocks || []).filter((x) => x.sector === r.sector && isNum(x.score)).sort((p, q) => q.score - p.score);
  const k = peers.indexOf(r), sec = (b.sectors || []).find((g) => g.key === r.sector);
  return { score: r.score, sector: r.sector, secScore: sec ? sec.score : null, rank: k >= 0 ? k + 1 : null, of: peers.length,
    pwm: r.pwm, side: r.side };
}

// ---------------------------------------------------------------- formats
const MINUS = '−';
const dWk = (d) => new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short' });
const dDm = (d) => new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
const sgn = (x, d = 0, unit = '%') => {
  if (!isNum(x)) return '–';
  const v = Math.abs(x).toFixed(d);
  return (Number(v) === 0 ? '' : x > 0 ? '+' : MINUS) + v + unit;
};
const pc = (x, d = 0) => sgn(isNum(x) ? x * 100 : x, d);
const share = (x) => (isNum(x) ? `${Math.round(x * 100)}%` : '–');

// ---------------------------------------------------------------- small visuals
/** The score: the number, and a bar split by what earned it (each factor's points in its colour). */
function scoreCell(r, b, group) {
  const bar = h('span', { class: 'sbx-sbar', 'aria-hidden': 'true' });
  if (isNum(r.score)) {
    for (const f of FX) {
      const p = r.pts && r.pts[f.k];
      if (isNum(p) && p > 0.05) bar.append(h('i', { style: { width: `${p}%`, background: f.c } }));
    }
  }
  const el = h('span', { class: 'sbx-score' + (isNum(r.score) ? '' : ' na') },
    h('b', { text: isNum(r.score) ? String(Math.round(r.score)) : '–' }), bar);
  hover(el, () => [`${r.sym || r.name} · score ${isNum(r.score) ? Math.round(r.score) : 'not scored'}`,
    FX.filter((f) => group || f.k !== 'part').map((f) => {
      const p = r.pts && r.pts[f.k], max = maxPts(f.k, b, group, r);
      const mid = !group && r.imp && r.imp.includes(f.k);
      return { color: f.c, label: f.t, value: isNum(p) ? `${p.toFixed(1)} of ${max.toFixed(0)}${mid ? ', middle reading' : ''}` : 'not read' };
    }), isNum(r.score) ? (group ? `Five factors take 85 points at the stock weights, breadth 15.${lvl0(r) ? '' : ' Fewer members pull each reading a little toward the whole market.'}` : (r.imp && r.imp.length ? 'No 15-minute scans: fresh OI takes the middle reading of all stocks.' : 'Each factor at its full weight.')) : 'Under 60% of the weight could be read.']);
  return el;
}
const lvl0 = (r) => r.key === 'market';
/** The most points a factor can give this row (its weight, re-shared when another factor is unread). */
function maxPts(k, b, group, r) {
  const w = { ...b.weights };
  const tot = group ? 100 : Object.values(w).reduce((a, x) => a + x, 0);
  const wk = group ? (k === 'part' ? b.part_weight : (w[k] * (100 - b.part_weight)) / 100) : w[k];
  const ks = group ? [...Object.keys(w), 'part'] : Object.keys(w);
  const avail = ks.reduce((a, x) => a + ((r.fac && isNum(r.fac[x])) || (r.imp && r.imp.includes(x)) ? (group ? (x === 'part' ? b.part_weight : (w[x] * (100 - b.part_weight)) / 100) : w[x]) : 0), 0);
  return avail ? (wk * tot) / avail : wk;
}
/** One factor's reading over the series, with a thin bar for how much of its points it earned. */
function facCell(k, text, frac, tipFn, extra) {
  const el = h('span', { class: 'sbx-f' + (isNum(frac) ? '' : ' na') },
    h('span', { class: 'sbx-fv' }, text, extra || null),
    h('span', { class: 'sbx-fb', 'aria-hidden': 'true' }, isNum(frac) ? h('i', { style: { width: `${Math.max(frac * 100, frac > 0 ? 4 : 0)}%`, background: FXBY[k].c } }) : null));
  if (tipFn) hover(el, tipFn);
  return el;
}
const trendDots = (a20, a50) => h('span', { class: 'sbx-td' },
  h('i', { class: a20 ? 'on' : a20 === false ? 'off' : 'na', text: '20' }), h('i', { class: a50 ? 'on' : a50 === false ? 'off' : 'na', text: '50' }));

// ---------------------------------------------------------------- the frozen readings
function readings(r, b, group) {
  const R = r.read || {}, F = r.fac || {};
  const out = {};
  out.fresh = facCell('fresh', R.of ? share(R.share) : '–', F.fresh, () => [`${r.sym || r.name} · fresh OI over the series`, [
    { color: FXBY.fresh.c, label: 'Candles above average', value: R.of ? `${R.n} of ${R.of} (${share(R.share)})` : 'no 15-minute scans' },
    { label: `Sessions with ${b.cfg.persist_min}+ such candles`, value: isNum(R.persist) ? share(R.persist) : '–' }],
    '15-minute candles that added futures OI (near + next) above the stock’s own clean average addition.']);
  out.dq = facCell('dq', pc(R.dq), F.dq, () => [`${r.sym || r.name} · delivered quantity`, group
    ? [{ color: FXBY.dq.c, label: 'Delivered value vs baseline', value: pc(R.dq) }]
    : [{ color: FXBY.dq.c, label: 'Series average', value: fmtQty(R.wq) }, { label: 'Baseline average', value: fmtQty(R.bq) }, { label: 'Change', value: pc(R.dq) }],
  `Baseline: the 20 sessions before the series${b.base ? ` (${dDm(b.base[0])} to ${dDm(b.base[1])})` : ''}, expiry days left out.${group ? ' Summed in rupees across members.' : ''}`]);
  out.dp = facCell('dp', pc(R.dp), F.dp, () => [`${r.sym || r.name} · delivery %`, group
    ? [{ color: FXBY.dp.c, label: 'Delivered / traded value vs baseline', value: pc(R.dp) }]
    : [{ color: FXBY.dp.c, label: 'Series average', value: isNum(R.wp) ? R.wp.toFixed(1) + '%' : '–' }, { label: 'Baseline average', value: isNum(R.bp) ? R.bp.toFixed(1) + '%' : '–' }, { label: 'Change', value: pc(R.dp) }],
  'Relative change of the delivery percentage.']);
  out.trend = group
    ? facCell('trend', R.a20 && R.a20[1] ? `${R.a20[0]}/${R.a20[1]}` : '–', F.trend, () => [`${r.name} · trend`, [
      { color: FXBY.trend.c, label: 'Above the 20-day average', value: R.a20 ? `${R.a20[0]} of ${R.a20[1]}` : '–' },
      { label: 'Above the 50-day average', value: R.a50 ? `${R.a50[0]} of ${R.a50[1]}` : '–' },
      { label: '20-day above the 50-day', value: R.x2050 ? `${R.x2050[0]} of ${R.x2050[1]}` : '–' }], null])
    : facCell('trend', trendDots(R.a20, R.a50), F.trend, () => [`${r.sym} · trend`, [
      { color: FXBY.trend.c, label: 'Price', value: isNum(R.px) ? R.px.toFixed(2) : '–' },
      { label: '20-day average', value: isNum(R.m20) ? `${R.m20.toFixed(2)} (${R.a20 ? 'above' : 'below'})` : '–' },
      { label: '50-day average', value: isNum(R.m50) ? `${R.m50.toFixed(2)} (${R.a50 ? 'above' : 'below'})` : '–' }], null]);
  out.noi = facCell('noi', pc(R.noi, 1), F.noi, () => [`${r.sym || r.name} · net OI over the series`, [
    { color: FXBY.noi.c, label: 'Change since the expiry close', value: pc(R.noi, 1) },
    { label: group ? 'Weighted strength (z)' : 'Against its usual daily moves (z)', value: isNum(R.z) ? R.z.toFixed(2) : '–' },
    !group && isNum(R.oi0) ? { label: 'Open interest', value: `${fmtQty(R.oi0)} → ${fmtQty(R.oi)}` } : null],
  'Futures OI from NSE’s close on the expiry day; the live session adds its 15-minute changes. A fall scores nothing.']);
  out.part = group
    ? facCell('part', R.scored ? `${R.strong}/${R.scored}` : '–', F.part, () => [`${r.name} · breadth`, [
      { color: FXBY.part.c, label: `Members scoring ${b.cfg.part_min_score}+`, value: R.scored ? `${R.strong} of ${R.scored}` : '–' },
      { label: 'Effective contributors to fresh OI', value: isNum(R.neff) ? `${R.neff.toFixed(1)} of ${r.n_scan}` : '–' }],
    'Many members adding evenly scores high; one stock carrying the group scores low. Under 5 members, breadth counts in part.'])
    : h('span', { class: 'sbx-pwm' }, pwmCap(r.side, r.pwm));
  out.pwm = h(group ? 'span' : 'button', { type: group ? null : 'button', class: 'sbx-pwm sbx-pw-button', title: 'Previous week momentum · existing three-session score. Click for price charts.', onclick: group ? null : () => { S().priceSym = S().priceSym === r.sym ? null : r.sym; hooks.render(); } }, pwmCap(r.side, r.pwm));
  if (!group) out.part = h('span', { class: 'sbx-pwm', text: '–' });
  return out;
}

// ---------------------------------------------------------------- the session cells
const tone = (x, hi, lo = 0) => (!isNum(x) ? 'na' : x >= hi ? 'hi' : x > lo ? 'mid' : 'lo');
const direction = x => !isNum(x) ? 't-na' : x > 0 ? 'up' : x < 0 ? 'down' : 'flat';
function dayCells(r, b, j, group) {
  const c = r.cells[j] || {};
  const o = c.oi;
  const oiTxt = !o ? '–' : group ? share(o.share) : [h('b', { text: String(o.n) }), h('i', { text: '/' + o.of })];
  const oiT = !o ? 'na' : tone(group ? o.share : o.n / o.of, 0.25, 0.12);
  const a = c.a20;
  return [
    h('td', { class: `sbx-d first oi t-${oiT}` }, h('span', {}, oiTxt)),
    h('td', { class: `sbx-d dq ${direction(c.dq)}` }, pc(c.dq)),
    h('td', { class: `sbx-d dp ${direction(c.dp)}` }, pc(c.dp)),
    h('td', { class: `sbx-d noi ${direction(c.noi)}` }, pc(c.noi, 1)),
    h('td', { class: `sbx-d tr ${group ? direction(a && a[1] ? a[0] / a[1] - .5 : null) : direction(c.d20)}` }, group ? (a ? `${a[0]}/${a[1]}` : '–') : pc(c.d20, 1)),
  ];
}

// ---------------------------------------------------------------- the page
export function renderScan(el, later = []) {
  const m = S(), b = board();
  // app.js builds the next view off-screen. Read the old position synchronously,
  // then restore only after the new view is attached and has a scrollable height.
  const previous = document.querySelector('.sbx-scroll');
  if (previous) m.scroll = [previous.scrollLeft, previous.scrollTop];
  const q = h('label', { class: 'mo-q sbx-q' }, icon(ICON.search, 14), h('input', { type: 'search', placeholder: 'Find a stock, industry or sector', value: m.q, 'aria-label': 'Find in the scan',
    oninput: (e) => { m.q = e.target.value; paint(); } }));
  const how = h('button', { type: 'button', class: 'btn ghost sm' + (m.how ? ' on' : ''), 'aria-expanded': String(m.how), onclick: () => { m.how = !m.how; hooks.render(); } }, icon(ICON.info, 14), 'How it’s scored');
  const win = b && b.dates && b.dates.length ? h('span', { class: 'mo-win' }, h('b', { text: `${dDm(b.dates[0])} – ${dDm(b.dates[b.dates.length - 1])}` }),
    `${b.dates.length} session${b.dates.length === 1 ? '' : 's'} since the ${dDm(b.expiry || b.dates[0])} expiry`) : null;
  const head = pageHead('Scan', null, h('div', { class: 'mo-hr' }, win, how));
  head.classList.add('tight', 'mo-ph');
  const card = h('section', { class: 'card sbx-card' });
  if (b && m.key !== `${dayOf()}|${state.version}`) {
    head.append(h('span', {class: 'muted', role: 'status', text: m.err ? 'Showing the previous scan. Retrying…' : 'Updating scores…'}));
  }
  el.replaceChildren(...[head, m.how && b ? howPanel(b) : null, card].filter(Boolean));
  if (!b) { card.append(h('div', { class: 'sbx-empty', text: m.err ? `The scan could not be read: ${m.err}` : 'Scoring the series…' }));
    if (m.err) card.append(h('button', {class: 'btn', onclick: () => {
      m.errKey = null; m.err = null; hooks.render();
    }}, 'Retry scan'));
    return; }
  if (!b.dates || !b.dates.length) { card.append(h('div', { class: 'sbx-empty', text: b.error || 'No sessions stored yet.' })); return; }

  // Keep old saved day sorts working, but key new sorts by date so they remain
  // attached to the same session when a new session arrives.
  if (typeof m.sk === 'number') m.sk = b.dates[m.sk] ? `day:${b.dates[m.sk]}:oi` : 'score';
  if (String(m.sk).startsWith('day:') && !b.dates.includes(m.sk.split(':')[1])) m.sk = 'score';
  const tools = h('div', { class: 'sbx-tools' });
  const scroller = h('div', { class: 'sbx-scroll', tabindex: '0', role: 'region', 'aria-label': 'Scan table. Scroll vertically for more rows. Use Older and Newer for daily history.' });
  const footer = h('div', { class: 'sbx-foot' });
  head.insertBefore(tools, head.lastChild);
  card.append(scroller, footer);
  const scrollStyle = () => { scroller.classList.toggle('xs', scroller.scrollLeft > 2); scroller.classList.toggle('ys', scroller.scrollTop > 2); };
  scroller.addEventListener('scroll', () => { if (!scroller.isConnected) return; m.scroll = [scroller.scrollLeft, scroller.scrollTop]; scrollStyle(); }, { passive: true });

  const allDays = b.dates.map((_, j) => j).reverse();
  let pageSize = 2;
  const fit = () => {
    const width = scroller.clientWidth || window.innerWidth - 48;
    const css = getComputedStyle(el), phone = window.innerWidth <= 760;
    const size = (key, fallback) => parseFloat(css.getPropertyValue(`--sbx-w-${key}`)) || fallback;
    const fixed = size('name', phone ? 150 : window.innerWidth <= 1150 ? 250 : 280)
      + size('score', phone ? 75 : window.innerWidth <= 1150 ? 100 : 124)
      + (m.factors && window.innerWidth > 1150 ? 7 * size('f', 60) : 0);
    return Math.max(1, Math.min(allDays.length, Math.floor((width - fixed) / 330)));
  };
  const indBy = {};
  for (const g of b.industries) (indBy[g.sector] = indBy[g.sector] || []).push(g);
  const stBy = {};
  for (const s of b.stocks) (stBy[`${s.sector}|${s.industry}`] = stBy[`${s.sector}|${s.industry}`] || []).push(s);
  const saveOpen = () => store.set('bx.open', [...m.open]);

  function sortRows(rows) {
    const k = m.sk, sd = m.sd;
    const v = (r) => (k === 'name' ? null : k === 'score' ? r.score : String(k).startsWith('day:') ? dayKey(r, k) : k === 'pwm' ? r.pwm : r.fac ? r.fac[k] : null);
    return rows.slice().sort((x, y) => {
      if (k === 'name') return (x.sym || x.name).localeCompare(y.sym || y.name) * sd;
      const a = v(x), c = v(y);
      if (!isNum(a) && !isNum(c)) return (y.score ?? -1) - (x.score ?? -1);
      if (!isNum(a)) return 1;
      if (!isNum(c)) return -1;
      return (c - a) * -sd || (y.score ?? -1) - (x.score ?? -1);
    });
  }
  const dayKey = (r, key) => {
    const [, date, metric] = key.split(':'), c = r.cells[b.dates.indexOf(date)];
    if (!c) return null;
    if (metric === 'oi') return c.oi ? (c.oi.share ?? (c.oi.of ? c.oi.n / c.oi.of : null)) : null;
    if (metric === 'd20') return r.sym ? c.d20 : c.a20?.[1] ? c.a20[0] / c.a20[1] : null;
    return c[metric];
  };

  function paint() {
    const searchFocused = q.contains(document.activeElement);
    const focusSort = document.activeElement?.closest('[data-sort]')?.dataset.sort;
    const position = scroller.isConnected && scroller.firstChild ? [scroller.scrollLeft, scroller.scrollTop] : m.scroll;
    pageSize = fit();
    m.offset = Math.min(m.offset || 0, Math.max(0, allDays.length - pageSize));
    const order = allDays.slice(m.offset, m.offset + pageSize);
    card.classList.toggle('hide-factors', !m.factors);
    const qq = m.q.trim().toUpperCase();
    const hit = (s) => !qq || s.sym.includes(qq) || (s.company || '').toUpperCase().includes(qq) || s.industry.toUpperCase().includes(qq) || s.sector.toUpperCase().includes(qq);
    const nHit = b.stocks.filter(hit).length;
    tools.replaceChildren(...[
      seg([{ v: 'tree', t: 'Sectors', n: b.sectors.length }, { v: 'flat', t: 'All stocks', n: b.stocks.length }], m.view, (v) => { m.view = v; store.set('bx.view', v); scroller.scrollTop = 0; m.scroll = [0, 0]; paint(); }, 'View'),
      m.view === 'tree' ? h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
        const all = m.open.size >= b.sectors.length;
        m.open = all ? new Set() : new Set([...b.sectors.map((g) => 's:' + g.key), ...b.industries.map((g) => 'i:' + g.key)]);
        saveOpen(); paint();
      } }, m.open.size >= b.sectors.length ? 'Fold all' : 'Unfold all') : null,
      q,
      h('div', { class: 'grow' }),
      h('button', { type: 'button', class: 'btn ghost sm sbx-factor-toggle', 'aria-pressed': String(m.factors), onclick: () => { m.factors = !m.factors; store.set('bx.factors', m.factors); paint(); } }, m.factors ? 'Hide factors' : 'Show factors'),
      h('div', { class: 'sbx-pager', 'aria-label': 'Daily sessions' },
        h('button', { type: 'button', class: 'btn ghost sm', disabled: m.offset === 0, onclick: () => { m.offset = Math.max(0, m.offset - pageSize); paint(); } }, '← Newer'),
        h('span', { text: `${m.offset + 1}–${m.offset + order.length} of ${allDays.length}`, 'aria-live': 'polite' }),
        h('button', { type: 'button', class: 'btn ghost sm', disabled: m.offset + pageSize >= allDays.length, onclick: () => { m.offset = Math.min(allDays.length - pageSize, m.offset + pageSize); paint(); } }, 'Older →')),
    ].filter(Boolean));

    // ---- headings
    const sortTh = (k, label, cls, title, dot) => {
      const on = m.sk === k;
      return h('th', { class: cls, scope: 'col', 'aria-sort': on ? (m.sd < 0 ? 'descending' : 'ascending') : 'none', 'data-sort': k },
        h('button', { type: 'button', class: 'sbx-sb' + (on ? ' on' : ''), title: `${title}. Click to sort${on ? ', again to flip' : ''}.`,
          onclick: () => { if (m.sk === k) m.sd = -m.sd; else { m.sk = k; m.sd = k === 'name' ? 1 : -1; } store.set('bx.sk', m.sk); store.set('bx.sd', m.sd); paint(); } },
        dot ? h('i', { class: 'sbx-dot', style: { background: dot } }) : null, label, h('em', { 'aria-hidden': 'true', text: on ? (m.sd < 0 ? '▼' : '▲') : '' })));
    };
    const live = (d) => d === b.live;
    const bands = h('tr', { class: 'sbx-bands' },
      h('th', { colspan: 2, class: 'sbx-summary-band' }, 'Series overview'),
      h('th', { colspan: 7, class: 'sbx-factor-band' }, 'Factors behind the score'),
      h('th', { colspan: order.length * 5, class: 'sbx-history-band' }, 'Daily history', h('span', { text: 'Newest first · click any metric to sort' })));
    const top = h('tr', { class: 'sbx-h1' },
      sortTh('name', m.view === 'tree' ? h('span', {}, h('span', { class: 'sbx-nl-l', text: 'Sector · industry · stock' }), h('span', { class: 'sbx-nl-s', text: 'Name' })) : 'Stock', 'sbx-l c-name', 'Name'),
      sortTh('score', 'Score', 'sbx-l c-score', 'Score, 0 to 100'),
      ...COLS.map((k, i) => (k === 'pwm'
        ? sortTh('pwm', 'PW', 'sbx-l c-f c-pwm edge', 'Previous week momentum · existing Momentum score, 0 to 100')
        : sortTh(k, FXBY[k].t, `sbx-l c-f c-${k}${i === COLS.length - 1 ? ' edge' : ''}`, FXBY[k].s))),
      ...order.map((j, i) => {
        const d = b.dates[j];
        return h('th', { class: `sbx-dh band${i % 2}`, scope: 'colgroup', colspan: 5 },
          h('div', { class: 'sbx-db' },
            h('span', { class: 'sbx-dw', text: dWk(d) }), h('b', { text: dDm(d) }),
            live(d) ? h('span', { class: 'sbx-tag live', text: 'Live' }) : b.roll.includes(d) ? h('span', { class: 'sbx-tag', title: 'Rollover session: additions scaled to NSE’s final new OI', text: 'Roll' }) : null));
      }));
    const sub = h('tr', { class: 'sbx-h2' },
      h('th', { class: 'sbx-l c-name' }), h('th', { class: 'sbx-l c-score' }),
      ...COLS.map((k, i) => h('th', { class: `sbx-l c-f c-${k}${i === COLS.length - 1 ? ' edge' : ''}` },
        k === 'pwm' ? null : h('i', { class: 'sbx-sw', style: { background: FXBY[k].c }, 'aria-hidden': 'true' }))),
      ...order.flatMap((j, i) => [['oi', 'Fresh OI', 'Candles adding OI above the average (groups: share of all their candles)'], ['dq', 'Dlv qty', 'Delivered quantity vs the baseline'], ['dp', 'Dlv %', 'Delivery % vs the baseline'], ['noi', 'Net OI', 'The session’s change in futures OI'], ['d20', 'vs 20D', 'Price vs its 20-day average (groups: members above it)']]
        .map(([k, t, title], x) => sortTh(`day:${b.dates[j]}:${k}`, t, `sbx-sh band${i % 2}${x === 0 ? ' first' : ''}`, `${dDm(b.dates[j])}: ${title}`))));

    // ---- rows
    const body = h('tbody', {});
    const row = (r, lvl, opts = {}) => {
      const group = lvl !== 'stock';
      const R = readings(r, b, group);
      let name;
      if (lvl === 'stock') {
        const sym = h('button', { type: 'button', class: 'sbx-sym', text: r.sym, onclick: (e) => { e.stopPropagation(); openStock(r.sym); } });
        hover(sym, () => [r.sym, [], `${r.company || ''}${r.company ? '. ' : ''}${m.view === 'flat' ? `${r.sector} · ${r.industry}. ` : ''}Click to open the stock card.`]);
        const eod = r.scan ? null : h('span', { class: 'sbx-eod', title: 'No 15-minute scans: fresh OI takes the middle reading of all stocks', text: 'EOD' });
        name = m.view === 'flat'
          ? h('div', { class: 'sbx-nm two' }, h('span', { class: 'sbx-l1' }, sym, eod),
            h('span', { class: 'sbx-l2' }, h('span', { class: 'sbx-cap', title: r.sector, text: code(r.sector) }), h('span', { class: 'sbx-ind', title: r.industry, text: r.industry })))
          : h('div', { class: 'sbx-nm' }, sym, eod);
      } else {
        const open = opts.open;
        name = h('div', { class: 'sbx-nm' }, lvl === 'market' ? null : h('span', { class: 'sbx-chev' + (open ? ' open' : '') }, icon(ICON.chevR, 12)),
          lvl === 'sector' ? h('span', { class: 'sbx-cap', text: code(r.name) }) : null,
          h('span', { class: 'sbx-gn', text: r.name, title: r.name }), h('span', { class: 'sbx-n', text: String(r.n) }),
          r.thin ? h('span', { class: 'sbx-thin', title: 'Fewer than 3 members: read with care', text: 'thin' }) : null);
      }
      const tr = h('tr', { class: `sbx-r lv-${lvl}${opts.open ? ' open' : ''}${opts.cls ? ' ' + opts.cls : ''}`, tabindex: group && opts.toggle ? '0' : null,
        onclick: group && opts.toggle ? opts.toggle : null,
        onkeydown: group && opts.toggle ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); opts.toggle(); } } : null },
      h('td', { class: 'sbx-l c-name' }, name),
      h('td', { class: 'sbx-l c-score' }, scoreCell(r, b, group)),
      ...COLS.map((k, i) => h('td', { class: `sbx-l c-f c-${k}${i === COLS.length - 1 ? ' edge' : ''}` }, R[k])),
      ...order.flatMap((j, i) => dayCells(r, b, j, group).map((td) => { td.classList.add('band' + (i % 2)); return td; })));
      body.append(tr);
      if (!group && m.priceSym === r.sym) body.append(h('tr', {}, h('td', { colspan: 9 + order.length * 5, class: 'sbx-price-detail' }, scanPriceHistory(r.sym))));
    };

    if (!qq && m.view === 'tree') row(b.market, 'market', { cls: 'sbx-mkt' });
    if (m.view === 'flat') {
      for (const s of sortRows(b.stocks.filter(hit))) row(s, 'stock');
    } else {
      for (const g of sortRows(b.sectors)) {
        const kids = (indBy[g.key] || []).filter((x) => (stBy[x.key] || []).some(hit));
        if (qq && !kids.length) continue;
        const sk = 's:' + g.key, open = qq ? true : m.open.has(sk);
        row(g, 'sector', { open, toggle: () => { if (m.open.has(sk)) m.open.delete(sk); else m.open.add(sk); saveOpen(); paint(); } });
        if (!open) continue;
        for (const x of sortRows(kids)) {
          const ik = 'i:' + x.key, io = qq ? true : m.open.has(ik);
          row(x, 'industry', { open: io, toggle: () => { if (m.open.has(ik)) m.open.delete(ik); else m.open.add(ik); saveOpen(); paint(); } });
          if (!io) continue;
          for (const s of sortRows((stBy[x.key] || []).filter(hit))) row(s, 'stock');
        }
      }
    }
    const cols = h('colgroup', {}, h('col', { class: 'k-name' }), h('col', { class: 'k-score' }), ...COLS.map(() => h('col', { class: 'k-f' })),
      ...order.flatMap(() => [h('col', { class: 'k-d first' }), h('col', { class: 'k-d' }), h('col', { class: 'k-d' }), h('col', { class: 'k-d' }), h('col', { class: 'k-d' })]));
    const table = h('table', { class: 'sbx-t' + (m.view === 'flat' ? ' flat' : ''), 'aria-label': 'Series scores and daily readings', style: { '--sbx-n': String(order.length) } }, cols, h('thead', {}, bands, top, sub), body);
    scroller.replaceChildren(body.children.length ? table : h('div', { class: 'sbx-empty', text: 'Nothing matches.' }));
    if (scroller.isConnected && position) { scroller.scrollLeft = position[0]; scroller.scrollTop = position[1]; }
    scrollStyle();
    footer.replaceChildren(h('span', {}, h('b', { text: `${nHit} stocks` }), ` · ${b.sectors.length} sectors · ${m.view === 'tree' ? 'Sort within each group' : 'Sort across all stocks'}`),
      h('span', { text: 'Score / 100 · Delivery vs 20-session baseline · – means unavailable' }));
    if (searchFocused) q.querySelector('input').focus({ preventScroll: true });
    else if (focusSort) scroller.querySelector(`th[data-sort="${focusSort}"] button`)?.focus({ preventScroll: true });
  }
  paint();
  later.push(() => {
    // Both the initial render and live refresh take this path.
    if (window.innerWidth > 760) scroller.style.maxHeight = `${Math.max(280, window.innerHeight - scroller.getBoundingClientRect().top - window.scrollY - 64)}px`;
    if (fit() !== pageSize) paint();
    if (m.scroll) { scroller.scrollLeft = m.scroll[0]; scroller.scrollTop = m.scroll[1]; }
    scrollStyle();
  });
}

function howPanel(b) {
  const c = b.cfg, w = b.weights;
  const li = (k, t) => h('li', {}, h('i', { style: { background: FXBY[k].c } }), h('b', { text: FXBY[k].t }), h('span', { text: t }));
  return h('section', { class: 'card sbx-how' },
    h('ul', {},
      li('fresh', `${w.fresh} pts. Share of 15-minute candles adding futures OI (near + next) above the stock’s own clean average: ${Math.round(c.fresh_lo * 100)}% scores nothing, ${Math.round(c.fresh_hi * 100)}% scores full (60%), plus the share of sessions with ${c.persist_min}+ such candles (40%).`),
      li('noi', `${w.noi} pts. Futures OI now against NSE’s close on the expiry day, measured against the stock’s usual daily OI move; full at ${c.noi_full_z} times the usual spread for the sessions elapsed. A fall scores nothing.`),
      li('dq', `${w.dq} pts. Average delivered quantity in the series against the 20 sessions before it (expiry days left out): no change scores nothing, ${c.dq_full_x}× scores full.`),
      li('dp', `${w.dp} pts. Average delivery % against the same baseline, relative: full at +${Math.round(c.dp_full * 100)}%.`),
      li('trend', `${w.trend} pts. Price above its 20-day average (40%), above its 50-day (40%), 20-day above 50-day (20%).`),
      li('part', `${b.part_weight} pts, sectors and industries only (the five above then take 85). Members scoring ${c.part_min_score}+ (60%) and how evenly fresh OI is spread across them (40%). Groups are summed in rupees, so large stocks count more.`)),
    h('p', { class: 'sbx-how-n', text: 'A stock with no 15-minute scans (EOD) takes the middle fresh OI reading of all stocks. A sector or industry with few members is pulled a little toward the whole market.' }));
}
