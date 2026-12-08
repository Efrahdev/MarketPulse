// Rotation: one workspace, three views (Market & radar · Sector & industry · Candidates) and a Model & data drawer.
//
// Everything here reads one published generation of the rotation engine (/api/rotation/workspace, built and cached
// on the server from the snapshot in memory: no request recalculates a score). The page follows the dashboard's
// date picker: a past day shows that session's completed reading (point in time); today follows the clock
// (Auto: today's intraday reading until the day's completed snapshot supersedes it). Every stock click opens the
// canonical stock card in a new browser tab (openStock), so this tab keeps its view, selection and scroll.
import { state, store, hooks, api, openStock, toast, h, s, v, mixc, isNum, hover, tip, icon, ICON } from './core.js';
import { linkTo } from './links.js';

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
const RV0 = { view: 'radar', lvl: 'sector', sel: null, clk: 'auto', zoom: 1, ghosts: true, sort: { k: 'E', d: -1 }, open: [], sym: null, drawer: false, pending: true };
export function rvState() {
  if (!state.rv) state.rv = { ...RV0, ...store.get('rv', {}), drawer: false, sym: null };
  return state.rv;
}
function save() {
  const r = rvState();
  store.set('rv', { view: r.view, lvl: r.lvl, sel: r.sel, clk: r.clk, ghosts: r.ghosts, sort: r.sort, open: r.open });
  // the address carries the view, so reload, Back and a copied link land on the same place
  try { history.replaceState(null, '', linkTo('rotation', { v: r.view, lvl: r.lvl, g: r.sel || '', clk: r.clk !== 'auto' ? r.clk : '', sym: r.sym || '' })); } catch (e) { /* sandboxed */ }
}
/** links.js applyRoute: '#rotation?v=candidates&g=sector:healthcare&lvl=industry&clk=daily&sym=BHEL'. */
export function routeRotation(q) {
  const r = rvState();
  if (VIEWS.some((x) => x.v === q.get('v'))) r.view = q.get('v');
  if (q.get('lvl') === 'sector' || q.get('lvl') === 'industry') r.lvl = q.get('lvl');
  if (q.get('g')) r.sel = q.get('g');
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
let generation = null, source = null;
function load(url) {
  const hit = cache.get(url);
  if (hit) return hit;
  const entry = { loading: true };
  cache.set(url, entry);
  api(url).then((j) => { entry.data = j; }).catch((e) => { entry.error = e; })
    .finally(() => { entry.loading = false; if (state.tab === 'rotation') hooks.render(); });
  return entry;
}
/** Server-sent events: one event when the engine publishes; then every view reloads once from the new generation. */
function listen() {
  if (source || typeof EventSource === 'undefined' || window.MP_SNAPSHOT) return;
  source = new EventSource('/api/rotation/stream');
  source.addEventListener('snapshot', (e) => {
    let d = null;
    try { d = JSON.parse(e.data); } catch { return; }
    if (state.tab !== 'rotation') { source.close(); source = null; return; }
    if (generation !== null && d.generation !== generation) { cache.clear(); hooks.render(); }
    generation = d.generation;
  });
  source.onerror = () => { source.close(); source = null; setTimeout(() => { if (state.tab === 'rotation') listen(); }, 15000); };
}

// ---------------------------------------------------------------- the tab
export function renderRotation(el) {
  const r = rvState();
  listen();
  const wsUrl = `/api/rotation/workspace?${q(r.clk)}`;
  const ws = load(wsUrl);
  el.classList.add('rt');
  el.append(head(ws.data));
  if (ws.error) {
    el.append(h('div', { class: 'card pad rt-empty' }, h('h2', { text: ws.error.status === 503 ? 'The rotation engine has not published yet' : 'Rotation could not be loaded' }),
      h('p', { class: 'muted', text: ws.error.status === 503 ? 'It publishes a few seconds after start-up, once NSE end-of-day data is loaded. This page updates by itself.' : ws.error.message }),
      ws.error.data?.status?.detail ? h('p', { class: 'muted small', text: ws.error.data.status.detail }) : null,
      h('button', { type: 'button', class: 'btn sm', onclick: () => { cache.delete(wsUrl); hooks.render(); } }, icon(ICON.refresh, 13), 'Try again')));
    return;
  }
  if (!ws.data) { el.append(h('div', { class: 'card pad rt-empty', role: 'status' }, h('p', { class: 'muted', text: 'Loading the rotation workspace…' }))); return; }
  const d = ws.data, w = d.workspace;
  el.append(statusBar(d, w));
  if (r.view === 'radar') radarView(el, d, w);
  else if (r.view === 'explorer') explorerView(el, d, w);
  else candidatesView(el, d, w);
  if (r.drawer) el.append(drawer(d, w));
}

function head(d) {
  const r = rvState();
  const right = h('div', { class: 'rt-ctrls' },
    seg(VIEWS, r.view, (x) => set({ view: x }), 'Rotation view', 'lg'),
    seg(CLOCKS, r.clk, (x) => { set({ clk: x }); }, 'Clock'),
    h('button', { type: 'button', class: 'btn ghost sm', 'aria-expanded': String(!!r.drawer), onclick: () => set({ drawer: !r.drawer }) }, icon(ICON.info, 13), 'Model & data'));
  return h('div', { class: 'page-h rt-head' },
    h('div', {}, h('h1', { text: 'Rotation' }), h('p', { text: 'Where is leadership moving? Market context first, then sectors and industries, then a capped shortlist. Research evidence, not a forecast.' })),
    right);
}
function seg(opts, value, onpick, aria, cls = '') {
  return h('div', { class: 'seg ' + cls, role: 'group', 'aria-label': aria },
    ...opts.map((o) => h('button', { type: 'button', 'aria-pressed': String(o.v === value), class: o.v === value ? 'on' : '', title: o.title || null, onclick: () => onpick(o.v) }, o.t)));
}

function statusBar(d, w) {
  const c = d.clock || {}, row = w.row, snap = w.snapshot || {};
  const bits = [
    h('span', { class: 'rt-sb-k' }, row.provisional ? h('span', { class: 'rt-prov', text: 'PROVISIONAL' }) : h('span', { class: 'rt-final', text: 'COMPLETED' }),
      h('b', { text: new Date(row.session + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }) })),
    h('span', { text: row.provisional ? `Intraday reading to ${tShort(c.as_of || d.meta?.as_of) || '–'} IST` : 'Session close' }),
    h('span', { text: `Pre-market reading: ${dShort(row.pre_session)} close` }),
    snap.snapshot_id ? h('span', { text: `Snapshot ${snap.snapshot_id}${snap.replayed ? ' · replayed' : ' · recorded live'}${snap.corrected ? ' · corrected' : ''}` })
      : h('span', { class: 'warn', text: 'No stored snapshot for this session: computed from this generation’s rows' }),
    h('span', { class: 'muted', text: `Model ${w.versions.model} · ${w.versions.selection}` }),
  ];
  const warns = [];
  if (c.reason) warns.push(c.reason);
  if (row.provisional && w.impulse && w.impulse.status !== 'ok') warns.push('Rotation Impulse: ' + (w.impulse.detail || w.impulse.status));
  for (const n of w.notes || []) warns.push(n);
  if (d.requested_date && d.session !== d.requested_date) warns.push(`No session on ${dShort(d.requested_date)}: showing the newest session before it, ${dShort(d.session)}.`);
  return h('div', { class: 'rt-status' }, h('div', { class: 'rt-sb' }, ...bits),
    ...warns.map((t) => h('div', { class: 'note rt-warn' }, icon(ICON.alert, 14), h('span', { text: t }))));
}

// ---------------------------------------------------------------- 1 · Market & radar
function radarView(el, d, w) {
  const r = rvState();
  el.append(marketStrip(w));
  const groups = w.groups[r.lvl];
  const sel = groups.find((g) => g.id === r.sel) ? r.sel : null;
  const right = h('div', { class: 'rt-ctrls' },
    seg([{ v: 'sector', t: 'Sectors' }, { v: 'industry', t: 'Industries' }], r.lvl, (x) => set({ lvl: x, zoom: 1 }), 'Level'),
    h('label', { class: 'rt-tog' }, h('input', { type: 'checkbox', checked: r.ghosts, onchange: (e) => set({ ghosts: e.target.checked }) }), 'Pre-market → now'),
    h('button', { type: 'button', class: 'btn ghost sm', disabled: r.zoom === 1, onclick: () => set({ zoom: 1 }) }, 'Reset zoom'),
    h('button', { type: 'button', class: 'btn ghost sm', disabled: r.zoom >= 4, onclick: () => set({ zoom: Math.min(4, r.zoom * 2) }) }, 'Zoom in'));
  const range = w.radar.ranges[r.lvl];
  const card = h('section', { class: 'card rt-radar-card' },
    h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: `Rotation radar · ${r.lvl === 'sector' ? 'sectors' : 'industries'}` }),
      h('p', { text: `X: ${w.radar.axes.x}. Y: ${w.radar.axes.y}. Circle area: effective number of positive contributors (N_eff). Axes fixed from the ${range.sessions} completed sessions ${dShort(range.from)} – ${dShort(range.to)}; they do not move while the session trades.` })), right),
    h('div', { class: 'rt-radar-wrap' }, radar(groups, range, sel, w), radarLegend()));
  const side = h('div', { class: 'rt-radar-side' }, rankTable(groups, sel, w));
  el.append(h('div', { class: 'rt-grid2' }, card, side));
  if (sel) el.append(groupPanel(sel, w));
  el.append(breadthStrip(w));
}

function marketStrip(w) {
  const m = w.market, rg = m.regime || {}, pre = m.regime_pre || {};
  const tile = (k, val, sub, title) => h('div', { class: 'rt-tile', title: title || null }, h('div', { class: 'rt-tk', text: k }), h('div', { class: 'rt-tv', text: val }), sub ? h('div', { class: 'rt-ts', text: sub }) : null);
  const ret = rg.return_20_pct || {};
  return h('section', { class: 'card rt-market' },
    h('div', { class: 'rt-mk-h' }, h('div', { class: 'rt-tk', text: 'Market regime' }), h('div', { class: 'rt-regime', text: rg.label || '–' }),
      h('div', { class: 'rt-ts', text: pre.label && pre.label !== rg.label ? `Pre-market: ${pre.label}` : 'Same as pre-market' }),
      h('details', { class: 'rt-rule' }, h('summary', { text: 'How the label is set' }), h('div', { class: 'rt-ts muted', text: rg.label_rule || '' }))),
    h('div', { class: 'rt-tiles' },
      tile('Universe today', sg(m.today_return_pct, 2, '%'), 'Equal-weight tracked universe'),
      tile('20-session return', sg(ret.universe_equal_weight, 1, '%'), `Nifty 50 ${sg(ret.nifty_50, 1, '%')} · pre-market ${sg((pre.return_20_pct || {}).universe_equal_weight, 1, '%')}`),
      tile('Absolute breadth', nf(rg.breadth_absolute_20_pct, 0, '%'), `Stocks up over 20 sessions · pre-market ${nf(pre.breadth_absolute_20_pct, 0, '%')}`),
      tile('Sectors up', rg.sectors_up_20 || '–', `20 sessions · N_eff ${nf(rg.sector_concentration_n_eff, 1)}`),
      tile('Market M / E', `${nf(m.M)} / ${nf(m.E)}`, 'Momentum / emergence of the universe'),
      tile('India VIX', nf(rg.india_vix, 1), `20-session change ${sg(rg.india_vix_change_20_pct, 1, '%')} · context only`)));
}

function radarLegend() {
  const k = (st) => h('span', { class: 'rt-lk', style: { '--c': v(GROUP_STATE[st].c) } }, h('i', { class: 'rt-dot ' + GROUP_STATE[st].shape }), GROUP_STATE[st].t);
  return h('div', { class: 'rt-legend' }, ...Object.keys(GROUP_STATE).map(k),
    h('span', { class: 'rt-lk' }, h('i', { class: 'rt-dot ghost' }), 'Pre-market position'),
    h('span', { class: 'rt-lk' }, h('i', { class: 'rt-dot pin' }), 'Outside the axes (pinned to the edge)'));
}

/** The phase-space map: fixed axes, zero lines, quadrant aids, N_eff area, ghost + vector, trail of the selection. */
function radar(groups, range, sel, w) {
  const r = rvState();
  const W = 760, H = 520, L = 54, R = 18, T = 18, B = 44, pw = W - L - R, ph = H - T - B;
  const z = r.zoom, sg0 = groups.find((g) => g.id === sel);
  const cx = z > 1 && sg0 && isNum(sg0.x) ? sg0.x : 0, cy = z > 1 && sg0 && isNum(sg0.y) ? sg0.y : 0;
  const rx = range.x / z, ry = range.y / z;
  const X = (x) => L + ((x - (cx - rx)) / (2 * rx)) * pw, Y = (y) => T + (1 - (y - (cy - ry)) / (2 * ry)) * ph;
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'rt-radar', role: 'img', 'aria-label': 'Rotation radar' });
  const g0 = s('g', {}, svg);
  // quadrant reading aids (sign only)
  const zx = Math.min(Math.max(X(0), L), L + pw), zy = Math.min(Math.max(Y(0), T), T + ph);
  const quad = [[L, T, zx - L, zy - T, 'focus', 'Improving'], [zx, T, L + pw - zx, zy - T, 'up', 'Leading'], [zx, zy, L + pw - zx, T + ph - zy, 'warn', 'Weakening'], [L, zy, zx - L, T + ph - zy, 'down', 'Lagging']];
  for (const [x, y, ww, hh, c, t] of quad) {
    if (ww <= 0 || hh <= 0) continue;
    s('rect', { x, y, width: ww, height: hh, fill: mixc(c, 5) }, g0);
    const tx = t === 'Improving' || t === 'Lagging' ? x + 8 : x + ww - 8, ty = t === 'Improving' || t === 'Leading' ? y + 16 : y + hh - 8;
    s('text', { x: tx, y: ty, 'text-anchor': t === 'Improving' || t === 'Lagging' ? 'start' : 'end', class: 'rt-quad', text: t }, g0);
  }
  // grid and ticks
  const ticks = (lo, hi) => { const span = hi - lo, step = [0.25, 0.5, 1, 2, 2.5, 5, 10, 20].find((s0) => span / s0 <= 8) || 50; const out = []; for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) out.push(+t.toFixed(4)); return out; };
  for (const t of ticks(cx - rx, cx + rx)) { s('line', { x1: X(t), x2: X(t), y1: T, y2: T + ph, class: t === 0 ? 'rt-zero' : 'rt-gl' }, g0); s('text', { x: X(t), y: T + ph + 16, 'text-anchor': 'middle', class: 'rt-tick', text: sg(t, t % 1 ? 1 : 0, '%') }, g0); }
  for (const t of ticks(cy - ry, cy + ry)) { s('line', { y1: Y(t), y2: Y(t), x1: L, x2: L + pw, class: t === 0 ? 'rt-zero' : 'rt-gl' }, g0); s('text', { x: L - 8, y: Y(t) + 4, 'text-anchor': 'end', class: 'rt-tick', text: sg(t, t % 1 ? 1 : 0) }, g0); }
  s('text', { x: L + pw / 2, y: H - 6, 'text-anchor': 'middle', class: 'rt-axis', text: 'Relative strength, 20 sessions (%) →' }, g0);
  s('text', { x: 14, y: T + ph / 2, 'text-anchor': 'middle', class: 'rt-axis', transform: `rotate(-90 14 ${T + ph / 2})`, text: 'Relative acceleration (pp) →' }, g0);
  // marks
  const clampP = (x, y) => { const px = X(x), py = Y(y); const ox = px < L ? -1 : px > L + pw ? 1 : 0, oy = py < T ? -1 : py > T + ph ? 1 : 0; return [Math.min(Math.max(px, L + 6), L + pw - 6), Math.min(Math.max(py, T + 6), T + ph - 6), ox, oy]; };
  const rad = (n) => (isNum(n) ? 3.5 + 3.4 * Math.sqrt(Math.max(0, n)) : 4);
  const visible = groups.filter((g) => !g.thin && isNum(g.x) && isNum(g.y));
  const hidden = groups.length - visible.length;
  const layer = s('g', {}, svg), ghosts = s('g', {}, svg), trailG = s('g', {}, svg), labels = s('g', {}, svg);
  const order = [...visible].sort((a, b) => (b.n_eff ?? 0) - (a.n_eff ?? 0));  // big ones under small ones
  const placed = [];
  const top = new Set([...visible].sort((a, b) => (b.E ?? -1) - (a.E ?? -1)).slice(0, r.lvl === 'sector' ? 18 : 8).map((g) => g.id));
  for (const g of order) {
    const st0 = GROUP_STATE[g.state] || GROUP_STATE.neutral, col = v(st0.c), on = g.id === sel;
    const [px, py, ox, oy] = clampP(g.x, g.y), out = ox || oy, rr = rad(g.n_eff);
    if (r.ghosts && isNum(g.x_pre) && isNum(g.y_pre) && (r.lvl === 'sector' || on || top.has(g.id))) {
      const [gx, gy] = clampP(g.x_pre, g.y_pre);
      s('circle', { cx: gx, cy: gy, r: Math.max(3, rr * 0.7), class: 'rt-ghost' + (on ? ' on' : '') }, ghosts);
      if (Math.hypot(px - gx, py - gy) > 3) arrowLine(ghosts, gx, gy, px, py, 'rt-vec' + (on ? ' on' : ''));
    }
    const fill = st0.shape === 'solid' ? col : st0.shape === 'soft' ? mixc(st0.c, 45, 'surface') : 'transparent';
    const mark = s('g', { class: 'rt-mark' + (on ? ' on' : '') + (sel && !on ? ' dim' : ''), tabindex: 0, role: 'button', 'aria-label': `${g.name}: RS20 ${sg(g.x, 2, '%')}, acceleration ${sg(g.y, 2)}, ${st0.t}` }, layer);
    s('circle', { cx: px, cy: py, r: Math.max(rr, 11), class: 'rt-hit' }, mark);
    if (isNum(g.n_eff) && g.n_eff <= 0) s('circle', { cx: px, cy: py, r: 4, class: 'rt-zero-c', stroke: col }, mark);
    else s('circle', { cx: px, cy: py, r: rr, fill, stroke: col, 'stroke-width': on ? 2.5 : 1.5, 'stroke-dasharray': st0.shape === 'dash' ? '3 2' : null, class: 'rt-dotm' }, mark);
    if (out) s('path', { d: pinPath(px, py, ox, oy), class: 'rt-pin', fill: col }, mark);
    const pick = () => set({ sel: on ? null : g.id });
    mark.addEventListener('click', pick);
    mark.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
    hover(mark, () => groupTip(g, out));
    if (on || top.has(g.id) || out) placeLabel(labels, placed, px, py, rr, g.name, on);
  }
  if (sg0) trail(trailG, sg0, clampP);
  const note = hidden ? h('div', { class: 'rt-radar-note', text: `${hidden} thin or unmeasured group${hidden === 1 ? '' : 's'} not plotted (see the ranked list).` }) : null;
  return h('div', {}, svg, note);
}
function arrowLine(g, x1, y1, x2, y2, cls) {
  s('line', { x1, y1, x2, y2, class: cls }, g);
  const a = Math.atan2(y2 - y1, x2 - x1), k = 6;
  s('path', { d: `M${x2} ${y2}L${x2 - k * Math.cos(a - 0.45)} ${y2 - k * Math.sin(a - 0.45)}M${x2} ${y2}L${x2 - k * Math.cos(a + 0.45)} ${y2 - k * Math.sin(a + 0.45)}`, class: cls }, g);
}
function pinPath(x, y, ox, oy) {
  const a = Math.atan2(oy, ox), k = 7, bx = x + Math.cos(a) * 9, by = y + Math.sin(a) * 9;
  return `M${bx + Math.cos(a) * k} ${by + Math.sin(a) * k}L${bx + Math.cos(a + 2.2) * k} ${by + Math.sin(a + 2.2) * k}L${bx + Math.cos(a - 2.2) * k} ${by + Math.sin(a - 2.2) * k}Z`;
}
function placeLabel(g, placed, x, y, rr, text, on) {
  const w = Math.min(160, 6.2 * text.length), hh = 13;
  const tries = [[x + rr + 4, y + 4, 'start'], [x - rr - 4, y + 4, 'end'], [x, y - rr - 5, 'middle'], [x, y + rr + 13, 'middle']];
  for (const [tx, ty, anc] of tries) {
    const x0 = anc === 'start' ? tx : anc === 'end' ? tx - w : tx - w / 2, box = [x0, ty - hh + 3, x0 + w, ty + 3];
    if (box[0] < 2 || box[2] > 758) continue;
    if (placed.some((b) => !(box[2] < b[0] || box[0] > b[2] || box[3] < b[1] || box[1] > b[3]))) continue;
    placed.push(box);
    s('text', { x: tx, y: ty, 'text-anchor': anc, class: 'rt-lbl' + (on ? ' on' : ''), text: text.length > 26 ? text.slice(0, 25) + '…' : text }, g);
    return;
  }
}
function trail(g, grp, clampP) {
  const pts = (grp.trail || []).map((p) => (p ? clampP(p[1], p[2]) : null));
  pts.push(clampP(grp.x, grp.y));
  let prev = null;
  pts.forEach((p, i) => {
    if (!p) { prev = null; return; }
    const op = 0.25 + 0.75 * (i / (pts.length - 1));
    if (prev) { if (i === pts.length - 1) arrowLine(g, prev[0], prev[1], p[0], p[1], 'rt-trail last'); else s('line', { x1: prev[0], y1: prev[1], x2: p[0], y2: p[1], class: 'rt-trail', style: `opacity:${op}` }, g); }
    if (i < pts.length - 1) s('circle', { cx: p[0], cy: p[1], r: 2.6, class: 'rt-trail-p', style: `opacity:${op}` }, g);
    prev = p;
  });
}
function groupTip(g, out) {
  const st0 = GROUP_STATE[g.state] || {};
  return [`${g.name}`, [
    { color: v(st0.c || 'ink3'), label: 'State', value: st0.t || g.state },
    { label: 'RS 20 sessions', value: sg(g.x, 2, '%') + (out ? ' (outside the axes)' : '') },
    { label: 'RS 5 sessions', value: sg(g.rs5, 2, '%') },
    { label: 'Acceleration', value: sg(g.y, 2, ' pp') + `  (pre-market ${sg(g.y_pre, 2)})` },
    { label: 'Emergence E', value: `${nf(g.E)}  (${sg(dch(g.E, g.E_pre), 0)})` },
    { label: 'Momentum M', value: `${nf(g.M)}  (${sg(dch(g.M, g.M_pre), 0)})` },
    { label: 'Breadth', value: `${nf(g.breadth, 0, '%')}  (${sg(g.breadth_change_5, 0, ' pp')} over 5)` },
    { label: 'Positive contributors', value: isNum(g.n_eff) ? (g.n_eff <= 0 ? '0 (none)' : nf(g.n_eff, 1)) : '–' },
    { label: 'Valid / eligible', value: `${g.valid} / ${g.eligible}` },
  ], 'Click to select; the trail shows the last 8 completed sessions.'];
}

/** Companion ranked list: the same groups and the same selection as the radar. */
function rankTable(groups, sel, w) {
  const r = rvState();
  let rows = groups;
  if (r.lvl === 'industry' && sel && sel.startsWith('sector:')) rows = rows.filter((g) => g.parent_id === sel);
  const cols = [
    { k: 'name', t: r.lvl === 'sector' ? 'Sector' : 'Industry', get: (g) => g.name, cell: (g) => h('td', { class: 'rt-nm' }, h('span', { class: 'rt-dot-i', style: { '--c': v((GROUP_STATE[g.state] || GROUP_STATE.neutral).c) } }), g.name, g.thin ? h('span', { class: 'badge', text: 'THIN' }) : null) },
    { k: 'E', t: 'E', title: 'Emergence (group score, 0–100) and its change since the pre-market reading', get: (g) => g.E, cell: (g) => numCell(g.E, dch(g.E, g.E_pre)) },
    { k: 'M', t: 'M', title: 'Momentum (0–100) and change since pre-market', get: (g) => g.M, cell: (g) => numCell(g.M, dch(g.M, g.M_pre)) },
    { k: 'rs5', t: 'RS5', title: 'Relative strength, 5 sessions (%)', get: (g) => g.rs5, cell: (g) => h('td', { class: 'r', text: sg(g.rs5, 1) }) },
    { k: 'x', t: 'RS20', title: 'Relative strength, 20 sessions (%)', get: (g) => g.x, cell: (g) => h('td', { class: 'r', text: sg(g.x, 1) }) },
    { k: 'y', t: 'Acc', title: 'Relative acceleration (pp)', get: (g) => g.y, cell: (g) => h('td', { class: 'r', text: sg(g.y, 1) }) },
    { k: 'breadth', t: 'Breadth', title: 'Share of valid members beating the universe over 20 sessions, and its 5-session change (pp)', get: (g) => g.breadth, cell: (g) => h('td', { class: 'r' }, nf(g.breadth, 0, '%'), h('span', { class: 'rt-d', text: ' ' + sg(g.breadth_change_5, 0) })) },
    { k: 'valid', t: 'Valid', title: 'Valid / eligible members today', get: (g) => g.valid, cell: (g) => h('td', { class: 'r muted2', text: `${g.valid}/${g.eligible}` }) },
  ];
  if (w.impulse && w.impulse.status === 'ok') cols.splice(3, 0, { k: 'imp', t: 'Imp', title: 'Rotation Impulse today (intraday research diagnostic, 50 = neutral)', get: (g) => g.impulse?.score ?? null, cell: (g) => h('td', { class: 'r', title: g.impulse?.note || '', text: nf(g.impulse?.score) }) });
  const sort = r.sort || { k: 'E', d: -1 }, col = cols.find((c) => c.k === sort.k) || cols[1];
  rows = [...rows].sort((a, b) => { const x = col.get(a), y = col.get(b); if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1; return (typeof x === 'string' ? x.localeCompare(y) : x - y) * sort.d; });
  const tb = h('tbody', {});
  for (const g of rows) {
    const tr = h('tr', { class: 'rt-row' + (g.id === sel ? ' on' : ''), tabindex: 0, onclick: () => set({ sel: g.id === sel ? null : g.id }), onkeydown: (e) => { if (e.key === 'Enter') set({ sel: g.id === sel ? null : g.id }); } }, ...cols.map((c) => c.cell(g)));
    tb.append(tr);
  }
  const thead = h('thead', {}, h('tr', {}, ...cols.map((c) => h('th', { class: c.k === 'name' ? '' : 'r', title: c.title || null, 'aria-sort': c.k === sort.k ? (sort.d > 0 ? 'ascending' : 'descending') : null },
    h('button', { type: 'button', class: 'rt-th', onclick: () => set({ sort: { k: c.k, d: c.k === sort.k ? -sort.d : c.k === 'name' ? 1 : -1 } }) }, c.t, c.k === sort.k ? (sort.d > 0 ? ' ▲' : ' ▼') : '')))));
  const sub = r.lvl === 'industry' && sel && sel.startsWith('sector:') ? `Industries of ${w.groups.sector.find((g) => g.id === sel)?.name || 'the sector'}` : 'Ranked by the column you pick; changes are against the pre-market reading.';
  return h('section', { class: 'card rt-rank' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: 'Ranked list' }), h('p', { text: sub }))),
    h('div', { class: 'rt-tbl-wrap' }, h('table', { class: 'rt-tbl' }, thead, tb)));
}
function numCell(x, d) { return h('td', { class: 'r' }, h('b', { text: nf(x) }), h('span', { class: 'rt-d' + (isNum(d) && d > 0 ? ' up' : isNum(d) && d < 0 ? ' down' : ''), text: isNum(d) ? ' ' + sg(d, 0) : '' })); }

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

// ---------------------------------------------------------------- the linked group panel
function groupPanel(gid, w) {
  const r = rvState();
  const url = `/api/rotation/group/${encodeURIComponent(gid)}?${q(r.clk)}`;
  const e = load(url), lvl = gid.split(':')[0];
  const g = (w.groups[lvl] || []).find((x) => x.id === gid);
  const box = h('section', { class: 'card rt-gp' });
  const st0 = GROUP_STATE[g?.state] || GROUP_STATE.neutral;
  box.append(h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', {}, g ? g.name : gid, ' ', chip(g?.state, GROUP_STATE)),
    h('p', { text: `${lvl === 'sector' ? 'Sector' : lvl === 'industry' ? 'Industry' : 'Group'} · pre-market (previous close) against now. Group scores are computed from constituent evidence, never averaged from stock scores.` })),
  h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Close the group panel', onclick: () => set({ sel: null }) }, icon(ICON.close, 14))));
  if (g) {
    const cmp = (k, now, pre, d = 0, unit = '') => h('div', { class: 'rt-cmp' }, h('div', { class: 'rt-tk', text: k }), h('div', { class: 'rt-tv', text: nf(now, d, unit) }),
      h('div', { class: 'rt-ts' }, `pre-market ${nf(pre, d, unit)} · `, h('b', { class: isNum(now) && isNum(pre) ? (now - pre > 0 ? 'up' : now - pre < 0 ? 'down' : '') : '', text: sg(dch(now, pre), d, unit === '%' ? ' pp' : '') })));
    box.append(h('div', { class: 'rt-cmps' }, cmp('Emergence E', g.E, g.E_pre), cmp('Momentum M', g.M, g.M_pre), cmp('Participation P', g.P, g.P_pre), cmp('Breadth', g.breadth, g.breadth_pre, 0, '%'),
      h('div', { class: 'rt-cmp' }, h('div', { class: 'rt-tk', text: 'State' }), h('div', { class: 'rt-tv sm', text: st0.t }), h('div', { class: 'rt-ts', text: g.state_pre && g.state_pre !== g.state ? `pre-market ${(GROUP_STATE[g.state_pre] || {}).t || g.state_pre}` : 'unchanged since pre-market' })),
      h('div', { class: 'rt-cmp' }, h('div', { class: 'rt-tk', text: 'Impulse' }), h('div', { class: 'rt-tv sm', text: isNum(g.impulse?.score) ? nf(g.impulse.score) : '–' }), h('div', { class: 'rt-ts', text: g.impulse ? g.impulse.note || '50 = neutral; research diagnostic' : (w.impulse?.detail || 'Intraday only (research diagnostic)') }))));
    box.append(h('p', { class: 'rt-sum', text: groupSentence(g) }));
  }
  if (e.error) { box.append(h('p', { class: 'muted pad', text: `The group detail could not be loaded: ${e.error.message}` })); return box; }
  if (!e.data) { box.append(h('p', { class: 'muted pad', text: 'Loading the group detail…' })); return box; }
  const gd = e.data.group;
  const charts = h('div', { class: 'rt-gp-charts' },
    miniChart('Relative strength (%)', gd.series, [{ k: 'rs20', t: 'RS 20', c: 'price' }, { k: 'rs5', t: 'RS 5', c: 'focus' }], { zero: true, unit: '%' }),
    miniChart('Breadth (% of valid members beating the universe)', gd.series, [{ k: 'breadth', t: 'Breadth', c: 'accent' }], { min: 0, max: 100, unit: '%' }),
    miniChart('Emergence and momentum (0–100)', gd.series, [{ k: 'E', t: 'E', c: 'focus' }, { k: 'M', t: 'M', c: 'up' }], { min: 0, max: 100, mid: 50 }));
  box.append(charts);
  const conc = gd.concentration || {};
  const members = h('div', { class: 'rt-contrib' }, h('h3', { text: 'Who carries it: contribution to the group’s 20-session relative strength' }),
    h('p', { class: 'muted small', text: `Each valid member adds its RS20 ÷ ${conc.valid} (pp). Effective positive contributors ${nf(conc.n_eff, 1)}; the largest positive contributor carries ${isNum(conc.top_share) ? Math.round(conc.top_share * 100) + '%' : '–'} of the positive total.` }),
    contribBars(gd.members, w));
  const kids = gd.children && gd.children.length ? h('div', { class: 'rt-kids' }, h('h3', { text: 'Industries in this sector' }),
    h('table', { class: 'rt-tbl' }, h('thead', {}, h('tr', {}, ...['Industry', 'State', 'E', 'M', 'RS5', 'RS20', 'Breadth', 'Valid'].map((t, i) => h('th', { class: i > 1 ? 'r' : '', text: t })))),
      h('tbody', {}, ...[...gd.children].sort((a, b) => (b.E ?? -1) - (a.E ?? -1)).map((c) => h('tr', { class: 'rt-row', tabindex: 0, onclick: () => set({ lvl: 'industry', sel: c.id }) },
        h('td', { class: 'rt-nm', text: c.name }), h('td', {}, chip(c.state, GROUP_STATE)), h('td', { class: 'r', text: nf(c.E) }), h('td', { class: 'r', text: nf(c.M) }),
        h('td', { class: 'r', text: sg(c.rs5, 1) }), h('td', { class: 'r', text: sg(c.rs20, 1) }), h('td', { class: 'r', text: nf(c.breadth, 0, '%') }), h('td', { class: 'r muted2', text: String(c.valid) + (c.thin ? ' · thin' : '') })))))) : null;
  box.append(h('div', { class: 'rt-gp-low' }, members, kids));
  return box;
}
function groupSentence(g) {
  const st0 = (GROUP_STATE[g.state] || {}).t || g.state, bits = [];
  bits.push(`${g.name} is ${st0.toLowerCase()}`);
  if (isNum(g.x)) bits.push(`${g.x >= 0 ? 'ahead of' : 'behind'} the equal-weight universe by ${Math.abs(g.x).toFixed(1)}% over 20 sessions`);
  if (isNum(g.y)) bits.push(`with relative acceleration of ${sg(g.y, 1)} pp`);
  let t = bits.join(', ') + '.';
  if (isNum(g.breadth)) t += ` ${Math.round(g.breadth)}% of its ${g.valid} valid members beat the universe${isNum(g.breadth_change_5) ? ` (${sg(g.breadth_change_5, 0)} pp over 5 sessions, same members)` : ''}.`;
  if (isNum(g.E) && isNum(g.E_pre)) t += ` Emergence ${Math.round(g.E)} against ${Math.round(g.E_pre)} at the previous close.`;
  return t;
}
function contribBars(members, w) {
  const vals = members.filter((m) => isNum(m.contribution)).map((m) => Math.abs(m.contribution));
  const mx = Math.max(0.01, ...vals);
  const list = h('div', { class: 'rt-cb' });
  for (const m of members) {
    const c = m.contribution, b = w.stocks[m.symbol];
    list.append(h('div', { class: 'rt-cb-r' + (m.valid ? '' : ' na') },
      h('a', { href: '#', class: 'rt-sym', text: m.symbol, onclick: (e) => { e.preventDefault(); openStock(m.symbol); } }),
      h('span', { class: 'rt-cb-bar' }, isNum(c) ? h('i', { class: c >= 0 ? 'pos' : 'neg', style: { width: (50 * Math.abs(c)) / mx + '%', [c >= 0 ? 'left' : 'right']: '50%' } }) : null),
      h('span', { class: 'r', text: isNum(c) ? sg(c, 2) : 'not valid' }),
      h('span', { class: 'r muted2', text: `M ${nf(m.M)}` }),
      b && b.bucket ? bucketChip(b.bucket, b.label) : h('span', {})));
  }
  return list;
}

/** A small line chart with a crosshair: one axis, a legend for two series, provisional last point hollow. */
function miniChart(title, series, keys, o = {}) {
  const W = 320, H = 150, L = 34, R = 8, T = 10, B = 22, pw = W - L - R, ph = H - T - B;
  const all = series.flatMap((p) => keys.map((k) => p[k.k])).filter(isNum);
  let lo = o.min ?? Math.min(0, ...all), hi = o.max ?? Math.max(0, ...all);
  if (o.zero) { const m = Math.max(Math.abs(lo), Math.abs(hi), 0.5); lo = -m * 1.1; hi = m * 1.1; }
  if (hi - lo < 1e-9) hi = lo + 1;
  const X = (i) => L + (series.length > 1 ? (i / (series.length - 1)) * pw : pw / 2), Y = (y) => T + (1 - (y - lo) / (hi - lo)) * ph;
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'rt-mini', role: 'img', 'aria-label': title });
  for (const t of [lo, (lo + hi) / 2, hi]) { s('line', { x1: L, x2: L + pw, y1: Y(t), y2: Y(t), class: 'rt-gl' }, svg); s('text', { x: L - 5, y: Y(t) + 3, 'text-anchor': 'end', class: 'rt-tick', text: nf(t, Math.abs(hi - lo) < 6 ? 1 : 0) }, svg); }
  if (o.zero || o.mid != null) { const z = o.zero ? 0 : o.mid; s('line', { x1: L, x2: L + pw, y1: Y(z), y2: Y(z), class: 'rt-zero' }, svg); }
  [0, series.length - 1].forEach((i) => series[i] && s('text', { x: X(i), y: H - 6, 'text-anchor': i ? 'end' : 'start', class: 'rt-tick', text: dShort(series[i].session) }, svg));
  for (const k of keys) {
    let d = '', pen = false;
    series.forEach((p, i) => { const y = p[k.k]; if (!isNum(y)) { pen = false; return; } d += `${pen ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(y).toFixed(1)}`; pen = true; });
    s('path', { d, fill: 'none', stroke: v(k.c), 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }, svg);
    const last = series.length - 1;
    if (isNum(series[last]?.[k.k])) s('circle', { cx: X(last), cy: Y(series[last][k.k]), r: 3.2, fill: v(k.c), stroke: v('surface'), 'stroke-width': 1.5 }, svg);
  }
  const cross = s('line', { y1: T, y2: T + ph, class: 'rt-cross', visibility: 'hidden' }, svg);
  const hit = s('rect', { x: L, y: T, width: pw, height: ph, fill: 'transparent' }, svg);
  hit.addEventListener('pointermove', (e) => {
    const bb = svg.getBoundingClientRect(), x = ((e.clientX - bb.left) / bb.width) * W, i = Math.max(0, Math.min(series.length - 1, Math.round(((x - L) / pw) * (series.length - 1))));
    cross.setAttribute('x1', X(i)); cross.setAttribute('x2', X(i)); cross.setAttribute('visibility', 'visible');
    tip.show(e, dShort(series[i].session), keys.map((k) => ({ color: v(k.c), label: k.t, value: nf(series[i][k.k], 1, o.unit || '') })));
  });
  hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); tip.hide(); });
  return h('div', { class: 'rt-mini-w' }, h('div', { class: 'rt-mini-h' }, h('b', { text: title }),
    keys.length > 1 ? h('span', { class: 'rt-mini-lg' }, ...keys.map((k) => h('span', { class: 'rt-lk' }, h('i', { class: 'ln', style: { background: v(k.c) } }), k.t))) : null), svg);
}

// ---------------------------------------------------------------- 2 · Sector & industry explorer
function explorerView(el, d, w) {
  const r = rvState();
  const open = new Set(r.open || []);
  const sectors = [...w.groups.sector].sort((a, b) => (b.E ?? -1) - (a.E ?? -1));
  const inds = w.groups.industry;
  const tb = h('tbody', {});
  const cells = (g, ind) => [
    h('td', { class: 'rt-nm' + (ind ? ' ind' : '') }, ind ? null : h('button', { type: 'button', class: 'rt-fold', 'aria-expanded': String(open.has(g.id)), 'aria-label': (open.has(g.id) ? 'Fold ' : 'Unfold ') + g.name,
      onclick: (e) => { e.stopPropagation(); open.has(g.id) ? open.delete(g.id) : open.add(g.id); set({ open: [...open] }); } }, open.has(g.id) ? '▾' : '▸'),
    h('span', { class: 'rt-dot-i', style: { '--c': v((GROUP_STATE[g.state] || GROUP_STATE.neutral).c) } }), g.name, g.thin ? h('span', { class: 'badge', text: 'THIN' }) : null),
    h('td', {}, chip(g.state, GROUP_STATE)), numCell(g.E, dch(g.E, g.E_pre)), numCell(g.M, dch(g.M, g.M_pre)), numCell(g.P, dch(g.P, g.P_pre)),
    h('td', { class: 'r', text: sg(g.rs5, 1) }), h('td', { class: 'r', text: sg(g.x, 1) }), h('td', { class: 'r', text: sg(g.y, 1) }),
    h('td', { class: 'r' }, nf(g.breadth, 0, '%'), h('span', { class: 'rt-d', text: ' ' + sg(g.breadth_change_5, 0) })),
    h('td', { class: 'r', text: isNum(g.n_eff) ? nf(g.n_eff, 1) : '–' }), h('td', { class: 'r muted2', text: `${g.valid}/${g.eligible}` })];
  for (const g of sectors) {
    tb.append(h('tr', { class: 'rt-row' + (g.id === r.sel ? ' on' : ''), tabindex: 0, onclick: () => set({ sel: g.id === r.sel ? null : g.id }) }, ...cells(g, false)));
    if (open.has(g.id)) for (const c of inds.filter((x) => x.parent_id === g.id).sort((a, b) => (b.E ?? -1) - (a.E ?? -1))) tb.append(h('tr', { class: 'rt-row sub' + (c.id === r.sel ? ' on' : ''), tabindex: 0, onclick: () => set({ sel: c.id === r.sel ? null : c.id }) }, ...cells(c, true)));
  }
  const head = h('thead', {}, h('tr', {}, ...['Sector / industry', 'State', 'E', 'M', 'P', 'RS5', 'RS20', 'Acc', 'Breadth', 'N_eff', 'Valid'].map((t, i) => h('th', { class: i > 1 ? 'r' : '', text: t }))));
  el.append(h('section', { class: 'card' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: 'Sectors and their industries' }),
    h('p', { text: 'Follow the strongest evidence down the hierarchy. Raw returns and breadth sit beside the scores; changes are against the pre-market reading. Select a row for its trajectory, breadth and members.' })),
  h('div', { class: 'card-hr' }, h('button', { type: 'button', class: 'btn ghost sm', onclick: () => set({ open: open.size ? [] : sectors.map((g) => g.id) }) }, open.size ? 'Fold all' : 'Unfold all'))),
  h('div', { class: 'rt-tbl-wrap' }, h('table', { class: 'rt-tbl rt-tree' }, head, tb))));
  if (r.sel && (w.groups.sector.some((g) => g.id === r.sel) || inds.some((g) => g.id === r.sel))) el.append(groupPanel(r.sel, w));
}

// ---------------------------------------------------------------- 3 · Candidates
function candidatesView(el, d, w) {
  const r = rvState(), c = w.candidates, rows = {};
  for (const b of Object.keys(c.buckets)) for (const x of c.buckets[b]) rows[x.symbol] = x;
  const stocks = w.stocks;
  const live = c.live;
  const liveRows = live ? live.live : null;
  const shortNow = liveRows ? liveRows.filter((m) => !['removed', 'pending'].includes(m.status)).map((m) => m.symbol) : c.shortlist;
  const copy = () => {
    const text = shortNow.map((x) => 'NSE:' + x).join(',');
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(() => toast(`Copied ${shortNow.length} symbol${shortNow.length === 1 ? '' : 's'} for a watchlist.`)).catch(() => toast(text));
  };
  // the two perspectives
  const preList = h('div', { class: 'rt-list' }, ...(c.premarket_shortlist.length ? c.premarket_shortlist.map((sym, i) => listRow(sym, i + 1, stocks[sym], null, rows[sym], true)) : [h('p', { class: 'muted small', text: 'No stock qualified at the previous close. There is no minimum: an empty list is a valid answer.' })]));
  const nowTitle = liveRows ? (w.row.provisional ? 'Live shortlist' : 'Live shortlist as recorded') : 'Shortlist at the close';
  const nowList = h('div', { class: 'rt-list' }, ...(liveRows ? liveRows.map((m) => listRow(m.symbol, null, stocks[m.symbol], m, rows[m.symbol]))
    : c.shortlist.length ? c.shortlist.map((sym, i) => listRow(sym, i + 1, stocks[sym], null, rows[sym])) : [h('p', { class: 'muted small', text: 'No stock qualifies at this reading.' })]));
  el.append(h('div', { class: 'rt-grid2 eq' },
    h('section', { class: 'card rt-lists' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: 'Pre-market shortlist' }),
      h('p', { text: `Frozen: the shortlist of the previous completed session (${dShort(w.row.pre_session)} close). Nothing during the day changes it.` }))), preList),
    h('section', { class: 'card rt-lists' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: nowTitle }),
      h('p', { text: liveRows ? `Updated at each completed 15-minute reading: a stock enters after qualifying for ${w.policy.transitions.confirm_minutes} minutes and leaves after failing the eased exit test for ${w.policy.transitions.remove_minutes} minutes (at once on a hard failure). Provisional until the close.` : 'The shortlist of this completed reading. Intraday transitions were not recorded for this session.' })),
    h('div', { class: 'card-hr' }, h('button', { type: 'button', class: 'btn sm', disabled: !shortNow.length, onclick: copy }, icon(ICON.export, 13), 'Copy watchlist'))), nowList)));
  // funnel and journal
  el.append(h('div', { class: 'rt-grid2' }, funnel(c.funnel), journal(c.journal, w)));
  // the four buckets (and early observation)
  for (const b of ['emerging', 'leadership', 'extended', 'fading', 'early_observation']) el.append(bucketCard(b, c.buckets[b] || [], w));
  if (r.sym) setTimeout(() => { const row = document.querySelector(`[data-sym="${CSS.escape(r.sym)}"]`); if (row) { row.scrollIntoView({ block: 'center' }); row.classList.add('flash'); } }, 0);
}
const STATUS = { existing: ['Existing', 'ink3'], new: ['New', 'focus'], strengthening: ['Strengthening', 'up'], deteriorating: ['Deteriorating', 'warn'], removed: ['Removed', 'down'], pending: ['Pending', 'ink3'] };
function listRow(sym, rank, idx, member, row, pre = false) {
  const st0 = member ? STATUS[member.status] : null;
  const nowTxt = pre && idx ? `now: ${idx.bucket ? (LABEL[idx.label] || BUCKET[idx.bucket].t) : 'not classified'}` : null;
  return h('div', { class: 'rt-lr' + (member && member.status === 'removed' ? ' gone' : '') + (member && member.status === 'pending' ? ' pend' : ''), 'data-sym': sym },
    h('span', { class: 'rt-rank', text: rank ? String(rank) : '' }),
    h('a', { href: '#', class: 'rt-sym', text: sym, onclick: (e) => { e.preventDefault(); openStock(sym); } }),
    idx ? (pre ? bucketChip(idx.bucket_pre, idx.label_pre) : bucketChip(idx.bucket, idx.label)) : null,
    st0 ? h('span', { class: 'rt-chip', style: { '--c': v(st0[1]) }, title: member.reason || '' }, h('i', { class: 'rt-dot solid' }), st0[0]) : null,
    h('span', { class: 'rt-lr-g muted2', text: (idx ? (idx.industry || idx.sector) : '') + (nowTxt ? ' · ' + nowTxt : '') }),
    h('span', { class: 'r', title: pre ? 'Momentum at the pre-market reading, and now' : 'Momentum now (and at entry or the pre-market reading)' },
      pre ? `M ${nf(idx?.momentum_pre)} → ${nf(idx?.momentum)}` : `M ${nf(idx?.momentum)}`, member && isNum(member.base_momentum) ? h('span', { class: 'rt-d', text: ` from ${nf(member.base_momentum)}` }) : null),
    member && member.reason ? h('span', { class: 'rt-lr-why muted small', text: humanReasons(member.reason) }) : null);
}
function funnel(f) {
  const max = Math.max(1, ...f.map((x) => x.count));
  return h('section', { class: 'card' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: 'From the universe to the shortlist' }),
    h('p', { text: 'Each stage keeps the stocks still in after it (either path: emerging or leadership). The grey figure is how many that stage removed. It reconciles with the classification.' }))),
  h('div', { class: 'rt-funnel' }, ...f.map((x) => h('div', { class: 'rt-fn-r' }, h('span', { class: 'rt-fn-l', text: x.label }),
    h('span', { class: 'rt-fn-b' }, h('i', { style: { width: Math.max(0.6, (100 * x.count) / max) + '%' } })),
    h('b', { class: 'r', text: String(x.count) }), h('span', { class: 'r muted', text: x.removed ? `−${x.removed}` : '' })))));
}
function journal(items, w) {
  const list = (items || []).slice().reverse();
  return h('section', { class: 'card' }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' }, h('h2', { text: 'Transition journal' }),
    h('p', { text: 'Every change to the live shortlist with its reason, newest first. Earlier decisions are never rewritten.' }))),
  list.length ? h('div', { class: 'rt-journal' }, ...list.slice(0, 120).map((e) => h('div', { class: 'rt-j' }, h('span', { class: 'muted2', text: tShort(e.at) }),
    h('a', { href: '#', class: 'rt-sym', text: e.symbol, onclick: (ev) => { ev.preventDefault(); openStock(e.symbol); } }),
    h('span', { class: 'rt-chip', style: { '--c': v((STATUS[e.status] || ['', 'ink3'])[1]) } }, h('i', { class: 'rt-dot solid' }), e.event.replace(/_/g, ' ')), h('span', { class: 'muted small', text: humanReasons(e.reason) }))))
    : h('p', { class: 'muted small pad', text: w.row.provisional ? 'No transitions yet today.' : 'No intraday transitions recorded for this session.' }));
}
function bucketCard(b, items, w) {
  const meta = BUCKET[b], r = rvState();
  const cols = ['Stock', 'Classification', 'Group (E)', 'M', 'Δ pre', 'P', 'Q', 'R', 'C', 'RS5', 'RS20', 'Acc', b === 'extended' ? 'Extension' : 'Setups'];
  const body = h('tbody', {});
  for (const x of items) {
    const tr = h('tr', { class: 'rt-row' + (x.symbol === r.sym ? ' on' : ''), 'data-sym': x.symbol },
      h('td', { class: 'rt-nm' }, h('a', { href: '#', class: 'rt-sym', text: x.symbol, onclick: (e) => { e.preventDefault(); openStock(x.symbol); } }),
        x.shortlisted ? h('span', { class: 'rt-sl', title: 'On the shortlist (position)', text: '#' + x.shortlisted }) : x.cap ? h('span', { class: 'rt-cap', title: 'Qualified, but not shortlisted', text: x.cap }) : null),
      h('td', {}, bucketChip(x.bucket, x.label), ...(x.tags || []).filter((t) => t !== 'accelerating').map((t) => h('span', { class: 'rt-tag', text: t.replace('also_', 'also ') }))),
      h('td', { class: 'rt-g' }, h('span', { text: x.group_name }), h('span', { class: 'muted2', text: ` ${nf(x.group_emergence)}` }), x.group_fallback ? h('span', { class: 'rt-tag', title: x.group_fallback, text: 'sector' }) : null),
      h('td', { class: 'r' }, h('b', { text: nf(x.momentum) })), h('td', { class: 'r', text: sg(dch(x.momentum, x.momentum_pre), 0) }),
      h('td', { class: 'r', text: nf(x.participation) }), h('td', { class: 'r', text: nf(x.entry_quality) }), h('td', { class: 'r', text: nf(x.risk) }), h('td', { class: 'r', text: nf(x.confidence) }),
      h('td', { class: 'r', text: sg(x.rs5_pct, 1) }), h('td', { class: 'r', text: sg(x.rs20_pct, 1) }), h('td', { class: 'r', text: sg(x.acceleration_pct, 1) }),
      h('td', { class: b === 'extended' ? 'r' : 'muted2' , text: b === 'extended' ? `${nf(x.extension_atr, 1)} ATR above SMA20` : (x.setups || []).join(', ') || '–' }));
    const why = (x.reasons || []).filter((t) => (b === 'fading' ? t.startsWith('fading') || t.startsWith('not_') : b === 'extended' ? t.startsWith('extended') : !t.startsWith('not_') || t === 'not_setup'));
    hover(tr.children[1], () => [`${x.symbol} · ${BUCKET[b].t}`, why.slice(0, 9).map((t) => ({ color: t.startsWith('not_') ? v('down') : v(BUCKET[b].c), label: reasonText(t), value: '' })), BUCKET[b].d]);
    body.append(tr);
  }
  const watch = b === 'extended' || b === 'fading' || b === 'early_observation';
  return h('section', { class: 'card rt-bucket', style: { '--c': v(meta.c) } }, h('div', { class: 'card-h' }, h('div', { class: 'card-hl' },
    h('h2', {}, h('i', { class: 'rt-dot solid' }), `${meta.t} `, h('span', { class: 'muted2', text: `${items.length}` }), watch ? h('span', { class: 'badge', text: 'WATCH ONLY' }) : null), h('p', { text: meta.d }))),
  items.length ? h('div', { class: 'rt-tbl-wrap' }, h('table', { class: 'rt-tbl' }, h('thead', {}, h('tr', {}, ...cols.map((t, i) => h('th', { class: i > 2 && i < 12 ? 'r' : '', text: t })))), body))
    : h('p', { class: 'muted small pad', text: b === 'leadership' ? 'None at this reading. Leadership needs the stock’s own industry (or small-industry sector) to be confirmed accelerating or established with 60%+ breadth, which is rare.' : 'None at this reading.' }));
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
