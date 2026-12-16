// State, data loading, the deterministic read-outs (vital signs, key moments,
// build-up scores) and the small shared components. Python computes every per-scan statistic
// (sdash/analytics.py); this file only combines them, and never looks past the scan in view.
import { h, s, v, mixc, isNum, fmtSigned, rawSigned, fmtAdapt, fmtPx, fmt, pcs, pct, minutes, hhmm, tip, hover, icon, ICON, LOCC, clamp } from './util.js';
import { windowDay } from './window.js';
import { openTab } from './links.js';
import { useSectorCodes } from './atlas-model.js';

export const store = {
  get(k, d) { try { const x = localStorage.getItem('sp3.' + k); return x === null ? d : JSON.parse(x); } catch { return d; } },
  set(k, x) { try { localStorage.setItem('sp3.' + k, JSON.stringify(x)); } catch { /* private mode */ } },
};
// Momentum replaced Carry-over on 30 Nov 2026 (Arhaan): its code stays on disk in carry.js, unused, and an old
// '#carry' address or saved tab lands on Momentum.
// The Data tab folded into Setup on 1 Dec 2026 (Arhaan): an old '#data' address or saved tab lands on Setup.
// Pulse became the home page on 1 Dec 2026 (Arhaan): the Market Pulse mark opens it and it has no tab of its own.
// The Scan tab (scan.js) joined the same day.
// Rotation became a native tab on 7 Dec 2026 (Arhaan, rotation rebuild, rotation.js): Scan left the navigation (its
// code and APIs stay on disk) and an old '#scan' address or saved tab lands on Rotation; /rotation redirects here.
// The Rotation tab is labelled Relative Strength from 14 Dec 2026 (Arhaan); its id, '#rotation', '#scan' and /rotation
// are unchanged.
// Forward Atlas tab (13 Dec 2026): set to false to hide it; '#atlas' then lands on Rotation. Nothing else changes.
export const ATLAS_ENABLED = true;
// End of day left the navigation on 13 Dec 2026 (owner): its run controls live in Setup's Daily run, and an old '#eod',
// '/eod' or saved tab lands there (links.js parseHash names the su-run section; nothing runs on arrival).
// Strategy (16 Dec 2026, owner): the nightly strategy's plans for the session in the date menu (plans.js, /api/plans).
// Its id is 'plans'; an old '#strategy' address (the alert banner's link, the removed Short-term page) lands on it.
export const TABS = ['pulse', 'rotation', ...(ATLAS_ENABLED ? ['atlas'] : []), 'sectors', 'stocks', 'plans', 'stock', 'setup'];
export const NAV_TABS = TABS.filter((t) => t !== 'pulse' && t !== 'momentum' && t !== 'stock');
export const TAB_LABEL = { pulse: 'Home', rotation: 'Relative Strength', atlas: 'Atlas', momentum: 'Momentum', oi: 'OI Build-up', scan: 'Scan', sectors: 'Sectors', stocks: 'All Stocks', stock: 'Stock', strategy: 'Short-term', plans: 'Strategy', setup: 'Setup' };
export const tabOf = (t) => (t === 'carry' ? 'momentum' : t === 'data' || t === 'eod' ? 'setup' : t === 'scan' ? 'rotation' : t === 'strategy' ? 'plans' : t === 'atlas' && !ATLAS_ENABLED ? 'rotation' : t);
/** Tabs that draw without a scan in view (they read the nightly snapshots or the server). */
export const OWN_DATA_TABS = ['setup', 'rotation', 'atlas', 'plans'];
export const hooks = { render: () => {} };

const stockSide = store.get('side', 'all');
export const state = {
  meta: null, day: null, version: -1, dayKey: null, requestedDay: null, fullDay: null, asof: 0, follow: true,
  // the window: 'upto' reads every scan from the open to the scan in view; 'snap' reads only the picked scans (real indices, ascending)
  win: { mode: store.get('railMode', 'upto') === 'snap' ? 'snap' : 'upto', picks: [], day: null },
  tab: TABS.includes(tabOf(store.get('tab'))) && store.get('tab') !== 'stock' ? tabOf(store.get('tab')) : 'pulse', scope: store.get('scope', null),
  sector: store.get('sector', null), industry: '',
  rot: store.get('rot', { measure: 'net', ranked: true }), oiPer10: false,
  sc: { q: '', how: false, sort: 'breadth', dir: -1, hide: [], ...store.get('sc', {}), open: new Set() },
  // vf: a Pulse vital-sign filter (links.js VF); want: the figure Pulse showed for it, checked while the view is unchanged
  stock: { sym: null },
  stocks: { ranges: {}, side: stockSide, sector: '', industry: '', pat: '', ty: '', q: '', vf: '', want: null, sel: null, panel: false, showAll: stockSide === 'all', sort: null, jump: null },
  oi: { filter: 'all', measure: 'score', mode: 'build', table: 'build', showAll: false, patAll: {}, sel: null, selPat: 'steady' },
  howOpen: false,
  up: { file: null, busy: false },
};
/** The stored day, always whole: the scan row, the day list and Setup's scans read this one. */
export const RD = () => state.day;
/** The scan in view in the stored day (the newest picked scan in Snapshot). */
export const RA = () => state.asof;
/** The picked scans (indices in the stored day) in Snapshot, or null in Up to. Picks are ascending and end at the scan in view. */
export function winPicks() {
  const d = state.day, w = state.win;
  if (!d || !d.T || w.mode !== 'snap') return null;
  const ok = w.day === state.dayKey && w.picks.length && w.picks[w.picks.length - 1] === state.asof && w.picks.every((t) => Number.isInteger(t) && t >= 0 && t < d.T);
  return ok ? w.picks : [Math.min(state.asof, d.T - 1)];
}
export function setPicks(list) { state.win.picks = [...new Set(list)].sort((x, y) => x - y); state.win.day = state.dayKey; }
let wcache = { src: null, key: '', day: null };
/** The day every tab reads. Up to: the stored day itself. Snapshot: the day as the picked scans alone see it. */
export function D() {
  const d = state.day, p = winPicks();
  if (!p) return d;
  const key = p.join(',');
  if (wcache.src !== d || wcache.key !== key) wcache = { src: d, key, day: windowDay(d, p) };
  return wcache.day;
}
/** The scan in view, as an index in the day D() returns. */
export const A = () => { const p = winPicks(); return p ? p.length - 1 : state.asof; };
/** Index in the stored day of scan j of the day D() returns. */
export const realOf = (j) => { const p = winPicks(); return p ? p[j] : j; };
/** A short key for caches: changes whenever the window changes. */
export const winKey = () => { const p = winPicks(); return p ? 's' + p.join(',') : 'u'; };
/** True while several candles are picked in Snapshot. */
export const isMulti = () => { const p = winPicks(); return !!p && p.length > 1; };
/** A group's figures at the scan in view. With several candles picked the per-candle fields cover all of them added together. */
export const gNow = (g, a = A()) => { const x = st(g, a); return g && g.comb ? { ...x, ...g.comb } : x; };
/** A stock's per-candle reading (add_new, red_new, dprice, drvol, doi) for the candle(s) in view. */
export const mNow = (m, key, a = A()) => (m.comb && key in m.comb ? m.comb[key] : m.d[key][a]);
/** Unusual OI candles of one stock in the candle(s) in view: 'add' or 'red'. */
export const evCount = (m, kind, a = A()) => mNow(m, kind + '_new', a);
/** The reading of the candle(s) in view: the largest OI added % (or reduced %) among them; null when none was read. */
export function evRead(m, kind, a = A()) {
  const xs = (m.m && m.m[kind === 'add' ? 'oi_added_pct' : 'oi_reduced_pct']) || [];
  let best = null;
  for (const t of isMulti() ? [...Array(a + 1).keys()] : [a]) if (m.pres[t] && !m.d.ev_both[t] && isNum(xs[t]) && (best == null || xs[t] > best)) best = xs[t];
  return best;
}
/** How the candle(s) in view read in words: '10:15–10:30', or '3 candles picked'. */
export function windowLabel() {
  const d = D(), a = A(), sc = d.scans[a];
  if (sc.eod) return 'NSE close';
  return isMulti() ? `${d.T} candles picked` : sc.candles >= 1 ? candleLabel(sc.candles) : sc.time;
}
export const cfg = () => state.meta.config;
export const st = (g, t) => (g && g.series && g.series[t]) || {};
export const val = (m, key, t) => (m && m.m[key] ? m.m[key][t] : null);
export const inScope = (m) => state.scope === 'all' || m.klass === 'stock';
export const mkt = () => D().groups.market[state.scope] || D().groups.market.all;
export const nowTime = () => D().scans[A()].label;
export const scanN = () => D().scans[A()].candles;
export const idxs = () => [...Array(A() + 1).keys()];
export const series = (g, key) => idxs().map((t) => (st(g, t)[key] ?? null));
export const xsNow = () => D().xs.slice(0, A() + 1);

export async function api(path, body) {
  // the read-only GitHub Pages copy (2 Dec 2026): its snapshot_shim.js answers from saved files; the local app never has it
  if (window.MP_SNAPSHOT) return window.MP_SNAPSHOT.api(path, body);
  const started = performance.now();
  const r = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {signal: AbortSignal.timeout(60000)});
  let j;
  try { j = await r.json(); } catch { throw new Error(`${r.status} ${r.statusText}`); }
  // Fetch plus parse, as the page experiences it (see /perf.js).
  if (!body) window.mpPerf?.note('api ' + path.split('?')[0], performance.now() - started, { status: r.status });
  if (!r.ok && j && j.error) { const e = new Error(j.error); e.status = r.status; e.data = j; throw e; }
  return j;
}
export async function loadMeta() {
  state.meta = await api('/api/meta');
  state.version = state.meta.version;
  useSectorCodes(state.meta.config?.sector_codes);   // one set of sector codes on every tab and chart
  // The universe toggle is gone from the header: the app always reads the F&O map.
  state.scope = 'fo';
}
export function pickDefaultDay() {
  const days = state.meta.days;
  if (!days.length) return null;
  return days.filter((d) => d.dataset !== 'demo')[0] || days[0];
}
let dayRequest = 0;
export async function loadDay(key, {full = false} = {}) {
  const request = ++dayRequest;
  const [dataset, date] = key.split('|');
  const overview = !full && date === state.meta.today_ist && (key !== state.fullDay || OWN_DATA_TABS.includes(state.tab));
  const q = `dataset=${encodeURIComponent(dataset)}&date=${encodeURIComponent(date)}${overview ? '&overview=1' : ''}`;
  // (the Carry-over summary, /api/carry, is no longer fetched: Momentum reads /api/momentum when it is shown)
  // A refresh must read at least the revision it will mark as displayed.
  const revision = state.meta.version;
  const path = `/api/day?${q}` + (revision == null ? '' : '&revision=' + encodeURIComponent(revision));
  const opening = window.marketPulseInitialDay;
  if (opening?.path === path) delete window.marketPulseInitialDay;
  const day = await (opening?.path === path ? opening.promise : api(path));
  if (request !== dayRequest) return false;
  prep(day);
  const prevKey = state.dayKey;
  state.day = day; state.dayKey = key;
  if (prevKey !== key) state.win.picks = [];
  if (state.follow || prevKey !== key) state.asof = Math.max(0, day.T - 1);
  state.asof = Math.min(state.asof, Math.max(0, day.T - 1));
  return true;
}
function prep(day) {
  day.T = day.scans.length;
  const c = day.config;
  day.open = minutes(c.market_open); day.close = minutes(c.market_close);
  // Times follow TradingView: a candle is named by its start. A scan captured at 14:00 holds the
  // 13:45 candle (13:45-14:00 on 15-minute candles). x.time stays the capture (close) time in storage.
  for (const x of day.scans) {
    const k = x.candles, s0 = k >= 1 ? day.open + (k - 1) * x.tf : minutes(x.time);
    x.start = s0; x.label = hhmm(s0);
    x.range = k >= 1 ? `${hhmm(s0)}–${hhmm(Math.min(day.close, s0 + x.tf))}` : x.time;
    if (x.eod) { x.label = 'EOD'; x.range = 'NSE close'; }
  }
  // facts about the stored previous scan travel with each scan, so a windowed day still says "since the previous scan" correctly
  day.scans.forEach((x, t) => { const p = t > 0 ? day.scans[t - 1] : null; x.i = t; x.prevTime = p ? p.time : null; x.prevLabel = p ? p.label : null; x.prevCandles = p ? p.candles : null; });
  day.xs = day.scans.map((x) => x.start);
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
export const code = (sector) => (cfg().sector_codes || {})[sector] || String(sector || '');
export const thinN = () => cfg().thin_group_n;
export function sectorRows(a = A()) {
  const d = D(), rows = [];
  for (const sec of d.layout.sectors) {
    if (state.scope === 'fo' && sec.sector === 'Unmapped') continue;
    const g = d.groups.sector[sec.sector], x = gNow(g, a);
    if (!g || !x.n) continue;
    rows.push({ key: sec.sector, label: sec.sector, code: code(sec.sector), g, x, map_n: sec.map_n, thin: x.n < thinN(), unmapped: sec.sector === 'Unmapped', industries: sec.industries });
  }
  return rows;
}
export function industryRows(sector, a = A()) {
  const d = D(), sec = d.secLayout[sector];
  if (!sec) return [];
  return sec.industries.map((ind) => {
    const g = d.groups.industry[sector + '|' + ind.industry], x = gNow(g, a);
    return g && x.n ? { key: ind.industry, label: ind.industry, g, x, map_n: ind.map_n, thin: x.n < thinN() } : null;
  }).filter(Boolean);
}
export const groupOf = (m, level) => (level === 'sector' ? D().groups.sector[m.sector] : D().groups.industry[m.sector + '|' + m.industry]);
export function present(a = A()) { return D().stocks.filter((m) => m.pres[a] && inScope(m)); }

// ---------------------------------------------------------------- scores, labels, explanations
export const SCORE = { 2: ['▲▲', 'Strong up', 'up', 24], 1: ['▲', 'Up', 'up', 12], 0: ['◆', 'Mixed', 'amber', 14], '-1': ['▼', 'Down', 'down', 12], '-2': ['▼▼', 'Strong down', 'down', 24] };
export function scoreMeta(score) {
  const sc = SCORE[String(score)] || SCORE['0'], hue = sc[2];
  return { g: sc[0], label: sc[1], gc: hue ? v(hue) : v('ink3'), bg: hue ? mixc(hue, sc[3]) : v('raised'), bd: hue ? mixc(hue, sc[3] + 14) : v('line2') };
}
export function whyText(x) {
  const c = cfg(), share = Math.round(c.score_breadth_share * 100);
  if (!x || !x.n) return '';
  let a;
  if (x.score_d > 0) a = `Direction up: ${x.up} of ${x.n} names are up (${pct(x.up, x.n)}%, the rule needs ${share}%) and the median, ${fmtPx(x.med)}, is above zero.`;
  else if (x.score_d < 0) a = `Direction down: ${x.down} of ${x.n} names are down (${pct(x.down, x.n)}%, the rule needs ${share}%) and the median, ${fmtPx(x.med)}, is below zero.`;
  else a = `Mixed: ${x.up} up and ${x.down} down of ${x.n}, median ${fmtPx(x.med)}. A direction needs ${share}% of names on one side with the median agreeing.`;
  let b;
  if (x.oi_hi) b = `OI building: median net OI ${fmtSigned(x.oi_med, 2, '%')} (the rule needs +${c.score_oi_high_pct}%).`;
  else if (x.oi_rising) b = `OI building: median net OI rose ${fmtAdapt(x.oi_med_d)} pts since the previous scan (the rule needs +${c.score_oi_rise_pp}).`;
  else b = `OI not building: median net OI ${fmtSigned(x.oi_med, 2, '%')}${isNum(x.oi_med_d) ? `, ${fmtAdapt(x.oi_med_d)} pts since the previous scan` : ''}.`;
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
  const n = m.d[side + '_streak'][a], ra = realOf(a);
  return { side, sg: side === 'bull' ? 1 : -1, strong: m.d[side][a] === 2, held: n,
    text: `${side === 'bull' ? 'Bullish' : 'Bearish'} · ${m.d[side][a] === 2 ? 'Strong' : 'Base'} · ${n} scan${n === 1 ? '' : 's'}`,
    long: `${side === 'bull' ? 'Bullish' : 'Bearish'} · ${m.d[side][a] === 2 ? 'Strong' : 'Base'} · ${n === ra + 1 && ra > 0 ? `held all ${n} scans` : `held ${n} scan${n === 1 ? '' : 's'}`}` };
}

// ---------------------------------------------------------------- market momentum and events
/** Signed run of candles (ending at a) with more names rising (+) or falling (-) in the interval. */
export function intervalStreak(g, a = A()) {
  let run = 0, sign = 0;
  for (let t = a; t >= 0; t--) {
    if (t < a && realOf(t + 1) - realOf(t) !== 1) break; // picked scans that are not neighbours do not make a run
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
export function eventCells(m, kind, a = A(), tf = null) {
  const d = D(), K = Math.max(0, d.scans[a].candles), key = kind === 'add' ? 'oi_added_pct' : 'oi_reduced_pct';
  const cells = new Array(K).fill(null), gaps = new Array(K).fill(null), xs = (m.m && m.m[key]) || [];
  const gp = m.d[kind + '_gap'] || [];
  for (let t = 0; t <= a; t++) {
    const N = d.scans[t].candles;
    if (!m.pres[t] || N < 1 || N > K || (tf != null && d.scans[t].tf !== tf)) continue;
    if (!m.d.ev_both[t] && xs[t] != null) cells[N - 1] = xs[t];
    const g = gp[t];
    if (isNum(g) && g > 0) {
      const from = d.scans[t].comparable && isNum(d.scans[t].prevCandles) ? d.scans[t].prevCandles + 1 : 1;
      for (let c = from; c < N; c++) gaps[c - 1] = { n: g, from, to: N - 1 };
    }
  }
  const peak = m.d[kind + '_pk'][a], pc = (m.d[kind + '_pk_c'] || [])[a];
  return { K, cells, gaps, kind, thr: evThr(), total: m.d[kind + '_k'][a], obs: m.d.ev_obs[a] || 0,
    den: (m.d.ev_den || m.d.ev_obs)[a] || 0, src: (m.d.ev_src || [])[a] || 0, peak,
    peakAt: isNum(pc) ? pc - 1 : isNum(peak) ? cells.lastIndexOf(peak) : -1, now: evRead(m, kind, a) };
}
/** True when the scan in view carries the OV % columns (Screener 2 before 2.05). 2.05 replaced them with the bar counts. */
export function hasOV(a = A()) {
  const d = D();
  return !!d && d.stocks.some((m) => m.pres[a] && m.m && ((m.m.ov_fut_pct && m.m.ov_fut_pct[a] != null) || (m.m.ov_cash_pct && m.m.ov_cash_pct[a] != null)));
}
/** True when the scan in view carries Screener 2's per-candle OI numbers (version 2.07 or later):
 * ΔOI (k), Avg OI added (k) and OV % of avg. */
export function hasOIK(a = A()) {
  const d = D();
  return !!d && d.stocks.some((m) => m.pres[a] && m.m && ['doi_k', 'avg_oi_added_k', 'ov_pct_avg'].some((k) => m.m[k] && m.m[k][a] != null));
}
/** Thousands of contracts as written by Screener 2: 21.1k, +67.9k, 1.24M. */
export function fmtK(x, signed = false) {
  if (!isNum(x)) return '–';
  const a = Math.abs(x), body = a >= 1000 ? `${(a / 1000).toFixed(2)}M` : `${a.toFixed(1)}k`;
  return (x < 0 ? '−' : signed && x > 0 ? '+' : '') + body;
}
export const evThr = () => cfg().oi_event_above ?? 100;
/** 'HH:MM-HH:MM' of candle number c (1-based) on the current day. */
export function candleLabel(c, tf = D().tf) { const d = D(); return `${hhmm(d.open + (c - 1) * tf)}–${hhmm(Math.min(d.close, d.open + c * tf))}`; }
/** OI added % or OI reduced % as a short text: '240', '0', or 'n/a' when the cell was blank. */
export const oiReading = (x) => (isNum(x) ? String(Math.round(x)) : 'n/a');
/** Seismograph strip: one column per candle. Height = size against its average (capped at 3x),
 * coloured when above the average line (an unusual event), grey when below, a dashed slot when no scan read it. */
export function seismo(ev, o = {}) {
  const W = o.w || 120, H = o.h || 16, K = Math.max(1, o.slots || ev.K), gap = K > 40 ? 0.5 : K > 30 ? 1 : 1.5;
  const bw = Math.max(0.6, (W - gap * (K - 1)) / K), cap = o.cap || 3 * ev.thr, hue = ev.kind === 'add' ? 'oiadd' : 'oired', onC = o.color || v(hue);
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
    s('rect', { x: x0, y: top, width: bw, height: H - 0.5 - top, rx: Math.min(1, bw / 2), style: `fill:${on ? onC : mixc('ink3', 45)}` }, svg);
    if (x > cap) s('rect', { x: x0, y: 0, width: bw, height: 1.5, style: `fill:${v('ink')}` }, svg);
  });
  s('line', { x1: 0, x2: W, y1: y(ev.thr), y2: y(ev.thr), style: `stroke:${v('ink3')};stroke-width:0.8;stroke-dasharray:2 2;opacity:.8` }, svg);
  if (o.tip !== false) hover(svg, (e) => {
    const r = svg.getBoundingClientRect(), i = clamp(Math.floor(((e.clientX - r.left) / r.width) * K), 0, K - 1), x = ev.cells[i];
    if (i >= ev.K) return [`Candle ${candleLabel(i + 1)}`, [{ label: 'not closed yet at this scan', value: '' }]];
    const g = ev.gaps && ev.gaps[i], word = ev.kind === 'add' ? 'addition' : 'cut';
    return [`Candle ${candleLabel(i + 1)}`, [{ color: x == null ? null : x > ev.thr ? onC : v('ink3'), label: ev.kind === 'add' ? 'OI added %' : 'OI reduced %',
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
export function buildupScores(a = A(), mode = 'build', source = null) {
  // Optional explicit stored-day source: same scorer, without mutating the selected-window state.
  const names = source ? source.stocks.filter(m => m.pres[a] && inScope(m)) : present(a), w = cfg().buildup_weights || {};
  const stockBy = source ? source.stockBy : D().stockBy;
  const sgn = mode === 'build' ? 1 : -1;
  const crit = [
    { key: 'oi', w: w.oi_pct ?? 1, get: (m) => { const q = val(m, 'oi_pct', a); return isNum(q) ? sgn * q : null; } },
    { key: 'cons', w: w.consistency ?? 1, get: (m) => { const k = m.d[mode === 'build' ? 'add_k' : 'red_k'][a], o = (m.d.ev_den || m.d.ev_obs)[a]; return isNum(k) && o ? k / o : null; } },
    { key: 'last', w: w.last_candle ?? 1, get: (m) => { const q = source ? m.d.doi[a] : mNow(m, 'doi', a); return isNum(q) ? sgn * q : null; } },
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
    || (sgn * (val(stockBy[q[0]], 'oi_pct', a) ?? -1e9)) - (sgn * (val(stockBy[p[0]], 'oi_pct', a) ?? -1e9)) || p[0].localeCompare(q[0]));
  ranked.forEach(([sym], i) => { out.get(sym).rank = i + 1; });
  out.total = ranked.length;
  return out;
}

// ---------------------------------------------------------------- vital signs
export function vitals(a = A()) {
  const M = mkt(), x = gNow(M, a), vc = cfg().vitals || {}, many = isMulti();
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
    desc: x.i_n ? `${pcs(x.i_up, x.i_n)} rose in ${many ? 'the picked candles' : 'the last candle'}${Math.abs(run) >= 2 ? ` · ${Math.abs(run)} candles in a row with more names ${run > 0 ? 'rising' : 'falling'}` : ''}` : (many ? 'No interval to compare in the picked candles.' : 'Starts with the second scan: compares names present in both scans.'),
    rule: `Rising when at least ${Math.round(vc.momentum_up_share * 100)}% of matched names rose since the previous scan; Falling when at most ${Math.round(vc.momentum_down_share * 100)}% did; otherwise Flat.` });
  const hs = x.pdh_n ? x.pdh_k / x.pdh_n : null, ls = x.pdl_n ? x.pdl_k / x.pdl_n : null, ls0 = vc.location_strong_share;
  const strong = hs != null && hs >= ls0 && hs > (ls ?? 0), weak = ls != null && ls >= ls0 && ls > (hs ?? 0);
  rows.push({ key: 'loc', label: 'Location', status: hs == null ? '–' : strong ? 'Strong' : weak ? 'Weak' : 'Inside', hue: strong ? 'up' : weak ? 'down' : 'ink3',
    bigText: weak ? [String(x.pdl_k), '≤ PD low'] : [String(x.pdh_k ?? '–'), '> PD high'],
    desc: `${pcs(x.pdh_k, x.pdh_n)} above yesterday’s high · ${x.vwap_k} above PD VWAP · ${x.pdl_k} at or below PD low`,
    rule: `Strong when at least ${Math.round(ls0 * 100)}% of names close above yesterday’s high (and more than sit at or below its low); Weak in the mirror case; otherwise Inside.` });
  // Participation is now OI-only; preserve the established OI status thresholds.
  const om = x.oi_med, b0 = vc.positioning_building_pct, u0 = vc.positioning_unwinding_pct;
  const oiWord = !isNum(om) ? '–' : om >= b0 ? 'Building' : om <= u0 ? 'Unwinding' : 'Flat';
  rows.push({ key: 'par', label: 'Participation', status: oiWord,
    hue: !isNum(om) ? 'ink3' : om >= b0 ? 'oiadd' : om <= u0 ? 'oired' : 'ink3',
    bigText: [fmtSigned(om, 2, '%'), 'median OI'],
    desc: `Median net OI ${fmtSigned(om, 2, '%')} · ${x.oi_up} of ${x.oi_n} names with net OI up · +${x.add_new ?? 0} / ${'−'}${x.red_new ?? 0} unusual OI events in ${many ? 'the picked candles' : 'the latest candle'}`,
    rule: `OI: Building when the median net OI change (near + next futures) is at least ${fmtSigned(b0, 1, '%')}; Unwinding at or below ${fmtSigned(u0, 1, '%')}; otherwise Flat.` });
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
  return out.map((m) => ({ ...m, time: d.scans[m.t].label }));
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
  return h('span', { class: 'pc' + (bold ? ' b' : '') }, fmtPx(p), arrow(p, 'sm'));
}

// ---------------------------------------------------------------- open → close
/** Today's open to this scan's close, in %. The open carries back from the last scan that had one; null without it. */
export function ocPct(m, a = A()) {
  const xs = (m && m.m.day_open) || [];
  let op = null;
  for (let t = a; t >= 0 && op == null; t--) if (isNum(xs[t])) op = xs[t];
  const cl = val(m, 'close', a);
  return isNum(op) && isNum(cl) && op > 0 ? 100 * (cl / op - 1) : null;
}
/** A small 'O→C +0.42%' chip, coloured by direction, set beside a change against the previous close. */
export function ocChip(q, cls = '') {
  const t = !isNum(q) || q === 0 ? '' : q > 0 ? 'up' : 'down';
  return h('span', { class: `occ ${t} ${cls}`.trim(), title: 'Open → close: from today’s open to this scan’s close' }, h('em', { text: 'O→C' }), isNum(q) ? fmtPx(q) : '–');
}

// ---------------------------------------------------------------- navigation
export function go(tab, extra = {}) {
  if (!TABS.includes(tab)) return;
  Object.assign(state, extra);
  // leaving a tab or coming back to it starts the scorecard with every sector folded
  if (tab !== state.tab) state.sc.open = new Set();
  state.tab = tab; store.set('tab', tab);
  // keep the address bar in step, so reload and the Back button land on the same tab
  // (an address opened from a link carries '?day=…' after the tab: it is kept while that tab stays in view)
  if (location.hash.slice(1).split('?')[0] !== tab) { try { history.pushState(null, '', '#' + tab); } catch (e) { /* file:// or sandboxed */ } }
  hooks.render();
  window.scrollTo({ top: 0 });
}
/** Every bulk query lands on All stocks with its filters set: a sector, an industry, an OI pattern or a signal side.
 * Since 1 Dec 2026 (Arhaan) it opens in a new browser tab, on the same day, scan and window (links.js). */
export function openStocksFor(f = {}) {
  openTab('stocks', { sec: f.sector || '', ind: f.industry || '', pat: f.pat || '', ty: f.ty || '', side: f.side && f.side !== 'all' ? f.side : '' });
}
export function goSector(sector, industry = '') { openStocksFor({ sector, industry }); }
/** Click any stock anywhere: its full page opens in a new browser tab (1 Dec 2026, Arhaan: never the same tab), on
 * the same day, scan and window. A stock with no scan on the day in view has no full page, so the new tab opens its
 * weekly card in the side tray instead, as before. */
export function openStock(sym, opt = {}) {
  openStockPage(sym);
}
/** Single canonical stock destination; list and chart navigation remain independent. */
export function openStockPage(sym) {
  const key = String(sym || '').replace(/^NSE:/i, '').trim().toUpperCase();
  if (key) openTab('stock', { sym: key });
}
export function toast(text) {
  const el = document.getElementById('toast');
  el.textContent = text; el.classList.add('show');
  clearTimeout(toast.tm); toast.tm = setTimeout(() => el.classList.remove('show'), 3400);
}
/** A stock's sector or industry as a small capsule, tinted exactly like that group's score on the sector scorecard:
 * green for up, red for down, stronger for Strong up / Strong down, amber for Mixed, grey when there is no score.
 * The sector capsule opens that sector on the Sectors tab. */
export function capsule(m, lvl, a) {
  const sec = lvl === 'sector', name = sec ? m.sector : m.industry;
  const x = m.klass === 'unmapped' ? {} : st(groupOf(m, lvl), a);
  const has = !!x.n && x.score != null, meta = has ? scoreMeta(x.score) : null, dd = has ? x.score_d || 0 : 0, strong = has && Math.abs(x.score) === 2;
  const t = !has ? v('ink3') : dd > 0 ? v('up') : dd < 0 ? v('down') : v('amber');
  const el = h('button', { class: `cap ${sec ? 'sec' : 'ind'}${strong ? ' strong' : ''}${has ? '' : ' na'}`, type: 'button',
    style: { '--t': t }, text: sec ? code(m.sector) : m.industry, 'aria-label': `${name} (${lvl})${has ? `: ${meta.label}` : ''}` });
  hover(el, () => [`${name} · ${sec ? 'sector' : 'industry'}`, has ? [{ color: t, label: 'Score', value: `${meta.g} ${meta.label}` }] : [],
    `${has ? whyText(x) : 'No score at this scan.'} ${sec ? 'Click to open this sector.' : 'Click to open this industry inside its sector.'}`]);
  // the sector opens on Sectors; an industry opens there too, with its sector unfolded and the industry's row in view
  el.addEventListener('click', (e) => {
    e.stopPropagation(); tip.hide();
    openTab('sectors', { sel: m.sector, ind: sec ? '' : m.industry });
  });
  return el;
}

export { h, s, v, mixc, isNum, fmtSigned, rawSigned, fmtAdapt, fmtPx, fmt, pcs, pct, minutes, hhmm, tip, hover, icon, ICON, clamp };
