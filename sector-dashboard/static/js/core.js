// State, data loading, the deterministic read-outs (market read, vital signs, key moments,
// build-up scores) and the small shared components. Python computes every per-scan statistic
// (sdash/analytics.py); this file only combines them, and never looks past the scan in view.
import { h, s, v, mixc, isNum, fmtSigned, fmt, pcs, pct, minutes, hhmm, word, tip, hover, icon, ICON, LOCC, clamp } from './util.js';

export const store = {
  get(k, d) { try { const x = localStorage.getItem('sp3.' + k); return x === null ? d : JSON.parse(x); } catch { return d; } },
  set(k, x) { try { localStorage.setItem('sp3.' + k, JSON.stringify(x)); } catch { /* private mode */ } },
};
export const TABS = ['pulse', 'oi', 'sectors', 'stocks', 'flows', 'data'];
export const TAB_LABEL = { pulse: 'Pulse', oi: 'OI build-up', sectors: 'Sectors', stocks: 'Stocks', flows: 'Flows', data: 'Data' };
export const hooks = { render: () => {} };

export const state = {
  meta: null, day: null, version: -1, dayKey: null, asof: 0, follow: true,
  tab: TABS.includes(store.get('tab')) ? store.get('tab') : 'pulse', scope: store.get('scope', null),
  sector: store.get('sector', null), industry: '', drillSort: { key: 'k', dir: -1 },
  rot: store.get('rot', { measure: 'net', ranked: true }), scSort: { key: 'breadth', dir: -1 }, oiPer10: false,
  stocks: { side: store.get('side', 'bull'), sector: '', q: '', sel: null, panel: true, showAll: false, sort: null },
  flows: { measure: store.get('flowMeasure', 'rvmed') },
  oi: { filter: 'all', measure: 'score', mode: 'build', table: 'build', showAll: false, patAll: {} },
  howOpen: false,
  up: { file: null, info: null, tf: store.get('tf', 15), time: '', timeSource: '', touched: false, busy: false },
};
export const D = () => state.day;
export const A = () => state.asof;
export const cfg = () => state.meta.config;
export const st = (g, t) => (g && g.series && g.series[t]) || {};
export const val = (m, key, t) => (m && m.m[key] ? m.m[key][t] : null);
export const inScope = (m) => state.scope === 'all' || m.klass === 'stock';
export const mkt = () => D().groups.market[state.scope] || D().groups.market.all;
export const nowTime = () => D().scans[A()].time;
export const scanN = () => D().scans[A()].candles;
export const idxs = () => [...Array(A() + 1).keys()];
export const series = (g, key) => idxs().map((t) => (st(g, t)[key] ?? null));
export const xsNow = () => D().xs.slice(0, A() + 1);

export async function api(path, body) {
  const r = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
  let j;
  try { j = await r.json(); } catch { throw new Error(`${r.status} ${r.statusText}`); }
  if (!r.ok && j && j.error) throw new Error(j.error);
  return j;
}
export async function loadMeta() {
  state.meta = await api('/api/meta');
  state.version = state.meta.version;
  if (!state.scope) state.scope = cfg().default_scope || 'all';
}
export function pickDefaultDay() {
  const days = state.meta.days;
  if (!days.length) return null;
  return days.filter((d) => d.dataset !== 'demo')[0] || days[0];
}
export async function loadDay(key) {
  const [dataset, date] = key.split('|');
  const day = await api(`/api/day?dataset=${encodeURIComponent(dataset)}&date=${encodeURIComponent(date)}`);
  prep(day);
  const prevKey = state.dayKey;
  state.day = day; state.dayKey = key;
  if (state.follow || prevKey !== key) state.asof = Math.max(0, day.T - 1);
  state.asof = Math.min(state.asof, Math.max(0, day.T - 1));
}
function prep(day) {
  day.T = day.scans.length;
  day.xs = day.scans.map((x) => minutes(x.time));
  const c = day.config;
  day.open = minutes(c.market_open); day.close = minutes(c.market_close);
  day.tf = day.T ? day.scans[day.T - 1].tf : c.default_timeframe_min;
  day.stockBy = Object.fromEntries(day.stocks.map((x) => [x.sym, x]));
  day.benchBy = Object.fromEntries(day.benchmarks.map((x) => [x.sym, x]));
  day.secLayout = Object.fromEntries((day.layout?.sectors || []).map((x) => [x.sector, x]));
  day.indices = (day.indices || []).map((ix) => ({ ...ix, b: day.benchBy[ix.sym] })).filter((ix) => ix.b);
  day.cols = [];
  for (let m = day.open + day.tf; m <= day.close + 1e-9; m += day.tf) day.cols.push(m);
  if (!day.cols.length || day.cols[day.cols.length - 1] < day.close) day.cols.push(day.close);
  day.colScan = new Array(day.cols.length).fill(undefined);
  day.scans.forEach((x, t) => { if (x.candles >= 1 && x.candles <= day.cols.length) day.colScan[x.candles - 1] = t; });
}

// ---------------------------------------------------------------- groups and names
export const code = (sector) => (cfg().sector_codes || {})[sector] || String(sector || '').replace(/[^A-Za-z]/g, '').slice(0, 4).toUpperCase();
export const thinN = () => cfg().thin_group_n;
export function sectorRows(a = A()) {
  const d = D(), rows = [];
  for (const sec of d.layout.sectors) {
    if (state.scope === 'fo' && sec.sector === 'Unmapped') continue;
    const g = d.groups.sector[sec.sector], x = st(g, a);
    if (!g || !x.n) continue;
    rows.push({ key: sec.sector, label: sec.sector, code: code(sec.sector), g, x, map_n: sec.map_n, thin: x.n < thinN(), unmapped: sec.sector === 'Unmapped', industries: sec.industries });
  }
  return rows;
}
export function industryRows(sector, a = A()) {
  const d = D(), sec = d.secLayout[sector];
  if (!sec) return [];
  return sec.industries.map((ind) => {
    const g = d.groups.industry[sector + '|' + ind.industry], x = st(g, a);
    return g && x.n ? { key: ind.industry, label: ind.industry, g, x, map_n: ind.map_n, thin: x.n < thinN() } : null;
  }).filter(Boolean);
}
export const groupOf = (m, level) => (level === 'sector' ? D().groups.sector[m.sector] : D().groups.industry[m.sector + '|' + m.industry]);
export function present(a = A()) { return D().stocks.filter((m) => m.pres[a] && inScope(m)); }

// ---------------------------------------------------------------- scores, labels, explanations
export const SCORE = { 2: ['▲▲', 'Strong up', 'up', 24], 1: ['▲', 'Up', 'up', 12], 0: ['◆', 'Mixed', '', 0], '-1': ['▼', 'Down', 'down', 12], '-2': ['▼▼', 'Strong down', 'down', 24] };
export function scoreMeta(score) {
  const sc = SCORE[String(score)] || SCORE['0'], hue = sc[2];
  return { g: sc[0], label: sc[1], gc: hue ? v(hue) : v('ink3'), bg: hue ? mixc(hue, sc[3]) : v('raised'), bd: hue ? mixc(hue, sc[3] + 14) : v('line2') };
}
export function whyText(x) {
  const c = cfg(), share = Math.round(c.score_breadth_share * 100);
  if (!x || !x.n) return '';
  let a;
  if (x.score_d > 0) a = `Direction up: ${x.up} of ${x.n} names are up (${pct(x.up, x.n)}%, the rule needs ${share}%) and the median, ${fmtSigned(x.med, 2, '%')}, is above zero.`;
  else if (x.score_d < 0) a = `Direction down: ${x.down} of ${x.n} names are down (${pct(x.down, x.n)}%, the rule needs ${share}%) and the median, ${fmtSigned(x.med, 2, '%')}, is below zero.`;
  else a = `Mixed: ${x.up} up and ${x.down} down of ${x.n}, median ${fmtSigned(x.med, 2, '%')}. A direction needs ${share}% of names on one side with the median agreeing.`;
  let b;
  if (x.oi_hi) b = `OI building: median net OI ${fmtSigned(x.oi_med, 2, '%')} (the rule needs +${c.score_oi_high_pct}%).`;
  else if (x.oi_rising) b = `OI building: median net OI rose ${fmtSigned(x.oi_med_d, 2)} pts since the previous scan (the rule needs +${c.score_oi_rise_pp}).`;
  else b = `OI not building: median net OI ${fmtSigned(x.oi_med, 2, '%')}${isNum(x.oi_med_d) ? `, ${fmtSigned(x.oi_med_d, 2)} pts since the previous scan` : ''}.`;
  return `${a} ${b}${x.n < thinN() ? ` Thin group: fewer than ${thinN()} names.` : ''}`;
}
export function pill(x, title, opts = {}) {
  if (!x || x.score == null) return h('span', { class: 'pill na', text: 'n/a' });
  const m = scoreMeta(x.score), thin = (x.n || 0) < thinN();
  const el = h('span', { class: 'pill' + (thin ? ' thin' : '') + (opts.sm ? ' sm' : ''), style: { background: m.bg, borderColor: m.bd } },
    h('span', { class: 'g', style: { color: m.gc }, text: m.g }), opts.short ? m.label.replace(/^Strong /, '') : m.label);
  hover(el, () => [`${title}: ${m.label}`, [], whyText(x)]);
  return el;
}
export const TYPE_COLOR = { 'Long build-up': v('up'), 'Short build-up': v('down'), 'Short covering': mixc('up', 40, v('ink3')), 'Long unwinding': mixc('down', 40, v('ink3')) };
export function buildType(p, oi) {
  if (!isNum(p) || !isNum(oi) || p === 0 || oi === 0) return null;
  if (oi > 0) return p > 0 ? 'Long build-up' : 'Short build-up';
  return p > 0 ? 'Short covering' : 'Long unwinding';
}
export function signal(m, a = A()) {
  const side = m.d.bull[a] ? 'bull' : m.d.bear[a] ? 'bear' : null;
  if (!side) return null;
  const n = m.d[side + '_streak'][a];
  return { side, sg: side === 'bull' ? 1 : -1, strong: m.d[side][a] === 2, held: n,
    text: `${side === 'bull' ? 'Bullish' : 'Bearish'} · ${m.d[side][a] === 2 ? 'Strong' : 'Base'} · ${n} scan${n === 1 ? '' : 's'}`,
    long: `${side === 'bull' ? 'Bullish' : 'Bearish'} · ${m.d[side][a] === 2 ? 'Strong' : 'Base'} · ${n === a + 1 && a > 0 ? `held all ${n} scans` : `held ${n} scan${n === 1 ? '' : 's'}`}` };
}

// ---------------------------------------------------------------- market momentum and events
/** Signed run of candles (ending at a) with more names rising (+) or falling (-) in the interval. */
export function intervalStreak(g, a = A()) {
  let run = 0, sign = 0;
  for (let t = a; t >= 1; t--) {
    const x = st(g, t);
    if (!x.i_n) break;
    const sg = x.i_up > x.i_down ? 1 : x.i_down > x.i_up ? -1 : 0;
    if (!sg || (sign && sg !== sign)) break;
    sign = sg; run++;
  }
  return run * sign;
}
/** OI added % / OI reduced % of one stock, one reading per candle (100 = that candle type's average).
 * cells[c] is candle c+1's reading, or null when no scan read it (unknown, never zero).
 * gaps[c] = { n, from, to } when candle c+1 was not read but Screener 2's bar count says n unusual candles
 * happened somewhere in that unread run. total / den = unusual candles out of the candles counted:
 * Screener 2's own count of today's candles (src 1), or the candles the scans read (src 0, older exports). */
export function eventCells(m, kind, a = A()) {
  const d = D(), K = Math.max(0, d.scans[a].candles), key = kind === 'add' ? 'oi_added_pct' : 'oi_reduced_pct';
  const cells = new Array(K).fill(null), gaps = new Array(K).fill(null), xs = (m.m && m.m[key]) || [];
  const gp = m.d[kind + '_gap'] || [];
  for (let t = 0; t <= a; t++) {
    const N = d.scans[t].candles;
    if (!m.pres[t] || N < 1 || N > K) continue;
    if (!m.d.ev_both[t] && xs[t] != null) cells[N - 1] = xs[t];
    const g = gp[t];
    if (isNum(g) && g > 0) {
      const from = t > 0 && d.scans[t].comparable ? d.scans[t - 1].candles + 1 : 1;
      for (let c = from; c < N; c++) gaps[c - 1] = { n: g, from, to: N - 1 };
    }
  }
  const peak = m.d[kind + '_pk'][a], pc = (m.d[kind + '_pk_c'] || [])[a];
  return { K, cells, gaps, kind, thr: evThr(), total: m.d[kind + '_k'][a], obs: m.d.ev_obs[a] || 0,
    den: (m.d.ev_den || m.d.ev_obs)[a] || 0, src: (m.d.ev_src || [])[a] || 0, peak,
    peakAt: isNum(pc) ? pc - 1 : isNum(peak) ? cells.lastIndexOf(peak) : -1, now: m.pres[a] && !m.d.ev_both[a] ? xs[a] ?? null : null };
}
/** True when the scan in view carries the OV % columns (Screener 2 before 2.05). 2.05 replaced them with the bar counts. */
export function hasOV(a = A()) {
  const d = D();
  return !!d && d.stocks.some((m) => m.pres[a] && m.m && ((m.m.ov_fut_pct && m.m.ov_fut_pct[a] != null) || (m.m.ov_cash_pct && m.m.ov_cash_pct[a] != null)));
}
export const evThr = () => cfg().oi_event_above ?? 100;
/** 'HH:MM-HH:MM' of candle number c (1-based) on the current day. */
export function candleLabel(c) { const d = D(); return `${hhmm(d.open + (c - 1) * d.tf)}–${hhmm(d.open + c * d.tf)}`; }
/** OI added % or OI reduced % as a short text: '240', '0', or 'n/a' when the cell was blank. */
export const oiReading = (x) => (isNum(x) ? String(Math.round(x)) : 'n/a');
/** Seismograph strip: one column per candle. Height = size against its average (capped at 3x),
 * coloured when above the average line (an unusual event), grey when below, a dashed slot when no scan read it. */
export function seismo(ev, o = {}) {
  const W = o.w || 120, H = o.h || 16, K = Math.max(1, o.slots || ev.K), gap = K > 40 ? 0.5 : K > 30 ? 1 : 1.5;
  const bw = Math.max(0.6, (W - gap * (K - 1)) / K), cap = o.cap || 3 * ev.thr, hue = ev.kind === 'add' ? 'oiadd' : 'oired';
  const y = (x) => H - 1 - ((H - 2) * Math.min(x, cap)) / cap;
  const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: 'seis' + (o.slots ? ' wide' : ''), role: 'img',
    'aria-label': `${ev.kind === 'add' ? 'Unusual OI additions' : 'Unusual OI reductions'}: ${ev.total ?? 0} of ${ev.den} candles${ev.src ? '' : ' read'}${isNum(ev.peak) ? `, largest ${Math.round(ev.peak)}% of average` : ''}` });
  s('line', { x1: 0, x2: W, y1: H - 0.5, y2: H - 0.5, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  ev.cells.forEach((x, i) => {
    const x0 = i * (bw + gap);
    if (x == null) {
      const g = ev.gaps && ev.gaps[i];
      s('rect', { x: x0 + 0.25, y: 1.25, width: Math.max(0.3, bw - 0.5), height: H - 2.5, rx: 0.8, style: `fill:${g ? mixc(hue, 22) : 'none'};stroke:${g ? v(hue) : v('line2')};stroke-width:0.7;stroke-dasharray:1.5 1.5` }, svg);
      return;
    }
    if (x <= 0) return;
    const top = y(x), on = x > ev.thr;
    s('rect', { x: x0, y: top, width: bw, height: H - 0.5 - top, rx: Math.min(1, bw / 2), style: `fill:${on ? v(hue) : mixc('ink3', 45)}` }, svg);
    if (x > cap) s('rect', { x: x0, y: 0, width: bw, height: 1.5, style: `fill:${v('ink')}` }, svg);
  });
  s('line', { x1: 0, x2: W, y1: y(ev.thr), y2: y(ev.thr), style: `stroke:${v('ink3')};stroke-width:0.8;stroke-dasharray:2 2;opacity:.8` }, svg);
  if (o.tip !== false) hover(svg, (e) => {
    const r = svg.getBoundingClientRect(), i = clamp(Math.floor(((e.clientX - r.left) / r.width) * K), 0, K - 1), x = ev.cells[i];
    if (i >= ev.K) return [`Candle ${candleLabel(i + 1)}`, [{ label: 'not closed yet at this scan', value: '' }]];
    const g = ev.gaps && ev.gaps[i], word = ev.kind === 'add' ? 'addition' : 'cut';
    return [`Candle ${candleLabel(i + 1)}`, [{ color: x == null ? null : x > ev.thr ? v(hue) : v('ink3'), label: ev.kind === 'add' ? 'OI added %' : 'OI reduced %',
      value: x == null ? 'not uploaded' : x === 0 ? (ev.kind === 'add' ? '0 · did not add OI' : '0 · did not cut OI') : `${Math.round(x)} · ${(x / 100).toFixed(2)}× average` }],
      x != null && x > ev.thr ? 'Unusual: above its average (100).'
        : x == null && g ? `No scan read this candle. Screener 2's count says ${g.n} unusual ${word}${g.n === 1 ? '' : 's'} happened somewhere in ${g.from === g.to ? candleLabel(g.from) : `${hhmm(D().open + (g.from - 1) * D().tf)}–${hhmm(D().open + g.to * D().tf)}`}.`
        : x == null ? 'No scan read this candle, so its OI reading is unknown.' : null];
  });
  return svg;
}
/** One-line summary of a stock's unusual OI for tooltips and exports. */
export function evText(ev) {
  if (!ev.den) return 'no OI readings yet';
  const word2 = ev.kind === 'add' ? 'addition' : 'cut';
  const head = ev.src
    ? `${ev.total ?? 0} of today's ${ev.den} candle${ev.den === 1 ? '' : 's'} had an unusual ${word2} (Screener 2's count)`
    : `${ev.total ?? 0} of ${ev.den} candle${ev.den === 1 ? '' : 's'} read had an unusual ${word2}`;
  return head + (isNum(ev.peak) && ev.peak > ev.thr ? ` · largest ${(ev.peak / 100).toFixed(1)}× average (${candleLabel(ev.peakAt + 1)})` : '');
}

// ---------------------------------------------------------------- OI build-up score
/** Percentile (0-100) of each name on three criteria, then their weighted mean. mode 'build' or 'unwind'. */
export function buildupScores(a = A(), mode = 'build') {
  const names = present(a), w = cfg().buildup_weights || {};
  const sgn = mode === 'build' ? 1 : -1;
  const crit = [
    { key: 'oi', w: w.oi_pct ?? 1, get: (m) => { const q = val(m, 'oi_pct', a); return isNum(q) ? sgn * q : null; } },
    { key: 'cons', w: w.consistency ?? 1, get: (m) => { const k = m.d[mode === 'build' ? 'add_k' : 'red_k'][a], o = (m.d.ev_den || m.d.ev_obs)[a]; return isNum(k) && o ? k / o : null; } },
    { key: 'last', w: w.last_candle ?? 1, get: (m) => { const q = m.d.doi[a]; return isNum(q) ? sgn * q : null; } },
  ];
  const ranks = crit.map((c) => {
    const vals = names.map((m) => c.get(m)).filter(isNum).sort((p, q) => p - q);
    return (q) => {
      if (!isNum(q) || vals.length < 2) return isNum(q) ? 50 : null;
      let lo = 0, hi = vals.length;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (vals[mid] < q) lo = mid + 1; else hi = mid; }
      let eq = lo; while (eq < vals.length && vals[eq] === q) eq++;
      return (100 * (lo + 0.5 * (eq - lo - 1))) / (vals.length - 1);
    };
  });
  const out = new Map();
  for (const m of names) {
    let sw = 0, sum = 0;
    const parts = crit.map((c, i) => { const p = ranks[i](c.get(m)); if (isNum(p) && c.w > 0) { sw += c.w; sum += c.w * p; } return p; });
    out.set(m.sym, { score: sw ? Math.round(sum / sw) : null, pOi: parts[0], pCons: parts[1], pLast: parts[2] });
  }
  const ranked = [...out.entries()].filter(([, q]) => isNum(q.score)).sort((p, q) => q[1].score - p[1].score
    || (sgn * (val(D().stockBy[q[0]], 'oi_pct', a) ?? -1e9)) - (sgn * (val(D().stockBy[p[0]], 'oi_pct', a) ?? -1e9)) || p[0].localeCompare(q[0]));
  ranked.forEach(([sym], i) => { out.get(sym).rank = i + 1; });
  out.total = ranked.length;
  return out;
}

// ---------------------------------------------------------------- the market read (headline + paragraph), all rule-based
function partOfDay(t) { const m = minutes(t); return m >= minutes('12:30') ? 'Afternoon' : m >= minutes('11:15') ? 'Midday' : 'Morning'; }
export function marketRead(a = A()) {
  const d = D(), M = mkt(), x = st(M, a), c = cfg();
  const P = idxs().map((t) => (st(M, t).n ? (100 * st(M, t).up) / st(M, t).n : null));
  const p = P[a], up = x.up, n = x.n;
  const vals = P.map((q, t) => [q, t]).filter((q) => isNum(q[0]));
  const hi = vals.reduce((b, q) => (q[0] > b[0] ? q : b), vals[0]), lo = vals.reduce((b, q) => (q[0] < b[0] ? q : b), vals[0]);
  const run = intervalStreak(M, a), rv = x.rvol_med;
  const pdhs = idxs().map((t) => st(M, t).pdh_k ?? null), pdhMax = Math.max(...pdhs.filter(isNum));
  const pdhTop = a > 0 && x.pdh_k === pdhMax && x.pdh_k > (pdhs[0] ?? 0);
  const R = Math.round;
  let headline, kind = 'steady';
  if (!n) return { headline: 'No stocks in this scan.', para: [] };
  if (a === 0) headline = `First read: ${R(p)}% of names are up after ${d.scans[0].candles} candle${d.scans[0].candles === 1 ? '' : 's'}.`;
  else if (lo[0] < 50 && p >= 50 && lo[1] > hi[1] && p - lo[0] >= 8) { kind = 'reversal'; headline = `${partOfDay(d.scans[lo[1]].time)} reversal: breadth is back above half${run > 0 ? ' and still rising' : run < 0 ? ', but the last candle slipped' : ''}.`; }
  else if (hi[0] >= 50 && p < 50 && hi[1] < lo[1] + 1 && hi[0] - p >= 8) { kind = 'fade'; headline = `${partOfDay(d.scans[hi[1]].time)} fade: breadth has slipped below half${run < 0 ? ' and is still falling' : run > 0 ? ', but the last candle bounced' : ''}.`; }
  else if (p >= 65) headline = `Broad advance: ${R(p)}% of names are up${run > 1 ? ' and still rising' : run < -1 ? ', but the last candles are falling' : ''}.`;
  else if (p <= 35) headline = `Broad decline: only ${R(p)}% of names are up${run < -1 ? ' and still falling' : run > 1 ? ', but the last candles are rising' : ''}.`;
  else if (p >= 55) headline = `Breadth leans up: ${R(p)}% of names are higher on the day.`;
  else if (p <= 45) headline = `Breadth leans down: only ${R(p)}% of names are higher on the day.`;
  else headline = `Balanced: breadth is near half, at ${R(p)}% of names up.`;
  const B = (t) => h('b', { text: t });
  const para = [];
  if (kind === 'reversal') para.push('From a session low of ', B(`${R(lo[0])}% of names up at ${d.scans[lo[1]].time}`), ', breadth has climbed to ', B(`${R(p)}%`), '. ');
  else if (kind === 'fade') para.push('From a session high of ', B(`${R(hi[0])}% of names up at ${d.scans[hi[1]].time}`), ', breadth has fallen to ', B(`${R(p)}%`), '. ');
  else if (a > 0) para.push(B(`${up} of ${n} names`), ` are up on the day (${R(p)}%), within a session range of ${R(lo[0])}% to ${R(hi[0])}%. `);
  else para.push(B(`${up} of ${n} names`), ' are up on the day so far. ');
  const bits = [];
  if (Math.abs(run) >= 2) bits.push(`${word(Math.abs(run), true)} candles in a row have had more names ${run > 0 ? 'rising than falling' : 'falling than rising'}`);
  else if (a > 0 && x.i_n) bits.push(`In the last candle ${x.i_up} names rose and ${x.i_down} fell`);
  if (isNum(x.pdh_k) && x.pdh_k >= (x.pdl_k || 0)) bits.push(`${bits.length ? '' : ''}${x.pdh_k} names now sit above yesterday’s high${pdhTop ? ', the most of the day' : ''}`);
  else if (isNum(x.pdl_k)) bits.push(`${x.pdl_k} names sit at or below yesterday’s low`);
  if (bits.length) { let sent = bits.join(', and '); sent = sent[0].toUpperCase() + sent.slice(1); para.push(sent + '. '); }
  const vc = c.vitals || {}, broad = Math.abs(p - 50) >= 8;
  if (isNum(rv)) {
    if (rv < (vc.participation_light_below ?? 90)) para.push(broad ? 'The move is broad but not heavy: volume is running below normal.' : 'Volume is running below normal.');
    else if (rv > (vc.participation_heavy_above ?? 110)) para.push(`Volume is heavy: the median name is trading at ${R(rv)}% of its usual pace${broad ? ', so the move has weight behind it' : ''}.`);
    else para.push('Volume is running close to normal.');
  }
  return { headline, para };
}

// ---------------------------------------------------------------- vital signs
export function vitals(a = A()) {
  const M = mkt(), x = st(M, a), vc = cfg().vitals || {}, thr = cfg().rvol_active;
  const share = x.n ? x.up / x.n : null, ishare = x.i_n ? x.i_up / x.i_n : null, run = intervalStreak(M, a);
  const rows = [];
  rows.push({ key: 'dir', label: 'Direction',
    status: share == null ? '–' : share >= vc.direction_up_share ? 'Up' : share <= vc.direction_down_share ? 'Down' : 'Balanced',
    hue: share == null ? 'ink3' : share >= vc.direction_up_share ? 'up' : share <= vc.direction_down_share ? 'down' : 'ink3',
    big: [x.up, x.down], desc: `${pcs(x.up, x.n)} of ${x.n} names up on the day · A/D ${x.ad != null ? x.ad.toFixed(2) : x.up ? 'all up' : '–'}`,
    rule: `Up when at least ${Math.round(vc.direction_up_share * 100)}% of names are up on the day; Down when at most ${Math.round(vc.direction_down_share * 100)}% are; otherwise Balanced.` });
  rows.push({ key: 'mom', label: 'Momentum',
    status: ishare == null ? '–' : ishare >= vc.momentum_up_share ? 'Rising' : ishare <= vc.momentum_down_share ? 'Falling' : 'Flat',
    hue: ishare == null ? 'ink3' : ishare >= vc.momentum_up_share ? 'up' : ishare <= vc.momentum_down_share ? 'down' : 'ink3',
    big: x.i_n ? [x.i_up, x.i_down] : null,
    desc: x.i_n ? `${pcs(x.i_up, x.i_n)} rose in the last candle${Math.abs(run) >= 2 ? ` · ${Math.abs(run)} candles in a row with more names ${run > 0 ? 'rising' : 'falling'}` : ''}` : 'Starts with the second scan: compares names present in both scans.',
    rule: `Rising when at least ${Math.round(vc.momentum_up_share * 100)}% of matched names rose since the previous scan; Falling when at most ${Math.round(vc.momentum_down_share * 100)}% did; otherwise Flat.` });
  const hs = x.pdh_n ? x.pdh_k / x.pdh_n : null, ls = x.pdl_n ? x.pdl_k / x.pdl_n : null, ls0 = vc.location_strong_share;
  const strong = hs != null && hs >= ls0 && hs > (ls ?? 0), weak = ls != null && ls >= ls0 && ls > (hs ?? 0);
  rows.push({ key: 'loc', label: 'Location', status: hs == null ? '–' : strong ? 'Strong' : weak ? 'Weak' : 'Inside', hue: strong ? 'up' : weak ? 'down' : 'ink3',
    bigText: weak ? [String(x.pdl_k), '≤ PD low'] : [String(x.pdh_k ?? '–'), '> PD high'],
    desc: `${pcs(x.pdh_k, x.pdh_n)} above yesterday’s high · ${x.vwap_k} above PD VWAP · ${x.pdl_k} at or below PD low`,
    rule: `Strong when at least ${Math.round(ls0 * 100)}% of names close above yesterday’s high (and more than sit at or below its low); Weak in the mirror case; otherwise Inside.` });
  const rv = x.rvol_med, light = vc.participation_light_below, heavy = vc.participation_heavy_above;
  rows.push({ key: 'par', label: 'Participation', status: !isNum(rv) ? '–' : rv < light ? 'Light' : rv > heavy ? 'Heavy' : 'Normal', hue: 'rvol',
    bigText: [fmt(rv, 0), 'median RVOL'], desc: `${x.rvol_k} names (${pcs(x.rvol_k, x.rvol_n)}) above normal volume · ${thr} = usual for this time of day`,
    rule: `Light when the median RVOL is below ${light}; Heavy above ${heavy}; otherwise Normal. RVOL ${thr} is a name’s usual volume by this time of day.` });
  const om = x.oi_med, b0 = vc.positioning_building_pct, u0 = vc.positioning_unwinding_pct;
  rows.push({ key: 'pos', label: 'Positioning', status: !isNum(om) ? '–' : om >= b0 ? 'Building' : om <= u0 ? 'Unwinding' : 'Flat', hue: !isNum(om) ? 'ink3' : om >= b0 ? 'oiadd' : om <= u0 ? 'oired' : 'ink3',
    bigText: [fmtSigned(om, 2, '%'), 'median OI'], desc: `${x.oi_up} of ${x.oi_n} names with net OI up · +${x.add_new ?? 0} / ${'−'}${x.red_new ?? 0} unusual OI events in the latest candle`,
    rule: `Building when the median net OI change (near + next futures) is at least ${fmtSigned(b0, 1, '%')}; Unwinding at or below ${fmtSigned(u0, 1, '%')}; otherwise Flat.` });
  return rows;
}

// ---------------------------------------------------------------- key moments of the session
export function keyMoments(a = A()) {
  const d = D(), M = mkt(), out = [];
  const P = idxs().map((t) => (st(M, t).n ? (100 * st(M, t).up) / st(M, t).n : null));
  const vals = P.map((q, t) => [q, t]).filter((q) => isNum(q[0]));
  if (vals.length < 2) return out;
  const hi = vals.reduce((b, q) => (q[0] > b[0] ? q : b)), lo = vals.reduce((b, q) => (q[0] < b[0] ? q : b));
  const early = minutes(d.scans[hi[1]].time) <= d.open + 60;
  out.push({ t: hi[1], text: `${early ? 'Opening high' : 'Session high'}: ${Math.round(hi[0])}% of names up` });
  const cross = [];
  for (let t = 1; t <= a; t++) {
    if (!isNum(P[t]) || !isNum(P[t - 1])) continue;
    if (P[t - 1] >= 50 && P[t] < 50) cross.push({ t, text: 'Breadth slips below half' });
    if (P[t - 1] < 50 && P[t] >= 50) cross.push({ t, text: 'Back above half' });
  }
  out.push(...cross.slice(-3));
  if (lo[1] !== hi[1]) out.push({ t: lo[1], text: `Session low: ${Math.round(lo[0])}% up, A/D ${st(M, lo[1]).ad != null ? st(M, lo[1]).ad.toFixed(2) : '–'}` });
  const pdh = idxs().map((t) => st(M, t).pdh_k ?? -1), mx = Math.max(...pdh), tm = pdh.indexOf(mx);
  if (tm > 0 && mx > pdh[0]) out.push({ t: tm, text: `${mx} names above PD high, the most of the day` });
  out.sort((p, q) => p.t - q.t);
  return out.map((m) => ({ ...m, time: d.scans[m.t].time }));
}

// ---------------------------------------------------------------- shared components
export function section(title, sub, right, ...body) {
  return h('section', { class: 'card' },
    h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: title }), sub ? h('p', {}, sub) : null), right ? h('div', { class: 'card-hr' }, right) : null),
    ...body);
}
export function pageHead(title, sub, right) {
  return h('div', { class: 'page-h' }, h('div', {}, h('h1', { text: title }), sub ? h('p', { text: sub }) : null), right ? h('div', { class: 'page-hr' }, right) : null);
}
export function seg(opts, value, onpick, aria = 'Choice', cls = '') {
  const el = h('div', { class: 'seg ' + cls, role: 'group', 'aria-label': aria });
  for (const o of opts) {
    const on = String(o.v) === String(value);
    el.append(h('button', { type: 'button', 'aria-pressed': String(on), class: on ? 'on' : '', title: o.title || null, onclick: () => onpick(o.v) },
      o.dot ? h('i', { class: 'dot', style: { background: o.dot } }) : null, o.t, o.n != null ? h('span', { class: 'n', text: String(o.n) }) : null));
  }
  return el;
}
export const eyebrow = (t, extra = {}) => h('div', { class: 'eyebrow', text: t, ...extra });
export const codeChip = (c, cls = '') => h('span', { class: 'code ' + cls, text: c });
export const arrow = (q, cls = '') => (q > 0 ? h('span', { class: 'ar up ' + cls, 'aria-hidden': 'true', text: '▲' }) : q < 0 ? h('span', { class: 'ar down ' + cls, 'aria-hidden': 'true', text: '▼' }) : null);
export function udPair(u, dn, cls = '') { return h('span', { class: 'ud ' + cls }, String(u ?? '–'), h('span', { class: 'ar up', text: '▲' }), h('span', { class: 'sp' }), String(dn ?? '–'), h('span', { class: 'ar down', text: '▼' })); }
export function legendKey(color, label, shape = 'sq') { return h('span', { class: 'lk' }, h('i', { class: shape, style: { background: color } }), label); }
export function ladder(l) {
  return h('span', { class: 'ladder', 'aria-hidden': 'true' }, ...[0, 1, 2, 3].map((i) => h('i', { style: { height: [5, 7.5, 10, 13][i] + 'px', background: l == null ? v('line2') : i <= l ? LOCC[l] : v('line2') } })));
}
export function rvBar(q, w = 38) {
  const f = isNum(q) ? Math.min(1, q / 300) : 0, thr = cfg().rvol_active;
  return h('span', { class: 'rvb' }, h('b', { text: isNum(q) ? q.toFixed(0) : '–' }), h('span', { class: 'trk', style: { width: w + 'px' } },
    h('i', { style: { width: Math.round(f * w) + 'px', background: isNum(q) && q > thr ? v('rvol') : mixc('rvol', 45, v('mid')) } })));
}
export function symChip(sym, onClick) { return h('a', { class: 'chip', href: '#', text: sym, onclick: (ev) => { ev.preventDefault(); (onClick || openStock)(sym); } }); }
export function chipList(items, max = 8, onClick) {
  const box = h('div', { class: 'chips' });
  items.slice(0, items.length > max ? max : items.length).forEach((x) => box.append(symChip(x, onClick)));
  if (items.length > max) box.append(h('span', { class: 'more', text: `+${items.length - max} more` }));
  return box;
}
export function priceCell(p, bold = true) {
  return h('span', { class: 'pc' + (bold ? ' b' : '') }, fmtSigned(p, 2, '%'), arrow(p, 'sm'));
}

// ---------------------------------------------------------------- navigation
export function go(tab, extra = {}) {
  Object.assign(state, extra);
  state.tab = tab; store.set('tab', tab);
  // keep the address bar in step, so reload and the Back button land on the same tab
  if (location.hash.slice(1) !== tab) { try { history.pushState(null, '', '#' + tab); } catch (e) { /* file:// or sandboxed */ } }
  hooks.render();
  window.scrollTo({ top: 0 });
}
export function goSector(sector, industry = '') {
  state.sector = sector; state.industry = industry || ''; store.set('sector', sector);
  go('sectors');
}
export function openStock(sym) {
  const d = D();
  if (!d || !d.stockBy[sym]) return;
  state.stocks.sel = sym; state.stocks.panel = true;
  const m = d.stockBy[sym], a = A();
  const side = state.stocks.side;
  if ((side === 'bull' && !m.d.bull[a]) || (side === 'bear' && !m.d.bear[a])) state.stocks.side = m.d.bull[a] ? 'bull' : m.d.bear[a] ? 'bear' : 'all';
  if (state.stocks.sector && state.stocks.sector !== m.sector) state.stocks.sector = '';
  go('stocks');
}
export function toast(text) {
  const el = document.getElementById('toast');
  el.textContent = text; el.classList.add('show');
  clearTimeout(toast.tm); toast.tm = setTimeout(() => el.classList.remove('show'), 3400);
}
export { h, s, v, mixc, isNum, fmtSigned, fmt, pcs, pct, minutes, hhmm, tip, hover, icon, ICON, clamp };
