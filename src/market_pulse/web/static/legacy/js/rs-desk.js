// Relative Strength workspace, layouts A and B (15 Dec 2026; presentation and interaction only). Reads the shipped
// chartView() contract (rotation.js) and the shipped model (rs-model.js): the same gate, the same joined records,
// the same layer() points and exclusions, the same handlers. It adds four things, all client-side over the reading
// already loaded: a sortable ranking ledger, a faithful scatter (rs-plot.js), pinned peers with signed differences
// against a reference (rs-rank.js), and a glance line that names who leads, who lags and whether the leaders also
// have Atlas R above 0. No new request, no new score, no recommendation.
//   A, plot-first: the scatter is the dominant element; the ledger and the pinned comparison sit beneath it.
//   B, comparison-led: the ledger and the scatter side by side and linked; the pinned comparison has its own region.
// Leadership migration (rotation.js railBlock) sits to the right of this section on desktop, untouched.
import { h, put, num, pctS, sgn, dayLong, provenance, seg, createSearch, refusal, exclusions, shortName, whyText } from './rs-field-parts.js';
import { isNum, layer, domain } from './rs-model.js';
import { METRICS, SORTABLE, MAX_PINS, cell, sorted, cleanSort, compare, glance } from './rs-rank.js';
import { createPlot, signClass } from './rs-plot.js';
import { pulseInfo } from './util.js';

const NA = 'N/A';
const fmtRS = (v) => (isNum(v) ? pctS(v) : NA);
const fmtR = (v) => (isNum(v) ? num(v) : NA);
const fmtOf = (k) => (k === 'R' ? fmtR : fmtRS);
const diffText = (k, v) => (k === 'R' ? `${sgn(v)} R` : `${sgn(v)} log pp`);
const label = (rec) => (rec.kind === 'sector' ? rec.name : rec.id);
const joinNames = (xs) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} and ${xs.at(-1)}` : xs[0] || '');

/** Everything the page derives from one reading, cached on its identity (model, scope, horizon, group, range). */
export function deriveDesk(V, cache) {
  const m = V.model;
  if (!m) return null;
  const k = [m.session, m.rotation.snapshot, V.scope, V.horizon, V.groupId || '', V.full ? 1 : 0].join('|');
  if (cache.k === k && cache.model === m) return cache.d;
  const L = cache.Lk === [m.session, m.rotation.snapshot, V.scope, V.horizon].join('|') && cache.model === m ? cache.L : layer(m, V.scope, V.horizon);
  // the scale: as published (99th percentile, padded), or the full range of what is drawn; nothing beyond is hidden
  const maxX = Math.max(0, ...L.points.map((p) => Math.abs(p.X))), maxY = Math.max(0, ...L.points.map((p) => Math.abs(p.Y)));
  const xh = V.full ? Math.max(L.xHalf, domain([maxX], { q: 1, pad: 1.04, floor: 0.5 })) : L.xHalf;
  const yh = V.full ? Math.max(L.yHalf, domain([maxY], { q: 1, pad: 1.04 })) : L.yHalf;
  const out = new Set(L.points.filter((p) => Math.abs(p.X) > xh || Math.abs(p.Y) > yh).map((p) => p.kind + ':' + p.id));
  const recs = V.scope === 'stocks' ? m.stocks : m.sectors;
  const rows = V.group ? recs.filter((r) => V.group.has(r.id)) : recs;
  // for the search list: drawn stocks per sector and the sign of each stock's RS on this horizon
  const counts = new Map(), sign = new Map();
  if (V.scope === 'stocks') for (const p of L.points) { counts.set(p.sector, (counts.get(p.sector) || 0) + 1); sign.set(p.id, signClass(p.X)); }
  else for (const r of m.stocks) if (!r.why && isNum(r.x[V.horizon])) { counts.set(r.sector, (counts.get(r.sector) || 0) + 1); sign.set(r.id, signClass(r.x[V.horizon])); }
  const d = { L, xh, yh, out, beyond: out.size, rows, G: glance(rows, V.horizon), search: { rows: m.sectors.map((s) => ({ id: s.id, n: counts.get(s.id) || 0 })), stockQ: sign } };
  Object.assign(cache, { k, model: m, d, L, Lk: [m.session, m.rotation.snapshot, V.scope, V.horizon].join('|') });
  return d;
}

/** The first five seconds, in one sentence: who leads, who lags, and whether the leaders also have R above 0. */
export function takeaway(V, D) {
  const G = D.G, hz = V.horizon, noun = V.scope === 'stocks' ? (V.group ? `${V.groupLabel} stocks` : 'stocks') : 'sectors';
  if (!G.total) return `No ${noun} have a ${hz}-session relative strength on this reading.`;
  const nm = (p) => (p.kind === 'sector' ? p.name : p.id);   // sentences use the full NSE name; chips use the code
  const lead = G.lead.filter((p) => p.X > 0).slice(0, 2).map(nm), lag = G.lag.filter((p) => p.X < 0).slice(0, 2).map(nm);
  const parts = [];
  if (lead.length && lag.length) parts.push(`${joinNames(lead)} lead${lead.length > 1 ? '' : 's'} and ${joinNames(lag)} lag${lag.length > 1 ? '' : 's'} the equal-weight market over ${hz} sessions.`);
  else if (lead.length) parts.push(`${joinNames(lead)} lead${lead.length > 1 ? '' : 's'} the equal-weight market over ${hz} sessions; none lag it.`);
  else if (lag.length) parts.push(`None lead the equal-weight market over ${hz} sessions; ${joinNames(lag)} lag${lag.length > 1 ? '' : 's'} most.`);
  const one = noun.replace(/s$/, '');
  if (!G.ahead) parts.push(`None of the ${noun} are ahead of the market.`);
  else if (G.ahead === 1) parts.push(`The one ${one} ahead of the market ${G.aheadR ? 'also has' : 'does not have'} Atlas R above 0.`);
  else parts.push(`${G.aheadR} of the ${G.ahead} ${noun} ahead of the market also have Atlas R above 0.`);
  return parts.join(' ');
}

export function createDesk({ openStock, openChart = () => false, dashboardDay = () => null }) {
  const cache = {};
  const root = h('section', { class: 'rsx rsx-a rsv rsv-b', 'aria-labelledby': 'rsx-a-title' });
  const search = createSearch('rsx-a-search');
  const head = h('header', { class: 'rsx-a-head' }), take = h('p', { class: 'rsx-a-take' }), meta = h('div', { class: 'rsx-a-meta' }), gate = h('div', { class: 'rsx-a-gatewrap' });
  const glanceBox = h('div', { class: 'rsv-glance', 'aria-label': 'At a glance' });
  // the ledger: rows built once per reading, universe and group, and kept, so a sort, a pin, a theme or a scope switch
  // back never rebuilds them; a sort only reorders, and a redraw touches only the rows whose pin, focus or horizon state changed
  const ledgerHead = h('div', { class: 'rsv-sec-head' }), thead = h('thead'), tbody = h('tbody');
  const table = h('table', { class: 'rsv-table rsv-ledger-table' }, h('caption', { class: 'rsx-sr', text: 'Ranking' }), thead, tbody);
  const ledger = h('section', { class: 'rsv-ledger', 'aria-labelledby': 'rsv-ledger-title' }, ledgerHead, h('div', { class: 'rsv-scroll', tabindex: '0', role: 'region', 'aria-labelledby': 'rsv-ledger-title' }, table));
  // the chart
  const plot = createPlot({ onHover: (p) => hoverRow(p) });
  const focusBar = h('div', { class: 'rsx-a-insp rsv-focus', 'aria-live': 'polite' }), groupBar = h('div', { class: 'rsx-a-group' }), plotHead = h('div', { class: 'rsv-sec-head rsv-plot-head' });
  const chart = h('section', { class: 'rsv-chart', 'aria-labelledby': 'rsv-chart-title' }, plotHead, groupBar, focusBar, plot.root);
  // the pinned comparison
  const cmp = h('section', { class: 'rsv-cmp', 'aria-labelledby': 'rsv-cmp-title' });
  const stage = h('div', { class: 'rsx-a-stage rsv-body' }, glanceBox, ledger, chart, cmp);
  const foot = h('footer', { class: 'rsx-a-foot' });
  root.append(head, take, meta, gate, stage, foot);
  let V = null, D = null, trs = new Map(), hotRow = null, sets = new Map(), setsModel = null, cur = null;

  // ---------------------------------------------------------------- header and context
  function header() {
    put(head,
      h('div', { class: 'rsx-a-id' }, h('span', { class: 'rsx-a-kicker', text: 'Relative Strength' }),
        h('h2', { id: 'rsx-a-title' }, h('span', { class: 'rsx-a-scope', text: V.scope === 'stocks' ? 'Stocks' : 'Sectors' }),
          h('span', { class: 'rsx-a-axes', text: 'relative strength against loss resilience' }))),
      h('div', { class: 'rsx-a-tools' },
        h('div', { class: 'rsx-a-controls' },
          seg('Show', [['sectors', 'Sectors'], ['stocks', 'Stocks']], V.scope, V.setScope, 'rsx-a-seg'),
          seg('Return horizon', [[5, '5D', '5 sessions'], [20, '20D', '20 sessions']], V.horizon, V.setHorizon, 'rsx-a-seg rsx-a-seg-hz'),
          seg('Layout preview', [['a', 'A', 'Layout A, plot first'], ['b', 'B', 'Layout B, comparison led']], V.layout, V.setLayout, 'rsx-a-seg rsv-seg-lay')),
        search.root));
  }
  function context() {
    const m = V.model, L = D ? D.L : null;
    const chip = (k, v, title) => h('span', { class: 'rsv-ctx', title: title || null }, h('span', { class: 'rsv-ctx-k', text: k }), h('span', { class: 'rsv-ctx-v', text: v }));
    const universe = !L ? null : V.scope === 'stocks'
      ? (V.group ? `${V.groupLabel} · ${D.rows.filter((r) => L.points.some((p) => p.id === r.id)).length} of ${D.rows.length} stocks drawn` : `Stocks · ${L.points.length} of ${L.total} drawn`)
      : `Sectors · ${L.points.length} of ${L.total} drawn`;
    put(meta, h('div', { class: 'rsv-ctxs' },
      chip('Benchmark', 'Equal-weight market', 'RS is each name\'s log return minus the equal-weight market\'s, over the horizon'),
      chip('Horizon', `${V.horizon} sessions`),
      m ? chip('Universe', universe) : null),
    provenance(V, 'rsx-a-prov', dashboardDay()));
  }

  // ---------------------------------------------------------------- the glance strip
  function glanceStrip() {
    const G = D.G, hz = V.horizon, nm = (p) => (p.kind === 'sector' ? shortName(p.name) : p.id);
    const list = (title, pts) => h('div', { class: 'rsv-gl' }, h('span', { class: 'rsx-a-label', text: title }),
      pts.length ? h('ol', { class: 'rsv-gl-list' }, ...pts.map((p) => h('li', {}, h('button', { type: 'button', class: 'rsv-link', onclick: () => V.pick(p) }, nm(p)), h('span', { class: 'rsx-mono rsx-' + signClass(p.X), text: pctS(p.X) })))) : h('span', { class: 'rsv-muted', text: 'None' }));
    const pins = new Set(V.pins);
    put(glanceBox,
      list(`Leading · RS ${hz}D`, G.lead.filter((p) => p.X > 0).slice(0, 3)),
      list(`Lagging · RS ${hz}D`, G.lag.filter((p) => p.X < 0).slice(0, 3)),
      h('div', { class: 'rsv-gl' }, h('span', { class: 'rsx-a-label', text: 'Leaders with Atlas R above 0' }),
        h('p', { class: 'rsv-gl-stat' }, h('b', { class: 'rsx-mono', text: `${G.topR} of ${G.top}` }), ` strongest by RS ${hz}D`),
        h('p', { class: 'rsv-gl-sub' }, h('b', { class: 'rsx-mono', text: `${G.aheadR} of ${G.ahead}` }), ' ahead of the market')),
      h('div', { class: 'rsv-gl rsv-gl-cand' }, h('span', { class: 'rsx-a-label', text: 'Ahead with R above 0 · pin to compare' }),
        G.candidates.length ? h('div', { class: 'rsv-chips' }, ...G.candidates.map((p) => {
          const on = pins.has(p.id), full = !on && pins.size >= MAX_PINS;
          return h('button', { type: 'button', class: 'rsv-chip', 'aria-pressed': String(on), disabled: full || null, title: full ? `Up to ${MAX_PINS} can be pinned` : null,
            'aria-label': `${on ? 'Unpin' : 'Pin'} ${p.kind === 'sector' ? p.name : p.id}`, onclick: () => V.togglePin(p.id) },
          h('span', { class: 'rsv-chip-mark', 'aria-hidden': 'true', text: on ? '✓' : '+' }), nm(p));
        })) : h('span', { class: 'rsv-muted', text: 'None on this reading' })));
  }

  // ---------------------------------------------------------------- the ledger
  const sortLabel = (s) => `${METRICS[s.key].label}, ${s.dir === 'desc' ? 'highest' : 'lowest'} first`;
  function sortHead(k, s, extra = '') {
    const on = s.key === k, dir = on ? s.dir : null;
    return h('th', { scope: 'col', class: `rsv-num rsv-c-${k}${extra}`, 'aria-sort': on ? (dir === 'asc' ? 'ascending' : 'descending') : 'none' },
      h('button', { type: 'button', class: 'rsv-sort' + (on ? ' rsv-sort-on' : ''), onclick: () => V.setSort(k),
        title: on ? `Sorted ${dir === 'desc' ? 'highest' : 'lowest'} first. Press to reverse.` : `Sort by ${METRICS[k].label}, highest first` },
      h('span', { text: METRICS[k].label }), h('span', { class: 'rsv-sort-ind', 'aria-hidden': 'true', text: on ? (dir === 'desc' ? '▼' : '▲') : '↕' })));
  }
  function buildRows() {
    const out = new Map();
    for (const r of D.rows) {
      const pinBtn = h('button', { type: 'button', class: 'rsv-pin', 'aria-pressed': 'false', 'aria-label': `Pin ${label(r)}`, onclick: (e) => { e.stopPropagation(); V.togglePin(r.id); } });
      const name = h('button', { type: 'button', class: 'rsv-name', onclick: () => V.pick(r) },
        h('strong', { text: r.kind === 'sector' ? r.name : r.id }),
        r.kind === 'stock' && r.sectorName ? h('small', { text: shortName(r.sectorName) }) : null);
      const tds = SORTABLE.map((k) => {
        const c = cell(r, k);
        return h('td', { class: `rsv-num rsv-c-${k}` + (isNum(c.v) ? '' : ' rsv-na'), title: isNum(c.v) ? null : c.why },
          isNum(c.v) ? h('span', { class: 'rsx-mono' + (k === 'R' ? '' : ' rsx-' + signClass(c.v)), text: fmtOf(k)(c.v) }) : h('span', { class: 'rsv-na-v' }, NA, h('span', { class: 'rsx-sr', text: `: ${c.why}` })));
      });
      // Open chart and Open stock card on every stock row (owner, 15 Dec 2026): both open a new tab straight from the
      // row, so this page keeps its sort, scope, pins, selection and scroll, and nothing here is redrawn. + stays the
      // pin alone; the name still selects the stock on the chart. Each action reads the newest view (V) when pressed,
      // so a row kept from an earlier reading never opens a stale day.
      const acts = r.kind === 'stock' ? h('td', { class: 'rsv-open' },
        h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet rsv-act', 'aria-label': `Open ${r.id} chart in a new tab`, title: `Open ${r.id} chart`, onclick: (e) => { e.stopPropagation(); openChart(r.id); } }, 'Chart'),
        h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet rsv-act', 'aria-label': `Open ${r.id} stock card in a new tab`, title: `Open ${r.id} stock card`, onclick: (e) => { e.stopPropagation(); openStock(r.id, V); } }, 'Stock card')) : null;
      const tr = h('tr', { class: 'rsv-row', 'data-id': r.id }, h('th', { scope: 'row', class: 'rsv-first' }, pinBtn, name), ...tds, acts);
      tr.addEventListener('pointerenter', () => plot.highlight(r.id, true));
      tr.addEventListener('pointerleave', () => plot.highlight(r.id, false));
      out.set(r.id, { tr, pinBtn, r });
    }
    return { trs: out, order: null, pins: new Map(), focus: null, hz: null, full: null };
  }
  function paintPin(x, pins, full) {
    const { pinBtn, tr, r } = x, n2 = pins.get(r.id);
    pinBtn.setAttribute('aria-pressed', String(!!n2));
    pinBtn.textContent = n2 ? String(n2) : '+';
    pinBtn.setAttribute('aria-label', `${n2 ? 'Unpin' : 'Pin'} ${label(r)}${n2 ? `, pinned ${n2}` : ''}`);
    pinBtn.disabled = !n2 && full;
    pinBtn.title = !n2 && full ? `Up to ${MAX_PINS} can be pinned` : n2 ? 'Unpin' : 'Pin to compare';
    tr.classList.toggle('rsv-pinned', !!n2);
  }
  function ledgerView() {
    const s = cleanSort(V.sort), n = D.rows.length;
    put(ledgerHead, h('h3', { id: 'rsv-ledger-title', text: V.scope === 'stocks' ? (V.group ? `${V.groupLabel} constituents` : 'Stocks ranked') : 'Sectors ranked' }),
      h('span', { class: 'rsv-sec-note', text: `${n} · ${sortLabel(s)} · N/A last` }));
    put(thead, h('tr', {}, h('th', { scope: 'col', class: 'rsv-first' }, h('span', { text: V.scope === 'stocks' ? 'Stock' : 'Sector' })), ...SORTABLE.map((k) => sortHead(k, s, V.horizon === (k === 'rs5' ? 5 : k === 'rs20' ? 20 : 0) ? ' rsv-hz' : '')),
      V.scope === 'stocks' ? h('th', { scope: 'col', class: 'rsv-open' }, h('span', { class: 'rsx-sr', text: 'Open' })) : null));
    if (setsModel !== V.model) { sets.clear(); setsModel = V.model; cur = null; }
    const sk = V.scope + '|' + (V.groupId || '');
    let S = sets.get(sk);
    if (!S) { S = buildRows(); sets.set(sk, S); }
    const order = s.key + '|' + s.dir;
    if (cur !== S || S.order !== order) {
      if (S.order !== order) { S.order = order; S.rows = sorted([...S.trs.values()], s, (x) => x.r).map((x) => x.tr); }
      // an empty reading says so in the table, never as a bare header (Stocks ranked readiness, 15 Dec 2026)
      tbody.replaceChildren(...(S.rows.length ? S.rows : [emptyRow()]));
      cur = S; trs = S.trs; hotRow = null;
    }
    table.dataset.hz = String(V.horizon);
    // only the rows whose state changed: pins added, removed or renumbered, the focus, the horizon, the four-pin limit
    const pins = new Map(V.pins.map((id, i) => [id, i + 1])), full = V.pins.length >= MAX_PINS;
    if (S.full !== full) for (const x of S.trs.values()) paintPin(x, pins, full);
    else for (const id of new Set([...pins.keys(), ...S.pins.keys()])) if (pins.get(id) !== S.pins.get(id) && S.trs.has(id)) paintPin(S.trs.get(id), pins, full);
    if (S.focus !== V.focus) { S.trs.get(S.focus)?.tr.classList.remove('rsv-on'); S.trs.get(V.focus)?.tr.classList.add('rsv-on'); }
    if (S.hz !== V.horizon) for (const { tr, r } of S.trs.values()) tr.classList.toggle('rsv-off', !!r.why || !isNum(r.x[V.horizon]));
    Object.assign(S, { pins, full, focus: V.focus, hz: V.horizon });
  }
  function emptyRow() {
    const noun = V.scope === 'stocks' ? (V.group ? `${V.groupLabel} stocks` : 'stocks') : 'sectors';
    return h('tr', { class: 'rsv-empty' }, h('td', { colspan: String(SORTABLE.length + (V.scope === 'stocks' ? 2 : 1)), role: 'status',
      text: `No ${noun} in the reading for ${V.model.session}.` }));
  }
  function hoverRow(p) {
    if (hotRow) hotRow.classList.remove('rsv-hot');
    hotRow = p ? trs.get(p.id)?.tr || null : null;
    if (hotRow) hotRow.classList.add('rsv-hot');
  }

  // ---------------------------------------------------------------- the chart's head, focus bar and group bar
  function chartChrome() {
    put(plotHead, h('h3', { id: 'rsv-chart-title', text: `RS ${V.horizon}D against Atlas R` }),
      h('div', { class: 'rsv-legend', 'aria-label': 'Legend' },
        h('span', {}, h('i', { class: 'rsv-key rsv-key-up' }), 'Ahead of market'), h('span', {}, h('i', { class: 'rsv-key rsv-key-down' }), 'Behind'),
        h('span', {}, h('i', { class: 'rsv-key rsv-key-out' }), 'Beyond scale'), h('span', {}, h('i', { class: 'rsv-key rsv-key-pin' }), 'Pinned')),
      h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet rsv-range', 'aria-pressed': String(!!V.full), onclick: () => V.setRange(!V.full),
        title: V.full ? 'Back to the published scale (99th percentile)' : 'Widen the axes so every point sits at its true position' }, V.full ? 'Published scale' : 'Full range'));
    if (V.groupId && V.scope === 'stocks') {
      const n = V.group ? V.group.size : 0, drawn = D.L.points.filter((p) => V.group.has(p.id)).length;
      put(groupBar, h('span', { class: 'rsx-a-label', text: 'Constituents of' }), h('strong', { text: V.groupLabel }), h('span', { class: 'rsx-mono', text: `${drawn} of ${n} drawn` }),
        h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet', onclick: V.clearGroup }, 'Show all stocks'));
      groupBar.hidden = false;
    } else { put(groupBar); groupBar.hidden = true; }
    const r = V.focusRec;
    if (!r) { put(focusBar, h('p', { class: 'rsv-hint', text: 'Nothing selected.' }), pulseInfo('rsv-focus-info', 'Selecting and pinning', 'Select a row or a point to see its values.', `Pin up to ${MAX_PINS} to compare them side by side.`)); return; }
    const on = V.pins.includes(r.id), full = !on && V.pins.length >= MAX_PINS;
    const val = (k) => { const c = cell(r, k); return h('span', { class: 'rsv-fv' }, h('span', { class: 'rsv-fk', text: METRICS[k].label }), h('b', { class: 'rsx-mono' + (isNum(c.v) && k !== 'R' ? ' rsx-' + signClass(c.v) : '') + (isNum(c.v) ? '' : ' rsv-na-v'), text: fmtOf(k)(c.v), title: c.why || null })); };
    const why = r.why || (isNum(r.x[V.horizon]) ? null : 'no_x');
    const acts = [h('button', { type: 'button', class: 'rsx-btn', 'aria-pressed': String(on), disabled: full || null, onclick: () => V.togglePin(r.id) }, on ? 'Unpin' : full ? `${MAX_PINS} pinned` : 'Pin')];
    if (r.kind === 'stock') {
      acts.push(h('button', { type: 'button', class: 'rsx-btn rsx-btn-primary', onclick: () => openStock(r.id, V) }, 'Open stock card'));
      if (r.sector) acts.push(h('button', { type: 'button', class: 'rsx-btn', onclick: () => V.showGroup(r.sector) }, `All of ${shortName(r.sectorName || 'its sector')}`));
    } else acts.push(h('button', { type: 'button', class: 'rsx-btn rsx-btn-primary', onclick: () => V.showGroup(r.id) }, 'Show constituents'));
    acts.push(h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet', onclick: V.clear, 'aria-label': 'Clear the selection' }, 'Clear'));
    put(focusBar,
      h('div', { class: 'rsv-focus-id' }, h('strong', { class: 'rsx-a-insp-name', text: label(r) }), h('span', { class: 'rsx-a-insp-sub', text: r.kind === 'stock' ? [r.sectorName, r.industryName].filter(Boolean).join(' › ') : 'Sector' })),
      h('div', { class: 'rsv-focus-vals' }, ...SORTABLE.map(val)),
      why ? h('p', { class: 'rsv-focus-why', text: `Not on this chart: ${whyText(why, V.horizon)}.` }) : null,
      h('div', { class: 'rsx-a-actions' }, ...acts));
  }

  // ---------------------------------------------------------------- the pinned comparison
  function comparison() {
    const s = cleanSort(V.sort), C = compare(V.model, V.scope, V.pins, V.refId), noun = V.scope === 'stocks' ? 'stocks' : 'sectors';
    const otherScope = V.scope === 'stocks' ? 'sectors' : 'stocks', aside = (V.allPins?.[otherScope] || []).length;
    const headKids = [h('h3', { id: 'rsv-cmp-title', text: `Pinned ${noun}` }), h('span', { class: 'rsv-sec-note', text: `${V.pins.length} of ${MAX_PINS}` })];
    if (V.pins.length) headKids.push(h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet rsv-clear-pins', onclick: V.clearPins }, 'Clear pins'));
    const note = aside ? h('p', { class: 'rsv-cmp-aside', text: `${aside} pinned ${otherScope} kept aside while ${noun} are shown; they come back when you switch.` }) : null;
    if (!C.rows.length) {
      put(cmp, h('div', { class: 'rsv-sec-head' }, ...headKids), note,
        h('p', { class: 'rsv-empty', text: `Pin two to four ${noun} with + in the table, the chips above or the Pin button on a selected point, to compare them side by side.` }));
      return;
    }
    const rows = sorted(C.rows, s, (x) => x.rec || { id: x.id });
    const ref = C.rows.find((x) => x.isRef);
    const cellOf = (row, k) => {
      const v = row.vals[k], d = row.diffs[k];
      return h('td', { class: `rsv-num rsv-c-${k}` + (isNum(v.v) ? '' : ' rsv-na') },
        isNum(v.v) ? h('span', { class: 'rsx-mono rsv-cv' + (k === 'R' ? '' : ' rsx-' + signClass(v.v)), text: fmtOf(k)(v.v) }) : h('span', { class: 'rsv-na-v', text: NA }),
        row.isRef ? h('span', { class: 'rsv-diff rsv-diff-ref', text: 'reference' })
          : isNum(d.v) ? h('span', { class: 'rsv-diff rsx-mono', title: k === 'R' ? 'Difference in Atlas R from the reference' : 'Difference in relative log return from the reference, in log percentage points (not a % return)' }, h('span', { class: 'rsx-sr', text: 'Difference from the reference: ' }), `Δ ${diffText(k, d.v)}`)
            : h('span', { class: 'rsv-diff rsv-na-why', text: d.why }));
    };
    const tr = (row) => h('tr', { class: 'rsv-row' + (row.isRef ? ' rsv-ref' : '') + (row.missing ? ' rsv-off' : '') + (row.id === V.focus ? ' rsv-on' : ''), 'data-id': row.id },
      h('th', { scope: 'row', class: 'rsv-first' },
        h('span', { class: 'rsv-pinno', 'aria-label': `Pin ${row.n}`, text: String(row.n) }),
        row.rec ? h('button', { type: 'button', class: 'rsv-name', onclick: () => V.pick(row.rec) }, h('strong', { text: row.name }), row.rec.kind === 'stock' && row.rec.sectorName ? h('small', { text: shortName(row.rec.sectorName) }) : null)
          : h('span', { class: 'rsv-name' }, h('strong', { text: row.name }), h('small', { text: 'not in this reading' }))),
      ...SORTABLE.map((k) => cellOf(row, k)),
      h('td', { class: 'rsv-acts' },
        row.isRef ? h('span', { class: 'rsv-refmark', text: 'Reference' }) : h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet rsv-mkref', 'aria-label': `Make ${row.name} the reference`, onclick: () => V.setRef(row.id) }, 'Make reference'),
        h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet rsv-unpin', 'aria-label': `Unpin ${row.name}`, onclick: () => V.togglePin(row.id) }, 'Unpin')));
    put(cmp, h('div', { class: 'rsv-sec-head' }, ...headKids), note,
      h('div', { class: 'rsv-scroll rsv-scroll-cmp', tabindex: '0', role: 'region', 'aria-labelledby': 'rsv-cmp-title' },
        h('table', { class: 'rsv-table rsv-cmp-table', 'data-hz': String(V.horizon) },
          h('caption', { class: 'rsx-sr', text: `Pinned ${noun}, with differences from ${ref ? ref.name : 'the reference'}` }),
          h('thead', {}, h('tr', {}, h('th', { scope: 'col', class: 'rsv-first', text: V.scope === 'stocks' ? 'Stock' : 'Sector' }), ...SORTABLE.map((k) => sortHead(k, s)), h('th', { scope: 'col', class: 'rsv-acts' }, h('span', { class: 'rsx-sr', text: 'Actions' })))),
          h('tbody', {}, ...rows.map(tr)))),
      h('div', { class: 'rsv-cmp-foot' },
        h('p', { class: 'rsv-cmp-note', text: `All values from daily snapshot ${C.snapshot} of ${dayLong(C.session)}, against the equal-weight market.` }),
        pulseInfo('rsv-cmp-info', 'Reading the differences',
          { ul: [[{ b: 'RS' }, ' is a relative log return in %.'],
            [{ b: 'Δ' }, ` is the difference from ${ref ? ref.name : 'the reference'} in log percentage points (log pp), `, { u: 'not a % return' }, '.'],
            [{ b: 'Atlas R' }, ' is a robust score; Δ R is in R units.']] })),
      V.pins.length === 1 ? h('p', { class: 'rsv-empty', text: `Pin one more ${noun === 'stocks' ? 'stock' : 'sector'} to see differences.` }) : null);
  }

  // ---------------------------------------------------------------- the footer
  function footer() {
    const L = D.L, hz = V.horizon;
    put(foot, ...exclusions({ ...L, beyond: 0 }, 'rsx-a'),
      h('span', { class: 'rsv-scale', text: V.full ? `Full range: X ±${D.xh}%, R ±${D.yh}` : `Scale: X ±${D.xh}% (99th percentile of |RS ${hz}D|, padded), R ±${D.yh}` }),
      D.beyond ? h('span', { class: 'rsv-beyond', text: `${D.beyond} beyond the scale, drawn on the edge as hollow markers` }) : null,
      h('span', { class: 'rsx-a-foot-note', text: 'Positions are descriptive, not signals.' }));
  }

  return {
    root,
    update(view) {
      V = view; D = V.gate.state === 'ready' ? deriveDesk(V, cache) : null;
      root.dataset.scope = V.scope;
      root.setAttribute('class', `rsx rsx-a rsv rsv-${V.layout === 'a' ? 'a' : 'b'}`);
      header(); search.update(V, D ? D.search : null); context();
      if (!D) {
        take.textContent = ''; put(gate, refusal(V, 'rsx-a-gate')); stage.hidden = true; put(foot); plot.update(V, null); hoverRow(null);
        tbody.replaceChildren(); cur = null; trs = new Map();   // no rows of an earlier reading stay in the page, even hidden
        return;
      }
      put(gate); stage.hidden = false;
      take.textContent = takeaway(V, D);
      glanceStrip(); ledgerView(); chartChrome(); comparison(); footer();
      plot.update(V, { L: D.L, xh: D.xh, yh: D.yh, out: D.out, pinN: new Map(V.pins.map((id, i) => [id, i + 1])), tall: V.layout === 'a' });
    },
    attached() { plot.attached(); },
  };
}
