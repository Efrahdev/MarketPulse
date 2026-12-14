// Relative Strength scatter (15 Dec 2026; presentation only). One faithful 2-D chart of the reading on screen:
//   X = relative strength over the chosen horizon (equal-weight-market-relative log return, %), Y = Atlas R (H40 loss
//   resilience, a robust score). RS 0 is parity with the equal-weight market; R 0 is the published R+ gate. Nothing is
//   rescaled into a score, every valid point is drawn, and a point beyond the scale is drawn on the edge as a hollow
//   marker, counted in the footer, with its true values in the tooltip ("Full range" redraws the axes to include it).
// Colour carries one thing, the sign of RS (ahead, behind, level); position, the tooltip and the linked ledger carry it
// too. Selection and pins are outlines and numbers, never a colour change.
import { h, put, se, num, pctS, sgn, shortName } from './rs-field-parts.js';
import { ticks } from './rs-model.js';
import { placeLabels } from './atlas-model.js';
import { comparator } from './rs-rank.js';

const key = (p) => p.kind + ':' + p.id;
const nameOf = (p) => (p.kind === 'sector' ? shortName(p.name) : p.id);
export const signClass = (X) => (X > 0 ? 'up' : X < 0 ? 'down' : 'flat');

/** Points that share a screen position (within `reach` pixels of each other, in viewBox units), grouped; pure. */
export function stacks(list, reach = 3) {
  const cell = new Map(), out = new Map();
  for (const it of list) {
    const k = Math.round(it.x / reach) + ':' + Math.round(it.y / reach);
    if (!cell.has(k)) cell.set(k, []);
    cell.get(k).push(it.p);
  }
  for (const group of cell.values()) if (group.length > 1) for (const p of group) out.set(key(p), group.length);
  return out;
}

export function createPlot({ onHover } = {}) {
  const root = h('div', { class: 'rsx-plot' });
  const svg = se('svg', { class: 'rsx-svg', tabindex: '0', role: 'group', 'aria-roledescription': 'scatter chart', 'aria-describedby': 'rsx-how' });
  const gGrid = se('g', {}, svg), gDots = se('g', {}, svg), gCross = se('g', { class: 'rsx-cross' }, svg), gLab = se('g', {}, svg), gPin = se('g', {}, svg), gRing = se('g', {}, svg);
  const tag = h('div', { class: 'rsx-tag', hidden: true, 'aria-hidden': 'true' });
  const live = h('p', { class: 'rsx-sr', role: 'status', 'aria-live': 'polite' });
  const how = h('p', { class: 'rsx-sr', id: 'rsx-how', text: 'Left and right arrows step through the points by relative strength, up and down by Atlas R. Enter selects the ringed point, P pins or unpins it, Escape clears.' });
  root.append(svg, tag, live, how);
  let V = null, P = null, L = null, size = { w: 760, h: 480 }, active = null, hovered = null, frame = 0, byX = [], byY = [], stack = new Map();
  const nodes = new Map();
  const narrow = () => size.w < 520;
  const box = () => {
    const m = { l: narrow() ? 40 : 52, r: narrow() ? 10 : 18, t: 18, b: narrow() ? 40 : 44 };
    return { ...m, x0: m.l, x1: size.w - m.r, y0: m.t, y1: size.h - m.b };
  };
  const clampX = (X) => Math.max(-P.xh, Math.min(P.xh, X)), clampY = (Y) => Math.max(-P.yh, Math.min(P.yh, Y));
  const sx = (X, b) => b.x0 + ((clampX(X) + P.xh) / (2 * P.xh)) * (b.x1 - b.x0);
  const sy = (Y, b) => b.y1 - ((clampY(Y) + P.yh) / (2 * P.yh)) * (b.y1 - b.y0);
  const radius = (p) => (p.kind === 'sector' ? 6.5 : narrow() ? 3.6 : 4);
  function measure() {
    const w = Math.max(280, Math.round(root.clientWidth || size.w));
    const hh = Math.round(w < 520 ? Math.min(440, Math.max(300, w * 0.92)) : Math.min(600, Math.max(360, w * (P?.tall ? 0.6 : 0.7))));
    if (w !== size.w || hh !== size.h) { size = { w, h: hh }; return true; }
    return false;
  }
  function draw() {
    if (!L) return;
    const b = box(), cx = sx(0, b), cy = sy(0, b), pins = P.pinN;
    svg.setAttribute('viewBox', `0 0 ${size.w} ${size.h}`); svg.setAttribute('width', size.w); svg.setAttribute('height', size.h);
    svg.setAttribute('aria-label', `${L.points.length} ${L.scope}: relative strength over ${L.horizon} sessions across, Atlas R up, completed session ${V.model.session}.`);
    gGrid.replaceChildren();
    const xt = ticks(P.xh), yt = ticks(P.yh);
    for (const t of xt.values) {
      const x = sx(t, b);
      if (t !== 0) se('line', { class: 'rsx-tick', x1: x, x2: x, y1: b.y0, y2: b.y1 }, gGrid);
      if (!narrow() || t === 0 || Math.abs(t) === Math.max(...xt.values) || xt.values.length <= 7) se('text', { class: 'rsx-tl', x, y: b.y1 + 15, 'text-anchor': 'middle' }, gGrid).textContent = sgn(t, xt.dec) + (t === 0 ? '' : '%');
    }
    for (const t of yt.values) {
      const y = sy(t, b);
      if (t !== 0) se('line', { class: 'rsx-tick', x1: b.x0, x2: b.x1, y1: y, y2: y }, gGrid);
      se('text', { class: 'rsx-tl', x: b.x0 - 6, y: y + 3.5, 'text-anchor': 'end' }, gGrid).textContent = sgn(t, yt.dec);
    }
    se('rect', { class: 'rsx-frame', x: b.x0, y: b.y0, width: b.x1 - b.x0, height: b.y1 - b.y0 }, gGrid);
    se('line', { class: 'rsx-zero', x1: cx, x2: cx, y1: b.y0, y2: b.y1 }, gGrid);
    se('line', { class: 'rsx-zero', x1: b.x0, x2: b.x1, y1: cy, y2: cy }, gGrid);
    // the two reference lines say what they are, where they are
    se('text', { class: 'rsx-zl', x: cx + 5, y: b.y0 + 11, 'text-anchor': 'start' }, gGrid).textContent = narrow() ? 'RS 0 · market' : 'RS 0 = equal-weight market';
    se('text', { class: 'rsx-zl', x: b.x1 - 5, y: cy - 5, 'text-anchor': 'end' }, gGrid).textContent = narrow() ? 'R 0 · R+ gate' : 'R 0 = R+ gate';
    se('text', { class: 'rsx-axis', x: b.x1, y: size.h - 5, 'text-anchor': 'end' }, gGrid).textContent = narrow() ? `RS ${L.horizon}D, % →` : `RS ${L.horizon}D: relative log return vs equal-weight market, % →`;
    se('text', { class: 'rsx-axis', x: 0, y: 0, 'text-anchor': 'end', transform: `translate(12 ${b.y0}) rotate(-90)` }, gGrid).textContent = narrow() ? 'Atlas R →' : 'Atlas R, H40 loss resilience →';
    // points, kept by identity and moved by transform (5 ↔ 20 slides sideways)
    const want = new Set(), grp = V.group, foc = V.focus, xy = [];
    for (const p of L.points) {
      const k = key(p); want.add(k);
      let c = nodes.get(k);
      if (!c) { c = se('circle', { class: 'rsx-dot', 'data-key': k }); if (p.kind === 'sector') c.dataset.group = p.id; nodes.set(k, c); c.style.transition = 'none'; }
      const x = sx(p.X, b), y = sy(p.Y, b), out = P.out.has(k);
      xy.push({ p, x, y });
      c.setAttribute('r', radius(p));
      c.setAttribute('class', ['rsx-dot', 'rsx-s-' + signClass(p.X), p.kind === 'sector' ? 'rsx-sector' : '', out ? 'rsx-out' : '',
        grp && !grp.has(p.id) && p.id !== foc && !pins.has(p.id) ? 'rsx-dim' : '', grp && grp.has(p.id) ? 'rsx-in' : '',
        pins.has(p.id) ? 'rsx-pin' : '', p.id === foc ? 'rsx-on' : '', hovered === p ? 'orb-hover' : ''].filter(Boolean).join(' '));
      c.style.transform = `translate(${x}px, ${y}px)`;
      gDots.append(c);
    }
    for (const [k, c] of nodes) if (!want.has(k)) { c.remove(); nodes.delete(k); }
    stack = stacks(xy);
    for (const [k, n] of stack) nodes.get(k)?.classList.add('rsx-stack');
    for (const c of gDots.querySelectorAll('.rsx-in')) gDots.append(c);
    for (const c of gDots.querySelectorAll('.rsx-pin')) gDots.append(c);
    const fc = gDots.querySelector('.rsx-on'); if (fc) gDots.append(fc);
    requestAnimationFrame(() => { for (const c of nodes.values()) c.style.transition = ''; });
    // crosshair to both axes for the selected point, with its values on the axes
    gCross.replaceChildren();
    const fp = L.points.find((p) => p.id === foc);
    if (fp) {
      const x = sx(fp.X, b), y = sy(fp.Y, b);
      se('line', { class: 'rsx-cross-l', x1: x, x2: x, y1: y, y2: b.y1 }, gCross);
      se('line', { class: 'rsx-cross-l', x1: b.x0, x2: x, y1: y, y2: y }, gCross);
      const badge = (bx, by, text, anchor) => { const t = se('text', { class: 'rsx-cross-t', x: bx, y: by, 'text-anchor': anchor }, gCross); t.textContent = text; const bb = t.getBBox ? t.getBBox() : null; if (bb) gCross.insertBefore(se('rect', { class: 'rsx-cross-b', x: bb.x - 4, y: bb.y - 2, width: bb.width + 8, height: bb.height + 4, rx: 2 }), t); };
      badge(x, b.y1 + 15, pctS(fp.X), 'middle');
      badge(b.x0 - 6, y + 3.5, num(fp.Y), 'end');
    }
    // pinned points carry their pin number beside them
    gPin.replaceChildren();
    for (const p of L.points) {
      const n = pins.get(p.id);
      if (!n) continue;
      const x = sx(p.X, b), y = sy(p.Y, b), r = radius(p);
      const g = se('g', { class: 'rsx-pinmark', transform: `translate(${x - r - 2} ${y - r - 2})` }, gPin);
      se('circle', { class: 'rsx-pinmark-c', cx: 0, cy: 0, r: 6.5 }, g);
      se('text', { class: 'rsx-pinmark-t', x: 0, y: 3.2, 'text-anchor': 'middle' }, g).textContent = String(n);
    }
    labels(b);
    ring();
  }
  /** Labels, in a fixed priority so the same reading always labels the same names: the selected point, the pinned
   *  points, search matches, then the extremes of both axes (ties broken by id). Sectors are few, so each asks for one.
   *  A label that cannot be placed without covering another is dropped, never forced; the selected and pinned stay. */
  function labels(b) {
    gLab.replaceChildren();
    const foc = V.focus, pins = P.pinN, grp = V.group, plan = [], seen = new Set();
    const push = (p, must) => { if (p && !seen.has(p.id)) { seen.add(p.id); plan.push({ p, must }); } };
    push(L.points.find((p) => p.id === foc), true);
    for (const p of L.points) if (pins.has(p.id)) push(p, true);
    if (L.scope === 'sectors') for (const p of L.points) push(p, false);
    else {
      if (V.match) for (const p of L.points.filter((q) => q.id.includes(V.match)).sort(comparator('rs20')).slice(0, 6)) push(p, false);
      const pool = grp ? L.points.filter((q) => grp.has(q.id)) : L.points, k = grp ? (narrow() ? 3 : 5) : narrow() ? 2 : 4, hz = L.horizon === 5 ? 'rs5' : 'rs20';
      const ext = (cmp) => pool.slice().sort(cmp).slice(0, k);
      for (const p of [...ext(comparator(hz, 'desc')), ...ext(comparator(hz, 'asc')), ...ext(comparator('R', 'desc')).slice(0, Math.ceil(k / 2)), ...ext(comparator('R', 'asc')).slice(0, Math.ceil(k / 2))]) push(p, false);
    }
    const probe = se('text', { class: 'rsx-lab' }, gLab), items = [];
    let ext = null;
    try { probe.textContent = 'Hg'; const bb = probe.getBBox(); if (bb && bb.height > 0) ext = { up: Math.ceil(-bb.y), down: Math.ceil(bb.y + bb.height) }; } catch (e) { /* not drawn yet */ }
    if (!ext || ext.up < 8 || ext.down < 0) ext = { up: 12, down: 3 };
    for (const { p, must } of plan) {
      const on = p.id === foc, pin = pins.get(p.id);
      probe.setAttribute('class', on ? 'rsx-lab rsx-lab-on' : 'rsx-lab');
      probe.textContent = nameOf(p) + (P.out.has(key(p)) ? ` ${pctS(p.X, 1)}` : '');
      const wd = (probe.getComputedTextLength ? probe.getComputedTextLength() : 0) || probe.textContent.length * 6.6;
      items.push({ id: key(p), x: sx(p.X, b), y: sy(p.Y, b), r: radius(p) + (pin ? 6 : 0), w: wd + 4, h: ext.up + ext.down, must, on, pin: !!pin, text: probe.textContent });
    }
    probe.remove();
    const obstacles = L.points.map((p) => { const x = sx(p.X, b), y = sy(p.Y, b), r = radius(p); return [x - r, y - r, x + r, y + r]; });
    const placed = placeLabels(items, [b.x0 + 2, b.y0 + 14, b.x1 - 2, b.y1 - 2], obstacles).placed;
    const byId = new Map(items.map((i) => [i.id, i])), kept = [];
    const hit = (a, c) => !(a[2] <= c[0] || a[0] >= c[2] || a[3] <= c[1] || a[1] >= c[3]);
    for (const pl of placed) {
      const it = byId.get(pl.id);
      if (!it.on && !it.pin && kept.some((k) => hit(pl.box, k))) continue;
      kept.push(pl.box);
      if (pl.leader) se('line', { class: 'rsx-leader', x1: pl.leader[0], y1: pl.leader[1], x2: pl.leader[2], y2: pl.leader[3] }, gLab);
      se('text', { class: 'rsx-lab' + (it.on ? ' rsx-lab-on' : it.pin ? ' rsx-lab-pin' : ''), x: pl.x + 2, y: pl.box[3] - ext.down }, gLab).textContent = it.text;
    }
  }
  function ring() {
    gRing.replaceChildren();
    if (!active || !L) return;
    const p = L.points.find((q) => key(q) === active);
    if (!p) { active = null; return; }
    const b = box();
    se('circle', { class: 'rsx-active', cx: sx(p.X, b), cy: sy(p.Y, b), r: radius(p) + 5 }, gRing);
  }
  const values = (p) => `RS ${L.horizon}D ${pctS(p.X)}, Atlas R ${num(p.Y)}`;
  const say = (p) => `${p.kind === 'sector' ? p.name : p.id}${p.kind === 'stock' && p.sectorName ? ', ' + p.sectorName : ''}. ${values(p)}.${P.out.has(key(p)) ? ' Beyond the scale, drawn on the edge.' : ''}${P.pinN.has(p.id) ? ` Pinned ${P.pinN.get(p.id)}.` : ''}`;
  /** Everything within a few pixels of p, so overlapping points are all named; p first, then by id. */
  function near(p, reach = 6) {
    const b = box(), x = sx(p.X, b), y = sy(p.Y, b);
    return [p, ...L.points.filter((q) => q !== p && Math.hypot(sx(q.X, b) - x, sy(q.Y, b) - y) <= reach).sort((a, c) => (a.id < c.id ? -1 : 1))];
  }
  function showTag(p) {
    if (!p) { tag.hidden = true; return; }
    const b = box(), x = sx(p.X, b), y = sy(p.Y, b), all = near(p);
    const line = (q) => h('div', { class: 'rsx-tag-row' }, h('strong', { text: nameOf(q) }), h('span', { class: 'rsx-mono rsx-' + signClass(q.X), text: pctS(q.X) }), h('span', { class: 'rsx-mono', text: `R ${num(q.Y)}` }));
    put(tag, line(p),
      p.kind === 'stock' && p.sectorName ? h('div', { class: 'rsx-tag-sub', text: shortName(p.sectorName) }) : null,
      P.out.has(key(p)) ? h('div', { class: 'rsx-tag-sub', text: 'Beyond the scale: drawn on the edge' }) : null,
      all.length > 1 ? h('div', { class: 'rsx-tag-sub', text: `${all.length - 1} more at this spot` }) : null,
      ...all.slice(1, 6).map(line), all.length > 6 ? h('div', { class: 'rsx-tag-sub', text: `and ${all.length - 6} more` }) : null);
    tag.hidden = false;
    const r = svg.getBoundingClientRect(), k = (r.width || size.w) / size.w, tw = tag.offsetWidth || 160;
    const left = x * k + 14 + tw > (r.width || size.w) ? x * k - 14 - tw : x * k + 14;
    tag.style.left = `${Math.max(0, left)}px`; tag.style.top = `${Math.max(0, y * k - 16)}px`;
  }
  const local = (e) => { const r = svg.getBoundingClientRect(); return [(e.clientX - r.left) * (size.w / (r.width || size.w)), (e.clientY - r.top) * (size.h / (r.height || size.h))]; };
  const nearest = (mx, my, reach) => {
    const b = box(); let best = null, bd = reach * reach;
    const pass = (only) => { for (const p of L.points) { if (only && V.group && !V.group.has(p.id) && p.id !== V.focus) continue; const dx = sx(p.X, b) - mx, dy = sy(p.Y, b) - my, d = dx * dx + dy * dy; if (d < bd || (d === bd && best && p.id < best.id)) { bd = d; best = p; } } };
    pass(L.scope === 'stocks' && !!V.group); if (!best) pass(false);
    return best;
  };
  // hover, chart to the Leadership migration card: a sector point lights its row there (the card lights the point back
  // through data-group, rotation.js), as shipped
  const railSync = (p, on) => { if (!p || p.kind !== 'sector') return; for (const it of root.closest('.orb-workspace')?.querySelectorAll('[data-rail-group]') || []) if (it.dataset.railGroup === p.id) it.classList.toggle('orb-hover', on); };
  const setHover = (p) => { if (p === hovered) return; if (hovered) { nodes.get(key(hovered))?.classList.remove('orb-hover'); railSync(hovered, false); } hovered = p; if (p) { nodes.get(key(p))?.classList.add('orb-hover'); railSync(p, true); } svg.style.cursor = p ? 'pointer' : ''; showTag(p); onHover?.(p); };
  svg.addEventListener('pointermove', (e) => { if (!L || e.pointerType === 'touch') return; const [mx, my] = local(e); setHover(nearest(mx, my, 14)); });
  svg.addEventListener('pointerleave', () => setHover(null));
  svg.addEventListener('click', (e) => {
    if (!L) return;
    const [mx, my] = local(e), p = nearest(mx, my, e.pointerType === 'touch' ? 24 : 14);
    if (p) { active = key(p); if (e.pointerType === 'touch') showTag(p); V.pick(p); } else if (V.focus) V.pick(null);
  });
  svg.addEventListener('keydown', (e) => {
    if (!L || !L.points.length) return;
    const cur = L.points.find((q) => key(q) === active);
    const step = { ArrowRight: [byX, 1], ArrowLeft: [byX, -1], ArrowUp: [byY, 1], ArrowDown: [byY, -1] }[e.key];
    if (step) {
      e.preventDefault();
      const [list, d] = step, i = cur ? list.indexOf(cur) : -1;
      const next = i < 0 ? (d > 0 ? list[0] : list.at(-1)) : list[Math.max(0, Math.min(list.length - 1, i + d))];
      if (next) { active = key(next); ring(); showTag(next); live.textContent = say(next); }
    } else if (e.key === 'Enter' || e.key === ' ') { if (cur) { e.preventDefault(); V.pick(cur); } }
    else if ((e.key === 'p' || e.key === 'P') && cur && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); V.togglePin(cur.id); }
    else if (e.key === 'Escape') { active = null; ring(); showTag(null); if (V.focus || V.groupId) { e.preventDefault(); V.clear(); } }
  });
  svg.addEventListener('blur', () => { if (!hovered) showTag(null); });
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { if (L && root.clientWidth && measure()) draw(); }); }).observe(root);
  return {
    root, svg,
    /** v: the chart view; p: { L, xh, yh, out: Set of keys beyond the scale, pinN: Map id → pin number, tall } */
    update(v, p) {
      V = v; P = p; L = p ? p.L : null;
      if (!L) { for (const c of nodes.values()) c.remove(); nodes.clear(); tag.hidden = true; return; }
      byX = L.points.slice().sort(comparator(L.horizon === 5 ? 'rs5' : 'rs20', 'asc'));
      byY = L.points.slice().sort(comparator('R', 'asc'));
      if (active && !L.points.some((q) => key(q) === active)) active = null;
      const fp = L.points.find((q) => q.id === V.focus);
      if (fp) active = key(fp);
      if (hovered && !L.points.includes(hovered)) { hovered = null; tag.hidden = true; }
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => { measure(); draw(); });
    },
    highlight(id, on) { const p = L?.points.find((q) => q.id === id); if (p) nodes.get(key(p))?.classList.toggle('orb-hover', on); },
    attached() { if (L) { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { measure(); draw(); }); } },
  };
}
