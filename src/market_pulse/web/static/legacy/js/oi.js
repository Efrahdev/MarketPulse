// OI build-up: where open interest is being added hardest and most consistently.
// Score = weighted mean of three percentiles (OI %, consistency, last-candle change), see core.buildupScores.
import {
  state, store, D, A, cfg, st, val, winKey, mNow, realOf, winPicks, idxs, present, code, capsule, buildupScores, buildType, TYPE_COLOR, signal, eventCells, seismo, evText, evThr, go, goSector, openStock, hooks, hasOV, hasOIK, fmtK, candleLabel,
  section, pageHead, seg, arrow, rvBar,
  h, v, mixc, isNum, fmtSigned, rawSigned, fmtAdapt, fmtPx, fmt, pcs, icon, ICON, clamp, hhmm, tip, hover,
} from './core.js';
import { treemap, candleBars, divergenceChart, sessionPriceChart, sessionPriceSlots } from './charts.js';
import { pdLoc } from './stocks.js';
import { nowCell, oiLegend, deltaWindow } from './sectors.js';
import { tint, downloadCSV, pulseInfo } from './util.js';
import { BUCKET, LABEL, GROUP_STATE, nf } from './rotation.js';

const TY_TINT = { 'Long build-up': 'up', 'Short build-up': 'down', 'Short covering': 'up', 'Long unwinding': 'down' };
/** Today's open to this candle's close, %, when the scans carry the day's open (Screener 2 column 17). */
function openToClose(m, a) {
  const xs = m.m.day_open || []; let op = null;
  for (let t = a; t >= 0 && op == null; t--) if (isNum(xs[t])) op = xs[t];
  const cl = val(m, 'close', a);
  return isNum(op) && isNum(cl) && op > 0 ? 100 * (cl / op - 1) : null;
}
let cache = { key: '', build: null, unwind: null };
function scores(mode) {
  const key = `${state.dayKey}|${winKey()}|${A()}|${state.scope}|${D().scans.length}`;
  if (cache.key !== key) cache = { key, build: null, unwind: null };
  if (!cache[mode]) cache[mode] = buildupScores(A(), mode);
  return cache[mode];
}
const passes = (m, a) => (state.oi.filter === 'bull' ? !!m.d.bull[a] : state.oi.filter === 'bear' ? !!m.d.bear[a] : true);

export function renderOI(el, later) {
  const a = A(), base = present(a);
  const nb = base.filter((m) => m.d.bull[a]).length, ns = base.filter((m) => m.d.bear[a]).length;
  const filt = seg([{ v: 'all', t: 'All stocks' }, { v: 'bull', t: 'Bullish only', n: nb }, { v: 'bear', t: 'Bearish only', n: ns }], state.oi.filter,
    (k) => { state.oi.filter = k; state.oi.showAll = false; hooks.render(); }, 'Universe');
  el.replaceChildren(
    pageHead('OI build-up', null, filt),
    patternCards(later, ['div', 'unw']),
    leadersCard(),
    heatCard(later),
  );
}

// ---------------------------------------------------------------- the four readings: one full-width card each
/** Screener 2's columns read together. Rules live in config.json (oi_patterns) and are computed in
 * analytics.derive_stock: pat_shock, pat_steady, pat_conv, pat_unw. Each pattern is its own full-width card with
 * one row per stock, and a row opens that stock's card. A stock can show more than one pattern, so it can sit in
 * more than one card. Every card folds away, long cards show the first PAT_LIM rows, and every column sorts. */
const PAT_DEF = { shock_min: 200, shock_max_bars: 2, steady_min_bars: 3, steady_min_share: 0.3, window_candles: 4, window_min_bars: 2, div_price_min: 2, div_oi_max: 0.5 };
const PAT_NAME = { shock: 'Big spike', steady: 'Steady build-up', conv: 'Recent build-up', div: 'OI–price divergence', unw: 'Recent reductions' };
const WINDOWED = new Set(['conv', 'unw']);
const PAT_LIM = 8;
/** Columns: header label, width on a wide card, the row's sort value, right-aligned or not. */
const OC_COL = {
  stk: { t: 'Stock', w: 'minmax(240px, 1.5fr)', s: (r) => r.m.sym, alpha: true },
  ch: { t: 'Session', w: 'minmax(130px, 1fr)', s: (r) => r.k },
  mom: { t: 'Momentum', w: '72px', s: r => r.rt?.momentum, r: 1 },
  stage: { t: 'Rotation stage', w: '118px', s: r => rotationStage(r.rt), alpha: true },
  rs5: { t: 'RS5 %', w: '70px', s: r => r.rt?.rs5_pct, r: 1 },
  rs20: { t: 'RS20 %', w: '70px', s: r => r.rt?.rs20_pct, r: 1 },
  dv: { t: 'Price against OI', w: 'minmax(150px, 1.2fr)', s: (r) => r.runN },
  peak: { t: 'Peak', w: '132px', s: (r) => r.ev.peak },
  pkoi: { t: 'Peak ΔOI · avg', w: '120px', s: (r) => r.pkdk, r: 1 },
  last: { t: 'Last 4 candles', w: '164px', s: (r) => r.dd },
  ev: { t: 'Evidence', w: '74px', s: (r) => r.share, r: 1 },
  lat: { t: 'Latest', w: '66px', s: (r) => r.ev.now, r: 1 },
  oc: { t: 'O→C', w: '80px', s: (r) => r.oc, r: 1 },
  loc: { t: 'Location', w: '116px', s: (r) => r.loc },
  net: { t: 'Net OI', w: '74px', s: (r) => r.oi, r: 1 },
  doi: { t: 'ΔOI · avg add', w: '108px', s: (r) => r.dk, r: 1 },
  rvol: { t: 'RVOL', w: '88px', s: (r) => r.rv, r: 1 },
  ov: { t: 'OV vs avg', w: '74px', s: (r) => r.ovr, r: 1 },
};
const OC_LAYOUT = {
  shock: ['stk', 'ch', 'peak', 'pkoi', 'oc', 'loc', 'net', 'rvol', 'ov'],
  steady: ['stk', 'ch', 'peak', 'oc', 'loc', 'net', 'rvol', 'ov'],
  div: ['stk', 'dv', 'oc', 'net', 'loc', 'rvol', 'ov'],
  conv: ['stk', 'ch', 'ev', 'lat', 'oc', 'net', 'doi', 'rvol', 'ov'],
  unw: ['stk', 'ch', 'last', 'ev', 'lat', 'oc', 'net', 'doi', 'rvol', 'ov'],
};

// Only the engine's published classification is authoritative; a missing bucket is
// not a weak stock or a sector-level classification.
function rotationStage(reading) {
  const bucket = reading && Object.hasOwn(BUCKET, reading.bucket) ? BUCKET[reading.bucket] : null;
  if (!bucket) return null;
  return Object.hasOwn(LABEL, reading.label) ? LABEL[reading.label] : bucket.t;
}
// Archival ledger: reference grid with a slightly narrower stock column.
export const PULSE_PATTERN_AREAS = {
  conv:   ['stk','ch','ev','oc','net','mom','stage','rs5','rs20','doi','rvol','chev'],
  steady: ['stk','ch','peak','oc','net','mom','stage','rs5','rs20','loc','rvol','chev'],
  shock:  ['stk','ch','peak','oc','net','mom','stage','rs5','rs20','loc','pkoi','rvol','chev'],
};
export const PULSE_TRACKS = {
  stk:'minmax(165px,1.25fr)', ch:'272px', ev:'minmax(78px,.72fr)', peak:'minmax(78px,.72fr)',
  oc:'minmax(70px,.68fr)', net:'minmax(76px,.72fr)', mom:'minmax(84px,.80fr)',
  stage:'minmax(136px,1.16fr)', rs5:'minmax(74px,.72fr)', rs20:'minmax(78px,.74fr)',
  loc:'minmax(92px,.8fr)', doi:'minmax(102px,.92fr)', pkoi:'minmax(102px,.92fr)',
  rvol:'minmax(90px,.8fr)', chev:'14px',
};
function pulsePatternTracks(id) {
  return PULSE_PATTERN_AREAS[id].map(k=>PULSE_TRACKS[k]).join(' ');
}
function pulsePatternMinWidth(id) {
  return 48 + PULSE_PATTERN_AREAS[id].reduce((n,k)=>n+parseFloat(PULSE_TRACKS[k].replace('minmax(','')),0);
}
export function pulsePatternLayout(id) {
  return PULSE_PATTERN_AREAS[id].filter(k => k !== 'chev');
}
function pulseMatch(r, filter, search = '') {
  const type = buildType(r.oc, r.oi);
  if (filter === 'long' && type !== 'Long build-up') return false;
  if (filter === 'short' && type !== 'Short build-up') return false;
  if (filter === 'high-ev' && !(r.N > 0 && r.k >= 14)) return false;
  if (filter === 'rot' && !['emerging','extended'].includes(r.rt?.bucket)) return false;
  const q = search.trim().toLowerCase();
  return !q || [r.m.sym,r.m.desc,r.m.sector,r.m.industry,code(r.m.sector)].some(x=>String(x??'').toLowerCase().includes(q));
}
export function pulsePatterns(later, rotation) {
  return patternCards(later, ['conv', 'steady', 'shock'], true, rotation);
}

function patternCards(later, order, onPulse = false, rotation = null) {
  const d = D(), a = A(), P = { ...PAT_DEF, ...(cfg().oi_patterns || {}) };
  const names = present(a).filter((m) => onPulse || passes(m, a));
  const tf = d.scans[a].tf, K = d.scans[a].candles, W = P.window_candles, oik = hasOIK(a), ov = hasOV(a);
  const recentW = Math.floor(60 / tf), first = Math.max(0, K - recentW), picked = !!winPicks();
  const recent = new Map();
  if (order.includes('conv')) {
    const windowScans = idxs().filter((t) => d.scans[t].tf === tf && d.scans[t].candles >= first && d.scans[t].candles <= K);
    for (const m of names) {
      const oi = val(m, 'oi_pct', a);
      if (!isNum(oi)) continue;
      const ev = eventCells(m, 'add', a, tf);
      ev.now = ev.cells[K - 1] ?? null;
      if (picked) ev.gaps.fill(null);
      let count = ev.cells.slice(first).filter((x) => x != null && x > ev.thr).length;
      const hasOi = (t) => m.pres[t] && isNum(val(m, 'oi_pct', t));
      const ref = windowScans.findLast((t) => d.scans[t].candles === first && hasOi(t)) ?? windowScans.find(hasOi);
      const fromOpen = first === 0 && (!picked || windowScans.some((t) => d.scans[t].candles === 1));
      const base = fromOpen ? 0 : val(m, 'oi_pct', ref);
      const from = fromOpen ? 0 : d.scans[ref]?.candles;
      // A comparable cumulative count can also cover unread candles between the exact bounds.
      if (!picked && from === first && ev.src && (fromOpen || m.d.ev_src[ref])) {
        const delta = ev.total - (fromOpen ? 0 : m.d.add_k[ref]);
        if (delta >= count && delta <= K - first) count = delta;
      }
      if (isNum(base) && oi > base && count >= P.window_min_bars) {
        recent.set(m, { ev, count, change: oi - base, from });
      }
    }
  }
  const layout = id => onPulse ? pulsePatternLayout(id) : OC_LAYOUT[id];
  const width = (key) => OC_COL[key].w;
  const candles = (id) => id === 'conv' ? recentW : W;
  const hasOpen = d.stocks.some((m) => m.m.day_open && m.m.day_open.some(isNum));
  const since = (c) => isNum(c) ? (c === 0 ? 'the open' : hhmm(d.open + c * tf)) : '–';
  const den = (m) => (m.d.ev_den || m.d.ev_obs)[a] || 0;
  const pick = (key) => names.filter((m) => m.d[key] && m.d[key][a]);
  // today's open: the same in every scan of the day, so the latest one read up to scan t
  const openAt = (m, t) => { const xs = m.m.day_open || []; for (let u = t; u >= 0; u--) if (isNum(xs[u])) return xs[u]; return null; };
  // the price move a divergence is judged on: today's open to the candle's close, or the move on the day when the
  // scans carry no open
  const pxAt = (m, t) => {
    if (!m.pres[t]) return null;
    if (hasOpen) { const op = openAt(m, t), cl = val(m, 'close', t); return isNum(op) && isNum(cl) && op > 0 ? 100 * (cl / op - 1) : null; }
    return val(m, 'price_pct', t);
  };
  // OI–price divergence: price ran at least div_price_min % either way while net OI stayed inside ±div_oi_max %
  const divAt = (m, t) => { const px = pxAt(m, t), oi = val(m, 'oi_pct', t); return isNum(px) && isNum(oi) && Math.abs(px) >= P.div_price_min && Math.abs(oi) < P.div_oi_max; };
  // how long the divergence has held: the first scan of the unbroken run that ends at this scan
  const divFrom = (m) => { let t = a; while (t > 0 && divAt(m, t - 1)) t--; return t; };
  const lists = {
    shock: pick('pat_shock').sort((p, q) => (q.d.add_pk[a] ?? 0) - (p.d.add_pk[a] ?? 0) || p.sym.localeCompare(q.sym)),
    steady: pick('pat_steady').sort((p, q) => q.d.add_k[a] / (den(q) || 1) - p.d.add_k[a] / (den(p) || 1) || q.d.add_k[a] - p.d.add_k[a] || p.sym.localeCompare(q.sym)),
    conv: [...recent.keys()].sort((p, q) => recent.get(q).count - recent.get(p).count || recent.get(q).change - recent.get(p).change),
    unw: pick('pat_unw').sort((p, q) => q.d.win_dred[a] - p.d.win_dred[a] || p.d.win_doi[a] - q.d.win_doi[a]),
    div: names.filter((m) => divAt(m, a)).sort((p, q) => Math.abs(pxAt(q, a)) - Math.abs(pxAt(p, a)) || p.sym.localeCompare(q.sym)),
  };
  const winLabel = (n) => K >= 1 ? `${hhmm(d.open + Math.max(0, K - n) * tf)}–${hhmm(Math.min(d.close, d.open + K * tf))}` : '–';
  const META = {
    shock: { kind: 'add', lede: 'Magnitude stands out.', rule: `Peak ≥${P.shock_min}% of average · ≤${P.shock_max_bars} qualifying bars` },
    steady: { kind: 'add', lede: 'Repetition stands out.', rule: `≥${Math.round(P.steady_min_share * 100)}% of candles read · ≥${P.steady_min_bars} qualifying bars` },
    conv: { kind: 'add', lede: `Last ${recentW} candles · ${winLabel(recentW)}${picked ? ' · picked candles only' : ''}`, rule: `OI rising · ≥${P.window_min_bars} qualifying bars in the last ${recentW}` },
    unw: { kind: 'red', lede: `Last ${W} candles · ${winLabel(W)}${picked ? ' · picked candles only' : ''}`, rule: `OI falling · ≥${P.window_min_bars} qualifying bars in the last ${W}` },
    div: { kind: 'add', lede: 'Price runs, OI stands still.', rule: `Price ≥${P.div_price_min}% ${hasOpen ? 'from the open' : 'on the day'}, either way · net OI within ±${P.div_oi_max}% · tracked scan by scan` },
  };
  // one record per stock and card: every number a cell shows, and every value a column sorts by
  const rec = (m, id) => {
    const recentRow = recent.get(m);
    const kind = META[id].kind, ev = id === 'conv' ? recentRow.ev : eventCells(m, kind, a, onPulse ? tf : null), k = m.d[kind + '_k'][a] ?? 0, N = ev.den || 0;
    const op = openAt(m, a), cl = val(m, 'close', a);
    // the peak candle's own ΔOI and the average it was measured against, from the scan that read that candle
    const tp = ev.peakAt >= 0 ? d.scans.findIndex((x, t) => t <= a && m.pres[t] && (!onPulse || x.tf === tf) && x.candles === ev.peakAt + 1) : -1;
    const from = id === 'div' ? divFrom(m) : null;
    return { m, id, kind, ev, k, N, rt: rotation?.stock(m.sym) ?? null, sectorRt: rotation?.sector(m.sector) ?? null, loc: m.d.loc[a], pkdk: tp >= 0 ? val(m, 'doi_k', tp) : null, pkavk: tp >= 0 ? val(m, 'avg_oi_added_k', tp) : null,
      from, runN: from == null ? null : a - from + 1, share: N ? k / N : null, dd: id === 'conv' ? recentRow.count : id === 'unw' ? m.d.win_dred[a] : null,
      winFrom: id === 'conv' ? recentRow.from : m.d.win_from[a], winOi: id === 'conv' ? recentRow.change : m.d.win_doi[a],
      op, cl, oc: isNum(op) && isNum(cl) && op > 0 ? 100 * (cl / op - 1) : null, oi: val(m, 'oi_pct', a), dk: val(m, 'doi_k', a), avk: val(m, 'avg_oi_added_k', a),
      rv: val(m, 'rvol_pct', a), ovr: oik ? val(m, 'ov_pct_avg', a) : (ov ? val(m, 'ov_fut_pct', a) : null) };
  };
  // the last-N-candles squares of the two Recent cards
  const lastN = (r) => {
    const ev = r.ev, cells = [];
    for (let c = Math.max(0, ev.K - candles(r.id)); c < ev.K; c++) {
      const x = ev.cells[c];
      cells.push(h('i', { class: x == null ? 'miss' : x > ev.thr ? 'on' : 'off', title: `${candleLabel(c + 1, tf)}: ${x == null ? 'not uploaded' : `${r.kind === 'add' ? 'OI added' : 'OI reduced'} ${Math.round(x)}% of average`}` }));
    }
    return h('span', { class: `bp-last ${r.kind}` }, ...cells);
  };
  const pc = (x) => (isNum(x) ? `${Math.round(x) < 0 ? '−' : ''}${Math.abs(Math.round(x))}%` : '–');
  const word = (r) => (r.kind === 'add' ? 'addition' : 'reduction');
  const relativeCell = (r, field, sessions) => {
    const value = r.rt?.[field + '_pct'];
    return h('span', { class: 'oc-' + field + ' r oc-rot', 'data-l': 'RS' + sessions + ' %',
      title: sessions + '-session return relative to the tracked-universe equal-weight index · ' + (rotation?.label || 'Rotation unavailable') },
      h('b', { class: 'oc-v ' + (!isNum(value) || value === 0 ? 'muted' : value > 0 ? 'up' : 'down'), text: isNum(value) ? rawSigned(value, 2, '%') : '–' }));
  };
  const CELL = {
    stk: (r) => {
      const symbol = h('b', { class: 'oc-sym', text: r.m.sym });
      const description = h('span', { class: 'oc-nm', title: r.m.desc || r.m.industry || '', text: r.m.desc || r.m.industry || '' });
      const sector = capsule(r.m, 'sector', a), industry = capsule(r.m, 'industry', a);
      return onPulse
        ? h('div', { class: 'oc-stk' },
          h('div', { class: 'oc-l1 oc-identity' }, symbol,
            ['Long build-up','Short build-up'].includes(buildType(r.oc,r.oi)) ? h('span',{class:'oc-build-glyph '+(r.oc>0?'up':'down'),title:buildType(r.oc,r.oi),text:r.oc>0?'↗':'↘'}) : null, description),
          h('div', { class: 'oc-caps' }, sector, industry))
        : h('div', { class: 'oc-stk' }, h('div', { class: 'oc-l1' }, symbol, sector, industry), description);
    },
    ch: (r) => {
      const el = h('div', { class: 'oc-ch', 'data-l': onPulse ? 'Session OI / cash price' : null });
      const bars = onPulse ? h('div', { class: 'oc-oi-track' }) : el;
      const price = onPulse ? h('div', { class: 'oc-price-track' }) : null;
      if (onPulse) {
        const pair = h('div', { class: 'oc-session-pair' }, bars, price);
        el.append(pair);
        // Both SVGs use exactly the same number of slots and width. The shared
        // cursor follows the active candle on either chart, without another query.
        pair.addEventListener('pointermove', e => {
          const rect = pair.getBoundingClientRect(), count = Math.max(1, r.ev.K);
          if (!rect.width) return;
          const i = clamp(Math.floor((e.clientX - rect.left) / rect.width * count), 0, count - 1);
          pair.style.setProperty('--candle-x', (100 * (i + .5) / count) + '%');
          pair.classList.add('tracking');
        });
        pair.addEventListener('pointerleave', () => pair.classList.remove('tracking'));
      }
      const prices = price ? sessionPriceSlots(d.scans, r.m.m.close, r.m.pres, a, tf, r.ev.K) : null;
      later.push(() => {
        candleBars(bars, { ev: r.ev, kind: r.kind, open: d.open, close: d.close, tf, win: r.dd != null ? candles(r.id) : 0, height: onPulse ? 30 : 32, minWidth: onPulse ? 1 : 120, archival: onPulse, big: P.shock_min });
        if (price) sessionPriceChart(price, { prices, openPrice: r.op, open: d.open, close: d.close, tf, height: 24 });
      });
      return el;
    },
    mom: (r) => {
      const value = r.rt?.momentum;
      return h('span', { class: 'oc-mom r oc-rot', 'data-l': 'Momentum', title: 'Published stock momentum (0–100) · ' + (rotation?.label || 'Rotation unavailable') },
        h('b', { class: 'oc-v ' + (!isNum(value) ? 'muted' : value >= 60 ? 'up' : value < 40 ? 'down' : ''), text: nf(value, 1) }),
        isNum(value) ? h('span', { class: 'oc-mom-meter', 'aria-hidden': 'true' }, h('i', { style: { width: clamp(value, 0, 100) + '%', background: v(value >= 60 ? 'up' : value < 40 ? 'down' : 'ink3') } })) : null);
    },
    stage: (r) => {
      const stage = rotationStage(r.rt), group = Object.hasOwn(GROUP_STATE, r.sectorRt?.state) ? GROUP_STATE[r.sectorRt.state] : null;
      const bucket = stage ? BUCKET[r.rt.bucket] : null;
      return h('span', { class: 'oc-stage oc-rot', 'data-l': 'Rotation stage', title: (stage || 'Not classified') + (bucket ? ' · ' + bucket.d : '') + (group ? ' · Sector: ' + group.t : '') + ' · ' + (rotation?.label || 'Rotation unavailable') },
        h('b', { style: { color: v(bucket?.c || 'ink3') }, text: stage || (r.rt ? 'Not classified' : '–') }),
        group ? h('small', { text: 'Sector: ' + group.t }) : null);
    },
    rs5: (r) => relativeCell(r, 'rs5', 5),
    rs20: (r) => relativeCell(r, 'rs20', 20),
    dv: (r) => {
      const el = h('div', { class: 'oc-dvc' }), xs = idxs();
      later.push(() => divergenceChart(el, { px: xs.map((t) => pxAt(r.m, t)), oi: xs.map((t) => (r.m.pres[t] ? val(r.m, 'oi_pct', t) : null)), labels: xs.map((t) => d.scans[t].label),
        band: P.div_oi_max, pmin: P.div_price_min, from: r.from, height: 32, pxName: hasOpen ? 'Open → close' : 'Price on the day' }));
      const at = d.scans[r.from].label;
      return h('div', { class: 'oc-dv' }, el, h('span', { class: 'oc-sub', text: r.from === a ? 'New at this scan' : `Holding since ${at} · ${r.runN} scans` }));
    },
    pkoi: (r) => h('span', { class: 'oc-pkoi r', 'data-l': 'Peak ΔOI · avg', title: isNum(r.pkdk) ? `The peak candle added ${fmtK(r.pkdk)} contracts against an average addition of ${fmtK(r.pkavk)} (thousands)` : 'The peak candle\'s ΔOI is not in the scans' },
      h('span', { class: 'oc-v' }, isNum(r.pkdk) ? fmtK(r.pkdk, true) : '–', isNum(r.pkdk) ? h('small', { text: `/ ${isNum(r.pkavk) ? fmtK(r.pkavk) : 'n/a'}` }) : null)),
    loc: (r) => h('span', { class: 'oc-loc', 'data-l': 'Location' }, pdLoc(r.m, a)),
    peak: (r) => {
      const at = r.ev.peakAt >= 0 ? hhmm(d.open + r.ev.peakAt * tf) : '–';
      return h('span', { class: 'oc-peak', 'data-l': 'Peak', title: isNum(r.ev.peak) ? `Largest candle today: its OI ${word(r)} was ${Math.round(r.ev.peak)}% of its own average, at ${at}` : 'No candle read yet' },
        h('span', { class: 'oc-v' + (r.id === 'shock' ? ' hue' : '') }, pc(r.ev.peak), isNum(r.ev.peak) ? h('small', { text: `at ${at}` }) : null));
    },
    last: (r) => h('span', { class: 'oc-last', 'data-l': `Last ${candles(r.id)}` },
      h('span', { class: 'oc-l4' }, lastN(r), h('b', { class: 'oc-v hue', text: `+${r.dd} qualifying` })),
      h('span', { class: 'oc-sub', text: `Net OI ${fmtAdapt(r.winOi)} pts since ${since(r.winFrom)}` })),
    ev: (r) => h('span', { class: 'oc-ev r', 'data-l': 'Evidence', title: `${r.k} of ${r.N} candles had an OI ${word(r)} above its own average (${Math.round(100 * (r.share || 0))}% consistency)` },
      h('span', { class: 'oc-v' }, onPulse ? [String(r.k),h('small',{text:'/'+r.N})] : `${r.k}/${r.N}`),
      onPulse && r.N>0 ? h('span',{class:'oc-evidence-meter','aria-hidden':'true'},h('i',{style:{width:clamp(100*r.k/r.N,0,100)+'%'}})) : null),
    lat: (r) => {
      const x = r.ev.now;
      return h('span', { class: 'oc-lat r', 'data-l': 'Latest', title: x == null ? 'This candle was not read' : x === 0 ? `This candle did not ${r.kind === 'add' ? 'add' : 'cut'} OI` : `This candle's OI ${word(r)}: ${Math.round(x)}% of its own average` },
        h('span', { class: 'oc-v' + (isNum(x) && x > r.ev.thr ? ' hue' : x ? '' : ' muted'), text: pc(x) }));
    },
    oc: (r) => h('span', { class: 'oc-oc r', 'data-l': 'O→C', title: isNum(r.oc) ? `Today's open ${fmt(r.op, 2)} → this candle's close ${fmt(r.cl, 1)}` : hasOpen ? 'Open or close missing for this stock' : "Needs today's open: Screener 2 column 17 (Day open)" },
      h('span', { class: 'oc-v ' + (!isNum(r.oc) ? 'muted' : r.oc > 0 ? 'up' : r.oc < 0 ? 'down' : ''), text: isNum(r.oc) ? fmtPx(r.oc) : '–' })),
    net: (r) => h('span', { class: 'oc-net r', 'data-l': 'Net OI', title: 'Net OI against the previous session' }, h('span', { class: 'oc-v' + (onPulse && isNum(r.oi) && r.oi>=18 ? ' oc-net-surge' : ''), text: fmtSigned(r.oi, 1, '%') })),
    doi: (r) => h('span', { class: 'oc-doi r', 'data-l': 'ΔOI · avg add', title: oik ? 'ΔOI this candle · the average addition, in thousands of contracts' : 'Needs Screener 2 version 2.07 or later' },
      oik ? h('span', { class: 'oc-v' }, isNum(r.dk) ? fmtK(r.dk, true) : 'n/a', h('small', { text: `/ ${isNum(r.avk) ? fmtK(r.avk) : 'n/a'}` })) : h('span', { class: 'oc-v muted', text: '–' })),
    rvol: (r) => h('span', { class: 'oc-rvol r', 'data-l': 'RVOL', title: 'Cumulative volume since 09:15 against the 20-day average to the same time (100 = usual)' }, rvBar(r.rv, 30)),
    ov: (r) => h('span', { class: 'oc-ov r', 'data-l': oik ? 'OV vs avg' : 'OV futures', title: oik ? (isNum(r.ovr) ? `This candle's OV is ${Math.round(r.ovr)}% of its usual level (100% = usual)` : 'OV not supplied for this candle') : 'Futures OV at this scan' },
      h('span', { class: 'oc-v' + (isNum(r.ovr) ? '' : ' muted'), text: !isNum(r.ovr) ? 'n/a' : oik ? pc(r.ovr) : fmtSigned(r.ovr, 1, '%') })),
  };
  const row = (r, maxRV = 0) => {
    const go1 = () => { tip.hide(); openStock(r.m.sym); };
    return h('div', { class: 'oc-row', role: 'link', tabindex: '0', 'aria-label': `${r.m.sym}, ${PAT_NAME[r.id]}. Open the stock card.`,
      onclick: go1, onkeydown: (e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); go1(); } } },
      ...layout(r.id).map((k) => k === 'rvol' && onPulse ? h('span',{class:'oc-rvol r','data-l':'RVOL',title:'Cumulative volume relative to its 20-session same-time average'},h('b',{class:'oc-v',text:isNum(r.rv)?r.rv.toFixed(0):'–'}),isNum(r.rv)&&r.rv>=0&&maxRV>0?h('span',{class:'oc-rvol-meter','aria-hidden':'true'},h('i',{style:{width:(100*Math.log1p(r.rv)/Math.log1p(maxRV))+'%'}})):null) : CELL[k](r)), h('span', { class: 'oc-chev', 'aria-hidden': 'true' }, icon(ICON.arrowR, 15)));
  };
  // sorting: click a header once for the strongest first, again for the reverse, a third time for the card's own order
  const sorts = state.oi.sort || (state.oi.sort = {});
  const sortRows = (rows, id) => {
    const s = sorts[id];
    if (!s || !layout(id).includes(s.k)) return rows;
    const c = OC_COL[s.k], bad = (x) => x == null || (typeof x === 'number' && !Number.isFinite(x));
    return [...rows].sort((p, q) => {
      const x = c.s(p), y = c.s(q);
      if (bad(x) || bad(y)) return bad(x) - bad(y) || p.m.sym.localeCompare(q.m.sym);
      return (c.alpha ? String(x).localeCompare(String(y)) : x - y) * s.dir || p.m.sym.localeCompare(q.m.sym);
    });
  };
  const head = (id) => layout(id).map((k) => {
    const c = OC_COL[k], s = sorts[id], on = s && s.k === k, first = c.alpha ? 1 : -1;
    const t = k === 'ch' ? ((picked ? `Picked · ${d.T} candle${d.T === 1 ? '' : 's'}` : `Session · ${K} candle${K === 1 ? '' : 's'}`) + (onPulse ? ' · OI / Price' : '')) : k === 'dv' ? 'Price against OI, through the day' : k === 'last' ? `Last ${candles(id)} candles` : k === 'ov' && !oik ? 'OV futures' : c.t;
    return h('button', { type: 'button', class: `oc-sh oc-${k}${c.r ? ' r' : ''}${on ? ' on' : ''}`, 'aria-sort': on ? (s.dir > 0 ? 'ascending' : 'descending') : 'none',
      title: `Sort by ${t}`, onclick: () => {
        sorts[id] = !on ? { k, dir: first } : s.dir === first ? { k, dir: -first } : null;
        hooks.render();
      } }, h('span', { text: onPulse && (k === 'doi' || k === 'pkoi') ? (k === 'pkoi' ? 'Peak ΔOI / Avg' : 'ΔOI / Avg add') : t }), h('i', { class: 'oc-ar', 'aria-hidden': 'true', text: on ? (s.dir > 0 ? '▲' : '▼') : '▾' }));
  });
  const open = state.oi.patAll || (state.oi.patAll = {});
  const ledgerPrefs = state.oi.pulseLedger || (state.oi.pulseLedger = {});
  const shut = state.oi.closed || (state.oi.closed = store.get('oiClosed', {}));
  const card = (id) => {
    const L = lists[id], M = META[id], all = !!open[id], closed = !!shut[id], lay = layout(id);
    const rows = sortRows(L.filter(m=>!onPulse||!state.oi.pulseSector||m.sector===state.oi.pulseSector).map((m) => rec(m, id)), id), shown = all ? rows : rows.slice(0, PAT_LIM);
    const pref = ledgerPrefs[id] || (ledgerPrefs[id] = {filter:'all',search:'',limit:all?Infinity:PAT_LIM});
    const chk = lay.includes('dv') ? 'dv' : 'ch', met = lay.filter((k) => k !== 'stk' && k !== chk);
    // grid: wide = one line; mid = the stock block spans two lines and the chart sits under the figures;
    // narrow = stacked. The card switches by its own width, at the breakpoints its columns need (40 px steps).
    const vars = {
      '--occ': onPulse ? pulsePatternTracks(id) : [...lay.map((k) => width(k, id)), '14px'].join(' '),
      '--oc-ledger-min': onPulse ? pulsePatternMinWidth(id)+'px' : null,
      '--oca': `"${(onPulse ? PULSE_PATTERN_AREAS[id] : [...lay, 'chev']).join(' ')}"`,
      '--occm': ['minmax(190px, 1fr)', ...met.map((k) => width(k, id)), '14px'].join(' '),
      '--ocam': `"stk ${met.join(' ')} chev" "stk ${met.map(() => chk).join(' ')} chev"`,
      '--ocahm': `"stk ${met.join(' ')} chev"`,
    };
    const minW = (k) => parseFloat(width(k, id).replace(/^(minmax|clamp)\(/, ''));
    const sum = (ks) => ks.reduce((p, k) => p + minW(k), 0);
    const wb = Math.ceil((32 + sum(lay) + 14 + lay.length * 16) / 40) * 40, mb = Math.ceil((32 + 190 + sum(met) + 14 + (met.length + 1) * 12) / 40) * 40;
    const toggle = () => { shut[id] = !closed; store.set('oiClosed', shut); hooks.render(); };
    const more = !closed && L.length > PAT_LIM ? h('button', { type: 'button', class: 'oc-more', 'aria-expanded': all ? 'true' : 'false',
      onclick: () => {
        open[id] = !all; hooks.render();
        if (all) requestAnimationFrame(() => document.getElementById('oc-' + id)?.scrollIntoView({ block: 'nearest' }));
      } }, all ? 'Show fewer' : `Show all ${L.length}`, h('span', { class: 'oc-mi' + (all ? ' up' : '') }, icon(ICON.chevD, 13))) : null;
    const countBadge = h('span', { class:'oc-n', title:`${L.length} qualifying stocks at this scan`, text:String(L.length) });
    const section = h('section', { class: `oc${onPulse ? ' oc-pulse' : ` w${wb} m${mb}`}${M.kind === 'red' ? ' red' : ''}${id === 'div' ? ' dvg' : ''}${closed ? ' shut' : ''}`, id: 'oc-' + id, 'aria-label': PAT_NAME[id], style: vars },
      h('header', { class: 'oc-h', onclick: (e) => { if (!e.target.closest('.oc-sh, .pulse-info')) toggle(); } },
        h('div', { class: 'oc-t' }, h('h2', { text: PAT_NAME[id] }),
          countBadge,
          // On Pulse the card face keeps only status (the candle window); the reading and the rule sit in the (i) note.
          !onPulse || WINDOWED.has(id) ? h('p', { class: 'oc-lede', text: M.lede }) : null),
        h('div', { class: 'oc-hr' }, onPulse ? null : h('p', { class: 'oc-rule', text: M.rule }),
          onPulse ? pulseInfo(id === order[0] ? 'pulse-buildup-info' : 'pulse-buildup-info-'+id, 'Telemetry specification',
            ...(WINDOWED.has(id) ? [] : [{ p: [{ b: M.lede }] }]),
            { h: 'Rule' }, M.rule,
            { h: 'Columns' },
            { p: [{ b: 'Evidence' }, ' counts qualifying candles out of candles assessed.'] },
            { p: [{ b: 'RS5 / RS20' }, ': relative to the tracked-universe equal-weight index.'] },
            { p: [{ b: 'RVOL' }, ': cumulative volume relative to its 20-session same-time average; the bar uses a ', { u: 'logarithmic scale' }, ', not a percentile.'] },
            { h: 'Rotation' }, rotation?.label || 'Rotation unavailable') : null,
          h('button', { type: 'button', class: 'oc-x' + (closed ? '' : ' open'), 'aria-expanded': closed ? 'false' : 'true', 'aria-controls': `oc-b-${id}`,
            title: closed ? `Show ${PAT_NAME[id]}` : `Fold ${PAT_NAME[id]} away`, onclick: (e) => { e.stopPropagation(); toggle(); } }, icon(ICON.chevD, 15)))),
      closed ? null : onPulse ? pulseLedger() : h('div', { class: 'oc-b', id: `oc-b-${id}` },
        L.length ? h('div', { class: 'oc-cols', role: 'toolbar', 'aria-label': `Sort ${PAT_NAME[id]}` }, ...head(id)) : null,
        L.length ? h('div', { class: 'oc-list' }, ...shown.map(row)) : h('p', { class: 'oc-empty', text: 'None at this scan.' }),
        more));
    return section;
    function pulseLedger() {
      const oldSearch = document.activeElement?.id === 'oc-search-'+id ? document.activeElement : null;
      const selection = oldSearch ? [oldSearch.selectionStart,oldSearch.selectionEnd] : null;
      const maxRV = rows.reduce((max,r)=>isNum(r.rv)&&r.rv>max?r.rv:max,0);
      const filters = [['all','All'],['long','Long Build-up'],['short','Short Build-up'],['high-ev','High Evidence ≥14'],['rot','Emerging / Extended']];
      const summary=h('div',{class:'oc-summary','aria-live':'polite'});
      const group=h('div',{class:'oc-filter-group','aria-label':'Filter buildup'});
      const search=h('input',{id:'oc-search-'+id,type:'search',class:'oc-search',value:pref.search,placeholder:'Filter ticker or sector…','aria-label':'Filter ticker or sector',autocomplete:'off'});
      const searchWrap=h('label',{class:'oc-search-wrap'},h('span',{'aria-hidden':'true',text:'⌕'}),search);
      const body=h('div',{class:'oc-ledger-scroll'}), foot=h('footer',{class:'oc-ledger-foot'});
      const command=h('div',{class:'oc-command'},group,state.oi.pulseSector?h('button',{type:'button',class:'oc-filter active',onclick:()=>{state.oi.pulseSector=null;hooks.render();}},'Sector: '+code(state.oi.pulseSector)+' ×'):null,h('div',{class:'oc-command-right'},searchWrap,summary));
      const paint = (initial=false) => {
        const start=later.length, filtered=rows.filter(r=>pulseMatch(r,pref.filter,pref.search)), visible=filtered.slice(0,pref.limit);
        countBadge.textContent=String(filtered.length);
        for (const btn of group.children) { const active=btn.dataset.filter===pref.filter; btn.classList.toggle('active',active);btn.setAttribute('aria-pressed',String(active)); }
        const longs=filtered.filter(r=>pulseMatch(r,'long')).length, shorts=filtered.filter(r=>pulseMatch(r,'short')).length;
        const values=filtered.map(r=>r.oi).filter(isNum);
        summary.replaceChildren(h('span',{},'LONG: ',h('b',{class:'up',text:String(longs)})),' · ',h('span',{},'SHORT: ',h('b',{class:'down',text:String(shorts)})),' · ',h('span',{},'AVG NET OI: ',h('b',{text:values.length?fmtSigned(values.reduce((x,y)=>x+y,0)/values.length,1,'%'):'–'})));
        body.replaceChildren(filtered.length ? h('div',{class:'oc-cols',role:'toolbar','aria-label':`Sort ${PAT_NAME[id]}`},...head(id)) : null,
          filtered.length ? h('div',{class:'oc-list'},...visible.map(r=>row(r,maxRV))) : h('div',{class:'oc-empty-state'},h('strong',{text:'No matching contracts'}),h('p',{text:'Adjust the active filter or clear the search.'}),h('button',{type:'button',class:'oc-expand primary',onclick:()=>{pref.filter='all';pref.search='';search.value='';pref.limit=PAT_LIM;paint();}},'Reset filters')));
        foot.replaceChildren(h('span',{class:'oc-foot-meta',text:`Showing ${visible.length} of ${filtered.length} qualifying F&O contracts`}),h('div',{class:'oc-foot-actions'},visible.length<filtered.length?h('button',{type:'button',class:'oc-expand',onclick:()=>{pref.limit=visible.length+16;paint();}},`Show +${Math.min(16,filtered.length-visible.length)} more`):null,filtered.length>PAT_LIM?h('button',{type:'button',class:'oc-expand primary',onclick:()=>{pref.limit=visible.length<filtered.length?Infinity:PAT_LIM;paint();}},visible.length<filtered.length?`Show all ${filtered.length}`:'Collapse to top 8'):null));
        if(!initial) for(const draw of later.splice(start)) { try { draw(); } catch(e) { console.error(e); } }
      };
      for(const [key,label] of filters) group.append(h('button',{type:'button',class:'oc-filter',dataset:{filter:key},onclick:()=>{pref.filter=key;pref.limit=PAT_LIM;paint();}},label,' ',h('span',{class:'oc-filter-count',text:String(rows.filter(r=>pulseMatch(r,key)).length)})));
      search.addEventListener('input',()=>{pref.search=search.value;pref.limit=PAT_LIM;paint();});
      paint(true);
      if(selection) later.push(()=>{search.focus({preventScroll:true});try{search.setSelectionRange(...selection);}catch{}});
      return h('div',{class:'oc-b',id:`oc-b-${id}`},command,body,foot);
    }
  };
  const legend = !onPulse && h('div', { class: 'oc-legend' },
    h('span', {}, h('i', { class: 'sq add' }), 'Above addition average'), h('span', {}, h('i', { class: 'sq red' }), 'Above reduction average'),
    h('span', {}, h('i', { class: 'sq off' }), 'Read, not qualifying'), h('span', {}, h('i', { class: 'sq miss' }), 'Not uploaded'),
    h('span', {}, h('i', { class: 'ln' }), '100% = its own average'),
    h('span', { class: 'oc-dvk' }, h('i', { class: 'pl' }), 'Divergence: price', h('i', { class: 'ol' }), 'net OI', h('i', { class: 'bd' }), `OI within ±${PAT_DEF.div_oi_max}%`),
    pulseInfo('oi-legend-info', 'Reading these cards',
      { ul: [[{ b: 'Peak, Latest and OV' }, ' are % of their own average.'], [{ b: 'Open → close' }, ' is today\'s open to this candle\'s close.'],
        ['Patterns may overlap, so the counts do not add up.']] },
      { h: 'Using them' }, { ul: [['Click a column to sort.'], ['Click a title to fold the card.'], ['Click a row to open the stock card.']] }));
  return h('div', { class: 'oc-stack' }, ...order.map(card), legend || null);
}

// ---------------------------------------------------------------- OI heat map (treemap)
const MEASURES = [{ v: 'score', t: 'Build-up score' }, { v: 'oi', t: 'OI %' }, { v: 'cons', t: 'Consistency' }, { v: 'last', t: 'Last candle' }];
function heatCard(later) {
  const a = A(), mode = state.oi.mode, sc = scores(mode), hue = mode === 'build' ? 'oiadd' : 'oired';
  const measure = state.oi.measure, kind = mode === 'build' ? 'add' : 'red';
  const tval = (q) => {
    if (!q) return null;
    const p = measure === 'score' ? q.score : measure === 'oi' ? q.pOi : measure === 'cons' ? q.pCons : q.pLast;
    return isNum(p) ? p / 100 : null;
  };
  const kKey = mode === 'build' ? 'add_k' : 'red_k';
  const bySec = new Map();
  for (const m of present(a)) {
    if (!passes(m, a)) continue;
    const q = sc.get(m.sym), raw = tval(q), t = isNum(raw) ? Math.pow(clamp((raw - 0.35) / 0.6, 0, 1), 1.2) : null;
    const oi = val(m, 'oi_pct', a), k = m.d[kKey][a], ev = eventCells(m, kind, a), N = ev.den;
    const item = {
      sym: m.sym, m, t: t ?? 0, sortKey: raw ?? -1,
      bg: isNum(t) ? mixc(hue, 4 + 80 * t, v('mid')) : v('raised'),
      line1: isNum(oi) ? `OI ${fmtSigned(oi, 1, '%')}` : '', line2: isNum(k) && N ? ` · ${k}/${N}` : '',
      rank: q && q.rank && q.rank <= 10 ? q.rank : null, bar: isNum(k) && N ? clamp(k / N, 0, 1) : 0,
      title: `${m.sym} · ${m.sector}${q && isNum(q.score) ? ` · ${mode === 'build' ? 'build-up' : 'unwinding'} score ${q.score} (rank ${q.rank} of ${sc.total})` : ' · no OI in this scan'}\n`
        + (isNum(oi) ? `OI ${fmtSigned(oi, 2, '%')} · ${evText(ev)} · this candle ${isNum(ev.now) ? Math.round(ev.now) : 'n/a'} · Δ OI % ${fmtAdapt(mNow(m, 'doi', a))}` : 'Not in F&O, or OI missing'),
    };
    if (!bySec.has(m.sector)) bySec.set(m.sector, []);
    bySec.get(m.sector).push(item);
  }
  const groups = [...bySec.entries()].map(([sector, items]) => {
    items.sort((p, q) => q.sortKey - p.sortKey || p.sym.localeCompare(q.sym));
    const scored = items.map((it) => sc.get(it.sym)?.score).filter(isNum);
    const avg = scored.length ? Math.round(scored.reduce((p, q) => p + q, 0) / scored.length) : null;
    return { code: code(sector), label: sector, title: `${sector}${avg != null ? ` · average ${mode === 'build' ? 'build-up' : 'unwinding'} score ${avg}` : ''}`, thin: items.length < cfg().thin_group_n, items };
  }).sort((p, q) => q.items.length - p.items.length || p.label.localeCompare(q.label));
  const box = h('div', { class: 'tm-scroll' });
  const count = groups.reduce((p, g) => p + g.items.length, 0);
  later.push(() => treemap(box, { groups, height: 660, label: `OI heat map of ${count} stocks grouped by sector; brighter tiles have stronger, steadier ${mode === 'build' ? 'build-up' : 'unwinding'}`,
    onPick: (it) => openStock(it.m.sym), onSector: (sec) => goSector(sec) }));
  const right = h('div', { class: 'ctrls' },
    seg(MEASURES, measure, (k) => { state.oi.measure = k; hooks.render(); }, 'Colour by'),
    seg([{ v: 'build', t: 'Build-up' }, { v: 'unwind', t: 'Unwinding' }], mode, (k) => { state.oi.mode = k; hooks.render(); }, 'View'));
  const rampCols = [0, 10, 26, 44, 62, 80].map((p) => (p ? mixc(hue, p, v('mid')) : v('mid')));
  const foot = h('div', { class: 'card-f' },
    h('span', { class: 'lk2' }, 'Weaker', h('span', { class: 'ramp-sq' }, ...rampCols.map((c) => h('i', { style: { background: c } }))), mode === 'build' ? 'Stronger build-up' : 'Stronger unwinding'),
    h('span', { class: 'lk2' }, h('span', { class: 'tm-rank inline', text: '1' }), 'top 10 overall'),
    h('span', { class: 'lk2' }, h('span', { class: 'bar-key' }), `bar = consistency: candles read with an unusual ${mode === 'build' ? 'addition' : 'reduction'}`),
    h('span', { text: 'Tile area is equal: one tile per stock. Sector area follows its number of names. Click a tile to open the stock card; click a sector name for all its stocks.' }));
  const sub = mode === 'build'
    ? 'Every F&O stock, grouped by sector, strongest first inside each group. Brighter means more OI added on the day, added more consistently, and still rising in the last candle.'
    : 'Every F&O stock, grouped by sector, strongest first inside each group. Brighter means more OI cut on the day, cut more consistently, and still falling in the last candle.';
  return section('OI heat map', sub, right, count ? box : h('div', { class: 'empty-row', text: 'No stocks match this filter at this scan.' }), foot);
}

// ---------------------------------------------------------------- leaders table
/** The trader's shorthand for each build-up type (CSV), and its rule. */
const TY_AC = { 'Long build-up': 'LB', 'Short build-up': 'SB', 'Short covering': 'SC', 'Long unwinding': 'LU' };
const TY_RULE = { 'Long build-up': 'price and OI both up', 'Short build-up': 'price down, OI up', 'Short covering': 'price up, OI down', 'Long unwinding': 'price and OI both down' };
/** OI % and Δ OI %: whole numbers from 1 up, one decimal below 1 (12.97 → 13, 0.43 → 0.4). */
function fmtOI(x, unit = '') {
  if (!isNum(x)) return '–';
  const r = Math.round(x * 10) / 10;
  return Math.abs(r) >= 1 ? fmtSigned(x, 0, unit) : fmtSigned(r, 1, unit);
}
/** The three criteria's shade: a calm sky blue, deeper the higher the stock's percentile on that criterion among all
 * F&O stocks. It carries no up or down meaning, so a short build-up never reads as positive. */
const sky = (p) => `color-mix(in oklab, var(--sky) ${isNum(p) ? Math.round(3 + 39 * Math.pow(clamp((p - 40) / 60, 0, 1), 1.3)) : 0}%, var(--surface))`;
/** The score: its number in black, with a thin line under it whose length is the score out of 100. The line is green on
 * the long side (long build-up, short covering) and red on the short side (short build-up, long unwinding). */
function scoreCell(q, ty, mode) {
  const side = ty === 'Long build-up' || ty === 'Short covering' ? 'lng' : ty === 'Short build-up' || ty === 'Long unwinding' ? 'sht' : 'na';
  const title = `${mode === 'build' ? 'Build-up' : 'Unwinding'} score ${q.score} of 100, rank ${q.rank}${ty ? ` · ${ty}: ${TY_RULE[ty]}` : ' · no build-up type: price or OI is flat'}`
    + `\nPercentiles: OI % ${Math.round(q.pOi ?? 0)} · consistency ${Math.round(q.pCons ?? 0)} · last candle ${Math.round(q.pLast ?? 0)}`;
  return h('span', { class: `lsc ${side}`, title }, h('b', { text: String(q.score) }),
    h('span', { class: 'ln' }, h('i', { style: { width: `${clamp(q.score, 0, 100)}%` } })));
}
/** Columns of the leaders table: heading, width, alignment (r right, c centre) and the group heading above it. One list
 * keeps the group headings, the column headings and the rows on the same grid, each heading aligned like its values. */
function leadCols(mode, ov) {
  const C3 = 'THE THREE CRITERIA', PL = 'PRICE & LEVELS', add = mode === 'build';
  return [
    { k: 'rk', t: '#', w: '22px', r: 1 },
    { k: 'sym', t: 'Stock', w: '100px' },
    { k: 'sec', t: 'Sector', w: '52px' },
    { k: 'ind', t: 'Industry', w: '214px' },
    { k: 'sc', t: 'Score ↓', w: '64px' },
    { k: 'oi', t: 'OI %', w: '60px', c: 1, g: C3 },
    { k: 'k', t: add ? 'Unusual adds' : 'Unusual cuts', w: '88px', c: 1, g: C3 },
    { k: 'when', t: 'Candles', w: 'minmax(64px, 150px)', c: 1, g: C3 },
    { k: 'doi', t: 'Δ OI %', w: '60px', c: 1, g: C3 },
    { k: 'now', t: add ? 'Added %' : 'Reduced %', w: '70px', r: 1, g: 'THIS CANDLE' },
    { k: 'rv', t: 'RVOL', w: '50px', r: 1, g: 'VOLUME' },
    ov && { k: 'ovf', t: 'OV fut', w: '56px', r: 1, g: 'VOLUME' },
    ov && { k: 'ovc', t: 'OV cash', w: '58px', r: 1, g: 'VOLUME' },
    { k: 'px', t: 'Price %', w: '60px', r: 1, g: PL },
    { k: 'oc', t: 'O→C', w: '56px', r: 1, g: PL },
    { k: 'loc', t: 'Location', w: '72px', g: PL },
  ].filter(Boolean);
}
function leadersCard() {
  const d = D(), a = A(), mode = state.oi.table, sc = scores(mode), thr = evThr();
  const kind = mode === 'build' ? 'add' : 'red';
  const ranked = present(a).filter((m) => passes(m, a) && isNum(sc.get(m.sym)?.score)).sort((p, q) => sc.get(p.sym).rank - sc.get(q.sym).rank);
  const shown = state.oi.showAll ? ranked : ranked.slice(0, 20);
  const ov = hasOV(a), cols = leadCols(mode, ov), grid = cols.map((c) => c.w).join(' ');
  const al = (c) => (c.r ? ' r' : c.c ? ' c' : '');
  // group headings: one per run of columns that share a group, centred over a hairline that spans exactly those columns
  const runs = [];
  for (const c of cols) { const last = runs[runs.length - 1]; if (c.g && last && last.g === c.g) last.n++; else runs.push({ g: c.g || '', n: 1 }); }
  const head = h('div', { class: 'ld-head' },
    h('div', { class: 'ld-groups', style: { gridTemplateColumns: grid } },
      ...runs.map((x) => h('span', { class: x.g ? 'grp' : '', style: x.n > 1 ? { gridColumn: `span ${x.n}` } : null, text: x.g }))),
    h('div', { class: 'ld-cols', style: { gridTemplateColumns: grid } }, ...cols.map((c) => h('span', { class: `lc-${c.k}${al(c)}`, text: c.t }))));
  const tone = (x) => (!isNum(x) || Math.abs(x) < 0.05 ? '' : x > 0 ? ' c-up' : ' c-down');
  const pill = (text, p, bold) => h('span', { class: 'ldp' + (bold ? ' b' : ''), style: { background: sky(p) }, text });
  const rows = shown.map((m) => {
    const q = sc.get(m.sym), oi = val(m, 'oi_pct', a), k = m.d[kind + '_k'][a], dd = mNow(m, 'doi', a), p = val(m, 'price_pct', a), ty = buildType(p, oi);
    const ev = eventCells(m, kind, a), N = ev.den, oc = openToClose(m, a), rv = val(m, 'rvol_pct', a);
    const cell = {
      rk: () => h('span', { class: 'r ld-rk', text: String(q.rank) }),
      sym: () => h('span', { class: 'ld-sym', text: m.sym }),
      sec: () => h('span', { class: 'ld-cap' }, capsule(m, 'sector', a)),
      ind: () => h('span', { class: 'ld-cap' }, capsule(m, 'industry', a)),
      sc: () => scoreCell(q, ty, mode),
      oi: () => h('span', { class: 'c', title: `OI ${fmtSigned(oi, 2, '%')} on the day · percentile ${Math.round(q.pOi ?? 0)}` }, pill(fmtOI(oi, '%'), q.pOi, true)),
      k: () => h('span', { class: 'c', title: `${evText(ev)} · percentile ${Math.round(q.pCons ?? 0)}` }, pill(`${k ?? 0}/${N}`, q.pCons, true)),
      when: () => h('span', { class: 'c ld-when', title: evText(ev) }, (() => { const g = seismo(ev, { w: 120, h: 20, color: v('ink') }); g.setAttribute('preserveAspectRatio', 'none'); return g; })()),
      doi: () => h('span', { class: 'c', title: `Δ OI ${fmtSigned(dd, 2, '%')} in the last candle · percentile ${Math.round(q.pLast ?? 0)}` }, pill(fmtOI(dd), q.pLast)),
      now: () => (!isNum(ev.now) ? h('span', { class: 'r muted', text: 'n/a', title: 'Blank in this scan: no valid ΔOI or no average yet' })
        : h('span', { class: 'r' + (ev.now > thr ? ' b' : ' muted2'), title: `${(ev.now / 100).toFixed(2)}× its own average${ev.now > thr ? ': unusual' : ''}`, text: String(Math.round(ev.now)) })),
      rv: () => h('span', { class: 'r', title: 'Relative volume: 100 = usual for this time of day', text: isNum(rv) ? String(Math.round(rv)) : '–' }),
      ovf: () => h('span', { class: 'r', text: fmtSigned(val(m, 'ov_fut_pct', a), 1, '%') }),
      ovc: () => h('span', { class: 'r', text: fmtSigned(val(m, 'ov_cash_pct', a), 1, '%') }),
      px: () => h('span', { class: 'r b' + tone(p), title: `Price ${fmtPx(p)} against the previous close`, text: fmtPx(p) }),
      oc: () => h('span', { class: 'r' + (isNum(oc) ? '' : ' muted'), title: isNum(oc) ? `Open → close ${fmtPx(oc)}: today's open to this candle's close` : "Needs today's open: Screener 2 column 17 (Day open)", }, isNum(oc) ? h('span', { class: 'ocv ' + (oc > 0.05 ? 'up' : oc < -0.05 ? 'down' : ''), text: fmtPx(oc) }) : '–'),
      loc: () => h('span', { class: 'ld-loc' }, pdLoc(m, a, { compact: true })),
    };
    return h('a', { class: 'hrow ld-row', href: '#', style: { gridTemplateColumns: grid }, 'aria-label': `${m.sym}: open the stock card`,
      onclick: (e) => { e.preventDefault(); openStock(m.sym); } }, ...cols.map((c) => cell[c.k]()));
  });
  const exp = h('button', { type: 'button', class: 'btn ghost sm', onclick: () => {
    const nm = kind === 'add' ? 'oi_added' : 'oi_reduced';
    const out = [['rank', 'symbol', 'sector', 'industry', 'build_up_type', 'type', 'score', 'pct_oi', 'pct_consistency', 'pct_last', 'oi_pct', `unusual_${kind}_candles`, 'candles_counted', `${nm}_pct_now`, `${nm}_pct_peak`, 'delta_oi_pct', 'rvol', 'ov_fut_pct', 'ov_cash_pct', 'price_pct', 'open_to_close_pct', 'signal']];
    for (const m of ranked) {
      const q = sc.get(m.sym), p = val(m, 'price_pct', a), oi = val(m, 'oi_pct', a), sig = signal(m, a), ty = buildType(p, oi);
      out.push([q.rank, m.sym, m.sector, m.industry, ty || '', ty ? TY_AC[ty] : '', q.score, Math.round(q.pOi ?? 0), Math.round(q.pCons ?? 0), Math.round(q.pLast ?? 0), oi?.toFixed(2), m.d[kind + '_k'][a], (m.d.ev_den || m.d.ev_obs)[a], (kind === 'add' ? val(m, 'oi_added_pct', a) : val(m, 'oi_reduced_pct', a))?.toFixed(2) ?? '', m.d[kind + '_pk'][a]?.toFixed(2) ?? '', mNow(m, 'doi', a)?.toFixed(2), val(m, 'rvol_pct', a)?.toFixed(0), val(m, 'ov_fut_pct', a)?.toFixed(1), val(m, 'ov_cash_pct', a)?.toFixed(1), p?.toFixed(2), openToClose(m, a)?.toFixed(2) ?? '', sig ? sig.text : '']);
    }
    downloadCSV(`oi_${mode === 'build' ? 'buildup' : 'unwinding'}_${d.date}_${d.scans[a].label.replace(':', '')}.csv`, out);
  } }, icon(ICON.grid), 'Export CSV');
  const right = h('div', { class: 'ctrls' }, seg([{ v: 'build', t: 'Build-up leaders' }, { v: 'unwind', t: 'Unwinding' }], mode, (k) => { state.oi.table = k; state.oi.showAll = false; hooks.render(); }, 'List'), exp);
  const sub = mode === 'build' ? 'Where open interest is building hardest · ranked by OI added, consistency and the last candle'
    : 'Where open interest is being cut hardest · ranked by OI cut, consistency and the last candle';
  const word = mode === 'build' ? 'addition' : 'cut';
  const key = h('span', { class: 'ld-key' },
    h('span', {}, h('span', { class: 'lsc lng mini' }, h('span', { class: 'ln' }, h('i', { style: { width: '100%' } }))), h('span', { class: 'lsc sht mini' }, h('span', { class: 'ln' }, h('i', { style: { width: '100%' } }))),
      'Score line: green for long build-up or short covering, red for short build-up or long unwinding'),
    h('span', {}, h('span', { class: 'ld-skyramp' }, ...[40, 60, 80, 100].map((p) => h('i', { style: { background: sky(p) } }))), 'Blue: stronger on that criterion, as a percentile of all F&O stocks'),
    h('span', {}, h('span', { class: 'mini-seis' }, h('i', { style: { height: '5px', background: mixc('ink3', 45) } }), h('i', { style: { height: '9px', background: v('ink') } }), h('i', { style: { height: '14px', background: v('ink') } }), h('i', { class: 'unk' })),
      `Candles: one bar per candle, its OI ${word} against its average; black above ${thr} (unusual), dashed = not uploaded`),
    h('span', {}, h('b', { text: mode === 'build' ? 'Added %' : 'Reduced %' }), ` this candle against its average, ${thr} = average, bold when unusual`),
    h('span', {}, h('b', { text: 'Δ OI %' }), ' ', deltaWindow()));
  const foot = h('div', { class: 'card-f' }, key,
    h('span', { text: `${ranked.length > shown.length ? `Top ${shown.length} of ${ranked.length}` : `All ${ranked.length}`} by ${mode === 'build' ? 'build-up' : 'unwinding'} score at ${d.scans[a].label} · OI % and Δ OI % are whole numbers from 1 up and one decimal below 1 · Location names the one level that says it all: above PDH is also above PDV, at or below PDL is also below PDV` }),
    ranked.length > 20 ? h('button', { type: 'button', class: 'btn ghost', onclick: () => { state.oi.showAll = !state.oi.showAll; hooks.render(); } }, state.oi.showAll ? 'Show top 20' : `Show all ${ranked.length}`) : null);
  const card = section('Leaders', sub, right,
    h('div', { class: 'ld-scroll' }, h('div', { class: 'ld' }, head, ...rows, rows.length ? null : h('div', { class: 'empty-row', text: 'No names with OI data match this filter.' }))), foot);
  card.classList.add('ld-card');
  return card;
}
