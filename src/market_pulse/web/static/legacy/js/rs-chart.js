// Relative Strength: one 2D chart. X = return against the equal-weight market over 5 or 20 sessions; Y = Atlas R.
// All numbers come from rs-model.js (two published replies, joined and checked); this file only draws and listens.
//
// One persistent root survives the dashboard's re-renders, so hover, keyboard position and the points themselves
// carry over. Points are kept by identity and moved with a CSS transform: switching 5/20 sessions slides each point
// sideways only (Y is unchanged by construction). Reduced motion turns the slide off (rotation.css).
// Dense stock points stay quiet: labels go only to the focused stock, its group's most distinct members, search
// matches and the clearest outliers, placed without overprinting (atlas-model.placeLabels). Every point is reachable
// by search, by keyboard (arrows move to the nearest point in that direction; Enter focuses; Escape clears) and by
// touch (the nearest point within reach of the finger).
import { h, isNum, SVGNS } from './util.js';
import { placeLabels, shortName } from './atlas-model.js';
import { layer, ticks, side, WHY, REFERENCE } from './rs-model.js';

const MINUS = '−';
export const sgn = (x, d = 2, unit = '') => { if (!isNum(x)) return '–'; const r = Number(x.toFixed(d)); return (r > 0 ? '+' : r < 0 ? MINUS : '') + Math.abs(r).toFixed(d) + unit; };
const fmt = (x, d) => (isNum(x) ? (Number(x.toFixed(d)) === 0 ? Math.abs(x) : x).toFixed(d).replace('-', MINUS) : '–');
const dayLong = (iso) => new Date(iso + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
const se = (tag, attrs = {}, parent) => {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) n.setAttribute(k, v);
  if (parent) parent.append(n);
  return n;
};
const POS = {
  'ahead|above': 'Ahead of the market, R above 0', 'behind|above': 'Behind the market, R above 0',
  'ahead|below': 'Ahead of the market, R below 0', 'behind|below': 'Behind the market, R below 0',
};
export const position = (X, Y) => {
  const k = side(X, Y);
  if (!k) return '';
  const [a, b] = k.split('|');
  return POS[k] || `${a === 'level' ? 'Level with the market' : a === 'ahead' ? 'Ahead of the market' : 'Behind the market'}, ${b === 'zero' ? 'R at 0' : b === 'above' ? 'R above 0' : 'R below 0'}`;
};
export const whyText = (why, horizon) => (why === 'no_x' ? `no return over ${horizon} sessions` : WHY[why] || why);

/** Which points get a label: the focused point, then search matches, then the focused group's most distinct members,
 *  then the clearest outliers. Sectors are few, so every sector asks for one (overlaps are dropped, never forced). */
export function labelPlan(L, { focus, group, match, max = 18 }) {
  const pts = L.points, far = (p) => Math.hypot(p.X / L.xHalf, p.Y / L.yHalf);
  if (L.scope === 'sectors') return pts.map((p) => ({ p, must: p.id === focus || p.id === group })).sort((a, b) => b.must - a.must || far(b.p) - far(a.p));
  const out = [], seen = new Set(), push = (p, must) => { if (p && !seen.has(p.id)) { seen.add(p.id); out.push({ p, must }); } };
  push(pts.find((p) => p.id === focus), true);
  for (const p of pts.filter((q) => match && q.id.includes(match)).slice(0, 6)) push(p, false);
  if (group) for (const p of pts.filter((q) => group.has(q.id)).sort((a, b) => far(b) - far(a)).slice(0, 10)) push(p, false);
  else for (const p of [...pts].sort((a, b) => far(b) - far(a)).slice(0, 8)) push(p, false);
  return out.slice(0, max);
}

export function createChart() {
  const root = h('section', { class: 'panel rs-panel', 'aria-labelledby': 'rs-title' });
  const live = h('p', { class: 'rs-sr', role: 'status', 'aria-live': 'polite' });
  const tip = h('div', { class: 'rs-tip', role: 'tooltip', id: 'rs-tip', hidden: true });
  const plot = h('div', { class: 'rs-plot' });
  const svg = se('svg', { class: 'rs-svg', tabindex: '0', role: 'group', 'aria-roledescription': 'scatter chart', 'aria-describedby': 'rs-how' });
  const gGrid = se('g', { class: 'rs-grid' }, svg), gDots = se('g', { class: 'rs-dots' }, svg), gLab = se('g', { class: 'rs-labels' }, svg), gRing = se('g', { class: 'rs-ring' }, svg);
  plot.append(svg, tip);
  const nodes = new Map();          // kind:id -> circle
  let V = null, L = null, size = { w: 760, h: 480 }, active = null, frame = 0, built = null;

  // ---------------------------------------------------------------- geometry
  const box = () => {
    const narrow = size.w < 560, m = { l: narrow ? 40 : 54, r: narrow ? 10 : 18, t: 14, b: narrow ? 42 : 46 };
    return { ...m, x0: m.l, x1: size.w - m.r, y0: m.t, y1: size.h - m.b };
  };
  const sx = (X, b) => b.x0 + ((Math.max(-L.xHalf, Math.min(L.xHalf, X)) + L.xHalf) / (2 * L.xHalf)) * (b.x1 - b.x0);
  const sy = (Y, b) => b.y1 - ((Math.max(-L.yHalf, Math.min(L.yHalf, Y)) + L.yHalf) / (2 * L.yHalf)) * (b.y1 - b.y0);
  const radius = (p) => (p.kind === 'sector' ? Math.max(5, Math.min(12, 3.2 + 1.05 * Math.sqrt(p.valid || 1))) : 3.2);
  const key = (p) => p.kind + ':' + p.id;

  function measure() {
    const w = Math.max(300, Math.round(plot.clientWidth || size.w));
    const hgt = Math.round(w < 560 ? Math.min(520, w * 1.02) : Math.min(560, Math.max(380, w * 0.6)));
    if (w !== size.w || hgt !== size.h) { size = { w, h: hgt }; return true; }
    return false;
  }

  // ---------------------------------------------------------------- drawing
  function draw() {
    if (!V || V.gate.state !== 'ready' || !L) return;
    const b = box(), { xHalf, yHalf } = L;
    svg.setAttribute('viewBox', `0 0 ${size.w} ${size.h}`);
    svg.setAttribute('width', size.w); svg.setAttribute('height', size.h);
    svg.setAttribute('aria-label', `${L.points.length} ${L.scope === 'stocks' ? 'stocks' : 'sectors'}: return against the equal-weight market over ${L.horizon} sessions across, Atlas R up, for the completed session ${V.model.session}.`);
    gGrid.replaceChildren();
    const cx = sx(0, b), cy = sy(0, b);
    // quadrant tints: descriptive only
    se('rect', { class: 'rs-q rs-q-ar', x: cx, y: b.y0, width: b.x1 - cx, height: cy - b.y0 }, gGrid);
    se('rect', { class: 'rs-q rs-q-bf', x: b.x0, y: cy, width: cx - b.x0, height: b.y1 - cy }, gGrid);
    const xt = ticks(xHalf), yt = ticks(yHalf);
    for (const t of xt.values) {
      const x = sx(t, b);
      if (t !== 0) se('line', { class: 'rs-tick', x1: x, x2: x, y1: b.y0, y2: b.y1 }, gGrid);
      se('text', { class: 'rs-tl', x, y: b.y1 + 15, 'text-anchor': 'middle' }, gGrid).textContent = sgn(t, xt.dec) + (t === 0 ? '' : '%');
    }
    for (const t of yt.values) {
      const y = sy(t, b);
      if (t !== 0) se('line', { class: 'rs-tick', x1: b.x0, x2: b.x1, y1: y, y2: y }, gGrid);
      se('text', { class: 'rs-tl', x: b.x0 - 6, y: y + 4, 'text-anchor': 'end' }, gGrid).textContent = sgn(t, yt.dec);
    }
    se('line', { class: 'rs-zero', x1: cx, x2: cx, y1: b.y0, y2: b.y1 }, gGrid);
    se('line', { class: 'rs-zero', x1: b.x0, x2: b.x1, y1: cy, y2: cy }, gGrid);
    se('rect', { class: 'rs-frame', x: b.x0, y: b.y0, width: b.x1 - b.x0, height: b.y1 - b.y0 }, gGrid);
    const corner = (x, y, anchor, text) => { se('text', { class: 'rs-corner', x, y, 'text-anchor': anchor }, gGrid).textContent = text; };
    corner(b.x1 - 8, b.y0 + 16, 'end', 'Ahead · R above 0');
    corner(b.x0 + 8, b.y0 + 16, 'start', 'Behind · R above 0');
    corner(b.x1 - 8, b.y1 - 8, 'end', 'Ahead · R below 0');
    corner(b.x0 + 8, b.y1 - 8, 'start', 'Behind · R below 0');
    se('text', { class: 'rs-axis', x: (b.x0 + b.x1) / 2, y: size.h - 6, 'text-anchor': 'middle' }, gGrid).textContent =
      `${size.w < 560 ? 'Relative log return' : 'Relative log return against the equal-weight market'}, ${L.horizon} sessions (%)  ·  0 = level with the market`;
    const ay = se('text', { class: 'rs-axis', x: 0, y: 0, 'text-anchor': 'middle', transform: `translate(12 ${(b.y0 + b.y1) / 2}) rotate(-90)` }, gGrid);
    ay.textContent = 'Atlas R, H40 loss resilience  ·  0 = gate line';

    // points, kept by identity; dim what is outside a focused group
    const want = new Set(), grp = V.group, foc = V.focus;
    for (const p of L.points) {
      const k = key(p);
      want.add(k);
      let c = nodes.get(k);
      if (!c) { c = se('circle', { class: 'rs-dot', 'data-key': k }); if (p.kind === 'sector') c.dataset.group = p.id; nodes.set(k, c); c.style.transition = 'none'; }
      c.setAttribute('r', radius(p));
      c.style.transform = `translate(${sx(p.X, b)}px, ${sy(p.Y, b)}px)`;
      c.classList.toggle('rs-sector', p.kind === 'sector');
      c.classList.toggle('rs-out', !!p.out);
      c.classList.toggle('rs-dim', !!grp && !grp.has(p.id) && p.id !== foc);
      c.classList.toggle('rs-in', !!grp && grp.has(p.id));
      c.classList.toggle('rs-on', p.id === foc);
      gDots.append(c);
    }
    for (const [k, c] of nodes) if (!want.has(k)) { c.remove(); nodes.delete(k); }
    // focused and in-group points last, so they sit on top
    for (const c of gDots.querySelectorAll('.rs-in')) gDots.append(c);
    const fc = gDots.querySelector('.rs-on'); if (fc) gDots.append(fc);
    requestAnimationFrame(() => { for (const c of nodes.values()) c.style.transition = ''; });

    // labels
    gLab.replaceChildren();
    const plan = labelPlan(L, { focus: foc, group: grp, match: V.match });
    // Each label's box is measured from the text as drawn: its width in the weight it is drawn with (the focused label is
    // bold), and its height from the font's own extent above and below the baseline. A fixed 13px box was shorter than
    // the 11px text drawn in it (about 12px above the baseline in Segoe UI), so stacked labels on a phone overlapped by
    // about 2px (Windows Chrome, 390x844 and 360x780).
    const probe = se('text', { class: 'rs-lab' }, gLab), items = [];
    let ext = null;
    try { const bb = probe.getBBox && (probe.textContent = 'Hg', probe.getBBox()); if (bb && bb.height > 0) ext = { up: Math.ceil(-bb.y), down: Math.ceil(bb.y + bb.height) }; } catch (e) { /* not drawn yet */ }
    if (!ext || ext.up < 8 || ext.down < 0) ext = { up: 12, down: 3 };   // 11px text: no browser draws it taller than this
    for (const { p, must } of plan) {
      const on = p.id === foc;
      probe.setAttribute('class', on ? 'rs-lab rs-lab-on' : 'rs-lab');
      probe.textContent = p.kind === 'sector' ? shortName(p.name) : p.id;
      const wd = (probe.getComputedTextLength ? probe.getComputedTextLength() : 0) || probe.textContent.length * (on ? 7 : 6.4);
      items.push({ id: key(p), x: sx(p.X, b), y: sy(p.Y, b), r: radius(p), w: wd + 4, h: ext.up + ext.down, must, on, text: probe.textContent });
    }
    probe.remove();
    const obstacles = L.points.length < 400 ? L.points.map((p) => { const x = sx(p.X, b), y = sy(p.Y, b), r = radius(p); return [x - r, y - r, x + r, y + r]; }) : [];
    const placed = placeLabels(items, [b.x0 + 2, b.y0 + 2, b.x1 - 2, b.y1 - 2], obstacles).placed;
    const byId = new Map(items.map((i) => [i.id, i])), kept = [];
    const hit = (a, c) => !(a[2] <= c[0] || a[0] >= c[2] || a[3] <= c[1] || a[1] >= c[3]);
    for (const pl of placed) {
      const it = byId.get(pl.id);
      // a label forced onto another label is left out; the focused point's label always stays
      if (!it.on && kept.some((k) => hit(pl.box, k))) continue;
      kept.push(pl.box);
      if (pl.leader) se('line', { class: 'rs-leader', x1: pl.leader[0], y1: pl.leader[1], x2: pl.leader[2], y2: pl.leader[3] }, gLab);
      const t = se('text', { class: 'rs-lab' + (it.on ? ' rs-lab-on' : ''), x: pl.x + 2, y: pl.box[3] - ext.down }, gLab);
      t.textContent = it.text;
    }
    ring();
  }
  function ring() {
    gRing.replaceChildren();
    if (!active || !L) return;
    const p = L.points.find((q) => key(q) === active);
    if (!p) { active = null; return; }
    const b = box();
    se('circle', { class: 'rs-active', cx: sx(p.X, b), cy: sy(p.Y, b), r: radius(p) + 5 }, gRing);
  }

  // ---------------------------------------------------------------- reading a point
  function describe(p) {
    const xs = [5, 20].map((n) => `${n} sessions ${sgn(p.x[n], 2, '%')}${n === L.horizon ? ' (shown)' : ''}`).join(' · ');
    const lines = [position(p.X, p.Y), `Relative log return: ${xs}`];
    if (p.kind === 'stock') lines.push(`Atlas R ${fmt(p.Y, 2)} · gate ${String(p.rState).replace('_', ' ')}${isNum(p.episodes) ? ` · ${p.episodes} loss episodes` : ''}`, `Sector: ${p.sectorName || 'unclassified'}`);
    else lines.push(`Atlas R ${fmt(p.Y, 2)}: Atlas's median over ${p.cov.rk} of its ${p.cov.elig} eligible members with a supported R`, `Return: Rotation's sector return from ${p.valid} of its ${p.members} eligible members with a valid return`);
    if (p.out) lines.push('Beyond the scale: drawn on the edge at its true direction');
    return lines;
  }
  function showTip(p, at) {
    if (!p) { tip.hidden = true; return; }
    tip.replaceChildren(h('strong', { text: p.kind === 'sector' ? p.name : p.id }), ...describe(p).map((t) => h('span', { text: t })));
    tip.hidden = false;
    const b = box(), px = sx(p.X, b), py = sy(p.Y, b), tw = tip.offsetWidth || 220, th = tip.offsetHeight || 90;
    const left = px + 14 + tw > size.w ? px - 14 - tw : px + 14, top = Math.max(0, Math.min(size.h - th, py - th / 2));
    tip.style.left = `${Math.max(0, left)}px`; tip.style.top = `${top}px`;
    if (at === 'key') live.textContent = `${p.kind === 'sector' ? p.name : p.id}. ${describe(p).join('. ')}.`;
  }
  const near = (mx, my, reach) => {
    if (!L) return null;
    const b = box(); let best = null, bd = reach * reach;
    for (const p of L.points) {
      if (V.group && !V.group.has(p.id) && p.id !== V.focus && L.scope === 'stocks') continue;
      const dx = sx(p.X, b) - mx, dy = sy(p.Y, b) - my, d = dx * dx + dy * dy;
      if (d <= bd) { bd = d; best = p; }
    }
    if (!best && V.group && L.scope === 'stocks') {   // nothing in the focused group: any point
      for (const p of L.points) { const dx = sx(p.X, b) - mx, dy = sy(p.Y, b) - my, d = dx * dx + dy * dy; if (d <= bd) { bd = d; best = p; } }
    }
    return best;
  };
  const local = (e) => { const r = svg.getBoundingClientRect(); return [(e.clientX - r.left) * (size.w / (r.width || size.w)), (e.clientY - r.top) * (size.h / (r.height || size.h))]; };
  let hovered = null;
  const hoverSync = (p, on) => {
    const id = p && p.kind === 'sector' ? p.id : null;
    if (!id) return;
    for (const item of root.closest('.orb-workspace')?.querySelectorAll('[data-rail-group]') || []) if (item.dataset.railGroup === id) item.classList.toggle('orb-hover', on);
  };
  svg.addEventListener('pointermove', (e) => {
    if (e.pointerType === 'touch') return;
    const [mx, my] = local(e), p = near(mx, my, 14);
    if (p === hovered) return;
    if (hovered) { nodes.get(key(hovered))?.classList.remove('orb-hover'); hoverSync(hovered, false); }
    hovered = p;
    if (p) { nodes.get(key(p))?.classList.add('orb-hover'); hoverSync(p, true); svg.style.cursor = 'pointer'; } else svg.style.cursor = '';
    showTip(p);
  });
  svg.addEventListener('pointerleave', () => { if (hovered) { nodes.get(key(hovered))?.classList.remove('orb-hover'); hoverSync(hovered, false); } hovered = null; showTip(active ? L?.points.find((q) => key(q) === active) : null); });
  svg.addEventListener('click', (e) => {
    const [mx, my] = local(e), p = near(mx, my, e.pointerType === 'touch' ? 24 : 14);
    if (p) { active = key(p); V.pick(p); } else if (V.focus) V.pick(null);
  });
  svg.addEventListener('keydown', (e) => {
    if (!L || !L.points.length) return;
    const b = box(), cur = L.points.find((q) => key(q) === active);
    const dir = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (dir) {
      e.preventDefault();
      let next = null;
      if (!cur) next = [...L.points].sort((a, c) => Math.hypot(sx(a.X, b) - sx(0, b), sy(a.Y, b) - sy(0, b)) - Math.hypot(sx(c.X, b) - sx(0, b), sy(c.Y, b) - sy(0, b)))[0];
      else {
        const x0 = sx(cur.X, b), y0 = sy(cur.Y, b); let bd = Infinity;
        for (const p of L.points) {
          if (p === cur) continue;
          const dx = sx(p.X, b) - x0, dy = sy(p.Y, b) - y0, along = dx * dir[0] + dy * dir[1];
          if (along <= 0.5) continue;
          const across = Math.abs(dx * dir[1] - dy * dir[0]), d = along + across * 2.5;
          if (d < bd) { bd = d; next = p; }
        }
      }
      if (next) { active = key(next); ring(); showTip(next, 'key'); }
    } else if (e.key === 'Enter' || e.key === ' ') {
      if (cur) { e.preventDefault(); V.pick(cur); }
    } else if (e.key === 'Escape') {
      active = null; ring(); showTip(null); if (V.focus || V.groupId) { e.preventDefault(); V.clear(); }
    }
  });
  svg.addEventListener('blur', () => { if (!hovered) showTip(null); });

  // ---------------------------------------------------------------- panel around the plot
  // The DOM writes a null child as the text "null" (Windows Chrome, 14 Dec): optional parts are dropped here first.
  const put = (el, ...kids) => el.replaceChildren(...kids.filter((k) => k !== null && k !== undefined && k !== false));
  const how = h('p', { class: 'rs-sr', id: 'rs-how', text: 'Use the arrow keys to move between points, Enter to focus the point, and Escape to clear the focus.' });
  const head = h('div', { class: 'rs-head' });
  const prov = h('div', { class: 'rs-prov' });
  const state = h('div', { class: 'rs-state', role: 'status' });
  const inspect = h('div', { class: 'rs-inspect', 'aria-live': 'polite' });
  const foot = h('div', { class: 'rs-foot' });
  root.append(head, prov, state, plot, inspect, foot, how, live);
  let rz = 0;
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => { cancelAnimationFrame(rz); rz = requestAnimationFrame(() => { if (L && plot.clientWidth && measure()) draw(); }); }).observe(plot);

  function seg(label, opts, value, on) {
    return h('div', { class: 'rs-seg', role: 'group', 'aria-label': label }, ...opts.map(([v, t]) =>
      h('button', { type: 'button', 'aria-pressed': String(v === value), onclick: () => { if (v !== value) on(v); } }, t)));
  }
  // A search is committed once (Windows Chrome, 14 Dec): Enter finds, and the change event that Chrome then fires for
  // the same text (on blur, also while the page is redrawn around the field) does not find it a second time.
  function commit(input) {
    if (input.dataset.done === input.value) return;
    input.dataset.done = input.value;
    V.find(input.value);
  }
  function header() {
    const ready = V.gate.state === 'ready';
    const search = h('input', { type: 'search', class: 'rs-search', list: 'rs-names', placeholder: V.scope === 'stocks' ? 'Find a stock or sector…' : 'Find a sector or stock…', 'aria-label': 'Find a sector or stock on the chart', value: V.query || '', disabled: !ready,
      onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); commit(e.target); } },
      onchange: (e) => commit(e.target), oninput: (e) => { delete e.target.dataset.done; V.type(e.target.value); } });
    const names = h('datalist', { id: 'rs-names' });
    if (ready) names.append(...V.model.sectors.map((r) => h('option', { value: r.name })), ...V.model.stocks.filter((r) => !r.why).map((r) => h('option', { value: r.id })));
    head.replaceChildren(
      h('div', { class: 'rs-title' }, h('span', { class: 'orb-kicker', text: 'RELATIVE STRENGTH' }), h('h3', { id: 'rs-title', text: V.scope === 'stocks' ? 'Stocks: return against the market and loss resilience' : 'Sectors: return against the market and loss resilience' })),
      h('div', { class: 'rs-controls' },
        seg('Show', [['sectors', 'Sectors'], ['stocks', 'Stocks']], V.scope, V.setScope),
        seg('Return horizon', [[5, '5 sessions'], [20, '20 sessions']], V.horizon, V.setHorizon),
        search, names));
  }
  function provenance() {
    const m = V.model, f = V.gate.freeze;
    if (!m) { prov.replaceChildren(f ? h('span', { text: `Atlas freeze ${f.session}` }) : ''); return; }
    const ref = REFERENCE[m.reference] || REFERENCE.unknown;
    put(prov,
      h('span', { class: 'rs-pill', text: 'COMPLETED SESSION' }),
      h('strong', {}, h('time', { datetime: m.session, text: dayLong(m.session) })),
      V.gate.lead ? h('span', { class: 'rs-lead', text: `The dashboard is on ${dayLong(V.gate.lead)}, which has no Atlas freeze yet; this is the newest completed one` }) : null,
      h('span', { title: ref, text: m.reference === 'verified' ? 'Observed reference' : m.reference === 'assumed' ? 'Assumed reference' : 'Unknown reference' }),
      h('span', { title: 'The Atlas freeze is rebuilt from stored end-of-day data, not recorded live on the day.', text: m.evidence === 'reconstructed' ? 'Reconstructed' : (m.evidence || 'evidence not stated') }),
      h('span', { text: `Both axes from daily snapshot ${m.rotation.snapshot} of this session` }),
      h('span', { class: 'rs-muted', text: `Atlas model ${m.model || '–'} · Rotation model ${m.rotation.model || '–'}` }));
  }
  function inspector() {
    const p = V.focusPoint;
    inspect.replaceChildren();
    if (V.groupId && V.scope === 'stocks') {
      const g = V.groupLabel, n = V.group ? V.group.size : 0, plotted = L ? L.points.filter((q) => V.group.has(q.id)).length : 0;
      inspect.append(h('div', { class: 'rs-group' }, h('span', { text: 'Showing constituents of ' }), h('strong', { text: g }),
        h('span', { class: 'rs-muted', text: ` · ${plotted} of ${n} members on the chart` }),
        h('button', { type: 'button', onclick: V.clearGroup }, 'Show all stocks')));
    }
    if (!p) {
      if (!V.groupId) inspect.append(h('p', { class: 'rs-muted', text: V.scope === 'stocks' ? 'Hover or tap a point to read it. Search to jump to a stock or a sector’s constituents.' : 'Hover or tap a sector to read it. “Show constituents” plots its stocks.' }));
      return;
    }
    const rec = p.rec, plotted = p.point;
    const title = rec.kind === 'sector' ? rec.name : rec.id;
    const rows = plotted ? describe(plotted) : [`Not on this chart: ${whyText(V.focusWhy, V.horizon)}.`, `Relative log return: 5 sessions ${sgn(rec.x[5], 2, '%')} · 20 sessions ${sgn(rec.x[20], 2, '%')}`];
    const actions = [];
    if (rec.kind === 'sector') actions.push(h('button', { type: 'button', class: 'rs-primary', onclick: () => V.showGroup(rec.id) }, 'Show constituents'));
    else {
      actions.push(h('button', { type: 'button', class: 'rs-primary', onclick: () => V.openStock(rec.id), title: `Open the ${rec.id} stock card for ${V.model.session}` }, 'Open stock card'));
      if (rec.sector) actions.push(h('button', { type: 'button', onclick: () => V.showGroup(rec.sector) }, `All of ${rec.sectorName || 'its sector'}`));
    }
    actions.push(h('button', { type: 'button', onclick: V.clear }, 'Clear'));
    inspect.append(h('div', { class: 'rs-card' }, h('div', { class: 'rs-card-head' }, h('strong', { text: title }), h('span', { class: 'rs-muted', text: rec.kind === 'sector' ? 'Sector' : rec.sectorName || '' })),
      h('ul', {}, ...rows.map((t) => h('li', { text: t }))), h('div', { class: 'rs-actions' }, ...actions)));
  }
  function footer() {
    const ex = Object.entries(L.excluded).sort((a, b) => b[1] - a[1]);
    const noun = L.scope === 'stocks' ? 'stocks' : 'sectors';
    put(foot,
      h('span', { text: `${L.points.length} of ${L.total} ${noun} plotted` }),
      ex.length ? h('span', { text: 'Not plotted: ' + ex.map(([k, n]) => `${n} ${whyText(k, L.horizon)}`).join(' · ') }) : h('span', { text: 'None left out' }),
      L.beyond ? h('span', { text: `${L.beyond} beyond the scale, drawn on the edge` }) : null,
      h('span', { class: 'rs-muted', text: L.scope === 'sectors' ? 'Circle size grows with the Rotation members that have a valid return.' : '' }),
      h('span', { class: 'rs-muted', text: 'Positions are descriptive. They are not signals or admissions.' }));
  }

  return {
    root,
    /** view: {gate, model, scope, horizon, groupId, groupLabel, group (Set), focus, focusPoint, focusWhy, match, query, handlers…} */
    update(view) {
      V = view;
      header(); provenance();
      if (V.gate.state !== 'ready') {
        state.hidden = false;
        put(state, h('p', { class: V.gate.state === 'loading' ? 'rs-muted' : 'rs-refused', text: V.gate.text }),
          V.gate.state === 'refused' ? h('p', { class: 'rs-muted', text: 'Nothing is drawn rather than mix sessions or show a guess. The Leadership migration card keeps its own clock.' }) : null,
          V.gate.state === 'refused' && V.jump ? h('p', {}, h('button', { type: 'button', class: 'rs-primary rs-jump', onclick: V.jump.go, title: 'Moves the dashboard date to the Atlas freeze; the Leadership migration clock is unchanged' }, `Show ${dayLong(V.jump.session)}`)) : null);
        plot.hidden = true; inspect.replaceChildren(); foot.replaceChildren(); L = null; built = null;
        for (const c of nodes.values()) c.remove(); nodes.clear(); gLab.replaceChildren(); gRing.replaceChildren();
        return;
      }
      state.hidden = true; state.replaceChildren(); plot.hidden = false;
      const want = [V.model, V.scope, V.horizon];
      if (!built || built.some((x, i) => x !== want[i])) { L = layer(V.model, V.scope, V.horizon); built = want; }
      if (active && !L.points.some((q) => key(q) === active)) active = null;
      const rec = V.focusRec || null;
      V.focusPoint = rec ? { rec, point: L.points.find((q) => q.kind === rec.kind && q.id === rec.id) || null } : null;
      V.focusWhy = rec ? rec.why || (isNum(rec.x[V.horizon]) ? null : 'no_x') : null;
      if (V.focusPoint?.point) active = key(V.focusPoint.point);
      inspector(); footer();
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => { measure(); draw(); });
    },
    /** Called when the chart is put back into the page (the dashboard rebuilds the tab on each render). */
    attached() { if (L) { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { if (measure()) draw(); else draw(); }); } },
    resize() { if (L && measure()) draw(); },
    get layer() { return L; },
  };
}
