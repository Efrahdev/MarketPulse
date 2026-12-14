// Links that open in a new browser tab (1 Dec 2026, Arhaan: "never ever in the same tab").
//
// A new tab only knows what its address says, so every link carries the exact view it was clicked from:
//
//   #stocks?day=live|2026-12-01&at=14:15&w=snap&p=13:45,14:00,14:15&vf=pdh&n=55
//    tab    day (dataset|date: live = 15 min, live_5m = 5 min)   the scan in view (capture time)
//           w=upto (Up to, the default) or w=snap with p = the picked scans
//           live=1 instead of at/p: the source tab was following the newest scan, so the new tab follows too
//   then one of:
//     sym=RELIANCE                        one stock's card on Stocks
//     tray=RELIANCE                       a stock with no scan that day: its weekly card (the side tray)
//     sec=Finance&ind=Banks&pat=&ty=      the Stocks list with these filters
//     vf=pdh&n=55                         the Stocks list filtered by a Pulse vital-sign figure (n = the figure)
//     sel=Finance&ind=Banks               the Sectors tab on this sector (industry unfolded)
//     sc=stocks&hz=5&lvl=industry&g=sector:healthcare&clk=daily&sym=BHEL   Relative Strength (#rotation): chart scope,
//         horizon, card level, shared group, card clock, stock (old v=radar|explorer|candidates links still land)
//
// Scans are named by their capture time, not their position, so a scan added later for an earlier candle cannot
// shift the link onto a different candle.
//
// The vital-sign filters live here too, so the number on Pulse and the list on Stocks come from one rule each.
// Each rule copies the server's own count (sdash/analytics.py, group_stats) for the F&O stocks Pulse reads.
import { state, D, A, RD, RA, winPicks, setPicks, isMulti, gNow, mkt, cfg, val, mNow, evCount, present, windowLabel, TABS, tabOf, loadDay, hooks } from './core.js';
import { routeRotation } from './rotation.js';

const isNum = (x) => typeof x === 'number' && Number.isFinite(x);

// ---------------------------------------------------------------- building a link
/** The current view as address parameters: the day, the scan in view, the window and the picks. */
function viewParams() {
  const q = new URLSearchParams(), d = RD();
  if (!d || !state.dayKey) return q;
  q.set('day', state.dayKey);
  const p = winPicks(), last = d.T - 1;
  if (!p && state.follow && RA() === last) { q.set('live', '1'); return q; }
  q.set('at', d.scans[RA()].time);
  if (p) { q.set('w', 'snap'); q.set('p', p.map((t) => d.scans[t].time).join(',')); }
  return q;
}
/** The address of a view: tab plus the current day and window plus extra parameters. */
export function linkTo(tab, extra = {}) {
  const q = viewParams();
  for (const [k, v] of Object.entries(extra)) if (v != null && v !== '') q.set(k, String(v));
  const s = q.toString().replace(/%7C/gi, '|').replace(/%3A/gi, ':').replace(/%2C/gi, ',');
  return `${location.pathname}${location.search}#${tab}${s ? '?' + s : ''}`;
}
/** Open a view in a new browser tab. Called from a click, so pop-up blockers let it through. */
export function openTab(tab, extra = {}) {
  const w = window.open(linkTo(tab, extra), '_blank');
  if (w) { try { w.opener = null; } catch (e) { /* cross-origin: nothing to clear */ } }
}

// ---------------------------------------------------------------- reading a link
/** Splits '#stocks?day=…' into the tab and its parameters. Old addresses ('#carry', '#data') still map. */
export function parseHash(hash = location.hash) {
  const raw = String(hash || '').replace(/^#/, ''), i = raw.indexOf('?');
  const name = i < 0 ? raw : raw.slice(0, i), tab = tabOf(name);
  // an old End of day link lands on Setup's Daily run; its query stays in the address but changes nothing (no day, no scan)
  if (name === 'eod') return { tab: 'setup', q: new URLSearchParams(), focus: 'su-run' };
  const q = new URLSearchParams(i < 0 ? '' : raw.slice(i + 1));
  const destination = tab === 'stocks' && q.get('sym') ? 'stock' : tab;
  return { tab: TABS.includes(destination) ? destination : null, q, focus: null };
}
/** The day a link asks for, when it is still stored; otherwise null (the caller loads the default day). */
export function routeDay(q) {
  const key = q.get('day');
  return key && state.meta && state.meta.days.some((x) => `${x.dataset}|${x.date}` === key) ? key : null;
}
/** After the link's day is loaded: put the scan, the window and the tab's own selection in place. Returns a note
 * when part of the link could not be honoured (a scan that is no longer stored), or null. */
export function applyRoute(tab, q) {
  const d = RD();
  let note = null;
  if (d && d.T && !q.get('live') && q.get('at')) {
    const idx = (tm) => d.scans.findIndex((x) => x.time === tm);
    const at = idx(q.get('at'));
    if (at < 0) note = `The ${q.get('at')} scan is no longer stored, so the newest scan is shown.`;
    else {
      state.follow = false;
      state.asof = at;
      if (q.get('w') === 'snap') {
        const picks = (q.get('p') || q.get('at')).split(',').map(idx);
        state.win.mode = 'snap';
        if (picks.some((t) => t < 0)) { note = 'A picked scan is no longer stored, so only the scan in view is picked.'; setPicks([at]); } else setPicks(picks);
      } else { state.win.mode = 'upto'; setPicks([]); }
    }
  } else if (q.get('live')) { state.follow = true; state.win.mode = 'upto'; setPicks([]); if (d && d.T) state.asof = d.T - 1; }
  state.tab = tab;
  const f = state.stocks;
  if (tab === 'stock') state.stock.sym = String(q.get('sym') || '').trim().toUpperCase();
  if (tab === 'stocks') {
    {
      f.sector = q.get('sec') || ''; f.industry = q.get('ind') || ''; f.pat = q.get('pat') || ''; f.ty = q.get('ty') || ''; f.q = '';
      f.vf = VF[q.get('vf')] ? q.get('vf') : '';
      f.side = f.vf ? 'all' : (q.get('side') || 'all');
      f.sort = f.vf && VF[f.vf].sort ? { key: VF[f.vf].sort, dir: -1 } : null;
      f.want = f.vf && q.get('n') != null ? { n: Number(q.get('n')), key: viewKey() } : null;
      f.ranges = {}; f.showAll = true; f.jump = 'table'; f.panel = false;
    }
  }
  if (tab === 'rotation') routeRotation(q);
  if (tab === 'sectors' && q.get('sel')) { state.sector = q.get('sel'); state.secInd = q.get('ind') || null; }
  if (q.get('tray')) { const sym = q.get('tray'); setTimeout(() => hooks.openTray && hooks.openTray(sym), 0); }
  return note;
}
/** Put one stock's card in view on Stocks (state only; the caller draws). */
export function selectStock(sym) {
  state.stock.sym = String(sym || '').trim().toUpperCase();
  state.tab = 'stock';
  return Boolean(state.stock.sym);
}
/** Names the exact view (day, scan, window): a figure carried in a link is only compared while this still matches. */
export function viewKey() { return `${state.dayKey}|${RA()}|${(winPicks() || []).join(',')}`; }

// ---------------------------------------------------------------- the vital-sign filters
/** One rule per clickable figure on Pulse's vital signs (and the Key changes cards).
 *   test(m, a)  true for a stock the figure counts (m is present at a and in the F&O list already)
 *   count(x)    the figure Pulse shows, from the market group (x = gNow(mkt(), a))
 *   multiOk     false where the figure, with several candles picked, adds up candles rather than names
 *   sort        the Stocks column the list is sorted by (high to low)
 * Every test mirrors analytics.group_stats line for line: a missing reading is never counted. */
const pdFlag = (key, want) => (m, a) => val(m, key, a) === want;
export const VF = {
  up: { label: 'Up on the day', test: (m, a) => { const p = val(m, 'price_pct', a); return isNum(p) && p > 0; }, count: (x) => x.up, sort: 'price' },
  down: { label: 'Down on the day', test: (m, a) => { const p = val(m, 'price_pct', a); return isNum(p) && p < 0; }, count: (x) => x.down },
  rose: { label: 'Rose in the candle', test: (m, a) => { const q = mNow(m, 'dprice', a); return isNum(q) && q > 0; }, count: (x) => x.i_up, multiOk: false },
  fell: { label: 'Fell in the candle', test: (m, a) => { const q = mNow(m, 'dprice', a); return isNum(q) && q < 0; }, count: (x) => x.i_down, multiOk: false },
  pdh: { label: 'Above the previous day’s high', test: pdFlag('above_pd_high', 1), count: (x) => x.pdh_k, sort: 'price' },
  pdv: { label: 'Above the previous day’s VWAP', test: pdFlag('above_pd_vwap', 1), count: (x) => x.vwap_k, sort: 'price' },
  pdl: { label: 'At or below the previous day’s low', test: pdFlag('above_pd_low', 0), count: (x) => x.pdl_k },
  loc3: { label: 'Location: above PD high', test: (m, a) => m.d.loc[a] === 3, count: (x) => (x.loc_counts || [])[3], sort: 'price' },
  loc2: { label: 'Location: PD VWAP to PD high', test: (m, a) => m.d.loc[a] === 2, count: (x) => (x.loc_counts || [])[2], sort: 'price' },
  loc1: { label: 'Location: PD low to PD VWAP', test: (m, a) => m.d.loc[a] === 1, count: (x) => (x.loc_counts || [])[1] },
  loc0: { label: 'Location: at or below PD low', test: (m, a) => m.d.loc[a] === 0, count: (x) => (x.loc_counts || [])[0] },
  rvol: { label: 'RVOL above', test: (m, a) => { const q = val(m, 'rvol_pct', a); return isNum(q) && q > cfg().rvol_active; }, count: (x) => x.rvol_k, sort: 'rvol' },
  rvmed: { label: 'Every name with an RVOL reading, highest first', test: (m, a) => isNum(val(m, 'rvol_pct', a)), count: (x) => x.rvol_n, sort: 'rvol' },
  oimed: { label: 'Every name with a net OI reading, highest first', test: (m, a) => isNum(val(m, 'oi_pct', a)), count: (x) => x.oi_n, sort: 'oi' },
  oiup: { label: 'Net OI up since yesterday', test: (m, a) => { const q = val(m, 'oi_pct', a); return isNum(q) && q > 0; }, count: (x) => x.oi_up, sort: 'oi' },
  add: { label: 'Unusual OI addition', test: (m, a) => (evCount(m, 'add', a) ?? 0) > 0, count: (x) => x.add_new_names, sort: 'add' },
  red: { label: 'Unusual OI reduction', test: (m, a) => (evCount(m, 'red', a) ?? 0) > 0, count: (x) => x.red_new_names, sort: 'red' },
};
/** True when a figure can be drilled into in the current window. */
export const vfOk = (k) => !!VF[k] && (VF[k].multiOk !== false || !isMulti());
/** The label of a filter as the Stocks page shows it, with the candle(s) it reads. */
export function vfLabel(k) {
  const r = VF[k];
  if (!r) return k;
  const base = k === 'rvol' ? `${r.label} ${cfg().rvol_active}` : r.label;
  const perCandle = k === 'rose' || k === 'fell' || k === 'add' || k === 'red';
  return `${base} · ${perCandle ? windowLabel() : `${D().scans[A()].label} candle`}`;
}
/** The stocks a figure counts, in the scan in view. */
export function vfNames(k, a = A()) { const r = VF[k]; return r ? present(a).filter((m) => r.test(m, a)) : []; }
/** The figure Pulse shows for a filter, in the scan in view. */
export function vfCount(k, a = A()) { const r = VF[k]; return r ? r.count(gNow(mkt(), a)) : null; }
/** Open the Stocks list filtered by a vital-sign figure, in a new tab. */
export function openVital(k) {
  if (!vfOk(k)) return;
  openTab('stocks', { vf: k, n: vfCount(k) });
}
