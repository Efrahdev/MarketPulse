// Sector Pulse front end. Python does every calculation that matters (see sdash/analytics.py);
// this file selects, orders and draws. Nothing here looks past the scan you are viewing.
import {
  s, h, css, mix, divScale, seqScale, tip, minutes, hhmm, fmtSigned, fmt, MINUS,
  lineChart, divColumns, stackedArea, heatGrid, sparkline, scrubber,
} from './charts.js';

const $ = (id) => document.getElementById(id);
const store = {
  get(k, d) { try { const v = localStorage.getItem('sp2.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('sp2.' + k, JSON.stringify(v)); } catch { /* private mode */ } },
};
const TABS = ['overview', 'sectors', 'stocks', 'rvol', 'data'];

const state = {
  meta: null, day: null, version: -1, dayKey: null, asof: 0, follow: true,
  scope: store.get('scope', null), tab: TABS.includes(store.get('tab')) ? store.get('tab') : 'overview',
  sector: null, heat: store.get('heat', 'ud'), heatRank: store.get('heatRank', false),
  mxSort: store.get('mxSort', { key: 'med', dir: -1 }), rvHeat: store.get('rvHeat', 'rvmed'),
  side: store.get('side', 'bull'), filt: { sector: '', q: '' }, sort: {}, stock: null, feedOpen: {},
  up: { file: null, info: null, tf: store.get('tf', 15), time: '', timeSource: '', touched: false, busy: false },
};

const cfg = () => state.meta.config;
const D = () => state.day;
const A = () => state.asof;
const st = (g, t) => (g && g.series && g.series[t]) || {};
const val = (x, key, t) => (x && x.m[key] ? x.m[key][t] : null);
const P = (k, n) => (n ? Math.round((100 * k) / n) : null);
const pcs = (k, n) => (n ? `${Math.round((100 * k) / n)}%` : '–');
let C = {};

function palette() {
  const g = (n) => css(n);
  C = {
    up: g('--up'), down: g('--down'), flat: g('--flat'), mid: g('--mid'), oiAdd: g('--oi-add'), oiRed: g('--oi-red'),
    rvol: g('--rvol'), ink: g('--ink'), ink2: g('--ink-2'), ink3: g('--ink-3'), ink4: g('--ink-4'), line: g('--line'),
    surface: g('--surface'), surface3: g('--surface-3'), idx1: g('--idx-1'), idx2: g('--idx-2'),
  };
  C.loc = [C.down, mix(C.down, C.mid, 0.55), mix(C.up, C.mid, 0.55), C.up];
  C.rvBand = [mix(C.mid, C.rvol, 0.16), mix(C.mid, C.rvol, 0.4), mix(C.mid, C.rvol, 0.7), C.rvol];
}

async function api(path, body) {
  const r = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
  let j;
  try { j = await r.json(); } catch { throw new Error(`${r.status} ${r.statusText}`); }
  if (!r.ok && j && j.error) throw new Error(j.error);
  return j;
}

// ------------------------------------------------------------------ loading
async function loadMeta() {
  state.meta = await api('/api/meta');
  state.version = state.meta.version;
  if (!state.scope) state.scope = cfg().default_scope || 'all';
}
function pickDefaultDay() {
  const days = state.meta.days;
  if (!days.length) return null;
  return days.filter((d) => d.dataset !== 'demo')[0] || days[0];
}
async function loadDay(key) {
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
  const c = day.config, open = minutes(c.market_open), close = minutes(c.market_close);
  const tf = day.T ? day.scans[day.T - 1].tf : c.default_timeframe_min;
  const total = Math.max(1, Math.ceil((close - open) / tf));
  day.tf = tf; day.domain = [open, close];
  day.cols = Array.from({ length: total }, (_, j) => { const mm = Math.min(close, open + (j + 1) * tf); return { minute: mm, label: hhmm(mm), major: mm % 60 === 0 }; });
  day.colScan = new Array(total).fill(undefined);
  day.scans.forEach((x, t) => { if (x.candles >= 1 && x.candles <= total) day.colScan[x.candles - 1] = t; });
  day.scanCol = day.scans.map((x) => (x.candles >= 1 ? x.candles - 1 : null));
  day.stockBy = Object.fromEntries(day.stocks.map((x) => [x.sym, x]));
  day.benchBy = Object.fromEntries(day.benchmarks.map((x) => [x.sym, x]));
  day.secLayout = Object.fromEntries((day.layout?.sectors || []).map((x) => [x.sector, x]));
  day.indices = day.indices || [];
}
async function refresh(force) {
  try {
    const v = await api('/api/version');
    if (!force && v.version === state.version) return;
    await loadMeta();
    let key = state.dayKey;
    const exists = key && state.meta.days.some((d) => `${d.dataset}|${d.date}` === key);
    if (state.follow || !exists) { const d = pickDefaultDay(); key = d ? `${d.dataset}|${d.date}` : null; }
    if (key) await loadDay(key); else { state.day = null; state.dayKey = null; }
    render();
  } catch (e) { setStatus('Cannot reach the local server: ' + e.message, true); }
}
function setStatus(text, bad) { const el = $('status'); el.textContent = text; el.classList.toggle('bad', !!bad); }

// ------------------------------------------------------------------ small building blocks
const inScope = (x) => state.scope === 'all' || x.klass === 'stock';
const mkt = () => D().groups.market[state.scope] || D().groups.market.all;
const series = (g, key) => [...Array(A() + 1).keys()].map((t) => (st(g, t)[key] ?? null));
const asofXs = () => D().xs.slice(0, A() + 1);
const nowX = () => D().xs[A()];
const LOC_SHORT = ['≤ PD low', '> PD low', '> PD VWAP', '> PD high'];
const RV_BANDS = (act) => [`≤ ${act / 2}`, `${act / 2}–${act}`, `${act}–${2 * act}`, `> ${2 * act}`];
const LOC_LONG = ['At or below PD low', 'Above PD low, at or below PD VWAP', 'Above PD VWAP, at or below PD high', 'Above PD high'];
const SCORE = { 2: ['▲▲', 'Strong up'], 1: ['▲', 'Up'], 0: ['◆', 'Mixed'], '-1': ['▼', 'Down'], '-2': ['▼▼', 'Strong down'] };

const gl = (v) => h('span', { class: 'gl ' + (v > 0 ? 'up' : v < 0 ? 'down' : 'flat'), text: v > 0 ? '▲' : v < 0 ? '▼' : '' });
function kn(k, n, opts = {}) {
  if (k == null || !n) return h('span', { class: 'kn muted', text: '–' });
  return h('span', { class: 'kn' }, h('b', { text: String(k) }), opts.noN ? null : h('span', { class: 'of', text: `/${n}` }), h('span', { class: 'pc', text: pcs(k, n) }));
}
function bigCount(k, n, dir, cls = 'mid') {
  return h('span', { class: cls }, String(k ?? '–'), h('span', { class: 'gl ' + dir, text: dir === 'up' ? '▲' : '▼' }), h('span', { class: 'pct', text: pcs(k, n) }));
}
function bar100(parts) {
  const tot = parts.reduce((p, q) => p + (q.v || 0), 0);
  const el = h('div', { class: 'bar100' });
  for (const p of parts) if (p.v) el.append(h('i', { style: { flexGrow: p.v, background: p.color }, title: `${p.label}: ${p.v} of ${tot} (${pcs(p.v, tot)})` }));
  return el;
}
function chg(v, d = 2, unit = '%') {
  if (v == null) return h('span', { class: 'muted', text: '–' });
  return h('span', { class: 'chg' }, h('span', { class: 'g ' + (v > 0 ? 'up' : v < 0 ? 'down' : ''), text: v > 0 ? '▲' : v < 0 ? '▼' : '' }), fmtSigned(v, d, unit));
}
function locEl(l, short = false) {
  if (l == null) return h('span', { class: 'muted', text: '–' });
  const lad = h('span', { class: 'ladder' }, ...[0, 1, 2, 3].map((i) => h('i', { style: { background: i <= l ? C.loc[l] : null } })));
  return h('span', { class: 'loc', title: LOC_LONG[l] }, lad, short ? null : LOC_SHORT[l]);
}
function mbar(v, max, color, text, w = 44) {
  const f = v == null ? 0 : Math.max(0, Math.min(1, v / max));
  return h('span', { class: 'mbar' }, h('span', { text }), h('span', { class: 'track', style: { width: w + 'px' } }, h('span', { class: 'fill', style: { width: (f * 100).toFixed(1) + '%', background: color } })));
}
function scoreRows(x) {
  const oi = x.oi_hi && x.oi_rising ? 'yes: high and rising' : x.oi_hi ? 'yes: high' : x.oi_rising ? 'yes: rising' : 'no';
  return [
    { label: 'names up', value: x.n ? `${x.up}/${x.n} · ${pcs(x.up, x.n)}` : '–' },
    { label: 'names down', value: x.n ? `${x.down}/${x.n} · ${pcs(x.down, x.n)}` : '–' },
    { label: 'median Price %', value: fmtSigned(x.med, 2, '%') },
    { label: 'direction', value: x.score_d > 0 ? 'up' : x.score_d < 0 ? 'down' : 'mixed' },
    { label: 'median net OI %', value: fmtSigned(x.oi_med, 2, '%') },
    { label: 'OI since previous scan', value: x.oi_med_d == null ? '–' : fmtSigned(x.oi_med_d, 2, ' pts') },
    { label: 'OI building', value: oi },
  ];
}
function scoreNote() {
  const c = cfg();
  return `Direction: at least ${Math.round(c.score_breadth_share * 100)}% of names on one side, with the median agreeing; otherwise mixed. ` +
    `OI building: median net OI at least +${c.score_oi_high_pct}%, or up ${c.score_oi_rise_pp} pts since the previous scan. Strong = a direction with OI building.`;
}
function scorePill(x, title, opts = {}) {
  if (!x || x.score == null) return h('span', { class: 'pill na', text: 'n/a' });
  const [g, label] = SCORE[x.score];
  const thin = (x.n || 0) < cfg().thin_group_n;
  const el = h('span', { class: `pill s${x.score}${thin ? ' thin' : ''}` }, h('span', { class: 'g', text: g }), opts.short ? label.replace(/ (up|down)$/, '') : label);
  el.addEventListener('pointermove', (ev) => tip.show(ev, `${title}: ${label}${thin ? ' (thin group)' : ''}`, scoreRows(x), scoreNote()));
  el.addEventListener('pointerleave', () => tip.hide());
  return el;
}
function card(title, sub, ...body) {
  return h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: title }), sub ? h('span', { class: 'card-s', text: sub }) : null), ...body);
}
function intervalText(t) {
  const d = D();
  if (t <= 0) return 'first scan of the day';
  const sc = d.scans[t];
  if (!sc.comparable) return 'not comparable (timeframe changed)';
  return sc.span === 1 ? `${d.scans[t - 1].time} → ${sc.time}` : `${d.scans[t - 1].time} → ${sc.time} · ${sc.span}-candle gap`;
}
function select(opts, value, onchange, aria) {
  const el = h('select', { class: 'select', 'aria-label': aria, onchange: (ev) => onchange(ev.target.value) });
  for (const [v, t] of opts) { const o = h('option', { value: v, text: t }); if (String(v) === String(value)) o.selected = true; el.append(o); }
  return el;
}
function seg(opts, value, onpick, cls = '') {
  const el = h('div', { class: 'seg ' + cls });
  for (const o of opts) {
    el.append(h('button', { class: String(o.v) === String(value) ? 'on' : '', title: o.title, onclick: () => onpick(o.v) }, o.t, o.n != null ? h('span', { class: 'cnt', text: String(o.n) }) : null));
  }
  return el;
}
function toast(text) {
  const el = $('toast');
  el.textContent = text; el.classList.add('show');
  clearTimeout(toast.tm); toast.tm = setTimeout(() => el.classList.remove('show'), 3200);
}
function fmtDay(date) {
  try { return new Date(date + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }); } catch { return date; }
}
function istNow() {
  const f = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false });
  return f.format(new Date()).replace('.', ':');
}
const goSector = (sector) => { state.tab = 'sectors'; state.sector = sector; store.set('tab', 'sectors'); render(); window.scrollTo({ top: 0 }); };

const ICONS = {
  breadth: 'M3 13V8M8 13V3M13 13V6', interval: 'M8 4v4l2.5 1.5M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0Z',
  divergence: 'M8 2.5 14 13H2Z M8 6.5v3 M8 11.2v.1', location: 'M8 2v12M2 8h12M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z',
  activity: 'M1.5 8h2.5l2-4.5 4 9 2-4.5h2.5', sector: 'M2.5 2.5h4.5v4.5H2.5zM9 2.5h4.5v4.5H9zM2.5 9h4.5v4.5H2.5zM9 9h4.5v4.5H9z',
  leader: 'M8 2l1.8 3.8 4.2.5-3.1 2.9.8 4.1L8 11.3 4.3 13.3l.8-4.1L2 6.3l4.2-.5Z', stocks: 'M2 11l4-4 3 3 5-6 M10 4h4v4',
  picks: 'M8 3a5 5 0 1 0 0 10A5 5 0 0 0 8 3Z M8 6.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z', oi: 'M8 2 14 5 8 8 2 5Z M2 8l6 3 6-3 M2 11l6 3 6-3',
  info: 'M8 7v4 M8 4.8v.1 M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0Z', gap: 'M8 7v4 M8 4.8v.1 M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0Z',
};
function icon(kind) {
  const svg = s('svg', { viewBox: '0 0 16 16', width: 13, height: 13, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.6, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
  s('path', { d: ICONS[kind] || ICONS.info }, svg);
  return svg;
}

// ------------------------------------------------------------------ header
function renderHeader() {
  const sel = $('daySel');
  sel.replaceChildren();
  for (const d of state.meta.days) {
    const key = `${d.dataset}|${d.date}`;
    const o = h('option', { value: key, text: `${fmtDay(d.date)}${d.dataset !== 'live' ? ' · ' + d.dataset : ''} · ${d.scans} scan${d.scans === 1 ? '' : 's'}` });
    if (key === state.dayKey) o.selected = true;
    sel.append(o);
  }
  if (!state.meta.days.length) sel.append(h('option', { text: 'No scans yet' }));
  const d = D();
  $('liveBtn').classList.toggle('on', state.follow);
  for (const b of $('scopeSeg').querySelectorAll('button')) b.classList.toggle('on', b.dataset.v === state.scope);
  for (const b of $('tabs').querySelectorAll('button')) b.classList.toggle('on', b.dataset.tab === state.tab);
  if (!d || !d.T) { $('timeline').replaceChildren(); $('asofLabel').replaceChildren(h('b', { text: '–' }), h('span', { text: 'no scans' })); return; }
  const sc = d.scans[A()];
  $('asofLabel').replaceChildren(h('b', { text: sc.time }), h('span', { text: `${sc.candles} candle${sc.candles === 1 ? '' : 's'} · scan ${A() + 1}/${d.T}` }));
  $('prevScan').disabled = A() <= 0;
  $('nextScan').disabled = A() >= d.T - 1;
  const today = d.date === state.meta.today_ist;
  scrubber($('timeline'), {
    open: d.domain[0], close: d.domain[1], asof: A(), now: today ? minutes(istNow()) : null,
    scans: d.scans.map((x) => ({ minute: minutes(x.time), time: x.time, label: `${x.candles} candles · ${x.rows} rows` })),
    onPick: (i) => setAsof(i, true),
  });
}

function renderNotices() {
  const el = $('notices');
  el.replaceChildren();
  const d = D();
  if (!d) return;
  if (d.dataset === 'demo') {
    el.append(h('div', { class: 'note' }, h('span', {}, h('b', { text: 'Demo day. ' }),
      '25 synthetic scans built around your real 26 Nov 12:15 paste (the 12:15 scan uses its real values; the OV % columns are synthetic throughout). Add your own scans with Add scan, and remove the demo from the Data tab.')));
  }
  if (!d.T) return;
  const q = d.quality[A()];
  const msgs = [...(q.warnings || [])];
  if (A() > 0 && d.scans[A()].comparable && d.scans[A()].span > 1) msgs.push(`A scan was missed: the latest interval spans ${d.scans[A()].span} candles, so its OI events cannot be placed in one candle.`);
  if (msgs.length) el.append(h('div', { class: 'note warn' }, h('span', {}, h('b', { text: `Scan ${d.scans[A()].time}: ` }), msgs.join(' '))));
}

// ------------------------------------------------------------------ OVERVIEW
function renderOverview(el) {
  const later = [];
  el.replaceChildren(
    h('div', { class: 'grid kpis' }, tileIndex(later), tileBreadth(later), tileAD(later), tileInterval(later)),
    h('div', { class: 'grid split' }, lanesCard(later), feedCard()),
    boardCard(),
  );
  later.forEach((f) => f());
}

function tileIndex(later) {
  const d = D(), a = A();
  const t = h('div', { class: 'card tile' }, h('div', { class: 'tile-h' }, h('span', { class: 'eyebrow', text: 'Index return' }), h('span', { class: 'card-s', text: 'vs previous close' })));
  const idx = d.indices.map((ix) => ({ ...ix, b: d.benchBy[ix.sym] })).filter((ix) => ix.b);
  const rows = h('div', { class: 'idx-rows' });
  if (!idx.length) rows.append(h('span', { class: 'sub', text: 'No NIFTY or BANKNIFTY row in this scan.' }));
  const colors = [C.idx1, C.idx2];
  idx.forEach((ix, i) => {
    const v = ix.b.pres[a] ? val(ix.b, 'price_pct', a) : null;
    rows.append(h('i', { class: 'idx-key', style: { background: colors[i % 2] } }), h('span', { class: 'idx-name', text: ix.name }),
      h('span', { class: 'idx-val' }, fmtSigned(v, 2, '%'), gl(v)), h('span', { class: 'idx-loc' }, locEl(ix.b.d.loc[a])));
  });
  const c = h('div', { class: 'tile-chart' });
  t.append(rows, c);
  later.push(() => lineChart(c, {
    compact: true, height: 58, xDomain: d.domain, xs: asofXs(), nowX: nowX(),
    series: idx.map((ix, i) => ({ name: ix.name, color: colors[i % 2], width: i ? 1.6 : 2, values: [...Array(A() + 1).keys()].map((t) => (ix.b.pres[t] ? val(ix.b, 'price_pct', t) : null)) })),
    y: { ref: 0, refLabel: '0%', fmt: (v) => fmtSigned(v, 2, '%'), symmetric: true, minSpan: 0.8, pad: 0.12 },
  }));
  return t;
}

function tileBreadth(later) {
  const d = D(), x = st(mkt(), A());
  const t = h('div', { class: 'card tile' }, h('div', { class: 'tile-h' }, h('span', { class: 'eyebrow', text: 'Day breadth' }), h('span', { class: 'card-s', text: `${x.n || 0} stocks · vs previous close` })));
  t.append(h('div', { class: 'bigrow' }, bigCount(x.up, x.n, 'up', 'big'), bigCount(x.down, x.n, 'down', 'big'), h('span', { class: 'sub', text: `${x.flat ?? 0} unch.` })),
    bar100([{ label: 'Up', v: x.up, color: C.up }, { label: 'Unchanged', v: x.flat, color: C.flat }, { label: 'Down', v: x.down, color: C.down }]));
  const c = h('div', { class: 'tile-chart' });
  t.append(c);
  const M = mkt();
  later.push(() => lineChart(c, {
    compact: true, height: 58, xDomain: d.domain, xs: asofXs(), nowX: nowX(), signFill: { pos: C.up, neg: C.down },
    series: [{ name: 'share up', sign: true, values: [...Array(A() + 1).keys()].map((i) => (st(M, i).n ? (100 * st(M, i).up) / st(M, i).n : null)) }],
    y: { domain: [0, 100], ref: 50, refLabel: '50%', fmt: (v) => `${Math.round(v)}%` },
    tipRows: (i) => { const y = st(M, i); return [{ color: C.up, label: 'up', value: `${y.up}/${y.n} · ${pcs(y.up, y.n)}` }, { color: C.down, label: 'down', value: `${y.down}/${y.n} · ${pcs(y.down, y.n)}` }, { label: 'unchanged', value: String(y.flat ?? '–') }]; },
  }));
  return t;
}

function tileAD(later) {
  const d = D(), a = A(), M = mkt(), x = st(M, a), p = a > 0 ? st(M, a - 1) : null;
  const adText = (y) => (y.ad != null ? y.ad.toFixed(2) : y.up ? 'all up' : '–');
  const t = h('div', { class: 'card tile' }, h('div', { class: 'tile-h' }, h('span', { class: 'eyebrow', text: 'A/D ratio' }), h('span', { class: 'card-s', text: 'advancers ÷ decliners' })));
  const dlt = p && p.ad != null && x.ad != null ? x.ad - p.ad : null;
  t.append(h('div', { class: 'bigrow' }, h('span', { class: 'big' }, adText(x)),
    h('span', { class: 'sub' }, dlt == null ? (a ? '' : 'first scan') : h('span', {}, gl(dlt), ` ${fmtSigned(dlt, 2)} since ${d.scans[a - 1].time} (was ${adText(p)})`))));
  t.append(h('div', { class: 'sub', text: x.ad == null ? '' : x.ad >= 1 ? `${x.up} advancers for ${x.down} decliners: more names up than down` : `${x.up} advancers for ${x.down} decliners: more names down than up` }));
  const c = h('div', { class: 'tile-chart' });
  t.append(c);
  later.push(() => lineChart(c, {
    compact: true, height: 58, xDomain: d.domain, xs: asofXs(), nowX: nowX(), signFill: { pos: C.up, neg: C.down },
    series: [{ name: 'A/D', sign: true, values: series(M, 'ad') }],
    y: { log2: true, ref: 1, refLabel: '1.0', minSpan: 1.2, symmetric: true, fmt: (v) => v.toFixed(2) },
    tipRows: (i) => { const y = st(M, i); return [{ label: 'A/D', value: y.ad != null ? y.ad.toFixed(2) : '–' }, { label: 'up / down', value: `${y.up} / ${y.down}` }]; },
  }));
  return t;
}

function tileInterval(later) {
  const d = D(), a = A(), M = mkt(), x = st(M, a);
  const t = h('div', { class: 'card tile' }, h('div', { class: 'tile-h' }, h('span', { class: 'eyebrow', text: 'Last candle breadth' }), h('span', { class: 'card-s', text: intervalText(a) })));
  if (!x.i_n) {
    t.append(h('div', { class: 'bigrow' }, h('span', { class: 'big muted', text: '–' })), h('div', { class: 'sub', text: 'Starts with the second scan. Compares only names present in both scans.' }));
  } else {
    t.append(h('div', { class: 'bigrow' }, bigCount(x.i_up, x.i_n, 'up', 'big'), bigCount(x.i_down, x.i_n, 'down', 'big'), h('span', { class: 'sub', text: `${x.i_flat} unch. · ${x.i_n} matched` })),
      bar100([{ label: 'Up', v: x.i_up, color: C.up }, { label: 'Unchanged', v: x.i_flat, color: C.flat }, { label: 'Down', v: x.i_down, color: C.down }]));
  }
  const c = h('div', { class: 'tile-chart' });
  t.append(c);
  later.push(() => lineChart(c, {
    compact: true, height: 58, xDomain: d.domain, xs: asofXs(), nowX: nowX(), signFill: { pos: C.up, neg: C.down },
    series: [{ name: 'share up', sign: true, values: [...Array(a + 1).keys()].map((i) => (st(M, i).i_n ? (100 * st(M, i).i_up) / st(M, i).i_n : null)) }],
    y: { domain: [0, 100], ref: 50, refLabel: '50%', fmt: (v) => `${Math.round(v)}%` },
    tipTitle: (i) => `${d.scans[i].time} · ${intervalText(i)}`,
    tipRows: (i) => { const y = st(M, i); return y.i_n ? [{ color: C.up, label: 'up', value: `${y.i_up}/${y.i_n} · ${pcs(y.i_up, y.i_n)}` }, { color: C.down, label: 'down', value: `${y.i_down}/${y.i_n} · ${pcs(y.i_down, y.i_n)}` }] : [{ label: '', value: 'first scan' }]; },
  }));
  return t;
}

function lane(title, sub, values) {
  const box = h('div', { class: 'lane' }, h('div', { class: 'lane-h' }, h('span', { class: 'lane-t', text: title }), sub ? h('span', { class: 'lane-s', text: sub }) : null, values ? h('span', { class: 'lane-v' }, values) : null));
  const c = h('div', { class: 'chart-wrap' });
  box.append(c);
  return [box, c];
}

function lanesCard(later) {
  const d = D(), a = A(), M = mkt(), x = st(M, a), xs = asofXs(), idx = [...Array(a + 1).keys()];
  const cardEl = h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'Through the day' }),
    h('span', { class: 'card-s', text: `one session axis, ${d.config.market_open} to ${d.config.market_close} IST · shading marks the time after the scan you are viewing` })));
  const nMax = Math.max(1, ...idx.map((t) => st(M, t).n || 0));
  const common = { xDomain: d.domain, xs, nowX: nowX(), slot: d.tf };
  const [l1, c1] = lane('Day breadth', 'names up and down vs the previous close', [h('span', { class: 'key' }, h('i', { style: { background: C.up } }), kn(x.up, x.n)), h('span', { class: 'key' }, h('i', { style: { background: C.down } }), kn(x.down, x.n))]);
  const [l2, c2] = lane('Last-candle breadth', 'matched names up and down since the previous scan', x.i_n ? [h('span', { class: 'key' }, h('i', { style: { background: C.up } }), kn(x.i_up, x.i_n)), h('span', { class: 'key' }, h('i', { style: { background: C.down } }), kn(x.i_down, x.i_n))] : null);
  const [l3, c3] = lane('Location', 'where each close sits against the previous day’s low, VWAP and high', [
    h('span', { class: 'key' }, '> PD high ', kn(x.pdh_k, x.pdh_n)), h('span', { class: 'key' }, '> PD VWAP ', kn(x.vwap_k, x.vwap_n)), h('span', { class: 'key' }, '≤ PD low ', kn(x.pdl_k, x.pdl_n))]);
  const [l4, c4] = lane('Activity', 'RVOL: each name’s volume against its usual volume by this time of day (100 = normal)', [
    h('span', { class: 'key' }, `RVOL > ${cfg().rvol_active} `, kn(x.rvol_k, x.rvol_n)), h('span', { class: 'key' }, '> 200 ', kn((x.rv_bands || [])[3], x.rvol_n)), h('span', { class: 'key', text: `median ${fmt(x.rvol_med, 0)}` })]);
  const [l5, c5] = lane('Unusual OI events', 'names with a new unusual OI addition (above) or reduction (below) in each interval', [
    h('span', { class: 'key' }, h('i', { style: { background: C.oiAdd } }), kn(x.add_new_names, x.rows, { noN: false })), h('span', { class: 'key' }, h('i', { style: { background: C.oiRed } }), kn(x.red_new_names, x.rows))]);
  cardEl.append(l1, l2, l3, l4, l5);
  later.push(() => {
    divColumns(c1, { ...common, height: 118, up: series(M, 'up'), down: series(M, 'down'), upColor: C.up, downColor: C.down, max: nMax,
      tipRows: (i) => { const y = st(M, i); return [{ color: C.up, label: 'up', value: `${y.up} · ${pcs(y.up, y.n)}` }, { color: C.down, label: 'down', value: `${y.down} · ${pcs(y.down, y.n)}` }, { label: 'unchanged', value: String(y.flat ?? '–') }, { label: 'A/D', value: y.ad != null ? y.ad.toFixed(2) : '–' }]; } });
    divColumns(c2, { ...common, height: 118, up: series(M, 'i_up'), down: series(M, 'i_down'), upColor: C.up, downColor: C.down, max: nMax,
      tipTitle: (i) => `${d.scans[i].time} · ${intervalText(i)}`,
      tipRows: (i) => { const y = st(M, i); return y.i_n ? [{ color: C.up, label: 'up', value: `${y.i_up} · ${pcs(y.i_up, y.i_n)}` }, { color: C.down, label: 'down', value: `${y.i_down} · ${pcs(y.i_down, y.i_n)}` }, { label: 'matched names', value: String(y.i_n) }] : [{ label: '', value: 'first scan' }]; } });
    stackedArea(c3, { ...common, height: 150, endLabels: true, endW: 168,
      layers: [0, 1, 2, 3].map((l) => ({ name: LOC_SHORT[l] === '> PD low' ? 'PD low to VWAP' : LOC_SHORT[l] === '> PD VWAP' ? 'VWAP to PD high' : LOC_SHORT[l], color: C.loc[l], values: idx.map((t) => (st(M, t).loc_counts || [])[l] ?? 0) })),
      totals: idx.map((t) => (st(M, t).loc_counts || []).reduce((p, q) => p + q, 0)) });
    const act = cfg().rvol_active;
    stackedArea(c4, { ...common, height: 150, endLabels: true, endW: 168,
      layers: RV_BANDS(act).map((name, l) => ({ name, color: C.rvBand[l], values: idx.map((t) => (st(M, t).rv_bands || [])[l] ?? 0) })),
      totals: idx.map((t) => (st(M, t).rv_bands || []).reduce((p, q) => p + q, 0)),
      tipExtra: (i) => [{ label: 'median RVOL', value: fmt(st(M, i).rvol_med, 0) }] });
    const oiMax = Math.max(4, ...idx.map((t) => Math.max(st(M, t).add_new_names || 0, st(M, t).red_new_names || 0)));
    divColumns(c5, { ...common, height: 104, up: series(M, 'add_new_names'), down: series(M, 'red_new_names'), upColor: C.oiAdd, downColor: C.oiRed, max: oiMax,
      tipTitle: (i) => `${d.scans[i].time} · ${i === 0 ? 'since the open' : intervalText(i)}`,
      tipRows: (i) => { const y = st(M, i); return [{ color: C.oiAdd, label: 'names with a new OI addition', value: String(y.add_new_names ?? '–') }, { color: C.oiRed, label: 'names with a new OI reduction', value: String(y.red_new_names ?? '–') }, { label: 'events today (add / reduce)', value: `${y.add_k ?? '–'} / ${y.red_k ?? '–'}` }]; } });
  });
  return cardEl;
}

function feedCard() {
  const d = D(), a = A();
  const el = h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'What changed' }), h('span', { class: 'card-s', text: 'newest first' })));
  const feed = h('div', { class: 'feed' });
  for (let t = a; t >= 0 && t > a - 26; t--) {
    const entry = d.log[t], x = st(mkt(), t);
    const open = t === a ? state.feedOpen[t] !== false : !!state.feedOpen[t];
    const block = h('div', { class: 'feed-scan' + (open ? ' open' : '') });
    const head = h('div', { class: 'feed-time', onclick: () => { state.feedOpen[t] = !open; render(); } },
      h('b', { text: entry.time }), h('span', { text: x.n ? `${x.up} ▲ · ${x.down} ▼` : '' }), h('span', { class: 'caret', text: '›' }));
    block.append(head);
    if (open) {
      for (const e of entry.events) {
        if (e.kind === 'breadth' && t === a) continue; // the tiles already show it
        const tone = e.tone === 'up' || e.tone === 'down' || e.tone === 'warn' || e.tone === 'oi-add' || e.tone === 'oi-red' ? e.tone : '';
        const body = h('div', {});
        if (e.items) {
          body.append(h('div', { class: 'ev-lab' }, e.label, h('span', { class: 'n', text: String(e.items.length) })));
          const chips = h('div', { class: 'chips' });
          const isStock = e.kind !== 'sector';
          e.items.slice(0, 14).forEach((it) => chips.append(h('span', { class: 'chip', text: it, onclick: () => (isStock ? openInspector(it) : null) })));
          if (e.items.length > 14) chips.append(h('span', { class: 'chip more', text: `+${e.items.length - 14}` }));
          body.append(chips);
        } else body.append(h('div', { class: 'ev-txt' }, ...boldNumbers(e.text)));
        block.append(h('div', { class: 'ev' }, h('span', { class: 'ev-ico ' + tone }, icon(e.kind)), body));
      }
    }
    feed.append(block);
  }
  el.append(feed);
  return el;
}
function boldNumbers(text) {
  const out = [];
  text.split(/(\d+(?:\.\d+)?%?)/).forEach((p, i) => out.push(i % 2 ? h('b', { text: p }) : p));
  return out;
}

function sectorRows(level = 'sector', sector = null) {
  const d = D(), rows = [];
  for (const sec of d.layout.sectors) {
    if (state.scope === 'fo' && sec.sector === 'Unmapped') continue;
    if (sector && sec.sector !== sector) continue;
    if (level === 'industry') {
      for (const ind of sec.industries) {
        const key = sec.sector + '|' + ind.industry, g = d.groups.industry[key];
        if (g && g.series.some((y, t) => t <= A() && y.n)) rows.push({ level: 'industry', key, g, label: ind.industry, map_n: ind.map_n, sector: sec.sector });
      }
    } else {
      const g = d.groups.sector[sec.sector];
      if (g && g.series.some((y, t) => t <= A() && y.n)) rows.push({ level: 'sector', key: sec.sector, g, label: sec.sector, map_n: sec.map_n, sector: sec.sector });
    }
  }
  return rows;
}

function boardCard() {
  const a = A();
  const rows = sectorRows().map((r) => ({ ...r, x: st(r.g, a) })).filter((r) => r.x.n);
  const tail = (r) => (r.sector === 'Unmapped' ? 2 : r.x.n < cfg().thin_group_n ? 1 : 0);
  rows.sort((p, q) => tail(p) - tail(q) || ((q.x.up - q.x.down) / q.x.n) - ((p.x.up - p.x.down) / p.x.n) || (q.x.med ?? 0) - (p.x.med ?? 0));
  const maxN = Math.max(1, ...rows.map((r) => Math.max(r.x.up, r.x.down)));
  const el = h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'Sectors now' }),
    h('span', { class: 'card-s', text: `names up and down in each sector at ${D().scans[a].time}, ranked by net breadth · click a sector for its industries` }),
    h('span', { class: 'right' }, h('button', { class: 'btn sm', text: 'Open Sectors', onclick: () => goSector(null) }))));
  const board = h('div', { class: 'board' });
  const head = () => h('div', { class: 'brow head' }, h('span', { text: 'Sector' }), h('span', { class: 'bn', text: 'Names' }),
    h('span', { class: 'fly' }, h('span', { style: { textAlign: 'right', paddingRight: '6px' }, text: '▼ down' }), h('span', { style: { paddingLeft: '6px' }, text: 'up ▲' })), h('span', { class: 'bmed', text: '% up' }), h('span', { class: 'bmed', text: 'Median' }), h('span', { class: 'bmed', text: 'Day' }));
  const half = Math.ceil(rows.length / 2);
  const cols = [rows.slice(0, half), rows.slice(half)];
  for (const colRows of cols) {
    const c = h('div', {}, head());
    for (const r of colRows) {
      const x = r.x;
      const row = h('div', { class: 'brow' + (x.n < cfg().thin_group_n ? ' thin' : ''), onclick: () => goSector(r.sector) },
        h('span', { class: 'bname', text: r.label, title: r.label }), h('span', { class: 'bn', text: String(x.n) }),
        h('span', { class: 'fly' },
          h('span', { class: 'l' }, h('span', { class: 'cnt', text: x.down ? `${x.down}` : '' }), h('span', { class: 'bar', style: { width: `${(70 * x.down) / maxN}%` } })),
          h('span', { class: 'r' }, h('span', { class: 'bar', style: { width: `${(70 * x.up) / maxN}%` } }), h('span', { class: 'cnt', text: x.up ? `${x.up}` : '' }))),
        h('span', { class: 'bmed muted', text: pcs(x.up, x.n) }),
        h('span', { class: 'bmed' }, fmtSigned(x.med, 2, '%')),
        h('span', { class: 'bmed' }, sparkline(series(r.g, 'med'), { w: 70, hgt: 20, ref: 0, color: (x.med ?? 0) >= 0 ? C.up : C.down })));
      row.addEventListener('pointermove', (ev) => tip.show(ev, r.label, [
        { color: C.up, label: 'up', value: `${x.up}/${x.n} · ${pcs(x.up, x.n)}` }, { color: C.down, label: 'down', value: `${x.down}/${x.n} · ${pcs(x.down, x.n)}` },
        { label: 'unchanged', value: String(x.flat) }, { label: 'median Price %', value: fmtSigned(x.med, 2, '%') },
        { label: 'last candle up / down', value: x.i_n ? `${x.i_up} / ${x.i_down}` : '–' }]));
      row.addEventListener('pointerleave', () => tip.hide());
      c.append(row);
    }
    board.append(c);
  }
  el.append(board);
  return el;
}

// ------------------------------------------------------------------ metric catalogue for sector heatmaps
function heatDefs() {
  const c = cfg();
  const pc = c.heat_clamp_price_pct, ic = c.heat_clamp_interval_pp, oc = c.heat_clamp_oi_pct, rvMax = c.heat_rvol_max;
  const dv = (center, clamp, neg, pos) => divScale(center, clamp, neg, C.mid, pos);
  const share = (hue) => seqScale(0, 100, C.mid, hue, 0.08);
  const count = (k, n, hue) => ({ fill: share(hue)(n ? (100 * k) / n : 0), text: k == null ? '' : String(k), k, n });
  return {
    ud: { grp: 'Direction', label: 'Up / down', split: true, title: 'Names up (top half) and down (bottom half). Shade = share of the group.',
      cell: (x) => (x.n ? { split: [count(x.up, x.n, C.up), count(x.down, x.n, C.down)] } : null),
      value: (x) => (x.n ? { text: `${x.up}▲ ${x.down}▼`, sub: '' } : null), rank: (x) => (x.n ? (x.up - x.down) / x.n : null),
      rows: (x) => [{ color: C.up, label: 'up', value: `${x.up}/${x.n} · ${pcs(x.up, x.n)}` }, { color: C.down, label: 'down', value: `${x.down}/${x.n} · ${pcs(x.down, x.n)}` }],
      legend: [[C.up, 'share up'], [C.down, 'share down']] },
    med: { grp: 'Direction', label: 'Median %', title: 'Median Price % of the names in the group',
      get: (x) => x.med, color: dv(0, pc, C.down, C.up), text: (v) => fmt(v, 1), fmt: (v) => fmtSigned(v, 2, '%'), ramp: [-pc, pc, (v) => fmtSigned(v, 1, '%')] },
    imed: { grp: 'Direction', label: 'Last candle', title: 'Median change since the previous scan, matched names, in points of the previous close',
      get: (x) => x.i_med, color: dv(0, ic, C.down, C.up), text: (v) => fmt(v, 2), fmt: (v) => fmtSigned(v, 2, ' pts'), ramp: [-ic, ic, (v) => fmtSigned(v, 1)] },
    pdh: { grp: 'Location', label: '> PD high', title: 'Names closing above the previous day’s high',
      cell: (x) => (x.pdh_n ? count(x.pdh_k, x.pdh_n, C.up) : null), value: (x) => ({ text: `${x.pdh_k}`, sub: pcs(x.pdh_k, x.pdh_n) }), rank: (x) => (x.pdh_n ? x.pdh_k / x.pdh_n : null),
      rows: (x) => [{ label: 'above PD high', value: `${x.pdh_k}/${x.pdh_n} · ${pcs(x.pdh_k, x.pdh_n)}` }], legend: [[C.up, 'share above PD high']] },
    vwap: { grp: 'Location', label: '> PD VWAP', title: 'Names closing above the previous day’s VWAP',
      cell: (x) => (x.vwap_n ? { fill: dv(50, 50, C.down, C.up)((100 * x.vwap_k) / x.vwap_n), text: String(x.vwap_k) } : null), value: (x) => ({ text: `${x.vwap_k}`, sub: pcs(x.vwap_k, x.vwap_n) }), rank: (x) => (x.vwap_n ? x.vwap_k / x.vwap_n : null),
      rows: (x) => [{ label: 'above PD VWAP', value: `${x.vwap_k}/${x.vwap_n} · ${pcs(x.vwap_k, x.vwap_n)}` }], legend: [[C.down, 'under half above'], [C.up, 'over half above']] },
    pdla: { grp: 'Location', label: '> PD low', title: 'Names closing above the previous day’s low',
      cell: (x) => (x.pdl_n ? { fill: dv(50, 50, C.down, C.up)((100 * x.pdla_k) / x.pdl_n), text: String(x.pdla_k) } : null), value: (x) => ({ text: `${x.pdla_k}`, sub: pcs(x.pdla_k, x.pdl_n) }), rank: (x) => (x.pdl_n ? x.pdla_k / x.pdl_n : null),
      rows: (x) => [{ label: 'above PD low', value: `${x.pdla_k}/${x.pdl_n} · ${pcs(x.pdla_k, x.pdl_n)}` }, { label: 'at or below PD low', value: `${x.pdl_k}/${x.pdl_n}` }], legend: [[C.down, 'under half above'], [C.up, 'over half above']] },
    oiud: { grp: 'OI', label: 'OI ↑ / ↓', split: true, title: 'Names whose net OI is up (top) or down (bottom) on the day',
      cell: (x) => (x.oi_n ? { split: [count(x.oi_up, x.oi_n, C.oiAdd), count(x.oi_down, x.oi_n, C.oiRed)] } : null),
      value: (x) => (x.oi_n ? { text: `${x.oi_up}↑ ${x.oi_down}↓` } : null), rank: (x) => (x.oi_n ? (x.oi_up - x.oi_down) / x.oi_n : null),
      rows: (x) => [{ color: C.oiAdd, label: 'net OI up', value: `${x.oi_up}/${x.oi_n} · ${pcs(x.oi_up, x.oi_n)}` }, { color: C.oiRed, label: 'net OI down', value: `${x.oi_down}/${x.oi_n} · ${pcs(x.oi_down, x.oi_n)}` }],
      legend: [[C.oiAdd, 'share with OI up'], [C.oiRed, 'share with OI down']] },
    oimed: { grp: 'OI', label: 'Median OI %', title: 'Median net OI % change on the day (context, not direction)',
      get: (x) => x.oi_med, color: dv(0, oc, C.oiRed, C.oiAdd), text: (v) => fmt(v, 1), fmt: (v) => fmtSigned(v, 2, '%'), ramp: [-oc, oc, (v) => fmtSigned(v, 0, '%')] },
    oirf: { grp: 'OI', label: 'OI rising / falling', split: true, title: 'Names whose net OI rose (top) or fell (bottom) since the previous scan',
      cell: (x) => (x.oi_in ? { split: [count(x.oi_rise, x.oi_in, C.oiAdd), count(x.oi_fall, x.oi_in, C.oiRed)] } : null),
      value: (x) => (x.oi_in ? { text: `${x.oi_rise}↑ ${x.oi_fall}↓` } : null), rank: (x) => (x.oi_in ? (x.oi_rise - x.oi_fall) / x.oi_in : null),
      rows: (x) => [{ color: C.oiAdd, label: 'OI rising', value: x.oi_in ? `${x.oi_rise}/${x.oi_in} · ${pcs(x.oi_rise, x.oi_in)}` : '–' }, { color: C.oiRed, label: 'OI falling', value: x.oi_in ? `${x.oi_fall}/${x.oi_in} · ${pcs(x.oi_fall, x.oi_in)}` : '–' }],
      legend: [[C.oiAdd, 'share rising'], [C.oiRed, 'share falling']] },
    adds: { grp: 'OI', label: 'Total OI added', title: 'Candles with an unusual OI addition so far today, summed over the group’s names',
      cell: (x, mx) => (x.add_k != null ? { fill: seqScale(0, mx || 1, C.mid, C.oiAdd, 0.08)(x.add_k), text: String(x.add_k) } : null), max: (x) => x.add_k,
      value: (x) => ({ text: String(x.add_k ?? '–'), sub: x.add_new ? `+${x.add_new}` : '' }), rank: (x) => x.add_k,
      rows: (x) => [{ color: C.oiAdd, label: 'OI addition events today', value: String(x.add_k ?? '–') }, { label: 'new in the latest interval', value: String(x.add_new ?? '–') }, { label: 'names with an event today', value: String(x.add_k_names ?? '–') }], legend: [[C.oiAdd, 'more events']] },
    cuts: { grp: 'OI', label: 'Total OI reduced', title: 'Candles with an unusual OI reduction so far today, summed over the group’s names',
      cell: (x, mx) => (x.red_k != null ? { fill: seqScale(0, mx || 1, C.mid, C.oiRed, 0.08)(x.red_k), text: String(x.red_k) } : null), max: (x) => x.red_k,
      value: (x) => ({ text: String(x.red_k ?? '–'), sub: x.red_new ? `+${x.red_new}` : '' }), rank: (x) => x.red_k,
      rows: (x) => [{ color: C.oiRed, label: 'OI reduction events today', value: String(x.red_k ?? '–') }, { label: 'new in the latest interval', value: String(x.red_new ?? '–') }], legend: [[C.oiRed, 'more events']] },
    rvmed: { grp: 'RVOL', label: 'Median RVOL', title: 'Median RVOL % of the group (100 = its normal volume to this time)',
      get: (x) => x.rvol_med, color: seqScale(40, rvMax, C.mid, C.rvol, 0.04), text: (v) => v.toFixed(0), fmt: (v) => v.toFixed(0), ramp: [40, rvMax, (v) => v.toFixed(0)] },
    rv100: { grp: 'RVOL', label: '> 100', title: `Names with RVOL above ${c.rvol_active}`,
      cell: (x) => (x.rvol_n ? count(x.rvol_k, x.rvol_n, C.rvol) : null), value: (x) => ({ text: `${x.rvol_k}`, sub: pcs(x.rvol_k, x.rvol_n) }), rank: (x) => (x.rvol_n ? x.rvol_k / x.rvol_n : null),
      rows: (x) => [{ color: C.rvol, label: `RVOL above ${c.rvol_active}`, value: `${x.rvol_k}/${x.rvol_n} · ${pcs(x.rvol_k, x.rvol_n)}` }, { label: 'median RVOL', value: fmt(x.rvol_med, 0) }], legend: [[C.rvol, 'share above 100']] },
    rvud: { grp: 'RVOL', label: 'Rising / falling', split: true, title: 'Names whose RVOL rose (top) or fell (bottom) since the previous scan',
      cell: (x) => (x.rv_in ? { split: [count(x.rv_up, x.rv_in, C.rvol), count(x.rv_dn, x.rv_in, C.flat)] } : null),
      value: (x) => (x.rv_in ? { text: `${x.rv_up}↑ ${x.rv_dn}↓` } : null), rank: (x) => (x.rv_in ? (x.rv_up - x.rv_dn) / x.rv_in : null),
      rows: (x) => [{ color: C.rvol, label: 'RVOL rising', value: x.rv_in ? `${x.rv_up}/${x.rv_in} · ${pcs(x.rv_up, x.rv_in)}` : '–' }, { color: C.flat, label: 'RVOL falling', value: x.rv_in ? `${x.rv_dn}/${x.rv_in} · ${pcs(x.rv_dn, x.rv_in)}` : '–' }],
      legend: [[C.rvol, 'share rising'], [C.flat, 'share falling']] },
  };
}

function heatCell(def, x, mx) {
  if (!x || !x.n) return null;
  if (def.cell) return def.cell(x, mx);
  const v = def.get(x);
  return v == null ? null : { fill: def.color(v), text: def.text(v) };
}
function heatValue(def, x) {
  if (!x || !x.n) return { text: '–' };
  if (def.value) return def.value(x) || { text: '–' };
  const v = def.get(x);
  return { text: v == null ? '–' : def.fmt(v) };
}
function heatTip(def, r, t, ev) {
  const x = st(r.g, t), d = D();
  const rows = def.rows ? def.rows(x) : [{ label: def.label, value: def.get(x) == null ? '–' : def.fmt(def.get(x)) }];
  rows.push({ label: 'names up / down', value: x.n ? `${x.up} / ${x.down} of ${x.n}` : '–' }, { label: 'median Price %', value: fmtSigned(x.med, 2, '%') });
  const movers = [...(x.top_up || []), ...(x.top_down || [])].map((m) => `${m[0]} ${fmtSigned(m[1], 2, '%')}`);
  tip.show(ev, `${r.label} · ${d.scans[t].time}`, rows, movers.length ? 'Largest moves: ' + movers.join(', ') : null);
}
function heatLegend(def) {
  const el = h('div', { class: 'legend' });
  if (def.ramp) {
    const [lo, hi, f] = def.ramp;
    const stops = [0, 0.25, 0.5, 0.75, 1].map((p) => def.color(lo + (hi - lo) * p));
    el.append(h('span', { class: 'ramp' }, f(lo), h('span', { class: 'bar', style: { background: `linear-gradient(90deg, ${stops.join(',')})` } }), f(hi)));
  }
  for (const [c, t] of def.legend || []) el.append(h('span', { class: 'key' }, h('i', { style: { background: c } }), t));
  el.append(h('span', { text: 'Blank: no scan for that candle. Dashed: no data. Faded rows have fewer than ' + cfg().thin_group_n + ' names.' }));
  return el;
}
function metricPicker(defs, current, onpick, only) {
  const el = h('div', { class: 'picker' });
  const groups = {};
  for (const k of only || Object.keys(defs)) { const d = defs[k]; if (d) (groups[d.grp] = groups[d.grp] || []).push([k, d]); }
  for (const [g, items] of Object.entries(groups)) {
    el.append(h('div', { class: 'pick-g' }, h('span', { class: 'lab', text: g }), seg(items.map(([k, d]) => ({ v: k, t: d.label, title: d.title })), current, onpick)));
  }
  return el;
}

function heatCard(rows, defs, key, onpick, title, sub, opts = {}) {
  const d = D(), a = A(), def = defs[key] || defs.ud;
  const el = h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: title }), h('span', { class: 'card-s', text: sub }),
    opts.rankToggle ? h('span', { class: 'right' }, seg([{ v: 'fixed', t: 'Fixed rows' }, { v: 'rank', t: `Ranked at ${d.scans[a].time}` }], state.heatRank ? 'rank' : 'fixed', (v) => { state.heatRank = v === 'rank'; store.set('heatRank', state.heatRank); render(); })) : null));
  el.append(metricPicker(defs, key, onpick, opts.only));
  let list = rows;
  if (opts.rankToggle && state.heatRank) {
    const rk = (r) => (def.rank ? def.rank(st(r.g, a)) : def.get(st(r.g, a)));
    list = [...rows].sort((p, q) => (p.pin ? -1 : q.pin ? 1 : 0) || (rk(q) ?? -1e9) - (rk(p) ?? -1e9));
  }
  let mx = 0;
  if (def.max) list.forEach((r) => r.g.series.forEach((y, t) => { if (t <= a) mx = Math.max(mx, def.max(y) || 0); }));
  const box = h('div', { class: 'chart-wrap heat-wrap' });
  el.append(box, heatLegend(def));
  const draw = () => heatGrid(box, {
    title, rows: list.map((r) => ({ key: r.key, label: r.label, sub: r.sub || `${st(r.g, a).n || 0}${r.map_n ? '/' + r.map_n : ''}`, faded: (st(r.g, a).n || 0) < cfg().thin_group_n && !r.pin, bold: r.pin, sel: r.sel })),
    cols: d.cols, cursorCol: d.scanCol[a], rowH: def.split ? 30 : 26, valW: 96, valHead: d.scans[a].time,
    cell: (i, j) => { const t = d.colScan[j]; if (t === undefined || t > a) return null; return heatCell(def, st(list[i].g, t), mx) || { empty: true }; },
    value: (i) => heatValue(def, st(list[i].g, a)),
    tip: (i, j, ev) => heatTip(def, list[i], d.colScan[j], ev),
    onRow: opts.onRow ? (i) => opts.onRow(list[i]) : null,
  });
  return [el, draw];
}

// ------------------------------------------------------------------ SECTORS
function renderSectors(el) {
  const d = D(), a = A(), later = [];
  if (state.sector && !d.groups.sector[state.sector]) state.sector = null;
  const sector = state.sector;
  const secOpts = [['', 'All sectors'], ...sectorRows().map((r) => [r.sector, `${r.label} · ${st(r.g, a).n || 0}`])];
  el.replaceChildren();
  el.append(h('div', { class: 'toolbar' },
    select(secOpts, sector || '', (v) => { state.sector = v || null; render(); }, 'Sector'),
    sector ? h('span', { class: 'crumb' }, h('a', { text: 'All sectors', onclick: () => { state.sector = null; render(); } }), '›', h('b', { text: sector }), h('span', { class: 'muted', text: '· industries' })) : h('span', { class: 'muted small', text: 'Pick a sector to see its industries.' })));
  const rows = sector ? sectorRows('industry', sector) : sectorRows('sector');
  const top = sector ? { level: 'sector', key: sector, g: d.groups.sector[sector], label: `All of ${sector}`, pin: true, map_n: d.secLayout[sector]?.map_n }
    : { level: 'market', key: 'market', g: mkt(), label: state.scope === 'fo' ? 'All F&O map names' : 'All stocks', pin: true };
  if (sector) el.append(sectorSummary(sector));
  el.append(matrixCard([top, ...rows], sector));
  const defs = heatDefs();
  const [hc, drawHeat] = heatCard([top, ...rows], defs, state.heat, (k) => { state.heat = k; store.set('heat', k); render(); },
    sector ? `${sector} industries through the day` : 'Sectors through the day', 'one column per completed candle · pick a measure',
    { rankToggle: true, onRow: (r) => (r.level === 'sector' && r.key !== 'market' && !sector ? goSector(r.key) : null) });
  el.append(hc);
  later.push(drawHeat);
  el.append(h('div', { class: 'section-h' }, h('span', { class: 't', text: sector ? `${sector} industries` : 'Sector cards' }),
    h('span', { class: 's', text: 'names up and down, then the median Price % (dashed: all stocks) and the median net OI % through the day. Each chart sits on its own scale so its shape is visible: read the axis before comparing two cards.' })));
  const grid = h('div', { class: 'grid cards' });
  el.append(grid);
  for (const r of rows) grid.append(sectorCard(r, later, !sector));
  if (sector) el.append(stocksInGroup(sector));
  later.forEach((f) => f());
}

function sectorSummary(sector) {
  const d = D(), a = A(), g = d.groups.sector[sector], x = st(g, a), mapN = d.secLayout[sector]?.map_n;
  const kv = (label, v) => h('div', {}, h('div', { class: 'kv-l', text: label }), h('div', { class: 'kv-v' }, v));
  return h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: sector }), h('span', { class: 'card-s', text: `${x.n || 0} of ${mapN || x.n || 0} mapped names in this scan` }), h('span', { class: 'right' }, scorePill(x, 'Sector score'))),
    h('div', { class: 'kv', style: { gridTemplateColumns: 'repeat(6, minmax(0, 1fr))' } },
      kv('Up', bigCount(x.up, x.n, 'up')), kv('Down', bigCount(x.down, x.n, 'down')), kv('Median Price %', fmtSigned(x.med, 2, '%')),
      kv('Last candle', x.i_n ? h('span', {}, `${x.i_up}`, h('span', { class: 'gl up', text: '▲' }), ` ${x.i_down}`, h('span', { class: 'gl down', text: '▼' })) : '–'),
      kv('> PD VWAP', kn(x.vwap_k, x.vwap_n)), kv('Median net OI %', fmtSigned(x.oi_med, 2, '%'))));
}

function matrixCard(rows, sector) {
  const a = A(), c = cfg();
  const dv = (center, clamp, neg, pos) => divScale(center, clamp, neg, C.mid, pos);
  const sh = (hue) => seqScale(0, 100, C.mid, hue, 0.06);
  const evMax = (key) => Math.max(1, ...rows.filter((r) => !r.pin).map((r) => st(r.g, a)[key] || 0));
  const cnt = (kKey, nKey, hue, nf) => ({ get: (x) => (x[nKey] ? x[kKey] / x[nKey] : null), cell: (x) => (x[nKey] ? { fill: (nf || sh(hue))((100 * x[kKey]) / x[nKey]), k: x[kKey], p: pcs(x[kKey], x[nKey]) } : null) });
  const cols = [
    { grp: 'Direction', key: 'med', label: 'Median', title: 'Median Price % vs the previous close', get: (x) => x.med, cell: (x) => (x.med == null ? null : { fill: dv(0, c.heat_clamp_price_pct, C.down, C.up)(x.med), t: fmtSigned(x.med, 2, '%') }) },
    { grp: 'Direction', key: 'up', label: '▲ Up', title: 'Names up on the day', ...cnt('up', 'n', C.up) },
    { grp: 'Direction', key: 'down', label: '▼ Down', title: 'Names down on the day', ...cnt('down', 'n', C.down) },
    { grp: 'Direction', key: 'i_med', label: 'Last candle', title: 'Median change since the previous scan (matched names, pts)', get: (x) => x.i_med, cell: (x) => (x.i_med == null ? null : { fill: dv(0, c.heat_clamp_interval_pp, C.down, C.up)(x.i_med), t: fmtSigned(x.i_med, 2) }) },
    { grp: 'Location', key: 'pdh', label: '> PD high', title: 'Names above the previous day’s high', ...cnt('pdh_k', 'pdh_n', C.up) },
    { grp: 'Location', key: 'vwap', label: '> PD VWAP', title: 'Names above the previous day’s VWAP', ...cnt('vwap_k', 'vwap_n', null, dv(50, 50, C.down, C.up)) },
    { grp: 'Location', key: 'pdla', label: '> PD low', title: 'Names above the previous day’s low', ...cnt('pdla_k', 'pdl_n', null, dv(50, 50, C.down, C.up)) },
    { grp: 'OI', key: 'oi_med', label: 'Median OI', title: 'Median net OI % on the day', get: (x) => x.oi_med, cell: (x) => (x.oi_med == null ? null : { fill: dv(0, c.heat_clamp_oi_pct, C.oiRed, C.oiAdd)(x.oi_med), t: fmtSigned(x.oi_med, 2, '%') }) },
    { grp: 'OI', key: 'oi_up', label: 'OI ↑', title: 'Names with net OI up on the day', ...cnt('oi_up', 'oi_n', C.oiAdd) },
    { grp: 'OI', key: 'oi_down', label: 'OI ↓', title: 'Names with net OI down on the day', ...cnt('oi_down', 'oi_n', C.oiRed) },
    { grp: 'OI', key: 'add_k', label: 'Total added', title: 'Unusual OI addition events so far today, summed over the names (+ new in the latest interval)', get: (x) => x.add_k, cell: (x) => (x.add_k == null ? null : { fill: seqScale(0, evMax('add_k'), C.mid, C.oiAdd, 0.06)(x.add_k), t: String(x.add_k), p: x.add_new ? `+${x.add_new}` : '' }) },
    { grp: 'OI', key: 'red_k', label: 'Total reduced', title: 'Unusual OI reduction events so far today, summed over the names (+ new in the latest interval)', get: (x) => x.red_k, cell: (x) => (x.red_k == null ? null : { fill: seqScale(0, evMax('red_k'), C.mid, C.oiRed, 0.06)(x.red_k), t: String(x.red_k), p: x.red_new ? `+${x.red_new}` : '' }) },
    { grp: 'RVOL', key: 'rvol_med', label: 'Median', title: 'Median RVOL % (100 = normal for this time)', get: (x) => x.rvol_med, cell: (x) => (x.rvol_med == null ? null : { fill: seqScale(40, c.heat_rvol_max, C.mid, C.rvol, 0.04)(x.rvol_med), t: x.rvol_med.toFixed(0) }) },
    { grp: 'RVOL', key: 'rvol_k', label: '> 100', title: `Names with RVOL above ${c.rvol_active}`, ...cnt('rvol_k', 'rvol_n', C.rvol) },
    { grp: 'RVOL', key: 'rv_up', label: 'Rising', title: 'Names whose RVOL rose since the previous scan', ...cnt('rv_up', 'rv_in', C.rvol) },
    { grp: 'RVOL', key: 'rv_dn', label: 'Falling', title: 'Names whose RVOL fell since the previous scan', ...cnt('rv_dn', 'rv_in', C.flat) },
    { grp: 'Score', key: 'score', label: 'Score', title: 'Group score: direction, strengthened when OI is building', get: (x) => x.score, cell: null },
  ];
  const srt = state.mxSort;
  const body = rows.filter((r) => !r.pin);
  if (srt && srt.key !== 'name') {
    const ccol = cols.find((q) => q.key === srt.key);
    if (ccol) body.sort((p, q) => { const va = ccol.get(st(p.g, a)), vb = ccol.get(st(q.g, a)); if (va == null && vb == null) return 0; if (va == null) return 1; if (vb == null) return -1; return (va - vb) * srt.dir; });
  }
  const list = [...rows.filter((r) => r.pin), ...body.filter((r) => r.key !== 'Unmapped'), ...body.filter((r) => r.key === 'Unmapped')];
  const tbl = h('table', { class: 'mx' });
  const gr = h('tr', {}, h('th', {}));
  const groups = [];
  cols.forEach((q) => { const last = groups[groups.length - 1]; if (last && last.g === q.grp) last.n++; else groups.push({ g: q.grp, n: 1 }); });
  groups.forEach((g2, i) => { if (i) gr.append(h('th', { class: 'gap' })); gr.append(h('th', { class: g2.n > 1 ? 'grp' : '', colspan: g2.n, text: g2.n > 1 ? g2.g : '' })); });
  const hr = h('tr', {}, h('th', { class: 'sortable' + (srt.key === 'name' ? ' sorted' : ''), style: { textAlign: 'left' }, text: sector ? 'Industry' : 'Sector', title: 'Fixed order (largest groups first)', onclick: () => { state.mxSort = { key: 'name', dir: 1 }; store.set('mxSort', state.mxSort); render(); } }));
  cols.forEach((q, i) => {
    if (i && cols[i - 1].grp !== q.grp) hr.append(h('th', { class: 'gap' }));
    hr.append(h('th', { class: 'sortable' + (srt.key === q.key ? ' sorted' : ''), title: q.title, text: q.label + (srt.key === q.key ? (srt.dir < 0 ? ' ↓' : ' ↑') : ''),
      onclick: () => { state.mxSort = { key: q.key, dir: srt.key === q.key ? -srt.dir : -1 }; store.set('mxSort', state.mxSort); render(); } }));
  });
  tbl.append(h('thead', {}, gr, hr));
  const tb = h('tbody', {});
  for (const r of list) {
    const x = st(r.g, a);
    const tr = h('tr', { class: (r.pin ? 'mkt' : '') + ((x.n || 0) < cfg().thin_group_n && !r.pin ? ' thin' : '') });
    tr.append(h('td', { class: 'name', title: r.label, onclick: () => (r.level === 'sector' && !sector && !r.pin ? goSector(r.key) : null) }, r.pin ? h('b', { text: r.label }) : r.label, h('span', { class: 'n', text: `${x.n || 0}${r.map_n ? '/' + r.map_n : ''}` })));
    cols.forEach((q, i) => {
      if (i && cols[i - 1].grp !== q.grp) tr.append(h('td', { class: 'gap' }));
      if (q.key === 'score') { tr.append(h('td', {}, r.level === 'market' ? h('span', { class: 'muted', text: '–' }) : scorePill(x, `${r.label} score`, { short: false }))); return; }
      const cc = x.n ? q.cell(x) : null;
      if (!cc) { tr.append(h('td', { class: 'muted', text: '–' })); return; }
      const td = h('td', { style: { background: cc.fill, color: cc.fill ? inkFor(cc.fill) : null } }, cc.t != null ? cc.t : String(cc.k), cc.p ? h('span', { class: 'p', text: cc.p }) : null);
      td.addEventListener('pointermove', (ev) => { const rr = heatDefsRowTip(q, x); tip.show(ev, `${r.label} · ${q.label}`, rr, q.title); });
      td.addEventListener('pointerleave', () => tip.hide());
      tr.append(td);
    });
    tb.append(tr);
  }
  tbl.append(tb);
  return h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: sector ? `${sector}: industry matrix` : 'Sector matrix' }),
    h('span', { class: 'card-s', text: `every measure at ${D().scans[a].time}, each column on its own colour scale · click a header to rank` })),
  h('div', { class: 'mx-wrap' }, tbl));
}
function heatDefsRowTip(q, x) {
  const rows = [];
  const val2 = q.get ? q.get(x) : null;
  if (q.key === 'up' || q.key === 'down') rows.push({ label: q.key === 'up' ? 'up' : 'down', value: `${x[q.key]}/${x.n} · ${pcs(x[q.key], x.n)}` });
  else if (val2 != null) rows.push({ label: q.label, value: typeof val2 === 'number' && Math.abs(val2) <= 1 && q.key !== 'med' && q.key !== 'i_med' && q.key !== 'oi_med' ? `${Math.round(val2 * 100)}%` : String(fmt(val2, 2)) });
  rows.push({ label: 'names up / down', value: `${x.up} / ${x.down} of ${x.n}` });
  return rows;
}
const inkFor = (bg) => { try { return bg && bg[0] === '#' ? (luma(bg) > 0.33 ? '#0d1524' : '#ffffff') : null; } catch { return null; } };
function luma(hex) {
  const n = parseInt(hex.slice(1, 7), 16), f = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * f((n >> 16) & 255) + 0.7152 * f((n >> 8) & 255) + 0.0722 * f(n & 255);
}

function sectorCard(r, later, clickToDrill) {
  const d = D(), a = A(), x = st(r.g, a), thin = (x.n || 0) < cfg().thin_group_n, M = mkt();
  const el = h('div', { class: 'card scard' + (thin ? ' thin' : ''), onclick: () => (clickToDrill ? goSector(r.sector) : null) });
  el.append(h('div', { class: 'scard-h' }, h('div', {}, h('div', { class: 'scard-t', text: r.label }),
    h('div', { class: 'scard-n', text: `${x.n || 0} of ${r.map_n || x.n || 0} names in this scan${thin ? ' · thin group' : ''}` })),
  scorePill(x, r.level === 'industry' ? 'Industry score' : 'Sector score')));
  const lc = x.i_n ? [String(x.i_up), h('span', { class: 'gl up', text: '▲' }), ` ${x.i_down}`, h('span', { class: 'gl down', text: '▼' })] : ['–'];
  el.append(h('div', { class: 'ud' }, bigCount(x.up, x.n, 'up'), bigCount(x.down, x.n, 'down'), x.flat ? h('span', { class: 'unch', text: `${x.flat} unch.` }) : null,
    h('span', { class: 'lc', title: 'Matched names up and down since the previous scan' }, h('span', { class: 'lc-l', text: 'Last candle' }), h('span', { class: 'lc-v' }, ...lc))),
  bar100([{ label: 'Up', v: x.up, color: C.up }, { label: 'Unchanged', v: x.flat, color: C.flat }, { label: 'Down', v: x.down, color: C.down }]));
  el.append(h('div', { class: 'mini-h' }, h('span', { class: 'k', text: 'Price' }), h('span', { class: 'v', text: `median ${fmtSigned(x.med, 2, '%')}` }),
    h('span', { class: 'r', text: x.i_med != null ? `last candle ${fmtSigned(x.i_med, 2, ' pts')}` : '' })));
  const c1 = h('div', { class: 'scard-chart' });
  el.append(c1);
  el.append(h('div', { class: 'mini-h' }, h('span', { class: 'k', text: 'OI' }), h('span', { class: 'v', text: `median ${fmtSigned(x.oi_med, 2, '%')}` }),
    h('span', { class: 'r', title: 'Names with net OI up and down on the day' }, x.oi_n ? h('span', {}, 'net OI ', h('b', { style: { color: C.oiAdd }, text: `${x.oi_up}↑` }), ' ', h('b', { style: { color: C.oiRed }, text: `${x.oi_down}↓` })) : '')));
  const c2 = h('div', { class: 'scard-chart oi' });
  el.append(c2);
  later.push(() => {
    lineChart(c1, { xDomain: d.domain, xs: asofXs(), nowX: nowX(), height: 80, noXAxis: true, signFill: { pos: C.up, neg: C.down },
      series: [{ name: 'All stocks', values: series(M, 'med'), color: C.ink4, width: 1.3, dash: '3 3', noEnd: true }, { name: 'Median', sign: true, values: series(r.g, 'med') }],
      y: { ref: 0, minSpan: 1, pad: 0.12, unit: '%', tickCount: 3, fmt: (v) => fmtSigned(v, 2, '%') },
      tipRows: (i) => { const y = st(r.g, i); return [{ label: 'median Price %', value: fmtSigned(y.med, 2, '%') }, { color: C.up, label: 'up', value: y.n ? `${y.up}/${y.n} · ${pcs(y.up, y.n)}` : '–' }, { color: C.down, label: 'down', value: y.n ? `${y.down}/${y.n} · ${pcs(y.down, y.n)}` : '–' }, { label: 'all stocks median (dashed)', value: fmtSigned(st(M, i).med, 2, '%') }]; } });
    lineChart(c2, { xDomain: d.domain, xs: asofXs(), nowX: nowX(), height: 92, signFill: { pos: C.oiAdd, neg: C.oiRed },
      series: [{ name: 'median OI', sign: true, values: series(r.g, 'oi_med') }],
      y: { ref: 0, minSpan: 0.6, pad: 0.15, unit: '%', tickCount: 3, fmt: (v) => fmtSigned(v, 2, '%') },
      tipRows: (i) => { const y = st(r.g, i); return [{ label: 'median net OI %', value: fmtSigned(y.oi_med, 2, '%') }, { color: C.oiAdd, label: 'names with net OI up', value: y.oi_n ? `${y.oi_up}/${y.oi_n} · ${pcs(y.oi_up, y.oi_n)}` : '–' }, { color: C.oiRed, label: 'names with net OI down', value: y.oi_n ? `${y.oi_down}/${y.oi_n} · ${pcs(y.oi_down, y.oi_n)}` : '–' }]; } });
  });
  return el;
}

function stocksInGroup(sector) {
  const d = D(), a = A();
  const members = d.stocks.filter((m) => m.sector === sector && m.pres[a] && inScope(m) && val(m, 'price_pct', a) != null)
    .sort((p, q) => val(q, 'price_pct', a) - val(p, 'price_pct', a) || p.sym.localeCompare(q.sym));
  const ext = Math.max(1, ...members.map((m) => Math.abs(val(m, 'price_pct', a))));
  const el = h('div', { class: 'card' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: `Stocks in ${sector}` }), h('span', { class: 'card-s', text: `ranked by Price % at ${d.scans[a].time} · click a stock for its OI detail` })));
  const tbl = h('table', { class: 'tbl' });
  tbl.append(h('thead', {}, h('tr', {}, ...['Symbol', 'Industry', 'Price %', '', 'Last candle', 'Location', 'RVOL', 'OI %', 'OI added', 'OI reduced'].map((t, i) => h('th', { class: i >= 2 && i !== 3 && i !== 5 ? 'num' : '', text: t })))));
  const tb = h('tbody', {});
  const N = d.scans[a].candles;
  for (const m of members) {
    const p = val(m, 'price_pct', a);
    const w = (46 * Math.abs(p)) / ext;
    const barCell = h('td', { style: { width: '120px' } }, h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', alignItems: 'center', height: '14px' } },
      h('div', { style: { display: 'flex', justifyContent: 'flex-end', borderRight: `1px solid ${C.ink4}`, height: '100%', alignItems: 'center' } }, p < 0 ? h('i', { style: { display: 'block', height: '10px', width: w * 2 + '%', background: C.down, borderRadius: '3px 0 0 3px' } }) : null),
      h('div', { style: { display: 'flex', height: '100%', alignItems: 'center' } }, p > 0 ? h('i', { style: { display: 'block', height: '10px', width: w * 2 + '%', background: C.up, borderRadius: '0 3px 3px 0' } }) : null)));
    tb.append(h('tr', { class: 'click' + (state.stock === m.sym ? ' sel' : ''), onclick: () => openInspector(m.sym) },
      h('td', {}, h('div', { class: 'sym', text: m.sym }), h('div', { class: 'sym-d', text: m.desc })), h('td', { text: m.industry }),
      h('td', { class: 'num' }, chg(p)), barCell, h('td', { class: 'num', text: m.d.dprice[a] == null ? '–' : fmtSigned(m.d.dprice[a], 2) }),
      h('td', {}, locTiny(m.d.loc[a])), h('td', { class: 'num' }, rvolBar(val(m, 'rvol_pct', a), 28)), h('td', { class: 'num', text: fmtSigned(val(m, 'oi_pct', a), 2, '%') }),
      h('td', { class: 'num' }, freqText(m.d.add_k[a], N)), h('td', { class: 'num' }, freqText(m.d.red_k[a], N))));
  }
  tbl.append(tb);
  el.append(h('div', { class: 'tbl-wrap' }, tbl));
  return el;
}
const rvolBar = (v, w = 40) => (v == null ? h('span', { class: 'muted', text: '–' }) : mbar(v, 300, C.rvol, v.toFixed(0), w));
const freqText = (k, N) => (k == null ? h('span', { class: 'muted', text: '–' }) : h('span', { class: 'freq' + (k ? '' : ' zero') }, h('b', { text: `${k}/${N}` }), h('span', { class: 'muted', text: ` · ${pcs(k, N)}` })));
const LOC_TINY = ['≤ PDL', '> PDL', '> VWAP', '> PDH'];
const locTiny = (l) => (l == null ? h('span', { class: 'muted', text: '–' }) : h('span', { class: 'loc', title: LOC_LONG[l] }, locEl(l, true), LOC_TINY[l]));
const freqBar = (k, N, color) => (k == null ? h('span', { class: 'muted', text: '–' }) : mbar(k, Math.max(1, N), color, `${k}/${N} · ${pcs(k, N)}`, 32));

// ------------------------------------------------------------------ STOCKS
function sortableTable(id, cols, rows, opts = {}) {
  const srt = state.sort[id] || opts.defaultSort || null;
  let data = rows;
  if (srt) {
    const c = cols.find((x) => x.key === srt.key);
    if (c) data = [...rows].sort((p, q) => { const va = c.get(p), vb = c.get(q); if (va == null && vb == null) return 0; if (va == null) return 1; if (vb == null) return -1; return (va < vb ? -1 : va > vb ? 1 : 0) * srt.dir; });
    if (srt.then) data = data; // stable sort keeps the default tie order
  }
  const tb = h('table', { class: 'tbl' + (opts.tableClass ? ' ' + opts.tableClass : '') });
  const tr = h('tr', {});
  for (const c of cols) {
    const on = srt && srt.key === c.key;
    const th = h('th', { class: (c.num ? 'num ' : '') + (c.sort === false ? '' : 'sortable') + (on ? ' sorted' : ''), text: c.label + (on ? (srt.dir > 0 ? ' ↑' : ' ↓') : '') });
    if (c.title) th.title = c.title;
    if (c.sort !== false) th.addEventListener('click', () => { const cur = state.sort[id] || srt; state.sort[id] = { key: c.key, dir: cur && cur.key === c.key ? -cur.dir : (c.num ? -1 : 1) }; render(); });
    tr.append(th);
  }
  tb.append(h('thead', {}, tr));
  const body = h('tbody', {});
  if (!data.length) body.append(h('tr', {}, h('td', { colspan: cols.length, class: 'empty-row', text: opts.empty || 'Nothing to show.' })));
  for (const r of data) {
    const row = h('tr', { class: (opts.onRow ? 'click' : '') + (opts.selected && opts.selected(r) ? ' sel' : '') });
    if (opts.onRow) row.addEventListener('click', () => opts.onRow(r));
    for (const c of cols) { const v = c.render ? c.render(r) : c.fmt ? c.fmt(c.get(r), r) : c.get(r); row.append(h('td', { class: (c.num ? 'num' : '') + (c.cls ? ' ' + c.cls : '') }, v instanceof Node ? v : String(v ?? '–'))); }
    body.append(row);
  }
  tb.append(body);
  return h('div', { class: 'tbl-wrap' }, tb);
}

function groupOf(m, level) {
  const d = D();
  return level === 'sector' ? d.groups.sector[m.sector] : d.groups.industry[m.sector + '|' + m.industry];
}

function stockCols(a, side) {
  const N = D().scans[a].candles;
  const sc = (m, level) => { const g = groupOf(m, level); return m.klass === 'unmapped' ? null : st(g, a).score ?? null; };
  const cols = [
    { key: 'sym', label: 'Symbol', get: (m) => m.sym, render: (m) => h('div', {}, h('div', { class: 'sym', text: m.sym }), h('div', { class: 'sym-d', text: m.desc, title: m.desc })) },
    { key: 'sector', label: 'Sector', cls: 'wrap', get: (m) => m.sector },
    { key: 'industry', label: 'Industry', cls: 'wrap', get: (m) => m.industry },
    { key: 'ssc', label: 'Sector score', title: 'How the stock’s sector is doing: direction, strengthened when OI is building. Hover for the reasons.', num: true, get: (m) => sc(m, 'sector'),
      render: (m) => (m.klass === 'unmapped' ? h('span', { class: 'pill na', text: 'n/a' }) : scorePill(st(groupOf(m, 'sector'), a), `${m.sector} (sector)`, { short: true })) },
    { key: 'isc', label: 'Industry score', title: 'How the stock’s industry is doing: direction, strengthened when OI is building. Hover for the reasons.', num: true, get: (m) => sc(m, 'industry'),
      render: (m) => (m.klass === 'unmapped' ? h('span', { class: 'pill na', text: 'n/a' }) : scorePill(st(groupOf(m, 'industry'), a), `${m.industry} (industry)`, { short: true })) },
    { key: 'price', label: 'Price %', num: true, get: (m) => val(m, 'price_pct', a), render: (m) => chg(val(m, 'price_pct', a)) },
    { key: 'dp', label: 'Last candle', num: true, title: 'Change in Price % since the previous scan, in points of the previous close', get: (m) => m.d.dprice[a], fmt: (v) => (v == null ? '–' : fmtSigned(v, 2)) },
    { key: 'loc', label: 'Location', title: 'Where the close sits: ≤ PDL, above PD low, above PD VWAP, above PD high', get: (m) => m.d.loc[a], render: (m) => locTiny(m.d.loc[a]) },
    { key: 'rvol', label: 'RVOL', num: true, title: 'RVOL % (100 = normal volume for this time)', get: (m) => val(m, 'rvol_pct', a), render: (m) => rvolBar(val(m, 'rvol_pct', a), 28) },
    { key: 'oi', label: 'OI %', num: true, title: 'Net change in near + next futures OI', get: (m) => val(m, 'oi_pct', a), fmt: (v) => fmtSigned(v, 2, '%') },
    { key: 'add', label: 'OI added', num: true, title: `Completed candles with an unusual OI addition, out of ${N}`, get: (m) => m.d.add_k[a], render: (m) => freqText(m.d.add_k[a], N) },
    { key: 'red', label: 'OI reduced', num: true, title: `Completed candles with an unusual OI reduction, out of ${N}`, get: (m) => m.d.red_k[a], render: (m) => freqText(m.d.red_k[a], N) },
    { key: 'ovf', label: 'OV % fut', num: true, title: '100 × today’s OI change ÷ futures volume so far', get: (m) => val(m, 'ov_fut_pct', a), fmt: (v) => fmtSigned(v, 1, '%') },
    { key: 'ovc', label: 'OV % cash', num: true, title: '100 × today’s OI change ÷ cash volume so far', get: (m) => val(m, 'ov_cash_pct', a), fmt: (v) => fmtSigned(v, 1, '%') },
  ];
  if (side === 'bull' || side === 'bear') {
    cols.push({ key: 'tier', label: 'Tier · held', num: true, title: `${side === 'bull' ? 'Strong = also above PD high' : 'Strong = also at or below PD low'}. Held = scans in a row the stock has met the rule.`,
      get: (m) => m.d[side][a] * 1000 + m.d[side + '_streak'][a],
      render: (m) => { const v = m.d[side + '_streak'][a]; return h('span', { title: `met the rule for ${v} scan${v === 1 ? '' : 's'} in a row` }, h('b', { text: m.d[side][a] === 2 ? 'Strong' : 'Base' }), h('span', { class: 'muted', text: ` · ${v}` })); } });
  }
  return cols;
}

function renderStocks(el) {
  const d = D(), a = A(), thr = cfg().rvol_active, f = state.filt;
  const base = d.stocks.filter((m) => m.pres[a] && inScope(m));
  const nb = base.filter((m) => m.d.bull[a]).length, ns = base.filter((m) => m.d.bear[a]).length;
  const side = state.side;
  const secs = [...new Set(base.map((m) => m.sector))].sort();
  const search = h('input', { class: 'input', placeholder: 'Search symbol or name', value: f.q, style: { width: '220px' },
    oninput: (ev) => { f.q = ev.target.value; clearTimeout(renderStocks.tm); renderStocks.tm = setTimeout(() => { render(); const i = document.querySelector('#tab-stocks input.input'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 220); } });
  const rows = base.filter((m) => (side === 'all' || m.d[side][a]) && (!f.sector || m.sector === f.sector)
    && (!f.q || m.sym.includes(f.q.toUpperCase()) || m.desc.toUpperCase().includes(f.q.toUpperCase())));
  const rules = {
    bull: `Bullish: up on the day, above PD VWAP and RVOL above ${thr}. Strong if also above PD high. OI is shown beside it but never decides the label.`,
    bear: `Bearish: down on the day, at or below PD VWAP and RVOL above ${thr}. Strong if also at or below PD low. OI is shown beside it but never decides the label.`,
    all: 'Every stock in the scan. Click a column to sort, a row for the stock’s OI detail.',
  };
  el.replaceChildren(
    h('div', { class: 'toolbar' },
      seg([{ v: 'bull', t: 'Bullish', n: nb }, { v: 'bear', t: 'Bearish', n: ns }, { v: 'all', t: 'All stocks', n: base.length }], side, (v) => { state.side = v; store.set('side', v); render(); }, 'lg'),
      select([['', 'All sectors'], ...secs.map((x) => [x, x])], f.sector, (v) => { f.sector = v; render(); }, 'Sector filter'), search,
      h('span', { class: 'grow' }), h('span', { class: 'muted small', text: `${rows.length} shown` })),
    h('div', { class: 'rule', text: rules[side] }));
  const defaults = { bull: { key: 'price', dir: -1 }, bear: { key: 'price', dir: 1 }, all: { key: 'price', dir: -1 } };
  let data = rows;
  if (side !== 'all') data = [...rows].sort((p, q) => q.d[side][a] - p.d[side][a] || q.d[side + '_streak'][a] - p.d[side + '_streak'][a] || Math.abs(val(q, 'price_pct', a)) - Math.abs(val(p, 'price_pct', a)));
  const tableCard = h('div', { class: 'card flush' });
  tableCard.append(sortableTable('stocks-' + side, stockCols(a, side), data, {
    tableClass: 'stick1', defaultSort: side === 'all' ? defaults.all : null, onRow: (m) => openInspector(m.sym), selected: (m) => m.sym === state.stock,
    empty: side === 'all' ? 'No stocks match.' : `No ${side === 'bull' ? 'bullish' : 'bearish'} stocks at ${d.scans[a].time}.` }));
  el.append(tableCard);
}

// ------------------------------------------------------------------ stock inspector
function openInspector(sym) {
  const d = D();
  if (!d || (!d.stockBy[sym] && !d.benchBy[sym])) return;
  state.stock = sym;
  renderInspector();
  openSheet('inspector');
  if (state.tab === 'stocks') render();
}
function eventPlacement(m, kind) {
  const d = D(), a = A(), K = d.scans[a].candles;
  const cells = new Array(Math.max(0, K)).fill(0), gaps = [];
  let lastK = 0, lastN = 0, bad = false;
  for (let t = 0; t <= a; t++) {
    if (!m.pres[t]) continue;
    const k = m.d[kind + '_k'][t], N = d.scans[t].candles;
    if (k == null || N < 1) continue;
    const diff = k - lastK;
    if (diff < 0) bad = true;
    else if (diff > 0) {
      if (N - lastN === 1 && diff === 1) cells[N - 1] += 1;
      else if (N - lastN === 1) { bad = true; cells[N - 1] += diff; } else gaps.push({ from: lastN + 1, to: N, count: diff });
    }
    lastK = k; lastN = N;
  }
  return { K, cells, gaps, total: m.d[kind + '_k'][a], bad, misfit: !!m.d.k_misfit[a] };
}
function eventStrip(parent, m, kind, label, color) {
  const p = eventPlacement(m, kind), d = D();
  const box = h('div', { class: 'evstrip' });
  box.append(h('div', { class: 'ev-h' }, h('b', { text: p.total == null ? '–' : `${p.total}/${p.K}` }), h('span', { class: 'muted', text: p.total == null ? '' : ` · ${pcs(p.total, p.K)}` }), ` completed candles with an ${label}`,
    p.misfit ? h('span', { class: 'flag', text: ' · values do not fit this candle count; check the capture time' }) : null,
    p.bad ? h('span', { class: 'flag', text: ' · the count went down between scans' }) : null));
  parent.append(box);
  const W = Math.max(260, (parent.clientWidth || 520) - 4), cw = Math.min(20, (W - 4) / Math.max(1, p.K)), H = p.gaps.length ? 42 : 24;
  const svgW = Math.max(10, p.K * cw + 4, Math.min(W, 360));
  const svg = s('svg', { width: svgW, height: H, class: 'chart' });
  for (let i = 0; i < p.K; i++) {
    const filled = p.cells[i] > 0;
    const r = s('rect', { x: i * cw + 1.5, y: 3, width: cw - 3, height: 16, rx: 3.5, fill: filled ? color : C.surface3, stroke: filled ? 'none' : C.line }, svg);
    const end = minutes(d.config.market_open) + (i + 1) * d.scans[A()].tf;
    r.addEventListener('pointermove', (ev) => tip.show(ev, `Candle ${i + 1} · ends ${hhmm(end)}`, [{ color: filled ? color : null, label: label, value: filled ? 'yes' : 'none placed' }]));
    r.addEventListener('pointerleave', () => tip.hide());
  }
  for (const gp of p.gaps) {
    const x0 = (gp.from - 1) * cw + 2, x1 = gp.to * cw - 2;
    s('path', { d: `M${x0},23V28H${x1}V23`, fill: 'none', stroke: C.ink3, 'stroke-width': 1.2 }, svg);
    const label = `${gp.count} in candles ${gp.from}–${gp.to}`, half = label.length * 2.9;
    const cx = Math.max(half + 1, Math.min(svgW - half - 1, (x0 + x1) / 2));
    s('text', { x: cx, y: 39, class: 'tick', 'text-anchor': 'middle' }, svg).textContent = label;
  }
  box.append(svg);
}
function renderInspector() {
  const d = D(), a = A(), m = d && (d.stockBy[state.stock] || d.benchBy[state.stock]);
  if (!m) { closeSheets(); return; }
  const isStock = !!d.stockBy[m.sym];
  const sg = isStock ? st(groupOf(m, 'sector'), a) : null, ig = isStock ? st(groupOf(m, 'industry'), a) : null;
  $('insTitle').replaceChildren(h('div', { class: 'ins-name', text: m.sym }), h('div', { class: 'ins-sub', text: m.desc }),
    h('div', { class: 'ins-sub', text: `${m.sector} · ${m.industry}${m.klass === 'unmapped' ? ' (not in the sector map)' : ''}` }),
    isStock && m.klass !== 'unmapped' ? h('div', { class: 'ins-pills' }, h('span', { class: 'lab', text: 'Sector' }), scorePill(sg, `${m.sector} (sector)`), h('span', { class: 'lab', text: 'Industry' }), scorePill(ig, `${m.industry} (industry)`)) : null);
  const body = $('insBody');
  body.replaceChildren();
  const N = d.scans[a].candles, p = val(m, 'price_pct', a), rv = val(m, 'rvol_pct', a);
  const kv = (l, v, sub) => h('div', {}, h('div', { class: 'kv-l', text: l }), h('div', { class: 'kv-v' }, v), sub ? h('div', { class: 'kv-s', text: sub }) : null);
  const status = m.d.bull[a] ? `Bullish (${m.d.bull[a] === 2 ? 'strong' : 'base'}) for ${m.d.bull_streak[a]} scan(s)` : m.d.bear[a] ? `Bearish (${m.d.bear[a] === 2 ? 'strong' : 'base'}) for ${m.d.bear_streak[a]} scan(s)` : 'Direction, location and RVOL do not all agree';
  body.append(h('div', { class: 'kv' },
    kv('Price %', chg(p), m.d.dprice[a] != null ? `${fmtSigned(m.d.dprice[a], 2, ' pts')} last candle` : 'vs previous close'),
    kv('OI %', fmtSigned(val(m, 'oi_pct', a), 2, '%'), m.d.doi[a] != null ? `${fmtSigned(m.d.doi[a], 2, ' pts')} since previous scan` : 'net, near + next'),
    kv('RVOL', rv == null ? '–' : rv.toFixed(0), rv == null ? '' : rv > cfg().rvol_active ? 'busier than normal' : 'at or below normal'),
    kv('Location', locEl(m.d.loc[a], true), m.d.loc[a] == null ? '' : LOC_SHORT[m.d.loc[a]]),
    kv('OI added', m.d.add_k[a] == null ? '–' : `${m.d.add_k[a]}/${N}`, m.d.add_k[a] == null ? '' : `${pcs(m.d.add_k[a], N)} of candles`),
    kv('OI reduced', m.d.red_k[a] == null ? '–' : `${m.d.red_k[a]}/${N}`, m.d.red_k[a] == null ? '' : `${pcs(m.d.red_k[a], N)} of candles`),
    kv('OV % futures', fmtSigned(val(m, 'ov_fut_pct', a), 1, '%'), 'OI change ÷ futures volume'),
    kv('OV % cash', fmtSigned(val(m, 'ov_cash_pct', a), 1, '%'), 'OI change ÷ cash volume')));
  body.append(h('div', { class: 'sub', text: status }));
  const blk = (t, sub) => h('div', { class: 'blk-h' }, h('span', { class: 'blk-t', text: t }), sub ? h('span', { class: 'blk-s', text: sub }) : null);
  const oiBox = h('div', {}, blk('OI recurrence', 'how often, not how much'));
  body.append(oiBox);
  eventStrip(oiBox, m, 'add', 'unusual OI addition', C.oiAdd);
  eventStrip(oiBox, m, 'red', 'unusual OI reduction', C.oiRed);
  oiBox.append(h('div', { class: 'hint', text: 'A filled cell is a candle where two consecutive scans show the event count rising by one. Across a missed scan, events are counted for the gap but not placed. Net OI % is a separate measure: frequent reductions can still leave net OI up.' }));
  if (a > 0) {
    const xs = asofXs(), idx = [...Array(a + 1).keys()];
    const v = (key) => idx.map((t) => (m.pres[t] ? val(m, key, t) : null));
    const box = h('div', {}, blk('Through the day'));
    const mk = (label, sub) => { box.append(h('div', { class: 'mini-h' }, h('span', { class: 'k', text: label }), h('span', { class: 'r', text: sub || '' }))); const c = h('div', { class: 'ins-chart' }); box.append(c); return c; };
    const c1 = mk('Price %', 'vs previous close'), c2 = mk('OI %', 'net change'), c3 = mk('RVOL', '100 = normal');
    body.append(box);
    const base = { xDomain: d.domain, xs, nowX: nowX(), height: 92 };
    lineChart(c1, { ...base, signFill: { pos: C.up, neg: C.down }, series: [{ name: 'Price %', sign: true, values: v('price_pct') }], y: { ref: 0, minSpan: 1, fmt: (x) => fmtSigned(x, 1, '%') } });
    if (v('oi_pct').some((x) => x != null)) lineChart(c2, { ...base, signFill: { pos: C.oiAdd, neg: C.oiRed }, series: [{ name: 'OI %', sign: true, values: v('oi_pct') }], y: { ref: 0, minSpan: 1, fmt: (x) => fmtSigned(x, 1, '%') } });
    else c2.append(h('div', { class: 'sub', text: 'No OI values for this name.' }));
    lineChart(c3, { ...base, series: [{ name: 'RVOL', color: C.rvol, values: v('rvol_pct') }], y: { ref: 100, minSpan: 40, fmt: (x) => x.toFixed(0) } });
    const lb = h('div', {}, blk('Location through the day', 'colour = where the close sits'));
    const strip = h('div', { style: { display: 'flex', gap: '2px', flexWrap: 'nowrap' } });
    d.cols.forEach((c, j) => {
      const t = d.colScan[j];
      const l = t !== undefined && t <= a && m.pres[t] ? m.d.loc[t] : null;
      const cell = h('span', { style: { flex: '1 1 0', height: '16px', borderRadius: '3px', background: l == null ? 'transparent' : C.loc[l], border: l == null ? `1px dashed ${C.line}` : 'none' } });
      cell.addEventListener('pointermove', (ev) => tip.show(ev, c.label, [{ label: 'location', value: l == null ? 'no scan' : LOC_LONG[l] }]));
      cell.addEventListener('pointerleave', () => tip.hide());
      strip.append(cell);
    });
    lb.append(strip, h('div', { class: 'legend' }, ...[3, 2, 1, 0].map((l) => h('span', { class: 'key' }, h('i', { style: { background: C.loc[l] } }), LOC_SHORT[l]))));
    body.append(lb);
  }
}

// ------------------------------------------------------------------ RVOL & OI
function renderRvol(el) {
  const d = D(), a = A(), M = mkt(), x = st(M, a), idx = [...Array(a + 1).keys()], xs = asofXs(), later = [];
  const tile = (title, sub, main, extra, draw) => {
    const t = h('div', { class: 'card tile' }, h('div', { class: 'tile-h' }, h('span', { class: 'eyebrow', text: title }), h('span', { class: 'card-s', text: sub })), main, extra);
    const c = h('div', { class: 'tile-chart' });
    t.append(c);
    later.push(() => draw(c));
    return t;
  };
  const base = { compact: true, height: 58, xDomain: d.domain, xs, nowX: nowX() };
  el.replaceChildren(h('div', { class: 'grid kpis five' },
    tile('Median RVOL', '100 = normal for this time', h('div', { class: 'bigrow' }, h('span', { class: 'big', text: fmt(x.rvol_med, 0) })), h('div', { class: 'sub', text: 'half the names trade above this pace' }),
      (c) => lineChart(c, { ...base, series: [{ name: 'median RVOL', color: C.rvol, values: series(M, 'rvol_med') }], y: { ref: 100, refLabel: '100', minSpan: 40, fmt: (v) => v.toFixed(0) } })),
    tile(`RVOL above ${cfg().rvol_active}`, 'names busier than normal', h('div', { class: 'bigrow' }, h('span', { class: 'big' }, String(x.rvol_k ?? '–'), h('span', { class: 'pct', text: pcs(x.rvol_k, x.rvol_n) }))), h('div', { class: 'sub', text: `of ${x.rvol_n} names` }),
      (c) => lineChart(c, { ...base, series: [{ name: 'share', color: C.rvol, values: idx.map((t) => (st(M, t).rvol_n ? (100 * st(M, t).rvol_k) / st(M, t).rvol_n : null)) }], y: { domain: [0, 100], ref: 50, refLabel: '50%', fmt: (v) => `${Math.round(v)}%` } })),
    tile('RVOL rising', intervalText(a), h('div', { class: 'bigrow' }, x.rv_in ? h('span', { class: 'big' }, String(x.rv_up), h('span', { class: 'pct', text: pcs(x.rv_up, x.rv_in) })) : h('span', { class: 'big muted', text: '–' })),
      h('div', { class: 'sub', text: x.rv_in ? `${x.rv_dn} falling (${pcs(x.rv_dn, x.rv_in)}) of ${x.rv_in} matched` : 'from the second scan' }),
      (c) => lineChart(c, { ...base, signFill: { pos: C.rvol, neg: C.flat }, series: [{ name: 'share rising', sign: true, values: idx.map((t) => (st(M, t).rv_in ? (100 * st(M, t).rv_up) / st(M, t).rv_in : null)) }], y: { domain: [0, 100], ref: 50, refLabel: '50%', fmt: (v) => `${Math.round(v)}%` } })),
    tile('Net OI up', 'names vs the previous session', h('div', { class: 'bigrow' }, h('span', { class: 'big' }, String(x.oi_up ?? '–'), h('span', { class: 'pct', text: pcs(x.oi_up, x.oi_n) }))),
      h('div', { class: 'sub', text: x.oi_n ? `${x.oi_down} with net OI down (${pcs(x.oi_down, x.oi_n)}) · median ${fmtSigned(x.oi_med, 2, '%')}` : '' }),
      (c) => lineChart(c, { ...base, signFill: { pos: C.oiAdd, neg: C.oiRed }, series: [{ name: 'share OI up', sign: true, values: idx.map((t) => (st(M, t).oi_n ? (100 * st(M, t).oi_up) / st(M, t).oi_n : null)) }], y: { domain: [0, 100], ref: 50, refLabel: '50%', fmt: (v) => `${Math.round(v)}%` } })),
    tile('Unusual OI events today', 'candles, summed over names', h('div', { class: 'bigrow' }, h('span', { class: 'mid' }, String(x.add_k ?? '–'), h('span', { class: 'pct', style: { color: C.oiAdd }, text: 'added' })), h('span', { class: 'mid' }, String(x.red_k ?? '–'), h('span', { class: 'pct', style: { color: C.oiRed }, text: 'reduced' }))),
      h('div', { class: 'sub', text: a ? `latest interval: +${x.add_new ?? 0} added · +${x.red_new ?? 0} reduced` : 'since the open' }),
      (c) => lineChart(c, { ...base, series: [{ name: 'added', color: C.oiAdd, values: series(M, 'add_k') }, { name: 'reduced', color: C.oiRed, values: series(M, 'red_k') }], y: { pad: 0.15, fmt: (v) => v.toFixed(0) } }))));
  const defs = heatDefs();
  const rows = sectorRows('sector');
  const top = { level: 'market', key: 'market', g: M, label: 'All stocks', pin: true };
  const [hc, drawHeat] = heatCard([top, ...rows], defs, state.rvHeat, (k) => { state.rvHeat = k; store.set('rvHeat', k); render(); },
    'Sector RVOL and OI through the day', 'relative volume next to OI, one column per candle', { only: ['rvmed', 'rv100', 'rvud', 'oiud', 'oirf', 'adds', 'cuts'], onRow: (r) => (r.level === 'sector' ? goSector(r.key) : null) });
  el.append(hc);
  later.push(drawHeat);
  el.append(participationCard(rows, top));
  const stocks = d.stocks.filter((m) => m.pres[a] && inScope(m));
  const topR = stocks.filter((m) => val(m, 'rvol_pct', a) != null).sort((p, q) => val(q, 'rvol_pct', a) - val(p, 'rvol_pct', a)).slice(0, 15);
  const acc = stocks.filter((m) => m.d.drvol[a] != null).sort((p, q) => q.d.drvol[a] - p.d.drvol[a]).slice(0, 15);
  const N = d.scans[a].candles;
  const rcols = [
    { key: 'sym', label: 'Symbol', get: (m) => m.sym, render: (m) => h('div', {}, h('div', { class: 'sym', text: m.sym }), h('div', { class: 'sym-d', text: m.industry })) },
    { key: 'rvol', label: 'RVOL', num: true, get: (m) => val(m, 'rvol_pct', a), render: (m) => rvolBar(val(m, 'rvol_pct', a), 28) },
    { key: 'price', label: 'Price %', num: true, get: (m) => val(m, 'price_pct', a), render: (m) => chg(val(m, 'price_pct', a)) },
    { key: 'oi', label: 'OI %', num: true, get: (m) => val(m, 'oi_pct', a), fmt: (v) => fmtSigned(v, 2, '%') },
    { key: 'add', label: 'OI added', num: true, get: (m) => m.d.add_k[a], render: (m) => freqText(m.d.add_k[a], N) },
    { key: 'ovf', label: 'OV % fut', num: true, get: (m) => val(m, 'ov_fut_pct', a), fmt: (v) => fmtSigned(v, 1, '%') },
    { key: 'loc', label: 'Location', get: (m) => m.d.loc[a], render: (m) => locTiny(m.d.loc[a]) },
  ];
  const acols = [
    rcols[0],
    { key: 'drv', label: 'RVOL change', num: true, title: 'RVOL now minus RVOL at the previous scan', get: (m) => m.d.drvol[a], fmt: (v) => fmtSigned(v, 0) },
    rcols[1],
    { key: 'dp', label: 'Last candle', num: true, get: (m) => m.d.dprice[a], fmt: (v) => (v == null ? '–' : fmtSigned(v, 2)) },
    { key: 'doi', label: 'OI change', num: true, title: 'Net OI % now minus at the previous scan', get: (m) => m.d.doi[a], fmt: (v) => (v == null ? '–' : fmtSigned(v, 2)) },
    rcols[6],
  ];
  el.append(h('div', { class: 'grid halves' },
    h('div', { class: 'card flush' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'Highest RVOL now' }), h('span', { class: 'card-s', text: 'with price, OI and OI-to-volume beside it' })),
      sortableTable('rv-top', rcols, topR, { onRow: (m) => openInspector(m.sym), empty: 'No RVOL values.' })),
    h('div', { class: 'card flush' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'Volume picking up' }), h('span', { class: 'card-s', text: a ? `largest RVOL rise since ${d.scans[a - 1].time}` : 'from the second scan' })),
      sortableTable('rv-acc', acols, acc, { onRow: (m) => openInspector(m.sym), empty: 'Appears from the second scan.' }))));
  later.forEach((f) => f());
}

function participationCard(rows, top) {
  const a = A(), c = cfg();
  const list = [top, ...rows.slice().sort((p, q) => (st(q.g, a).rvol_med ?? -1) - (st(p.g, a).rvol_med ?? -1))];
  const cols = [
    { key: 'name', label: 'Sector', get: (r) => r.label, render: (r) => h('span', { style: { fontWeight: r.pin ? 700 : 600 } }, r.label, h('span', { class: 'muted small', text: `  ${st(r.g, a).n || 0}` })) },
    { key: 'rvol_med', label: 'Median RVOL', num: true, get: (r) => st(r.g, a).rvol_med, render: (r) => rvolBar(st(r.g, a).rvol_med) },
    { key: 'trend', label: 'Through the day', sort: false, get: () => null, render: (r) => sparkline(series(r.g, 'rvol_med'), { w: 90, hgt: 20, ref: 100, color: C.rvol }) },
    { key: 'rvol_k', label: `> ${c.rvol_active}`, num: true, get: (r) => st(r.g, a).rvol_k, render: (r) => kn(st(r.g, a).rvol_k, st(r.g, a).rvol_n) },
    { key: 'rv_up', label: 'RVOL rising', num: true, get: (r) => st(r.g, a).rv_up, render: (r) => kn(st(r.g, a).rv_up, st(r.g, a).rv_in) },
    { key: 'rv_dn', label: 'RVOL falling', num: true, get: (r) => st(r.g, a).rv_dn, render: (r) => kn(st(r.g, a).rv_dn, st(r.g, a).rv_in) },
    { key: 'oi_up', label: 'Net OI up', num: true, get: (r) => st(r.g, a).oi_up, render: (r) => kn(st(r.g, a).oi_up, st(r.g, a).oi_n) },
    { key: 'oi_down', label: 'Net OI down', num: true, get: (r) => st(r.g, a).oi_down, render: (r) => kn(st(r.g, a).oi_down, st(r.g, a).oi_n) },
    { key: 'oi_med', label: 'Median OI %', num: true, get: (r) => st(r.g, a).oi_med, fmt: (v) => fmtSigned(v, 2, '%') },
    { key: 'add_k', label: 'Total OI added', num: true, title: 'Unusual OI addition events today, summed over names (+ new in the latest interval)', get: (r) => st(r.g, a).add_k, render: (r) => h('span', {}, String(st(r.g, a).add_k ?? '–'), st(r.g, a).add_new ? h('span', { class: 'muted', text: ` +${st(r.g, a).add_new}` }) : null) },
    { key: 'red_k', label: 'Total OI reduced', num: true, get: (r) => st(r.g, a).red_k, render: (r) => h('span', {}, String(st(r.g, a).red_k ?? '–'), st(r.g, a).red_new ? h('span', { class: 'muted', text: ` +${st(r.g, a).red_new}` }) : null) },
    { key: 'ovf', label: 'OV % fut', num: true, title: 'Median OI change as a share of futures volume', get: (r) => st(r.g, a).ovf_med, fmt: (v) => fmtSigned(v, 1, '%') },
    { key: 'ovc', label: 'OV % cash', num: true, title: 'Median OI change as a share of cash volume', get: (r) => st(r.g, a).ovc_med, fmt: (v) => fmtSigned(v, 1, '%') },
  ];
  return h('div', { class: 'card flush' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'Sector participation' }),
    h('span', { class: 'card-s', text: `RVOL and OI side by side at ${D().scans[a].time} · sorted by median RVOL` })),
  sortableTable('part', cols, list, { onRow: (r) => (r.level === 'sector' ? goSector(r.key) : null) }));
}

// ------------------------------------------------------------------ DATA
function renderData(el) {
  el.replaceChildren();
  const d = D(), a = A();
  const sc = h('div', { class: 'card flush' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'Scans for this day' }), h('span', { class: 'card-s', text: d ? `${d.dataset} · ${fmtDay(d.date)}` : '' }),
    d && d.T ? h('span', { class: 'right' }, h('a', { class: 'btn sm', href: `/api/export.csv?dataset=${encodeURIComponent(d.dataset)}&date=${encodeURIComponent(d.date)}`, text: 'Export this day as CSV' })) : null));
  if (d && d.T) {
    sc.append(sortableTable('scans', [
      { key: 'time', label: 'Capture (IST)', get: (x) => x.time },
      { key: 'tf', label: 'Timeframe', num: true, get: (x) => x.tf, fmt: (v) => `${v} min` },
      { key: 'candles', label: 'Candles', num: true, get: (x) => x.candles },
      { key: 'span', label: 'Interval', sort: false, get: (x) => x, render: (x) => (x === d.scans[0] ? 'first scan' : !x.comparable ? 'not comparable' : x.span === 1 ? '1 candle' : `${x.span} candles (gap)`) },
      { key: 'rows', label: 'Rows', num: true, get: (x) => x.rows },
      { key: 'source', label: 'Source', get: (x) => x.source },
      { key: 'w', label: 'Warnings', get: (x) => x.warnings.length, render: (x) => (x.warnings.length ? h('details', {}, h('summary', { text: `${x.warnings.length}` }), h('ul', {}, ...x.warnings.map((w) => h('li', { text: w })))) : '0') },
      { key: 'del', label: '', sort: false, get: () => null, render: (x) => h('button', { class: 'btn sm ghost danger', text: 'Delete', onclick: async (ev) => { ev.stopPropagation(); if (!window.confirm(`Delete the ${x.time} scan?`)) return; await api('/api/delete-snapshot', { id: x.id }); refresh(true); } }) },
    ], d.scans, {}));
  } else sc.append(h('div', { class: 'empty-row', text: 'No scans.' }));
  el.append(sc);
  if (d && d.T) {
    const q = d.quality[a];
    const li = (label, items, empty) => h('li', {}, h('b', { text: label + ': ' }), items && items.length ? items.join(', ') : empty || 'none');
    const miss = Object.entries(q.missing).map(([k, v]) => `${k} (${v.length}: ${v.slice(0, 6).join(', ')}${v.length > 6 ? '…' : ''})`);
    el.append(card(`Data quality at ${q.time}`, 'what this scan contains and anything odd in it', h('ul', { class: 'qlist' },
      h('li', {}, h('b', { text: 'Rows: ' }), `${q.rows} (${q.stocks} mapped F&O, ${q.unmapped.length} unmapped, ${q.benchmarks.length} index/futures). ${(cfg().ignore_symbols || []).join(' and ')} are ignored on upload.`),
      h('li', {}, h('b', { text: 'Candles so far: ' }), `${q.candles}${q.early ? ' (early session: OI frequencies are coarse)' : ''}`),
      li('Unmapped stocks (their own row; assign them in reference/instrument_overrides.csv)', q.unmapped),
      li('Index and futures rows (benchmarks, never in breadth)', q.benchmarks),
      li('Blank values among stocks (stored as missing, never zero)', miss),
      li('Impossible PD flag combinations (location left blank)', q.loc_bad),
      li('OI frequencies that do not fit the candle count', q.k_misfit),
      li('OI event counts that fell between scans', q.ev_bad),
      li(`Sectors with fewer than ${cfg().thin_group_n} names`, q.thin),
      a > 0 ? li('New since the previous scan', q.new_symbols) : null,
      a > 0 ? li('Missing since the previous scan', q.dropped_symbols) : null)));
  }
  const ds = [...new Set(state.meta.days.map((x) => x.dataset))];
  const dc = card('Datasets', 'live = your scans; demo = the sample day');
  for (const name of ds) {
    const days = state.meta.days.filter((x) => x.dataset === name);
    dc.append(h('div', { class: 'ds-row' }, h('b', { text: name }), h('span', { class: 'muted', text: `${days.length} day(s), ${days.reduce((p, x) => p + x.scans, 0)} scans` }),
      h('button', { class: 'btn sm ghost danger', text: `Remove ${name}`, onclick: async () => { if (!window.confirm(`Remove every scan in the '${name}' dataset?`)) return; await api('/api/delete-dataset', { dataset: name }); state.follow = true; refresh(true); } })));
  }
  dc.append(h('div', { class: 'ds-row' },
    h('button', { class: 'btn sm', text: 'Reload the demo day', onclick: async () => { await api('/api/load-demo', {}); refresh(true); } }),
    h('button', { class: 'btn sm', text: 'Reload sector map and overrides', onclick: async () => { const r = await api('/api/reload-reference', {}); toast(`Sector map: ${r.stocks} stocks in ${r.sectors} sectors; ${r.overrides} override(s).`); refresh(true); } })));
  el.append(dc);
  const rc = h('div', { class: 'card flush' }, h('div', { class: 'card-h' }, h('span', { class: 'card-t', text: 'Metric registry' }), h('span', { class: 'card-s', text: 'edit reference/metrics.json, then run python app.py reprocess' })));
  rc.append(sortableTable('reg', [
    { key: 'key', label: 'Key', get: (m) => m.key }, { key: 'label', label: 'Column', get: (m) => m.label },
    { key: 'kind', label: 'Kind', get: (m) => m.kind }, { key: 'builtin', label: 'Origin', get: (m) => (m.builtin ? 'registry' : 'auto') },
    { key: 'description', label: 'Meaning', get: (m) => m.description, render: (m) => h('span', { style: { whiteSpace: 'normal', display: 'block', minWidth: '320px' }, text: m.description }) },
  ], state.meta.metrics, {}));
  el.append(rc);
}

// ------------------------------------------------------------------ upload sheet
function sessionTimes(tf) {
  const c = cfg(), open = minutes(c.market_open), close = minutes(c.market_close), step = tf === 5 ? 5 : 15;
  const out = [];
  for (let m = open + step; m <= close; m += step) out.push(m);
  return out;
}
function existingTimes(date, dataset) {
  const day = state.meta.days.find((x) => x.date === date && x.dataset === dataset);
  return new Set((day?.times || []).map((x) => x.split('/')[0]));
}
function suggestTime() {
  const u = state.up, c = cfg(), date = $('upDate').value, dataset = $('upDataset').value.trim() || 'live';
  const open = minutes(c.market_open), close = minutes(c.market_close), tf = u.tf;
  const have = [...existingTimes(date, dataset)].sort();
  const last = have.length ? minutes(have[have.length - 1]) : null;
  let clock = null;
  if (date === state.meta.today_ist) {
    const now = minutes(istNow());
    if (now >= open + tf) clock = Math.min(close, open + Math.floor((now - open) / tf) * tf);
  }
  if (clock != null && (last == null || clock > last)) return [hhmm(clock), 'the latest candle close by the clock'];
  if (last != null && last + tf <= close) return [hhmm(last + tf), `the next candle after your ${hhmm(last)} scan`];
  return ['', ''];
}
function fillTimes(keep) {
  const u = state.up, sel = $('upTime');
  const date = $('upDate').value, dataset = $('upDataset').value.trim() || 'live';
  const have = existingTimes(date, dataset), open = minutes(cfg().market_open);
  let chosen = keep ? sel.value : '';
  if (!keep || !chosen) { const [t, why] = suggestTime(); chosen = t; u.timeSource = why; }
  sel.replaceChildren(h('option', { value: '', text: 'Choose the capture time' }));
  for (const m of sessionTimes(u.tf)) {
    const t = hhmm(m), close = (m - open) % u.tf === 0 || m === minutes(cfg().market_close);
    const o = h('option', { value: t, text: `${t}${have.has(t) ? '  · has a scan' : ''}${close ? '' : '  · mid-candle'}` });
    if (t === chosen) o.selected = true;
    sel.append(o);
  }
  if (chosen && sel.value !== chosen) sel.value = '';
  validateUpload();
}
function renderTfTags() {
  const box = $('upTf');
  box.replaceChildren();
  for (const tf of cfg().timeframes || [5, 15, 30, 75]) {
    box.append(h('button', { type: 'button', class: 'tag' + (state.up.tf === tf ? ' on' : ''), role: 'radio', 'aria-checked': String(state.up.tf === tf),
      onclick: () => { state.up.tf = tf; store.set('tf', tf); renderTfTags(); fillTimes(true); } }, String(tf), h('small', { text: 'min' })));
  }
}
function validateUpload() {
  const u = state.up, errs = [];
  const time = $('upTime').value, date = $('upDate').value;
  if (!u.file) errs.push('Choose the screener CSV.');
  else if (!/\.csv$/i.test(u.file.name)) errs.push('Only CSV files are accepted. Export the Pine Screener table as CSV.');
  else if (u.info && u.info.error) errs.push(u.info.error);
  if (!date) errs.push('Pick the date.');
  if (!u.tf) errs.push('Pick the candle timeframe.');
  if (!time) errs.push('Pick the capture time (IST). It is required.');
  $('upSubmit').disabled = errs.length > 0 || u.busy;
  const box = $('upErrors');
  box.hidden = !(u.touched && errs.length);
  box.replaceChildren(...errs.map((e) => h('div', { text: e })));
  const hint = $('timeHint');
  if (time) {
    const c = cfg(), n = Math.max(0, Math.min(Math.floor((minutes(time) - minutes(c.market_open)) / u.tf), Math.ceil((minutes(c.market_close) - minutes(c.market_open)) / u.tf)));
    const have = existingTimes(date, $('upDataset').value.trim() || 'live').has(time);
    hint.replaceChildren(h('b', { text: `${n} completed ${u.tf}-min candle${n === 1 ? '' : 's'}` }), ` since ${c.market_open}.`,
      u.timeSource && time === suggestTime()[0] ? ` Suggested: ${u.timeSource}.` : '', have ? ' A scan at this time exists and will be replaced.' : '');
  } else hint.textContent = 'Required. Times run to 15:30 IST in steps of ' + (u.tf === 5 ? '5' : '15') + ' minutes.';
  return errs;
}
async function readFileInfo(file) {
  try {
    const text = await file.text();
    const lines = text.replace(/\r/g, '').split('\n').filter((l) => l.trim());
    if (!lines.length) return { error: 'The file is empty.' };
    const head = lines[0].split(lines[0].includes('\t') ? '\t' : ',').map((x) => x.replace(/^"|"$/g, '').trim().toLowerCase());
    if (!head.some((x) => x === 'symbol' || x === 'ticker')) return { rows: lines.length, cols: head.length, warn: 'No Symbol header found: the app will try the standard column order.' };
    return { rows: lines.length - 1, cols: head.length, ov: head.filter((x) => x.startsWith('ov')).length };
  } catch { return { error: 'The file could not be read.' }; }
}
async function setUploadFile(file) {
  const u = state.up;
  u.file = file; u.info = null;
  const fi = $('fileInfo');
  if (!file) { fi.hidden = true; $('drop').classList.remove('has'); validateUpload(); return; }
  u.info = await readFileInfo(file);
  $('drop').classList.add('has');
  fi.hidden = false;
  fi.replaceChildren(h('span', { class: 'fi-ico', text: (file.name.split('.').pop() || 'file').slice(0, 4).toUpperCase() }), h('div', { style: { flex: 1, minWidth: 0 } }, h('div', { class: 'fi-name', text: file.name }),
    h('div', { class: 'fi-meta', text: u.info.error ? u.info.error : `${u.info.rows} rows · ${u.info.cols} columns${u.info.ov ? ' · OV % columns found' : ''}${u.info.warn ? ' · ' + u.info.warn : ''}` })),
  h('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Remove file', onclick: () => { $('upFile').value = ''; setUploadFile(null); } }, (() => { const sv = s('svg', { viewBox: '0 0 16 16' }); s('path', { d: 'M4 4l8 8M12 4l-8 8' }, sv); return sv; })()));
  validateUpload();
}
function openUpload(file) {
  const u = state.up;
  u.touched = false; u.busy = false;
  $('upDate').value = state.meta.today_ist;
  $('upDataset').value = store.get('dataset', 'live');
  $('upResult').replaceChildren();
  renderTfTags();
  fillTimes(false);
  openSheet('upload');
  setUploadFile(file || null);
  if (file) { $('upFile').value = ''; }
}
async function submitUpload(ev) {
  ev.preventDefault();
  const u = state.up;
  u.touched = true;
  if (validateUpload().length) return;
  u.busy = true; $('upSubmit').disabled = true; $('upSubmit').textContent = 'Adding…';
  const out = $('upResult');
  out.replaceChildren();
  try {
    const buf = new Uint8Array(await u.file.arrayBuffer());
    let bin = '';
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    const body = { dataset: $('upDataset').value.trim() || 'live', date: $('upDate').value, time: $('upTime').value, timeframe: u.tf, file_b64: btoa(bin), filename: u.file.name };
    store.set('dataset', body.dataset);
    const r = await api('/api/ingest', body);
    if (!r.ok) throw new Error(r.error);
    const what = `${r.replaced ? 'Replaced' : 'Added'} ${r.time} · ${r.rows} rows · ${r.candles} candles`;
    state.follow = true;
    state.dayKey = `${r.dataset}|${r.date}`;
    await loadMeta();
    await loadDay(state.dayKey);
    setUploadFile(null); $('upFile').value = '';
    if (!r.warnings.length && !r.new_columns.length) { closeSheets(); toast(what + (r.ignored?.length ? ` · ignored ${r.ignored.join(', ')}` : '')); }
    else {
      out.replaceChildren(h('div', { class: 'result ok' }, h('div', { class: 'r-t', text: what }),
        r.ignored?.length ? h('div', { class: 'muted', text: `Ignored: ${r.ignored.join(', ')}` }) : null,
        r.new_columns.length ? h('div', { text: `New columns stored: ${r.new_columns.join(', ')}` }) : null,
        r.warnings.length ? h('ul', {}, ...r.warnings.map((w) => h('li', { text: w }))) : null));
      fillTimes(false);
    }
    render();
  } catch (e) {
    out.replaceChildren(h('div', { class: 'result bad' }, h('div', { class: 'r-t', text: 'Not added' }), h('div', { text: e.message })));
  } finally {
    u.busy = false; $('upSubmit').textContent = 'Add scan'; validateUpload();
  }
}

// ------------------------------------------------------------------ sheets
function openSheet(id) {
  for (const x of ['upload', 'inspector']) { const el = $(x); const on = x === id; el.classList.toggle('open', on); el.setAttribute('aria-hidden', String(!on)); }
  $('scrim').hidden = false;
}
function closeSheets() {
  for (const x of ['upload', 'inspector']) { $(x).classList.remove('open'); $(x).setAttribute('aria-hidden', 'true'); }
  $('scrim').hidden = true;
  if (state.stock) { state.stock = null; if (state.tab === 'stocks') render(); }
}

// ------------------------------------------------------------------ render
function emptyState(el) {
  el.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'No scans yet' }),
    h('p', { text: 'Export the Pine Screener table as CSV, then add it with its capture time and timeframe.' }),
    h('button', { class: 'btn primary', text: 'Add your first scan', onclick: () => openUpload() })));
}
function render() {
  tip.hide();
  if (!state.meta) return;
  palette();
  renderHeader();
  renderNotices();
  for (const t of TABS) $('tab-' + t).hidden = state.tab !== t;
  const d = D(), el = $('tab-' + state.tab);
  const holdY = window.scrollY;
  if (!d || !d.T) {
    if (state.tab === 'data') renderData(el); else emptyState(el);
  } else if (state.tab === 'overview') renderOverview(el);
  else if (state.tab === 'sectors') renderSectors(el);
  else if (state.tab === 'stocks') renderStocks(el);
  else if (state.tab === 'rvol') renderRvol(el);
  else if (state.tab === 'data') renderData(el);
  if ($('inspector').classList.contains('open')) renderInspector();
  window.scrollTo({ top: holdY });
  setStatus(`Updated ${new Date().toLocaleTimeString('en-GB')} · checks for new scans every ${cfg().poll_seconds}s · runs only on this computer`);
}
function setAsof(t, fromUser) {
  const d = D();
  if (!d || !d.T) return;
  const nt = Math.max(0, Math.min(d.T - 1, t));
  if (nt === state.asof && !fromUser) return;
  state.asof = nt;
  if (fromUser) state.follow = state.asof === d.T - 1;
  render();
}
const THEMES = { auto: ['Theme: follows your system', 'M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2Zm0 0v12'], dark: ['Theme: dark', 'M13 9.5A5.5 5.5 0 0 1 6.5 3a5.5 5.5 0 1 0 6.5 6.5Z'], light: ['Theme: light', 'M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.4 1.4M11.6 11.6 13 13M3 13l1.4-1.4M11.6 4.4 13 3'] };
function applyTheme(t) {
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
  const [label, d] = THEMES[t] || THEMES.auto;
  const b = $('themeBtn');
  b.title = label; b.setAttribute('aria-label', label);
  const svg = s('svg', { viewBox: '0 0 16 16' }); s('path', { d }, svg);
  b.replaceChildren(svg);
}

function wire() {
  $('daySel').addEventListener('change', async (ev) => { if (!ev.target.value.includes('|')) return; state.follow = false; state.sector = null; await loadDay(ev.target.value); state.asof = D().T - 1; render(); });
  $('prevScan').addEventListener('click', () => setAsof(A() - 1, true));
  $('nextScan').addEventListener('click', () => setAsof(A() + 1, true));
  $('liveBtn').addEventListener('click', () => { state.follow = !state.follow; if (state.follow) refresh(true); else render(); });
  $('scopeSeg').addEventListener('click', (ev) => { const v = ev.target.closest('button')?.dataset.v; if (v) { state.scope = v; store.set('scope', v); render(); } });
  $('tabs').addEventListener('click', (ev) => { const b = ev.target.closest('button'); if (!b) return; state.tab = b.dataset.tab; store.set('tab', state.tab); render(); window.scrollTo({ top: 0 }); });
  let theme = store.get('theme', 'auto');
  applyTheme(theme);
  $('themeBtn').addEventListener('click', () => { theme = theme === 'auto' ? 'dark' : theme === 'dark' ? 'light' : 'auto'; store.set('theme', theme); applyTheme(theme); render(); });
  $('addBtn').addEventListener('click', () => openUpload());
  $('scrim').addEventListener('click', closeSheets);
  document.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', closeSheets));
  $('upForm').addEventListener('submit', submitUpload);
  $('upFile').addEventListener('change', () => { state.up.touched = true; setUploadFile($('upFile').files[0] || null); });
  $('upTime').addEventListener('change', () => { state.up.touched = true; validateUpload(); });
  $('upDate').addEventListener('change', () => fillTimes(false));
  $('upDataset').addEventListener('change', () => fillTimes(true));
  const drop = $('drop');
  drop.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); $('upFile').click(); } });
  ['dragenter', 'dragover'].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); ev.stopPropagation(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); ev.stopPropagation(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (ev) => { const f = ev.dataTransfer?.files?.[0]; if (f) { state.up.touched = true; setUploadFile(f); } });
  // drop a CSV anywhere on the page
  let dragDepth = 0;
  window.addEventListener('dragenter', (ev) => { if ($('upload').classList.contains('open') || !ev.dataTransfer?.types?.includes('Files')) return; dragDepth++; $('dropCover').hidden = false; });
  window.addEventListener('dragleave', () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $('dropCover').hidden = true; });
  window.addEventListener('dragover', (ev) => { if (ev.dataTransfer?.types?.includes('Files')) ev.preventDefault(); });
  window.addEventListener('drop', (ev) => { if ($('upload').classList.contains('open')) return; ev.preventDefault(); dragDepth = 0; $('dropCover').hidden = true; const f = ev.dataTransfer?.files?.[0]; if (f && state.meta) openUpload(f); });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { closeSheets(); return; }
    if (ev.target.closest('input, textarea, select') || document.querySelector('.sheet.open')) return;
    if (ev.key === 'ArrowLeft') setAsof(A() - 1, true);
    if (ev.key === 'ArrowRight') setAsof(A() + 1, true);
  });
  let rt;
  window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(render, 150); });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', () => render());
}

(async function main() {
  wire();
  try {
    await loadMeta();
    const d = pickDefaultDay();
    if (d) await loadDay(`${d.dataset}|${d.date}`);
    render();
  } catch (e) { setStatus('Cannot load data: ' + e.message, true); console.error(e); }
  setInterval(() => refresh(false), Math.max(2, (state.meta?.config.poll_seconds || 5)) * 1000);
})();
