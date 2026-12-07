// The last three sessions in one picture, for the Carry-over card (data: /api/carry → stocks[sym].eod3, sdash/carry.py).
// Two lanes share one day axis, each with its own scale (never two scales on one plot):
//   VWAP   the day's VWAP (NSE's average traded price) as a line through the three sessions, with the close beside it
//   × 40-day normal   per session, a volume capsule (the traded shares; the delivered part filled in blue, the tick is
//          the normal delivery %) and a futures OI bar (added up, cut down, coloured by the build-up type)
// Beside the chart: the plain reading (sdash/carry.py, eod_reading) and every number in a small table.
import { h, s, v, mixc, isNum, hover, TYPE_COLOR } from './core.js';

const TY_AC = { 'Long build-up': 'LB', 'Short build-up': 'SB', 'Short covering': 'SC', 'Long unwinding': 'LU' };
const MAXCAP = 5;                    // the × scale tops out here at most; a taller reading is cut with a break mark
const fmtQ = (q) => (!isNum(q) ? '–' : Math.abs(q) >= 1e7 ? `${(q / 1e7).toFixed(2)} Cr` : Math.abs(q) >= 1e5 ? `${(q / 1e5).toFixed(1)} L` : Math.abs(q) >= 1e3 ? `${Math.round(q / 1e3)}k` : String(Math.round(q)));
const fmtX = (r) => (!isNum(r) ? '–' : `${Math.abs(r) >= 10 ? Math.round(r) : r.toFixed(1)}×`);
const fmtSX = (r) => (!isNum(r) ? '–' : `${r > 0 ? '+' : r < 0 ? '−' : ''}${fmtX(Math.abs(r))}`);
const fmtRs = (p) => (!isNum(p) ? '–' : `₹${p.toLocaleString('en-IN', { minimumFractionDigits: p < 1000 ? 2 : 1, maximumFractionDigits: p < 1000 ? 2 : 1 })}`);
const fmtP = (x, d = 1) => (!isNum(x) ? '–' : `${x > 0 ? '+' : x < 0 ? '−' : ''}${Math.abs(x).toFixed(d)}%`);
const dayL = (d) => new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });
const above = (d) => [isNum(d.vx) && d.vx >= 1, isNum(d.px) && d.px >= 1, isNum(d.oix) && Math.abs(d.oix) >= 1];
const T = (svg, x, y, t, cls, anchor = 'middle') => { const e = s('text', { x, y, 'text-anchor': anchor, class: cls }, svg); e.textContent = t; return e; };
const rTop = (x, y, w, hh, r) => { r = Math.max(0, Math.min(r, w / 2, hh)); return `M${x},${y + hh}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hh}Z`; };
const rBot = (x, y, w, hh, r) => { r = Math.max(0, Math.min(r, w / 2, hh)); return `M${x},${y}H${x + w}V${y + hh - r}Q${x + w},${y + hh} ${x + w - r},${y + hh}H${x + r}Q${x},${y + hh} ${x},${y + hh - r}Z`; };

/** The chart, W wide. */
export function eodChart(e3, W) {
  const days = e3.days, n = days.length;
  // the × scale fits the tallest reading (2× at least, MAXCAP× at most), so quiet stocks still read clearly
  const tall = Math.max(0, ...days.flatMap((d) => [d.vx, d.oix].filter(isNum)));
  const CAP = Math.min(MAXCAP, Math.max(2, Math.ceil(tall * 1.12)));
  const low = Math.max(0, ...days.map((d) => (isNum(d.oix) && d.oix < 0 ? -d.oix : 0)));
  const DOWN = low > 0 ? Math.min(CAP * 0.45, Math.max(0.5, low * 1.1)) : 0;
  const H0 = 300, L = 34, R = 58;                         // left gutter for the × ticks; right room for "normal"
  const vT = 32, vB = 84;                                 // VWAP lane
  const bT = 140, base = 252;                             // bars lane: CAP× at bT, the line at base
  const k = (base - bT) / CAP;                            // pixels per ×
  const bB = base + (DOWN > 0 ? DOWN * k + 22 : 14), H = bB + 52;
  const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: 'e3c', role: 'img',
    'aria-label': `Last ${n} sessions: ${days.map((d) => `${dayL(d.date)} VWAP ${fmtRs(d.vwap)}, volume ${fmtX(d.vx)} normal with ${isNum(d.dp) ? Math.round(d.dp) : '–'}% delivered, futures OI change ${fmtSX(d.oix)} normal`).join('; ')}` });
  svg.style.overflow = 'visible';
  const slot = (W - L - R) / n, X = (i) => L + slot * (i + 0.5);
  const bw = Math.min(40, slot * 0.24), gap = Math.min(8, slot * 0.05);

  // lanes: labels and hairlines
  T(svg, L - 30, vT - 16, 'VWAP', 'e3-lane', 'start');
  T(svg, L - 30, bT - 26, 'EACH AGAINST ITS 40-DAY NORMAL (×)', 'e3-lane', 'start');
  s('line', { x1: L - 30, x2: W, y1: bT - 44, y2: bT - 44, class: 'e3-sep' }, svg);
  for (let x = 1; x <= CAP; x += CAP > 3 ? (x === 1 ? 1 : 1) : 1) {
    const y = base - x * k;
    if (x === 1) s('line', { x1: L, x2: W - R + 18, y1: y, y2: y, class: 'e3-one' }, svg);   // the 1× normal line only: no grid lines (30 Nov 2026)
    T(svg, L - 8, y + 3.5, `${x}×`, x === 1 ? 'e3-tk one' : 'e3-tk', 'end');
  }
  T(svg, W - R + 22, base - k + 3.5, 'normal', 'e3-tk one', 'start');

  // the sessions where all three stood above their normal share a soft band
  days.forEach((d, i) => {
    if (d.missing || !above(d).every(Boolean)) return;
    s('rect', { x: X(i) - slot / 2 + 6, y: vT - 24, width: slot - 12, height: H - vT + 22, rx: 10, class: 'e3-band' }, svg);
  });

  s('line', { x1: L, x2: W - R + 18, y1: base + 0.5, y2: base + 0.5, class: 'e3-base' }, svg);

  // ---- bars
  const yUp = (x) => base - Math.min(x, CAP) * k;
  const brk = (cx, y, w) => s('path', { d: `M${cx - w / 2 - 2},${y + 3}l${(w + 4) / 3},-4l${(w + 4) / 3},4l${(w + 4) / 3},-4`, class: 'e3-brk' }, svg);
  days.forEach((d, i) => {
    if (d.missing) return;
    const cx = X(i), vx0 = cx - gap / 2 - bw, ox0 = cx + gap / 2;
    // volume capsule: the whole is traded shares; the blue part is delivered (same scale), with the normal-% tick
    if (isNum(d.vx)) {
      const top = yUp(d.vx), hh = base - top;
      const share = isNum(d.dp) ? Math.max(0, Math.min(d.dp, 100)) / 100 : null;
      const dh = share == null ? 0 : hh * share;
      s('path', { d: rTop(vx0, top, bw, Math.max(hh, 1), 4), class: 'e3-vol' }, svg);
      if (dh > 0) {
        const rest = hh - dh;
        s('path', { d: rest > 3 ? `M${vx0},${base}V${base - dh}H${vx0 + bw}V${base}Z` : rTop(vx0, top, bw, hh, 4), class: 'e3-dlv' }, svg);
        if (rest > 3) s('rect', { x: vx0, y: base - dh - 1, width: bw, height: 2, class: 'e3-gapfill' }, svg);   // the 2px surface gap
      }
      if (isNum(d.dp_base) && hh > 8) {
        const ty = base - hh * Math.min(d.dp_base, 100) / 100;
        s('line', { x1: vx0 - 3, x2: vx0 + bw + 3, y1: ty, y2: ty, class: 'e3-tick' }, svg);
      }
      if (d.vx > CAP) brk(vx0 + bw / 2, top + 10, bw);
      T(svg, vx0 + bw / 2, top - 7, fmtX(d.vx), 'e3-v');
      if (share != null) {
        const lab = `${Math.round(d.dp)}%`;
        if (dh >= 16) T(svg, vx0 + bw / 2, base - dh + 12, lab, 'e3-in');           // inside the blue part
        else if (hh - dh >= 18) T(svg, vx0 + bw / 2, base - dh - 6, lab, 'e3-v2');  // just above it, inside the capsule
        else T(svg, vx0 - 5, base - Math.max(dh, 2) + 4, lab, 'e3-v2', 'end');      // beside the capsule
      }
    } else T(svg, vx0 + bw / 2, base - 6, '–', 'e3-v2');
    // futures OI change: up when added, down when cut
    if (isNum(d.oix) && d.oix !== 0) {
      const col = TYPE_COLOR[d.type] || v('ink3'), fade = d.expiry ? ';opacity:.4' : '';   // expiry: the month settling, faded
      if (d.oix > 0) {
        const top = yUp(d.oix), hh = Math.max(base - top, 1.5);
        s('path', { d: rTop(ox0, base - hh, bw, hh, 4), style: `fill:${col}${fade}` }, svg);
        if (d.oix > CAP) brk(ox0 + bw / 2, top + 10, bw);
        T(svg, ox0 + bw / 2, base - hh - 7, fmtSX(d.oix), 'e3-v');
        if (TY_AC[d.type] && hh >= 17) T(svg, ox0 + bw / 2, base - hh + 12, TY_AC[d.type], 'e3-in ty');
      } else {
        const hh = Math.max(Math.min(-d.oix, DOWN || 0.5) * k, 1.5);
        s('path', { d: rBot(ox0, base + 1, bw, hh, 4), style: `fill:${col}${fade}` }, svg);
        if (-d.oix > DOWN) brk(ox0 + bw / 2, base + hh - 9, bw);
        T(svg, ox0 + bw / 2, base + hh + 14, fmtSX(d.oix), 'e3-v');
        if (TY_AC[d.type] && hh >= 17) T(svg, ox0 + bw / 2, base + 13, TY_AC[d.type], 'e3-in ty');
      }
    } else T(svg, ox0 + bw / 2, base - 6, isNum(d.oix) ? '0' : '–', 'e3-v2');
    // the day, and which of the three stood above its normal (filled) or not (outlined)
    const ly = bB + 20;
    T(svg, cx, ly, `${dayL(d.date)}${d.expiry ? ' · expiry' : ''}`, i === n - 1 ? 'e3-day last' : 'e3-day');
    const ab = above(d), names = ['Volume', 'Delivery %', 'OI'], cw = [46, 60, 26], tw = cw.reduce((a, b) => a + b, 0) + 8;
    let x0 = cx - tw / 2;
    ab.forEach((on, j) => {
      s('rect', { x: x0, y: ly + 9, width: cw[j], height: 17, rx: 5, class: on ? 'e3-chip on' : 'e3-chip' }, svg);
      T(svg, x0 + cw[j] / 2, ly + 20.5, names[j], on ? 'e3-chipt on' : 'e3-chipt');
      x0 += cw[j] + 4;
    });
  });

  // ---- VWAP lane: its own scale, the close beside each point
  const pts = days.map((d, i) => (!d.missing && isNum(d.vwap) ? [X(i), d.vwap, d.close] : null));
  const vals = pts.filter(Boolean).flatMap((p) => [p[1], isNum(p[2]) ? p[2] : p[1]]);
  if (vals.length) {
    let lo = Math.min(...vals), hi = Math.max(...vals);
    const mid = (lo + hi) / 2, span = Math.max(hi - lo, mid * 0.006);   // a flat line stays flat, not stretched
    lo = mid - span / 2; hi = mid + span / 2;
    const Y = (p) => vB - ((p - lo) / (hi - lo || 1)) * (vB - vT);
    const run = pts.filter(Boolean);
    run.forEach((p, j) => {
      if (j === 0) return;
      const a = run[j - 1], up = p[1] >= a[1];
      const ch = 100 * (p[1] / a[1] - 1);
      s('line', { x1: a[0], y1: Y(a[1]), x2: p[0], y2: Y(p[1]), class: `e3-vw ${ch > 0.05 ? 'up' : ch < -0.05 ? 'down' : ''}` }, svg);
      const _ch = ch, mx = (a[0] + p[0]) / 2, my = (Y(a[1]) + Y(p[1])) / 2;
      T(svg, mx, my + (up ? 15 : -8), fmtP(ch, 2), `e3-ch ${ch > 0.05 ? 'up' : ch < -0.05 ? 'down' : ''}`);
    });
    run.forEach((p) => {
      if (isNum(p[2])) {
        const cy = Y(p[2]);
        s('line', { x1: p[0] + 7, x2: p[0] + 18, y1: cy, y2: cy, class: 'e3-cl' }, svg);
      }
      s('circle', { cx: p[0], cy: Y(p[1]), r: 4.5, class: 'e3-vd' }, svg);
      T(svg, p[0], Math.min(Y(p[1]), isNum(p[2]) ? Y(p[2]) : 1e9) - 11, fmtRs(p[1]), 'e3-v');
    });
  }

  // hover: the whole session under the pointer
  const hl = s('rect', { x: 0, y: vT - 24, width: slot - 12, height: H - vT + 22, rx: 10, class: 'e3-hl' }, svg);
  svg.insertBefore(hl, svg.firstChild);
  const at = (e) => { const r = svg.getBoundingClientRect(), x = ((e.clientX - r.left) / r.width) * W; return Math.max(0, Math.min(n - 1, Math.floor((x - L) / slot))); };
  svg.addEventListener('pointermove', (e) => { const i = at(e); hl.setAttribute('x', X(i) - slot / 2 + 6); hl.style.opacity = '1'; });
  svg.addEventListener('pointerleave', () => { hl.style.opacity = '0'; });
  hover(svg, (e) => {
    const d = days[at(e)];
    if (d.missing) return [dayL(d.date), [], 'No end-of-day row for this stock.'];
    return [`${dayL(d.date)}${d.expiry ? ' · expiry day' : ''}`, [
      { color: v('ink'), label: 'VWAP', value: `${fmtRs(d.vwap)}${isNum(d.vwap_chg) ? ` (${fmtP(d.vwap_chg, 2)})` : ''}` },
      { color: v('ink3'), label: 'Close', value: `${fmtRs(d.close)} · ${fmtP(d.close_vs_vwap, 2)} vs VWAP` },
      { color: mixc('ink3', 45), label: 'Traded', value: `${fmtQ(d.vol)} · ${fmtX(d.vx)} its normal ${fmtQ(d.vol_base)}` },
      { color: 'var(--dlvc)', label: 'Delivered', value: `${fmtQ(d.dq)} · ${fmtX(d.qx)} its normal ${fmtQ(d.dq_base)}` },
      { color: 'var(--dlvc)', label: 'Delivery %', value: `${isNum(d.dp) ? d.dp.toFixed(1) : '–'}% · normal ${isNum(d.dp_base) ? d.dp_base.toFixed(1) : '–'}%` },
      { color: TYPE_COLOR[d.type] || v('ink3'), label: 'Futures OI', value: `${d.doi > 0 ? '+' : ''}${fmtQ(d.doi)} (${fmtP(d.oi_pct, 2)}) · ${fmtSX(d.oix)} a normal day’s change` },
    ], [d.type ? `${d.type}: close ${fmtP(d.chg, 2)} with OI ${d.doi > 0 ? 'added' : 'cut'}.` : null,
      d.expiry ? 'Expiry day: the expiring month’s OI counts as cut today.' : null].filter(Boolean).join(' ') || null];
  });
  return svg;
}

/** The plain reading and the table of every number (the chart's table view). */
export function eodRead(e3, extra) {
  const r = e3.read || {}, days = e3.days.filter((d) => !d.missing), last = days[days.length - 1] || {};
  const tone = r.tone > 0 ? 'up' : r.tone < 0 ? 'down' : 'flat';
  const B = (t) => h('b', { text: t });
  const first = days[0] || {};
  const sent = [];
  if (isNum(r.vwap_move)) sent.push('VWAP ', B(`${r.vwap_move > 0 ? 'rose' : r.vwap_move < 0 ? 'fell' : 'held'} ${fmtP(r.vwap_move, 1)}`), ` (${fmtRs(first.vwap)} to ${fmtRs(last.vwap)}). `);
  if (isNum(r.oi_net)) sent.push('Futures OI was ', B(r.oi_added_days === r.oi_days ? 'added every session' : r.oi_cut_days === r.oi_days ? 'cut every session' : `added on ${r.oi_added_days}, cut on ${r.oi_cut_days}`),
    r.expiry_left_out ? ' (the expiry day left out)' : '', `, ${r.oi_net >= 0 ? '+' : '−'}${fmtQ(Math.abs(r.oi_net))} shares in all, `, B(fmtSX(r.oi_net_x)), ' a normal day’s change. ');
  sent.push('Volume above normal on ', B(`${r.vol_days} of ${days.length}`), ', delivery % above its normal on ', B(`${r.del_days} of ${days.length}`), '.');
  const rows = [
    ['VWAP', (d) => fmtRs(d.vwap), () => ''],
    ['Close vs VWAP', (d) => fmtP(d.close_vs_vwap, 2), () => ''],
    ['Traded', (d) => fmtX(d.vx), (d) => fmtQ(d.vol_base)],
    ['Delivered', (d) => fmtX(d.qx), (d) => fmtQ(d.dq_base)],
    ['Delivery %', (d) => (isNum(d.dp) ? `${Math.round(d.dp)}%` : '–'), (d) => (isNum(d.dp_base) ? `${Math.round(d.dp_base)}%` : '–')],
    ['Futures OI', (d) => fmtSX(d.oix), (d) => fmtQ(d.doi_base)],
    ['Build-up', (d) => TY_AC[d.type] || '–', () => ''],
  ];
  const tbl = h('table', { class: 'e3-t' },
    h('thead', {}, h('tr', {}, h('th', { text: '' }), ...e3.days.map((d, i) => h('th', { class: i === e3.days.length - 1 ? 'last' : '', text: dayL(d.date).replace(/^\w+ /, '') })), h('th', { class: 'nm', text: 'Normal' }))),
    h('tbody', {}, ...rows.map(([lab, f, nf]) => h('tr', {}, h('th', { text: lab }),
      ...e3.days.map((d, i) => h('td', { class: i === e3.days.length - 1 ? 'last' : '', text: d.missing ? '–' : f(d) })),
      h('td', { class: 'nm', text: last.date ? nf(last) : '' })))));
  return h('div', { class: 'e3-r' },
    h('div', { class: `e3-hd ${tone}` }, h('i'), h('b', { text: r.headline || 'Not enough data' }),
      r.notes?.length ? h('span', { text: ` ${r.notes.join(', ')}` }) : null),
    h('p', { class: 'e3-s' }, ...sent),
    tbl,
    extra || null);
}
