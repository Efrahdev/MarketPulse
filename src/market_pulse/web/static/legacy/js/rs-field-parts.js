// Relative Strength "Field" presentation (14 Dec 2026: the owner approved the Field design after a visual
// review of private previews; presentation only). Shared drawing parts for rs-field.js.
// Everything here reads the shipped chartView() contract (rotation.js) and the shipped model (rs-model.js): the same
// gate, the same joined records, the same layer() points and exclusions, the same handlers (pick, find, showGroup,
// setScope, setHorizon, clear, jump). Nothing is recomputed differently: counts are derived from the points layer()
// returns, and lists are ordered by the value shown (no blended score). Styles: rotation-desk.css.
import { h, isNum, SVGNS } from './util.js';
import { placeLabels, shortName } from './atlas-model.js';
import { layer, ticks, REFERENCE } from './rs-model.js';
import { position, whyText, sgn } from './rs-chart.js';

export { h, isNum, position, whyText, sgn, shortName };
export const MINUS = '−';
export const num = (x, d = 2) => (isNum(x) ? (Number(x.toFixed(d)) === 0 ? Math.abs(x) : x).toFixed(d).replace('-', MINUS) : '–');
export const pctS = (x, d = 2) => sgn(x, d, '%');
export const dayLong = (iso) => new Date(iso + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
export const dayShort = (iso) => new Date(iso + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
export const se = (tag, attrs = {}, parent) => {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) n.setAttribute(k, v);
  if (parent) parent.append(n);
  return n;
};
export const put = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));

// ---------------------------------------------------------------- quadrants (descriptive: which side of each zero line)
export const QUADS = {
  ar: { key: 'ar', title: 'Ahead · R positive', short: 'Ahead · R+', line: 'Return above the equal-weight market, Atlas R above 0' },
  br: { key: 'br', title: 'Behind · R positive', short: 'Behind · R+', line: 'Return below the market, Atlas R above 0' },
  af: { key: 'af', title: 'Ahead · R negative', short: 'Ahead · R−', line: 'Return above the market, Atlas R below 0' },
  bf: { key: 'bf', title: 'Behind · R negative', short: 'Behind · R−', line: 'Return below the market, Atlas R below 0' },
};
export const ORDER = ['ar', 'br', 'af', 'bf'];
/** The quadrant of a drawn point, or null for a point on either zero line (counted apart, never forced into one). */
export const quad = (X, Y) => (!isNum(X) || !isNum(Y) || X === 0 || Y === 0 ? null : X > 0 ? (Y > 0 ? 'ar' : 'af') : (Y > 0 ? 'br' : 'bf'));

/** Counts the redesign shows, all from points the shipped layer() draws:
 *  - per quadrant: how many drawn points, their share, and the list ordered by the shown return (X), no blended score;
 *  - per sector (stock level, same horizon): drawn constituents in each quadrant;
 *  - concentration of the Ahead · R+ stocks across sectors: top-3 share and the effective number of sectors
 *    (1 / sum of squared shares, the inverse Herfindahl index: 1 = all in one sector, 15 = spread evenly over 15). */
export function derive(V, cache) {
  const m = V.model;
  if (!m) return null;
  const k = [m.session, m.rotation.snapshot, V.scope, V.horizon].join('|');
  if (cache.k === k && cache.model === m) return cache.d;
  const L = layer(m, V.scope, V.horizon);
  const S = V.scope === 'stocks' ? L : layer(m, 'stocks', V.horizon);
  const q = {}, onLine = [];
  for (const key of ORDER) q[key] = { ...QUADS[key], pts: [] };
  for (const p of L.points) { const k2 = quad(p.X, p.Y); if (k2) q[k2].pts.push(p); else onLine.push(p); }
  for (const key of ORDER) { q[key].pts.sort((a, b) => b.X - a.X); q[key].n = q[key].pts.length; q[key].share = L.points.length ? q[key].n / L.points.length : 0; }
  // stock-level picture per sector
  const sectors = new Map(m.sectors.map((s) => [s.id, { id: s.id, name: s.name, n: 0, q: { ar: 0, br: 0, af: 0, bf: 0 }, line: 0, members: 0 }]));
  for (const r of m.stocks) { const s = sectors.get(r.sector); if (s) s.members++; }
  const stockQ = new Map();
  for (const p of S.points) {
    const s = sectors.get(p.sector), k2 = quad(p.X, p.Y);
    stockQ.set(p.id, k2);
    if (!s) continue;
    s.n++;
    if (k2) s.q[k2]++; else s.line++;
  }
  const total = S.points.length, totalAr = [...sectors.values()].reduce((a, s) => a + s.q.ar, 0);
  const rows = [...sectors.values()].filter((s) => s.members).map((s) => ({ ...s, arShare: s.n ? s.q.ar / s.n : 0, ofAr: totalAr ? s.q.ar / totalAr : 0, lift: s.n && totalAr && total ? (s.q.ar / s.n) / (totalAr / total) : null }));
  rows.sort((a, b) => b.q.ar - a.q.ar || b.arShare - a.arShare || a.name.localeCompare(b.name));
  const shares = rows.map((r) => r.ofAr).filter((x) => x > 0);
  const effective = shares.length ? 1 / shares.reduce((a, x) => a + x * x, 0) : null;
  const top3 = rows.slice(0, 3);
  const top3Share = top3.reduce((a, r) => a + r.ofAr, 0);
  // the X rank of every drawn stock inside its quadrant and inside its sector (by the shown return, 1 = furthest ahead)
  const rankQ = new Map(), rankS = new Map();
  if (V.scope === 'stocks') for (const key of ORDER) q[key].pts.forEach((p, i) => rankQ.set(p.id, [i + 1, q[key].n]));
  const bySector = new Map();
  for (const p of S.points) { if (!bySector.has(p.sector)) bySector.set(p.sector, []); bySector.get(p.sector).push(p); }
  for (const list of bySector.values()) { list.sort((a, b) => b.X - a.X); list.forEach((p, i) => rankS.set(p.id, [i + 1, list.length])); }
  const d = { L, S, q, onLine, rows, totalAr, total, effective, top3, top3Share, stockQ, rankQ, rankS, sectorCount: rows.length };
  Object.assign(cache, { k, model: m, d });
  return d;
}

/** The one-line takeaway: counts and where they sit, no forecast. */
export function takeaway(V, D) {
  const noun = V.scope === 'stocks' ? 'drawn stocks' : 'sectors', a = D.q.ar;
  const lead = `${a.n} of ${D.L.points.length} ${noun} are ahead of the market with Atlas R above 0.`;
  if (!D.totalAr) return lead;
  const names = D.top3.filter((r) => r.q.ar).map((r) => r.name);   // full NSE names in the sentence
  const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0];
  const pct = Math.round(100 * D.top3Share);
  return V.scope === 'stocks' ? `${lead} ${pct}% of them sit in ${list}.` : `${lead} At stock level, ${pct}% of the ${D.totalAr} such stocks sit in ${list}.`;
}

// ---------------------------------------------------------------- the focused record, read the way the inspector needs it
export function focusInfo(V, D) {
  const rec = V.focusRec;
  if (!rec || !D) return null;
  const pt = D.L.points.find((p) => p.kind === rec.kind && p.id === rec.id) || null;
  const why = rec.why || (isNum(rec.x[V.horizon]) ? null : 'no_x');
  const k = pt ? quad(pt.X, pt.Y) : null;
  const other = V.horizon === 20 ? 5 : 20, kOther = isNum(rec.x[other]) && isNum(rec.R) ? quad(rec.x[other], rec.R) : null;
  return { rec, pt, why, k, other, kOther, rankQ: D.rankQ.get(rec.id) || null, rankS: D.rankS.get(rec.id) || null,
    sectorRow: rec.kind === 'sector' ? D.rows.find((r) => r.id === rec.id) : D.rows.find((r) => r.id === rec.sector) };
}

// ---------------------------------------------------------------- provenance: one compact line with its detail on demand
export function provenance(V, cls, dashDay) {
  // Two clocks, never merged: the session the chart's numbers come from, and the day the dashboard is set to.
  const m = V.model, g = V.gate;
  const wrap = h('div', { class: cls + ' rsx-prov' });
  const day = g.lead || g.mismatch || dashDay || null;
  const dash = (note) => h('span', { class: 'rsx-prov-clock rsx-prov-dash' }, h('span', { class: 'rsx-prov-k', text: 'Dashboard day' }),
    day ? h('time', { class: 'rsx-prov-date', datetime: day, text: dayLong(day) }) : h('span', { class: 'rsx-prov-date', text: 'not set' }),
    note ? h('span', { class: 'rsx-prov-lead', text: note }) : null);
  if (!m) {
    put(wrap, g.freeze ? h('span', { class: 'rsx-prov-clock' }, h('span', { class: 'rsx-prov-k', text: 'Newest completed session' }),
      h('time', { class: 'rsx-prov-date', datetime: g.freeze.session, text: dayLong(g.freeze.session) })) : null, dash(null));
    return wrap;
  }
  const ref = m.reference === 'verified' ? 'Observed reference' : m.reference === 'assumed' ? 'Assumed reference' : 'Unknown reference';
  const btn = h('button', { type: 'button', class: 'rsx-prov-btn rsx-prov-clock', 'aria-expanded': 'false', 'aria-controls': 'rsx-prov-detail', title: 'Where these numbers come from' },
    h('span', { class: 'rsx-prov-dot', 'aria-hidden': 'true' }),
    h('span', { class: 'rsx-prov-k', text: 'Chart data' }),
    h('span', { class: 'rsx-prov-what', text: 'completed session' }),
    h('time', { class: 'rsx-prov-date', datetime: m.session, text: dayLong(m.session) }),
    h('span', { class: 'rsx-prov-snap', text: `daily snapshot ${m.rotation.snapshot}` }));
  const detail = h('div', { class: 'rsx-prov-detail', id: 'rsx-prov-detail', hidden: true, role: 'region', 'aria-label': 'Where these numbers come from' },
    h('dl', {},
      h('dt', { text: 'Both axes' }), h('dd', { text: `Daily snapshot ${m.rotation.snapshot} of ${dayLong(m.session)}` }),
      h('dt', { text: 'Membership' }), h('dd', { title: REFERENCE[m.reference] || REFERENCE.unknown, text: ref }),
      h('dt', { text: 'Atlas freeze' }), h('dd', { text: m.evidence === 'reconstructed' ? 'Reconstructed from stored end-of-day data' : (m.evidence || 'not stated') }),
      h('dt', { text: 'Models' }), h('dd', { text: `Atlas ${m.model || '–'} · Rotation ${m.rotation.model || '–'}` })));
  btn.addEventListener('click', () => { const open = detail.hidden; detail.hidden = !open; btn.setAttribute('aria-expanded', String(open)); });
  const note = g.lead ? 'This day has no Atlas freeze yet, so the chart shows the newest one' : day && day !== m.session ? 'Differs from the chart session' : null;
  put(wrap, btn, dash(note), detail);
  return wrap;
}

// ---------------------------------------------------------------- segmented controls and the command search
export function seg(label, opts, value, on, cls = 'rsx-seg') {
  return h('div', { class: cls, role: 'group', 'aria-label': label }, ...opts.map(([v, t, name]) =>
    h('button', { type: 'button', 'aria-pressed': String(v === value), 'aria-label': name || null, title: name || null, onclick: () => { if (v !== value) on(v); } }, t)));
}

/** A persistent combobox: typing lists matching stocks and sectors with where each sits; Enter takes the highlighted
 *  one (or hands the text to the shipped find()), arrows move, Escape closes then clears. */
export function createSearch(cls) {
  let V = null, D = null, items = [], ix = -1;
  const input = h('input', { type: 'search', class: cls + '-input', role: 'combobox', 'aria-autocomplete': 'list', 'aria-expanded': 'false', 'aria-controls': 'rsx-search-list', autocomplete: 'off', spellcheck: 'false', 'aria-label': 'Find a stock or a sector' });
  const list = h('ul', { class: cls + '-list', id: 'rsx-search-list', role: 'listbox', hidden: true });
  const kbd = h('kbd', { class: cls + '-kbd', text: '/' , 'aria-hidden': 'true' });
  const root = h('div', { class: cls }, h('span', { class: cls + '-icon', 'aria-hidden': 'true' }), input, kbd, list);
  const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); ix = -1; };
  // A search is committed once, as in the shipped chart (Windows Chrome, 14 Dec): Enter finds, and the change event that
  // Chrome then fires for the same text (on blur, also while the page is redrawn around the field) does not find it again.
  const commit = () => { if (input.dataset.done === input.value) return; input.dataset.done = input.value; V.find(input.value); };
  const choose = (it) => { close(); if (it) input.value = it.value; commit(); };
  function fill() {
    const t = input.value.trim().toUpperCase().replace(/^NSE:/, '');
    if (!t || !V?.model) { items = []; close(); return; }
    const m = V.model, out = [];
    for (const s of m.sectors) if (s.name.toUpperCase().includes(t)) out.push({ kind: 'Sector', label: s.name, value: s.name, sub: `${D?.rows.find((r) => r.id === s.id)?.n ?? '–'} stocks`, k: null, starts: s.name.toUpperCase().startsWith(t) });
    for (const r of m.stocks) if (r.id.includes(t)) {
      const k = D?.stockQ.get(r.id) ?? null;
      out.push({ kind: 'Stock', label: r.id, value: r.id, sub: r.why ? `not drawn: ${whyText(r.why, V.horizon)}` : `${shortName(r.sectorName || '')} · ${pctS(r.x[V.horizon])}`, k, starts: r.id.startsWith(t), off: !!r.why });
    }
    out.sort((a, b) => b.starts - a.starts || (a.kind === 'Stock') - (b.kind === 'Stock') || a.label.localeCompare(b.label));
    items = out.slice(0, 8); ix = items.length ? 0 : -1;
    list.replaceChildren(...items.map((it, i) => h('li', { id: `rsx-opt-${i}`, role: 'option', class: 'rsx-opt' + (it.off ? ' rsx-opt-off' : ''), 'aria-selected': String(i === ix), onmousedown: (e) => { e.preventDefault(); choose(it); } },
      h('span', { class: 'rsx-opt-q', 'data-q': it.k || '' }), h('strong', { text: it.label }), h('small', { text: it.kind }), h('span', { class: 'rsx-opt-sub', text: it.sub }))));
    if (!items.length) list.replaceChildren(h('li', { class: 'rsx-opt rsx-opt-none', role: 'option', 'aria-disabled': 'true', text: `Nothing on this reading matches “${input.value.trim()}”` }));
    list.hidden = false; input.setAttribute('aria-expanded', 'true');
    if (ix >= 0) input.setAttribute('aria-activedescendant', `rsx-opt-${ix}`);
  }
  const move = (d) => { if (!items.length) return; ix = (ix + d + items.length) % items.length; [...list.children].forEach((li, i) => li.setAttribute('aria-selected', String(i === ix))); input.setAttribute('aria-activedescendant', `rsx-opt-${ix}`); };
  input.addEventListener('input', () => { delete input.dataset.done; V?.type(input.value); fill(); });
  input.addEventListener('change', commit);
  input.addEventListener('focus', () => { if (input.value) fill(); });
  input.addEventListener('blur', () => setTimeout(close, 120));
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (list.hidden) fill(); else move(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === 'Enter') { e.preventDefault(); choose(!list.hidden && ix >= 0 ? items[ix] : null); }
    else if (e.key === 'Escape') { if (!list.hidden) { e.preventDefault(); close(); } else if (input.value) { e.preventDefault(); input.value = ''; } }
  });
  // "/" focuses the search only while this chart is on the page, so other tabs keep the key
  document.addEventListener('keydown', (e) => { if (e.key === '/' && root.isConnected && !input.disabled && !e.ctrlKey && !e.metaKey && !e.altKey && !/^(INPUT|TEXTAREA|SELECT)$/i.test(document.activeElement?.tagName || '') && !document.activeElement?.isContentEditable) { e.preventDefault(); input.focus(); } });
  return {
    root, input,
    update(v, d) { V = v; D = d; const ready = V.gate.state === 'ready'; input.disabled = !ready;
      if (input.value !== (V.query || '')) { input.value = V.query || ''; delete input.dataset.done; }   // shows the shipped query state, as the shipped field does
      input.placeholder = ready ? (V.scope === 'stocks' ? 'Find a stock or sector' : 'Find a sector or stock') : 'Search waits for a drawn reading'; },
  };
}

// ---------------------------------------------------------------- the one RS5/RS20 × H40 chart, drawn by the redesign
/** opts: { compact, corners: 'field' | 'count' | 'none', labels } */
export function createScatter(opts = {}) {
  const root = h('div', { class: 'rsx-plot' + (opts.compact ? ' rsx-plot-compact' : '') });
  const svg = se('svg', { class: 'rsx-svg', tabindex: '0', role: 'group', 'aria-roledescription': 'scatter chart', 'aria-describedby': 'rsx-how' });
  const gQ = se('g', {}, svg), gGrid = se('g', {}, svg), gDots = se('g', {}, svg), gCross = se('g', { class: 'rsx-cross' }, svg), gLab = se('g', {}, svg), gRing = se('g', {}, svg);
  const tag = h('div', { class: 'rsx-tag', hidden: true, 'aria-hidden': 'true' });
  const live = h('p', { class: 'rsx-sr', role: 'status', 'aria-live': 'polite' });
  const how = h('p', { class: 'rsx-sr', id: 'rsx-how', text: 'Arrow keys move between points, Enter focuses the point, Escape clears the focus.' });
  root.append(svg, tag, live, how);
  let V = null, D = null, L = null, size = { w: 760, h: 480 }, active = null, hovered = null, frame = 0;
  const nodes = new Map();
  const narrow = () => size.w < 520;
  const box = () => {
    const m = opts.compact ? { l: 30, r: 8, t: 8, b: 26 } : { l: narrow() ? 34 : 46, r: narrow() ? 8 : 14, t: 10, b: narrow() ? 34 : 38 };
    return { ...m, x0: m.l, x1: size.w - m.r, y0: m.t, y1: size.h - m.b };
  };
  const sx = (X, b) => b.x0 + ((Math.max(-L.xHalf, Math.min(L.xHalf, X)) + L.xHalf) / (2 * L.xHalf)) * (b.x1 - b.x0);
  const sy = (Y, b) => b.y1 - ((Math.max(-L.yHalf, Math.min(L.yHalf, Y)) + L.yHalf) / (2 * L.yHalf)) * (b.y1 - b.y0);
  const radius = (p) => (p.kind === 'sector' ? Math.max(5, Math.min(13, 3.4 + 1.1 * Math.sqrt(p.valid || 1))) : opts.compact ? 2.6 : narrow() ? 3.4 : 3.6);
  const key = (p) => p.kind + ':' + p.id;
  function measure() {
    const w = Math.max(280, Math.round(root.clientWidth || size.w));
    const hh = opts.compact ? Math.round(Math.min(360, Math.max(220, w * 0.72))) : Math.round(w < 520 ? Math.min(460, w * 1.0) : Math.min(620, Math.max(420, w * 0.66)));
    if (w !== size.w || hh !== size.h) { size = { w, h: hh }; return true; }
    return false;
  }
  function draw() {
    if (!L) return;
    const b = box(), cx = sx(0, b), cy = sy(0, b);
    svg.setAttribute('viewBox', `0 0 ${size.w} ${size.h}`); svg.setAttribute('width', size.w); svg.setAttribute('height', size.h);
    svg.setAttribute('aria-label', `${L.points.length} ${L.scope}: return against the equal-weight market over ${L.horizon} sessions across, Atlas R up, completed session ${V.model.session}.`);
    gQ.replaceChildren(); gGrid.replaceChildren();
    // the four fields: only the Ahead · R+ field carries colour, so it reads first; the rest stay neutral
    const rect = (k, x, y, w, hh) => se('rect', { class: `rsx-field rsx-field-${k}`, x, y, width: Math.max(0, w), height: Math.max(0, hh) }, gQ);
    rect('ar', cx, b.y0, b.x1 - cx, cy - b.y0); rect('br', b.x0, b.y0, cx - b.x0, cy - b.y0); rect('af', cx, cy, b.x1 - cx, b.y1 - cy); rect('bf', b.x0, cy, cx - b.x0, b.y1 - cy);
    const xt = ticks(L.xHalf), yt = ticks(L.yHalf);
    for (const t of xt.values) {
      const x = sx(t, b);
      if (t !== 0) se('line', { class: 'rsx-tick', x1: x, x2: x, y1: b.y0, y2: b.y1 }, gGrid);
      if (!opts.compact || t === 0 || Math.abs(t) === Math.max(...xt.values)) se('text', { class: 'rsx-tl', x, y: b.y1 + 14, 'text-anchor': 'middle' }, gGrid).textContent = sgn(t, xt.dec) + (t === 0 ? '' : '%');
    }
    for (const t of yt.values) {
      const y = sy(t, b);
      if (t !== 0) se('line', { class: 'rsx-tick', x1: b.x0, x2: b.x1, y1: y, y2: y }, gGrid);
      if (!opts.compact || t === 0 || Math.abs(t) === Math.max(...yt.values)) se('text', { class: 'rsx-tl', x: b.x0 - 6, y: y + 3.5, 'text-anchor': 'end' }, gGrid).textContent = sgn(t, yt.dec);
    }
    se('line', { class: 'rsx-zero', x1: cx, x2: cx, y1: b.y0, y2: b.y1 }, gGrid);
    se('line', { class: 'rsx-zero', x1: b.x0, x2: b.x1, y1: cy, y2: cy }, gGrid);
    // corner readouts: the quadrant, its count and share of drawn points
    const corners = opts.corners || 'field';
    if (corners !== 'none') {
      const at = { ar: [b.x1 - 10, b.y0 + 10, 'end', 'top'], br: [b.x0 + 10, b.y0 + 10, 'start', 'top'], af: [b.x1 - 10, b.y1 - 10, 'end', 'bottom'], bf: [b.x0 + 10, b.y1 - 10, 'start', 'bottom'] };
      for (const k of ORDER) {
        const [x, y, anchor, v] = at[k], Q = D.q[k], big = corners === 'field' && !narrow();
        const g = se('g', { class: `rsx-corner rsx-corner-${k}` }, gGrid);
        if (big) {
          const ny = v === 'top' ? y + 26 : y - 14, ly = v === 'top' ? y + 41 : y;
          se('text', { class: 'rsx-corner-n', x, y: ny, 'text-anchor': anchor }, g).textContent = String(Q.n);
          const share = se('text', { class: 'rsx-corner-l', x, y: ly, 'text-anchor': anchor }, g);
          share.textContent = `${QUADS[k].short.toUpperCase()}  ·  ${Math.round(100 * Q.share)}%`;
        } else {
          se('text', { class: 'rsx-corner-l', x, y: v === 'top' ? y + 10 : y, 'text-anchor': anchor }, g).textContent = `${QUADS[k].short} ${Q.n}`;
        }
      }
    }
    if (!opts.compact) {
      se('text', { class: 'rsx-axis', x: b.x1, y: size.h - 4, 'text-anchor': 'end' }, gGrid).textContent = `Relative log return vs equal-weight market, ${L.horizon} sessions →`;
      se('text', { class: 'rsx-axis', x: 0, y: 0, 'text-anchor': 'end', transform: `translate(11 ${b.y0}) rotate(-90)` }, gGrid).textContent = 'Atlas R, H40 loss resilience →';
    }
    // points kept by identity, moved by transform (5 ↔ 20 slides sideways, as the live chart does)
    const want = new Set(), grp = V.group, foc = V.focus;
    for (const p of L.points) {
      const k = key(p); want.add(k);
      let c = nodes.get(k);
      if (!c) { c = se('circle', { class: 'rsx-dot', 'data-key': k }); if (p.kind === 'sector') c.dataset.group = p.id; nodes.set(k, c); c.style.transition = 'none'; }
      const q = quad(p.X, p.Y);
      c.setAttribute('r', radius(p));
      c.setAttribute('class', ['rsx-dot', `rsx-q-${q || 'line'}`, p.kind === 'sector' ? 'rsx-sector' : '', p.out ? 'rsx-out' : '', grp && !grp.has(p.id) && p.id !== foc ? 'rsx-dim' : '', grp && grp.has(p.id) ? 'rsx-in' : '', p.id === foc ? 'rsx-on' : '', hovered === p ? 'orb-hover' : ''].filter(Boolean).join(' '));
      c.style.transform = `translate(${sx(p.X, b)}px, ${sy(p.Y, b)}px)`;
      gDots.append(c);
    }
    for (const [k, c] of nodes) if (!want.has(k)) { c.remove(); nodes.delete(k); }
    for (const c of gDots.querySelectorAll('.rsx-in')) gDots.append(c);
    const fc = gDots.querySelector('.rsx-on'); if (fc) gDots.append(fc);
    requestAnimationFrame(() => { for (const c of nodes.values()) c.style.transition = ''; });
    // crosshair to both axes for the focused point, with its values on the axes
    gCross.replaceChildren();
    const fp = L.points.find((p) => p.id === foc);
    if (fp && !opts.compact) {
      const x = sx(fp.X, b), y = sy(fp.Y, b);
      se('line', { class: 'rsx-cross-l', x1: x, x2: x, y1: y, y2: b.y1 }, gCross);
      se('line', { class: 'rsx-cross-l', x1: b.x0, x2: x, y1: y, y2: y }, gCross);
      const badge = (bx, by, text, anchor) => { const t = se('text', { class: 'rsx-cross-t', x: bx, y: by, 'text-anchor': anchor }, gCross); t.textContent = text; const bb = t.getBBox ? t.getBBox() : null; if (bb) gCross.insertBefore(se('rect', { class: 'rsx-cross-b', x: bb.x - 4, y: bb.y - 2, width: bb.width + 8, height: bb.height + 4, rx: 2 }), t); };
      badge(x, b.y1 + 14, pctS(fp.X), 'middle');
      badge(b.x0 - 6, y + 3.5, num(fp.Y), 'end');
    }
    labels(b);
    ring();
  }
  function labels(b) {
    gLab.replaceChildren();
    const foc = V.focus, grp = V.group, far = (p) => Math.hypot(p.X / L.xHalf, p.Y / L.yHalf);
    let plan = [];
    if (L.scope === 'sectors') plan = L.points.map((p) => ({ p, must: p.id === foc }));
    else {
      const seen = new Set(), push = (p, must) => { if (p && !seen.has(p.id)) { seen.add(p.id); plan.push({ p, must }); } };
      push(L.points.find((p) => p.id === foc), true);
      if (V.match) for (const p of L.points.filter((q) => q.id.includes(V.match)).slice(0, 6)) push(p, false);
      if (grp) for (const p of L.points.filter((q) => grp.has(q.id)).sort((a, c) => far(c) - far(a)).slice(0, opts.compact ? 4 : 10)) push(p, false);
      else if (!opts.compact) for (const p of D.q.ar.pts.slice(0, narrow() ? 3 : 6)) push(p, false);   // the furthest-ahead Ahead · R+ names
      if (!grp && !opts.compact) for (const p of [...L.points].sort((a, c) => far(c) - far(a)).slice(0, narrow() ? 2 : 4)) push(p, false);
    }
    if (opts.compact && L.scope === 'sectors') plan = plan.filter((x) => x.must);
    const probe = se('text', { class: 'rsx-lab' }, gLab), items = [];
    let ext = null;
    try { probe.textContent = 'Hg'; const bb = probe.getBBox(); if (bb && bb.height > 0) ext = { up: Math.ceil(-bb.y), down: Math.ceil(bb.y + bb.height) }; } catch (e) { /* not drawn yet */ }
    if (!ext || ext.up < 8 || ext.down < 0) ext = { up: 12, down: 3 };
    for (const { p, must } of plan) {
      const on = p.id === foc;
      probe.setAttribute('class', on ? 'rsx-lab rsx-lab-on' : 'rsx-lab');
      probe.textContent = p.kind === 'sector' ? shortName(p.name) : p.id;
      const wd = (probe.getComputedTextLength ? probe.getComputedTextLength() : 0) || probe.textContent.length * 6.6;
      items.push({ id: key(p), x: sx(p.X, b), y: sy(p.Y, b), r: radius(p), w: wd + 4, h: ext.up + ext.down, must, on, text: probe.textContent });
    }
    probe.remove();
    const obstacles = L.points.map((p) => { const x = sx(p.X, b), y = sy(p.Y, b), r = radius(p); return [x - r, y - r, x + r, y + r]; });
    const placed = placeLabels(items, [b.x0 + 2, b.y0 + 2, b.x1 - 2, b.y1 - 2], obstacles).placed;
    const byId = new Map(items.map((i) => [i.id, i])), kept = [];
    const hit = (a, c) => !(a[2] <= c[0] || a[0] >= c[2] || a[3] <= c[1] || a[1] >= c[3]);
    for (const pl of placed) {
      const it = byId.get(pl.id);
      if (!it.on && kept.some((k) => hit(pl.box, k))) continue;
      kept.push(pl.box);
      if (pl.leader) se('line', { class: 'rsx-leader', x1: pl.leader[0], y1: pl.leader[1], x2: pl.leader[2], y2: pl.leader[3] }, gLab);
      se('text', { class: 'rsx-lab' + (it.on ? ' rsx-lab-on' : ''), x: pl.x + 2, y: pl.box[3] - ext.down }, gLab).textContent = it.text;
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
  const say = (p) => `${p.kind === 'sector' ? p.name : p.id}. ${position(p.X, p.Y)}. Return ${pctS(p.X)} over ${L.horizon} sessions. Atlas R ${num(p.Y)}.`;
  function showTag(p) {
    if (!p) { tag.hidden = true; return; }
    const b = box(), x = sx(p.X, b), y = sy(p.Y, b);
    put(tag, h('strong', { text: p.kind === 'sector' ? shortName(p.name) : p.id }), h('span', { text: `${pctS(p.X)} · R ${num(p.Y)}` }));
    tag.hidden = false;
    const r = svg.getBoundingClientRect(), k = (r.width || size.w) / size.w;
    const tw = tag.offsetWidth || 120;
    const left = x * k + 12 + tw > (r.width || size.w) ? x * k - 12 - tw : x * k + 12;
    tag.style.left = `${Math.max(0, left)}px`; tag.style.top = `${Math.max(0, y * k - 14)}px`;
  }
  const local = (e) => { const r = svg.getBoundingClientRect(); return [(e.clientX - r.left) * (size.w / (r.width || size.w)), (e.clientY - r.top) * (size.h / (r.height || size.h))]; };
  const near = (mx, my, reach) => {
    const b = box(); let best = null, bd = reach * reach;
    const pass = (only) => { for (const p of L.points) { if (only && V.group && !V.group.has(p.id) && p.id !== V.focus) continue; const dx = sx(p.X, b) - mx, dy = sy(p.Y, b) - my, d = dx * dx + dy * dy; if (d <= bd) { bd = d; best = p; } } };
    pass(L.scope === 'stocks' && !!V.group); if (!best) pass(false);
    return best;
  };
  const railSync = (p, on) => { if (!p || p.kind !== 'sector') return; for (const it of root.closest('.orb-workspace')?.querySelectorAll('[data-rail-group]') || []) if (it.dataset.railGroup === p.id) it.classList.toggle('orb-hover', on); };
  const setHover = (p) => { if (p === hovered) return; if (hovered) { nodes.get(key(hovered))?.classList.remove('orb-hover'); railSync(hovered, false); } hovered = p; if (p) { nodes.get(key(p))?.classList.add('orb-hover'); railSync(p, true); } svg.style.cursor = p ? 'pointer' : ''; showTag(p); opts.onHover?.(p); };
  svg.addEventListener('pointermove', (e) => { if (!L || e.pointerType === 'touch') return; const [mx, my] = local(e); setHover(near(mx, my, 14)); });
  svg.addEventListener('pointerleave', () => setHover(null));
  svg.addEventListener('click', (e) => { if (!L) return; const [mx, my] = local(e), p = near(mx, my, e.pointerType === 'touch' ? 24 : 14); if (p) { active = key(p); V.pick(p); } else if (V.focus) V.pick(null); });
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
        for (const p of L.points) { if (p === cur) continue; const dx = sx(p.X, b) - x0, dy = sy(p.Y, b) - y0, along = dx * dir[0] + dy * dir[1]; if (along <= 0.5) continue; const d = along + Math.abs(dx * dir[1] - dy * dir[0]) * 2.5; if (d < bd) { bd = d; next = p; } }
      }
      if (next) { active = key(next); ring(); showTag(next); live.textContent = say(next); }
    } else if (e.key === 'Enter' || e.key === ' ') { if (cur) { e.preventDefault(); V.pick(cur); } }
    else if (e.key === 'Escape') { active = null; ring(); showTag(null); if (V.focus || V.groupId) { e.preventDefault(); V.clear(); } }
  });
  svg.addEventListener('blur', () => { if (!hovered) showTag(null); });
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { if (L && root.clientWidth && measure()) draw(); }); }).observe(root);
  return {
    root, svg,
    update(v, d) {
      V = v; D = d; L = d ? d.L : null;
      if (!L) { for (const c of nodes.values()) c.remove(); nodes.clear(); return; }
      if (active && !L.points.some((q) => key(q) === active)) active = null;
      const fp = L.points.find((p) => p.id === V.focus && (V.scope === 'stocks' ? p.kind === 'stock' : p.kind === 'sector'));
      if (fp) active = key(fp);
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => { measure(); draw(); });
    },
    highlight(id, on) { const p = L?.points.find((q) => q.id === id); if (p) nodes.get(key(p))?.classList.toggle('orb-hover', on); },
    attached() { if (L) { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { measure(); draw(); }); } },
  };
}

/** The not-drawn line: how many points the reading has, how many are drawn, why the rest are not. */
export function exclusions(L, cls) {
  const ex = Object.entries(L.excluded).sort((a, b) => b[1] - a[1]), noun = L.scope;
  const missing = L.total - L.points.length;
  const kids = [h('span', { text: `${L.points.length} of ${L.total} ${noun} drawn` })];
  if (missing) {
    const d = h('details', { class: cls + '-ex' }, h('summary', { text: `${missing} not drawn` }), h('ul', {}, ...ex.map(([k, n]) => h('li', { text: `${n} · ${whyText(k, L.horizon)}` }))));
    kids.push(d);
  } else kids.push(h('span', { text: 'none left out' }));
  if (L.beyond) kids.push(h('span', { text: `${L.beyond} beyond the scale, drawn on the edge` }));
  return kids;
}

/** The refusal panel: the shipped gate's own words, and its jump when the dashboard date has no freeze. */
export function refusal(V, cls) {
  const g = V.gate, title = g.state === 'loading' ? 'Waiting for a matching reading' : g.mismatch ? `No reading for ${dayLong(g.mismatch)}` : 'No matching evidence';
  return h('div', { class: cls + ' rsx-gate rsx-gate-' + g.state, role: 'status' },
    h('div', { class: 'rsx-gate-mark', 'aria-hidden': 'true' }),
    h('div', { class: 'rsx-gate-body' },
      h('strong', { class: 'rsx-gate-title', text: title }),
      h('p', { text: g.text }),
      g.state === 'refused' ? h('p', { class: 'rsx-gate-why', text: 'Nothing is drawn rather than mix sessions or show a guess. The Leadership migration card keeps its own clock.' }) : null,
      g.state === 'refused' && V.jump ? h('button', { type: 'button', class: 'rsx-btn rsx-btn-primary rsx-jump', onclick: V.jump.go, title: 'Moves the dashboard date to the Atlas freeze; the Leadership migration clock is unchanged' }, `Show ${dayLong(V.jump.session)}`) : null));
}

export const quadChip = (k, cls = 'rsx-qchip') => (k ? h('span', { class: `${cls} ${cls}-${k}`, text: QUADS[k].title }) : h('span', { class: `${cls} ${cls}-line`, text: 'On a zero line' }));

/** What the inspector says about the focused record, in one place for both directions. */
export function facts(V, D, F) {
  const r = F.rec, hz = V.horizon, other = F.other;
  if (r.kind === 'stock') {
    const rows = [
      { k: `Return, ${hz} sessions`, v: pctS(r.x[hz]), on: true, tone: Math.sign(r.x[hz] || 0) },
      { k: `Return, ${other} sessions`, v: pctS(r.x[other]), tone: Math.sign(r.x[other] || 0) },
      { k: 'Atlas R (H40)', v: num(r.R), on: true, tone: Math.sign(r.R || 0) },
      { k: 'R gate', v: r.rState ? String(r.rState).replace('_', ' ') : '–' },
      { k: 'Loss episodes', v: isNum(r.episodes) ? String(r.episodes) : '–' },
    ];
    const notes = [];
    if (!F.pt) notes.push(`Not on this chart: ${whyText(F.why, hz)}.`);
    if (F.rankQ) notes.push(`#${F.rankQ[0]} of ${F.rankQ[1]} in ${QUADS[F.k].title} by ${hz}-session return`);
    if (F.rankS && F.sectorRow) notes.push(`#${F.rankS[0]} of ${F.rankS[1]} drawn in ${shortName(F.sectorRow.name)}`);
    if (F.pt && F.kOther && F.kOther !== F.k) notes.push(`At ${other} sessions it sits in ${QUADS[F.kOther].title}`);
    if (F.pt?.out) notes.push('Beyond the scale: drawn on the edge at its true direction');
    return { title: r.id, sub: [r.sectorName, r.industryName].filter(Boolean).join(' › '), rows, notes };
  }
  const s = F.sectorRow;
  const rows = [
    { k: `Return, ${hz} sessions`, v: pctS(r.x[hz]), on: true, tone: Math.sign(r.x[hz] || 0) },
    { k: `Return, ${other} sessions`, v: pctS(r.x[other]), tone: Math.sign(r.x[other] || 0) },
    { k: 'Atlas R (median)', v: num(r.R), on: true, tone: Math.sign(r.R || 0) },
    { k: 'R supported', v: r.cov ? `${r.cov.rk} of ${r.cov.elig}` : '–' },
    { k: 'Valid returns', v: isNum(r.valid) ? `${r.valid} of ${r.members}` : '–' },
  ];
  const notes = [];
  if (!F.pt) notes.push(`Not on this chart: ${whyText(F.why, hz)}.`);
  if (s) notes.push(`Constituents drawn: ${s.q.ar} ahead with R+, ${s.q.br} behind with R+, ${s.q.af} ahead with R−, ${s.q.bf} behind with R−`);
  return { title: r.name, sub: 'Sector', rows, notes, sector: s };
}
