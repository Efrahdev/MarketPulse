// The stock card's last 10 sessions (data: /api/sessions → sdash/carry.py stock_sessions, from NSE's end-of-day files).
// Each session is a pair of capsules on one shared scale, "× its own normal" (the dashed line is 1×):
//   left   delivered shares (blue), with the delivery % above it
//   right  the futures OI change over every expiry: green when OI was added, red when it was cut (a cut is drawn
//          upwards too, by its size), with the change in shares above it
// The normal is the one the Carry-over view uses: the larger of the mean and the median of the 40 sessions before
// that day, so a day never sets its own yardstick; an expiry day is left out of the OI normal and drawn faded.
// Above each pair: that day's VWAP (NSE's average traded price) as a whole number, so its drift reads across the row.
import { h, isNum, hover } from './core.js';

const CAP = 3;                       // capsules are drawn up to 3× the normal; a taller one fills it and shows a break
const M = '−';
const inr = (x) => (isNum(x) ? Math.round(x).toLocaleString('en-IN') : '–');
/** Shares in Indian short form: 64K, 3.2L, 91L, 1.79Cr. */
function shortQ(q) {
  if (!isNum(q)) return '–';
  const a = Math.abs(q);
  if (a >= 1e7) return `${(a / 1e7).toFixed(a >= 1e9 ? 0 : 1)}Cr`;
  if (a >= 1e5) return `${(a / 1e5).toFixed(a >= 1e6 ? 0 : 1)}L`;
  if (a >= 1e3) return `${Math.round(a / 1e3)}K`;
  return String(Math.round(a));
}
const sgn = (q) => (!isNum(q) ? '' : q > 0 ? '+' : q < 0 ? M : '');
const sQ = (q) => (isNum(q) ? sgn(q) + shortQ(q) : '–');
const xT = (r) => (!isNum(r) ? '–' : `${Math.abs(r) >= 10 ? Math.round(Math.abs(r)) : Math.abs(r).toFixed(1)}×`);
const pT = (x, d = 1) => (!isNum(x) ? '–' : `${sgn(x)}${Math.abs(x).toFixed(d)}%`);
const rs = (p) => (isNum(p) ? `₹${p.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '–');
const dd = (d) => `${d.slice(8, 10)}/${d.slice(5, 7)}`;
const dayL = (d) => new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });
const TY_AC = { 'Long build-up': 'Long build-up (LB)', 'Short build-up': 'Short build-up (SB)', 'Short covering': 'Short covering (SC)', 'Long unwinding': 'Long unwinding (LU)' };

/** One capsule: the track, the dashed normal at 1×, and the fill up to CAP×. */
function capsule(x, kind, cls, label) {
  const hgt = isNum(x) ? Math.max(4, Math.min(1, Math.abs(x) / CAP) * 100) : 0;
  return h('span', { class: `ss-t ${kind}`, 'aria-hidden': 'true' },
    h('i', { class: 'ss-n', style: { bottom: `${100 / CAP}%` } }),
    isNum(x) ? h('i', { class: `ss-bar ${cls}${Math.abs(x) > CAP ? ' cap' : ''}`, style: { height: `${hgt}%` } }) : null,
    label ? h('em', { class: 'ss-na', text: label }) : null);
}

function column(x, last) {
  if (x.missing) {
    return h('div', { class: 'ss-c miss' }, h('span', { class: 'ss-vw', text: '–' }),
      h('div', { class: 'ss-pr' }, h('span', { class: 'ss-tp' }), h('span', { class: 'ss-tp' }), capsule(null, 'dl', '', 'no data'), capsule(null, 'oi', ''),
        h('span', { class: 'ss-x' }), h('span', { class: 'ss-x' })),
      h('span', { class: 'ss-d', text: dd(x.date) }));
  }
  const qOn = isNum(x.qx) && x.qx >= 1, pOn = isNum(x.px) && x.px >= 1;
  const hasOi = isNum(x.doi), oOn = isNum(x.oix) && Math.abs(x.oix) >= 1 && !x.expiry;
  const oCls = (x.doi > 0 ? 'add' : x.doi < 0 ? 'red' : 'flat') + (oOn ? ' hi' : ' lo') + (x.expiry ? ' exp' : '');
  const col = h('div', { class: 'ss-c' + (x === last ? ' now' : '') + (x.expiry ? ' exp' : '') },
    h('span', { class: 'ss-vw' + (x === last ? ' on' : ''), text: inr(x.vwap) }),
    h('div', { class: 'ss-pr' },
      h('span', { class: 'ss-tp' + (pOn ? ' on' : ''), text: isNum(x.dp) ? `${Math.round(x.dp)}%` : '–' }),
      h('span', { class: 'ss-tp' + (oOn ? ' on' : ''), text: hasOi ? sQ(x.doi) : '–' }),
      capsule(x.qx, 'dl', qOn ? 'hi' : 'lo'),
      capsule(hasOi ? x.oix : null, 'oi', oCls, hasOi ? null : 'no futures'),
      h('span', { class: 'ss-x' + (qOn ? ' on' : ''), text: xT(x.qx) }),
      h('span', { class: 'ss-x' + (oOn ? ' on' : ''), text: x.expiry ? 'exp' : xT(x.oix) })),
    h('span', { class: 'ss-d' }, dd(x.date), x.expiry ? h('b', { text: 'expiry' }) : null));
  hover(col, () => [`${dayL(x.date)}${x.expiry ? ' · stock futures expiry' : ''}`, [
    { label: 'VWAP', value: `${rs(x.vwap)}${isNum(x.vwap_chg) ? `  (${pT(x.vwap_chg, 2)} day on day)` : ''}` },
    { label: 'Close', value: `${rs(x.close)}${isNum(x.chg) ? `  (${pT(x.chg, 2)})` : ''}` },
    { label: 'Traded (cash)', value: `${inr(x.vol)}${isNum(x.vx) ? `  · ${xT(x.vx)} normal (${shortQ(x.vol_base)})` : ''}` },
    { label: 'Delivered', color: 'var(--dlvc)', value: `${inr(x.dq)}${isNum(x.qx) ? `  · ${xT(x.qx)} normal (${shortQ(x.dq_base)})` : ''}` },
    { label: 'Delivery %', value: `${isNum(x.dp) ? x.dp.toFixed(2) + '%' : '–'}${isNum(x.dp_base) ? `  (normal ${x.dp_base.toFixed(1)}%)` : ''}` },
    { label: 'Futures OI', value: isNum(x.oi) ? `${inr(x.oi)}  (all expiries)` : 'no stock futures that day' },
    { label: 'OI change', color: x.doi > 0 ? 'var(--oiadd)' : x.doi < 0 ? 'var(--oired)' : null,
      value: hasOi ? `${sgn(x.doi)}${inr(Math.abs(x.doi))}${isNum(x.oix) && !x.expiry ? `  · ${xT(x.oix)} normal (±${shortQ(x.doi_base)})` : ''}` : '–' },
    { label: 'Build-up', value: TY_AC[x.type] || '–' }],
  x.expiry ? 'All counts are shares. Expiry day: the expiring month settles at the close, so most of this cut is the settlement. It is drawn faded and left out of the OI normal.'
    : `All counts are shares. Normal = the larger of the mean and the median of the ${x.n_hist >= 40 ? 40 : x.n_hist} sessions before this day.`]);
  return col;
}

/** The summary above the bars: delivery, futures OI and VWAP over the sessions shown, one block each. */
function summary(r, last) {
  const s = r.sum, blk = (sw, label, main, sub) => h('div', { class: 'ss-s' },
    h('span', { class: 'ss-sl' }, sw, label), h('span', { class: 'ss-sm' }, ...main), h('span', { class: 'ss-ss' }, ...sub));
  const n = s.sessions;
  const oiNet = isNum(s.oi_net) ? [h('b', { text: sQ(s.oi_net) }), ` (${pT(s.oi_net_pct)})`] : ['–'];
  return h('div', { class: 'ss-sum' },
    blk(h('i', { class: 'sw dl' }), 'Delivery',
      [h('b', { text: `${s.del_above} of ${s.del_known}` }), ' above normal'],
      [`latest ${dd(last.date)}: `, h('b', { text: xT(last.qx) }), `, ${isNum(last.dp) ? Math.round(last.dp) : '–'}% delivered${isNum(last.dp_base) ? ` (usual ${Math.round(last.dp_base)}%)` : ''}`]),
    blk(h('i', { class: 'sw oi' }), 'Futures OI · all expiries',
      [h('b', { text: `${s.oi_added}` }), ' added, ', h('b', { text: `${s.oi_cut}` }), ' cut · net ', ...oiNet],
      [`latest: `, h('b', { text: isNum(last.doi) ? sQ(last.doi) : '–' }), isNum(last.oix) && !last.expiry ? `, ${xT(last.oix)} normal` : '',
        s.expiries.length ? ` · ${s.expiries.map(dd).join(', ')} expiry left out` : '']),
    blk(null, 'VWAP (NSE average price)',
      [h('b', { text: inr(s.vwap_first) }), ' → ', h('b', { text: inr(s.vwap_last) }), '  ', h('b', { class: s.vwap_move > 0 ? 'c-up' : s.vwap_move < 0 ? 'c-down' : '', text: pT(s.vwap_move) })],
      [`up on ${s.vwap_up_days}, down on ${s.vwap_down_days} of the last ${Math.max(0, n - 1)} moves`]));
}

/** The tile's body for /api/sessions' answer. */
export function sessionsBody(r) {
  const days = (r && r.days) || [];
  if (!days.length) return [h('p', { class: 'muted small', text: 'No NSE end-of-day figures for this stock yet. They arrive with the nightly run.' })];
  const ok = days.filter((x) => !x.missing), last = ok[ok.length - 1];
  const cols = days.map((x) => column(x, last));
  const gut = h('div', { class: 'ss-gut', 'aria-hidden': 'true' },
    h('span', { class: 'ss-gl vw', text: 'VWAP ₹' }),
    h('span', { class: 'ss-gl tp', text: 'Del % · OI' }),
    h('span', { class: 'ss-gl ax' }, h('em', { class: 'one', style: { bottom: `${100 / CAP}%` }, text: '1×' })),
    h('span', { class: 'ss-gl x', text: '× normal' }));
  const aria = `Last ${days.length} sessions: ${ok.map((x) => `${x.date} VWAP ${inr(x.vwap)}, delivered ${xT(x.qx)} normal (${isNum(x.dp) ? Math.round(x.dp) : '–'}%), futures OI ${sQ(x.doi)}${x.expiry ? ' (expiry)' : `, ${xT(x.oix)} normal`}`).join('; ')}`;
  return [summary(r, last),
    h('div', { class: 'ss-w' }, h('div', { class: 'ss-g', role: 'img', 'aria-label': aria }, gut, ...cols)),
    h('div', { class: 'ss-key' },
      h('span', {}, h('i', { class: 'dl' }), 'Delivered shares'),
      h('span', {}, h('i', { class: 'add' }), 'OI added'),
      h('span', {}, h('i', { class: 'red' }), 'OI cut'),
      h('span', {}, h('i', { class: 'lo' }), 'paler: below its normal'),
      h('span', {}, h('i', { class: 'ln' }), `normal (1×): larger of the ${r.history}-session mean and median`),
      h('span', { class: 'muted', text: 'Hover a day for every number.' }))];
}
