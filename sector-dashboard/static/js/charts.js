// Hand-built SVG/HTML charts in the redesign's visual language. Every chart draws from explicit
// numbers handed to it; none of them reads data on its own. Colours are CSS variables, so the
// theme and the OI colour choice switch without a redraw.
import { s, h, svgEl, v, mixc, isNum, clamp, hhmm, fmtSigned, tip, hover } from './util.js';

const MONO = "'JetBrains Mono', ui-monospace, 'SF Mono', Menlo, Consolas, monospace";
export const widthOf = (el, fallback = 600) => Math.max(120, Math.floor(el.clientWidth || el.getBoundingClientRect().width || fallback));
function text(parent, x, y, str, style = {}, attrs = {}) {
  const t = s('text', { x, y, ...attrs }, parent);
  t.textContent = str;
  const st = { fill: v('ink3'), font: `500 9.5px/1 ${MONO}`, ...style };
  t.setAttribute('style', Object.entries(st).map(([k, q]) => `${k.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase())}:${q}`).join(';'));
  return t;
}
const P = (pts) => pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join('');

/** Split a polyline at a reference y into the parts above (pos) and below (neg). Gaps (null) break runs. */
export function splitAtRef(pts, y0) {
  const pos = [], neg = [];
  let cur = null, sign = 0;
  const push = (sg, p) => {
    if (sg !== sign || !cur) { cur = [p]; (sg > 0 ? pos : neg).push(cur); sign = sg; } else cur.push(p);
  };
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    if (!p) { cur = null; sign = 0; continue; }
    const sg = p[1] <= y0 ? 1 : -1;
    if (cur && sg !== sign && i > 0 && pts[i - 1]) {
      const q = pts[i - 1], t = (y0 - q[1]) / (p[1] - q[1]), xm = q[0] + t * (p[0] - q[0]);
      cur.push([xm, y0]);
      cur = null;
      push(sg, [xm, y0]);
    }
    push(sg, p);
  }
  return { pos, neg };
}
function areaPath(run, y0) {
  if (!run.length) return '';
  return `M${run[0][0].toFixed(1)},${y0}` + run.map((p) => `L${p[0].toFixed(1)},${p[1].toFixed(1)}`).join('') + `L${run[run.length - 1][0].toFixed(1)},${y0}Z`;
}
/** Area and line around a reference: up colour above, down colour below. */
function signedSeries(g, pts, y0, o = {}) {
  const { pos, neg } = splitAtRef(pts, y0);
  const upC = o.up || v('up'), dnC = o.down || v('down');
  for (const r of pos) s('path', { d: areaPath(r, y0), style: `fill:${mixc(upC, o.fillPct ?? 22)};stroke:none` }, g);
  for (const r of neg) s('path', { d: areaPath(r, y0), style: `fill:${mixc(dnC, o.fillPct ?? 22)};stroke:none` }, g);
  for (const r of pos) if (r.length > 1) s('path', { d: P(r), style: `fill:none;stroke:${upC};stroke-width:${o.width || 1.8};stroke-linejoin:round;stroke-linecap:round` }, g);
  for (const r of neg) if (r.length > 1) s('path', { d: P(r), style: `fill:none;stroke:${dnC};stroke-width:${o.width || 1.8};stroke-linejoin:round;stroke-linecap:round` }, g);
}
function lineOf(g, pts, color, width = 1.6, extra = '') {
  let run = [];
  const flush = () => { if (run.length > 1) s('path', { d: P(run), style: `fill:none;stroke:${color};stroke-width:${width};stroke-linejoin:round;stroke-linecap:round;${extra}` }, g); run = []; };
  for (const p of pts) { if (!p) flush(); else run.push(p); }
  flush();
}
const lastPt = (pts) => { for (let i = pts.length - 1; i >= 0; i--) if (pts[i]) return pts[i]; return null; };
export function niceStep(span, count = 3) {
  const raw = span / Math.max(1, count), mag = 10 ** Math.floor(Math.log10(raw || 1));
  const opts = [1, 2, 2.5, 5, 10].map((m) => m * mag);
  return opts.reduce((b, q) => (Math.abs(q - raw) < Math.abs(b - raw) ? q : b), opts[0]);
}
const hourTicks = (open, close) => { const out = []; for (let m = Math.ceil((open + 1) / 60) * 60; m < close; m += 60) out.push(m); return out; };

// ---------------------------------------------------------------- header timeline
/**
 * The scan rail. One dot per uploaded scan on the session axis, one tick per candle close at the scan's
 * timeframe (a tick with no dot = a candle no scan read). The axis is solid up to the scan in view; scans after
 * it sit in a faint band with hollow dots, because nothing after the scan in view is used. When looking back,
 * the latest scan keeps a ring and its time. Above the axis: share of names up per scan (dashed line = 50%).
 */
export function timeline(el, o) {
  const W = widthOf(el, 800), H = 58, L = 10, R = 10, AX = 36, MID = 14;
  const X = (m) => L + ((m - o.open) / (o.close - o.open)) * (W - L - R);
  const n = o.scans.length, sel = Math.min(o.asof, n - 1), last = n - 1, behind = sel < last;
  const svg = svgEl(W, H, { class: 'tl-svg', 'aria-hidden': 'true' });
  const xs = X(o.scans[sel].minute), xl = X(o.scans[last].minute);
  if (behind) s('rect', { x: xs, y: 0, width: Math.max(0, xl - xs + 6), height: AX + 7, rx: 4, style: `fill:${mixc(v('ink'), 5)}` }, svg);
  // share of names up, one point per scan
  s('line', { x1: L, y1: MID, x2: W - R, y2: MID, style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 3` }, svg);
  const Y = (p) => clamp(MID - (p - 50) * 0.24, 2, 26);
  const pts = o.scans.map((x) => (isNum(x.share) ? [X(x.minute), Y(x.share)] : null));
  const past = pts.map((p, i) => (i <= sel ? p : null)), fut = pts.map((p, i) => (i >= sel ? p : null));
  const g1 = s('g', {}, svg), g2 = s('g', { style: 'opacity:.3' }, svg);
  signedSeries(g1, past, MID, { width: 0.001, fillPct: 24 });
  lineOf(g1, past, v('ink2'), 1.25, 'opacity:.85');
  signedSeries(g2, fut, MID, { width: 0.001, fillPct: 24 });
  lineOf(g2, fut, v('ink2'), 1.25);
  // the axis: thin for the whole session, solid up to the scan in view
  s('line', { x1: L, y1: AX, x2: W - R, y2: AX, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  s('line', { x1: X(o.open), y1: AX, x2: xs, y2: AX, style: `stroke:${v('ink3')};stroke-width:2;stroke-linecap:round` }, svg);
  if (o.tf > 0) for (let m = o.open + o.tf; m <= o.close + 1e-9; m += o.tf) s('line', { x1: X(m), y1: AX - 3, x2: X(m), y2: AX + 3, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  if (isNum(o.nowMinute) && o.nowMinute > o.open && o.nowMinute < o.close) {
    const xn = X(o.nowMinute);
    s('line', { x1: xn, y1: AX - 8, x2: xn, y2: AX + 8, style: `stroke:${v('ink3')};stroke-width:1;stroke-dasharray:2 2` }, svg);
  }
  o.scans.forEach((x, i) => {
    if (i === sel) return;
    const cx = X(x.minute);
    if (i < sel) s('circle', { cx, cy: AX, r: 2.4, style: `fill:${v('ink2')}` }, svg);
    else if (i === last) s('circle', { cx, cy: AX, r: 3.6, style: `fill:${v('sunk')};stroke:${v('ink')};stroke-width:1.5` }, svg);
    else s('circle', { cx, cy: AX, r: 2.2, style: `fill:${v('sunk')};stroke:${v('ink3')};stroke-width:1` }, svg);
  });
  s('line', { x1: xs, y1: 2, x2: xs, y2: AX, style: `stroke:${v('ink')};stroke-width:1.4` }, svg);
  s('circle', { cx: xs, cy: AX, r: 5.4, style: `fill:${v('ink')};stroke:${v('sunk')};stroke-width:2` }, svg);
  // labels: hours, the scan in view as a pill, and the latest scan's time when looking back
  const pw = 42, px = clamp(xs - pw / 2, 0, W - pw), keep = [[px - 6, px + pw + 6]];
  let lx = null;
  if (behind && xl - (px + pw) > 34) { lx = xl; keep.push([xl - 22, xl + 22]); }
  for (const m of hourTicks(o.open, o.close)) { const x = X(m); if (!keep.some(([a, b]) => x > a - 14 && x < b + 14)) text(svg, x, 53, hhmm(m), { textAnchor: 'middle' }); }
  s('rect', { x: px, y: 43, width: pw, height: 15, rx: 7.5, style: `fill:${v('ink')}` }, svg);
  text(svg, px + pw / 2, 53.6, o.scans[sel].time, { textAnchor: 'middle', fill: v('sunk'), font: `600 10px/1 ${MONO}` });
  if (lx !== null) text(svg, clamp(lx, 20, W - 20), 53, o.scans[last].time, { textAnchor: 'middle', fill: v('ink'), font: `600 10px/1 ${MONO}` });
  el.replaceChildren(svg);
  el.tabIndex = 0;
  el.setAttribute('role', 'slider');
  el.setAttribute('aria-label', 'Scan in view (left and right arrows step, Home and End jump)');
  el.setAttribute('aria-valuemin', '1');
  el.setAttribute('aria-valuemax', String(n));
  el.setAttribute('aria-valuenow', String(sel + 1));
  el.setAttribute('aria-valuetext', `${o.scans[sel].time}, scan ${sel + 1} of ${n}${behind ? `, latest is ${o.scans[last].time}` : ', the latest scan'}`);
  const pick = (ev) => {
    const r = svg.getBoundingClientRect(), mx = ev.clientX - r.left;
    let best = 0, bd = 1e9;
    o.scans.forEach((x, i) => { const d = Math.abs(X(x.minute) - mx); if (d < bd) { bd = d; best = i; } });
    return best;
  };
  let dragging = false;
  svg.addEventListener('pointerdown', (ev) => { dragging = true; svg.setPointerCapture(ev.pointerId); const i = pick(ev); if (i !== o.asof) o.onPick(i); });
  svg.addEventListener('pointermove', (ev) => {
    const i = pick(ev), x = o.scans[i];
    if (x) tip.show(ev, `${x.time}${i === last ? ' · latest scan' : ''}${i === sel ? ' · in view' : ''}`, [{ label: x.label, value: '' }]);
    if (dragging && i !== o.asof) o.onPick(i);
  });
  const end = () => { dragging = false; };
  svg.addEventListener('pointerup', end); svg.addEventListener('pointercancel', end);
  svg.addEventListener('pointerleave', () => tip.hide());
}

// ---------------------------------------------------------------- the session (three panels, one time axis)
export function sessionChart(el, o) {
  const W = Math.max(560, widthOf(el, 860)), ml = 40, mr = 116;
  const X = (m) => ml + ((m - o.open) / (o.close - o.open)) * (W - ml - mr);
  const n = o.xs.length;
  const hasIdx = o.indices.some((ix) => ix.values.some(isNum));
  const P1 = { top: 26, h: 148 }, cap2 = P1.top + P1.h + 34, P2 = { top: cap2 + 12, h: hasIdx ? 88 : 0 };
  const cap3 = hasIdx ? P2.top + P2.h + 34 : cap2, P3 = { top: cap3 + 16, h: 116 }, H = P3.top + P3.h + 26;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'The session: share of names up, index return and last-candle breadth' });
  const cap = (y, str) => text(svg, ml, y, str, { font: `600 9.5px/1 Inter, sans-serif`, letterSpacing: '0.09em', fill: v('ink3') });
  // panel 1: share of names up
  cap(12, 'SHARE OF NAMES UP');
  const Y1 = (p) => P1.top + (1 - p / 100) * P1.h;
  for (const t of [25, 50, 75]) {
    s('line', { x1: ml, y1: Y1(t), x2: W - mr, y2: Y1(t), style: `stroke:${t === 50 ? v('line2') : v('grid')};stroke-width:1;${t === 50 ? 'stroke-dasharray:3 3' : ''}` }, svg);
    text(svg, ml - 8, Y1(t) + 3, `${t}%`, { textAnchor: 'end' });
  }
  const p1 = o.share.map((p, i) => (isNum(p) ? [X(o.xs[i]), Y1(p)] : null));
  signedSeries(svg, p1, Y1(50), { width: 2, fillPct: 20 });
  const valid = o.share.map((p, i) => [p, i]).filter((q) => isNum(q[0]));
  if (valid.length > 1) {
    const hi = valid.reduce((b, q) => (q[0] > b[0] ? q : b)), lo = valid.reduce((b, q) => (q[0] < b[0] ? q : b));
    const ann = (q, label, above) => {
      const [x, y] = p1[q[1]];
      s('circle', { cx: x, cy: y, r: 3, style: `fill:${v('surface')};stroke:${v('ink')};stroke-width:1.5` }, svg);
      const ty = above ? y - 10 : y + 18, anchor = x < ml + 90 ? 'start' : x > W - mr - 120 ? 'end' : 'middle';
      const t = text(svg, x, ty, '', { font: '500 11px/1 Inter, sans-serif', fill: v('ink2'), textAnchor: anchor });
      const a = s('tspan', {}, t); a.textContent = `${label} · `;
      const b = s('tspan', { style: `font-weight:600;fill:${v('ink')}` }, t); b.textContent = `${Math.round(q[0])}%`;
      const c = s('tspan', {}, t); c.textContent = ` at ${hhmm(o.xs[q[1]])}`;
    };
    if (hi[1] !== n - 1) ann(hi, o.hiLabel || 'Session high', true);
    if (lo[1] !== n - 1 && lo[1] !== hi[1]) ann(lo, 'Session low', false);
  }
  const e1 = lastPt(p1);
  if (e1) {
    s('circle', { cx: e1[0], cy: e1[1], r: 3.6, style: `fill:${o.share[n - 1] >= 50 ? v('up') : v('down')};stroke:${v('surface')};stroke-width:1.5` }, svg);
    text(svg, e1[0] + 12, e1[1] + 2, `${Math.round(o.share[n - 1])}%`, { font: "600 17px/1 'Inter Tight', Inter, sans-serif", fill: v('ink') });
    text(svg, e1[0] + 12, e1[1] + 16, 'up now', { font: '500 11px/1 Inter, sans-serif', fill: v('ink3') });
  }
  // panel 2: index return
  if (hasIdx) {
    cap(cap2, 'INDEX RETURN · VS PREVIOUS CLOSE');
    const all = o.indices.flatMap((ix) => ix.values.filter(isNum));
    const m = Math.max(0.5, ...all.map(Math.abs)) * 1.12, step = niceStep(m, 1.4);
    const Y2 = (q) => P2.top + P2.h / 2 - (q / m) * (P2.h / 2);
    for (let t = -Math.floor(m / step) * step; t <= m + 1e-9; t += step) {
      s('line', { x1: ml, y1: Y2(t), x2: W - mr, y2: Y2(t), style: `stroke:${Math.abs(t) < 1e-9 ? v('line2') : v('grid')};stroke-width:1` }, svg);
      text(svg, ml - 8, Y2(t) + 3, Math.abs(t) < 1e-9 ? '0%' : fmtSigned(t, step < 1 ? 1 : 0, '%').replace('.0%', '%'), { textAnchor: 'end' });
    }
    const ends = [];
    o.indices.forEach((ix, k) => {
      const pts = ix.values.map((q, i) => (isNum(q) ? [X(o.xs[i]), Y2(q)] : null));
      lineOf(svg, pts, k ? v('ink3') : v('ink'), k ? 1.5 : 1.9);
      const e = lastPt(pts);
      if (e) { s('circle', { cx: e[0], cy: e[1], r: 2.6, style: `fill:${k ? v('ink3') : v('ink')}` }, svg); ends.push({ y: e[1], x: e[0], ix, last: ix.values.filter(isNum).slice(-1)[0], k }); }
    });
    ends.sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14;
    for (const e of ends) {
      const t = text(svg, e.x + 12, e.y + 3.5, '', { font: '500 10.5px/1 Inter, sans-serif', fill: v('ink2') });
      const a = s('tspan', {}, t); a.textContent = `${e.ix.name} `;
      const b = s('tspan', { style: `font-weight:600;fill:${v('ink')}` }, t); b.textContent = fmtSigned(e.last, 2, '%');
    }
  }
  // panel 3: last-candle breadth, up above the line and down below
  cap(cap3, 'LAST-CANDLE BREADTH · UP VS DOWN');
  const mid = P3.top + P3.h / 2, maxN = Math.max(1, ...o.n.filter(isNum));
  const Y3 = (k) => (k / maxN) * (P3.h / 2);
  s('line', { x1: ml, y1: mid, x2: W - mr, y2: mid, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  text(svg, ml - 8, P3.top + 3, String(maxN), { textAnchor: 'end' });
  text(svg, ml - 8, P3.top + P3.h + 3, String(maxN), { textAnchor: 'end' });
  const slot = (W - ml - mr) / Math.max(1, (o.close - o.open) / o.tf), bw = clamp(slot * 0.58, 3, 16);
  const bars = [];
  for (let i = 0; i < n; i++) {
    const u = o.iup[i], d = o.idown[i];
    if (!isNum(u) || !isNum(d)) continue;
    const x = X(o.xs[i]) - bw / 2, upMaj = u >= d;
    const r = Math.min(3, bw / 2);
    if (u) s('path', { d: roundTop(x, mid - Y3(u), bw, Y3(u), r), style: `fill:${upMaj ? v('up') : mixc('up', 34, v('surface'))}` }, svg);
    if (d) s('path', { d: roundBottom(x, mid, bw, Y3(d), r), style: `fill:${!upMaj ? v('down') : mixc('down', 34, v('surface'))}` }, svg);
    bars.push({ i, x: X(o.xs[i]), u, d });
  }
  const lb = bars[bars.length - 1];
  if (lb && lb.i === n - 1) {
    const t1 = text(svg, lb.x + bw / 2 + 8, mid - Y3(lb.u) + 9, '', { font: '500 11px/1 Inter, sans-serif', fill: v('ink3') });
    const a = s('tspan', { style: `font-weight:600;fill:${v('ink')}` }, t1); a.textContent = String(lb.u);
    const b = s('tspan', {}, t1); b.textContent = ' up';
    const t2 = text(svg, lb.x + bw / 2 + 8, mid + Y3(lb.d), '', { font: '500 11px/1 Inter, sans-serif', fill: v('ink3') });
    const c = s('tspan', { style: `font-weight:600;fill:${v('ink')}` }, t2); c.textContent = String(lb.d);
    const d2 = s('tspan', {}, t2); d2.textContent = ' down';
  }
  if (o.streak && Math.abs(o.streak) >= 2 && bars.length >= 2) {
    const k = Math.abs(o.streak), run = bars.slice(-k);
    const x0 = run[0].x - bw / 2, x1 = run[run.length - 1].x + bw / 2;
    const top = o.streak > 0 ? mid - Math.max(...run.map((b) => Y3(b.u))) - 10 : mid + Math.max(...run.map((b) => Y3(b.d))) + 10;
    const dir = o.streak > 0 ? 1 : -1;
    s('path', { d: `M${x0},${top + 5 * dir}V${top}H${x1}V${top + 5 * dir}`, style: `fill:none;stroke:${v('ink3')};stroke-width:1` }, svg);
    text(svg, x1, top - (dir > 0 ? 6 : -14), `${k} candles in a row with more names ${o.streak > 0 ? 'rising' : 'falling'}`, { font: '500 10.5px/1 Inter, sans-serif', fill: v('ink2'), textAnchor: 'end' });
  }
  for (const m of hourTicks(o.open, o.close)) text(svg, X(m), H - 6, hhmm(m), { textAnchor: 'middle' });
  // cursor at the viewed scan, then hover bands
  if (n) s('line', { x1: X(o.xs[n - 1]), y1: P1.top - 6, x2: X(o.xs[n - 1]), y2: P3.top + P3.h + 4, style: `stroke:${v('ink3')};stroke-width:1;opacity:.7` }, svg);
  const hl = s('rect', { x: 0, y: P1.top - 6, width: bw + 8, height: P3.top + P3.h - P1.top + 10, rx: 4, style: `fill:${v('ink')};opacity:0;pointer-events:none` }, svg);
  for (let i = 0; i < n; i++) {
    const x = X(o.xs[i]), half = Math.max(6, slot / 2);
    const hit = s('rect', { x: x - half, y: P1.top - 6, width: half * 2, height: P3.top + P3.h - P1.top + 10, style: 'fill:transparent;cursor:pointer' }, svg);
    hit.addEventListener('pointermove', (ev) => { hl.setAttribute('x', x - (bw + 8) / 2); hl.style.opacity = '0.06'; const [t, r, nn] = o.tip(i); tip.show(ev, t, r, nn); });
    hit.addEventListener('pointerleave', () => { hl.style.opacity = '0'; tip.hide(); });
    hit.addEventListener('click', () => o.onPick(i));
  }
  el.replaceChildren(svg);
}
function roundTop(x, y, w, hgt, r) { r = Math.min(r, hgt); return `M${x},${y + hgt}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt}Z`; }
function roundBottom(x, y, w, hgt, r) { r = Math.min(r, hgt); return `M${x},${y}H${x + w}V${y + hgt - r}Q${x + w},${y + hgt} ${x + w - r},${y + hgt}H${x + r}Q${x},${y + hgt} ${x},${y + hgt - r}Z`; }

// ---------------------------------------------------------------- small sparklines
/** kind: 'share' (area around 50), 'line' (one colour, optional ref), 'cols' (up/down columns), 'zero' (area around 0) */
export function spark(o) {
  const W = o.w || 132, H = o.h || 30, pad = 2;
  const svg = svgEl(W, H, { class: 'spark', role: 'img', 'aria-label': o.label || '' });
  svg.style.overflow = 'visible';
  const vals = o.values || [], n = o.slots || vals.length;
  const X = (i) => pad + (n <= 1 ? 0 : (i / (n - 1)) * (W - pad * 2));
  if (o.kind === 'cols') {
    const m = Math.max(1, ...vals.flatMap((q) => (q ? [q[0], q[1]] : [0])));
    const bw = Math.max(1.5, ((W - pad * 2) / Math.max(1, n)) * 0.62);
    vals.forEach((q, i) => {
      if (!q) return;
      const x = X(i) - bw / 2, mid = H / 2, upMaj = q[0] >= q[1];
      s('rect', { x, y: mid - (q[0] / m) * (H / 2 - 1), width: bw, height: (q[0] / m) * (H / 2 - 1), style: `fill:${upMaj ? v('up') : mixc('up', 35, v('surface'))}` }, svg);
      s('rect', { x, y: mid + 0.5, width: bw, height: (q[1] / m) * (H / 2 - 1), style: `fill:${!upMaj ? v('down') : mixc('down', 35, v('surface'))}` }, svg);
    });
    return svg;
  }
  const num = vals.filter(isNum);
  if (!num.length) return svg;
  let lo, hi;
  if (o.domain) [lo, hi] = o.domain;
  else {
    lo = Math.min(...num, ...(isNum(o.ref) ? [o.ref] : [])); hi = Math.max(...num, ...(isNum(o.ref) ? [o.ref] : []));
    const sp = Math.max(hi - lo, o.minSpan || 0.0001), c = (hi + lo) / 2; lo = c - sp / 2 - sp * 0.08; hi = c + sp / 2 + sp * 0.08;
  }
  const Y = (q) => pad + (1 - (q - lo) / (hi - lo || 1)) * (H - pad * 2);
  const pts = vals.map((q, i) => (isNum(q) ? [X(i), Y(q)] : null));
  if (o.kind === 'share' || o.kind === 'zero') {
    const y0 = Y(o.kind === 'share' ? 50 : 0);
    s('line', { x1: pad, y1: y0, x2: W - pad, y2: y0, style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 2` }, svg);
    signedSeries(svg, pts, y0, { width: o.width || 1.5, fillPct: 22, up: o.up, down: o.down });
  } else {
    if (isNum(o.ref)) s('line', { x1: pad, y1: Y(o.ref), x2: W - pad, y2: Y(o.ref), style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 2` }, svg);
    if (o.area) {
      const base = Y(o.domain ? lo : lo);
      const run = pts.filter(Boolean);
      if (run.length > 1) s('path', { d: areaPath(run, base), style: `fill:${mixc(o.color, 16)}` }, svg);
    }
    lineOf(svg, pts, o.color || v('ink2'), o.width || 1.5);
  }
  const e = lastPt(pts);
  if (e && o.dot !== false) s('circle', { cx: e[0], cy: e[1], r: 2.2, style: `fill:${o.kind === 'share' || o.kind === 'zero' ? (e[1] <= Y(o.kind === 'share' ? 50 : 0) ? v('up') : v('down')) : o.color || v('ink2')}` }, svg);
  return svg;
}

// ---------------------------------------------------------------- 100% stacked area through the day
export function stack100(el, o) {
  const W = widthOf(el, 380), H = o.height || 92, ml = 30, mb = 16, mt = 4;
  const X = (m) => ml + ((m - o.open) / (o.close - o.open)) * (W - ml - 6);
  const svg = svgEl(W, H + mb);
  const Y = (p) => mt + (1 - p) * (H - mt);
  for (const [p, lab] of [[1, '100%'], [0.5, '50%'], [0, '0%']]) text(svg, ml - 6, Y(p) + 3, lab, { textAnchor: 'end', font: `500 8.5px/1 ${MONO}` });
  const n = o.xs.length;
  const acc = new Array(n).fill(0);
  o.layers.forEach((L) => {
    const lower = acc.slice(), upper = acc.map((a, i) => a + (o.totals[i] ? (L.values[i] || 0) / o.totals[i] : 0));
    const top = upper.map((q, i) => [X(o.xs[i]), Y(q)]), bot = lower.map((q, i) => [X(o.xs[i]), Y(q)]).reverse();
    if (n > 1) s('path', { d: P(top) + bot.map((p) => `L${p[0].toFixed(1)},${p[1].toFixed(1)}`).join('') + 'Z', style: `fill:${L.color};stroke:${v('surface')};stroke-width:1.1;stroke-linejoin:round` }, svg);
    upper.forEach((q, i) => { acc[i] = q; });
  });
  for (const m of hourTicks(o.open, o.close).filter((x) => x % 120 === 0)) text(svg, X(m), H + mb - 3, hhmm(m), { textAnchor: 'middle', font: `500 8.5px/1 ${MONO}` });
  const step = (W - ml) / Math.max(1, n);
  for (let i = 0; i < n; i++) {
    const r = s('rect', { x: X(o.xs[i]) - step / 2, y: 0, width: step, height: H, style: 'fill:transparent' }, svg);
    hover(r, () => o.tip(i));
  }
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- up/down columns per candle
export function divCols(el, o) {
  const W = widthOf(el, 380), H = o.height || 96, ml = 30, mb = 16;
  const X = (m) => ml + 6 + ((m - o.open) / (o.close - o.open)) * (W - ml - 12);
  const svg = svgEl(W, H + mb), mid = H / 2;
  const m = Math.max(1, o.max || Math.max(...o.up.filter(isNum), ...o.down.filter(isNum), 1));
  s('line', { x1: ml, y1: mid, x2: W - 4, y2: mid, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  text(svg, ml - 6, 10, String(m), { textAnchor: 'end', font: `500 8.5px/1 ${MONO}` });
  text(svg, ml - 6, H - 2, String(m), { textAnchor: 'end', font: `500 8.5px/1 ${MONO}` });
  const slot = (W - ml - 12) / Math.max(1, (o.close - o.open) / o.tf), bw = clamp(slot * 0.55, 2, 10);
  o.xs.forEach((xm, i) => {
    const u = o.up[i], d = o.down[i], x = X(xm) - bw / 2;
    if (isNum(u) && u > 0) s('path', { d: roundTop(x, mid - 1 - (u / m) * (mid - 4), bw, (u / m) * (mid - 4), 2), style: `fill:${o.upColor}` }, svg);
    if (isNum(d) && d > 0) s('path', { d: roundBottom(x, mid + 1, bw, (d / m) * (mid - 4), 2), style: `fill:${o.downColor}` }, svg);
    const r = s('rect', { x: X(xm) - slot / 2, y: 0, width: slot, height: H, style: 'fill:transparent' }, svg);
    if (o.tip) hover(r, () => o.tip(i));
  });
  for (const mm of hourTicks(o.open, o.close).filter((x) => x % 120 === 0)) text(svg, X(mm), H + mb - 3, hhmm(mm), { textAnchor: 'middle', font: `500 8.5px/1 ${MONO}` });
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- small line chart with axes (cards, stock detail)
export function miniLine(el, o) {
  const W = widthOf(el, 300), H = o.height || 70, ml = o.ml ?? 30, mb = o.noX ? 4 : 16, mt = 4, mr = 6;
  const X = (m) => ml + ((m - o.open) / (o.close - o.open)) * (W - ml - mr);
  const svg = svgEl(W, H);
  const all = [...o.values, ...(o.ghost || []), ...(isNum(o.ref) ? [o.ref] : [])].filter(isNum);
  if (!all.length) { el.replaceChildren(svg); return; }
  let lo = Math.min(...all), hi = Math.max(...all);
  const span = Math.max(hi - lo, o.minSpan || 0.5);
  const c = (hi + lo) / 2; lo = c - span / 2 - span * 0.1; hi = c + span / 2 + span * 0.1;
  const Y = (q) => mt + (1 - (q - lo) / (hi - lo)) * (H - mt - mb);
  const step = niceStep(hi - lo, 2);
  const ticks = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) ticks.push(Number(t.toFixed(6)));
  for (const t of ticks) {
    const isRef = isNum(o.ref) && Math.abs(t - o.ref) < 1e-9;
    if (!isRef) s('line', { x1: ml, y1: Y(t), x2: W - mr, y2: Y(t), style: `stroke:${v('grid')};stroke-width:1` }, svg);
    text(svg, ml - 6, Y(t) + 3, o.tickFmt ? o.tickFmt(t) : String(t), { textAnchor: 'end', font: `500 8.5px/1 ${MONO}` });
  }
  if (isNum(o.ref) && o.ref >= lo && o.ref <= hi) s('line', { x1: ml, y1: Y(o.ref), x2: W - mr, y2: Y(o.ref), style: `stroke:${v('line2')};stroke-width:1` }, svg);
  if (o.ghost) lineOf(svg, o.ghost.map((q, i) => (isNum(q) ? [X(o.xs[i]), Y(q)] : null)), v('ink3'), 1.2, 'opacity:.9');
  const pts = o.values.map((q, i) => (isNum(q) ? [X(o.xs[i]), Y(q)] : null));
  if (o.signed) signedSeries(svg, pts, Y(o.ref ?? 0), { width: 1.7, fillPct: 16, up: o.up, down: o.down });
  else {
    if (o.area) { const run = pts.filter(Boolean); if (run.length > 1) s('path', { d: areaPath(run, Y(Math.max(lo, Math.min(hi, o.ref ?? lo)))), style: `fill:${mixc(o.color, 14)}` }, svg); }
    lineOf(svg, pts, o.color || v('ink2'), 1.6);
  }
  const e = lastPt(pts);
  if (e) {
    const lv = o.values.filter(isNum).slice(-1)[0];
    s('circle', { cx: e[0], cy: e[1], r: 2.4, style: `fill:${o.signed ? (lv >= (o.ref ?? 0) ? o.up || v('up') : o.down || v('down')) : o.color || v('ink2')}` }, svg);
  }
  if (!o.noX) for (const m of hourTicks(o.open, o.close).filter((x) => x % 120 === 0)) text(svg, X(m), H - 3, hhmm(m), { textAnchor: 'middle', font: `500 8.5px/1 ${MONO}` });
  if (o.tip) {
    const step2 = (W - ml - mr) / Math.max(1, o.xs.length);
    o.xs.forEach((xm, i) => { const r = s('rect', { x: X(xm) - step2 / 2, y: 0, width: step2, height: H, style: 'fill:transparent' }, svg); hover(r, () => o.tip(i)); });
  }
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- dot strip for "Where the breadth is"
/** One square per stock: down names left of the line, up names right; shade by size of move; ring if beyond yesterday's range. */
export function dotStrip(o) {
  const pitch = 11, sq = 9, W = o.width, H = 20, cx = o.center;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': o.label });
  s('line', { x1: cx, y1: 1, x2: cx, y2: H - 1, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  const shade = (p, hue) => { const a = Math.abs(p), st = o.steps; const k = a < st[0] ? 32 : a < st[1] ? 54 : a < st[2] ? 76 : 100; return k === 100 ? v(hue) : mixc(hue, k, v('surface')); };
  const draw = (list, dir, hue) => {
    list.forEach((m, i) => {
      const x = dir > 0 ? cx + 4 + i * pitch : cx - 4 - sq - i * pitch;
      const r = s('rect', { x, y: (H - sq) / 2, width: sq, height: sq, rx: 2, style: `fill:${shade(m.p, hue)};${m.beyond ? `stroke:${v('ink')};stroke-width:1.2` : ''};cursor:pointer` }, svg);
      hover(r, () => [m.sym, [{ color: v(hue), label: 'Price %', value: fmtSigned(m.p, 2, '%') }, m.beyond ? { label: dir > 0 ? 'above PD high' : 'at or below PD low', value: 'yes' } : null]]);
      if (o.onPick) r.addEventListener('click', (ev) => { ev.stopPropagation(); ev.preventDefault(); o.onPick(m.sym); });
    });
    if (list.length) text(svg, dir > 0 ? cx + 4 + list.length * pitch + 3 : cx - 4 - list.length * pitch - 3, H / 2 + 3.5, String(list.length), { textAnchor: dir > 0 ? 'start' : 'end', font: '500 10.5px/1 Inter, sans-serif', fill: v('ink2') });
  };
  draw(o.down, -1, 'down');
  draw(o.up, 1, 'up');
  return svg;
}

// ---------------------------------------------------------------- OI by sector: this candle (blocks) and since the open (bars)
export function oiSectorChart(el, o) {
  const cols = o.cols, n = cols.length;
  const W = Math.max(n * 58 + 90, widthOf(el, 1200)), ml = 84;
  const cw = (W - ml) / Math.max(1, n), bwk = Math.min(62, cw - 6);
  const maxStack = 6, bh = 19, gap = 4;
  const upRows = Math.min(maxStack, Math.max(1, ...cols.map((c) => c.added.length)));
  const dnRows = Math.min(maxStack, Math.max(1, ...cols.map((c) => c.reduced.length)));
  const top0 = 22, axis = top0 + upRows * (bh + gap) + 4, blocksEnd = axis + 4 + dnRows * (bh + gap);
  const codeY = blocksEnd + 10, codeH = 36, cap2 = codeY + codeH + 30;
  const barTop = cap2 + 26, barH = 150, barMid = barTop + barH / 2, netY = barTop + barH + 30;
  const H = netY + 12;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Unusual OI additions and reductions by sector' });
  const cap = (y, a, b) => { const t = text(svg, 0, y, '', { font: '600 10.5px/1 Inter, sans-serif', fill: v('ink') }); const s1 = s('tspan', { style: 'letter-spacing:.08em' }, t); s1.textContent = a; const s2 = s('tspan', { style: `font-weight:400;fill:${v('ink3')}` }, t); s2.textContent = b; };
  cap(10, 'THIS CANDLE', o.thisCaption);
  text(svg, ml - 12, axis - 26, 'Added ▲', { font: '500 11.5px/1 Inter, sans-serif', fill: v('ink2'), textAnchor: 'end' });
  text(svg, ml - 12, axis + 30, 'Reduced ▼', { font: '500 11.5px/1 Inter, sans-serif', fill: v('ink2'), textAnchor: 'end' });
  s('line', { x1: ml, y1: axis, x2: W, y2: axis, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  const block = (x, y, sym, color, c) => {
    const g = s('g', { style: 'cursor:pointer' }, svg);
    s('rect', { x, y, width: bwk, height: bh, rx: 3, style: `fill:${color}` }, g);
    const t = text(g, x + bwk / 2, y + 13, sym.length > 10 ? sym.slice(0, 10) : sym, { font: `600 8.5px/1 ${MONO}`, fill: v('onstrong'), textAnchor: 'middle' });
    t.setAttribute('textLength', Math.min(bwk - 6, sym.length * 5.6).toFixed(0)); t.setAttribute('lengthAdjust', 'spacingAndGlyphs');
    hover(g, () => [sym, [{ color, label: color === v('oiadd') ? 'unusual OI addition' : 'unusual OI reduction', value: c.code }]]);
    if (o.onStock) g.addEventListener('click', () => o.onStock(sym));
  };
  cols.forEach((c, i) => {
    const x = ml + i * cw + (cw - bwk) / 2, g = s('g', { style: c.thin ? 'opacity:.45' : '' }, svg);
    if (!c.added.length && !c.reduced.length) s('circle', { cx: ml + i * cw + cw / 2, cy: axis, r: 1.6, style: `fill:${v('ink3')}` }, g);
    const showA = c.added.length > upRows ? c.added.slice(0, upRows - 1) : c.added;
    showA.forEach((sym, k) => block(x, axis - 4 - (k + 1) * (bh + gap) + gap, sym, v('oiadd'), c));
    if (c.added.length > upRows) text(svg, x + bwk / 2, axis - 4 - upRows * (bh + gap) + gap + 13, `+${c.added.length - upRows + 1} more`, { textAnchor: 'middle', font: '500 10px/1 Inter, sans-serif' });
    const showR = c.reduced.length > dnRows ? c.reduced.slice(0, dnRows - 1) : c.reduced;
    showR.forEach((sym, k) => block(x, axis + 4 + k * (bh + gap), sym, v('oired'), c));
    if (c.reduced.length > dnRows) text(svg, x + bwk / 2, axis + 4 + (dnRows - 1) * (bh + gap) + 13, `+${c.reduced.length - dnRows + 1} more`, { textAnchor: 'middle', font: '500 10px/1 Inter, sans-serif' });
  });
  // sector code band
  s('rect', { x: ml - 4, y: codeY, width: W - ml + 4, height: codeH, rx: 7, style: `fill:${v('sunk')}` }, svg);
  text(svg, 0, codeY + codeH / 2 + 3.5, 'SECTOR', { font: '600 10px/1 Inter, sans-serif', fill: v('ink3'), letterSpacing: '.08em' });
  cols.forEach((c, i) => {
    const cx = ml + i * cw + cw / 2, g = s('g', { style: `cursor:pointer;${c.thin ? 'opacity:.45' : ''}` }, svg);
    s('rect', { x: ml + i * cw, y: codeY, width: cw, height: codeH, style: 'fill:transparent' }, g);
    text(g, cx, codeY + 16, c.code, { font: `600 11.5px/1 ${MONO}`, fill: v('ink'), textAnchor: 'middle' });
    text(g, cx, codeY + 28, `${c.n} name${c.n === 1 ? '' : 's'}`, { font: '500 9.5px/1 Inter, sans-serif', fill: v('ink3'), textAnchor: 'middle' });
    hover(g, () => [c.label, [{ label: 'names', value: String(c.n) }, { color: v('oiadd'), label: 'additions this candle', value: String(c.added.length) }, { color: v('oired'), label: 'reductions this candle', value: String(c.reduced.length) }]]);
    if (o.onSector) g.addEventListener('click', () => o.onSector(c.key));
  });
  cap(cap2, 'SINCE THE OPEN', o.sinceCaption);
  const mx = Math.max(1, ...cols.map((c) => Math.max(c.addV, c.redV)));
  const st = niceStep(mx, 2), top = Math.ceil(mx / st) * st;
  const YB = (q) => (q / top) * (barH / 2);
  for (let t = 0; t <= top + 1e-9; t += st) {
    for (const sg of t ? [1, -1] : [1]) {
      s('line', { x1: ml, y1: barMid - sg * YB(t), x2: W, y2: barMid - sg * YB(t), style: `stroke:${t ? v('grid') : v('line2')};stroke-width:1` }, svg);
      text(svg, ml - 14, barMid - sg * YB(t) + 3, o.per10 ? t.toFixed(t % 1 ? 1 : 0) : String(t), { textAnchor: 'end' });
    }
  }
  const bw2 = Math.min(28, cw * 0.5);
  cols.forEach((c, i) => {
    const cx = ml + i * cw + cw / 2, g = s('g', { style: `cursor:pointer;${c.thin ? 'opacity:.45' : ''}` }, svg);
    if (c.addV > 0) s('path', { d: roundTop(cx - bw2 / 2, barMid - YB(c.addV), bw2, YB(c.addV), 3), style: `fill:${v('oiadd')}` }, g);
    if (c.redV > 0) s('path', { d: roundBottom(cx - bw2 / 2, barMid, bw2, YB(c.redV), 3), style: `fill:${v('oired')}` }, g);
    const fmtV = (q) => (o.per10 ? q.toFixed(1) : String(q));
    text(g, cx, barMid - YB(c.addV) - 6, fmtV(c.addV), { textAnchor: 'middle', font: '600 11px/1 Inter, sans-serif', fill: v('ink') });
    text(g, cx, barMid + YB(c.redV) + 15, fmtV(c.redV), { textAnchor: 'middle', font: '600 11px/1 Inter, sans-serif', fill: v('ink') });
    const net = c.add - c.red;
    const t = text(g, cx, netY, '', { textAnchor: 'middle', font: '600 11.5px/1 Inter, sans-serif', fill: v('ink') });
    const a = s('tspan', {}, t); a.textContent = net > 0 ? `+${net}` : net < 0 ? `−${-net}` : '0';
    if (net) { const b = s('tspan', { style: `fill:${net > 0 ? v('oiadd') : v('oired')};font-size:8px` }, t); b.textContent = net > 0 ? ' ▲' : ' ▼'; }
    const hit = s('rect', { x: ml + i * cw, y: barTop - 10, width: cw, height: netY - barTop + 14, style: 'fill:transparent' }, g);
    hover(hit, () => [c.label, [{ color: v('oiadd'), label: 'OI addition events since the open', value: String(c.add) }, { color: v('oired'), label: 'OI reduction events since the open', value: String(c.red) }, { label: 'net', value: String(net) }, { label: 'names', value: String(c.n) }], o.per10 ? 'Bars show events per 10 names.' : null]);
    if (o.onSector) g.addEventListener('click', () => o.onSector(c.key));
  });
  text(svg, 0, netY, 'NET', { font: '600 10px/1 Inter, sans-serif', fill: v('ink3'), letterSpacing: '.08em' });
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- conviction map (Price % vs RVOL, log scale)
export function scatter(el, o) {
  const W = widthOf(el, 760), H = o.height || 430, ml = 44, mr = 16, mt = 24, mb = 30;
  const pts = o.points.filter((p) => isNum(p.x) && isNum(p.y) && p.y > 0);
  const ext = Math.max(2, ...pts.map((p) => Math.abs(p.x)));
  const xm = Math.ceil(ext / 2) * 2;
  const ylo = 25, yhi = Math.max(400, 2 ** Math.ceil(Math.log2(Math.max(...pts.map((p) => p.y), 100))));
  const X = (q) => ml + ((clamp(q, -xm, xm) + xm) / (2 * xm)) * (W - ml - mr);
  const Y = (q) => mt + (1 - (Math.log2(clamp(q, ylo * 0.8, yhi)) - Math.log2(ylo * 0.8)) / (Math.log2(yhi) - Math.log2(ylo * 0.8))) * (H - mt - mb);
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Conviction map: every stock by Price % and RVOL' });
  const thr = o.threshold || 100;
  s('rect', { x: ml, y: mt, width: X(0) - ml, height: Y(thr) - mt, style: `fill:${mixc('down', 9)}` }, svg);
  s('rect', { x: X(0), y: mt, width: W - mr - X(0), height: Y(thr) - mt, style: `fill:${mixc('up', 9)}` }, svg);
  text(svg, X(0) - 10, mt - 8, '', { textAnchor: 'end' });
  const z1 = text(svg, X(0) - 10, mt - 9, '', { textAnchor: 'end', font: '500 10px/1 Inter, sans-serif', fill: v('ink3') });
  const z1a = s('tspan', {}, z1); z1a.textContent = `down · RVOL above ${thr} ◂ `;
  const z1b = s('tspan', { style: `font-weight:600;fill:${v('ink2')};letter-spacing:.06em` }, z1); z1b.textContent = 'BEARISH ZONE';
  const z2 = text(svg, X(0) + 10, mt - 9, '', { font: '500 10px/1 Inter, sans-serif', fill: v('ink3') });
  const z2a = s('tspan', { style: `font-weight:600;fill:${v('ink2')};letter-spacing:.06em` }, z2); z2a.textContent = 'BULLISH ZONE';
  const z2b = s('tspan', {}, z2); z2b.textContent = ` ▸ up · RVOL above ${thr}`;
  for (let t = ylo; t <= yhi; t *= 2) {
    s('line', { x1: ml, y1: Y(t), x2: W - mr, y2: Y(t), style: `stroke:${t === thr ? v('line2') : v('grid')};stroke-width:1` }, svg);
    text(svg, ml - 8, Y(t) + 3, String(t), { textAnchor: 'end' });
  }
  const st = xm > 6 ? 2 : 1;
  for (let t = -xm; t <= xm; t += st) {
    s('line', { x1: X(t), y1: mt, x2: X(t), y2: H - mb, style: `stroke:${t === 0 ? v('line2') : v('grid')};stroke-width:1` }, svg);
    text(svg, X(t), H - mb + 14, t === 0 ? '0%' : fmtSigned(t, 0, '%'), { textAnchor: 'middle' });
  }
  text(svg, ml - 2, 10, 'RVOL · LOG', { font: '600 9.5px/1 Inter, sans-serif', letterSpacing: '.08em', textAnchor: 'start' });
  text(svg, W - mr, H - 3, 'Price % vs previous close →', { font: '500 11px/1 Inter, sans-serif', fill: v('ink3'), textAnchor: 'end' });
  const order = [...pts].sort((a, b) => (a.cls === 'none' ? 0 : 1) - (b.cls === 'none' ? 0 : 1));
  const labels = [];
  for (const p of order) {
    const cx = X(p.x), cy = Y(p.y), col = p.cls === 'bull' ? v('up') : p.cls === 'bear' ? v('down') : v('ink3');
    const g = s('g', { style: 'cursor:pointer' }, svg);
    if (p.cls === 'none') s('circle', { cx, cy, r: 3.6, style: `fill:${v('surface')};stroke:${col};stroke-width:1.1;opacity:.9` }, g);
    else s('circle', { cx, cy, r: 4.2, style: `fill:${col}` }, g);
    if (p.strong) s('circle', { cx, cy, r: 7.2, style: `fill:none;stroke:${col};stroke-width:1.2` }, g);
    if (p.sel) { s('circle', { cx, cy, r: 11, style: `fill:none;stroke:${v('ink')};stroke-width:1.6` }, g); }
    s('circle', { cx, cy, r: 9, style: 'fill:transparent' }, g);
    hover(g, () => o.tip(p));
    g.addEventListener('click', () => o.onPick(p.sym));
    if (p.label || p.sel) labels.push({ p, cx, cy, col });
  }
  const boxes = [];
  labels.sort((a, b) => (b.p.sel ? 1 : 0) - (a.p.sel ? 1 : 0) || b.p.y - a.p.y);
  for (const L of labels) {
    const w = L.p.sym.length * 6.3 + 4, right = L.cx + w + 14 < W - mr;
    const x = right ? L.cx + 10 : L.cx - 10 - w, y = L.cy - 6;
    const box = [x, y, x + w, y + 12];
    if (boxes.some((b) => !(box[2] < b[0] || box[0] > b[2] || box[3] < b[1] || box[1] > b[3])) && !L.p.sel) continue;
    boxes.push(box);
    text(svg, right ? L.cx + 10 : L.cx - 10, L.cy + 3.5, L.p.sym, { textAnchor: right ? 'start' : 'end', font: `500 10px/1 ${MONO}`, fill: L.p.sel ? v('ink') : v('ink2') });
  }
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- sector participation bubbles
export function bubbles(el, o) {
  const W = widthOf(el, 760), H = o.height || 400, ml = 54, mr = 20, mt = 30, mb = 34;
  const pts = o.points.filter((p) => isNum(p.x) && isNum(p.y));
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  const xlo = Math.min(0, ...xs) - 0.2, xhi = Math.max(o.xGuide + 0.5, ...xs) + 0.3;
  const ylo = Math.min(50, ...ys) - 8, yhi = Math.max(150, ...ys) + 10;
  const X = (q) => ml + ((q - xlo) / (xhi - xlo)) * (W - ml - mr), Y = (q) => mt + (1 - (q - ylo) / (yhi - ylo)) * (H - mt - mb);
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Sector participation: median RVOL against median net OI' });
  const ys2 = niceStep(yhi - ylo, 4);
  for (let t = Math.ceil(ylo / ys2) * ys2; t <= yhi; t += ys2) {
    s('line', { x1: ml, y1: Y(t), x2: W - mr, y2: Y(t), style: `stroke:${v('grid')};stroke-width:1` }, svg);
    text(svg, ml - 10, Y(t) + 3, String(t), { textAnchor: 'end' });
  }
  const xs2 = niceStep(xhi - xlo, 5);
  for (let t = Math.ceil(xlo / xs2) * xs2; t <= xhi; t += xs2) {
    if (Math.abs(t - o.xGuide) < xs2 / 3) continue;
    s('line', { x1: X(t), y1: mt, x2: X(t), y2: H - mb, style: `stroke:${v('grid')};stroke-width:1` }, svg);
    text(svg, X(t), H - mb + 15, Math.abs(t) < 1e-9 ? '0%' : fmtSigned(t, xs2 < 1 ? 1 : 0, '%'), { textAnchor: 'middle' });
  }
  s('line', { x1: ml, y1: Y(o.yGuide), x2: W - mr, y2: Y(o.yGuide), style: `stroke:${v('ink3')};stroke-width:1;opacity:.6` }, svg);
  s('line', { x1: X(o.xGuide), y1: mt, x2: X(o.xGuide), y2: H - mb, style: `stroke:${v('ink3')};stroke-width:1;opacity:.6` }, svg);
  text(svg, X(o.xGuide), H - mb + 15, fmtSigned(o.xGuide, 1, '%'), { textAnchor: 'middle', fill: v('ink'), font: `600 9.5px/1 ${MONO}` });
  const q = (x, y, str, anchor) => text(svg, x, y, str, { font: '600 9.5px/1 Inter, sans-serif', letterSpacing: '.08em', textAnchor: anchor });
  q(ml + 14, mt + 12, 'BUSY · OI FLAT', 'start'); q(W - mr - 8, mt + 12, 'BUSY · OI BUILDING', 'end');
  q(ml + 14, H - mb - 8, 'QUIET · OI FLAT', 'start'); q(W - mr - 8, H - mb - 8, 'QUIET · OI BUILDING', 'end');
  text(svg, ml - 10, 12, 'MEDIAN RVOL', { font: '600 9.5px/1 Inter, sans-serif', letterSpacing: '.08em', textAnchor: 'start' });
  text(svg, W - mr, H - 4, 'Median net OI % →', { font: '500 11px/1 Inter, sans-serif', fill: v('ink3'), textAnchor: 'end' });
  const sorted = [...pts].sort((a, b) => b.n - a.n);
  const placed = [];
  for (const p of sorted) {
    const r = Math.max(5, Math.sqrt(p.n) * 3.3), cx = X(p.x), cy = Y(p.y);
    const col = p.tone > 0 ? v('up') : p.tone < 0 ? v('down') : v('ink3');
    const g = s('g', { style: 'cursor:pointer' }, svg);
    s('circle', { cx, cy, r, style: `fill:${mixc(col, 30)};stroke:${col};stroke-width:1.3` }, g);
    hover(g, () => o.tip(p));
    if (o.onPick) g.addEventListener('click', () => o.onPick(p.key));
    placed.push({ p, cx, cy, r });
  }
  const boxes = placed.map((b) => [b.cx - b.r, b.cy - b.r, b.cx + b.r, b.cy + b.r]);
  for (const b of placed) {
    const w = b.p.label.length * 6.1;
    const cands = [[b.cx + b.r + 5, b.cy + 4, 'start'], [b.cx - b.r - 5, b.cy + 4, 'end'], [b.cx, b.cy - b.r - 6, 'middle'], [b.cx, b.cy + b.r + 13, 'middle']];
    let chosen = null;
    for (const [x, y, a] of cands) {
      const x0 = a === 'start' ? x : a === 'end' ? x - w : x - w / 2;
      const box = [x0, y - 10, x0 + w, y + 2];
      if (x0 < ml || x0 + w > W - mr) continue;
      if (boxes.some((bb) => !(box[2] < bb[0] || box[0] > bb[2] || box[3] < bb[1] || box[1] > bb[3]))) continue;
      chosen = [x, y, a, box]; break;
    }
    if (!chosen) continue;
    boxes.push(chosen[3]);
    text(svg, chosen[0], chosen[1], b.p.label, { textAnchor: chosen[2], font: '500 11.5px/1 Inter, sans-serif', fill: v('ink2') });
  }
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- OI heat map: squarified sectors, equal tiles per stock
function squarify(items, x, y, w, hgt) {
  const total = items.reduce((p, q) => p + q.weight, 0), out = [];
  let rest = items.map((it) => ({ ...it, area: (it.weight / total) * w * hgt }));
  let rx = x, ry = y, rw = w, rh = hgt;
  const worst = (row, side) => { const sum = row.reduce((p, q) => p + q.area, 0); const mx = Math.max(...row.map((q) => q.area)), mn = Math.min(...row.map((q) => q.area)); return Math.max((side * side * mx) / (sum * sum), (sum * sum) / (side * side * mn)); };
  while (rest.length) {
    const side = Math.min(rw, rh);
    let row = [rest[0]], i = 1;
    while (i < rest.length && worst([...row, rest[i]], side) <= worst(row, side)) { row.push(rest[i]); i++; }
    const sum = row.reduce((p, q) => p + q.area, 0);
    if (rw >= rh) { const cw = sum / rh; let cy = ry; for (const q of row) { const hh = q.area / cw; out.push({ ...q, x: rx, y: cy, w: cw, h: hh }); cy += hh; } rx += cw; rw -= cw; }
    else { const ch = sum / rw; let cx = rx; for (const q of row) { const ww = q.area / ch; out.push({ ...q, x: cx, y: ry, w: ww, h: ch }); cx += ww; } ry += ch; rh -= ch; }
    rest = rest.slice(i);
  }
  return out;
}
export function treemap(el, o) {
  const W = Math.max(960, widthOf(el, 1200)), H = o.height || 660;
  const box = h('div', { class: 'tm', style: { height: H + 'px', minWidth: '960px' }, role: 'img', 'aria-label': o.label });
  const secs = squarify(o.groups.filter((g) => g.items.length).map((g) => ({ ...g, weight: g.items.length })), 0, 0, W, H);
  for (const sec of secs) {
    const pad = 3, head = 19;
    box.append(h('div', { class: 'tm-sec' + (sec.thin ? ' thin' : ''), style: { left: sec.x + pad / 2 + 'px', top: sec.y + pad / 2 + 'px', width: sec.w - pad + 'px', height: sec.h - pad + 'px' } }),
      h('div', { class: 'tm-head', title: sec.title, style: { left: sec.x + 8 + 'px', top: sec.y + 6 + 'px', width: sec.w - 16 + 'px' } }, h('b', { text: sec.code }), h('span', { text: sec.label })));
    const iw = sec.w - pad - 6, ih = sec.h - pad - head - 6, n = sec.items.length;
    // pick the column count whose tiles come closest to a 1.8 : 1 shape, wide enough for a symbol
    let cols = 1, best = 1e9;
    for (let c = 1; c <= n; c++) {
      const rws = Math.ceil(n / c), w = iw / c, hh = Math.min(52, ih / rws);
      const cost = Math.abs(Math.log(w / hh / 1.8)) + (w < 74 ? 3 : 0) + (rws * c - n) * 0.02;
      if (cost < best) { best = cost; cols = c; }
    }
    const rows = Math.ceil(n / cols), tw = iw / cols, th = Math.min(52, ih / rows);
    const showVal = th > 34, showBar = th > (showVal ? 41 : 24);
    sec.items.forEach((it, i) => {
      const c = i % cols, r = Math.floor(i / cols);
      const strong = it.t > 0.55;
      const tile = h('a', { class: 'tm-tile' + (strong ? ' strong' : ''), href: '#', title: it.title,
        style: { left: sec.x + pad / 2 + 3 + c * tw + 'px', top: sec.y + pad / 2 + head + 3 + r * th + 'px', width: tw - 3 + 'px', height: th - 3 + 'px', background: it.bg },
        onclick: (ev) => { ev.preventDefault(); o.onPick(it); } },
      h('span', { class: 'tm-sym', text: it.sym }),
      showVal ? h('span', { class: 'tm-val' }, it.line1, h('span', { class: 'o', text: it.line2 })) : null,
      it.rank ? h('span', { class: 'tm-rank', text: String(it.rank) }) : null,
      showBar ? h('span', { class: 'tm-bar' }, h('i', { style: { width: Math.round(it.bar * 100) + '%' } })) : null);
      box.append(tile);
    });
  }
  el.replaceChildren(box);
}
