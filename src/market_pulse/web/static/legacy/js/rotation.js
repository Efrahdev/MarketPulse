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
// Replay requests a complete point-in-time workspace, never interpolated values.
const replay = { key: null, dates: [], index: null, playing: false, speed: 1, timer: null };
function stopReplay() { clearTimeout(replay.timer); replay.timer = null; replay.playing = false; }
function syncReplay() {
  const key = [pickedDate() || 'today', rvState().clk].join('|');
  if (key !== replay.key) { stopReplay(); Object.assign(replay, { key, dates: [], index: null }); }
}
function replayDate() {
  return state.tab === 'rotation' && replay.index !== null ? replay.dates[replay.index] : null;
}
const q = (clk) => { const date = replayDate(), d = date || pickedDate(); return `clock=${date ? 'daily' : clk}${d ? '&date=' + d : ''}`; };
function replayMove(i, keepPlaying = false) {
  clearTimeout(replay.timer); replay.timer = null;
  if (!keepPlaying) stopReplay();
  replay.index = i >= replay.dates.length - 1 ? null : Math.max(0, i);
  hooks.render();
}
function replaySchedule(w) {
  clearTimeout(replay.timer); replay.timer = null;
  if (!replay.playing || rvState().view !== 'radar' || replay.index === null || w.row.session !== replayDate()) {
    if (replay.playing) stopReplay(); return;
  }
  const key = replay.key;
  replay.timer = setTimeout(() => {
    if (state.tab !== 'rotation' || rvState().view !== 'radar' || key !== replay.key) { stopReplay(); return; }
    replayMove(replay.index + 1, true);
  }, 650 / replay.speed);
}
function replayControls(w) {
  const dates = replay.dates, i = replay.index ?? dates.length - 1, on = replay.index !== null;
  const disabled = dates.length < 2;
  const btn = (text, label, action, off = false) => h('button', { type: 'button', title: label, 'aria-label': label, disabled: off, onclick: action }, text);
  return h('div', { class: 'orb-replay', role: 'group', 'aria-label': 'Session replay' },
    h('div', { class: 'orb-replay-date' }, h('span', { class: 'orb-kicker', text: on ? 'HISTORICAL REPLAY' : 'SELECTED CLOCK' }), h('strong', { text: dShort(w.row.session) + ' ' + w.row.session.slice(0,4) + (w.row.provisional ? ' · provisional' : '') })),
    h('div', { class: 'orb-replay-buttons' },
      btn('│‹', 'Previous completed session', () => replayMove(i - 1), disabled || i <= 0),
      btn(replay.playing ? 'Ⅱ' : '▶', replay.playing ? 'Pause replay' : 'Play replay', () => {
        if (replay.playing) { stopReplay(); hooks.render(); return; }
        replay.playing = true; replayMove(on ? i : 0, true);
      }, disabled || rvState().view !== 'radar'),
      btn('›│', 'Next session', () => replayMove(i + 1), disabled || !on)),
    h('div', { class: 'orb-range' }, h('input', { type: 'range', min: 0, max: Math.max(0, dates.length - 1), step: 1, value: Math.max(0, i), disabled, 'aria-label': 'Historical trading session', 'aria-valuetext': dates[i] || w.row.session,
      oninput: (e) => { e.target.setAttribute('aria-valuetext', dates[Number(e.target.value)] || ''); e.target.nextElementSibling.textContent = dShort(dates[Number(e.target.value)]); },
      onchange: (e) => replayMove(Number(e.target.value)) }),
      h('output', { text: dShort(dates[i]) }), h('small', { text: `${dates.length} observed sessions` })),
    btn(replay.speed + '×', 'Cycle playback speed', () => { replay.speed = replay.speed === 0.5 ? 1 : replay.speed === 1 ? 2 : 0.5; hooks.render(); }),
    btn('Latest', 'Return to the dashboard selected date and clock', () => replayMove(dates.length - 1), !on));
}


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
  syncReplay();
  listen();
  const wsUrl = `/api/rotation/workspace?${q(r.clk)}`;
  const ws = load(wsUrl);
  el.classList.add('pz');
  const page = h('div', { class: 'pz-page' });
  el.append(page);
  const demo = h('div', { class: 'panel pz-demo' });
  page.append(demo);
  if (ws.error) {
    stopReplay();
    // not published yet (start-up, or waiting for the morning's data): ask again every 5 seconds until it is
    if (!retryTimer) retryTimer = setTimeout(() => { retryTimer = null; if (cache.get(wsUrl)?.error) cache.delete(wsUrl); if (state.tab === 'rotation') hooks.render(); }, 5000);
    demo.append(topRow(null), replay.dates.length ? h('button', {type:'button', onclick: () => replayMove(replay.dates.length - 1)}, 'Return to selected clock') : null, h('h3', { text: ws.error.status === 503 ? 'The rotation engine has not published yet' : 'Rotation could not be loaded' }),
      h('p', { class: 'muted', text: ws.error.status === 503 ? 'It publishes a few seconds after start-up, once NSE end-of-day data is loaded (and, on a market day, after the Kite sign-in). This page updates by itself.' : ws.error.message }),
      ws.error.data?.status?.detail ? h('p', { class: 'small muted', text: ws.error.data.status.detail }) : null,
      h('div', { class: 'controls' }, h('button', { type: 'button', onclick: () => { cache.delete(wsUrl); hooks.render(); } }, 'Try again')));
    return;
  }
  if (!ws.data) { demo.append(topRow(null), h('p', { class: 'orb-loading', role: 'status', text: replayDate() ? `Loading completed session ${dShort(replayDate())}…` : 'Loading the rotation workspace…' }), replay.dates.length ? h('button', {type:'button', onclick: () => replayMove(replay.dates.length - 1)}, 'Return to selected clock') : null); return; }
  const d = ws.data, w = d.workspace;
  if (replay.index === null) {
    const observed = w.radar.sessions || [...(w.breadth_strip?.days || []), ...w.groups.sector.flatMap(g => (g.trail || []).filter(Boolean).map(p => p[0]))];
    replay.dates = [...new Set([...observed, w.row.session])].filter(x => x <= w.row.session).sort();
  }
  demo.append(topRow(w), tabsRow(w), infoRow(d, w), ...warnings(d, w), replayControls(w));
  if (r.drawer) demo.append(drawer(d, w));
  if (r.view === 'radar') marketView(demo, d, w);
  else if (r.view === 'explorer') sectorsView(demo, d, w);
  else candidatesView(demo, d, w);
  replaySchedule(w);
}

function topRow(w) {
  const prov = w && w.row.provisional;
  return h('div', { class: 'row orb-brand' }, h('div', {}, h('strong', { text: 'Market Pulse' }), ' ', h('span', { class: 'muted', text: ' / ' }), h('strong', { class: 'blue', text: 'Rotation' })),
    w ? h('span', { class: 'tag' + (prov ? '' : ' done'), text: prov ? 'PROVISIONAL · INTRADAY' : 'COMPLETED SESSION' }) : null);
}
const shortlistNow = (w) => {
  const c = w.candidates, live = c.live ? c.live.live : null;
  return live ? live.filter((m) => !['removed', 'pending'].includes(m.status)).map((m) => m.symbol) : c.shortlist;
};
function tabsRow(w) {
  const r = rvState();
  const n = shortlistNow(w).length;
  const names = { radar: 'Radar', explorer: 'Sectors & industries', candidates: 'Candidates' };
  return h('div', { class: 'tabs pz-tabs', role: 'group', 'aria-label': 'Rotation views' },
    ...VIEWS.map((x) => h('button', { type: 'button', 'aria-pressed': String(r.view === x.v), onclick: () => { stopReplay(); set({ view: x.v }); } }, names[x.v], x.v === 'candidates' ? h('span', { text: ' ' + n }) : null)),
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
  if (!sel && r.sel) sel = null;
  const metric = (label, val, c, sub, big) => h('div', { class: 'metric' }, h('span', { class: 'label', text: label }), h('b', { style: { color: c || null, fontSize: big ? '24px' : null }, text: val }), h('small', { text: sub }));
  el.append(h('div', { class: 'pz-view' }, h('div', {class:'orb-title'}, h('span',{class:'orb-kicker',text:'MARKET INTELLIGENCE / ROTATION'}), h('h3', { text: 'Orbital Capital Radar' }), h('span',{class:'orb-count',text:`${groups.length} ${r.lvl === 'sector' ? 'sectors' : 'industries'}`})),
    h('div', { class: 'grid orb-telemetry' },
      metric('Market regime', rg.label || '–', REGIME_C[rg.label] || M, pre.label && pre.label !== rg.label ? `Was ${pre.label} at the previous close` : '20-session context · same as pre-market', true),
      metric('Absolute breadth', nf(rg.breadth_absolute_20_pct, 0, '%'), null, `Stocks with positive 20-session returns · pre-market ${nf(pre.breadth_absolute_20_pct, 0, '%')}`),
      metric('Equal-weight return · 20D', pct(ret.universe_equal_weight), toneC(ret.universe_equal_weight), `Absolute, not relative · Nifty 50 ${pct(ret.nifty_50)}`),
      metric('India VIX', nf(rg.india_vix, 1), null, `Volatility context only · 20D ${pct(rg.india_vix_change_20_pct)}`)),
    h('div', { class: 'two orb-workspace' }, radarPanel(groups, sel, w), migrationPanel(groups, sel, w)),
    rotationLedger(w, r.lvl)));
}

const ORB_QUADS = [
  ['improving','Improving',B], ['leading','Leading',G], ['weakening','Weakening',A], ['lagging','Lagging',R]
];
function orbitalQuadrant(g) {
  if (g.thin || !isNum(g.x) || !isNum(g.y)) return 'unmeasured';
  return g.x >= 0 ? (g.y >= 0 ? 'leading' : 'weakening') : (g.y >= 0 ? 'improving' : 'lagging');
}
function orbitalColour(g) { return ORB_QUADS.find(x => x[0] === orbitalQuadrant(g))?.[2] || M; }
function radarPanel(groups, sel, w) {
  const r = rvState(), range = w.radar.ranges[r.lvl], filter = r.orbFilter || 'all';
  const box = h('div', { class: 'pz-radar orb-chart' });
  const svg = radarSvg(groups, sel, range);
  box.innerHTML = svg.html;
  box.querySelectorAll('[data-group]').forEach((g) => {
    const pick = () => set({ sel: r.sel === g.dataset.group ? null : g.dataset.group });
    g.addEventListener('click', pick);
    g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
    const hover = (on) => {
      g.classList.toggle('orb-hover',on);
      for (const item of box.closest('.orb-workspace')?.querySelectorAll('[data-rail-group]') || []) if (item.dataset.railGroup === g.dataset.group) item.classList.toggle('orb-hover',on);
    };
    g.addEventListener('pointerenter',()=>hover(true)); g.addEventListener('pointerleave',()=>hover(false));
  });
  const togg = (text, pressed, action) => h('button', {type:'button','aria-pressed':String(pressed),onclick:action}, text);
  const notes = [];
  if (svg.hidden) notes.push(`${svg.hidden} thin or unmeasured · not plotted`);
  if (svg.pinned) notes.push(`${svg.pinned} beyond scale · pinned to edge`);
  return h('div', { class: 'panel orb-radar-panel' },
    h('div', { class: 'row orb-panel-heading' }, h('h3', { style: 'margin:0', text: r.lvl === 'sector' ? 'Sector phase space' : 'Industry phase space' }),
      h('select', { 'aria-label': 'Radar level', onchange: (e) => set({ lvl: e.target.value, sel: null, orbFilter:'all', orbSearch:'' }) },
        h('option', { value: 'sector', selected: r.lvl === 'sector', text: 'Sectors' }),
        h('option', { value: 'industry', selected: r.lvl === 'industry', text: 'Industries' }))),
    h('div', {class:'orb-controls'}, togg('All trails', !!r.orbTrails, ()=>set({orbTrails:!r.orbTrails})),
      togg('Grid rings', r.orbRings !== false, ()=>set({orbRings:r.orbRings === false})),
      sel ? h('button',{type:'button',onclick:()=>set({sel:null})},'Reset focus') : null,
      h('div',{class:'orb-filters',role:'group','aria-label':'Quadrant filter'}, ...[['all','All',M],...ORB_QUADS].map(([id,label,c]) =>
        h('button',{type:'button','aria-pressed':String(filter===id),style:{'--orb-q':c},onclick:()=>set({orbFilter:id,sel:null})},h('i',{}), label)))),
    h('p', {class:'small muted',text:'X = RS20; Y = RS5 − RS20 / 4 in percentage points; marker area = effective positive contributors. Rings are visual guides only. Trails join consecutive observed sessions; missing observations break the line. Quadrant is geometric, separate from confirmed engine state.'}),
    box,
    h('div',{class:'orb-chart-caption'},h('span',{text:`Scale: ${dShort(range.from)} – ${dShort(range.to)} · ${range.sessions} completed sessions`}),h('span',{text:notes.join(' · ')})),
    sel ? h('div',{class:'orb-readout',style:{'--orb-q':orbitalColour(sel)}},h('strong',{text:sel.name}),h('span',{text:orbitalQuadrant(sel)}),h('span',{text:`RS5 ${pct(sel.rs5)}`}),h('span',{text:`RS20 ${pct(sel.x)}`}),h('span',{text:`Accel. ${sg(sel.y,1)} pp`}),h('span',{text:`Breadth ${nf(sel.breadth,0,'%')}`}),h('span',{text:stT(sel.state)})) : null);
}


/** The phase-space map, drawn exactly as the prototype draws it, on the engine's fixed axes. */
function radarSvg(list, selG, range) {
  const r = rvState(), rx = isNum(range.x) && range.x > 0 ? range.x : 2, ry = isNum(range.y) && range.y > 0 ? range.y : 1;
  const X = (x) => 55 + ((x + rx) / (2 * rx)) * 490, Y = (y) => 25 + ((ry - y) / (2 * ry)) * 286;
  const clampXY = (x, y) => { const px = X(x), py = Y(y); return [Math.min(Math.max(px, 61), 539), Math.min(Math.max(py, 31), 305), px < 55 || px > 545 || py < 25 || py > 311]; };
  const tk = (v0) => (Math.abs(v0) >= 10 || Number.isInteger(v0) ? String(Math.round(v0)) : v0.toFixed(1)).replace('-', '−');
  let s0 = '<svg viewBox="0 0 600 365" role="group" aria-label="Rotation phase space"><defs><marker id="pzarr" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6" style="fill:var(--pz-arrow)"/></marker></defs>';
  [[55, 25, B], [300, 25, G], [55, 168, R], [300, 168, A]].forEach(([x, y, c]) => { s0 += `<rect x="${x}" y="${y}" width="245" height="143" style="fill:${c}" opacity=".07"/>`; });
  if (r.orbRings !== false) for (const f of [.23,.46,.69,.92]) s0 += `<ellipse cx="300" cy="168" rx="${245*f}" ry="${143*f}" fill="none" style="stroke:var(--pz-grid)" stroke-opacity=".24" stroke-dasharray="2 4"/>`;
  // gridlines at round values inside the fixed range (about two each side of zero), as in the prototype
  const nice = (span) => { const raw = span / 2.2, p10 = 10 ** Math.floor(Math.log10(raw)); return [1, 2, 2.5, 5, 10].map((m0) => m0 * p10).find((st) => st >= raw) || 10 * p10; };
  const tks = (lim) => { const st = nice(lim), out = []; for (let k = -Math.floor(lim / st + 1e-9); k <= Math.floor(lim / st + 1e-9); k++) out.push(+(k * st).toFixed(4)); return out; };
  tks(rx).forEach((v0) => { s0 += `<path d="M${X(v0)} 25V311" style="stroke:var(--pz-grid)" opacity="${v0 === 0 ? 0.8 : 0.35}" stroke-dasharray="3 4"/><text x="${X(v0)}" y="328" style="fill:${M}" font-size="11" text-anchor="middle">${tk(v0)}</text>`; });
  tks(ry).forEach((v0) => { s0 += `<path d="M55 ${Y(v0)}H545" style="stroke:var(--pz-grid)" opacity="${v0 === 0 ? 0.8 : 0.35}" stroke-dasharray="3 4"/><text x="46" y="${Y(v0) + 4}" style="fill:${M}" font-size="11" text-anchor="end">${tk(v0)}</text>`; });
  [[64, 41, 'IMPROVING', B], [535, 41, 'LEADING', G], [64, 301, 'LAGGING', R], [535, 301, 'WEAKENING', A]].forEach(([x, y, t, c]) => { s0 += `<text x="${x}" y="${y}" style="fill:${c}" font-size="11" font-weight="700" text-anchor="${x > 300 ? 'end' : 'start'}">${t}</text>`; });
  const measured = list.filter(g => orbitalQuadrant(g) !== 'unmeasured');
  const vis = measured.filter(g => !r.orbFilter || r.orbFilter === 'all' || orbitalQuadrant(g) === r.orbFilter);
  const hidden = list.length - measured.length;
  let pinned = 0;
  // Only genuine, date-stamped observations. No spline-generated samples and no bridges across nulls.
  const distance = g => isNum(g.x_pre) && isNum(g.y_pre) ? Math.hypot((g.x-g.x_pre)/rx,(g.y-g.y_pre)/ry) : -1;
  const top = new Set([...vis].sort((a,b)=>distance(b)-distance(a)||a.id.localeCompare(b.id)).filter(g=>distance(g)>=0).slice(0,4).map(g=>g.id));
  for (const g of vis) {
    if (!(g===selG || r.orbTrails || (!selG && top.has(g.id)))) continue;
    const c = orbitalColour(g), trail = [...(g.trail || []), ['now',g.x,g.y]];
    for (let i=1;i<trail.length;i++) {
      const a=trail[i-1],b=trail[i];
      if (!a || !b || !isNum(a[1]) || !isNum(a[2]) || !isNum(b[1]) || !isNum(b[2])) continue;
      const p=clampXY(a[1],a[2]),q=clampXY(b[1],b[2]);
      if (p[2] || q[2]) continue; // do not represent clipped history as measured movement
      const f=i/Math.max(1,trail.length-1), focus=g===selG;
      s0 += `<line x1="${p[0]}" y1="${p[1]}" x2="${q[0]}" y2="${q[1]}" stroke-width="${.8+f*(focus?2.6:1.7)}" stroke-linecap="round" style="stroke:${c}" opacity="${(.15+.75*f)*(selG&&!focus?.35:1)}"/>`;
      if (focus) s0 += `<circle cx="${p[0]}" cy="${p[1]}" r="2" style="fill:${c}" opacity=".65"><title>${esc(a[0])}</title></circle>`;
    }
  }
  if (selG && vis.includes(selG)) {
    const [x,y,out]=clampXY(selG.x,selG.y);
    if (!out) s0 += `<path d="M55 ${y}H545 M${x} 25V311" style="stroke:${orbitalColour(selG)}" stroke-dasharray="3 4" fill="none" opacity=".45"/>`;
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
    const c = orbitalColour(g), on = g === selG;
    const [x, y, out] = clampXY(g.x, g.y);
    const zero = !isNum(g.n_eff) || g.n_eff <= 0, rad = zero ? 3 : 3.4 * Math.sqrt(g.n_eff);
    if (out) pinned += 1;
    const tip0 = `${g.name} · ${stT(g.state)} · RS20 ${pct(g.x)} · RS5 ${pct(g.rs5)} · acceleration ${sg(g.y, 1)} pp · E ${nf(g.E)} · breadth ${nf(g.breadth, 0, '%')} · ${zero ? 'no' : nf(g.n_eff, 1)} effective positive contributors${out ? ' · outside the axes, pinned to the edge' : ''}`;
    s0 += `<g data-group="${esc(g.id)}" tabindex="0" role="button" aria-label="Select ${esc(g.name)}" class="orb-node${selG && !on ? ' orb-dim' : ''}" style="cursor:pointer"><title>${esc(tip0)}</title><circle cx="${x}" cy="${y}" r="${Math.max(13, rad)}" fill="transparent"/>`;
    if (isNum(g.breadth_change_5) && g.breadth_change_5 > 15) s0 += `<circle cx="${x}" cy="${y}" r="${rad+5}" fill="none" style="stroke:${c}" stroke-dasharray="2 3" opacity=".55"/>`;
    if (on) s0 += `<circle cx="${x}" cy="${y}" r="${rad + 4}" style="stroke:${c}" fill="none" stroke-width="1.5"/>`;
    s0 += zero ? `<circle cx="${x}" cy="${y}" r="3" fill="none" style="stroke:${c}" stroke-width="1.5"/>` : `<circle cx="${x}" cy="${y}" r="${rad}" style="fill:${c};stroke:var(--pz-chart)" stroke-width="1.2" opacity=".94"/>`;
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
function rankingPanel(groups, sel, w) {
  return rotationLedger(w, rvState().lvl, false);
}

/** The prototype's group row: name, state, the raw numbers in one line, and a breadth bar. */
function groupRow(g) {
  const c = stC(g.state);
  return [h('div', { class: 'row' }, h('strong', {}, g.name, g.thin ? h('span', { class: 'pz-thin', text: ' thin' }) : null), h('span', { style: { color: c }, text: stT(g.state) })),
    h('div', { class: 'small muted', text: `M ${nf(g.M)} · E ${nf(g.E)} · P ${nf(g.P)} · RS5 ${pct(g.rs5)} · RS20 ${pct(g.x)} · breadth ${nf(g.breadth, 0, '%')} (${sg(g.breadth_change_5, 0)} pp)` }),
    bar(g.breadth, c)];
}
function migrationPanel(groups, sel, w) {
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
  return h('aside',{class:'panel orb-rail'},h('div',{class:'row orb-panel-heading'},h('h3',{style:'margin:0',text:'Leadership migration'}),count),search,list);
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
  if (!sec) { el.append(h('p',{role:'status',text:'No sectors available for this reading.'})); return; }
  const inds = w.groups.industry.filter((g) => g.parent_id === sec.id).sort((a, b) => (a.thin - b.thin) || ((b.E ?? -1) - (a.E ?? -1)));
  const ind = inds.find((g) => g.id === r.ind) || null;
  const view = h('div', { class: 'pz-view' }, h('h3', { text: 'Sector & industry intelligence' }),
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
  view.append(rankingPanel(w.groups[r.lvl], w.groups[r.lvl].find(g=>g.id===r.sel),w),list);
  el.append(view);
}

// ---------------------------------------------------------------- the prototype's stock button
const bucketRows = (w) => { const rows = {}; for (const b of Object.keys(w.candidates.buckets)) for (const x of w.candidates.buckets[b]) rows[x.symbol] = x; return rows; };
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
function candidateMini(sym,w) {
  const paths=w.candidates.paths || {}, path=paths[sym];
  if (!Array.isArray(path)||!path.length) return null;
  const valid=p=>p&&isNum(p[1])&&isNum(p[2]);
  const points=Object.values(paths).flat().filter(valid);
  if (!points.length) return null;
  const rx=Math.max(2,...points.map(p=>Math.abs(p[1])))*1.06;
  const ry=Math.max(1,...points.map(p=>Math.abs(p[2])))*1.06;
  const X=x=>42+37*x/rx,Y=y=>29-24*y/ry,last=path[path.length-1];
  const col=valid(last)?orbitalColour({x:last[1],y:last[2]}):M;
  let svg='<svg viewBox="0 0 84 58" role="img" aria-label="Stock relative-strength trajectory; shared shortlist scale"><title>RS20 versus relative acceleration, actual observed sessions; shared scale</title>';
  svg+='<rect x="5" y="5" width="37" height="24" style="fill:var(--pz-blue)" opacity=".08"/><rect x="42" y="5" width="37" height="24" style="fill:var(--pz-green)" opacity=".08"/><rect x="5" y="29" width="37" height="24" style="fill:var(--pz-red)" opacity=".08"/><rect x="42" y="29" width="37" height="24" style="fill:var(--pz-amber)" opacity=".08"/><path d="M5 29H79 M42 5V53" style="stroke:var(--pz-grid)" fill="none" stroke-width=".6"/>';
  for(let i=1;i<path.length;i++) {
    const a=path[i-1],b=path[i];
    if(!valid(a)||!valid(b))continue;
    svg+=`<line x1="${X(a[1])}" y1="${Y(a[2])}" x2="${X(b[1])}" y2="${Y(b[2])}" style="stroke:${col}" stroke-width="1.3" opacity="${.25+.75*i/(path.length-1)}" stroke-linecap="round"/>`;
  }
  if(valid(last))svg+=`<circle cx="${X(last[1])}" cy="${Y(last[2])}" r="2.8" style="fill:${col}"><title>${esc(last[0])} · RS20 ${pct(last[1])} · acceleration ${sg(last[2],1)} pp</title></circle>`;
  return h('span',{class:'orb-mini',html:svg+'</svg>'});
}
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
  const nums = [`RS5 ${pct(x.rs5_pct ?? ix.rs5_pct)}`, `RS20 ${pct(rs20)}`, `P ${nf(P0)}`, `Q ${nf(Q0)}`, `R ${nf(R0)}`].join(' · ');
  const groupE=x.group_emergence ?? ix.group_emergence;
  const mini=candidateMini(sym,w);
  return h('button', { type: 'button', class: 'pz-stock', 'data-sym': sym, 'aria-label': `Open ${sym} stock card`, onclick: () => rotationStock(sym,w) },
    h('div', { class: 'row' }, h('strong', { text: sym }), h('b', { style: { color: isNum(M0) && M0 >= 65 ? G : M }, text: nf(M0) })),
    h('span', { class: 'small muted', text: `${ix.industry || x.group_name || ''} · ${setups || what}` }),
    h('div',{class:'orb-stock-evidence'},h('div',{},h('span',{class:'small',text:nums}),h('span',{class:'small muted',text:`Group E ${nf(groupE)} · C ${nf(x.confidence ?? ix.confidence)}` })),mini), tags.length ? h('span', { class: 'small pz-tags' }, ...tags) : null);
}

// ---------------------------------------------------------------- 3 · Candidates
function candidatesView(el, d, w) {
  const r = rvState(), c = w.candidates, rows = bucketRows(w);
  const sl = shortlistNow(w), max = w.policy.selection.shortlist.max_total;
  const view = h('div', { class: 'pz-view' }, h('h3', { text: 'Candidate intelligence' }),
    h('div', { class: 'row' }, h('span', { class: 'muted small', text: 'Two qualifying lists; two monitoring buckets. No forced quota.' }), h('span', { class: 'green', text: `${sl.length} / ${max} shortlisted` })));
  view.append(h('section',{class:'orb-shortlist'},h('div',{class:'row'},h('h3',{text:'Qualified shortlist'}),h('small',{text:`${sl.length} of ${max} maximum`})),sl.length?h('div',{class:'stocklist'},...sl.map(sym=>stockButton(sym,w,rows))):h('p',{role:'status',text:'No stock qualifies at this reading.'})));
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
      h('span', {}, h('b', { text: `${i ? i + '. ' : ''}` }), h('a', { href: '#', text: sym, onclick: (e) => { e.preventDefault(); rotationStock(sym,w); } }),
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
      h('a', { href: '#', text: e.symbol, onclick: (ev) => { ev.preventDefault(); rotationStock(e.symbol,w); } }),
      h('span', { style: { color: (STATUS[e.status] || ['', M])[1] }, text: ` · ${e.event.replace(/_/g, ' ')}` }), h('span', { class: 'muted', text: ` · ${humanReasons(e.reason)}` })))
      : [h('p', { class: 'small muted', text: w.row.provisional ? 'No transitions yet today.' : 'No intraday transitions recorded for this session.' })]));
}
function earlyBlock(items, w, rows) {
  return h('details', {}, h('summary', { text: `Early observation · ${items.length}` }),
    h('p', { class: 'small muted', text: BUCKET.early_observation.d }),
    items.length ? h('div', { class: 'stocklist' }, ...items.map((x) => stockButton(x.symbol, w, rows))) : h('p', { class: 'small muted', text: 'None at this reading.' }));
}

// ---------------------------------------------------------------- Swiss quantitative broadsheet
// The visual reference is the supplied Market Rotation Ledger; numbers and clock are exclusively the published workspace.
const LEDGER_STATES = ['accelerating','established','emerging','neutral','weakening','dormant','insufficient_data'];
const LEDGER_COLOURS = {accelerating:'#0D7A52', established:'#0D7A52', emerging:'#1B57D4', weakening:'#B86B0A', dormant:'#BD3131', neutral:'#5F5C55', insufficient_data:'#848077'};
const LEDGER_ABS = [[5,'#EFECE4','#7A756B'],[20,'#DCEAE1','#1D2923'],[40,'#B2D6C2','#14261E'],[52,'#6FB592','#111F18'],[72,'#2F8A64','#FAF8F4'],[88,'#166446','#FAF8F4'],[100,'#0B432E','#FAF8F4']];
const LEDGER_VEL = [[-35,'#BD3131','#FAF8F4'],[-15,'#D66B6B','#FAF8F4'],[-0.000001,'#F2D0CE','#5E1818'],[0,'#EFECE4','#848077'],[14.999999,'#C2E2D1','#103B2A'],[34.999999,'#389671','#FAF8F4'],[Infinity,'#0D7A52','#FAF8F4']];
const ledgerColour = g => LEDGER_COLOURS[g.state] || LEDGER_COLOURS.neutral;
const ledgerMeasured = (r,i) => r && !r.thin?.[i] && isNum(r.breadth?.[i]) ? r.breadth[i] : null;
const ledgerDiff = (a,b) => isNum(a)&&isNum(b)?Number((a-b).toFixed(10)):null;
const ledgerPct = x => nf(x,0,'%');
const ledgerDelta = x => sg(x,1,' pp');
const ledgerDot = g => h('i',{class:'rl-dot',style:{background:ledgerColour(g)}});
const ledgerSigned = x => isNum(x) ? (x>0?'rl-pos':x<0?'rl-neg':'rl-muted'):'rl-muted';
const ledgerHeat = (x,velocity) => velocity ? LEDGER_VEL[x<=-35?0:x<=-15?1:x<0?2:x===0?3:x<15?4:x<35?5:6] : LEDGER_ABS.find(s=>x<=s[0]) || LEDGER_ABS.at(-1);
const ledgerRanked = groups => [...groups].sort((a,b)=>(!!a.thin-!!b.thin)||((b.E??-Infinity)-(a.E??-Infinity))||a.name.localeCompare(b.name)||a.id.localeCompare(b.id));
const ledgerMean = xs => { const n=xs.filter(isNum);return n.length?n.reduce((a,b)=>a+b,0)/n.length:null; };
function ledgerSpark(values,g,large=false,dates=[]) {
  const width=large?400:64,height=large?112:22, left=large?28:3,right=large?14:3,top=large?10:3,bottom=large?22:3;
  const X=i=>left+(width-left-right)*i/Math.max(1,values.length-1),Y=x=>top+(height-top-bottom)*(1-x/100);
  const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg');
  svg.setAttribute('viewBox','0 0 '+width+' '+height);svg.setAttribute('role','img');svg.setAttribute('aria-label',g.name+' breadth history');svg.classList.add(large?'rl-chart':'rl-spark');
  const mark=(tag,attrs,text)=>{const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));if(text!=null)e.textContent=text;svg.append(e);return e;};
  if(large){for(const n of [0,50,100]){mark('line',{x1:left,y1:Y(n),x2:width-right,y2:Y(n),stroke:'#CCC5B8','stroke-dasharray':n===50?'3 3':'none'});mark('text',{x:left-5,y:Y(n)+3,'text-anchor':'end',fill:'#848077','font-size':9},n);}
    if(values.length>5)mark('line',{x1:X(values.length-6),x2:X(values.length-6),y1:top,y2:Y(0),stroke:'#848077','stroke-dasharray':'3 2'});
    for(const i of new Set([0,Math.max(0,values.length-6),values.length-1]))if(dates[i])mark('text',{x:X(i),y:height-4,'text-anchor':'middle',fill:'#848077','font-size':9},dShort(dates[i]));}
  let segment=[];const flush=()=>{if(segment.length>1){const pts=segment.map(i=>X(i)+','+Y(values[i])).join(' ');if(large)mark('polygon',{points:X(segment[0])+','+Y(0)+' '+pts+' '+X(segment.at(-1))+','+Y(0),fill:ledgerColour(g),'fill-opacity':.12});mark('polyline',{points:pts,fill:'none',stroke:ledgerColour(g),'stroke-width':large?2:1.5,'stroke-linejoin':'round'});}segment=[];};
  values.forEach((x,i)=>{if(isNum(x))segment.push(i);else flush();});flush();
  values.forEach((x,i)=>{if(isNum(x)&&(large||i===values.length-1))mark('circle',{cx:X(i),cy:Y(x),r:large?2.6:2.3,fill:ledgerColour(g)});});
  return svg;
}
function rotationLedger(w,initialLevel='sector',showMatrix=true) {
  const r=rvState(), prefs=(r.ledger||(r.ledger={}))[initialLevel]||((r.ledger)[initialLevel]={});
  const root=h('section',{class:'rl-sheet','aria-label':'Market rotation ledger'});
  const level=initialLevel==='industry'?'industry':'sector', groupName=level==='sector'?'Sector':'Industry';
  const groups=w.groups[level]||[], ranked=ledgerRanked(groups), ranks=new Map();
  ranked.filter(g=>!g.thin&&isNum(g.E)).forEach((g,i)=>ranks.set(g.id,i+1));
  const strip=level==='sector'?w.breadth_strip:w.industry_breadth_strip;
  const dates=strip?.days||[], matrixById=new Map((strip?.rows||[]).map(x=>[x.id,x]));
  const values=g=>dates.map((_,i)=>ledgerMeasured(matrixById.get(g.id),i));
  const last=g=>ledgerMeasured(matrixById.get(g.id),dates.length-1);
  const base=g=>dates.length>5?ledgerMeasured(matrixById.get(g.id),dates.length-6):null;
  const velocity=(g,i)=>ledgerDiff(ledgerMeasured(matrixById.get(g.id),i),i?ledgerMeasured(matrixById.get(g.id),i-1):matrixById.get(g.id)?.previous);
  const rankText=g=>ranks.has(g.id)?String(ranks.get(g.id)).padStart(2,'0'):'—';
  const byId=new Map(groups.map(g=>[g.id,g]));
  const labelDate=dates.at(-1)?dShort(dates.at(-1))+(strip.provisional_last?' · provisional':''):'Unavailable';
  const stateName=g=>stT(g.state);
  let order=prefs.order||'breadth', lens=prefs.lens||'absolute', filter=prefs.filter||'All', query=prefs.query||'', sort=prefs.sort||{k:'E',d:-1}, expanded=prefs.expanded, pinned=prefs.pinned;
  if(!byId.has(expanded))expanded=null;if(!byId.has(pinned))pinned=null;
  let collapsed=!!prefs.collapsed;
  const remember=()=>Object.assign(prefs,{order,lens,filter,query,sort,expanded,pinned,collapsed});
  const rankBody=h('div',{class:'rl-rank-body'}),rankTable=h('table',{class:'rl-table rl-ranking'}),matrixTable=h('table',{class:'rl-table rl-matrix'}),filterBox=h('div',{class:'rl-filters'}),legend=h('div',{class:'rl-legend'}),focus=h('div',{class:'rl-focus',hidden:true,'aria-live':'polite'}),tooltip=h('div',{class:'rl-tooltip',hidden:true,role:'tooltip'});
  const button=(text,fn,attrs={})=>h('button',{type:'button',onclick:fn,...attrs},text);
  const heading=(n,title,sub,method,extra)=>{const details=h('details',{class:'rl-method'},h('summary',{'aria-label':title+' methodology',text:'i'}),h('div',{class:'rl-method-pop'},h('strong',{text:'Methodology'}),h('p',{text:method})));return h('header',{class:'rl-section-head'},h('div',{class:'rl-title'},h('span',{class:'rl-kicker',text:n}),h('h2',{text:title}),details,h('span',{class:'rl-sub',text:sub})),extra);};
  const jump=(which,id)=>{const table=which==='rank'?rankTable:matrixTable;if(which==='rank'){collapsed=false;filter='All';query='';search.value='';clear.hidden=true;expanded=id;remember();drawFilters();drawRank();}const row=[...table.querySelectorAll('[data-ledger-id]')].find(x=>x.dataset.ledgerId===id);row?.scrollIntoView({block:'center',inline:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});row?.focus({preventScroll:true});};
  const pin=(id,target)=>{pinned=id;remember();drawRank();drawMatrix();drawFocus();if(target)jump(target,id);};
  const counts=key=>groups.filter(g=>key==='All'||(key==='Thin'?g.thin:g.state===key)).length;
  const ticker=h('div',{class:'rl-ticker'},...LEDGER_STATES.filter(x=>!['neutral','insufficient_data'].includes(x)).map(key=>h('span',{},ledgerDot({state:key}),counts(key)+' '+stT(key))));
  const mast=h('header',{class:'rl-mast'},h('div',{},h('strong',{text:'Market Rotation Ledger'}),' · '+dShort(w.row.session)+(w.row.provisional?' · provisional':' · session close')+' · Equal-weight universe'),h('div',{class:'rl-mast-right'},button('01 '+groupName+' ranking',()=>rankSection.scrollIntoView({block:'start'})),showMatrix?button('02 Breadth propagation',()=>matrixSection.scrollIntoView({block:'start'})):null,ticker));
  const rg=w.market.regime||{}, market=w.market||{};
  const tokens=['accelerating','emerging','established','weakening'].flatMap(key=>ledgerRanked(w.groups.sector.filter(g=>!g.thin&&g.state===key)).slice(0,1));
  const narrative=h('p',{class:'rl-read-copy'},'The market is in '+String(rg.label||'an unclassified regime').toLowerCase()+', with '+ledgerPct(rg.breadth_absolute_20_pct)+' of stocks up over 20 sessions and the equal-weight universe '+pct(market.today_return_pct,2)+' today. ',
    ...tokens.flatMap((g,i)=>[button(g.name+' · '+stateName(g).toLowerCase(),()=>{if(level==='sector'){expanded=g.id;pin(g.id,'rank');}else set({lvl:'sector',sel:g.id,view:'radar'});},{class:'rl-token','data-token-id':g.id,style:{'--rl-state':ledgerColour(g)}}),i===tokens.length-1?'. ':'; ']),
    rg.sectors_up_20?rg.sectors_up_20+' sectors have positive absolute 20-session returns. ':'');
  const metric=(val,label,cl='')=>h('div',{},h('strong',{class:cl,text:val}),h('small',{text:label}));
  const hero=h('section',{class:'rl-hero'},h('div',{},h('div',{class:'rl-kicker',text:'Read the market in one sentence'}),narrative,h('div',{class:'rl-kicker rl-footnote',text:'Deterministic evidence summary · Not a forecast'})),h('div',{class:'rl-kpis'},metric(ledgerPct(rg.breadth_absolute_20_pct),'Stocks up (20D)'),metric(pct(market.today_return_pct,2),'Equal-weight today',ledgerSigned(market.today_return_pct)),metric(rg.sectors_up_20||'—','Sectors up (20D)'),metric(nf(market.valid_relative_20),'Valid constituents (20D RS)')));
  const collapse=button('',()=>{collapsed=!collapsed;remember();syncCollapse();},{class:'rl-collapse'});
  const rankSection=h('section',{class:'rl-section'},heading('01',groupName+' ranking','Click any row to inspect its 10-session dossier','E = Emergence; M = Momentum; P = Participation (0–100). E and M deltas are versus pre-market. RS5 / RS20 are relative to the tracked equal-weight universe. Acceleration = RS5 − RS20 / 4 (pp). Breadth = valid members outperforming the universe over 20 sessions. Five-session change is the engine’s cohort-aware value. N eff = effective positive contributors. Valid = valid / eligible members.',collapse),rankBody);
  const search=h('input',{type:'search',class:'rl-search',placeholder:'Filter '+(level==='sector'?'sectors':'industries')+'…','aria-label':'Filter groups',value:query,oninput:e=>{query=e.target.value;clear.hidden=!query;remember();drawRank();}});
  const clear=button('×',()=>{query='';search.value='';clear.hidden=true;remember();drawRank();search.focus();},{class:'rl-clear','aria-label':'Clear search',hidden:!query});
  const levelControl=h('div',{class:'rl-segments',role:'group','aria-label':'Group level'},...['sector','industry'].map(l=>button(l==='sector'?'Sectors':'Industries',()=>set({lvl:l,sel:null}),{'aria-pressed':String(l===level)})));
  rankBody.append(h('div',{class:'rl-toolbar'},filterBox,h('div',{class:'rl-controls'},levelControl,h('div',{class:'rl-search-wrap'},search,clear))),h('div',{class:'rl-scroll'},rankTable));
  const cols=[['rank','#',g=>ranks.get(g.id)],['name',groupName,g=>g.name],['state','State',stateName],['E','E',g=>g.E],['M','M',g=>g.M],['P','P',g=>g.P],['rs5','RS 5D',g=>g.rs5],['x','RS 20D',g=>g.x],['y','Accel.',g=>g.y],['breadth','Breadth',g=>g.breadth],['n_eff','N Eff',g=>g.n_eff],['valid','Valid',g=>g.valid]];
  const num=(x,d=0)=>h('span',{text:nf(x,d)});
  const delta=(a,b)=>{const x=ledgerDiff(a,b);return isNum(x)?h('small',{class:ledgerSigned(x),text:sg(x,0)}):null;};
  const bar=(x,colour)=>h('span',{class:'rl-track'},isNum(x)?h('i',{style:{width:Math.max(0,Math.min(100,x))+'%',background:colour}}):null);
  const diverge=(x,max,suffix)=>h('div',{class:'rl-score'},h('span',{class:ledgerSigned(x),text:sg(x,1,suffix)}),h('span',{class:'rl-diverge'},isNum(x)?h('i',{style:{[x>=0?'left':'right']:'50%',width:Math.min(Math.abs(x)/max,1)*50+'%',background:x>=0?'#0D7A52':'#BD3131'}}):null));
  const score=(g,key,track)=>h('div',{class:'rl-score'},h('span',{},h('b',{text:nf(g[key])}),key!=='P'?delta(g[key],g[key+'_pre']):null),track?bar(g[key],ledgerColour(g)):null);
  function dossier(g){
    const vs=values(g), triad=h('div',{class:'rl-triad'},...['E','M','P'].map((key,i)=>h('div',{},h('div',{class:'rl-triad-meta'},['E · Emergence','M · Momentum','P · Participation'][i],h('b',{},nf(g[key]),key!=='P'?delta(g[key],g[key+'_pre']):null)),bar(g[key],key==='E'?ledgerColour(g):'#141619'))));
    const report=g.thin?'Insufficient constituent depth at this reading ('+g.valid+'/'+g.eligible+' valid). Scores and unreliable historical cells are withheld.':'Breadth '+(isNum(base(g))?ledgerPct(base(g))+' → ':'')+ledgerPct(last(g))+'; engine 5-session change '+ledgerDelta(g.breadth_change_5)+'. Relative strength '+pct(g.rs5)+' (5D) and '+pct(g.x)+' (20D). Effective positive contributors: '+nf(g.n_eff,1)+'.';
    return h('tr',{class:'rl-dossier-row'},h('td',{colspan:12},h('div',{class:'rl-dossier',style:{'--rl-state':ledgerColour(g)}},
      h('div',{},h('div',{class:'rl-kicker',text:'10-session breadth trajectory · '+(dates.length?dShort(dates[0])+' → '+labelDate:'Unavailable')}),vs.some(isNum)?ledgerSpark(vs,g,true,dates):h('p',{class:'rl-empty',text:'No reliable breadth history available.'})),
      h('div',{},h('div',{class:'rl-kicker',text:'Factor triad (0–100) · Valid '+g.valid+'/'+g.eligible}),g.thin?h('p',{class:'rl-empty',text:'Insufficient data for factor scores.'}):triad),
      h('div',{},h('div',{class:'rl-kicker',text:'Deterministic evidence readout · '+stateName(g)}),h('p',{text:report}),h('div',{class:'rl-controls'},showMatrix?button('Locate in breadth matrix ↓',()=>pin(g.id,'matrix'),{class:'rl-locate'}):null,button('Focus radar ↗',()=>set({sel:g.id,lvl:level,view:'radar'}),{class:'rl-locate'}),button('Explore group →',()=>explore(g,w),{class:'rl-locate'}))))));
  }
  function syncCollapse(){rankBody.hidden=collapsed;collapse.textContent=collapsed?'▸ Expand':'▾ Collapse';collapse.setAttribute('aria-expanded',String(!collapsed));}
  function drawFilters(){filterBox.replaceChildren(...['All',...LEDGER_STATES.filter(x=>x!=='insufficient_data'),'Thin'].map(key=>button('',()=>{filter=key;remember();drawFilters();drawRank();},{class:'rl-filter','aria-pressed':String(filter===key)})).map((btn,i)=>{const key=['All',...LEDGER_STATES.filter(x=>x!=='insufficient_data'),'Thin'][i];btn.append(key==='All'||key==='Thin'?'':ledgerDot({state:key}),h('span',{text:key==='All'||key==='Thin'?key:stT(key)}),h('small',{text:String(counts(key))}));return btn;}));}
  function drawRank(){
    const col=cols.find(x=>x[0]===sort.k)||cols[3], sorted=groups.filter(g=>(filter==='All'||(filter==='Thin'?g.thin:g.state===filter))&&g.name.toLowerCase().includes(query.trim().toLowerCase())).sort((a,b)=>{const x=col[2](a),y=col[2](b);if(x==null||y==null)return x==null&&y==null?a.name.localeCompare(b.name):x==null?1:-1;return (typeof x==='string'?x.localeCompare(y):x-y)*sort.d||a.name.localeCompare(b.name);});
    const head=h('thead',{},h('tr',{},...cols.map(([k,label])=>h('th',{class:k==='name'?'rl-sticky':k==='state'?'rl-left':'','aria-sort':sort.k===k?(sort.d===1?'ascending':'descending'):null},button(label+(sort.k===k?(sort.d===1?' ↑':' ↓'):''),()=>{sort={k,d:sort.k===k?-sort.d:['name','rank','state'].includes(k)?1:-1};remember();drawRank();})))));
    const body=h('tbody',{},...sorted.flatMap(g=>{const on=expanded===g.id, colour=ledgerColour(g), toggle=()=>{expanded=on?null:g.id;remember();drawRank();[...rankTable.querySelectorAll('[data-ledger-id]')].find(x=>x.dataset.ledgerId===g.id)?.focus({preventScroll:true});};
      const row=h('tr',{class:'rl-row'+(pinned===g.id?' rl-pinned':'')+(g.thin?' rl-thin':''),'data-ledger-id':g.id,tabindex:0,'aria-expanded':String(on),style:{'--rl-state':colour},onclick:toggle,onkeydown:e=>{if(e.target===e.currentTarget&&['Enter',' '].includes(e.key)){e.preventDefault();toggle();}}},
        h('td',{class:'rl-rank',text:rankText(g)}),h('td',{class:'rl-sticky'},h('span',{class:'rl-name'},on?'▾':'▸',h('strong',{text:g.name}),g.thin?h('small',{class:'rl-thin-tag',text:'THIN'}):null)),
        h('td',{class:'rl-left'},h('span',{class:'rl-state'},ledgerDot(g),stateName(g))),h('td',{},score(g,'E',true)),h('td',{},score(g,'M',false)),h('td',{},score(g,'P',false)),
        h('td',{},diverge(g.rs5,4,'%')),h('td',{},diverge(g.x,14.5,'%')),h('td',{},diverge(g.y,4.2,'')),
        h('td',{},h('div',{class:'rl-breadth'},h('b',{text:ledgerPct(g.breadth)}),h('span',{class:'rl-gauge'},isNum(g.breadth)?h('i',{style:{width:g.breadth+'%',background:colour}}):null,isNum(base(g))?h('em',{style:{left:base(g)+'%'},title:'Five-session baseline '+ledgerPct(base(g))}):null),h('small',{class:ledgerSigned(g.breadth_change_5),text:sg(g.breadth_change_5,1)}))),h('td',{},num(g.n_eff,1)),h('td',{},num(g.valid),h('span',{class:'rl-muted',text:'/'+g.eligible})));
      return on?[row,dossier(g)]:[row];}));
    if(!sorted.length)body.append(h('tr',{},h('td',{colspan:12,class:'rl-empty',text:'No groups match the active filter.'})));
    rankTable.replaceChildren(head,body);syncCollapse();
  }
  const matrixSection=h('section',{class:'rl-section'},heading('02','Breadth propagation','10-session constituent diffusion · '+(dates.length?dShort(dates[0])+' – '+labelDate:'Unavailable'),'Breadth is the share of valid constituents outperforming the equal-weight universe over 20 sessions. The dashed rule marks the five-session baseline; velocity is the change in observed breadth versus the prior session, in percentage points. Hatched cells are thin or missing. Footer is the equally weighted mean of measured groups, not a stock-weighted universe statistic.'),h('div',{class:'rl-toolbar'},h('div',{class:'rl-controls',id:null},h('span',{class:'rl-kicker',text:'Order'}),h('div',{class:'rl-segments',role:'group','aria-label':'Matrix order'},...[['breadth','Breadth ('+labelDate+')'],['rank','Rank (E ↓)'],['ignition','5D ignition (Δ)']].map(([key,label])=>button(label,()=>{})))),h('div',{class:'rl-controls'},h('span',{class:'rl-kicker',text:'Lens'}),h('div',{class:'rl-segments',role:'group','aria-label':'Matrix lens'},...['Absolute breadth (0–100%)','Session velocity (Δ)'].map(x=>button(x,()=>{}))))),h('div',{class:'rl-scroll'},matrixTable),legend);
  const orderButtons=matrixSection.querySelectorAll('[aria-label="Matrix order"] button'),lensButtons=matrixSection.querySelectorAll('[aria-label="Matrix lens"] button');
  orderButtons.forEach((btn,i)=>btn.onclick=()=>{order=['breadth','rank','ignition'][i];remember();drawMatrix();});lensButtons.forEach((btn,i)=>btn.onclick=()=>{lens=['absolute','velocity'][i];remember();drawMatrix();});
  const clearCross=()=>{matrixTable.querySelectorAll('.rl-cross').forEach(x=>x.classList.remove('rl-cross'));tooltip.hidden=true;};
  const showTip=(g,i,cell,e)=>{clearCross();matrixTable.querySelectorAll('[data-col="'+i+'"]').forEach(x=>x.classList.add('rl-cross'));cell.closest('tr')?.querySelector('.rl-sticky')?.classList.add('rl-cross');const row=matrixById.get(g.id),x=ledgerMeasured(row,i);tooltip.replaceChildren(h('strong',{text:g.name+' · '+dShort(dates[i])}),h('small',{text:'Current rank '+rankText(g)+' · '+stateName(g)}),h('div',{class:'rl-tip-grid'},h('span',{text:'Breadth'}),h('b',{text:ledgerPct(x)}),h('span',{text:'vs prior session'}),h('b',{text:ledgerDelta(velocity(g,i))}),h('span',{text:'Current 5D Δ (engine)'}),h('b',{text:ledgerDelta(g.breadth_change_5)}),h('span',{text:'Valid / eligible'}),h('b',{text:row?.valid?.[i]!=null?row.valid[i]+'/'+row.eligible[i]:'—'})));tooltip.hidden=false;const rect=cell.getBoundingClientRect(),tw=tooltip.offsetWidth,th=tooltip.offsetHeight;tooltip.style.left=Math.max(8,Math.min(innerWidth-tw-8,(e?.clientX??rect.left)+14))+'px';tooltip.style.top=Math.max(8,Math.min(innerHeight-th-8,(e?.clientY??rect.bottom)+14))+'px';};
  function drawMatrix(){
    if(!showMatrix)return;clearCross();orderButtons.forEach((b,i)=>b.setAttribute('aria-pressed',String(order===['breadth','rank','ignition'][i])));lensButtons.forEach((b,i)=>b.setAttribute('aria-pressed',String(lens===['absolute','velocity'][i])));
    const vel=lens==='velocity',metric=g=>order==='ignition'?g.breadth_change_5:last(g), sorted=order==='rank'?ranked:[...ranked].sort((a,b)=>(!!a.thin-!!b.thin)||((metric(b)??-Infinity)-(metric(a)??-Infinity))||a.name.localeCompare(b.name));
    const head=h('thead',{},h('tr',{},h('th',{class:'rl-sticky rl-left',text:groupName}),...dates.map((d,i)=>h('th',{'data-col':i,class:(i===dates.length-6?'rl-baseline ':'')+(i===dates.length-1?'rl-latest':''),text:dShort(d)+(i===dates.length-1&&strip.provisional_last?'*':'')})),h('th',{text:'Trend'}),h('th',{text:'5D Δ'})));
    const body=h('tbody',{},...sorted.map(g=>h('tr',{class:'rl-matrix-row'+(pinned===g.id?' rl-pinned':''),'data-ledger-id':g.id,tabindex:0,onclick:()=>pin(pinned===g.id?null:g.id),onkeydown:e=>{if(e.target===e.currentTarget&&['Enter',' '].includes(e.key)){e.preventDefault();pin(pinned===g.id?null:g.id);}}},
      h('td',{class:'rl-sticky'},h('div',{class:'rl-matrix-name'},h('span',{},ledgerDot(g),h('strong',{text:g.name})),h('small',{class:'rl-thin-tag',text:g.thin?'THIN':'#'+rankText(g)}))),
      ...dates.map((d,i)=>{const x=vel?velocity(g,i):ledgerMeasured(matrixById.get(g.id),i),colour=isNum(x)?ledgerHeat(x,vel):null;const cell=button(isNum(x)?(vel?sg(x,0):nf(x)):'·',()=>{}, {class:'rl-heat'+(colour?'':' rl-hatch'),style:colour?{background:colour[1],color:colour[2]}:{},'aria-label':g.name+' '+dShort(d)+': '+(isNum(x)?(vel?ledgerDelta(x):ledgerPct(x)):'thin or missing')});cell.onclick=e=>{e.stopPropagation();pin(pinned===g.id?null:g.id);};cell.onpointerenter=e=>showTip(g,i,cell,e);cell.onpointerleave=clearCross;cell.onfocus=()=>showTip(g,i,cell);cell.onblur=clearCross;return h('td',{'data-col':i,class:i===dates.length-6?'rl-baseline':''},cell);}),
      h('td',{class:'rl-trend'},values(g).some(isNum)?ledgerSpark(values(g),g):h('span',{text:'—'})),h('td',{class:ledgerSigned(g.breadth_change_5),text:sg(g.breadth_change_5,1)}))));
    const means=dates.map((_,i)=>ledgerMean(groups.map(g=>vel?velocity(g,i):ledgerMeasured(matrixById.get(g.id),i))));
    const mean5=ledgerMean(groups.filter(g=>!g.thin).map(g=>g.breadth_change_5));
    const foot=h('tfoot',{},h('tr',{},h('td',{class:'rl-sticky rl-left',text:'Mean of valid '+(level==='sector'?'sectors':'industries')}),...means.map((m,i)=>h('td',{class:i===dates.length-6?'rl-baseline':''},h('div',{class:'rl-score'},h('b',{class:vel?ledgerSigned(m):'',text:vel?sg(m,1):ledgerPct(m)}),!vel?bar(m,'#0D7A52'):null))),h('td',{}),h('td',{class:ledgerSigned(mean5),text:sg(mean5,1)})));
    matrixTable.replaceChildren(head,body,foot);
    if(!dates.length)body.replaceChildren(h('tr',{},h('td',{colspan:3,class:'rl-empty',text:'No published breadth history for this reading.'})));
    const scale=vel?LEDGER_VEL:LEDGER_ABS;legend.replaceChildren(h('div',{class:'rl-legend-scale'},vel?'SESSION VELOCITY (pp)':'BREADTH INTENSITY',vel?'−35+':'0%',...scale.map(x=>h('i',{style:{background:x[1]}})),vel?'+35+':'100%',h('i',{class:'rl-hatch'}),'Thin / no data'),h('span',{text:dates.length>5?'Dashed rule: '+dShort(dates[dates.length-6])+' → '+labelDate+' (5 sessions)':'Five-session baseline unavailable'}));
  }
  function drawFocus(){root.querySelectorAll('[data-token-id]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.tokenId===pinned)));const g=byId.get(pinned);focus.hidden=!g;if(!g)return;focus.replaceChildren(ledgerDot(g),h('strong',{text:g.name}),h('small',{text:'#'+rankText(g)+' · '+stateName(g)}),button('Jump to ranking ↑',()=>jump('rank',g.id)),button('Clear ×',()=>pin(null)));}
  root.addEventListener('keydown',e=>{if(e.key==='Escape'){clearCross();root.querySelectorAll('details[open]').forEach(x=>x.open=false);if(pinned)pin(null);}});
  root.append(...(showMatrix?[mast,hero,rankSection,matrixSection]:[rankSection]),focus,tooltip);
  root.querySelectorAll('[data-token-id]').forEach(b=>{const highlight=on=>{for(const row of rankTable.querySelectorAll('[data-ledger-id]'))if(row.dataset.ledgerId===b.dataset.tokenId)row.classList.toggle('rl-highlight',on);};b.addEventListener('pointerenter',()=>highlight(true));b.addEventListener('pointerleave',()=>highlight(false));b.addEventListener('focus',()=>highlight(true));b.addEventListener('blur',()=>highlight(false));});
  drawFilters();drawRank();drawMatrix();drawFocus();return root;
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
