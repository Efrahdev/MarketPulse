// Rotation: one workspace, three views (Market & radar · Sector & industry · Candidates) and a Model & data drawer.
// The look is the handover prototype's (market_pulse_rotation_handover.html, 8 Dec 2026, Arhaan: "100% fidelity"):
// its panels, metric tiles, buttons, phase-space radar, group rows, bucket columns and stock buttons, in rotation.css
// under .pz with a dark and a light set. Only the breadth propagation strip keeps its own (earlier) design.
//
// Everything here reads one published generation of the rotation engine (/api/rotation/workspace, built and cached
// on the server from the snapshot in memory: no request recalculates a score). The page follows the dashboard's
// date picker: a past day shows that session's completed reading (point in time); today follows the clock
// (Auto: today's intraday reading until the day's completed snapshot supersedes it). Every stock click opens the
// canonical stock card in a new browser tab (openStock), so this tab keeps its view, selection and scroll.
import { state, store, hooks, api, openStock, toast, h, v, mixc, isNum, icon, ICON, RD, RA, winPicks } from './core.js';
import { linkTo } from './links.js';
import { rotationQuery } from './stockfilters.js';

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
  eligible: 'Eligible and valid today', not_eligible: 'Not eligible, in the F&O ban or invalid data today',
  confidence: 'Confidence ≥ 80', not_confidence: 'Confidence below 80',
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
const VIEWS = [{ v: 'radar', t: 'Market & radar' }, { v: 'explorer', t: 'Sector & industry' }, { v: 'candidates', t: 'Candidates' }];
const CLOCKS = [{ v: 'auto', t: 'Auto', title: 'Today’s intraday reading until the day’s completed snapshot supersedes it' },
  { v: 'daily', t: 'Completed', title: 'Completed sessions only (the swing view)' },
  { v: 'intraday', t: 'Intraday', title: 'Today’s provisional reading (completed 15-minute slots)' }];

// ---------------------------------------------------------------- formatting
const MINUS = '−';
export const sg = (x, d = 1, unit = '') => { if (!isNum(x)) return '–'; const r = Number(x.toFixed(d)); return (r > 0 ? '+' : r < 0 ? MINUS : '') + Math.abs(r).toFixed(d) + unit; };
export const nf = (x, d = 0, unit = '') => { if (!isNum(x)) return '–'; const r = Number(x.toFixed(d)); return (r === 0 ? Math.abs(r) : r).toFixed(d).replace('-', MINUS) + unit; };
const dch = (now, pre, d = 0) => (isNum(now) && isNum(pre) ? now - pre : null);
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
const RV0 = { view: 'radar', lvl: 'sector', sel: null, sec: null, ind: '', clk: 'auto', rsort: { k: 'E', d: -1 }, exp: [], showAll: false, sym: null, drawer: false };
export function rvState() {
  if (!state.rv) state.rv = { ...RV0, ...store.get('rv', {}), drawer: false, sym: null };
  return state.rv;
}
function save() {
  const r = rvState();
  store.set('rv', { view: r.view, lvl: r.lvl, sel: r.sel, sec: r.sec, ind: r.ind, clk: r.clk, rsort: r.rsort });
  // the address carries the view, so reload, Back and a copied link land on the same place
  try { history.replaceState(null, '', linkTo('rotation', { v: r.view, lvl: r.lvl, g: r.sel || '', sec: r.view === 'explorer' ? r.sec || '' : '', ind: r.view === 'explorer' ? r.ind || '' : '', clk: r.clk !== 'auto' ? r.clk : '', sym: r.sym || '' })); } catch (e) { /* sandboxed */ }
}
/** links.js applyRoute: '#rotation?v=candidates&g=sector:healthcare&lvl=industry&clk=daily&sym=BHEL'. */
export function routeRotation(q) {
  const r = rvState();
  if (VIEWS.some((x) => x.v === q.get('v'))) r.view = q.get('v');
  if (q.get('lvl') === 'sector' || q.get('lvl') === 'industry') r.lvl = q.get('lvl');
  if (q.get('g')) r.sel = q.get('g');
  if (q.get('sec')) r.sec = q.get('sec');
  if (q.get('ind') != null) r.ind = q.get('ind');
  if (CLOCKS.some((x) => x.v === q.get('clk'))) r.clk = q.get('clk');
  if (q.get('sym')) { r.sym = q.get('sym').toUpperCase(); if (!q.get('v')) r.view = 'candidates'; }
}
const set = (patch) => { Object.assign(rvState(), patch); save(); hooks.render(); };

/** The date the dashboard's picker shows, or null for today (today follows the clock). */
export function pickedDate() {
  const key = state.dayKey || '', date = key.split('|')[1] || null;
  return !date || (state.meta && date >= state.meta.today_ist) ? null : date;
}
const q = (clk) => { const d = pickedDate(); return `clock=${clk}${d ? '&date=' + d : ''}`; };

const cache = new Map();   // url -> { data } | { error } | { loading: Promise }
let generation = null, source = null, retryTimer = null, sectorRetryTimer = null;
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
const STATE_C = { accelerating: G, established: G, emerging: B, weakening: A, dormant: R, neutral: M, insufficient_data: M };
export const BUCKET_C = { emerging: B, leadership: G, extended: A, fading: R, early_observation: M };
const REGIME_C = { 'Broad advance': G, 'Narrow advance': A, Mixed: M, 'Broad decline': R };
const stC = (st) => STATE_C[st] || M;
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
export function renderRotation(el) {
  const r = rvState();
  listen();
  const wsUrl = `/api/rotation/workspace?${q(r.clk)}`;
  const ws = load(wsUrl);
  el.classList.add('pz');
  const page = h('div', { class: 'pz-page' });
  el.append(page);
  const demo = h('div', { class: 'panel pz-demo' });
  page.append(demo);
  if (ws.error) {
    // not published yet (start-up, or waiting for the morning's data): ask again every 5 seconds until it is
    if (!retryTimer) retryTimer = setTimeout(() => { retryTimer = null; if (cache.get(wsUrl)?.error) cache.delete(wsUrl); if (state.tab === 'rotation') hooks.render(); }, 5000);
    demo.append(topRow(null), h('h3', { text: ws.error.status === 503 ? 'The rotation engine has not published yet' : 'Rotation could not be loaded' }),
      h('p', { class: 'muted', text: ws.error.status === 503 ? 'It publishes a few seconds after start-up, once NSE end-of-day data is loaded (and, on a market day, after the Kite sign-in). This page updates by itself.' : ws.error.message }),
      ws.error.data?.status?.detail ? h('p', { class: 'small muted', text: ws.error.data.status.detail }) : null,
      h('div', { class: 'controls' }, h('button', { type: 'button', onclick: () => { cache.delete(wsUrl); hooks.render(); } }, 'Try again')));
    return;
  }
  if (!ws.data) { demo.append(topRow(null), h('p', { class: 'muted', role: 'status', text: 'Loading the rotation workspace…' })); return; }
  const d = ws.data, w = d.workspace;
  demo.append(topRow(w), tabsRow(w), infoRow(d, w), ...warnings(d, w));
  if (r.drawer) demo.append(drawer(d, w));
  if (r.view === 'radar') marketView(demo, d, w);
  else if (r.view === 'explorer') sectorsView(demo, d, w);
  else candidatesView(demo, d, w);
}

function topRow(w) {
  const prov = w && w.row.provisional;
  return h('div', { class: 'row' }, h('div', {}, h('strong', { text: 'Market Pulse' }), ' ', h('span', { class: 'muted', text: ' / ' }), h('strong', { class: 'blue', text: 'Rotation' })),
    w ? h('span', { class: 'tag' + (prov ? '' : ' done'), text: prov ? 'PROVISIONAL · INTRADAY' : 'COMPLETED SESSION' }) : null);
}
const shortlistNow = (w) => {
  const c = w.candidates, live = c.live ? c.live.live : null;
  return live ? live.filter((m) => !['removed', 'pending'].includes(m.status)).map((m) => m.symbol) : c.shortlist;
};
function tabsRow(w) {
  const r = rvState();
  const n = shortlistNow(w).length;
  const names = { radar: '1. Market & radar', explorer: '2. Sector & industry', candidates: '3. Candidates' };
  return h('div', { class: 'tabs pz-tabs', role: 'group', 'aria-label': 'Rotation views' },
    ...VIEWS.map((x) => h('button', { type: 'button', 'aria-pressed': String(r.view === x.v), onclick: () => set({ view: x.v }) }, names[x.v], x.v === 'candidates' ? h('span', { text: ' ' + n }) : null)),
    h('span', { class: 'grow' }),
    h('select', { 'aria-label': 'Clock', title: CLOCKS.find((x) => x.v === r.clk)?.title, onchange: (e) => set({ clk: e.target.value }) },
      ...CLOCKS.map((x) => h('option', { value: x.v, selected: x.v === r.clk, text: `Clock: ${x.t}` }))),
    h('button', { type: 'button', 'aria-pressed': String(!!r.drawer), onclick: () => set({ drawer: !r.drawer }) }, 'Model & data'));
}
function infoRow(d, w) {
  const row = w.row, c = d.clock || {}, snap = w.snapshot || {};
  const day = new Date(row.session + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
  const left = row.provisional ? `Intraday reading ${day} to ${tShort(c.as_of || d.meta?.as_of) || '–'} IST · provisional` : `Completed session ${day}`;
  return h('div', { class: 'row small muted pz-info' },
    h('span', { text: `${left} · equal-weight tracked universe · pre-market = ${dShort(row.pre_session)} close` }),
    h('span', { text: `${snap.snapshot_id ? `Snapshot ${snap.snapshot_id}${snap.replayed ? ' (replayed)' : ''}` : 'Snapshot not stored'} · Model ${w.versions.model}` }));
}
function warnings(d, w) {
  const c = d.clock || {}, row = w.row, out = [];
  if (c.reason) out.push(c.reason);
  if (row.provisional && w.impulse && w.impulse.status !== 'ok') out.push('Rotation Impulse: ' + (w.impulse.detail || w.impulse.status));
  for (const n of w.notes || []) out.push(n);
  if (d.requested_date && d.session !== d.requested_date) out.push(`No session on ${dShort(d.requested_date)}: showing the newest session before it, ${dShort(d.session)}.`);
  return out.map((t) => h('div', { class: 'callout warn small', text: t }));
}

// ---------------------------------------------------------------- 1 · Market & radar
function marketView(el, d, w) {
  const r = rvState(), m = w.market, rg = m.regime || {}, pre = m.regime_pre || {}, ret = rg.return_20_pct || {};
  const groups = w.groups[r.lvl];
  let sel = groups.find((g) => g.id === r.sel);
  if (!sel) sel = [...groups].filter((g) => !g.thin && isNum(g.E)).sort((a, b) => b.E - a.E)[0] || groups[0];
  const metric = (label, val, c, sub, big) => h('div', { class: 'metric' }, h('span', { class: 'label', text: label }), h('b', { style: { color: c || null, fontSize: big ? '24px' : null }, text: val }), h('small', { text: sub }));
  el.append(h('div', { class: 'pz-view' }, h('h3', { text: 'Where is leadership moving?' }),
    h('div', { class: 'grid' },
      metric('Market regime', rg.label || '–', REGIME_C[rg.label] || M, pre.label && pre.label !== rg.label ? `Was ${pre.label} at the previous close` : '20-session context · same as pre-market', true),
      metric('Absolute breadth', nf(rg.breadth_absolute_20_pct, 0, '%'), null, `Stocks with positive 20-session returns · pre-market ${nf(pre.breadth_absolute_20_pct, 0, '%')}`),
      metric('Equal-weight return · 20D', pct(ret.universe_equal_weight), toneC(ret.universe_equal_weight), `Absolute, not relative · Nifty 50 ${pct(ret.nifty_50)}`),
      metric('India VIX', nf(rg.india_vix, 1), null, `Volatility context only · 20D ${pct(rg.india_vix_change_20_pct)}`)),
    h('div', { class: 'two' }, radarPanel(groups, sel, w), migrationPanel(groups, sel, w)),
    rankingPanel(groups, sel, w),
    h('div', { class: 'callout' }, h('strong', { text: 'Read the market in one sentence. ' }), marketSentence(w)),
    breadthStrip(w)));
}

function radarPanel(groups, sel, w) {
  const r = rvState(), range = w.radar.ranges[r.lvl];
  const box = h('div', { class: 'pz-radar' });
  const svg = radarSvg(groups, sel, range);
  box.innerHTML = svg.html;
  box.querySelectorAll('[data-group]').forEach((g) => {
    const pick = () => set({ sel: g.dataset.group });
    g.addEventListener('click', pick);
    g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
  });
  const notes = [];
  if (svg.hidden) notes.push(`${svg.hidden} thin or unmeasured group${svg.hidden === 1 ? ' is' : 's are'} not plotted.`);
  if (svg.pinned) notes.push(`${svg.pinned} outside the axes ${svg.pinned === 1 ? 'is' : 'are'} pinned to the edge (triangle).`);
  return h('div', { class: 'panel' },
    h('div', { class: 'row' }, h('h3', { style: 'margin:0', text: r.lvl === 'sector' ? 'Sector phase space' : 'Industry phase space' }),
      h('select', { 'aria-label': 'Radar level', onchange: (e) => set({ lvl: e.target.value, sel: null }) },
        h('option', { value: 'sector', selected: r.lvl === 'sector', text: 'Sectors' }), h('option', { value: 'industry', selected: r.lvl === 'industry', text: 'Industries' }))),
    h('p', { class: 'small muted', text: 'X = RS 20D · Y = recent relative acceleration (A = RS5 − RS20 / 4) · circle area = effective positive contributors · arrows = latest movement' }),
    box,
    h('p', { class: 'small muted', text: `Select a marker or ${r.lvl}. The same entity is highlighted in the ranked companion view. Axes fixed from the ${range.sessions} completed sessions ${dShort(range.from)} – ${dShort(range.to)}; they do not move while the session trades. ${notes.join(' ')}` }));
}

/** The phase-space map, drawn exactly as the prototype draws it, on the engine's fixed axes. */
function radarSvg(list, selG, range) {
  const rx = range.x, ry = range.y;
  const X = (x) => 55 + ((x + rx) / (2 * rx)) * 490, Y = (y) => 25 + ((ry - y) / (2 * ry)) * 286;
  const clampXY = (x, y) => { const px = X(x), py = Y(y); return [Math.min(Math.max(px, 61), 539), Math.min(Math.max(py, 31), 305), px < 55 || px > 545 || py < 25 || py > 311]; };
  const tk = (v0) => (Math.abs(v0) >= 10 || Number.isInteger(v0) ? String(Math.round(v0)) : v0.toFixed(1)).replace('-', '−');
  let s0 = '<svg viewBox="0 0 600 365" role="group" aria-label="Rotation phase space"><defs><marker id="pzarr" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6" style="fill:var(--pz-arrow)"/></marker></defs>';
  [[55, 25, B], [300, 25, G], [55, 168, R], [300, 168, A]].forEach(([x, y, c]) => { s0 += `<rect x="${x}" y="${y}" width="245" height="143" style="fill:${c}" opacity=".07"/>`; });
  // gridlines at round values inside the fixed range (about two each side of zero), as in the prototype
  const nice = (span) => { const raw = span / 2.2, p10 = 10 ** Math.floor(Math.log10(raw)); return [1, 2, 2.5, 5, 10].map((m0) => m0 * p10).find((st) => st >= raw) || 10 * p10; };
  const tks = (lim) => { const st = nice(lim), out = []; for (let k = -Math.floor(lim / st + 1e-9); k <= Math.floor(lim / st + 1e-9); k++) out.push(+(k * st).toFixed(4)); return out; };
  tks(rx).forEach((v0) => { s0 += `<path d="M${X(v0)} 25V311" style="stroke:var(--pz-grid)" opacity="${v0 === 0 ? 0.8 : 0.35}" stroke-dasharray="3 4"/><text x="${X(v0)}" y="328" style="fill:${M}" font-size="11" text-anchor="middle">${tk(v0)}</text>`; });
  tks(ry).forEach((v0) => { s0 += `<path d="M55 ${Y(v0)}H545" style="stroke:var(--pz-grid)" opacity="${v0 === 0 ? 0.8 : 0.35}" stroke-dasharray="3 4"/><text x="46" y="${Y(v0) + 4}" style="fill:${M}" font-size="11" text-anchor="end">${tk(v0)}</text>`; });
  [[64, 41, 'IMPROVING', B], [535, 41, 'LEADING', G], [64, 301, 'LAGGING', R], [535, 301, 'WEAKENING', A]].forEach(([x, y, t, c]) => { s0 += `<text x="${x}" y="${y}" style="fill:${c}" font-size="11" font-weight="700" text-anchor="${x > 300 ? 'end' : 'start'}">${t}</text>`; });
  const vis = list.filter((g) => !g.thin && isNum(g.x) && isNum(g.y));
  const hidden = list.length - vis.length;
  let pinned = 0;
  // selected group's trail: previous completed sessions, then now
  if (selG && vis.includes(selG)) {
    const c = stC(selG.state);
    const pts = [...(selG.trail || []).filter(Boolean).map((p) => clampXY(p[1], p[2])), clampXY(selG.x, selG.y)];
    if (pts.length > 1) {
      s0 += `<polyline points="${pts.map((p) => `${p[0]},${p[1]}`).join(' ')}" style="stroke:${c}" stroke-width="1.7" stroke-dasharray="4 3" fill="none" opacity=".8" marker-end="url(#pzarr)"/>`;
      pts.slice(0, -1).forEach((p) => { s0 += `<circle cx="${p[0]}" cy="${p[1]}" r="2.4" style="fill:${c}" opacity=".5"/>`; });
    }
  }
  // bigger circles first, so small ones stay clickable; the selected one last
  const order = [...vis].sort((a, b) => (a === selG) - (b === selG) || (b.n_eff ?? 0) - (a.n_eff ?? 0));
  const placed = [];
  const labelAt = (x, y, rad, text, on) => {
    const wd = Math.min(170, 5.9 * text.length + 4), right = x <= 455;
    const tries = right ? [[x + rad + 6, y - 5, 'start'], [x - rad - 6, y - 5, 'end'], [x - wd / 2, y - rad - 6, 'start'], [x - wd / 2, y + rad + 14, 'start']]
      : [[x - rad - 6, y - 5, 'end'], [x + rad + 6, y - 5, 'start'], [x - wd / 2, y - rad - 6, 'start'], [x - wd / 2, y + rad + 14, 'start']];
    for (const [tx, ty, anc] of tries) {
      const x0 = anc === 'end' ? tx - wd : tx, bx = [x0, ty - 11, x0 + wd, ty + 3];
      if (bx[0] < 56 || bx[2] > 598 || bx[1] < 24 || bx[3] > 314) continue;
      if (!on && placed.some((b) => !(bx[2] < b[0] || bx[0] > b[2] || bx[3] < b[1] || bx[1] > b[3]))) continue;
      placed.push(bx);
      return `<text x="${tx}" y="${ty}" style="fill:var(--pz-text)" text-anchor="${anc}" font-size="10.5" font-weight="${on ? 700 : 450}">${esc(text.length > 28 ? text.slice(0, 27) + '…' : text)}</text>`;
    }
    return '';
  };
  // label the selection first so it always wins its place
  const labels = new Map();
  for (const g of [selG, ...order.slice().reverse()].filter((g) => g && vis.includes(g))) {
    if (labels.has(g.id)) continue;
    const [x, y] = clampXY(g.x, g.y), rad = isNum(g.n_eff) && g.n_eff > 0 ? 3.4 * Math.sqrt(g.n_eff) : 3;
    labels.set(g.id, labelAt(x, y, rad, g.name, g === selG));
  }
  for (const g of order) {
    const c = stC(g.state), on = g === selG;
    const [x, y, out] = clampXY(g.x, g.y);
    const zero = !isNum(g.n_eff) || g.n_eff <= 0, rad = zero ? 3 : 3.4 * Math.sqrt(g.n_eff);
    if (out) pinned += 1;
    const tip0 = `${g.name} · ${stT(g.state)} · RS20 ${pct(g.x)} · RS5 ${pct(g.rs5)} · acceleration ${sg(g.y, 1)} pp · E ${nf(g.E)} · breadth ${nf(g.breadth, 0, '%')} · ${zero ? 'no' : nf(g.n_eff, 1)} effective positive contributors${out ? ' · outside the axes, pinned to the edge' : ''}`;
    s0 += `<g data-group="${esc(g.id)}" tabindex="0" role="button" aria-label="Select ${esc(g.name)}" style="cursor:pointer"><title>${esc(tip0)}</title><circle cx="${x}" cy="${y}" r="${Math.max(13, rad)}" fill="transparent"/>`;
    if (on) s0 += `<circle cx="${x}" cy="${y}" r="${rad + 4}" style="stroke:${c}" fill="none" stroke-width="1.5"/>`;
    s0 += zero ? `<circle cx="${x}" cy="${y}" r="3" fill="none" style="stroke:${c}" stroke-width="1.5"/>` : `<circle cx="${x}" cy="${y}" r="${rad}" style="fill:${c}" opacity=".87"/>`;
    if (out) {
      const ox = X(g.x) < 55 ? -1 : X(g.x) > 545 ? 1 : 0, oy = Y(g.y) < 25 ? -1 : Y(g.y) > 311 ? 1 : 0, a = Math.atan2(oy, ox), k = 6, bx = x + Math.cos(a) * (rad + 5), by = y + Math.sin(a) * (rad + 5);
      s0 += `<path d="M${bx + Math.cos(a) * k} ${by + Math.sin(a) * k}L${bx + Math.cos(a + 2.2) * k} ${by + Math.sin(a + 2.2) * k}L${bx + Math.cos(a - 2.2) * k} ${by + Math.sin(a - 2.2) * k}Z" style="fill:${c}"/>`;
    }
    s0 += (labels.get(g.id) || '') + '</g>';
  }
  s0 += `<text x="300" y="350" style="fill:${M}" font-size="12" text-anchor="middle">20-session relative log return (%) →</text><text transform="translate(13 168) rotate(-90)" style="fill:${M}" font-size="11" text-anchor="middle">Relative acceleration (pp) →</text></svg>`;
  return { html: s0, hidden, pinned };
}

/** The full ranking (sectors or industries, as the radar): every measure in one sortable table. */
const RANK_COLS = [
  { k: 'E', t: 'E', title: 'Emergence, 0–100 (change since the pre-market reading)', get: (g) => g.E },
  { k: 'M', t: 'M', title: 'Momentum, 0–100 (change since pre-market)', get: (g) => g.M },
  { k: 'P', t: 'P', title: 'Participation, 0–100', get: (g) => g.P },
  { k: 'rs5', t: 'RS 5D', title: 'Relative strength over 5 sessions, %', get: (g) => g.rs5 },
  { k: 'x', t: 'RS 20D', title: 'Relative strength over 20 sessions, %', get: (g) => g.x },
  { k: 'y', t: 'Accel.', title: 'Relative acceleration A = RS5 − RS20 / 4, pp', get: (g) => g.y },
  { k: 'breadth', t: 'Breadth', title: 'Share of valid members beating the universe over 20 sessions (5-session change, pp)', get: (g) => g.breadth },
  { k: 'n_eff', t: 'N eff', title: 'Effective number of positive contributors', get: (g) => g.n_eff },
  { k: 'valid', t: 'Valid', title: 'Valid / eligible members today', get: (g) => g.valid },
];
function rankingPanel(groups, sel, w) {
  const r = rvState(), sort = r.rsort || { k: 'E', d: -1 }, col = RANK_COLS.find((c) => c.k === sort.k) || RANK_COLS[0];
  const rows = [...groups].sort((a, b) => {
    if (a.thin !== b.thin) return a.thin - b.thin;
    const x = col.get(a), y = col.get(b);
    if (!isNum(x) && !isNum(y)) return a.name.localeCompare(b.name);
    if (!isNum(x)) return 1; if (!isNum(y)) return -1;
    return (x - y) * sort.d;
  });
  const dl = (now, pre) => (isNum(now) && isNum(pre) && Math.round(now - pre) !== 0 ? h('span', { class: 'pz-d', style: { color: toneC(now - pre) }, text: sg(now - pre, 0) }) : null);
  const head = h('tr', {}, h('th', { class: 'l', text: '#' }), h('th', { class: 'l', text: r.lvl === 'sector' ? 'Sector' : 'Industry' }), h('th', { class: 'l', text: 'State' }),
    ...RANK_COLS.map((c) => h('th', { title: c.title, 'aria-sort': c.k === sort.k ? (sort.d > 0 ? 'ascending' : 'descending') : null },
      h('button', { type: 'button', onclick: () => set({ rsort: { k: c.k, d: c.k === sort.k ? -sort.d : -1 } }) }, c.t, c.k === sort.k ? (sort.d > 0 ? ' ↑' : ' ↓') : ''))));
  const body = h('tbody', {}, ...rows.map((g, i) => h('tr', { class: g === sel ? 'on' : '', tabindex: 0, onclick: () => set({ sel: g.id }), onkeydown: (e) => { if (e.key === 'Enter') set({ sel: g.id }); } },
    h('td', { class: 'l muted', text: g.thin ? '–' : String(i + 1) }),
    h('td', { class: 'l pz-nm' }, g.name, g.thin ? h('span', { class: 'pz-thin', text: ' thin' }) : null),
    h('td', { class: 'l' }, h('span', { class: 'pz-st', style: { color: stC(g.state) } }, h('i', { style: { background: stC(g.state) } }), stT(g.state))),
    h('td', {}, h('b', { text: nf(g.E) }), dl(g.E, g.E_pre)), h('td', {}, nf(g.M), dl(g.M, g.M_pre)), h('td', { text: nf(g.P) }),
    h('td', { style: { color: toneC(g.rs5) }, text: pct(g.rs5) }), h('td', { style: { color: toneC(g.x) }, text: pct(g.x) }), h('td', { style: { color: toneC(g.y) }, text: sg(g.y, 1) }),
    h('td', { class: 'pz-br' }, h('span', { text: nf(g.breadth, 0, '%') }), h('span', { class: 'pz-mini' }, h('i', { style: { width: `${isNum(g.breadth) ? g.breadth : 0}%`, background: stC(g.state) } })), h('span', { class: 'pz-d', style: { color: toneC(g.breadth_change_5) }, text: sg(g.breadth_change_5, 0) })),
    h('td', { text: isNum(g.n_eff) ? nf(g.n_eff, 1) : '–' }), h('td', { class: 'muted', text: `${g.valid}/${g.eligible}` }))));
  return h('div', { class: 'panel pz-rank' },
    h('div', { class: 'row' }, h('h3', { style: 'margin:0', text: r.lvl === 'sector' ? 'Sector ranking' : 'Industry ranking' }),
      h('span', { class: 'small muted', text: `Sorted by ${col.t}${sort.d > 0 ? ' (low first)' : ''} · small figures = change since the pre-market reading · select a row to focus it` })),
    h('div', { class: 'pz-tw' }, h('table', {}, h('thead', {}, head), body)));
}

/** The prototype's group row: name, state, the raw numbers in one line, and a breadth bar. */
function groupRow(g) {
  const c = stC(g.state);
  return [h('div', { class: 'row' }, h('strong', {}, g.name, g.thin ? h('span', { class: 'pz-thin', text: ' thin' }) : null), h('span', { style: { color: c }, text: stT(g.state) })),
    h('div', { class: 'small muted', text: `M ${nf(g.M)} · E ${nf(g.E)} · P ${nf(g.P)} · RS5 ${pct(g.rs5)} · RS20 ${pct(g.x)} · breadth ${nf(g.breadth, 0, '%')} (${sg(g.breadth_change_5, 0)} pp)` }),
    bar(g.breadth, c)];
}
function migrationPanel(groups, sel, w) {
  const r = rvState();
  const ranked = [...groups].sort((a, b) => (a.thin - b.thin) || ((b.E ?? -1) - (a.E ?? -1)));
  const list = h('div', { class: 'pz-ranked' }, ...ranked.map((g) => h('button', { type: 'button', class: 'pz-grow', 'aria-pressed': String(g === sel), onclick: () => set({ sel: g.id }) }, ...groupRow(g))));
  const g = sel;
  const insight = g ? h('div', {},
    h('h4', { text: `${g.name} · ${stT(g.state)}` }),
    h('div', { class: 'grid', style: 'grid-template-columns:repeat(2,1fr)' },
      h('div', { class: 'metric' }, h('small', { text: 'Emergence' }), h('b', { style: { color: stC(g.state) }, text: nf(g.E) }), h('small', { text: `pre-market ${nf(g.E_pre)}` })),
      h('div', { class: 'metric' }, h('small', { text: 'Acceleration' }), h('b', { style: { color: toneC(g.y) }, text: `${sg(g.y, 1)} pp` }), h('small', { text: `pre-market ${sg(g.y_pre, 1)} pp` }))),
    h('p', { class: 'small', text: `${nf(g.breadth, 0, '%')} of ${g.valid} valid constituents outperform · ${sg(g.breadth_change_5, 0)} pp breadth change · ${isNum(g.n_eff) ? (g.n_eff <= 0 ? 'no' : nf(g.n_eff, 1)) : '–'} effective positive contributors.${g.impulse && isNum(g.impulse.score) ? ` Rotation Impulse today ${nf(g.impulse.score)} (50 = neutral).` : ''}` }),
    h('div', { class: 'row' }, h('button', { type: 'button', onclick: () => explore(g, w) }, 'Explore group →'))) : null;
  return h('div', { class: 'panel' }, h('h3', { style: 'margin-top:0', text: 'Leadership migration' }),
    h('p', { class: 'small muted', text: `Emergence ranked · raw RS and breadth visible · ${ranked.length} ${r.lvl === 'sector' ? 'sectors' : 'industries'}` }), list, h('div', { class: 'line' }), insight);
}
function explore(g, w) {
  if (g.level === 'industry') set({ view: 'explorer', sec: g.parent_id, ind: g.id });
  else set({ view: 'explorer', sec: g.id, ind: '' });
}
function marketSentence(w) {
  const rg = w.market.regime || {}, secs = w.groups.sector.filter((g) => !g.thin);
  const byState = (st) => secs.filter((g) => g.state === st).sort((a, b) => (b.E ?? 0) - (a.E ?? 0)).map((g) => g.name);
  const list = (a) => (a.length <= 1 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1]);
  const acc = byState('accelerating'), em = byState('emerging'), est = byState('established'), wk = byState('weakening');
  const bits = [];
  if (acc.length) bits.push(`${list(acc.slice(0, 4))} ${acc.length === 1 ? 'is' : 'are'} accelerating`);
  if (em.length) bits.push(`${list(em.slice(0, 4))} ${em.length === 1 ? 'is' : 'are'} emerging`);
  if (est.length) bits.push(`${list(est.slice(0, 3))} ${est.length === 1 ? 'holds' : 'hold'} established leadership`);
  if (wk.length) bits.push(`${list(wk.slice(0, 3))} ${wk.length === 1 ? 'is' : 'are'} weakening`);
  const up = rg.sectors_up_20;
  return `The market is in ${String(rg.label || 'an unclassified regime').toLowerCase()}, with ${nf(rg.breadth_absolute_20_pct, 0, '%')} of stocks up over 20 sessions and the equal-weight universe ${pct(w.market.today_return_pct, 2)} today. ` +
    (bits.length ? bits.join('; ') + '. ' : 'No sector is emerging, accelerating or weakening at this reading. ') +
    (up ? `${up} sectors are ahead over 20 sessions. ` : '') + 'This is a deterministic explanation of the evidence, not a forecast.';
}

// ---------------------------------------------------------------- 2 · Sector & industry
function sectorsView(el, d, w) {
  const r = rvState();
  const sectors = [...w.groups.sector].sort((a, b) => (a.thin - b.thin) || ((b.E ?? -1) - (a.E ?? -1)));
  const sec = sectors.find((g) => g.id === r.sec) || sectors[0];
  const inds = w.groups.industry.filter((g) => g.parent_id === sec.id).sort((a, b) => (a.thin - b.thin) || ((b.E ?? -1) - (a.E ?? -1)));
  const ind = inds.find((g) => g.id === r.ind) || null;
  const view = h('div', { class: 'pz-view' }, h('h3', { text: 'Follow the strongest evidence down the hierarchy' }),
    h('p', { class: 'muted', text: 'Select a sector, then an industry. Keep raw returns and breadth alongside the scores.' }),
    h('div', { class: 'controls' },
      h('select', { 'aria-label': 'Sector', onchange: (e) => set({ sec: e.target.value, ind: '' }) }, ...sectors.map((g) => h('option', { value: g.id, selected: g === sec, text: g.name }))),
      h('select', { 'aria-label': 'Industry', onchange: (e) => set({ ind: e.target.value }) }, h('option', { value: '', text: 'All industries' }), ...inds.map((g) => h('option', { value: g.id, selected: g === ind, text: g.name })))),
    h('div', { class: 'panel' }, ...groupRow(sec), h('p', { class: 'small muted', text: `Select an industry below. Group-level scores and raw measurements are independent of the final stock scores. ${sec.valid} of ${sec.eligible} members valid today · ${isNum(sec.n_eff) ? nf(sec.n_eff, 1) : '–'} effective positive contributors.` })),
    h('div', { class: 'grid' }, ...inds.map((g) => h('button', { type: 'button', class: 'pz-grow', 'aria-pressed': String(g === ind), style: 'text-align:left', onclick: () => set({ ind: g === ind ? '' : g.id }) }, ...groupRow(g)))));
  const gid = ind ? ind.id : sec.id;
  const e = load(`/api/rotation/group/${encodeURIComponent(gid)}?${q(r.clk)}`);
  const list = h('div', { class: 'stocklist' });
  if (e.error) list.append(h('p', { class: 'muted', text: `The members could not be loaded: ${e.error.message}` }));
  else if (!e.data) list.append(h('p', { class: 'muted', text: 'Loading the members…' }));
  else {
    const rows = bucketRows(w);
    const members = [...e.data.group.members].sort((a, b) => (b.M ?? -1) - (a.M ?? -1));
    list.append(...(members.length ? members.map((m) => stockButton(m.symbol, w, rows, m)) : [h('p', { class: 'muted', text: 'No member for this group.' })]));
  }
  view.append(list);
  el.append(view);
}

// ---------------------------------------------------------------- the prototype's stock button
const bucketRows = (w) => { const rows = {}; for (const b of Object.keys(w.candidates.buckets)) for (const x of w.candidates.buckets[b]) rows[x.symbol] = x; return rows; };
function stockButton(sym, w, rows, member = null) {
  const x = rows[sym] || {}, ix = w.stocks[sym] || {};
  const M0 = x.momentum ?? ix.momentum ?? member?.M;
  const rs20 = x.rs20_pct ?? ix.rs20_pct ?? member?.rs20;
  const P0 = x.participation ?? ix.participation, Q0 = x.entry_quality ?? ix.entry_quality, R0 = x.risk ?? ix.risk;
  const bk = x.bucket || ix.bucket;
  const what = bk ? (LABEL[x.label || ix.label] || BUCKET[bk].t) : 'not classified';
  const setups = (x.setups || ix.setups || []).join(', ');
  const tags = [];
  if (x.shortlisted) tags.push(h('span', { class: 'pz-sl', text: `Shortlist #${x.shortlisted}` }));
  else if (x.cap) tags.push(h('span', { class: 'pz-cap', text: x.cap }));
  if (member && member.valid === false) tags.push(h('span', { class: 'pz-cap', text: 'not valid today' }));
  const nums = [`RS20 ${pct(rs20)}`, isNum(P0) ? `P ${nf(P0)}` : null, isNum(Q0) ? `Q ${nf(Q0)}` : null, isNum(R0) ? `R ${nf(R0)}` : null].filter(Boolean).join(' · ');
  return h('button', { type: 'button', class: 'pz-stock', 'data-sym': sym, 'aria-label': `Open ${sym} stock card`, onclick: () => openStock(sym) },
    h('div', { class: 'row' }, h('strong', { text: sym }), h('b', { style: { color: isNum(M0) && M0 >= 65 ? G : M }, text: nf(M0) })),
    h('span', { class: 'small muted', text: `${ix.industry || x.group_name || ''} · ${setups || what}` }),
    h('span', { class: 'small', text: nums }), tags.length ? h('span', { class: 'small pz-tags' }, ...tags) : null);
}

// ---------------------------------------------------------------- 3 · Candidates
function candidatesView(el, d, w) {
  const r = rvState(), c = w.candidates, rows = bucketRows(w);
  const sl = shortlistNow(w), max = w.policy.selection.shortlist.max_total;
  const view = h('div', { class: 'pz-view' }, h('h3', { text: 'From the market to a focused watchlist' }),
    h('div', { class: 'row' }, h('span', { class: 'muted small', text: 'Two qualifying lists; two monitoring buckets. No forced quota.' }), h('span', { class: 'green', text: `${sl.length} / ${max} shortlisted` })));
  const exp = new Set(r.exp || []);
  const col = (b) => {
    const items = c.buckets[b] || [], short = b === 'emerging' || b === 'leadership', open = exp.has(b), LIM = 6;
    const shown = open ? items : items.slice(0, LIM);
    return h('div', { class: 'bucket', style: { borderColor: BUCKET_C[b] } },
      h('div', { class: 'row' }, h('h4', { style: { color: BUCKET_C[b] }, text: BUCKET[b].t === 'Fading' ? 'Fading / fatigue' : BUCKET[b].t }), h('b', { text: String(items.length) })),
      h('span', { class: 'sub', text: short ? 'Shortlist · research' : 'Monitor only' }),
      ...shown.map((x) => stockButton(x.symbol, w, rows)),
      items.length ? null : h('p', { class: 'small muted', text: b === 'leadership' ? 'None at this reading. Leadership needs the stock’s own group confirmed accelerating or established with 60%+ breadth, which is rare.' : 'None at this reading.' }),
      items.length > LIM ? h('button', { type: 'button', class: 'pz-more', onclick: () => { open ? exp.delete(b) : exp.add(b); set({ exp: [...exp] }); } }, open ? 'Show fewer' : `Show all ${items.length}`) : null);
  };
  view.append(h('div', { class: 'grid pz-buckets' }, ...['emerging', 'leadership', 'extended', 'fading'].map(col)),
    h('p', { class: 'small muted', text: `Emerging and Leadership are the only shortlisted buckets (at most ${max}, ${w.policy.selection.shortlist.max_per_sector} per sector, ${w.policy.selection.shortlist.max_per_industry} per industry). Extended and Fading remain visible for monitoring, never counted as shortlisted. “Pre-market” is the review workflow, not a mathematical state.` }));
  // show all, find a symbol (filters in place: typing never re-renders the page)
  const all = h('div', { class: 'stocklist', hidden: !r.showAll });
  const syms = Object.keys(w.stocks).sort((a, b) => (w.stocks[b].momentum ?? -1) - (w.stocks[a].momentum ?? -1));
  const fill = (qq) => { all.replaceChildren(...syms.filter((s1) => s1.toLowerCase().includes(qq)).slice(0, 240).map((s1) => stockButton(s1, w, rows))); if (!all.children.length) all.append(h('p', { text: 'No matching stock.' })); };
  if (r.showAll) fill('');
  const btn = h('button', { type: 'button', onclick: () => { r.showAll = !r.showAll; all.hidden = !r.showAll; btn.textContent = r.showAll ? 'Hide all stocks' : 'Show all stocks'; if (r.showAll && !all.children.length) fill(''); } }, r.showAll ? 'Hide all stocks' : 'Show all stocks');
  const input = h('input', { placeholder: 'Find a symbol', 'aria-label': 'Find a symbol', oninput: (e) => { r.showAll = true; all.hidden = false; btn.textContent = 'Hide all stocks'; fill(e.target.value.trim().toLowerCase()); } });
  view.append(h('div', { class: 'controls' }, btn, input), all);
  // the review workflow and the audit trail, folded under the prototype's details
  view.append(premarketBlock(w, rows), funnelBlock(c.funnel), journalBlock(c.journal, w), earlyBlock(c.buckets.early_observation || [], w, rows));
  el.append(view);
  if (r.sym) setTimeout(() => { const b0 = document.querySelector(`.pz [data-sym="${CSS.escape(r.sym)}"]`); if (b0) { b0.scrollIntoView({ block: 'center' }); b0.classList.add('flash'); } }, 0);
}
const STATUS = { existing: ['Existing', M], new: ['New', B], strengthening: ['Strengthening', G], deteriorating: ['Deteriorating', A], removed: ['Removed', R], pending: ['Pending', M] };
function premarketBlock(w, rows) {
  const c = w.candidates, live = c.live ? c.live.live : null, sl = shortlistNow(w);
  const line = (sym, i, pre, member) => {
    const ix = w.stocks[sym] || {}, st0 = member ? STATUS[member.status] : null;
    const bk = pre ? ix.bucket_pre : ix.bucket, lb = pre ? ix.label_pre : ix.label;
    return h('div', { class: 'row small pz-line-row' },
      h('span', {}, h('b', { text: `${i ? i + '. ' : ''}` }), h('a', { href: '#', text: sym, onclick: (e) => { e.preventDefault(); openStock(sym); } }),
        h('span', { class: 'muted', text: ` · ${ix.industry || ix.sector || ''} · ` }), h('span', { style: { color: bk ? BUCKET_C[bk] : M }, text: bk ? (LABEL[lb] || BUCKET[bk].t) : 'not classified' }),
        pre ? h('span', { class: 'muted', text: ` · now ${ix.bucket ? (LABEL[ix.label] || BUCKET[ix.bucket].t).toLowerCase() : 'not classified'}` }) : null,
        st0 ? h('span', { style: { color: st0[1] }, text: ` · ${st0[0]}` }) : null,
        member && member.reason ? h('span', { class: 'muted', text: ` · ${humanReasons(member.reason)}` }) : null),
      h('b', { text: pre ? `M ${nf(ix.momentum_pre)} → ${nf(ix.momentum)}` : `M ${nf(ix.momentum)}` }));
  };
  const copy = () => {
    const text = sl.map((x) => 'NSE:' + x).join(',');
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(() => toast(`Copied ${sl.length} symbol${sl.length === 1 ? '' : 's'} for a watchlist.`)).catch(() => toast(text));
  };
  return h('details', { open: true },
    h('summary', { text: `Pre-market shortlist and ${live ? 'the live shortlist' : 'the shortlist at the close'}` }),
    h('div', { class: 'two pz-pm' },
      h('div', {}, h('h4', { text: `Pre-market · frozen at the ${dShort(w.row.pre_session)} close` }),
        ...(c.premarket_shortlist.length ? c.premarket_shortlist.map((s1, i) => line(s1, i + 1, true)) : [h('p', { class: 'small muted', text: 'No stock qualified at the previous close. There is no minimum: an empty list is a valid answer.' })])),
      h('div', {}, h('div', { class: 'row' }, h('h4', { text: live ? (w.row.provisional ? 'Live shortlist' : 'Live shortlist as recorded') : 'Shortlist at the close' }),
        h('button', { type: 'button', disabled: !sl.length, onclick: copy }, 'Copy watchlist')),
        ...(live ? live.map((m) => line(m.symbol, null, false, m)) : c.shortlist.length ? c.shortlist.map((s1, i) => line(s1, i + 1, false)) : [h('p', { class: 'small muted', text: 'No stock qualifies at this reading.' })]),
        h('p', { class: 'small muted', text: live ? `A stock enters after qualifying for ${w.policy.transitions.confirm_minutes} minutes and leaves after failing the eased exit test for ${w.policy.transitions.remove_minutes} minutes (at once on a hard failure). Provisional until the close.` : 'Intraday transitions were not recorded for this session.' }))));
}
function funnelBlock(f) {
  const mx = Math.max(1, ...f.map((x) => x.count));
  return h('details', {}, h('summary', { text: 'From the universe to the shortlist' }),
    h('p', { class: 'small muted', text: 'Each stage keeps the stocks still in after it (either path: emerging or leadership); the grey figure is how many that stage removed. It reconciles with the classification.' }),
    ...f.map((x) => h('div', { class: 'pz-fn' }, h('span', { class: 'small', text: x.label }), bar((100 * x.count) / mx, B), h('b', { class: 'small', text: String(x.count) }), h('span', { class: 'small muted', text: x.removed ? `−${x.removed}` : '' }))));
}
function journalBlock(items, w) {
  const list = (items || []).slice().reverse();
  return h('details', {}, h('summary', { text: `Transition journal${list.length ? ` · ${list.length}` : ''}` }),
    h('p', { class: 'small muted', text: 'Every change to the live shortlist with its reason, newest first. Earlier decisions are never rewritten.' }),
    ...(list.length ? list.slice(0, 120).map((e) => h('div', { class: 'small pz-line-row' }, h('span', { class: 'muted', text: tShort(e.at) + ' · ' }),
      h('a', { href: '#', text: e.symbol, onclick: (ev) => { ev.preventDefault(); openStock(e.symbol); } }),
      h('span', { style: { color: (STATUS[e.status] || ['', M])[1] }, text: ` · ${e.event.replace(/_/g, ' ')}` }), h('span', { class: 'muted', text: ` · ${humanReasons(e.reason)}` })))
      : [h('p', { class: 'small muted', text: w.row.provisional ? 'No transitions yet today.' : 'No intraday transitions recorded for this session.' })]));
}
function earlyBlock(items, w, rows) {
  return h('details', {}, h('summary', { text: `Early observation · ${items.length}` }),
    h('p', { class: 'small muted', text: BUCKET.early_observation.d }),
    items.length ? h('div', { class: 'stocklist' }, ...items.map((x) => stockButton(x.symbol, w, rows))) : h('p', { class: 'small muted', text: 'None at this reading.' }));
}

/** Breadth propagation strip: sectors × the last 10 sessions, same cohort rule as the scores. */
function breadthStrip(w) {
  const b = w.breadth_strip;
  const head = h('tr', {}, h('th', { text: 'Sector' }), ...b.days.map((dd, i) => h('th', { class: 'r', text: i === b.days.length - 1 && b.provisional_last ? 'Now' : dShort(dd) })));
  const rows = [...b.rows].sort((a, c) => (c.breadth[c.breadth.length - 1] ?? -1) - (a.breadth[a.breadth.length - 1] ?? -1));
  const body = h('tbody', {}, ...rows.map((r) => h('tr', {}, h('td', { class: 'rt-nm', text: r.name }), ...r.breadth.map((x, i) => {
    const thin = r.thin[i];
    return h('td', { class: 'rt-heat' + (thin ? ' thin' : ''), style: { background: thin || !isNum(x) ? null : mixc('accent', 6 + 0.62 * x, 'surface') }, title: `${r.name} · ${dShort(b.days[i])}: ${thin ? 'thin group' : nf(x, 0, '%') + ' of valid members beat the universe over 20 sessions'}` },
      h('span', { class: isNum(x) && x >= 60 ? 'hi' : '', text: thin || !isNum(x) ? '·' : nf(x, 0) }));
  }))));
  return h('section', { class: 'card' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: 'Breadth propagation' }),
    h('p', { text: 'Share of each sector’s valid members beating the equal-weight universe over 20 sessions (%), last 10 sessions. Darker = broader. A dot marks a thin group.' }))),
  h('div', { class: 'rt-tbl-wrap' }, h('table', { class: 'rt-tbl rt-heat-t' }, h('thead', {}, head), body)));
}

// ---------------------------------------------------------------- Model & data drawer
function drawer(d, w) {
  const hl = load('/api/rotation/data-health?' + q(rvState().clk));
  const p = w.policy, sel = p.selection, com = sel.common;
  const kv = (k, val) => h('div', { class: 'rt-kv' }, h('span', { class: 'muted2', text: k }), h('b', { text: val }));
  const sec = (t, ...kids) => h('section', { class: 'rt-dr-s' }, h('h3', { text: t }), ...kids);
  const health = hl.data ? (() => {
    const x = hl.data.data || {}, cov = x.coverage || {};
    return [kv('Tracked / eligible stocks', `${x.tracked_stocks ?? '–'} / ${x.eligible_stocks ?? '–'}`),
      ...Object.entries(cov).slice(0, 8).map(([k, val]) => kv(k.replace(/_/g, ' '), typeof val === 'number' ? (val <= 1 ? Math.round(val * 100) + '%' : String(val)) : String(val))),
      kv('Data issues', String(Object.values(x.issues || {}).reduce((a, b) => a + b, 0)))];
  })() : [h('p', { class: 'muted small', text: hl.error ? `Not loaded: ${hl.error.message}` : 'Loading…' })];
  return h('aside', { class: 'rt-drawer', role: 'dialog', 'aria-label': 'Model and data' },
    h('div', { class: 'rt-dr-h' }, h('b', { text: 'Model & data' }), h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Close', onclick: () => set({ drawer: false }) }, icon(ICON.close, 14))),
    h('div', { class: 'rt-dr-b' },
      sec('This reading', kv('Session', w.row.session), kv('Clock', `${d.clock?.served || '–'}${w.row.provisional ? ' (provisional)' : ''}`), kv('Pre-market reading', w.row.pre_session || '–'),
        kv('Snapshot', w.snapshot?.snapshot_id ? `${w.snapshot.snapshot_id}${w.snapshot.replayed ? ' · replayed' : ''}${w.snapshot.corrected ? ' · corrected' : ''}` : 'not stored'), d.clock?.reason ? h('p', { class: 'warn small', text: d.clock.reason }) : null),
      sec('Versions', ...Object.entries(w.versions).map(([k, val]) => kv(k, val)), h('p', { class: 'muted small', text: 'Each block of config/rotation_selection.json has its own version and hash; the core scoring model (rotation_model.json) is separate and unchanged by the selection rules.' })),
      sec('Selection rules (research heuristics, not calibrated)',
        kv('Common gates', `C ≥ ${com.min_confidence}, Q ≥ ${com.min_entry_quality}, R < ${com.max_risk}, P ≥ ${com.min_participation} when valid, setup required, sector not ${com.sector_veto_states.join('/')}`),
        kv('Emerging', `M ≥ ${sel.emerging.min_momentum}, RS5 > 0, acceleration > 0, 5-day return > 0, peer RS5 > 0; group E ≥ ${sel.emerging.min_group_emergence}, group acceleration > 0, breadth +${sel.emerging.min_group_breadth_change_pp} pp, group P ≥ ${sel.emerging.min_group_participation}`),
        kv('Emerging recovery', `when RS20, peer RS20 or the 20-day return is not positive: RS5 and acceleration scores ≥ ${sel.emerging.recovery.min_rs5_score}, positive directional volume`),
        kv('Leadership', `M ≥ ${sel.leadership.min_momentum}, RS20, peer RS20 and 20-day return > 0, RS5 > 0 (pullback exempt); group ${sel.leadership.group_states.join(' or ')}, breadth ≥ ${Math.round(sel.leadership.min_group_breadth * 100)}%, group P ≥ ${sel.leadership.min_group_participation}`),
        kv('Fading', `M ≥ ${sel.fading.strong_momentum} within ${sel.fading.lookback_sessions} sessions, acceleration < 0, and M down ≥ ${sel.fading.momentum_drop_points} over ${sel.fading.drop_sessions} or peer RS20 turned negative`),
        kv('Extended', `more than ${sel.extended.max_extension_atr} ATR above SMA20, with underlying strength`),
        kv('Precedence', 'Fading > Extended > Leadership > Emerging'),
        kv('Shortlist', `at most ${sel.shortlist.max_total}, ${sel.shortlist.max_per_sector} per sector, ${sel.shortlist.max_per_industry} per industry; alternate pools starting with ${sel.shortlist.start_with}; no minimum`),
        kv('Live list', `enter after ${p.transitions.confirm_minutes} min, leave after ${p.transitions.remove_minutes} min failing the eased test (M −${p.transitions.exit_margin.momentum}, Q −${p.transitions.exit_margin.entry_quality}, R +${p.transitions.exit_margin.risk}, P −${p.transitions.exit_margin.participation}, C −${p.transitions.exit_margin.confidence})`)),
      sec('Data health', ...health),
      sec('Methodology', h('ul', { class: 'rt-ul' },
        h('li', { text: 'Benchmark: the tracked-universe equal-weight index. Relative strength is a log return against it, in %.' }),
        h('li', { text: 'Relative acceleration A = RS5 − RS20 / 4 (percentage points): positive when the last 5 sessions run ahead of the 20-session pace.' }),
        h('li', { text: 'Pre-market = the previous completed session’s close. Intraday readings replace today’s row; they are never appended.' }),
        h('li', { text: 'Delivery data is NSE’s, published after the close: intraday readings use the last completed session’s delivery and say so.' }),
        h('li', { text: 'Scores are evidence on a 0–100 scale, not probabilities. Confidence measures input reliability.' }))),
      sec('Notes', ...(w.notes && w.notes.length ? w.notes.map((n) => h('p', { class: 'small', text: n })) : [h('p', { class: 'muted small', text: 'No data notes for this reading.' })]))));
}
