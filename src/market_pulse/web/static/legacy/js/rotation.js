// Relative Strength (internally still "rotation": the tab id, #rotation, /rotation, #scan and every /api/rotation/*
// reply are unchanged). Since 14 Dec 2026 (Arhaan, Relative Strength workspace) the tab is one 2D chart beside the
// Leadership migration card:
//   the chart (drawn by rs-desk.js and rs-plot.js, layouts A and B of 15 Dec, with rs-chart.js helpers; numbers
//     from rs-model.js): X = return against the tracked-universe equal-weight market
//     over 5 or 20 sessions, Y = Atlas R (supported H40 expected-loss episode resilience), Sectors or Stocks, both
//     axes from the one latest completed Atlas EOD freeze; it fails closed and says why when the two published
//     replies do not reconcile;
//   the Leadership migration card (migrationPanel, unchanged), on its own clock, as before. Its level, quadrant
//     filter and clock controls moved from the retired radar and the old tab bar into the card's own header.
// The Orbital Capital Radar, the market telemetry, the rotation ledger, the Sector & industry explorer, Candidates,
// the replay bar and the Model & data drawer are no longer on this page. Old addresses (v=radar | explorer |
// candidates, sec, ind, g, sym) land on the chart with their group, stock and date kept: "Explore group" on the card
// now shows the group's constituents on the chart (Stocks, group focus) instead of the old explorer.
//
// Everything here reads published generations of the rotation engine (/api/rotation/workspace, built and cached on
// the server from the snapshot in memory: no request recalculates a score) and the published Atlas map. Every stock
// click opens the canonical stock card in a new browser tab, pinned to the reading's own session.
import { state, store, hooks, api, openStock, toast, h, v, isNum, RD, RA, winPicks } from './core.js';
import { linkTo } from './links.js';
import { rotationQuery } from './stockfilters.js';
import { createFollower } from './atlas-poll.js';
import { build, gate, members, sectorId } from './rs-model.js';
import { createEvidence } from './rs-evidence.js';
import { createDesk } from './rs-desk.js';
import { nextSort, togglePin, cleanSort, MAX_PINS } from './rs-rank.js';

// ---------------------------------------------------------------- style sheets that failed to load
// When the server is busy (start-up work holding the process), a burst of page requests can be refused and a style
// sheet arrives empty, leaving the whole dashboard unstyled. After the page loads, any sheet that did not load is
// fetched again every 2 seconds (up to 30 tries) until it does.
function healStyles(tries = 0) {
  const bad = [...document.querySelectorAll('link[rel=stylesheet]')].filter((l) => { try { return !l.sheet || !l.sheet.cssRules.length; } catch (e) { return false; } });
  if (!bad.length || tries > 30) return;
  for (const l of bad) { const n = l.cloneNode(); n.href = l.href.split('?')[0] + '?r=' + Date.now(); l.replaceWith(n); }
  setTimeout(() => healStyles(tries + 1), 2000);
}
if (typeof document !== 'undefined') {
  if (document.readyState === 'complete') setTimeout(healStyles, 500);
  else window.addEventListener('load', () => setTimeout(healStyles, 500), { once: true });
}

// ---------------------------------------------------------------- vocabulary (semantic colours: never series hues)
// green = strength / confirmed, blue = emerging / improving, amber = extension / caution / weakening,
// red = deterioration / invalidation, grey = neutral / unavailable. Shapes and words always go with the colour.
export const GROUP_STATE = {
  accelerating: { t: 'Accelerating', c: 'up', shape: 'solid' },
  established: { t: 'Established', c: 'up', shape: 'soft' },
  emerging: { t: 'Emerging', c: 'focus', shape: 'solid' },
  weakening: { t: 'Weakening', c: 'warn', shape: 'solid' },
  neutral: { t: 'Neutral', c: 'ink3', shape: 'soft' },
  dormant: { t: 'Dormant', c: 'ink3', shape: 'ring' },
  insufficient_data: { t: 'Insufficient data', c: 'ink3', shape: 'dash' },
};
export const BUCKET = {
  leadership: { t: 'Leadership', c: 'up', short: 'Leader', d: 'Confirmed, broad group leadership and stock outperformance, with a qualifying setup.' },
  emerging: { t: 'Emerging', c: 'focus', short: 'Emerging', d: 'Developing strength: positive recent relative strength, acceleration and an emerging group.' },
  extended: { t: 'Extended', c: 'warn', short: 'Extended', d: 'Strong underneath, but the price is stretched above its 20-session average. Watch only.' },
  fading: { t: 'Fading', c: 'down', short: 'Fading', d: 'Was strong in the last 10 sessions; acceleration is now negative and momentum or peer strength has slipped. Watch only.' },
  early_observation: { t: 'Early observation', c: 'ink3', short: 'Early', d: 'Passes every Emerging test except a qualifying setup. Shown, never shortlisted.' },
};
export const LABEL = {
  emerging: 'Emerging', emerging_recovery: 'Emerging recovery', accelerating_leadership: 'Accelerating leadership',
  established_leadership: 'Established leadership', established_leadership_slowing: 'Established, slowing acceleration',
  leadership: 'Leadership',
};
const REASON = {
  eligible: 'Eligible and valid today', not_eligible: 'Not eligible or invalid data today',
  futures_flag_fno_ban: 'Futures flag: in the F&O ban (no fresh futures positions); the cash stock still trades',
  data_coverage: 'Data coverage ≥ 80', not_data_coverage: 'Data coverage below 80',
  sector_not_weakening: 'Sector not weakening', not_sector_not_weakening: 'Sector confirmed weakening',
  participation: 'Participation ≥ 55 (or not valid)', not_participation: 'Participation below 55',
  entry_quality_and_risk: 'Entry quality ≥ 65 and risk < 60', not_entry_quality_and_risk: 'Entry quality below 65, or risk 60+ or unknown',
  setup: 'A qualifying setup', not_setup: 'No qualifying setup',
  group_emerging: 'Group emerging (E ≥ 70, accelerating, breadth +10 pp)', not_group_emerging: 'Group not emerging',
  group_leading: 'Group accelerating or established with broad breadth', not_group_leading: 'Group not leading',
  stock_emerging: 'Stock strength: emerging tests', not_stock_emerging: 'Stock fails the emerging strength tests',
  stock_leading: 'Stock strength: leadership tests', not_stock_leading: 'Stock fails the leadership strength tests',
  recovery_evidence: 'Recovery evidence (RS5 and acceleration scores ≥ 70, positive directional volume)',
  fading_momentum_drop: 'Fading: momentum fell 10+ points over 5 sessions', fading_peer_rs_turned_negative: 'Fading: peer RS20 turned negative',
  sector_fallback: 'Sector used as the group (industry too small)',
};
export const humanReasons = (t) => String(t || '').replace(/\b(not_[a-z_]+|recovery_evidence|fading_[a-z_]+)\b/g, (m) => reasonText(m).toLowerCase());
export const reasonText = (r) => REASON[r] || (r.startsWith('extended_over_') ? `Extended: more than ${r.slice(14).replace('_atr', '')} ATR above SMA20` : r.replace(/_/g, ' '));
const CLOCKS = [{ v: 'auto', t: 'Auto', title: 'Today’s intraday reading until the day’s completed snapshot supersedes it' },
  { v: 'daily', t: 'Completed', title: 'Completed sessions only (the swing view)' },
  { v: 'intraday', t: 'Intraday', title: 'Today’s provisional reading (completed 15-minute slots)' }];

// ---------------------------------------------------------------- formatting
const MINUS = '−';
export const sg = (x, d = 1, unit = '') => { if (!isNum(x)) return '–'; const r = Number(x.toFixed(d)); return (r > 0 ? '+' : r < 0 ? MINUS : '') + Math.abs(r).toFixed(d) + unit; };
export const nf = (x, d = 0, unit = '') => { if (!isNum(x)) return '–'; const r = Number(x.toFixed(d)); return (r === 0 ? Math.abs(r) : r).toFixed(d).replace('-', MINUS) + unit; };
const dShort = (iso) => (iso ? new Date(iso.slice(0, 10) + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) : '–');
const tShort = (iso) => (iso ? iso.slice(11, 16) : '');
export const chip = (key, map, extra = '') => {
  const x = map[key];
  if (!x) return h('span', { class: 'rt-chip na', text: key ? String(key).replace(/_/g, ' ') : '–' });
  return h('span', { class: `rt-chip ${extra}`, style: { '--c': v(x.c) } }, h('i', { class: 'rt-dot ' + (x.shape || 'solid') }), x.t);
};
export const bucketChip = (b, label) => (b ? h('span', { class: 'rt-chip', style: { '--c': v(BUCKET[b].c) }, title: BUCKET[b].d },
  h('i', { class: 'rt-dot solid' }), label && LABEL[label] && LABEL[label] !== BUCKET[b].t ? LABEL[label] : BUCKET[b].t) : h('span', { class: 'rt-chip na', text: 'Not classified' }));

// ---------------------------------------------------------------- state, address and data
// sc = chart scope (sectors | stocks), hz = return horizon (5 | 20), sel = the shared group (card and chart),
// sym = the focused stock, lvl / clk = the Leadership migration card's level and clock.
// Presentation only (15 Dec 2026, rs-desk.js): lay = layout preview (a plot-first | b comparison-led, in the address
// when not the default), and, kept in the browser but not in the address, sort = the one ranking order of the page,
// pins = up to four pinned peers per universe (sectors and stocks are never compared with each other: the other
// universe's pins are kept aside, not mixed), ref = the reference peer of each universe, full = full-range axes.
const RV0 = { view: 'workspace', lvl: 'sector', sel: null, clk: 'auto', sc: 'sectors', hz: 20, sym: null, query: '',
  lay: 'b', sort: { key: 'rs20', dir: 'desc' }, pins: { sectors: [], stocks: [] }, ref: { sectors: null, stocks: null }, full: false };
const pinList = (x) => (Array.isArray(x) ? [...new Set(x.filter((v) => typeof v === 'string' && v))].slice(0, MAX_PINS) : []);
export function rvState() {
  if (!state.rv) {
    const s = store.get('rv', {}) || {};
    state.rv = { ...RV0, lvl: s.lvl === 'industry' ? 'industry' : 'sector', sel: typeof s.sel === 'string' ? s.sel : null,
      clk: CLOCKS.some((x) => x.v === s.clk) ? s.clk : 'auto', sc: s.sc === 'stocks' ? 'stocks' : 'sectors', hz: s.hz === 5 ? 5 : 20,
      lay: s.lay === 'a' ? 'a' : 'b', sort: cleanSort(s.sort), pins: { sectors: pinList(s.pins?.sectors), stocks: pinList(s.pins?.stocks) },
      ref: { sectors: typeof s.ref?.sectors === 'string' ? s.ref.sectors : null, stocks: typeof s.ref?.stocks === 'string' ? s.ref.stocks : null }, full: s.full === true };
  }
  return state.rv;
}
function save() {
  const r = rvState();
  store.set('rv', { lvl: r.lvl, sel: r.sel, clk: r.clk, sc: r.sc, hz: r.hz, lay: r.lay, sort: r.sort, pins: r.pins, ref: r.ref, full: r.full });
  // the address carries the chart and the card's state, so reload, Back and a copied link land on the same place
  try { history.replaceState(null, '', linkTo('rotation', { sc: r.sc, hz: r.hz, lvl: r.lvl, g: r.sel || '', clk: r.clk !== 'auto' ? r.clk : '', sym: r.sym || '', lay: r.lay === 'a' ? 'a' : '' })); } catch (e) { /* sandboxed */ }
}
/** links.js applyRoute: '#rotation?sc=stocks&hz=5&g=sector:healthcare&lvl=industry&clk=daily&sym=BHEL&lay=a'.
 *  Old addresses still land: v=radar → the chart; v=explorer&sec=…&ind=… → that group's constituents;
 *  v=candidates[&sym=…] → Stocks (with that stock focused). */
export function routeRotation(q) {
  const r = rvState(), view = q.get('v');
  // An address that names any of the tab's own keys is the whole state (so Back and Forward land exactly where they
  // were): a key it leaves out takes its default. A bare #rotation (or one with only the day) keeps the last state.
  if (['v', 'sec', 'ind', 'g', 'sc', 'hz', 'sym', 'lvl', 'clk', 'lay'].some((k) => q.has(k))) Object.assign(r, { lvl: 'sector', clk: 'auto', sel: null, sc: 'sectors', hz: 20, sym: null, query: '', match: '', lay: 'b' });
  if (q.get('lay') === 'a' || q.get('lay') === 'b') r.lay = q.get('lay');
  if (q.get('lvl') === 'sector' || q.get('lvl') === 'industry') r.lvl = q.get('lvl');
  if (CLOCKS.some((x) => x.v === q.get('clk'))) r.clk = q.get('clk');
  if (view === 'explorer') {
    const ind = q.get('ind'), sec = q.get('sec');
    if (ind) { r.sel = ind; r.lvl = 'industry'; } else if (sec) { r.sel = sec; r.lvl = 'sector'; }
    if (ind || sec) r.sc = 'stocks';
  }
  if (view === 'candidates') r.sc = 'stocks';
  if (q.get('g')) { r.sel = q.get('g'); if (!q.get('lvl') && r.sel.startsWith('industry:')) r.lvl = 'industry'; }
  if (q.get('sc') === 'sectors' || q.get('sc') === 'stocks') r.sc = q.get('sc');
  if (q.get('hz') === '5' || q.get('hz') === '20') r.hz = Number(q.get('hz'));
  if (q.get('sym')) { r.sym = q.get('sym').toUpperCase(); if (!q.get('sc')) r.sc = 'stocks'; }
  r.view = 'workspace';
}
const set = (patch) => { Object.assign(rvState(), patch); save(); redraw(); };
// One redraw at a time (Windows Chrome, 14 Dec): drawing the tab moves the chart into the new page, and Chrome fires
// blur and change on a focused field inside it during that move. A redraw asked for while the tab is being drawn
// (from such an event, or from the Atlas follower answering at once) runs once, right after, instead of inside it.
let drawing = false, redrawQueued = false;
function redraw() {
  if (!drawing) { hooks.render(); return; }
  if (redrawQueued) return;
  redrawQueued = true;
  queueMicrotask(() => { redrawQueued = false; hooks.render(); });
}

/** The date the dashboard's picker shows, or null for today (today follows the clock). */
export function pickedDate() {
  const key = state.dayKey || '', date = key.split('|')[1] || null;
  return !date || (state.meta && date >= state.meta.today_ist) ? null : date;
}
// The Leadership migration card's request: its own clock, following the dashboard's date picker (as before).
const q = (clk) => { const d = pickedDate(); return `clock=${clk}${d ? '&date=' + d : ''}`; };


const cache = new Map();   // url -> { data } | { error } | { loading: Promise }
let generation = null, source = null, sectorRetryTimer = null;
const sectorContextVisible = () => state.tab === 'sectors' || state.tab === 'pulse';
const rotationVisible = () => state.tab === 'rotation' || sectorContextVisible();
function load(url) {
  const hit = cache.get(url);
  if (hit) return hit;
  const entry = { loading: true };
  cache.set(url, entry);
  api(url).then((j) => { entry.data = j; }).catch((e) => { entry.error = e; })
    .finally(() => { entry.loading = false; if (state.tab === 'rotation' || (sectorContextVisible() && url.startsWith('/api/rotation/workspace?'))) hooks.render(); });
  return entry;
}
/** Server-sent events: one event when the engine publishes; then every view reloads once from the new generation. */
function listen() {
  if (source || typeof EventSource === 'undefined' || window.MP_SNAPSHOT) return;
  source = new EventSource('/api/rotation/stream');
  source.addEventListener('snapshot', (e) => {
    let d = null;
    try { d = JSON.parse(e.data); } catch { return; }
    if (!rotationVisible()) { source.close(); source = null; return; }
    // a new generation, or the first one after an unpublished start: every view reloads once (a failed load is never kept)
    RS_EVIDENCE.daily(d.clocks);   // the chart's pair is bound to one daily snapshot; intraday events leave it alone
    const failed = [...cache.values()].some((x) => x.error);
    if ((generation !== null && d.generation !== generation) || failed) { cache.clear(); hooks.render(); }
    generation = d.generation;
  });
  source.onerror = () => { source.close(); source = null; setTimeout(() => { if (rotationVisible()) listen(); }, 15000); };
}

/** Use the same point-in-time request policy as the stock ledger. Fixed scans read a
 * prior completed session; latest live and completed scans use their own session when available. */
export function sectorRotationContext() {
  const day = RD(), scan = day?.scans?.[RA()], date = day?.date;
  const empty = (label) => ({ label, sector: () => null, industry: () => null, stock: () => null });
  if (!scan) return empty('Rotation · no market scan.');
  const liveLatest = date === state.meta?.today_ist && state.follow && !winPicks() && RA() === day.T - 1;
  const atClose = !!(scan.eod || (!scan.forming && scan.candles * scan.tf >= day.close - day.open));
  const complete = !!(scan.eod || (!liveLatest && atClose));
  const request = rotationQuery({ date, complete, liveLatest, atClose, demo: day.dataset === 'demo' });
  if (!request) return empty('Rotation unavailable for this dataset.');
  listen();
  const retry = (url) => {
    if (!sectorRetryTimer) sectorRetryTimer = setTimeout(() => {
      sectorRetryTimer = null;
      if (cache.get(url)?.error) cache.delete(url);
      if (sectorContextVisible()) hooks.render();
    }, 5000);
  };
  const valid = (data, req) => {
    const row = data?.workspace?.row;
    if (!row || !/^\d{4}-\d{2}-\d{2}$/.test(row.session) || row.session > req.cutoff) return false;
    if (row.provisional && (req.clock === 'daily' || row.session !== req.date)) return false;
    if (!row.provisional && req.clock === 'auto' && !req.atClose && row.session === req.date) return false;
    return Array.isArray(data.workspace.groups?.sector);
  };
  let entry = load(request.url), req = request;
  if (entry.error) retry(request.url);
  if (!entry.data && !entry.error) return empty('Rotation · loading published reading…');
  // If the same-day reading is unavailable or later than the selected scan, use only a
  // prior completed reading, never relabel it as current. No browser-side scoring.
  if (!valid(entry.data, request)) {
    req = rotationQuery({date, complete:false, liveLatest:false, atClose:false, demo:false});
    if (!req || req.url === request.url) return empty('Rotation unavailable · ' + (entry.error?.message || 'no valid published reading.'));
    entry = load(req.url);
    if (entry.error) retry(req.url);
    if (!entry.data && !entry.error) return empty('Rotation · loading prior completed reading…');
    if (!valid(entry.data, req)) return empty('Rotation unavailable · ' + (entry.error?.message || 'no valid prior completed reading.'));
  }
  const d = entry.data, w = d.workspace, row = w.row;
  const asOf = tShort(d.clock?.as_of || d.meta?.as_of);
  const norm = (name) => typeof name === 'string' ? name.trim().toLowerCase() : '';
  const unique = (groups, key) => {
    const map = new Map();
    for (const g of groups || []) { const k = key(g); if (k) map.set(k, map.has(k) ? null : g); }
    return map;
  };
  const sectors = unique(w.groups.sector, (g) => norm(g.name));
  const industries = unique(w.groups.industry, (g) => JSON.stringify([g.parent_id, norm(g.name)]));
  // The workspace already carries every stock's published reading. Index once per
  // context, never fetch stock-by-stock or derive a classification from the scores.
  const stocks = new Map();
  if (w.stocks && typeof w.stocks === 'object' && !Array.isArray(w.stocks)) {
    for (const [symbol, reading] of Object.entries(w.stocks)) {
      const key = norm(symbol);
      if (key && reading && typeof reading === 'object' && !Array.isArray(reading))
        stocks.set(key, stocks.has(key) ? null : reading);
    }
  }
  const prior = row.session !== date;
  return {
    label: 'Rotation · ' + row.session + (row.provisional ? ' · ' + (asOf ? asOf + ' IST' : 'as-of unavailable') + ' · provisional' : ' · completed session') +
      (prior ? ' · prior-session context, not today’s score' : '') + ' · Δ vs that reading’s pre-market · separate from scan time',
    sector: (name) => sectors.get(norm(name)) || null,
    stock: (symbol) => stocks.get(norm(symbol)) || null,
    industry: (sector, name) => {
      const parent = sectors.get(norm(sector));
      return parent ? industries.get(JSON.stringify([parent.id, norm(name)])) || null : null;
    },
  };
}

// ---------------------------------------------------------------- the prototype's visual language
// Colours are CSS variables set on .pz (rotation.css): the same names as the handover prototype, with a dark and a
// light set. SVG marks use style="" so the variables resolve inside the inline SVG.
const G = 'var(--pz-green)', B = 'var(--pz-blue)', A = 'var(--pz-amber)', R = 'var(--pz-red)', M = 'var(--pz-muted)';
export const BUCKET_C = { emerging: B, leadership: G, extended: A, fading: R, early_observation: M };
const stT = (st) => (GROUP_STATE[st] || {}).t || (st ? String(st).replace(/_/g, ' ') : 'Unmeasured');
export const toneC = (x) => (isNum(x) ? (x > 0 ? G : x < 0 ? R : M) : M);
export const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
export const bar = (x, c = G) => h('div', { class: 'bar' }, h('i', { style: { width: `${Math.max(0, Math.min(100, isNum(x) ? x : 0))}%`, background: c } }));
const pct = (x, d = 1) => sg(x, d, '%');

/** The prototype's line chart (plotSeries), as an SVG string: fixed scale, dashed neutral line, last point marked. */
export function plotSeries(series, { min = 0, max = 100, w = 540, h: hh = 150, labels = [], zero = 50, hollowLast = false } = {}) {
  const X = (i, n) => 38 + (i * (w - 58)) / Math.max(1, n - 1), Y = (val) => 10 + ((max - val) / (max - min)) * (hh - 35);
  let svg = `<svg viewBox="0 0 ${w} ${hh}" role="img" aria-label="Score history chart">`;
  for (let j = 0; j <= 4; j++) {
    const val = min + (j * (max - min)) / 4;
    svg += `<path d="M38 ${Y(val)}H${w - 20}" style="stroke:var(--pz-grid)" opacity=".35" stroke-dasharray="${val === zero ? '4 3' : '1 4'}"/><text x="31" y="${Y(val) + 4}" text-anchor="end" style="fill:${M}" font-size="10">${Math.round(val)}</text>`;
  }
  for (const sr of series) {
    const pts = sr.v.map((val, i) => (isNum(val) ? `${X(i, sr.v.length)},${Y(Math.max(min, Math.min(max, val)))}` : null)).filter(Boolean);
    svg += `<polyline points="${pts.join(' ')}" fill="none" style="stroke:${sr.c}" stroke-width="2.8" stroke-linejoin="round"/>`;
    const i = sr.v.length - 1;
    if (isNum(sr.v[i])) svg += `<circle cx="${X(i, sr.v.length)}" cy="${Y(sr.v[i])}" r="3.6" style="fill:${hollowLast ? 'var(--pz-panel)' : sr.c};stroke:${sr.c}" stroke-width="1.6"/>`;
  }
  labels.forEach((l, i) => { svg += `<text x="${X(i, labels.length)}" y="${hh - 4}" text-anchor="middle" style="fill:${M}" font-size="10">${esc(l)}</text>`; });
  return svg + '</svg>';
}

// ---------------------------------------------------------------- the tab
// The chart's Atlas map follows the published map through the same generation-aware follower as the Atlas tab
// (atlas-poll.js): no timer of its own, the status rides on app.js's existing /api/version tick, one request per
// published map, and a map that the latest status no longer names is withdrawn at once (fail closed).
// The chart's two replies (the Atlas status naming the daily snapshot, and the prepared workspace for it) are kept
// by rs-evidence.js, outside the Rotation views' shared cache, so an intraday publication never evicts them.
const RS = { atlas: null, chart: null, P: null, data: null, model: null, key: null };
const rsVisible = () => state.tab === 'rotation' && typeof document !== 'undefined' && document.visibilityState !== 'hidden';
const rsRender = () => { if (state.tab === 'rotation') redraw(); };
/** The chart's date: the day the dashboard's picker shows, so a newly picked day is checked at once, not after the
 *  whole day's scans have loaded (the chart reads only the published Atlas map and Rotation reply, never the day's
 *  scans). app.js puts the picker back on the loaded day if the pick fails. Null for today, as pickedDate(). The
 *  Leadership migration card keeps following the loaded day through pickedDate(), as before. */
function chartDate() {
  const date = dashboardDay();
  return !date || (state.meta && date >= state.meta.today_ist) ? null : date;
}
/** The day the dashboard's picker shows (today included), for display beside the chart's own session: the two dates
 *  are shown apart and never merged (Field, 14 Dec). The chart itself reads chartDate(). */
function dashboardDay() {
  const sel = typeof document !== 'undefined' ? document.getElementById('daySel') : null;
  const shown = sel && typeof sel.value === 'string' && sel.value.includes('|') ? sel.value : state.dayKey || '';
  return shown.split('|')[1] || null;
}
// A day picked on the dashboard redraws the chart straight away (after app.js has noted the pick and before its
// load), and the address takes the new day once it has loaded.
let pickedKey = null;
if (typeof document !== 'undefined') document.addEventListener('change', (e) => {
  if (!e.target || e.target.id !== 'daySel' || state.tab !== 'rotation') return;
  pickedKey = e.target.value;
  redraw();
});
const RS_EVIDENCE = createEvidence({ fetchJson: (url) => api(url), onChange: rsRender });
const RS_FOLLOW = createFollower({ getMap: () => api('/api/rotation/atlas'), show: (r) => { RS.atlas = r; RS_EVIDENCE.setMap(r && r.kind === 'map' ? r.map : null); rsRender(); }, active: rsVisible });
/** Called by app.js on every existing /api/version tick, beside the Atlas tab's own follower. */
export function relativeStrengthReadiness(st) { RS_FOLLOW.status(st); if (rsVisible()) RS_EVIDENCE.tick(); }
if (typeof document !== 'undefined') document.addEventListener('visibilitychange', () => { if (rsVisible()) { RS_FOLLOW.enter(); RS_EVIDENCE.tick(); } });
/** For checks: the chart's request counts and binding (read-only). */
export const relativeStrengthEvidence = () => RS_EVIDENCE.stats();

export function renderRotation(el, later) {
  const kept = focusIn(RS.chart && RS.chart.root);
  drawing = true;
  try { drawTab(el); } finally { drawing = false; }
  if (pickedKey && pickedKey === state.dayKey) { pickedKey = null; save(); }
  // app.js runs `later` once the new page is in place: keyboard focus inside the chart goes back where it was
  if (kept && Array.isArray(later)) later.push(() => refocus(kept));
}
// Keyboard focus across a redraw (Windows Chrome, 14 Dec): moving the chart into the new page takes focus off the
// focused point layer or field, so arrows and Enter stopped working after any redraw (an answer arriving, or the
// redraw that Enter itself asks for). The focused element is remembered and focused again once the page is in place,
// or its rebuilt twin (same tag, class and label), but only if nothing else has taken focus meanwhile.
function focusIn(root) {
  const a = typeof document !== 'undefined' ? document.activeElement : null;
  if (!root || !a || !root.contains(a)) return null;
  const tag = String(a.tagName || '').toLowerCase();
  return { node: a, tag, cls: a.getAttribute('class') || '', text: tag === 'input' ? '' : String(a.textContent || '').trim() };
}
function refocus(k) {
  const root = RS.chart && RS.chart.root, now = document.activeElement;
  if (!root || !root.isConnected || (now && now !== document.body && now !== k.node)) return;
  const twin = (x) => (x.getAttribute('class') || '') === k.cls && (k.tag === 'input' || String(x.textContent || '').trim() === k.text);
  const n = k.node.isConnected && root.contains(k.node) ? k.node : [...root.querySelectorAll(k.tag)].find(twin);
  if (n && n !== now && typeof n.focus === 'function') { try { n.focus({ preventScroll: true }); } catch (e) { /* not focusable */ } }
}
function drawTab(el) {
  listen();
  // The workspace (rs-desk.js, rotation-desk.css) follows the dashboard's dark or light theme, and so does the
  // Leadership migration card: rsx-rail-themed maps its colours onto the theme in CSS only (its markup is unchanged)
  el.classList.add('pz', 'rsx-host', 'rsx-rail-themed');
  const page = h('div', { class: 'pz-page' }), demo = h('div', { class: 'panel pz-demo' });
  page.append(demo);
  el.append(page);
  const entering = !RS.chart || !RS.chart.root.isConnected;
  if (!RS.chart) RS.chart = createDesk({ openStock: (sym, V) => V.openStock(sym), openChart: rotationChart, dashboardDay });
  const rail = railBlock();
  demo.append(h('div', { class: 'row orb-brand' }, h('div', {}, h('strong', { text: 'Market Pulse' }), ' ', h('span', { class: 'muted', text: ' / ' }), h('strong', { class: 'blue', text: 'Relative Strength' }))),
    h('div', { class: 'two orb-workspace' }, RS.chart.root, rail.node));
  RS.chart.update(chartView(rail.groups));
  if (entering) { RS_FOLLOW.enter(); RS_EVIDENCE.tick(); RS.chart.attached(); }
}

// ---------------------------------------------------------------- the chart's inputs and actions
/** Everything the chart draws, from the Atlas map and the one workspace reply bound to the same daily snapshot. */
export function chartView(railGroups = null) {
  const r = rvState(), atlas = RS.atlas, picked = chartDate(), ev = RS_EVIDENCE.view();
  const g = gate({ atlas, picked, newest: newestDay(), ev });
  let model = null;
  if (g.state === 'ready') {
    if (RS.P !== atlas.map || RS.data !== ev.ws.data || RS.key !== g.key) { RS.P = atlas.map; RS.data = ev.ws.data; RS.key = g.key; RS.model = build(atlas.map, ev.ws.data); }
    model = RS.model;
  } else { RS.model = null; RS.P = null; RS.data = null; RS.key = null; }
  const sc = r.sc === 'stocks' ? 'stocks' : 'sectors', hz = r.hz === 5 ? 5 : 20;
  const parentOf = (id) => (railGroups || []).find((x) => x.id === id)?.parent_id || null;
  // the shared group: a sector or an industry chosen on the card or on the chart
  const groupId = r.sel || null;
  let groupLabel = groupId, group = null, focusRec = null;
  if (model && groupId) {
    groupLabel = model.byId.get('sector:' + groupId)?.name || model.stocks.find((x) => x.industry === groupId)?.industryName || groupLabel;
    if (sc === 'stocks') group = members(model, groupId);
  }
  if (model) {
    if (sc === 'stocks' && r.sym) focusRec = model.byId.get('stock:' + r.sym) || null;
    if (sc === 'sectors' && groupId) focusRec = model.byId.get('sector:' + (groupId.startsWith('industry:') ? parentOf(groupId) : groupId)) || null;
  }
  return {
    gate: g, model, scope: sc, horizon: hz, groupId: sc === 'stocks' ? groupId : null, groupLabel, group,
    focus: focusRec ? focusRec.id : null, focusRec, match: r.match || '', query: r.query || '',
    layout: r.lay === 'a' ? 'a' : 'b', sort: cleanSort(r.sort), pins: r.pins[sc], allPins: r.pins, refId: r.ref[sc], full: !!r.full,
    setLayout: (v2) => set({ lay: v2 === 'a' ? 'a' : 'b' }),
    setSort: (k) => set({ sort: nextSort(cleanSort(r.sort), k) }),
    setRange: (on) => set({ full: !!on }),
    togglePin: (id) => {
      const list = togglePin(r.pins[sc], id), ref = list.includes(r.ref[sc]) ? r.ref[sc] : null;
      set({ pins: { ...r.pins, [sc]: list }, ref: { ...r.ref, [sc]: ref } });
    },
    setRef: (id) => { if (r.pins[sc].includes(id)) set({ ref: { ...r.ref, [sc]: id } }); },
    clearPins: () => set({ pins: { ...r.pins, [sc]: [] }, ref: { ...r.ref, [sc]: null } }),
    setScope: (v2) => set({ sc: v2 }),
    setHorizon: (v2) => set({ hz: v2 }),
    pick: (p) => {
      if (!p) { if (sc === 'stocks' ? r.sym : r.sel) set(sc === 'stocks' ? { sym: null } : { sel: null }); return; }
      if (p.kind === 'sector') set({ sel: r.sel === p.id ? null : p.id });
      else set({ sym: r.sym === p.id ? null : p.id });
    },
    clear: () => set(sc === 'stocks' && r.sym ? { sym: null } : { sel: null }),
    clearGroup: () => set({ sel: null }),
    showGroup: (id) => set(groupFocus(id)),
    openStock: (sym) => rotationStock(sym, { row: { session: model.session } }),
    jump: g.mismatch ? jumpTo(g.freeze.session) : null,
    type: (text) => { r.query = text; },
    find: (text) => {
      const t = String(text || '').trim();
      if (!t || !model) return;
      const sym = t.toUpperCase().replace(/^NSE:/, '');
      if (model.byId.has('stock:' + sym)) { set({ sc: 'stocks', sym, query: '', match: '' }); return; }
      const sec = model.sectors.find((x) => x.name.toLowerCase() === t.toLowerCase() || x.id === t || x.id === sectorId(t));
      if (sec) { set({ sel: sec.id, query: '', match: '' }); return; }
      const part = model.stocks.filter((x) => !x.why && x.id.includes(sym));
      if (part.length) { set({ sc: 'stocks', match: sym, query: t }); return; }
      toast(`Nothing on this reading is named “${t}”.`);
    },
  };
}

/** A stock's chart in a new tab, as its chart mark opens it (perf.js mpChartMark): /chart, 3 minutes, live. */
function rotationChart(sym) {
  if (window.mpChartMark?.open?.(sym)) return true;
  toast(`No chart is available for ${sym} right now.`);
  return false;
}
/** The newest stored dashboard day (demo data aside), or null. */
function newestDay() {
  let best = null;
  for (const x of (state.meta && state.meta.days) || []) if (x.dataset !== 'demo' && x.date && (!best || x.date > best)) best = x.date;
  return best;
}
/** An explicit jump to the freeze's own day through the dashboard's day picker (its normal change handler loads the
 *  day), or null when no stored day matches. It moves the dashboard date only, never the card's clock. */
function jumpTo(session) {
  const day = ((state.meta && state.meta.days) || []).find((x) => x.dataset !== 'demo' && x.date === session);
  const sel = typeof document !== 'undefined' ? document.getElementById('daySel') : null;
  if (!day || !sel) return null;
  const key = `${day.dataset}|${day.date}`;
  return { session, go: () => { sel.value = key; if (sel.value === key) sel.dispatchEvent(new Event('change', { bubbles: true })); } };
}

/** Stocks with a group in focus; a focused stock outside that group is cleared (it would no longer be shown as a
 *  member). With no drawn reading, membership cannot be checked, so the stock is cleared too. */
function groupFocus(id) {
  const r = rvState(), keep = r.sym && RS.model ? members(RS.model, id).has(r.sym) : false;
  return { sc: 'stocks', sel: id, sym: keep ? r.sym : null };
}
/** Explore group → on the chart: Stocks, with that group's constituents in focus (the old explorer is retired). */
function explore(g) { set(groupFocus(g.id)); }

// ---------------------------------------------------------------- the Leadership migration card, on its own clock
let railRetry = null;
function railBlock() {
  const r = rvState(), url = `/api/rotation/workspace?${q(r.clk)}`, ws = load(url);
  const box = (...kids) => h('aside', { class: 'panel orb-rail' }, h('div', { class: 'row orb-panel-heading' }, h('h3', { style: 'margin:0', text: 'Leadership migration' })), railControls(null, null), ...kids);
  if (ws.error) {
    // not published yet (start-up, or waiting for the morning's data): ask again every 5 seconds until it is
    if (!railRetry) railRetry = setTimeout(() => { railRetry = null; if (cache.get(url)?.error) cache.delete(url); if (state.tab === 'rotation') hooks.render(); }, 5000);
    return { groups: null, node: box(h('p', { class: 'small muted', role: 'status', text: ws.error.status === 503 ? 'The rotation engine has not published yet. It publishes a few seconds after start-up, once NSE end-of-day data is loaded (and, on a market day, after the Kite sign-in). This card updates by itself.' : `Rotation could not be loaded: ${ws.error.message}` }),
      h('button', { type: 'button', onclick: () => { cache.delete(url); hooks.render(); } }, 'Try again')) };
  }
  if (!ws.data) return { groups: null, node: box(h('p', { class: 'orb-loading', role: 'status', text: 'Loading the rotation workspace…' })) };
  const d = ws.data, w = d.workspace, groups = w.groups[r.lvl] || [];
  const sel = groups.find((x) => x.id === r.sel);
  return { groups: w.groups.industry, node: migrationPanel(groups, sel, w, railControls(d, w)) };
}
/** The card's own controls (they used to sit on the retired radar and the old tab bar): level, clock, quadrant filter. */
function railControls(d, w) {
  const r = rvState(), filter = r.orbFilter || 'all', row = w?.row, c = d?.clock || {};
  const when = !row ? '' : row.provisional ? `Intraday ${dShort(row.session)} to ${tShort(c.as_of || d.meta?.as_of) || '–'} IST · provisional` : `Completed session ${dShort(row.session)}`;
  const notes = [];
  if (c.reason) notes.push(c.reason);
  if (d?.requested_date && d.session !== d.requested_date) notes.push(`No session on ${dShort(d.requested_date)}: showing the newest session before it, ${dShort(d.session)}.`);
  return h('div', { class: 'orb-rail-controls' },
    h('div', { class: 'row' },
      h('select', { 'aria-label': 'Leadership migration level', onchange: (e) => set({ lvl: e.target.value, sel: null, orbFilter: 'all', orbSearch: '' }) },
        h('option', { value: 'sector', selected: r.lvl === 'sector', text: 'Sectors' }),
        h('option', { value: 'industry', selected: r.lvl === 'industry', text: 'Industries' })),
      h('select', { 'aria-label': 'Leadership migration clock', title: CLOCKS.find((x) => x.v === r.clk)?.title, onchange: (e) => set({ clk: e.target.value }) },
        ...CLOCKS.map((x) => h('option', { value: x.v, selected: x.v === r.clk, text: `Clock: ${x.t}` })))),
    when ? h('small', { class: 'orb-rail-clock', text: when }) : null,
    ...notes.map((t) => h('small', { class: 'orb-rail-note', text: t })),
    h('div', { class: 'orb-filters', role: 'group', 'aria-label': 'Quadrant filter', title: 'Card colours and this filter: RS20 against relative acceleration (RS5 − RS20 / 4), as before. The chart uses different axes.' },
      ...[['all', 'All', M], ...ORB_QUADS].map(([id, label, col]) =>
        h('button', { type: 'button', 'aria-pressed': String(filter === id), style: { '--orb-q': col }, onclick: () => set({ orbFilter: id, sel: null }) }, h('i', {}), label))));
}

const ORB_QUADS = [
  ['improving','Improving',B], ['leading','Leading',G], ['weakening','Weakening',A], ['lagging','Lagging',R]
];
function orbitalQuadrant(g) {
  if (g.thin || !isNum(g.x) || !isNum(g.y)) return 'unmeasured';
  return g.x >= 0 ? (g.y >= 0 ? 'leading' : 'weakening') : (g.y >= 0 ? 'improving' : 'lagging');
}
function orbitalColour(g) { return ORB_QUADS.find(x => x[0] === orbitalQuadrant(g))?.[2] || M; }
/** The Leadership migration card, unchanged (design, ranking, search, hover, drivers, stock links); `controls` are
 *  its level, clock and quadrant filter, which used to live on the retired radar and tab bar. */
function migrationPanel(groups, sel, w, controls = null) {
  const r = rvState(), filter = r.orbFilter || 'all';
  const ranked = [...groups].filter(g => filter==='all' || orbitalQuadrant(g)===filter).sort((a,b)=>(a.thin-b.thin)||((b.E??-1)-(a.E??-1))||a.name.localeCompare(b.name));
  const states = [['emerging','Emerging / igniting'],['accelerating','Accelerating'],['established','Established leadership'],['neutral','Neutral'],['weakening','Weakening'],['dormant','Dormant'],['insufficient_data','Insufficient data']];
  const list = h('div',{class:'pz-ranked orb-rail-list'});
  const count = h('span',{class:'orb-kicker',text:`${ranked.length} groups`});
  const eq = g => h('div',{class:'orb-eq'}, ...[['M',g.M,B,'Momentum'],['E',g.E,G,'Emergence'],['P',g.P,'#785a96','Participation']].map(([k,n,c,label]) =>
    h('span',{title:label},h('i',{class:'orb-eq-track'},isNum(n)?h('i',{style:{height:`${Math.min(100,Math.max(0,n))}%`,background:c}}):null),h('small',{text:k}),h('b',{text:nf(n)}))));
  const expanded = g => {
    const entry=load(`/api/rotation/group/${encodeURIComponent(g.id)}?${q(r.clk)}`);
    const leaders=entry.data?.group?.members?.filter(m=>m.valid && isNum(m.contribution) && m.contribution>0).slice().sort((a,b)=>b.contribution-a.contribution).slice(0,3);
    return h('div',{class:'orb-drivers'},
      h('div',{class:'row'},h('strong',{text:'Positive constituent drivers'}),h('small',{text:'Contribution · pp'})),
      ...(leaders ? (leaders.length ? leaders.map(m=>h('div',{class:'row orb-driver'},h('button',{type:'button',onclick:()=>rotationStock(m.symbol,w),title:`Open ${m.symbol} stock card`},m.symbol),h('b',{text:sg(m.contribution,3)}))) : [h('small',{text:'No measured positive contributor.'})]) : [h('small',{role:'status',text:entry.error?'Constituents unavailable':'Loading constituents…'})]),
      h('button',{type:'button',onclick:()=>explore(g,w)},'Explore group →'));
  };
  const fill = query => {
    const matches=ranked.filter(g=>g.name.toLowerCase().includes(query));
    count.textContent=`${matches.length} groups`;
    const known=new Set(states.map(x=>x[0]));
    const bins=[...states,['other','Other / unmeasured']];
    list.replaceChildren(...bins.flatMap(([id,label])=>{
      const items=matches.filter(g=>id==='other'?!known.has(g.state):g.state===id);
      if (!items.length) return [];
      return [h('section',{class:'orb-rail-section'},h('div',{class:'orb-group-label'},h('span',{text:label}),h('span',{text:String(items.length)})),...items.map(g=>{
        const c=orbitalColour(g), selected=g===sel;
        const button=h('button',{type:'button',class:'orb-sector', 'data-rail-group':g.id,'aria-pressed':String(selected),style:{'--orb-q':c},onclick:()=>set({sel:selected?null:g.id})},
          h('div',{class:'row'},h('strong',{},h('i',{class:'orb-dot'}),g.name),h('small',{class:'orb-state',text:stT(g.state)})),
          h('div',{class:'orb-sector-metrics'},eq(g),h('span',{},h('small',{text:'RS5'}),h('b',{style:{color:toneC(g.rs5)},text:pct(g.rs5)})),h('span',{},h('small',{text:'RS20'}),h('b',{style:{color:toneC(g.x)},text:pct(g.x)}))),
          h('div',{class:'row orb-breadth'},h('span',{text:`Breadth ${nf(g.breadth,0,'%')}`}),h('b',{style:{color:toneC(g.breadth_change_5)},text:isNum(g.breadth_change_5)?sg(g.breadth_change_5,0,' pp / 5D'):'–'})),
          bar(g.breadth,c));
        const hover=on=>{button.classList.toggle('orb-hover',on);for(const mark of button.closest('.orb-workspace')?.querySelectorAll('[data-group]')||[])if(mark.dataset.group===g.id)mark.classList.toggle('orb-hover',on);};
        button.addEventListener('pointerenter',()=>hover(true));button.addEventListener('pointerleave',()=>hover(false));
        return h('div',{class:'orb-sector-wrap'},button,selected?expanded(g):null);
      }))];
    }));
    if(!matches.length) list.append(h('p',{role:'status',text:'No matching groups.'}));
  };
  const search=h('input',{type:'search',placeholder:'Find a group…','aria-label':'Search sectors or industries',value:r.orbSearch||'',oninput:e=>{r.orbSearch=e.target.value;fill(r.orbSearch.trim().toLowerCase());}});
  fill((r.orbSearch||'').trim().toLowerCase());
  return h('aside',{class:'panel orb-rail'},h('div',{class:'row orb-panel-heading'},h('h3',{style:'margin:0',text:'Leadership migration'}),count),controls,search,list);
}

// ---------------------------------------------------------------- stock card
// A historical selection must never silently open today's stock card.
function rotationStock(sym,w) {
  const day=w.row.session, current=state.dayKey?.split('|')[1];
  if (day===current || (!current && day===state.meta?.today_ist)) { openStock(sym); return; }
  const days=(state.meta?.days || []).filter(x=>x.date===day);
  const item=days.find(x=>x.dataset===state.dayKey?.split('|')[0]) || days[0];
  if (!item) { toast(`No stored dashboard session for ${day}; stock card not opened.`); return; }
  const url=new URL(linkTo('stock',{sym,day:`${item.dataset}|${item.date}`}),location.href);
  const [tab,query='']=url.hash.slice(1).split('?'), params=new URLSearchParams(query);
  for (const k of ['at','w','p','live']) params.delete(k);
  url.hash=tab+'?'+params.toString();
  const win=window.open(url.href,'_blank'); if(win)try{win.opener=null;}catch{}
}
