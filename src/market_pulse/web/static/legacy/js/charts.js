// Hand-built SVG/HTML charts in the redesign's visual language. Every chart draws from explicit
// numbers handed to it; none of them reads data on its own. Colours are CSS variables, so the
// theme and the OI colour choice switch without a redraw.
import { s, h, svgEl, v, mixc, isNum, clamp, hhmm, fmtSigned, rawSigned, fmtPx, tip, hover } from './util.js';

const MONO = 'Rubik, Inter, sans-serif';
export const widthOf = (el, fallback = 600, minWidth = 120) => Math.max(minWidth, Math.floor(el.clientWidth || el.getBoundingClientRect().width || fallback));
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
/** One OI candle's colour: the OI hue at full strength for a big spike (at or above o.big, 200% of average by
 * default), fading smoothly towards a pale tint as the candle gets smaller against its own average. */
export const oiShade = (hue, x, big = 200) => (!isNum(x) || x <= 0 ? 'transparent' : x >= big ? v(hue) : mixc(hue, 18 + 82 * Math.pow(clamp(x / big, 0, 1), 0.9)));
const lastPt = (pts) => { for (let i = pts.length - 1; i >= 0; i--) if (pts[i]) return pts[i]; return null; };
export function niceStep(span, count = 3) {
  const raw = span / Math.max(1, count), mag = 10 ** Math.floor(Math.log10(raw || 1));
  const opts = [1, 2, 2.5, 5, 10].map((m) => m * mag);
  return opts.reduce((b, q) => (Math.abs(q - raw) < Math.abs(b - raw) ? q : b), opts[0]);
}
// whole hours across a full session; quarter or half hours when the axis is zoomed in to a short span
const hourTicks = (open, close) => { const span = close - open, st = span <= 120 ? 15 : span <= 240 ? 30 : 60, out = []; for (let m = Math.ceil((open + 1) / st) * st; m < close; m += st) out.push(m); return out; };

// ---------------------------------------------------------------- header timeline
/**
 * The scan rail. One dot per uploaded scan on the session axis, one tick per candle close at the scan's
 * timeframe (a tick with no dot = a candle no scan read). The axis is solid up to the scan in view; scans after
 * it sit in a faint band with hollow dots, because nothing after the scan in view is used. When looking back,
 * the latest scan keeps a ring and its time. Above the axis: share of names up per scan (dashed line = 50%).
 */
export function timeline(el, o) {
  // A rail of scan nodes, evenly spaced in scan order: solid up to the scan in view, faded after it.
  // A dashed segment marks a gap where candles were not uploaded. Labels: every scan when there is room,
  // otherwise whole hours, with the scan in view as a pill.
  const W = widthOf(el, 700), H = 34, PAD = 22, Y = 10, LY = 30;
  const n = o.scans.length, sel = Math.min(o.asof, n - 1), last = n - 1;
  const X = (i) => (n <= 1 ? W / 2 : PAD + (i / (n - 1)) * (W - PAD * 2));
  const gap = n <= 1 ? W : (W - PAD * 2) / (n - 1), r = clamp(gap * 0.22, 2.6, 5.5);
  const svg = svgEl(W, H, { class: 'tl-svg', 'aria-hidden': 'true' });
  for (let i = 1; i < n; i++) {
    const past = i <= sel, dashed = (o.scans[i].span || 1) > 1;
    s('line', { x1: X(i - 1), y1: Y, x2: X(i), y2: Y, style: `stroke:${past ? v('ink2') : v('line2')};stroke-width:${past ? 2 : 1.5};${dashed ? 'stroke-dasharray:3 3' : ''}` }, svg);
  }
  o.scans.forEach((x, i) => {
    if (i === sel) return;
    const past = i < sel;
    s('circle', { cx: X(i), cy: Y, r, style: `fill:${v('sunk')};stroke:${past ? v('ink2') : v('line2')};stroke-width:1.6` }, svg);
  });
  const hov = s('circle', { cy: Y, r: r + 3, style: `fill:none;stroke:${v('ink3')};stroke-width:1.2;opacity:0;pointer-events:none` }, svg);
  s('circle', { cx: X(sel), cy: Y, r: Math.max(r + 3.5, 7.5), style: `fill:${mixc('accent', 22)}` }, svg);
  s('circle', { cx: X(sel), cy: Y, r: Math.max(r + 0.5, 5), style: `fill:${v('accent')};stroke:${v('sunk')};stroke-width:2` }, svg);
  // labels
  const LAB = '500 10.5px/1 Rubik, Inter, sans-serif', pw = 44, px = clamp(X(sel) - pw / 2, 0, W - pw);
  const taken = [[px - 6, px + pw + 6]];
  const put = (x, str, strong) => {
    const w = 34, a0 = x - w / 2, b0 = x + w / 2;
    if (taken.some(([a, b]) => b0 > a && a0 < b)) return;
    taken.push([a0 - 6, b0 + 6]);
    text(svg, clamp(x, 16, W - 16), LY, str, { textAnchor: 'middle', font: strong ? `600 10.5px/1 Rubik, Inter, sans-serif` : LAB, fill: strong ? v('ink') : v('ink3'), fontVariantNumeric: 'tabular-nums' });
  };
  if (sel !== last) put(X(last), o.scans[last].time, true);
  if (gap >= 40) o.scans.forEach((x, i) => { if (i !== sel) put(X(i), x.time); });
  else {
    const hours = new Set();
    o.scans.forEach((x, i) => { if (x.minute % 60 === 0 && !hours.has(x.minute)) { hours.add(x.minute); put(X(i), x.time); } });
    if (sel !== 0) put(X(0), o.scans[0].time);
  }
  s('rect', { x: px, y: LY - 11, width: pw, height: 16, rx: 8, style: `fill:${v('accent')}` }, svg);
  text(svg, px + pw / 2, LY + 0.6, o.scans[sel].time, { textAnchor: 'middle', fill: v('onaccent'), font: `600 10.5px/1 Rubik, Inter, sans-serif`, fontVariantNumeric: 'tabular-nums' });
  el.replaceChildren(svg);
  el.tabIndex = 0;
  el.setAttribute('role', 'slider');
  el.setAttribute('aria-label', 'Scan in view (left and right arrows step, Home and End jump)');
  el.setAttribute('aria-valuemin', '1');
  el.setAttribute('aria-valuemax', String(n));
  el.setAttribute('aria-valuenow', String(sel + 1));
  el.setAttribute('aria-valuetext', `${o.scans[sel].range || o.scans[sel].time} candle, scan ${sel + 1} of ${n}${sel < last ? `, latest is ${o.scans[last].time}` : ', the latest scan'}`);
  const pick = (ev) => { const b = svg.getBoundingClientRect(); return clamp(Math.round(n <= 1 ? 0 : ((ev.clientX - b.left - PAD) / (W - PAD * 2)) * (n - 1)), 0, n - 1); };
  let dragging = false;
  svg.addEventListener('pointerdown', (ev) => { dragging = true; svg.setPointerCapture(ev.pointerId); const i = pick(ev); if (i !== o.asof) o.onPick(i); });
  svg.addEventListener('pointermove', (ev) => {
    const i = pick(ev), x = o.scans[i];
    if (!x) return;
    hov.setAttribute('cx', X(i)); hov.style.opacity = i === sel ? '0' : '1';
    const pc = x.n ? Math.round((100 * x.up) / x.n) : null;
    tip.show(ev, `${x.range || x.time} candle${i === last ? ' · latest' : ''}${i === sel ? ' · in view' : ''}`, x.n ? [
      { label: 'Names up', value: `${x.up} of ${x.n} (${pc}%)`, color: v('up') },
      { label: 'Names down', value: String(x.down), color: v('down') },
      { label: 'Candles so far', value: String(x.candles) },
    ] : [{ label: 'Candles so far', value: String(x.candles) }], i === sel ? null : 'Click or drag to view this scan.');
    if (dragging && i !== o.asof) o.onPick(i);
  });
  const end = () => { dragging = false; };
  svg.addEventListener('pointerup', end); svg.addEventListener('pointercancel', end);
  svg.addEventListener('pointerleave', () => { tip.hide(); hov.style.opacity = '0'; });
}

// ---------------------------------------------------------------- the session (three panels, one time axis)
export function sessionChart(el, o) {
  const W = Math.max(o.only ? 290 : 560, widthOf(el, 860)), ml = 40, mr = W < 480 ? 74 : 116;
  const X = (m) => ml + ((m - o.open) / (o.close - o.open)) * (W - ml - mr);
  const n = o.xs.length;
  // o.only: 'share' or 'breadth' draws that one panel alone (its title then lives in the page, not the chart)
  const show1 = !o.only || o.only === 'share', show3 = !o.only || o.only === 'breadth';
  const hasIdx = !o.only && o.indices.some((ix) => ix.values.some(isNum));
  const P1 = show1 ? { top: o.only ? 18 : 26, h: o.h1 || (o.only ? 170 : 148) } : { top: 0, h: 0 };
  const cap2 = P1.top + P1.h + 34, P2 = { top: cap2 + 12, h: hasIdx ? 88 : 0 };
  const cap3 = hasIdx ? P2.top + P2.h + 34 : show1 ? cap2 : 0, P3 = show3 ? { top: cap3 + (o.only ? 22 : 16), h: o.h3 || (o.only ? 150 : 116) } : { top: P1.top + P1.h, h: 0 };
  const H = P3.top + P3.h + 26, top0 = show1 ? P1.top : P3.top;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': o.only === 'share' ? 'Share of names up through the session' : o.only === 'breadth' ? 'Last-candle breadth: names up and down in each candle' : 'The session: share of names up, index return and last-candle breadth' });
  const cap = (y, str) => { if (!o.only) text(svg, ml, y, str, { font: `600 9.5px/1 Rubik, Inter, sans-serif`, letterSpacing: '0.09em', fill: v('ink3') }); };
  if (show1) {
  // panel 1: share of names up
  cap(12, 'SHARE OF NAMES UP');
  const Y1 = (p) => P1.top + (1 - p / 100) * P1.h;
  for (const t of [25, 50, 75]) {
    if (t === 50) s('line', { x1: ml, y1: Y1(t), x2: W - mr, y2: Y1(t), style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:3 3` }, svg);   // no grid lines anywhere (30 Nov 2026); reference lines (zero, 50%, the threshold) stay
    text(svg, ml - 8, Y1(t) + 3, `${t}%`, { textAnchor: 'end' });
  }
  const p1 = o.share.map((p, i) => (isNum(p) ? [X(o.xs[i]), Y1(p)] : null));
  signedSeries(svg, p1, Y1(50), { width: 2, fillPct: 20 });
  if (o.dots && n <= 40) p1.forEach((q, i) => { if (q && i < n - 1) s('circle', { cx: q[0], cy: q[1], r: 2.6, style: `fill:${v('surface')};stroke:${o.share[i] >= 50 ? v('up') : v('down')};stroke-width:1.5` }, svg); });
  const valid = o.share.map((p, i) => [p, i]).filter((q) => isNum(q[0]));
  if (valid.length > 1) {
    const hi = valid.reduce((b, q) => (q[0] > b[0] ? q : b)), lo = valid.reduce((b, q) => (q[0] < b[0] ? q : b));
    const ann = (q, label, above) => {
      const [x, y] = p1[q[1]];
      s('circle', { cx: x, cy: y, r: 3, style: `fill:${v('surface')};stroke:${v('ink')};stroke-width:1.5` }, svg);
      const ty = above ? y - 10 : y + 18, anchor = x < ml + 90 ? 'start' : x > W - mr - 120 ? 'end' : 'middle';
      const t = text(svg, x, ty, '', { font: '500 11px/1 Rubik, Inter, sans-serif', fill: v('ink2'), textAnchor: anchor });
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
    text(svg, e1[0] + 12, e1[1] + 2, `${Math.round(o.share[n - 1])}%`, { font: "600 17px/1 Rubik, Inter, sans-serif", fill: v('ink') });
    text(svg, e1[0] + 12, e1[1] + 16, 'up now', { font: '500 11px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
  }
  }
  // panel 2: index return
  if (hasIdx) {
    cap(cap2, 'INDEX RETURN · VS PREVIOUS CLOSE');
    const all = o.indices.flatMap((ix) => ix.values.filter(isNum));
    const m = Math.max(0.5, ...all.map(Math.abs)) * 1.12, step = niceStep(m, 1.4);
    const Y2 = (q) => P2.top + P2.h / 2 - (q / m) * (P2.h / 2);
    for (let t = -Math.floor(m / step) * step; t <= m + 1e-9; t += step) {
      if (Math.abs(t) < 1e-9) s('line', { x1: ml, y1: Y2(t), x2: W - mr, y2: Y2(t), style: `stroke:${v('line2')};stroke-width:1` }, svg);
      text(svg, ml - 8, Y2(t) + 3, Math.abs(t) < 1e-9 ? '0%' : rawSigned(t, step < 1 ? 1 : 0, '%').replace('.0%', '%'), { textAnchor: 'end' });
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
      const t = text(svg, e.x + 12, e.y + 3.5, '', { font: '500 10.5px/1 Rubik, Inter, sans-serif', fill: v('ink2') });
      const a = s('tspan', {}, t); a.textContent = `${e.ix.name} `;
      const b = s('tspan', { style: `font-weight:600;fill:${v('ink')}` }, t); b.textContent = fmtPx(e.last);
    }
  }
  const slot = (W - ml - mr) / Math.max(1, (o.close - o.open) / o.tf), bw = clamp(slot * 0.58, 3, o.only ? 40 : 16);
  if (show3) {
  // panel 3: last-candle breadth, up above the line and down below
  cap(cap3, 'LAST-CANDLE BREADTH · UP VS DOWN');
  const mid = P3.top + P3.h / 2, maxN = Math.max(1, ...o.n.filter(isNum));
  const Y3 = (k) => (k / maxN) * (P3.h / 2);
  s('line', { x1: ml, y1: mid, x2: W - mr, y2: mid, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  text(svg, ml - 8, P3.top + 3, String(maxN), { textAnchor: 'end' });
  text(svg, ml - 8, P3.top + P3.h + 3, String(maxN), { textAnchor: 'end' });
  const bars = [];
  for (let i = 0; i < n; i++) {
    const u = o.iup[i], d = o.idown[i];
    if (!isNum(u) || !isNum(d)) continue;
    const x = X(o.xs[i]) - bw / 2, upMaj = u >= d;
    const r = Math.min(3, bw / 2);
    if (u) s('path', { d: roundTop(x, mid - Y3(u), bw, Y3(u), r), style: `fill:${upMaj ? v('up') : mixc('up', 34, v('surface'))}` }, svg);
    if (d) s('path', { d: roundBottom(x, mid, bw, Y3(d), r), style: `fill:${!upMaj ? v('down') : mixc('down', 34, v('surface'))}` }, svg);
    bars.push({ i, x: X(o.xs[i]), u, d });
    if (bw >= 20 && i < n - 1) {
      text(svg, X(o.xs[i]), mid - Y3(u) - 5, String(u), { textAnchor: 'middle', font: "700 11px/1 Rubik, Inter, sans-serif", fill: v('up') });
      text(svg, X(o.xs[i]), mid + Y3(d) + 13, String(d), { textAnchor: 'middle', font: "700 11px/1 Rubik, Inter, sans-serif", fill: v('down') });
    }
  }
  const lb = bars[bars.length - 1];
  if (lb && lb.i === n - 1) {
    const t1 = text(svg, lb.x + bw / 2 + 8, mid - Y3(lb.u) + 9, '', { font: '500 11px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
    const a = s('tspan', { style: `font-weight:600;fill:${v('ink')}` }, t1); a.textContent = String(lb.u);
    const b = s('tspan', {}, t1); b.textContent = ' up';
    const t2 = text(svg, lb.x + bw / 2 + 8, mid + Y3(lb.d), '', { font: '500 11px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
    const c = s('tspan', { style: `font-weight:600;fill:${v('ink')}` }, t2); c.textContent = String(lb.d);
    const d2 = s('tspan', {}, t2); d2.textContent = ' down';
  }
  if (o.streak && Math.abs(o.streak) >= 2 && bars.length >= 2) {
    const k = Math.abs(o.streak), run = bars.slice(-k);
    const x0 = run[0].x - bw / 2, x1 = run[run.length - 1].x + bw / 2;
    const top = o.streak > 0 ? mid - Math.max(...run.map((b) => Y3(b.u))) - 10 : mid + Math.max(...run.map((b) => Y3(b.d))) + 10;
    const dir = o.streak > 0 ? 1 : -1;
    s('path', { d: `M${x0},${top + 5 * dir}V${top}H${x1}V${top + 5 * dir}`, style: `fill:none;stroke:${v('ink3')};stroke-width:1` }, svg);
    text(svg, x1, top - (dir > 0 ? 6 : -14), `${k} candles in a row with more names ${o.streak > 0 ? 'rising' : 'falling'}`, { font: '500 10.5px/1 Rubik, Inter, sans-serif', fill: v('ink2'), textAnchor: 'end' });
  }
  }
  for (const m of hourTicks(o.open, o.close)) text(svg, X(m), H - 6, hhmm(m), { textAnchor: 'middle' });
  // cursor at the viewed scan, then hover bands
  const bot = show3 ? P3.top + P3.h : P1.top + P1.h;
  if (n) s('line', { x1: X(o.xs[n - 1]), y1: top0 - 6, x2: X(o.xs[n - 1]), y2: bot + 4, style: `stroke:${v('ink3')};stroke-width:1;opacity:.7` }, svg);
  const hl = s('rect', { x: 0, y: top0 - 6, width: bw + 8, height: bot - top0 + 10, rx: 4, style: `fill:${v('ink')};opacity:0;pointer-events:none` }, svg);
  for (let i = 0; i < n; i++) {
    const x = X(o.xs[i]), half = Math.max(6, slot / 2);
    const hit = s('rect', { x: x - half, y: top0 - 6, width: half * 2, height: bot - top0 + 10, style: 'fill:transparent;cursor:pointer' }, svg);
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
      hover(r, () => [m.sym, [{ color: v(hue), label: 'Price %', value: fmtPx(m.p) }, isNum(m.oc) ? { label: 'O→C', value: fmtPx(m.oc) } : null, m.beyond ? { label: dir > 0 ? 'above PD high' : 'at or below PD low', value: 'yes' } : null]]);
      if (o.onPick) r.addEventListener('click', (ev) => { ev.stopPropagation(); ev.preventDefault(); o.onPick(m.sym); });
    });
    if (list.length) text(svg, dir > 0 ? cx + 4 + list.length * pitch + 3 : cx - 4 - list.length * pitch - 3, H / 2 + 3.5, String(list.length), { textAnchor: dir > 0 ? 'start' : 'end', font: '500 10.5px/1 Rubik, Inter, sans-serif', fill: v('ink2') });
  };
  draw(o.down, -1, 'down');
  draw(o.up, 1, 'up');
  return svg;
}

// ---------------------------------------------------------------- OI by sector: this candle (blocks) and since the open (bars)
export function oiSectorChart(el, o) {
  const cols = o.cols, n = cols.length;
  const W = Math.max(n * 58 + 90, widthOf(el, 1200)), ml = 84;
  const cw = (W - ml) / Math.max(1, n), bwk = o.thisOnly ? Math.min(68, cw - 12) : Math.min(62, cw - 6);
  const maxStack = o.thisOnly ? 7 : 6, bh = o.thisOnly ? 22 : 19, gap = o.thisOnly ? 6 : 4;
  const upRows = Math.min(maxStack, Math.max(1, ...cols.map((c) => c.added.length)));
  const dnRows = Math.min(maxStack, Math.max(1, ...cols.map((c) => c.reduced.length)));
  const top0 = 22, axis = top0 + upRows * (bh + gap) + 4, blocksEnd = axis + 4 + dnRows * (bh + gap);
  const codeY = blocksEnd + 10, codeH = 36, cap2 = codeY + codeH + 30;
  const barTop = cap2 + 26, barH = 150, barMid = barTop + barH / 2, netY = barTop + barH + 30;
  const H = o.thisOnly ? codeY + codeH + 2 : netY + 12;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Unusual OI additions and reductions by sector' });
  const cap = (y, a, b) => { const t = text(svg, 0, y, '', { font: '600 10.5px/1 Rubik, Inter, sans-serif', fill: v('ink') }); const s1 = s('tspan', { style: 'letter-spacing:.08em' }, t); s1.textContent = a; const s2 = s('tspan', { style: `font-weight:400;fill:${v('ink3')}` }, t); s2.textContent = b; };
  cap(10, 'THIS CANDLE', o.thisCaption);
  text(svg, ml - 12, axis - 26, 'Added ▲', { font: '500 11.5px/1 Rubik, Inter, sans-serif', fill: v('ink2'), textAnchor: 'end' });
  text(svg, ml - 12, axis + 30, 'Reduced ▼', { font: '500 11.5px/1 Rubik, Inter, sans-serif', fill: v('ink2'), textAnchor: 'end' });
  s('line', { x1: ml, y1: axis, x2: W, y2: axis, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  const block = (x, y, sym, color, c) => {
    const g = s('g', { style: 'cursor:pointer', class: 'oic' }, svg);
    const hue = color === v('oiadd') ? 'oiadd' : 'oired';
    if (o.thisOnly) {
      // calm capsules: a soft tint, a hairline in the side's colour and dark text
      s('rect', { x: x + 0.5, y: y + 0.5, width: bwk - 1, height: bh - 1, rx: bh / 2, style: `fill:${mixc(hue, 14, v('surface'))};stroke:${mixc(hue, 45, v('surface'))};stroke-width:1` }, g);
      const t = text(g, x + bwk / 2, y + bh / 2 + 3.4, sym.length > 10 ? sym.slice(0, 10) : sym, { font: `600 9.5px/1 ${MONO}`, fill: v('ink'), textAnchor: 'middle' });
      if (sym.length * 6.1 > bwk - 12) { t.setAttribute('textLength', (bwk - 12).toFixed(0)); t.setAttribute('lengthAdjust', 'spacingAndGlyphs'); }
    } else {
      s('rect', { x, y, width: bwk, height: bh, rx: 3, style: `fill:${color}` }, g);
      const t = text(g, x + bwk / 2, y + 13, sym.length > 10 ? sym.slice(0, 10) : sym, { font: `600 8.5px/1 ${MONO}`, fill: v('onstrong'), textAnchor: 'middle' });
      t.setAttribute('textLength', Math.min(bwk - 6, sym.length * 5.6).toFixed(0)); t.setAttribute('lengthAdjust', 'spacingAndGlyphs');
    }
    hover(g, () => [sym, [{ color, label: color === v('oiadd') ? 'unusual OI addition' : 'unusual OI reduction', value: c.code }]]);
    if (o.onStock) g.addEventListener('click', () => o.onStock(sym));
  };
  cols.forEach((c, i) => {
    const x = ml + i * cw + (cw - bwk) / 2, g = s('g', { style: c.thin ? 'opacity:.45' : '' }, svg);
    if (!c.added.length && !c.reduced.length) s('circle', { cx: ml + i * cw + cw / 2, cy: axis, r: 1.6, style: `fill:${v('ink3')}` }, g);
    const showA = c.added.length > upRows ? c.added.slice(0, upRows - 1) : c.added;
    showA.forEach((sym, k) => block(x, axis - 4 - (k + 1) * (bh + gap) + gap, sym, v('oiadd'), c));
    if (c.added.length > upRows) text(svg, x + bwk / 2, axis - 4 - upRows * (bh + gap) + gap + 13, `+${c.added.length - upRows + 1} more`, { textAnchor: 'middle', font: '500 10px/1 Rubik, Inter, sans-serif' });
    const showR = c.reduced.length > dnRows ? c.reduced.slice(0, dnRows - 1) : c.reduced;
    showR.forEach((sym, k) => block(x, axis + 4 + k * (bh + gap), sym, v('oired'), c));
    if (c.reduced.length > dnRows) text(svg, x + bwk / 2, axis + 4 + (dnRows - 1) * (bh + gap) + 13, `+${c.reduced.length - dnRows + 1} more`, { textAnchor: 'middle', font: '500 10px/1 Rubik, Inter, sans-serif' });
  });
  // sector code band
  s('rect', { x: ml - 4, y: codeY, width: W - ml + 4, height: codeH, rx: 7, style: `fill:${v('sunk')}` }, svg);
  text(svg, 0, codeY + codeH / 2 + 3.5, 'SECTOR', { font: '600 10px/1 Rubik, Inter, sans-serif', fill: v('ink3'), letterSpacing: '.08em' });
  cols.forEach((c, i) => {
    const cx = ml + i * cw + cw / 2, g = s('g', { style: `cursor:pointer;${c.thin ? 'opacity:.45' : ''}` }, svg);
    s('rect', { x: ml + i * cw, y: codeY, width: cw, height: codeH, style: 'fill:transparent' }, g);
    text(g, cx, codeY + 16, c.code, { font: `600 11.5px/1 ${MONO}`, fill: v('ink'), textAnchor: 'middle' });
    text(g, cx, codeY + 28, `${c.n} name${c.n === 1 ? '' : 's'}`, { font: '500 9.5px/1 Rubik, Inter, sans-serif', fill: v('ink3'), textAnchor: 'middle' });
    hover(g, () => [c.label, [{ label: 'names', value: String(c.n) }, { color: v('oiadd'), label: 'additions this candle', value: String(c.added.length) }, { color: v('oired'), label: 'reductions this candle', value: String(c.reduced.length) }]]);
    if (o.onSector) g.addEventListener('click', () => o.onSector(c.key));
  });
  if (o.thisOnly) { el.replaceChildren(svg); return; }
  cap(cap2, 'SINCE THE OPEN', o.sinceCaption);
  const mx = Math.max(1, ...cols.map((c) => Math.max(c.addV, c.redV)));
  const st = niceStep(mx, 2), top = Math.ceil(mx / st) * st;
  const YB = (q) => (q / top) * (barH / 2);
  for (let t = 0; t <= top + 1e-9; t += st) {
    for (const sg of t ? [1, -1] : [1]) {
      if (!t) s('line', { x1: ml, y1: barMid - sg * YB(t), x2: W, y2: barMid - sg * YB(t), style: `stroke:${v('line2')};stroke-width:1` }, svg);
      text(svg, ml - 14, barMid - sg * YB(t) + 3, o.per10 ? t.toFixed(t % 1 ? 1 : 0) : String(t), { textAnchor: 'end' });
    }
  }
  const bw2 = Math.min(28, cw * 0.5);
  cols.forEach((c, i) => {
    const cx = ml + i * cw + cw / 2, g = s('g', { style: `cursor:pointer;${c.thin ? 'opacity:.45' : ''}` }, svg);
    if (c.addV > 0) s('path', { d: roundTop(cx - bw2 / 2, barMid - YB(c.addV), bw2, YB(c.addV), 3), style: `fill:${v('oiadd')}` }, g);
    if (c.redV > 0) s('path', { d: roundBottom(cx - bw2 / 2, barMid, bw2, YB(c.redV), 3), style: `fill:${v('oired')}` }, g);
    const fmtV = (q) => (o.per10 ? q.toFixed(1) : String(q));
    text(g, cx, barMid - YB(c.addV) - 6, fmtV(c.addV), { textAnchor: 'middle', font: '600 11px/1 Rubik, Inter, sans-serif', fill: v('ink') });
    text(g, cx, barMid + YB(c.redV) + 15, fmtV(c.redV), { textAnchor: 'middle', font: '600 11px/1 Rubik, Inter, sans-serif', fill: v('ink') });
    const net = c.add - c.red;
    const t = text(g, cx, netY, '', { textAnchor: 'middle', font: '600 11.5px/1 Rubik, Inter, sans-serif', fill: v('ink') });
    const a = s('tspan', {}, t); a.textContent = net > 0 ? `+${net}` : net < 0 ? `−${-net}` : '0';
    if (net) { const b = s('tspan', { style: `fill:${net > 0 ? v('oiadd') : v('oired')};font-size:8px` }, t); b.textContent = net > 0 ? ' ▲' : ' ▼'; }
    const hit = s('rect', { x: ml + i * cw, y: barTop - 10, width: cw, height: netY - barTop + 14, style: 'fill:transparent' }, g);
    hover(hit, () => [c.label, [{ color: v('oiadd'), label: 'OI addition events since the open', value: String(c.add) }, { color: v('oired'), label: 'OI reduction events since the open', value: String(c.red) }, { label: 'net', value: String(net) }, { label: 'names', value: String(c.n) }], o.per10 ? 'Bars show events per 10 names.' : null]);
    if (o.onSector) g.addEventListener('click', () => o.onSector(c.key));
  });
  text(svg, 0, netY, 'NET', { font: '600 10px/1 Rubik, Inter, sans-serif', fill: v('ink3'), letterSpacing: '.08em' });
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
  const z1 = text(svg, X(0) - 10, mt - 9, '', { textAnchor: 'end', font: '500 10px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
  // the zone rule in words only when there is room beside the axis title; the legend repeats it
  const roomy = X(0) - ml > 290;
  const z1a = s('tspan', {}, z1); z1a.textContent = roomy ? `down · RVOL above ${thr} ◂\u00a0` : '◂\u00a0';
  const z1b = s('tspan', { style: `font-weight:600;fill:${v('ink2')};letter-spacing:.06em` }, z1); z1b.textContent = 'BEARISH ZONE';
  const z2 = text(svg, X(0) + 10, mt - 9, '', { font: '500 10px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
  const z2a = s('tspan', { style: `font-weight:600;fill:${v('ink2')};letter-spacing:.06em` }, z2); z2a.textContent = 'BULLISH ZONE';
  const z2b = s('tspan', {}, z2); z2b.textContent = roomy ? `\u00a0▸ up · RVOL above ${thr}` : '\u00a0▸';
  for (let t = ylo; t <= yhi; t *= 2) {
    if (t === thr) s('line', { x1: ml, y1: Y(t), x2: W - mr, y2: Y(t), style: `stroke:${v('line2')};stroke-width:1` }, svg);
    text(svg, ml - 8, Y(t) + 3, String(t), { textAnchor: 'end' });
  }
  const st = xm > 6 ? 2 : 1;
  for (let t = -xm; t <= xm; t += st) {
    if (t === 0) s('line', { x1: X(t), y1: mt, x2: X(t), y2: H - mb, style: `stroke:${v('line2')};stroke-width:1` }, svg);
    text(svg, X(t), H - mb + 14, t === 0 ? '0%' : rawSigned(t, 0, '%'), { textAnchor: 'middle' });
  }
  text(svg, ml - 2, 10, W < 420 ? 'RVOL' : 'RVOL · LOG', { font: '600 9.5px/1 Rubik, Inter, sans-serif', letterSpacing: '.08em', textAnchor: 'start' });
  text(svg, W - mr, H - 3, 'Price % vs previous close →', { font: '500 11px/1 Rubik, Inter, sans-serif', fill: v('ink3'), textAnchor: 'end' });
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
    text(svg, ml - 10, Y(t) + 3, String(t), { textAnchor: 'end' });
  }
  const xs2 = niceStep(xhi - xlo, 5);
  for (let t = Math.ceil(xlo / xs2) * xs2; t <= xhi; t += xs2) {
    if (Math.abs(t - o.xGuide) < xs2 / 3) continue;
    text(svg, X(t), H - mb + 15, Math.abs(t) < 1e-9 ? '0%' : rawSigned(t, xs2 < 1 ? 1 : 0, '%'), { textAnchor: 'middle' });
  }
  s('line', { x1: ml, y1: Y(o.yGuide), x2: W - mr, y2: Y(o.yGuide), style: `stroke:${v('ink3')};stroke-width:1;opacity:.6` }, svg);
  s('line', { x1: X(o.xGuide), y1: mt, x2: X(o.xGuide), y2: H - mb, style: `stroke:${v('ink3')};stroke-width:1;opacity:.6` }, svg);
  text(svg, X(o.xGuide), H - mb + 15, fmtSigned(o.xGuide, 1, '%'), { textAnchor: 'middle', fill: v('ink'), font: `600 9.5px/1 ${MONO}` });
  const q = (x, y, str, anchor) => text(svg, x, y, str, { font: '600 9.5px/1 Rubik, Inter, sans-serif', letterSpacing: '.08em', textAnchor: anchor });
  q(ml + 14, mt + 12, 'BUSY · OI FLAT', 'start'); q(W - mr - 8, mt + 12, 'BUSY · OI BUILDING', 'end');
  q(ml + 14, H - mb - 8, 'QUIET · OI FLAT', 'start'); q(W - mr - 8, H - mb - 8, 'QUIET · OI BUILDING', 'end');
  text(svg, ml - 10, 12, 'MEDIAN RVOL', { font: '600 9.5px/1 Rubik, Inter, sans-serif', letterSpacing: '.08em', textAnchor: 'start' });
  text(svg, W - mr, H - 4, 'Median net OI % →', { font: '500 11px/1 Rubik, Inter, sans-serif', fill: v('ink3'), textAnchor: 'end' });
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
    text(svg, chosen[0], chosen[1], b.p.label, { textAnchor: chosen[2], font: '500 11.5px/1 Rubik, Inter, sans-serif', fill: v('ink2') });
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
      h(o.onSector ? 'a' : 'div', { class: 'tm-head' + (o.onSector ? ' link' : ''), href: o.onSector ? '#' : null, title: o.onSector ? `${sec.title} · click for all its stocks` : sec.title, onclick: o.onSector ? (ev) => { ev.preventDefault(); o.onSector(sec.label); } : null, style: { left: sec.x + 8 + 'px', top: sec.y + 6 + 'px', width: sec.w - 16 + 'px' } }, h('b', { text: sec.code }), h('span', { text: sec.label })));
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

// ---------------------------------------------------------------- one sector's card: price line above, OI events below
/** o: { open, close, tf, xs (minutes per scan), price (median price % per scan), add / red (unusual OI events read
 * by each scan), max (bar scale), tip(i) -> [title, rows, note] }. The price line has its own scale (shape only);
 * the bars count events, one candle per scan, additions above the zero line and reductions below. */
export function sectorOiChart(el, o) {
  const cp = !!o.compact; // compact: the small sector cards on the Sectors tab
  const W = Math.max(240, widthOf(el, 380)), H = cp ? 112 : 150, ml = cp ? 54 : 64, mr = 8, PT = 6, PH = cp ? 30 : 40, BT = PH + PT + 12, BH = cp ? 62 : 92;
  const X = (m) => ml + ((m - o.open) / Math.max(1, o.close - o.open)) * (W - ml - mr);
  const n = o.xs.length;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': o.label || 'Sector price and unusual OI events' });
  // price line (own scale)
  const pv = o.price.filter(isNum);
  let Yp = null;
  if (pv.length) {
    let lo = Math.min(...pv, 0), hi = Math.max(...pv, 0);
    const sp = Math.max(hi - lo, 0.6), c = (hi + lo) / 2; lo = c - sp / 2; hi = c + sp / 2;
    const Y = (q) => PT + (1 - (q - lo) / (hi - lo)) * PH;
    Yp = Y;
    s('line', { x1: ml, y1: Y(0), x2: W - mr, y2: Y(0), style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 3` }, svg);
    lineOf(svg, o.price.map((q, i) => (isNum(q) ? [X(o.xs[i]), Y(q)] : null)), v('price'), 1.8);
    const e = lastPt(o.price.map((q, i) => (isNum(q) ? [X(o.xs[i]), Y(q)] : null)));
    if (e) s('circle', { cx: e[0], cy: e[1], r: 2.6, style: `fill:${v('price')}` }, svg);
  }
  text(svg, 0, PT + 9, 'Price', { font: '500 9.5px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
  // OI events
  const mid = BT + BH / 2, M = Math.max(1, o.max || 1), Yb = (k) => (k / M) * (BH / 2 - 2);
  s('line', { x1: ml, y1: mid, x2: W - mr, y2: mid, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  text(svg, 0, mid - 4, 'OI events', { font: '500 9.5px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
  text(svg, 0, mid + 8, '/ candle', { font: '500 9.5px/1 Rubik, Inter, sans-serif', fill: v('ink3') });
  text(svg, ml - 6, mid + 3, '0', { textAnchor: 'end', fill: v('ink2') });
  text(svg, ml - 6, BT + 7, String(M), { textAnchor: 'end', fill: v('ink3') });
  text(svg, ml - 6, BT + BH, String(M), { textAnchor: 'end', fill: v('ink3') });
  const slot = (W - ml - mr) / Math.max(1, (o.close - o.open) / o.tf), bw = clamp(slot * 0.7, 3, 18), r = Math.min(2, bw / 2);
  for (let i = 0; i < n; i++) {
    const x = X(o.xs[i]) - bw / 2, u = o.add[i] || 0, d = o.red[i] || 0;
    if (u) s('path', { d: roundTop(x, mid - 0.5 - Yb(u), bw, Yb(u), r), style: `fill:${v('oiadd')}` }, svg);
    if (d) s('path', { d: roundBottom(x, mid + 0.5, bw, Yb(d), r), style: `fill:${v('oired')}` }, svg);
  }
  // crosshair: a vertical rule that snaps to each recorded candle, with a dot on the price line; the tooltip reads
  // out the time, additions, reductions and median price. Every sector card gets its own.
  const hl = s('rect', { y: 0, width: Math.max(bw + 6, 8), height: H, rx: 3, style: `fill:${v('ink')};opacity:0;pointer-events:none` }, svg);
  const xh = s('line', { y1: 2, y2: H - 2, class: 'xhair', style: `stroke:${v('ink2')};stroke-width:1;opacity:0;pointer-events:none` }, svg);
  const pd = s('circle', { r: 3.4, style: `fill:${v('surface')};stroke:${v('price')};stroke-width:1.8;opacity:0;pointer-events:none` }, svg);
  const show = (i, ev) => {
    const x = X(o.xs[i]);
    hl.setAttribute('x', x - Math.max(bw + 6, 8) / 2); hl.style.opacity = '0.05';
    xh.setAttribute('x1', x); xh.setAttribute('x2', x); xh.style.opacity = '0.7';
    if (Yp && isNum(o.price[i])) { pd.setAttribute('cx', x); pd.setAttribute('cy', Yp(o.price[i])); pd.style.opacity = '1'; } else pd.style.opacity = '0';
    if (o.tipSide) { tip.side(ev, o.tipSide.anchor(), o.tipSide.node(i)); return; }
    const [t, rows, nn] = o.tip(i); tip.show(ev, t, rows, nn);
  };
  const hide = () => { hl.style.opacity = '0'; xh.style.opacity = '0'; pd.style.opacity = '0'; tip.hide(); };
  for (let i = 0; i < n; i++) {
    const x = X(o.xs[i]), half = Math.max(5, slot / 2);
    const hit = s('rect', { x: x - half, y: 0, width: half * 2, height: H, style: 'fill:transparent' }, svg);
    hit.addEventListener('pointermove', (ev) => show(i, ev));
    hit.addEventListener('pointerleave', hide);
  }
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- one stock: each candle's OI change against its average
/** o: { ev (core.eventCells), open, tf, kind }. Bars = OI added % / 100 (or reduced), so 1× is the average.
 * Coloured when above the average (qualifying), grey when below, a dashed slot when no scan read the candle. */
/** One stock's whole session inside a row: each candle's OI addition (or reduction) against its own average.
 * Coloured above the dashed 1x line, grey below it, a dashed slot where no scan read the candle.
 * o.win shades the last o.win candles (the Recent cards). */
export function candleBars(el, o) {
  const ev = o.ev, K = Math.max(1, ev.K), W = widthOf(el, 260, o.minWidth ?? 120), H = o.height || 44, top = 5, bot = 2;
  const hue = o.kind === 'add' ? 'oiadd' : 'oired', word = o.kind === 'add' ? 'addition' : 'reduction';
  const vals = ev.cells.filter(isNum).map((x) => x / 100), hi = clamp(Math.ceil(Math.max(2, ...vals) * 2) / 2, 2, 4);
  const Y = (r) => top + (1 - Math.min(r, hi) / hi) * (H - top - bot), y0 = Y(0);
  const svg = svgEl(W, H, { role: 'img', 'aria-label': `Each candle's OI ${word} against its own average: ${ev.total ?? 0} of ${ev.den} candles above it` });
  const slot = W / K, bw = clamp(slot * 0.62, 1.5, 12), X = (i) => slot * (i + 0.5);
  if (o.win) {
    const from = Math.max(0, K - o.win);
    s('rect', { x: slot * from, y: 0, width: slot * (K - from), height: y0 + 1, rx: o.archival ? 0 : 4, style: `fill:${mixc(hue, 9)}` }, svg);
  }
  s('line', { x1: 0, y1: y0 + 0.5, x2: W, y2: y0 + 0.5, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  ev.cells.forEach((x, i) => {
    const x0 = X(i) - bw / 2;
    if (x == null) { s('rect', { x: x0 + 0.5, y: Y(1), width: Math.max(1, bw - 1), height: y0 - Y(1), rx: 1.5, style: `fill:none;stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 2` }, svg); return; }
    const r = x / 100;
    if (r <= 0) return;
    s('path', { d: roundTop(x0, Y(r), bw, y0 - Y(r), Math.min(2, bw / 2)), style: `fill:${o.archival ? (x > ev.thr ? v(hue) : v('line2')) : oiShade(hue, x, o.big)}` }, svg);
    if (r > hi || (o.archival && x > ev.thr)) s('rect', { x: x0, y: o.archival ? Math.max(0, Y(r) - 1.5) : top - 4, width: bw, height: 1.6, rx: 0.8, style: `fill:${v('ink')}` }, svg);
  });
  s('line', { x1: 0, y1: Y(1), x2: W, y2: Y(1), style: `stroke:${v('ink3')};stroke-width:1;stroke-dasharray:3 3;opacity:.8` }, svg);
  for (let i = 0; i < K; i++) {
    const hit = s('rect', { x: slot * i, y: 0, width: slot, height: H, style: 'fill:transparent' }, svg);
    hit.addEventListener('pointermove', (e) => {
      const x = ev.cells[i], t0 = hhmm(o.open + i * o.tf), t1 = hhmm(Math.min(o.close ?? Infinity, o.open + (i + 1) * o.tf));
      tip.show(e, `${t0}–${t1}`, [{ color: x == null ? null : x > ev.thr ? v(hue) : v('ink3'), label: o.kind === 'add' ? 'OI added %' : 'OI reduced %', value: x == null ? 'not uploaded' : `${Math.round(x)} · ${(x / 100).toFixed(2)}× average` }],
        x == null ? 'No scan read this candle.' : x > ev.thr ? 'Qualifies: above its own average.' : 'Read, below its average.');
    });
    hit.addEventListener('pointerleave', () => tip.hide());
  }
  el.replaceChildren(svg);
}
/** One close per selected-timeframe candle, preserving missing slots and the selected cutoff. */
export function sessionPriceSlots(scans, closes, present, cutoff, tf, count) {
  const result = new Array(count).fill(null);
  for (let t = 0; t <= cutoff && t < scans.length; t++) {
    const scan = scans[t], close = closes?.[t];
    if (present?.[t] && scan.tf === tf && Number.isInteger(scan.candles) && scan.candles >= 1 && scan.candles <= count && isNum(close) && close > 0)
      result[scan.candles - 1] = close;
  }
  return result;
}
/** Pure cash-price trace: compact shaded area, with one pointer surface and candle cursor.
 * Missing candles break both the line and its fill. No OI or future samples. */
export function sessionPriceChart(el, { prices, openPrice, open, close, tf, height = 36 }) {
  const K = Math.max(1, prices.length), W = widthOf(el, 160, 1), H = height;
  const valid = prices.filter(x => isNum(x) && x > 0);
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Intraday cash closing prices through the selected scan' });
  if (!valid.length) { text(svg, W / 2, H / 2 + 3, 'Price unavailable', {}, {'text-anchor':'middle'}); el.replaceChildren(svg); return; }
  const base = isNum(openPrice) && openPrice > 0 ? openPrice : null;
  const bounds = base == null ? valid : [...valid, base];
  const lo = Math.min(...bounds), hi = Math.max(...bounds), pad = Math.max((hi - lo) * .08, hi * .0002);
  const y = x => 3 + (hi + pad - x) / (hi - lo + 2 * pad) * (H - 6);
  const slot = W / K, X = i => slot * (i + .5), ink = v('pulse-price-ink');
  const pts = prices.map((x,i) => isNum(x) && x > 0 ? [X(i), y(x)] : null);
  let run = [];
  const flush = () => {
    if (run.length > 1) s('path', { d: areaPath(run, H - 1), style:`fill:${v('pulse-price-fill')};stroke:none` }, svg);
    run = [];
  };
  for (const pt of pts) { if (pt) run.push(pt); else flush(); }
  flush();
  if (base != null) s('line',{x1:0,x2:W,y1:y(base),y2:y(base),style:`stroke:${v('ink3')};stroke-width:.8;stroke-dasharray:3 3;opacity:.6`},svg);
  lineOf(svg, pts, ink, 1.7);
  pts.forEach((p,i) => { if (p && !pts[i-1] && !pts[i+1]) s('circle',{cx:p[0],cy:p[1],r:1.7,style:`fill:${ink}`},svg); });
  const last = lastPt(pts);
  if (last) s('circle',{cx:last[0],cy:last[1],r:2.1,style:`fill:${ink}`},svg);
  const cursor = s('line', { y1:0, y2:H, visibility:'hidden', style:`stroke:${ink};stroke-width:.8;stroke-dasharray:2 2;pointer-events:none` },svg);
  const dot = s('circle', { r:3, visibility:'hidden', style:`fill:${ink};stroke:${v('surface')};stroke-width:1.2;pointer-events:none` },svg);
  const hit = s('rect',{x:0,y:0,width:W,height:H,style:'fill:transparent;cursor:crosshair'},svg);
  hit.addEventListener('pointermove',e=>{
    const rect=svg.getBoundingClientRect();
    if (!rect.width) return;
    const i=clamp(Math.floor((e.clientX-rect.left)/rect.width*K),0,K-1), price=prices[i], pt=pts[i];
    cursor.setAttribute('x1',X(i)); cursor.setAttribute('x2',X(i)); cursor.setAttribute('visibility','visible');
    dot.setAttribute('visibility',pt?'visible':'hidden');
    if (pt) { dot.setAttribute('cx',pt[0]); dot.setAttribute('cy',pt[1]); }
    tip.show(e,`${hhmm(open+i*tf)}–${hhmm(Math.min(close,open+(i+1)*tf))}`,[
      {color:ink,label:'Cash close',value:isNum(price)&&price>0?price.toFixed(2):'Unavailable'},
      {label:'From session open',value:base!=null&&isNum(price)&&price>0?fmtPx(100*(price/base-1)):'–'}
    ],'Price only · dashed line = session open when available.');
  });
  hit.addEventListener('pointerleave',()=>{cursor.setAttribute('visibility','hidden');dot.setAttribute('visibility','hidden');tip.hide();});
  el.replaceChildren(svg);
}
/** OI–price divergence through the day: the price move (from the open) and net OI on one % scale, scan by scan.
 * The shaded band is the OI limit (±o.band), the dashed lines the price threshold (±o.pmin), and the tinted stretch
 * on the right the unbroken run that ends at this scan (from o.from). Price runs away while OI stays in the band. */
export function divergenceChart(el, o) {
  const n = o.px.length, W = widthOf(el, 220), H = o.height || 32, pad = 3;
  const mags = [...o.px, ...o.oi].filter(isNum).map(Math.abs), hi = Math.max(o.pmin * 1.2, ...mags);
  const Y = (x) => H / 2 - (x / hi) * (H / 2 - pad), X = (i) => (n <= 1 ? W - 3 : 3 + (i / (n - 1)) * (W - 6));
  const last = [...o.px].reverse().find(isNum), hue = isNum(last) && last < 0 ? 'down' : 'up';
  const svg = svgEl(W, H, { role: 'img', 'aria-label': `${o.pxName} ${isNum(last) ? fmtPx(last) : 'n/a'} while net OI stays within ±${o.band}%` });
  if (o.from != null && n > 1) s('rect', { x: Math.max(0, X(o.from) - 3), y: 0, width: W - Math.max(0, X(o.from) - 3), height: H, rx: 4, style: `fill:${mixc('price', 8)}` }, svg);
  s('rect', { x: 0, y: Y(o.band), width: W, height: Math.max(1, Y(-o.band) - Y(o.band)), style: `fill:${mixc('ink3', 13)}` }, svg);
  for (const t of [o.pmin, -o.pmin]) s('line', { x1: 0, x2: W, y1: Y(t), y2: Y(t), style: `stroke:${v('ink3')};stroke-width:.8;stroke-dasharray:2 3;opacity:.55` }, svg);
  const path = (xs) => { let dd = '', pen = false; xs.forEach((x, i) => { if (!isNum(x)) { pen = false; return; } dd += `${pen ? 'L' : 'M'}${X(i).toFixed(1)},${Y(x).toFixed(1)}`; pen = true; }); return dd; };
  s('path', { d: path(o.oi), style: `fill:none;stroke:${v('ink2')};stroke-width:1.3;stroke-linejoin:round;stroke-linecap:round` }, svg);
  s('path', { d: path(o.px), style: `fill:none;stroke:${v(hue)};stroke-width:1.9;stroke-linejoin:round;stroke-linecap:round` }, svg);
  const li = o.px.map((x, i) => (isNum(x) ? i : -1)).filter((i) => i >= 0).pop();
  if (li != null) s('circle', { cx: X(li), cy: Y(o.px[li]), r: 2.6, style: `fill:${v(hue)};stroke:${v('surface')};stroke-width:1.2` }, svg);
  for (let i = 0; i < n; i++) {
    const x0 = n <= 1 ? 0 : X(i) - (W - 6) / (n - 1) / 2;
    const hit = s('rect', { x: x0, y: 0, width: n <= 1 ? W : (W - 6) / (n - 1), height: H, style: 'fill:transparent' }, svg);
    hit.addEventListener('pointermove', (e) => tip.show(e, o.labels[i], [
      { color: v(isNum(o.px[i]) && o.px[i] < 0 ? 'down' : 'up'), label: o.pxName, value: isNum(o.px[i]) ? fmtPx(o.px[i]) : 'n/a' },
      { color: v('ink2'), label: 'Net OI', value: isNum(o.oi[i]) ? fmtSigned(o.oi[i], 2, '%') : 'n/a' }],
    o.from != null && i >= o.from ? 'Divergence holding: price beyond the threshold, OI inside the band.' : null));
    hit.addEventListener('pointerleave', () => tip.hide());
  }
  el.replaceChildren(svg);
}
export function ratioBars(el, o) {
  const ev = o.ev, K = Math.max(1, ev.K), W = Math.max(240, widthOf(el, 420)), H = o.height || 176, ml = 30, mr = 58, top = 16, bot = 22;
  const vals = ev.cells.filter(isNum).map((x) => x / 100), hi = clamp(Math.ceil(Math.max(2, ...vals) * 2) / 2, 2, 4);
  const Y = (r) => top + (1 - Math.min(r, hi) / hi) * (H - top - bot), y0 = Y(0);
  const svg = svgEl(W, H, { role: 'img', 'aria-label': `Each candle's OI ${o.kind === 'add' ? 'addition' : 'reduction'} against its own average` });
  const hue = o.kind === 'add' ? 'oiadd' : 'oired';
  for (const t of [0, 1, 2, 3, 4].filter((q) => q <= hi)) {
    if (t === 0) s('line', { x1: ml, y1: Y(t), x2: W - mr, y2: Y(t), style: `stroke:${v('line2')};stroke-width:1` }, svg);
    text(svg, ml - 6, Y(t) + 3, t ? `${t}×` : '0', { textAnchor: 'end' });
  }
  const slot = (W - ml - mr) / K, bw = clamp(slot * 0.7, 2, 22), X = (i) => ml + slot * (i + 0.5);
  let lastIdx = -1;
  ev.cells.forEach((x, i) => {
    const x0 = X(i) - bw / 2;
    if (x == null) { s('rect', { x: x0 + 0.5, y: Y(1), width: Math.max(1, bw - 1), height: y0 - Y(1), rx: 2, style: `fill:none;stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 2` }, svg); return; }
    lastIdx = i;
    const r = x / 100;
    if (r <= 0) return;
    const on = x > ev.thr;
    s('path', { d: roundTop(x0, Y(r), bw, y0 - Y(r), Math.min(2.5, bw / 2)), style: `fill:${on ? v(hue) : mixc('ink3', 38)}` }, svg);
    if (r > hi) s('rect', { x: x0, y: top - 3, width: bw, height: 2, style: `fill:${v('ink')}` }, svg);
  });
  // the average line, labelled at the right
  s('line', { x1: ml, y1: Y(1), x2: W - mr + 6, y2: Y(1), style: `stroke:${v('ink2')};stroke-width:1.2;stroke-dasharray:4 3` }, svg);
  text(svg, W - mr + 10, Y(1) + 3.5, '1.0× avg', { font: '500 10px/1 Rubik, Inter, sans-serif', fill: v('ink2') });
  // the latest candle read, called out
  if (lastIdx >= 0 && isNum(ev.cells[lastIdx])) {
    const r = ev.cells[lastIdx] / 100, lx = X(lastIdx), ly = Y(r);
    const lab = `${r.toFixed(2)}×`, bw2 = 40, bx = clamp(lx - bw2 / 2, ml, W - bw2 - 2), by = Math.max(0, ly - 26);
    s('rect', { x: bx, y: by, width: bw2, height: 17, rx: 5, style: `fill:${ev.cells[lastIdx] > ev.thr ? v(hue) : v('ink2')}` }, svg);
    text(svg, bx + bw2 / 2, by + 12, lab, { textAnchor: 'middle', font: "700 11px/1 Rubik, Inter, sans-serif", fill: v('onstrong') });
  }
  text(svg, X(0), H - 5, hhmm(o.open), { textAnchor: 'start' });
  // candles are named by their start, as on TradingView: the last bar is the candle that starts at this time
  if (K > 1) text(svg, X(K - 1), H - 5, hhmm(o.open + (K - 1) * o.tf), { textAnchor: 'end' });
  // hover
  for (let i = 0; i < K; i++) {
    const hit = s('rect', { x: ml + slot * i, y: 0, width: slot, height: H, style: 'fill:transparent' }, svg);
    hit.addEventListener('pointermove', (e) => {
      const x = ev.cells[i], t0 = hhmm(o.open + i * o.tf), t1 = hhmm(Math.min(o.close ?? Infinity, o.open + (i + 1) * o.tf));
      tip.show(e, `${t0}–${t1}`, [{ color: x == null ? null : x > ev.thr ? v(hue) : v('ink3'), label: o.kind === 'add' ? 'OI added %' : 'OI reduced %', value: x == null ? 'not uploaded' : `${Math.round(x)} · ${(x / 100).toFixed(2)}× average` }],
        x == null ? 'No scan read this candle.' : x > ev.thr ? 'Qualifies: above its own average.' : 'Read, below its average.');
    });
    hit.addEventListener('pointerleave', () => tip.hide());
  }
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- one stock's day in two charts (stock card bento)
/** Shared frame for the two stock-card charts: one slot per candle of the whole session, so both charts line up
 * candle for candle and the day does not stretch as it fills. Returns the x helpers and draws the time axis. */
function candleFrame(svg, o, W, H, ml, mr) {
  const N = Math.max(1, Math.round((o.close - o.open) / o.tf)), slot = (W - ml - mr) / N;
  const X = (i) => ml + slot * (i + 0.5), XM = (m) => ml + ((m - o.open) / (o.close - o.open)) * (W - ml - mr);
  for (const m of hourTicks(o.open, o.close).filter((x) => x % 60 === 0)) {
    text(svg, XM(m), H - 3, hhmm(m), { textAnchor: 'middle', font: `500 9px/1 ${MONO}` });
  }
  return { N, slot, X };
}
/** A crosshair that snaps to each candle across the whole chart, with dots on the given lines. */
function candleHover(svg, o, f, H, dots, tipFn) {
  const xh = s('line', { y1: 2, y2: H - 16, style: `stroke:${v('ink2')};stroke-width:1;opacity:0;pointer-events:none;stroke-dasharray:2 2` }, svg);
  const ds = dots.map((d) => s('circle', { r: 3.6, style: `fill:${v('surface')};stroke:${d.color};stroke-width:2;opacity:0;pointer-events:none` }, svg));
  const hide = () => { xh.style.opacity = '0'; ds.forEach((c) => { c.style.opacity = '0'; }); tip.hide(); };
  for (let i = 0; i < o.K; i++) {
    const x = f.X(i), hit = s('rect', { x: x - f.slot / 2, y: 0, width: f.slot, height: H, style: 'fill:transparent' }, svg);
    hit.addEventListener('pointermove', (ev) => {
      xh.setAttribute('x1', x); xh.setAttribute('x2', x); xh.style.opacity = '.75';
      dots.forEach((d, k) => { const y = d.y(i); if (y == null) { ds[k].style.opacity = '0'; return; } ds[k].setAttribute('cx', x); ds[k].setAttribute('cy', y); ds[k].style.opacity = '1'; });
      const [t, rows, note] = tipFn(i); tip.show(ev, t, rows, note);
    });
    hit.addEventListener('pointerleave', hide);
  }
}
const candleName = (o, i) => `${hhmm(o.open + i * o.tf)}–${hhmm(Math.min(o.close, o.open + (i + 1) * o.tf))}`;
const pctAvg = (x) => (x == null ? 'not uploaded' : `${Math.round(x)}% of average`);

/** Price and OI, candle by candle. Top: Price % on the day with yesterday's high, low and VWAP drawn in where they
 * fall. Middle: a ribbon with the build-up type at each candle. Bottom: OI added above the line and OI reduced
 * below it, each candle against its own average (100% = the dashed line); coloured when above average.
 * o: { K, open, close, tf, price[K], add[K], red[K], thr, type[K] {name,color}, levels [{tag,pct}], height } */
export function stockDayChart(el, o) {
  const W = Math.max(260, widthOf(el, 520)), ml = 48, mr = 34, PT = 6, PH = o.priceH || 80, RG = 7, RH = 6, BH = o.oiH || 76;
  const RT = PT + PH + RG, BT = RT + RH + RG, H = BT + BH + 18;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Price % and each candle’s OI added and reduced through the day' });
  const f = candleFrame(svg, o, W, H, ml, mr);
  // ---- price band
  const pv = o.price.filter(isNum);
  let lo = Math.min(0, ...pv), hi = Math.max(0, ...pv);
  const span0 = Math.max(hi - lo, 1);
  const lv = (o.levels || []).filter((q) => isNum(q.pct) && q.pct > lo - span0 * 0.6 && q.pct < hi + span0 * 0.6);
  for (const q of lv) { lo = Math.min(lo, q.pct); hi = Math.max(hi, q.pct); }
  const sp = Math.max(hi - lo, 1), pad = sp * 0.08; lo -= pad; hi += pad;
  const Yp = (q) => PT + (1 - (q - lo) / (hi - lo)) * PH;
  const step = niceStep(hi - lo, 3);
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
    const tt = Number(t.toFixed(6));
    text(svg, ml - 7, Yp(tt) + 3, tt === 0 ? '0' : rawSigned(tt, Math.abs(step) < 1 ? 1 : 0, '%'), { textAnchor: 'end' });
  }
  s('line', { x1: ml, y1: Yp(0), x2: W - mr, y2: Yp(0), style: `stroke:${v('line2')};stroke-width:1` }, svg);
  for (const q of lv) {
    const y = Yp(q.pct), c = q.tag === 'Open' ? v('price') : q.tag === 'PDV' ? v('ink3') : q.tag === 'PDH' ? v('up') : v('down');
    s('line', { x1: ml, y1: y, x2: W - mr + 4, y2: y, style: `stroke:${c};stroke-width:1;stroke-dasharray:5 4;opacity:.75` }, svg);
    text(svg, W - mr + 7, y + 3.2, q.tag, { font: `700 9px/1 ${MONO}`, fill: c });
  }
  const pts = o.price.map((q, i) => (isNum(q) ? [f.X(i), Yp(q)] : null));
  signedSeries(svg, pts, Yp(0), { width: 2, fillPct: 13 });
  const e = lastPt(pts), lp = pv[pv.length - 1];
  if (e) s('circle', { cx: e[0], cy: e[1], r: 3, style: `fill:${lp >= 0 ? v('up') : v('down')};stroke:${v('surface')};stroke-width:1.5` }, svg);
  // ---- build-up type ribbon
  const rw = Math.max(2, f.slot - 2);
  for (let i = 0; i < f.N; i++) {
    const ty = i < o.K ? o.type[i] : null;
    s('rect', { x: f.X(i) - rw / 2, y: RT, width: rw, height: RH, rx: 2, style: ty ? `fill:${ty.color}` : `fill:${v('grid')}` }, svg);
  }
  text(svg, ml - 7, RT + RH - 0.5, 'type', { textAnchor: 'end', font: '500 8.5px/1 Rubik, Inter, sans-serif' });
  // ---- OI added (up) and reduced (down), against each candle's own average
  // the band is shared between additions and reductions in proportion to how big each side gets today
  const mx = (arr) => clamp(Math.max(150, ...arr.filter(isNum)), 150, 600), Mu = mx(o.add), Md = mx(o.red);
  const upShare = clamp(Mu / (Mu + Md), 0.32, 0.7), mid = BT + 3 + (BH - 6) * upShare;
  const M = Math.max(Mu, Md), Yb = (x) => Math.min(x, M) * Math.min((mid - BT - 3) / Mu, (BT + BH - 3 - mid) / Md);
  s('rect', { x: ml, y: BT, width: W - ml - mr, height: BH, rx: 6, style: `fill:${mixc('ink3', 4)}` }, svg);
  const bw = clamp(f.slot * 0.62, 2, 18), r = Math.min(2.5, bw / 2);
  const bar = (i, x, up) => {
    const x0 = f.X(i) - bw / 2, hue = up ? 'oiadd' : 'oired';
    if (x == null) { if (i < o.K) s('rect', { x: x0 + 0.5, y: up ? mid - Yb(100) : mid + 0.5, width: Math.max(1, bw - 1), height: Yb(100), rx: 2, style: `fill:none;stroke:${v('line2')};stroke-dasharray:2 2` }, svg); return; }
    if (x <= 0) return;
    const hgt = Yb(x);
    s('path', { d: up ? roundTop(x0, mid - 0.5 - hgt, bw, hgt, r) : roundBottom(x0, mid + 0.5, bw, hgt, r), style: `fill:${oiShade(hue, x, o.big)}` }, svg);
    if (x > (up ? Mu : Md)) s('rect', { x: x0, y: up ? BT + 1 : BT + BH - 3, width: bw, height: 2, style: `fill:${v('ink')}` }, svg);
  };
  for (let i = 0; i < o.K; i++) { bar(i, o.add[i], true); bar(i, o.red[i], false); }
  s('line', { x1: ml, y1: mid, x2: W - mr, y2: mid, style: `stroke:${v('line2')};stroke-width:1` }, svg);
  for (const sg of [1, -1]) s('line', { x1: ml, y1: mid - sg * Yb(100), x2: W - mr, y2: mid - sg * Yb(100), style: `stroke:${v('ink2')};stroke-width:1;stroke-dasharray:4 3;opacity:.7` }, svg);
  text(svg, ml - 7, BT + 10, 'added', { textAnchor: 'end', font: '600 9px/1 Rubik, Inter, sans-serif', fill: v('oiadd') });
  text(svg, ml - 7, BT + BH - 3, 'reduced', { textAnchor: 'end', font: '600 9px/1 Rubik, Inter, sans-serif', fill: v('oired') });
  text(svg, W - mr + 7, mid - Yb(100) + 3, 'avg', { font: '500 9px/1 Rubik, Inter, sans-serif' });
  text(svg, W - mr + 7, mid + Yb(100) + 3, 'avg', { font: '500 9px/1 Rubik, Inter, sans-serif' });
  // the largest addition and reduction, called out
  const callout = (arr, up) => {
    let k = -1; arr.forEach((x, i) => { if (isNum(x) && x > o.thr && (k < 0 || x > arr[k])) k = i; });
    if (k < 0) return;
    const lab = `${Math.round(arr[k])}%`, w = lab.length * 6.4 + 10, x = clamp(f.X(k) - w / 2, ml, W - mr - w);
    const y = up ? Math.max(BT + 1, mid - Yb(arr[k]) - 19) : Math.min(BT + BH - 17, mid + Yb(arr[k]) + 3);
    const fits = up ? mid - Yb(arr[k]) - 19 >= BT + 1 : mid + Yb(arr[k]) + 3 <= BT + BH - 17;
    const xx = fits ? x : clamp(f.X(k) + bw / 2 + 3, ml, W - mr - w);
    s('rect', { x: xx, y, width: w, height: 15, rx: 4, style: `fill:${v(up ? 'oiadd' : 'oired')}` }, svg);
    text(svg, xx + w / 2, y + 11, lab, { textAnchor: 'middle', font: "700 10px/1 Rubik, Inter, sans-serif", fill: v('onstrong') });
  };
  callout(o.add, true); callout(o.red, false);
  candleHover(svg, o, f, H, [{ color: v('ink2'), y: (i) => (isNum(o.price[i]) ? Yp(o.price[i]) : null) }], (i) => {
    const p = o.price[i], ty = o.type[i];
    return [candleName(o, i), [
      { color: isNum(p) ? v(p >= 0 ? 'up' : 'down') : null, label: 'Price %', value: isNum(p) ? fmtPx(p) : 'n/a' },
      ...(() => { const op = (o.levels || []).find((q) => q.tag === 'Open')?.pct; return isNum(p) && isNum(op) ? [{ label: 'O→C', value: fmtPx(100 * ((1 + p / 100) / (1 + op / 100) - 1)) }] : []; })(),
      { color: isNum(o.add[i]) && o.add[i] > 0 ? oiShade('oiadd', o.add[i], o.big) : v('ink3'), label: 'OI added', value: pctAvg(o.add[i]) },
      { color: isNum(o.red[i]) && o.red[i] > 0 ? oiShade('oired', o.red[i], o.big) : v('ink3'), label: 'OI reduced', value: pctAvg(o.red[i]) },
      { color: ty ? ty.color : null, label: 'Build-up type', value: ty ? ty.name : 'none' }],
    isNum(o.add[i]) && o.add[i] >= (o.big || 200) ? 'A big spike: at least twice its usual addition.' : isNum(o.add[i]) && o.add[i] > o.thr ? 'Above its own average.' : null];
  });
  el.replaceChildren(svg);
}

/** Net OI % and RVOL on one chart. Net OI is the shaded area (left scale); RVOL is the violet line (right scale)
 * with its 'busier than usual' level dashed; candles where RVOL is above that level are lightly tinted.
 * o: { K, open, close, tf, oi[K], rvol[K], thr, height } */
export function oiRvolChart(el, o) {
  const W = Math.max(260, widthOf(el, 520)), H = o.height || 112, ml = 48, mr = 34, PT = 6, PB = 18, PH = H - PT - PB;
  const svg = svgEl(W, H, { role: 'img', 'aria-label': 'Net OI % and RVOL through the day' });
  const f = candleFrame(svg, o, W, H, ml, mr);
  // left scale: net OI %, a black line
  const ov = o.oi.filter(isNum);
  let lo = Math.min(0, ...ov), hi = Math.max(0, ...ov);
  const sp = Math.max(hi - lo, 1); lo -= sp * 0.1; hi += sp * 0.1;
  const Yo = (q) => PT + (1 - (q - lo) / (hi - lo)) * PH, step = niceStep(hi - lo, 2);
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
    const tt = Number(t.toFixed(6));
    if (tt === 0) s('line', { x1: ml, y1: Yo(tt), x2: W - mr, y2: Yo(tt), style: `stroke:${v('line2')};stroke-width:1` }, svg);
    text(svg, ml - 7, Yo(tt) + 3, tt === 0 ? '0' : rawSigned(tt, Math.abs(step) < 1 ? 1 : 0, '%'), { textAnchor: 'end', fill: v('ink') });
  }
  // right scale: RVOL, a purple line
  const rv = o.rvol.filter(isNum);
  let rlo = Math.min(...rv, o.thr), rhi = Math.max(...rv, o.thr);
  const rsp = Math.max(rhi - rlo, 60); rlo = Math.max(0, rlo - rsp * 0.12); rhi += rsp * 0.12;
  const Yr = (q) => PT + (1 - (q - rlo) / (rhi - rlo)) * PH, rstep = niceStep(rhi - rlo, 2);
  for (let t = Math.ceil(rlo / rstep) * rstep; t <= rhi; t += rstep) text(svg, W - mr + 7, Yr(t) + 3, String(Math.round(t)), { fill: v('rvol') });
  const op = o.oi.map((q, i) => (isNum(q) ? [f.X(i), Yo(q)] : null)), rp = o.rvol.map((q, i) => (isNum(q) ? [f.X(i), Yr(q)] : null));
  lineOf(svg, rp, v('rvol'), 2);
  lineOf(svg, op, v('ink'), 2);
  const e1 = lastPt(op), e2 = lastPt(rp);
  if (e2) s('circle', { cx: e2[0], cy: e2[1], r: 3, style: `fill:${v('rvol')};stroke:${v('surface')};stroke-width:1.5` }, svg);
  if (e1) s('circle', { cx: e1[0], cy: e1[1], r: 3, style: `fill:${v('ink')};stroke:${v('surface')};stroke-width:1.5` }, svg);
  candleHover(svg, o, f, H, [
    { color: v('ink'), y: (i) => (isNum(o.oi[i]) ? Yo(o.oi[i]) : null) },
    { color: v('rvol'), y: (i) => (isNum(o.rvol[i]) ? Yr(o.rvol[i]) : null) }], (i) => [candleName(o, i), [
    { color: v('ink'), label: 'Net OI %', value: isNum(o.oi[i]) ? fmtSigned(o.oi[i], 2, '%') : 'n/a' },
    { color: v('rvol'), label: 'RVOL', value: isNum(o.rvol[i]) ? `${Math.round(o.rvol[i])} · ${(o.rvol[i] / 100).toFixed(1)}×` : 'n/a' }],
  isNum(o.rvol[i]) && o.rvol[i] > o.thr ? 'Busier than usual for this time of day.' : null]);
  el.replaceChildren(svg);
}

// ---------------------------------------------------------------- vital sign day-lines (Pulse)
/** One vital sign through the day, drawn on a time axis from the open. Works for both windows:
 *  Up to     every scan from the open to the one in view, in full colour;
 *  Snapshot  the same day in a faint ghost for context, with only the picked scans in full colour.
 * o: { kind: 'share' | 'cols' | 'line' | 'dual', ts[] (scan indices), xs[] (minute of each scan), open, close, tf,
 *      values[] (share/line) | cols[] [up, down] | oi[] + rvol[] (dual), color, ref, minSpan, picks (Set|null),
 *      height, label, tip(t) -> [title, rows, note], onPick(t) } */
export function vitalChart(el, o) {
  const expanded = !!o.expanded;
  const W = widthOf(el, 240, expanded ? 1 : 120), H = o.height || 64;
  const PT = expanded ? 9 : 4, PB = expanded ? 24 : 16, PH = Math.max(1,H - PT - PB);
  const PL = o.kind === 'oi-combo' ? 46 : expanded ? 35 : 2, PR = expanded ? 12 : 2;
  const svg = svgEl(W, H, { class: 'vchart', role: 'img', 'aria-label': o.label || '' });
  svg.style.overflow = 'visible';
  const span = Math.max(o.tf || 15, o.close - o.open);
  const X = (m) => PL + ((m - o.open) / span) * (W - PL - PR);
  const XT = (i) => X(o.xs[i] + (o.tf || 15) / 2);
  const on = (i) => !o.picks || o.picks.has(o.ts[i]);
  const ghost = !!o.picks;
  const GH = 0.28;
  // the time axis: hour labels along the bottom (no grid lines)
  let lastTick = -Infinity;
  for (const m of hourTicks(o.open, o.open + span).filter((x) => x % 60 === 0)) {
    const tx = expanded ? clamp(X(m), 17, W - 17) : X(m);
    if ((expanded || o.kind === 'oi-combo') && tx - lastTick < (expanded ? 40 : 34)) continue;
    text(svg, tx, H - (expanded ? 5 : 2), hhmm(m), { textAnchor: 'middle', font: `500 ${expanded ? 11 : o.kind === 'oi-combo' ? 10.5 : 8.5}px/1 ${MONO}` });
    lastTick = tx;
  }
  const n = o.ts.length;
  const ys = [];   // [values, Y, color] of each drawn series, for the crosshair dots
  const fadeGroup = () => { const g = s('g', { style: `opacity:${GH}` }, svg); return g; };
  const axisLabel = (q,y) => text(svg, PL-6, y+3.5, q, { textAnchor:'end', font:`500 10.5px/1 ${MONO}`, fill:v('ink2') });
  const gridLine = y => s('line',{x1:PL,y1:y,x2:W-PR,y2:y,style:`stroke:${v('line')};stroke-width:1`},svg);
  if (o.kind === 'cols') {
    const observed = o.cols.flatMap(q => q ? q.filter(isNum) : []);
    const m = Math.max(1, ...observed);
    const slot = ((o.tf || 15) / span) * (W - PL - PR), bw = expanded ? Math.max(0,Math.min(slot*.72,22)) : clamp(slot * 0.66, 2, 16), mid = PT + PH / 2, hh = PH / 2 - 1;
    if (expanded && observed.length) {
      gridLine(mid-hh); gridLine(mid+hh);
      axisLabel('+'+m,mid-hh); axisLabel('0',mid); axisLabel('−'+m,mid+hh);
    }
    s('line', { x1: PL, y1: mid, x2: W - PR, y2: mid, style: `stroke:${v('line2')};stroke-width:1` }, svg);
    if (expanded && !observed.length) text(svg,(PL+W-PR)/2,mid-10,'Awaiting comparable candles',{textAnchor:'middle',font:`500 11px/1 ${MONO}`});
    o.cols.forEach((q, i) => {
      if (!q) return;
      const g = on(i) ? svg : fadeGroup(), x = XT(i) - bw / 2, upMaj = q[0] >= q[1], r = Math.min(2, bw / 2);
      const hu = (q[0] / m) * hh, hd = (q[1] / m) * hh;
      const up = expanded ? (on(i)?v('up'):v('ink3')) : upMaj ? v('up') : mixc('up', 38, v('surface'));
      const down = expanded ? (on(i)?v('down'):v('ink3')) : !upMaj ? v('down') : mixc('down', 38, v('surface'));
      if (hu > 0) s('path', { d: roundTop(x, mid - 0.5 - hu, bw, hu, r), style: `fill:${up}` }, g);
      if (hd > 0) s('path', { d: roundBottom(x, mid + 0.5, bw, hd, r), style: `fill:${down}` }, g);
    });
  } else if (o.kind === 'oi-combo') {
    // Three non-overlapping lanes on the same candle axis: price, net OI, diverging event counts.
    const lineH = Math.floor(PH * .22), gap = 6, barsTop = PT + 2 * (lineH + gap);
    const mid = (barsTop + PT + PH) / 2, half = Math.max(1, (PT + PH - barsTop) / 2 - 1);
    const label = (name, y, color = v('ink2')) => text(svg, 0, y, name, { fill: color, font: `600 11.5px/1 ${MONO}` });
    const lane = (arr, top, color, name) => {
      label(name, top + 11, color);
      const q = arr.filter(isNum);
      if (!q.length) { text(svg, PL + 4, top + 11, 'Unavailable', {font: `500 11px/1 ${MONO}`}); return; }
      let lo = Math.min(0, ...q), hi = Math.max(0, ...q);
      const span0 = Math.max(.6, hi - lo), c = (hi + lo) / 2;
      lo = c - span0 * .6; hi = c + span0 * .6;
      const Y = x => top + (1 - (x - lo) / (hi - lo)) * lineH;
      s('line', { x1: PL, y1: Y(0), x2: W - PR, y2: Y(0), style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 3` }, svg);
      const pts = arr.map((x, i) => isNum(x) ? [XT(i), Y(x)] : null);
      const live = pts.map((p, i) => on(i) ? p : null);
      if (ghost) lineOf(fadeGroup(), pts, v('ink3'), 1.5);
      lineOf(svg, live, color, 1.8);
      if (ghost) live.forEach(p => { if (p) s('circle', {cx:p[0], cy:p[1], r:2.3, style:`fill:${color}`}, svg); });
      const e = lastPt(live);
      if (e) s('circle', {cx:e[0],cy:e[1],r:2.8,style:`fill:${color};stroke:${v('surface')};stroke-width:1.1`}, svg);
      ys.push([arr,Y,color]);
    };
    lane(o.price, PT, v('price'), 'Price %');
    lane(o.oi, PT + lineH + gap, v('ink'), 'Net OI %');
    const max = Math.max(1, ...o.cols.flatMap(q => q ? q.filter(isNum) : []));
    const slot = ((o.tf || 15) / span) * (W - PL - PR), bw = clamp(slot * .66, 1.5, 16);
    // Signed count axis identifies event columns without a footer legend.
    text(svg, PL - 3, mid + 3, '0', {textAnchor:'end'});
    text(svg, PL - 3, barsTop + 6, '+' + max, {textAnchor:'end'});
    text(svg, PL - 3, PT + PH, '−' + max, {textAnchor:'end'});
    s('line', {x1:PL,y1:mid,x2:W-PR,y2:mid,style:`stroke:${v('line2')};stroke-width:1`}, svg);
    o.cols.forEach((q,i) => {
      if (!q) return;
      const x = XT(i)-bw/2, g = on(i) ? svg : fadeGroup(), radius = Math.min(1.5,bw/2);
      const u = q[0], d = q[1], hu = isNum(u) ? u/max*half : 0, hd = isNum(d) ? d/max*half : 0;
      if (hu > 0) s('path',{d:roundTop(x,mid-.5-hu,bw,hu,radius),style:`fill:${on(i)?v('oiadd'):v('ink3')}`},g);
      if (hd > 0) s('path',{d:roundBottom(x,mid+.5,bw,hd,radius),style:`fill:${on(i)?v('oired'):v('ink3')}`},g);
    });
  } else if (o.kind === 'dual') {
    const scale = (arr, minSpan, ref) => {
      const num = arr.filter(isNum).concat(isNum(ref) ? [ref] : []);
      if (!num.length) return null;
      let lo = Math.min(...num), hi = Math.max(...num);
      const sp = Math.max(hi - lo, minSpan), c = (hi + lo) / 2; lo = c - sp / 2 - sp * 0.1; hi = c + sp / 2 + sp * 0.1;
      return (q) => PT + (1 - (q - lo) / (hi - lo || 1)) * PH;
    };
    const Yr = scale(o.rvol, o.rvolSpan || 40, o.ref), Yo = scale(o.oi, o.oiSpan || 0.6, 0);
    if (Yr && isNum(o.ref)) s('line', { x1: PL, y1: Yr(o.ref), x2: W - PR, y2: Yr(o.ref), style: `stroke:${mixc('rvol', 55)};stroke-width:1;stroke-dasharray:3 3` }, svg);
    const draw = (arr, Y, color, width) => {
      if (!Y) return;
      const pts = arr.map((q, i) => (isNum(q) ? [XT(i), Y(q)] : null));
      if (ghost) lineOf(fadeGroup(), pts, color, width);
      lineOf(svg, pts.map((p, i) => (on(i) ? p : null)), color, width);
      if (ghost) pts.forEach((p, i) => { if (p && on(i)) s('circle', { cx: p[0], cy: p[1], r: 2.6, style: `fill:${color}` }, svg); });
      const e = lastPt(pts.map((p, i) => (on(i) ? p : null)));
      if (e) s('circle', { cx: e[0], cy: e[1], r: 3, style: `fill:${color};stroke:${v('surface')};stroke-width:1.5` }, svg);
    };
    draw(o.rvol, Yr, v('rvol'), 1.8);
    draw(o.oi, Yo, v('ink'), 1.8);
    if (Yr) ys.push([o.rvol, Yr, v('rvol')]);
    if (Yo) ys.push([o.oi, Yo, v('ink')]);
  } else {
    const vals = o.values, num = vals.filter(isNum);
    if (num.length) {
      let lo, hi;
      if (o.domain) [lo, hi] = o.domain;
      else {
        lo = Math.min(...num, ...(isNum(o.ref) ? [o.ref] : [])); hi = Math.max(...num, ...(isNum(o.ref) ? [o.ref] : []));
        const sp = Math.max(hi - lo, o.minSpan || 0.0001), c = (hi + lo) / 2; lo = c - sp / 2 - sp * 0.1; hi = c + sp / 2 + sp * 0.1;
      }
      const Y = (q) => PT + (1 - (q - lo) / (hi - lo || 1)) * PH;
      const pts = vals.map((q, i) => (isNum(q) ? [XT(i), Y(q)] : null)), live = pts.map((p, i) => (on(i) ? p : null));
      if (o.kind === 'share') {
        const y0 = Y(o.mid ?? 50);
        if (expanded) {
          for (const q of [0,25,75,100]) gridLine(Y(q));
          for (const q of [0,50,100]) axisLabel(q+'%',Y(q));
        }
        s('line', { x1: PL, y1: y0, x2: W - PR, y2: y0, style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 2` }, svg);
        if (ghost) signedSeries(fadeGroup(), pts, y0, { width: expanded?2:1.5, fillPct: 14, ...(expanded?{up:v('ink3'),down:v('ink3')}:{}) });
        if (!ghost) signedSeries(svg, pts, y0, { width: expanded?2.4:1.8, fillPct: expanded?25:20 });
        live.forEach((p) => { if (p && ghost) s('circle', { cx: p[0], cy: p[1], r: expanded?3.2:2.8, style: `fill:${p[1] <= y0 ? v('up') : v('down')}` }, svg); });
        const e = lastPt(live);
        if (e) s('circle', { cx: e[0], cy: e[1], r: expanded?4:3, style: `fill:${e[1] <= y0 ? v('up') : v('down')};stroke:${v('surface')};stroke-width:1.5` }, svg);
      } else {
        if (isNum(o.ref)) s('line', { x1: PL, y1: Y(o.ref), x2: W - PR, y2: Y(o.ref), style: `stroke:${v('line2')};stroke-width:1;stroke-dasharray:2 2` }, svg);
        if (ghost) lineOf(fadeGroup(), pts, o.color || v('ink2'), 1.6);
        lineOf(svg, live, o.color || v('ink2'), 1.8);
        if (ghost) live.forEach((p) => { if (p) s('circle', { cx: p[0], cy: p[1], r: 2.6, style: `fill:${o.color || v('ink2')}` }, svg); });
        const e = lastPt(live);
        if (e) s('circle', { cx: e[0], cy: e[1], r: 3, style: `fill:${o.color || v('ink2')};stroke:${v('surface')};stroke-width:1.5` }, svg);
      }
    }
  }
  // rich hover (8 Dec 2026, Arhaan; Participation): a solid crosshair with a dot on each line, the candle's time in a
  // capsule on top of the crosshair, and a small readout card just below the whole card (it covers nothing in the card).
  // The readout is one fixed element on <body>, so no card's overflow can clip it.
  // o.read(t, i) -> { time, rows: [{ label, value, tone, delta?, deltaTone? }] }
  if (o.read && n) {
    const xg = s('g', { style: 'opacity:0;pointer-events:none;transition:opacity .12s' }, svg);
    const bandWidth = Math.max(5, ((o.tf || 15) / span) * (W - PL - PR));
    const band = o.kind === 'oi-combo' ? s('rect',{ y: PT, width:bandWidth, height:PH, style:`fill:${v('ink')};opacity:.06` },xg) : null;
    const xl = s('line', { y1: PT - 2, y2: PT + PH + 1, style: `stroke:${v('ink')};stroke-width:1;opacity:.55` }, xg);
    const dots = ys.map(([, , c]) => s('circle', { r: 4, style: `fill:${c};stroke:${v('surface')};stroke-width:2` }, xg));
    const halo = ys.map(([, , c]) => s('circle', { r: 8, style: `fill:${c};opacity:.16` }, xg));
    ys.forEach((_, k) => xg.insertBefore(halo[k], dots[k]));
    const cap = h('div', { class: 'vx-time', 'aria-hidden': 'true' });
    let card = document.getElementById('vx-read');
    if (!card) { card = h('div', { id: 'vx-read', class: 'vx-read', role: 'status', 'aria-live': 'polite' }); document.body.append(card); window.addEventListener('scroll', () => card.classList.remove('on'), { passive: true }); }
    card.classList.remove('on');
    const host = el.closest('.vtile') || el;
    const hit = s('rect', { x: 0, y: 0, width: W, height: H, style: `fill:transparent;cursor:${o.onPick ? 'pointer' : 'crosshair'}` }, svg);
    const near = (ev) => {
      const r = svg.getBoundingClientRect(), x = ((ev.clientX - r.left) / Math.max(1, r.width)) * W;
      let best = 0;
      for (let i = 1; i < n; i++) if (Math.abs(XT(i) - x) < Math.abs(XT(best) - x)) best = i;
      return best;
    };
    let last = -1;
    const uid = Math.random();
    const place = (node, cx) => {   // the time capsule: centred on the crosshair, kept inside the chart box
      const bw = el.clientWidth, w = node.offsetWidth;
      node.style.left = `${clamp(cx - w / 2, 0, Math.max(0, bw - w))}px`;
    };
    const placeCard = (px) => {     // the readout: under the card, centred on the crosshair, kept inside the card's width
      const hr = host.getBoundingClientRect(), er = el.getBoundingClientRect(), w = card.offsetWidth;
      const cx = er.left + px, left = clamp(cx - w / 2, Math.max(8,hr.left), Math.max(Math.max(8,hr.left),Math.min(window.innerWidth-w-8,hr.right-w)));
      const above = hr.bottom + 10 + card.offsetHeight > window.innerHeight - 8 && hr.top > card.offsetHeight + 18;
      card.classList.toggle('above',above);
      card.style.left = `${left}px`; card.style.top = `${above ? hr.top-card.offsetHeight-10 : hr.bottom+10}px`;
      card.style.setProperty('--ax', `${clamp(cx - left, 12, w - 12)}px`);
    };
    const show = (i) => {
      const x = XT(i), px = (x / W) * el.clientWidth;
      if (band) band.setAttribute('x', x - bandWidth / 2);
      xl.setAttribute('x1', x); xl.setAttribute('x2', x);
      ys.forEach(([arr, Y], k) => {
        const q = arr[i], ok = isNum(q);
        for (const c of [dots[k], halo[k]]) { c.style.display = ok ? '' : 'none'; if (ok) { c.setAttribute('cx', x); c.setAttribute('cy', Y(q)); } }
      });
      xg.style.opacity = '1';
      if (i !== last || card.dataset.owner !== String(uid)) {
        last = i; card.dataset.owner = String(uid);
        const r = o.read(o.ts[i], i);
        cap.textContent = r.time;
        card.classList.toggle('oi-combo-read',o.kind === 'oi-combo');
        card.replaceChildren(...(o.kind === 'oi-combo' ? [h('div',{class:'vx-heading',text:r.time})] : []),
          ...r.rows.map((q) => h('div', { class: 'vx-row ' + (q.tone || '') },
            h('i'), h('span', { class: 'vx-l', text: q.label }), h('b', { text: q.value }),
            q.delta ? h('em', { class: q.deltaTone || '', text: q.delta }) : null)),
          ...(r.groups || []).filter(g => g.names.length).map(g => h('div',{class:'vx-stock-group'},
            h('span',{class:'vx-stock-title',text:g.label}),
            h('div',{class:'lx-names '+g.tone},...g.names.slice(0,4).map(sym=>h('span',{text:sym})),
              g.names.length>4?h('em',{text:'+'+(g.names.length-4)}):null))).filter(Boolean));
      }
      cap.classList.add('on'); card.classList.add('on');
      place(cap, px); placeCard(px);
    };
    const hideX = () => { xg.style.opacity = '0'; cap.classList.remove('on'); card.classList.remove('on'); };
    hit.addEventListener('pointermove', (ev) => { ev.stopPropagation(); tip.hide(); show(near(ev)); });
    hit.addEventListener('pointerleave', hideX);
    if (o.onPick) hit.addEventListener('click', (ev) => { ev.stopPropagation(); o.onPick(o.ts[near(ev)]); });
    el.replaceChildren(svg, cap);
    return;
  }
  // hover: a crosshair that snaps to the nearest scan; the tooltip names the scan and its readings
  if (o.tip && n) {
    const bandW = Math.max(3, ((o.tf || 15)/span)*(W-PL-PR));
    const band = expanded ? s('rect',{y:PT,width:bandW,height:PH,style:`fill:${v('ink')};opacity:0;pointer-events:none`},svg) : null;
    const xh = s('line', { y1: PT, y2: PT + PH, style: `stroke:${v('ink2')};stroke-width:1;opacity:0;pointer-events:none;stroke-dasharray:2 2` }, svg);
    const hit = s('rect', { x: 0, y: 0, width: W, height: H, style: `fill:transparent;cursor:${o.onPick ? 'pointer' : 'default'}` }, svg);
    const near = (ev) => {
      const r = svg.getBoundingClientRect(), x = ((ev.clientX - r.left) / Math.max(1, r.width)) * W;
      let best = 0;
      for (let i = 1; i < n; i++) if (Math.abs(XT(i) - x) < Math.abs(XT(best) - x)) best = i;
      return best;
    };
    hit.addEventListener('pointermove', (ev) => {
      ev.stopPropagation();
      const i = near(ev);
      if (band) { band.setAttribute('x',XT(i)-bandW/2); band.style.opacity='.06'; }
      xh.setAttribute('x1', XT(i)); xh.setAttribute('x2', XT(i)); xh.style.opacity = '.7';
      const [t, rows, note] = o.tip(o.ts[i], on(i)); tip.show(ev, t, rows, note);
    });
    hit.addEventListener('pointerleave', () => { if (band) band.style.opacity='0'; xh.style.opacity = '0'; tip.hide(); });
    if (o.onPick) hit.addEventListener('click', (ev) => { ev.stopPropagation(); o.onPick(o.ts[near(ev)]); });
  }
  el.replaceChildren(svg);
}
