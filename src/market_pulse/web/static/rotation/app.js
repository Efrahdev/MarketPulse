// Rotation page: reads the published snapshot (/api/rotation/*) and redraws when the server publishes a new one.
// Every number shown comes from the snapshot; this file only lays it out.

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 1, suffix = '') => (v === null || v === undefined || Number.isNaN(v) ? '–' : `${Number(v).toFixed(d)}${suffix}`);
const signed = (v, d = 2, suffix = '%') => (v === null || v === undefined ? '–' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}${suffix}`);
const cls = (v) => (v === null || v === undefined ? '' : v > 0 ? 'up' : v < 0 ? 'dn' : '');
const STATES = ['emerging', 'accelerating', 'established', 'weakening', 'dormant', 'neutral'];
const stateColour = (s) => `var(--s-${STATES.includes(s) ? s : 'other'})`;
const label = (s) => (s || '–').replace(/_/g, ' ');
// Price-OI states are stored under neutral names (market_pulse/oi_states.py); trader words are display labels only.
// Snapshots saved before 15 Dec 2026 carry the former names, so both map to the same label.
const PRICE_OI_LABEL = { price_up_oi_up: 'Long build-up', price_down_oi_up: 'Short build-up', price_up_oi_down: 'Short covering',
  price_down_oi_down: 'Long unwinding', long_buildup: 'Long build-up', short_buildup: 'Short build-up',
  short_covering: 'Short covering', long_unwinding: 'Long unwinding' };
const priceOiLabel = (s) => PRICE_OI_LABEL[s] || label(s);

const VIEWS = [
  ['regime', 'Market regime'], ['map', 'Rotation map'], ['explorer', 'Sector explorer'],
  ['radar', 'Stock radar'], ['signals', 'Signal centre'], ['research', 'Research lab'], ['health', 'Data health'],
];
const state = { view: (location.hash.slice(1) || 'regime'), clock: localStorage.getItem('rot.clock') || 'auto',
  mapLevel: 'sector', sort: {}, open: new Set(), radar: { setup: '', sector: '', ranked: true, minM: 0 } };
if (!VIEWS.some(([k]) => k === state.view)) state.view = 'regime';

// ---- theme (shares the dashboard's saved choice) -------------------------------------------------
function applyTheme() {
  let t = null;
  try { t = JSON.parse(localStorage.getItem('sp3.theme') || 'null'); } catch (e) { /* ignore */ }
  document.documentElement.classList.toggle('light', t === 'light');
}
$('#theme').addEventListener('click', () => {
  const light = !document.documentElement.classList.contains('light');
  localStorage.setItem('sp3.theme', JSON.stringify(light ? 'light' : 'dark'));
  applyTheme();
});
applyTheme();

// ---- data --------------------------------------------------------------------------------------
const cache = new Map();
async function get(path) {
  const url = `/api/rotation/${path}${path.includes('?') ? '&' : '?'}clock=${state.clock}`;
  if (cache.has(url)) return cache.get(url);
  const res = await fetch(url);
  const body = await res.json();
  if (!res.ok) throw Object.assign(new Error(body.error || res.statusText), { body, status: res.status });
  cache.set(url, body);
  return body;
}

// ---- chrome ------------------------------------------------------------------------------------
function chrome() {
  $('#views').innerHTML = VIEWS.map(([k, n]) => `<button type="button" data-v="${k}" ${k === state.view ? 'aria-current="page"' : ''}>${n}</button>`).join('');
  $('#clock').innerHTML = [['auto', 'Auto'], ['daily', 'Daily'], ['intraday', 'Intraday']]
    .map(([k, n]) => `<button type="button" data-c="${k}" aria-pressed="${k === state.clock}">${n}</button>`).join('');
}
$('#views').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-v]');
  if (!b) return;
  state.view = b.dataset.v; location.hash = state.view; render();
});
$('#clock').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-c]');
  if (!b) return;
  state.clock = b.dataset.c; localStorage.setItem('rot.clock', state.clock); render();
});

function metaLine(meta, extra = '') {
  if (!meta) return;
  const when = (s) => new Date(s).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata' });
  $('#meta').innerHTML = `<span><b>${meta.clock === 'daily' ? 'Daily' : 'Intraday'}</b> · session ${esc(meta.session)}</span>
    <span>Data as of <b>${when(meta.as_of)}</b></span><span>For decisions from <b>${when(meta.decision_time)}</b></span>
    <span>Snapshot <b>#${meta.snapshot_id}</b></span><span>Model <b>${esc(meta.model_version)}</b></span>
    ${meta.provisional ? '<span class="flag">Provisional: today\'s session is not complete</span>' : ''}
    ${meta.replayed ? '<span class="flag">Replayed from stored data</span>' : ''}${extra}`;
}

async function render() {
  chrome();
  const main = $('#main');
  try {
    await ({ regime, map, explorer, radar, signals, research, health })[state.view](main);
  } catch (err) {
    const s = err.body && err.body.status;
    main.innerHTML = `<div class="empty">${esc(err.message)}${s ? `<br><span class="muted">${esc(s.detail || '')}</span>` : ''}</div>`;
  }
}

// ---- small drawing helpers -----------------------------------------------------------------------
function scoreBar(v) {
  if (v === null || v === undefined) return '<span class="muted">–</span>';
  const left = v >= 50 ? 50 : v, width = Math.abs(v - 50);
  const colour = v >= 50 ? 'var(--pos)' : 'var(--neg)';
  return `<span class="num">${fmt(v)}</span><span class="bar" aria-hidden="true"><span style="left:${left}%;width:${width}%;background:${colour}"></span></span>`;
}
function badge(s) { return `<span class="badge"><i style="background:${stateColour(s)}"></i>${esc(label(s))}</span>`; }
function codes(list, warn = []) {
  return (list || []).map((c) => `<span class="code ${warn.includes(c) || /CONTRACT|NEGATIVE|LOW_|THIN|CONCENTRAT|OPPOSING/.test(c) ? 'w' : ''}">${esc(c)}</span>`).join('');
}
function contributions(explain, title) {
  const rows = Object.entries(explain || {});
  if (!rows.length) return '';
  const max = Math.max(10, ...rows.map(([, v]) => Math.abs(v || 0)));
  return `<h3>${esc(title)}</h3>` + rows.map(([k, v]) => {
    const w = (Math.abs(v || 0) / max) * 50;
    const pos = (v || 0) >= 0;
    return `<div class="contrib"><span>${esc(label(k))}</span><span class="track" aria-hidden="true"><span style="${pos ? `left:50%` : `left:${50 - w}%`};width:${w}%;background:${pos ? 'var(--pos)' : 'var(--neg)'}"></span></span><span class="val ${cls(v)}">${signed(v, 1, '')}</span></div>`;
  }).join('') + '<p class="note">Points each component adds to or takes from 50. They add up to the score minus 50.</p>';
}
function sortable(rows, key, cols) {
  const s = state.sort[key];
  if (s) {
    const col = cols.find((c) => c.k === s.k);
    rows.sort((a, b) => {
      const x = col.v(a), y = col.v(b);
      if (x === y) return 0; if (x === null || x === undefined) return 1; if (y === null || y === undefined) return -1;
      return (x > y ? 1 : -1) * s.dir;
    });
  }
  return rows;
}
function table(key, rows, cols, rowAttrs = () => '') {
  const s = state.sort[key] || {};
  const head = cols.map((c) => `<th class="${c.l ? 'l' : ''}" data-sort="${key}:${c.k}" title="${esc(c.t || '')}">${esc(c.n)}${s.k === c.k ? (s.dir > 0 ? ' ▲' : ' ▼') : ''}</th>`).join('');
  const body = sortable([...rows], key, cols).map((r) => `<tr ${rowAttrs(r)}>${cols.map((c) => `<td class="${c.l ? 'l' : ''}">${c.h ? c.h(r) : esc(c.v(r))}</td>`).join('')}</tr>`).join('');
  return `<div class="scroll"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}
document.addEventListener('click', (e) => {
  const th = e.target.closest('th[data-sort]');
  if (th) {
    const [key, k] = th.dataset.sort.split(':');
    const cur = state.sort[key];
    state.sort[key] = { k, dir: cur && cur.k === k ? -cur.dir : -1 };
    render(); return;
  }
  const row = e.target.closest('[data-open]');
  if (row) {
    if (e.target.closest('[data-toggle]')) {
      const id = e.target.closest('[data-toggle]').dataset.toggle;
      state.open.has(id) ? state.open.delete(id) : state.open.add(id); render(); return;
    }
    openDrawer(row.dataset.open);
  }
});

function spark(series, keys, colours, width = 500, height = 120) {
  const pts = series.filter((p) => keys.some((k) => p[k] !== null && p[k] !== undefined));
  if (pts.length < 2) return '<p class="note">Not enough history yet.</p>';
  const x = (i) => 30 + (i / (series.length - 1)) * (width - 40);
  const y = (v) => 10 + (1 - v / 100) * (height - 30);
  let out = `<svg class="spark" viewBox="0 0 ${width} ${height}" width="100%" role="img" aria-label="Score history">`;
  for (const g of [0, 50, 100]) out += `<line class="grid" x1="30" x2="${width - 10}" y1="${y(g)}" y2="${y(g)}"/><text x="4" y="${y(g) + 4}">${g}</text>`;
  keys.forEach((k, n) => {
    let d = '';
    series.forEach((p, i) => { if (p[k] !== null && p[k] !== undefined) d += `${d ? 'L' : 'M'}${x(i).toFixed(1)},${y(p[k]).toFixed(1)}`; });
    out += `<path d="${d}" fill="none" stroke="${colours[n]}" stroke-width="2"/>`;
  });
  out += `<text x="30" y="${height - 4}">${esc(series[0].session)}</text><text x="${width - 10}" y="${height - 4}" text-anchor="end">${esc(series[series.length - 1].session)}</text></svg>`;
  return out + `<div class="legend">${keys.map((k, n) => `<span><i style="background:${colours[n]}"></i>${esc(label(k))}</span>`).join('')}</div>`;
}

// ---- views ---------------------------------------------------------------------------------------
async function regime(main) {
  const o = await get('overview');
  metaLine(o.meta);
  const r = o.regime || {}, ret = r.return_20_pct || {}, fut = r.futures || {};
  const tile = (v, l, s = '') => `<div class="card tile"><div class="v">${v}</div><div class="l">${l}</div>${s ? `<div class="s">${s}</div>` : ''}</div>`;
  main.innerHTML = `
    <div class="grid g4">
      ${tile(esc(r.label || '–'), 'Market regime (provisional rule)', `<span class="muted" title="${esc(r.label_rule)}">How it is decided ⓘ</span>`)}
      ${tile(`<span class="${cls(ret.universe_equal_weight)}">${signed(ret.universe_equal_weight)}</span>`, 'Equal-weight universe, 20 sessions', `Nifty 50 ${signed(ret.nifty_50)} · Nifty 500 ${signed(ret.nifty_500)}`)}
      ${tile(fmt(r.breadth_absolute_20_pct, 1, '%'), 'Stocks up over 20 sessions', `${fmt(r.above_20_session_average_pct, 1, '%')} above their 20-session average`)}
      ${tile(esc(r.sectors_up_20 || '–'), 'Sectors up over 20 sessions', `Leadership spread: ${fmt(r.sector_concentration_n_eff, 1)} effective sectors`)}
      ${tile(fmt(r.india_vix, 2), 'India VIX', `${signed(r.india_vix_change_20_pct, 1)} over 20 sessions`)}
      ${tile(signed(fut.oi_change_5_pct), 'Stock futures OI, 5 sessions', `Today: long build-up ${fmt(fut.price_up_oi_up_share_pct ?? fut.long_buildup_share_pct, 0, '%')} · short build-up ${fmt(fut.price_down_oi_up_share_pct ?? fut.short_buildup_share_pct, 0, '%')}`)}
      ${tile(signed(r.equal_minus_nifty50_20_pp, 2, ' pp'), 'Equal weight minus Nifty 50', 'Positive = broad participation beats the largest stocks')}
      ${tile(`${o.health.eligible_stocks} / ${o.health.tracked}`, 'Eligible stocks', `${o.health.issues} data findings today`)}
    </div>
    <div class="grid g2" style="margin-top:14px">
      <div class="card"><h2>Sectors by momentum</h2>${groupTable('ov-sectors', o.sectors)}</div>
      <div class="card"><h2>Strongest emergence</h2>${groupTable('ov-emerging', o.emerging, true)}
        <h2 style="margin-top:16px">Latest signals</h2>${signalTable(o.signals.slice(0, 8))}</div>
    </div>`;
}

function groupTable(key, rows, withLevel = false) {
  const cols = [
    { k: 'name', n: 'Group', l: true, v: (r) => r.name, h: (r) => `${esc(r.name)}${withLevel ? ` <span class="muted">${esc(r.level)}</span>` : ''}${r.thin ? ' <span class="muted">thin</span>' : ''}` },
    { k: 'state', n: 'State', l: true, v: (r) => r.state, h: (r) => badge(r.state) + (r.candidate && r.candidate !== r.state ? ` <span class="muted">→ ${esc(label(r.candidate))}?</span>` : '') },
    { k: 'm', n: 'Momentum', v: (r) => r.scores?.momentum, h: (r) => scoreBar(r.scores?.momentum), t: 'Current relative leadership (0–100, 50 neutral)' },
    { k: 'e', n: 'Emergence', v: (r) => r.scores?.emergence, h: (r) => scoreBar(r.scores?.emergence), t: 'Development of new leadership' },
    { k: 'p', n: 'Particip.', v: (r) => r.scores?.participation, h: (r) => fmt(r.scores?.participation), t: 'Directional volume, delivery and price–OI' },
    { k: 'b', n: 'Breadth', v: (r) => r.breadth_pct, h: (r) => fmt(r.breadth_pct, 0, '%'), t: 'Share of valid members beating the universe over 20 sessions' },
    { k: 'db', n: 'Δ 5d', v: (r) => r.breadth_change_pp, h: (r) => `<span class="${cls(r.breadth_change_pp)}">${signed(r.breadth_change_pp, 0, '')}</span>`, t: 'Breadth change, points, same members' },
    { k: 'rs', n: 'RS 20d', v: (r) => r.rs_20_pct, h: (r) => `<span class="${cls(r.rs_20_pct)}">${signed(r.rs_20_pct)}</span>` },
  ];
  return table(key, rows, cols, (r) => `data-open="${esc(r.id)}"`);
}

function signalTable(items) {
  if (!items.length) return '<p class="note">No signals yet.</p>';
  return table('sig-mini', items, [
    { k: 'g', n: 'Group', l: true, v: (s) => s.group_id, h: (s) => esc(s.group_id.split(':')[1].replace(/-/g, ' ')) + ` <span class="muted">${esc(s.level)}</span>` },
    { k: 's', n: 'Status', l: true, v: (s) => s.status, h: (s) => `<span class="code ${s.status === 'invalidated' ? 'w' : ''}">${esc(s.status)}</span>` },
    { k: 'o', n: 'Opened', v: (s) => s.opened },
  ], (s) => `data-open="${esc(s.group_id)}"`);
}

async function map(main) {
  const m = await get('map');
  metaLine(m.meta);
  const items = m[state.mapLevel] || [];
  const W = 1100, H = 600, pad = 56;
  const shown = items.filter((i) => !i.thin && i.x_rs_20_pct !== null && i.y_acceleration_pct !== null);
  const hidden = items.length - shown.length;
  const xr = Math.max(1, ...shown.map((i) => Math.abs(i.x_rs_20_pct))) * 1.15;
  const yr = Math.max(0.5, ...shown.map((i) => Math.abs(i.y_acceleration_pct))) * 1.15;
  const X = (v) => pad + ((v + xr) / (2 * xr)) * (W - 2 * pad), Y = (v) => H - pad - ((v + yr) / (2 * yr)) * (H - 2 * pad);
  let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Rotation map"><defs><clipPath id="plot"><rect x="${pad}" y="${pad / 2}" width="${W - 1.5 * pad}" height="${H - 1.5 * pad}"/></clipPath></defs>`;
  svg += `<line class="axis" x1="${X(0)}" x2="${X(0)}" y1="${pad / 2}" y2="${H - pad}"/><line class="axis" x1="${pad}" x2="${W - pad / 2}" y1="${Y(0)}" y2="${Y(0)}"/>`;
  svg += `<text x="${W - pad}" y="${Y(0) - 6}" text-anchor="end">Outperforming →</text><text x="${pad}" y="${Y(0) - 6}">← Underperforming</text>`;
  svg += `<text x="${X(0) + 6}" y="${pad / 2 + 10}">Accelerating ↑</text><text x="${X(0) + 6}" y="${H - pad - 6}">Decelerating ↓</text>`;
  // trails only for groups in an active state (emerging, accelerating, established, weakening): the story of the map
  svg += '<g clip-path="url(#plot)">';
  for (const i of shown) {
    if (i.trail.length > 1 && ['emerging', 'accelerating', 'established', 'weakening'].includes(i.state)) {
      svg += `<polyline points="${i.trail.map((t) => `${X(t[1]).toFixed(1)},${Y(t[2]).toFixed(1)}`).join(' ')}" fill="none" stroke="${stateColour(i.state)}" stroke-opacity=".5" stroke-width="2" stroke-linejoin="round"/>`;
    }
  }
  svg += '</g>';
  // bubbles, biggest first so small ones stay on top; labels placed greedily without overlap (hover and the table cover the rest)
  const placed = [];
  const overlaps = (b) => placed.some((p) => b.x < p.x + p.w && b.x + b.w > p.x && b.y < p.y + p.h && b.y + b.h > p.y);
  const bubbles = shown.map((i) => ({ i, r: 5 + Math.sqrt(Math.max(0, i.n_eff || 0)) * 3, cx: X(i.x_rs_20_pct), cy: Y(i.y_acceleration_pct) }))
    .sort((a, b) => b.r - a.r);
  for (const b of bubbles) placed.push({ x: b.cx - b.r, y: b.cy - b.r, w: 2 * b.r, h: 2 * b.r });
  let marks = '', labels = '';
  const priority = [...bubbles].sort((a, b) => (b.i.emergence ?? 0) + (b.i.momentum ?? 0) - (a.i.emergence ?? 0) - (a.i.momentum ?? 0));
  for (const b of bubbles) {
    marks += `<g data-open="${esc(b.i.id)}" data-tip="${esc(JSON.stringify(b.i))}" style="cursor:pointer"><circle cx="${b.cx.toFixed(1)}" cy="${b.cy.toFixed(1)}" r="${b.r.toFixed(1)}" fill="${stateColour(b.i.state)}" fill-opacity=".85" stroke="var(--surface)" stroke-width="2"/></g>`;
  }
  for (const b of priority) {
    const name = b.i.name.length > 24 ? b.i.name.slice(0, 23) + '…' : b.i.name;
    const w = name.length * 6.4 + 4, h = 14;
    const spots = [[b.cx + b.r + 4, b.cy - h / 2, 'start'], [b.cx - b.r - 4 - w, b.cy - h / 2, 'start'], [b.cx - w / 2, b.cy - b.r - h - 2, 'start'], [b.cx - w / 2, b.cy + b.r + 2, 'start']];
    for (const [x, y] of spots) {
      const box = { x, y, w, h };
      if (x < pad || x + w > W - 4 || y < 4 || y + h > H - pad || overlaps(box)) continue;
      placed.push(box);
      labels += `<text class="lbl" x="${x.toFixed(1)}" y="${(y + 11).toFixed(1)}" pointer-events="none">${esc(name)}</text>`;
      break;
    }
  }
  svg += marks + labels;
  svg += `<text x="${W / 2}" y="${H - 12}" text-anchor="middle">${esc(m.axes.x)}</text></svg>`;
  main.innerHTML = `<div class="card"><div class="filters"><div class="seg" id="lvl">${['sector', 'industry'].map((l) => `<button type="button" data-l="${l}" aria-pressed="${l === state.mapLevel}">${l === 'sector' ? 'Sectors' : 'Industries'}</button>`).join('')}</div>
    <span class="note">Bubble size: effective number of positive contributors. Lines: the last 8 sessions of groups in an active state. Y: ${esc(m.axes.y)}.${hidden ? ` ${hidden} thin or unscored groups are only in the table.` : ''}</span></div>
    ${svg}<div class="legend">${STATES.map((s) => `<span><i style="background:${stateColour(s)}"></i>${label(s)}</span>`).join('')}</div></div>
    <div class="card" style="margin-top:14px"><h2>Table view</h2>${table('map-t', items, [
      { k: 'n', n: 'Group', l: true, v: (i) => i.name }, { k: 's', n: 'State', l: true, v: (i) => i.state, h: (i) => badge(i.state) },
      { k: 'x', n: 'RS 20d %', v: (i) => i.x_rs_20_pct, h: (i) => `<span class="${cls(i.x_rs_20_pct)}">${signed(i.x_rs_20_pct)}</span>` },
      { k: 'y', n: 'Acceleration %', v: (i) => i.y_acceleration_pct, h: (i) => `<span class="${cls(i.y_acceleration_pct)}">${signed(i.y_acceleration_pct)}</span>` },
      { k: 'b', n: 'Breadth', v: (i) => i.breadth_pct, h: (i) => fmt(i.breadth_pct, 0, '%') },
      { k: 'ne', n: 'N eff', v: (i) => i.n_eff, h: (i) => fmt(i.n_eff, 1) }, { k: 'm', n: 'Members', v: (i) => i.members },
    ], (i) => `data-open="${esc(i.id)}"`)}</div>`;
  $('#lvl').addEventListener('click', (e) => { const b = e.target.closest('[data-l]'); if (b) { state.mapLevel = b.dataset.l; render(); } });
}

async function explorer(main) {
  const s = await get('sectors');
  metaLine(s.meta);
  const byParent = {};
  for (const i of s.industries) (byParent[i.parent_id] ||= []).push(i);
  const rows = [];
  const sectors = sortable([...s.sectors], 'exp', [{ k: 'm', v: (r) => r.scores?.momentum }]);
  if (!state.sort.exp) sectors.sort((a, b) => (b.scores?.momentum ?? -1) - (a.scores?.momentum ?? -1));
  for (const sec of sectors) {
    rows.push({ ...sec, _child: false });
    if (state.open.has(sec.id)) for (const ind of (byParent[sec.id] || []).sort((a, b) => (b.scores?.momentum ?? -1) - (a.scores?.momentum ?? -1))) rows.push({ ...ind, _child: true });
  }
  const head = ['Group', 'State', 'Momentum', 'Emergence', 'Particip.', 'Coverage', 'Breadth', 'Δ 5d', 'RS 5d', 'RS 20d', 'RS 60d', 'N eff', 'Evidence'];
  main.innerHTML = `<div class="card"><h2>Sector → industry → stock</h2><div class="scroll"><table><thead><tr>${head.map((h, i) => `<th class="${i < 2 || i === 12 ? 'l' : ''}">${h}</th>`).join('')}</tr></thead><tbody>
    ${rows.map((r) => `<tr class="${r._child ? 'child' : ''} ${r.thin ? 'thin' : ''}" data-open="${esc(r.id)}">
      <td class="l">${r._child ? '' : `<button type="button" class="ghost" data-toggle="${esc(r.id)}" aria-label="Show industries" style="padding:0 6px;margin-right:6px">${state.open.has(r.id) ? '−' : '+'}</button>`}${esc(r.name)} <span class="muted">${r.members ?? ''}</span>${r.thin ? ' <span class="muted">thin</span>' : ''}</td>
      <td class="l">${badge(r.state)}</td><td>${scoreBar(r.scores?.momentum)}</td><td>${scoreBar(r.scores?.emergence)}</td>
      <td>${fmt(r.scores?.participation)}</td><td>${fmt(r.scores?.data_coverage, 0)}</td><td>${fmt(r.breadth_pct, 0, '%')}</td>
      <td class="${cls(r.breadth_change_pp)}">${signed(r.breadth_change_pp, 0, '')}</td><td class="${cls(r.rs_5_pct)}">${signed(r.rs_5_pct)}</td>
      <td class="${cls(r.rs_20_pct)}">${signed(r.rs_20_pct)}</td><td class="${cls(r.rs_60_pct)}">${signed(r.rs_60_pct)}</td><td>${fmt(r.n_eff, 1)}</td>
      <td class="l" style="white-space:normal;min-width:260px">${codes(r.reason_codes.filter((c) => c !== 'RELATIVE_STRENGTH_POSITIVE' && c !== 'RELATIVE_STRENGTH_NEGATIVE'))}${codes(r.divergence)}</td></tr>`).join('')}
    </tbody></table></div><p class="note">Click + to open a sector's industries; click any row for its explanation, history and constituents. Thin groups have too few valid members to score.</p></div>`;
}

async function radar(main) {
  const o = await get('opportunities');
  metaLine(o.meta);
  const f = state.radar;
  const sectors = [...new Set(o.stocks.map((s) => s.sector))].sort();
  let rows = o.stocks.filter((s) => (!f.ranked || s.scores.opportunity !== null) && (!f.setup || s.setups.includes(f.setup)) && (!f.sector || s.sector === f.sector) && ((s.scores.momentum ?? 0) >= f.minM));
  if (!state.sort.radar) rows.sort((a, b) => (b.scores.opportunity ?? b.scores.momentum ?? -1) - (a.scores.opportunity ?? a.scores.momentum ?? -1));
  main.innerHTML = `<div class="card"><div class="filters">
      <label><input type="checkbox" id="fRanked" ${f.ranked ? 'checked' : ''}> Passed every gate</label>
      <label>Setup <select id="fSetup"><option value="">Any</option>${['breakout', 'pullback', 'emerging', 'resilience'].map((s) => `<option ${s === f.setup ? 'selected' : ''}>${s}</option>`).join('')}</select></label>
      <label>Sector <select id="fSector"><option value="">All</option>${sectors.map((s) => `<option ${s === f.sector ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select></label>
      <label>Momentum at least <input type="number" id="fM" min="0" max="100" step="5" value="${f.minM}"></label>
      <span class="note">${rows.length} stocks · ${esc(o.gates)}</span></div>
    ${table('radar', rows, [
      { k: 'id', n: 'Stock', l: true, v: (s) => s.id, h: (s) => `<b>${esc(s.id)}</b> <span class="muted">${esc(s.industry)}</span>` },
      { k: 'o', n: 'Opportunity', v: (s) => s.scores.opportunity, h: (s) => s.scores.opportunity === null ? `<span class="muted" title="${esc(s.gate)}">${esc(s.gate || '–')}</span>` : `<b>${fmt(s.scores.opportunity)}</b>` },
      { k: 'su', n: 'Setups', l: true, v: (s) => s.setups.join(','), h: (s) => s.setups.map((x) => `<span class="code">${esc(x)}</span>`).join('') },
      { k: 'm', n: 'Momentum', v: (s) => s.scores.momentum, h: (s) => scoreBar(s.scores.momentum) },
      { k: 'p', n: 'Particip.', v: (s) => s.scores.participation, h: (s) => fmt(s.scores.participation) },
      { k: 'q', n: 'Entry', v: (s) => s.scores.entry_quality, h: (s) => fmt(s.scores.entry_quality) },
      { k: 'r', n: 'Risk', v: (s) => s.scores.risk, h: (s) => fmt(s.scores.risk) },
      { k: 'c', n: 'Group context', v: (s) => s.context?.emergence, h: (s) => `${fmt(s.context?.momentum, 0)} / ${fmt(s.context?.emergence, 0)} <span class="muted">${esc(s.context?.from || '')}</span>` },
      { k: 'rs5', n: 'RS 5d', v: (s) => s.rs_5_pct, h: (s) => `<span class="${cls(s.rs_5_pct)}">${signed(s.rs_5_pct)}</span>` },
      { k: 'rs20', n: 'RS 20d', v: (s) => s.rs_20_pct, h: (s) => `<span class="${cls(s.rs_20_pct)}">${signed(s.rs_20_pct)}</span>` },
      { k: 'peer', n: 'vs peers 20d', v: (s) => s.rs_peer_20_pct, h: (s) => `<span class="${cls(s.rs_peer_20_pct)}">${signed(s.rs_peer_20_pct)}</span>` },
      { k: 'rv', n: 'RVOL', v: (s) => s.rvol, h: (s) => fmt(s.rvol, 2) },
      { k: 'oi', n: 'Price–OI', l: true, v: (s) => s.price_oi_today, h: (s) => esc(priceOiLabel(s.price_oi_today)) },
    ], (s) => `data-open="${esc(s.id)}"`)}
    <p class="note">Research watchlist, not advice or orders. Group context = industry (or sector when the industry is thin) momentum / emergence; it enters the ranking once.</p></div>`;
  const on = (id, fn) => $(id).addEventListener('change', (e) => { fn(e.target); render(); });
  on('#fRanked', (t) => { f.ranked = t.checked; }); on('#fSetup', (t) => { f.setup = t.value; });
  on('#fSector', (t) => { f.sector = t.value; }); on('#fM', (t) => { f.minM = Number(t.value) || 0; });
}

async function signals(main) {
  const s = await get('signals');
  metaLine(s.meta);
  main.innerHTML = `<div class="card"><h2>Signal journal</h2>
    ${s.preliminary.length ? `<p class="note">Preliminary (intraday, not journalled until a session completes): ${s.preliminary.map((p) => `<span class="code">${esc(p.group_id)} E ${fmt(p.emergence)}</span>`).join('')}</p>` : ''}
    ${table('signals', s.signals, [
      { k: 'g', n: 'Group', l: true, v: (x) => x.group_id, h: (x) => `${esc(x.group_id.split(':')[1].replace(/-/g, ' '))} <span class="muted">${esc(x.level)}</span>` },
      { k: 's', n: 'Status', l: true, v: (x) => x.status, h: (x) => `<span class="code ${x.status === 'invalidated' ? 'w' : ''}">${esc(x.status)}</span>` },
      { k: 'o', n: 'Opened', v: (x) => x.opened }, { k: 'c', n: 'Confirmed', v: (x) => x.confirmed || '' },
      { k: 'x', n: 'Closed', v: (x) => x.closed || '' }, { k: 'r', n: 'Reason', l: true, v: (x) => x.reason || '' },
      { k: 'e', n: 'Evidence at opening', l: true, v: (x) => '', h: (x) => x.evidence ? `E ${fmt(x.evidence.emergence)} · M ${fmt(x.evidence.momentum)} · breadth ${fmt(x.evidence.breadth_pct, 0, '%')} · RS 5d ${signed(x.evidence.rs_5_pct)}` : '' },
    ], (x) => `data-open="${esc(x.group_id)}"`)}
    <p class="note">Watch → Confirmed → Active → Invalidated. Every change is kept; a score is not a probability.</p></div>`;
}

async function research(main) {
  const { research: r, meta } = await get('research');
  metaLine(meta);
  if (!r || r.status) { main.innerHTML = `<div class="empty">${esc(r?.detail || 'Research is not ready yet.')}</div>`; return; }
  const levels = Object.entries(r.levels).map(([lvl, d]) => {
    const models = Object.entries(d.models).filter(([, v]) => !v.status);
    const hs = Object.keys(models[0]?.[1] || {});
    const rowsHtml = models.map(([name, v]) => `<tr><td class="l"><b>${esc(name)}</b></td>${hs.map((h) => `<td class="${cls(v[h].mean_ic_independent)}">${fmt(v[h].mean_ic_independent, 3)}</td><td>${v[h].t_stat_independent ?? '–'}</td><td class="${cls(v[h].top_minus_bottom_tercile_pct)}">${signed(v[h].top_minus_bottom_tercile_pct)}</td><td class="muted">${v[h].independent_dates}</td>`).join('')}</tr>`).join('');
    const gated = Object.entries(d.models).filter(([, v]) => v.status).map(([n, v]) => `<span class="code">${esc(n)}: ${esc(v.status)} – ${esc(v.reason)}</span>`).join('');
    const sg = d.signals;
    return `<div class="card"><h2>${esc(lvl)} models</h2><div class="scroll"><table><thead><tr><th class="l">Model</th>${hs.map((h) => `<th colspan="4">${esc(h.slice(1))} sessions ahead</th>`).join('')}</tr>
      <tr><th></th>${hs.map(() => '<th>IC</th><th>t</th><th>Top−bottom</th><th>Indep.</th>').join('')}</tr></thead><tbody>${rowsHtml}</tbody></table></div>
      <p class="note">${gated}</p><h3>Signals</h3><p class="note">${sg.signals.length} episodes · precision ${sg.precision ?? '–'} (${sg.judged} judged) · recall ${sg.recall ?? '–'} of ${sg.events} leadership events.</p></div>`;
  }).join('');
  main.innerHTML = `<div class="card" style="margin-bottom:14px"><h2>Read this first</h2><p>${esc(r.caution)}</p>
    <p class="note">${r.sessions} sessions (${esc(r.first)} to ${esc(r.last)}). IC = Spearman rank correlation of score with the next h sessions' relative return, averaged over independent (non-overlapping) dates. Net = top third minus bottom third after a round-trip cost. Event: ${esc(r.event_definition)}. Walk-forward: ${esc(r.walk_forward.reason)}.</p></div>
    <div class="grid g2">${levels}</div>`;
}

async function health(main) {
  const h = await get('data-health');
  metaLine(h.meta);
  const d = h.data;
  main.innerHTML = `<div class="grid g2">
    <div class="card"><h2>Coverage this session</h2>${Object.entries(d.coverage).map(([k, v]) => `<div class="contrib"><span>${esc(label(k))}</span><span></span><span class="val">${typeof v === 'number' ? fmt(v * 100, 1, '%') : v === null ? 'not loaded' : esc(String(v))}</span></div>`).join('')}
      <p class="note">${d.eligible_stocks} of ${d.tracked_stocks} stocks eligible. ${(d.notes || []).map(esc).join(' ')}</p>
      ${d.intraday ? `<h3>Intraday reading</h3><p class="note">${esc(JSON.stringify(d.intraday))}</p>` : ''}</div>
    <div class="card"><h2>Calibration</h2><p>${Object.entries(h.calibration).map(([m, n]) => `<span class="code">${esc(m)}: ${n}</span>`).join('')}</p>
      ${Object.entries(h.calibration_features || {}).map(([m, f]) => `<p class="note">${esc(m)}: ${f.map(esc).join(', ')}</p>`).join('')}
      <h3>Unavailable by design</h3>${Object.entries(h.unavailable).filter(([, v]) => v).map(([k, v]) => `<p class="note"><b>${esc(label(k))}</b>: ${esc(v)}</p>`).join('')}
      <h3>Institutional (FPI)</h3><p class="note">${esc(h.institutional.status)}${h.institutional.reason ? ': ' + esc(h.institutional.reason) : ''}</p></div>
    <div class="card"><h2>When data may be used</h2>${Object.values(h.availability_rules).map((r) => `<p class="note">${esc(r)}</p>`).join('')}
      <h3>Calculation time (ms)</h3><p class="note">${Object.entries(h.timings_ms || {}).map(([k, v]) => `${esc(label(k))} ${esc(v)}`).join(' · ')}</p></div>
    <div class="card"><h2>Findings this session (${h.issues.length})</h2>${h.issues.length ? table('issues', h.issues, [
      { k: 'sy', n: 'Symbol', l: true, v: (i) => i.symbol }, { k: 'c', n: 'Check', l: true, v: (i) => i.check },
      { k: 's', n: 'Severity', l: true, v: (i) => i.severity }, { k: 'd', n: 'Detail', l: true, v: (i) => i.detail }]) : '<p class="note">None.</p>'}</div>
    </div>`;
}

// ---- explanation drawer --------------------------------------------------------------------------
async function openDrawer(id) {
  const drawer = $('#drawer'), body = $('#drawerBody');
  drawer.hidden = false;
  body.innerHTML = '<p class="note">Loading…</p>';
  try {
    const isStock = !id.includes(':');
    const [ex, hist, detail] = await Promise.all([get(`explain/${encodeURIComponent(id)}`), get(`history/${encodeURIComponent(id)}`),
      isStock ? get(`stocks/${encodeURIComponent(id)}`) : get(`constituents/${encodeURIComponent(id)}`)]);
    const sc = ex.scores || {};
    let html = `<h2>${esc(ex.name || id)}</h2><p class="note">${esc(ex.type)}${ex.state ? ' · ' + badge(ex.state.confirmed) + (ex.state.since ? ` since ${esc(ex.state.since)}` : '') + (ex.state.candidate !== ex.state.confirmed ? ` · candidate ${esc(label(ex.state.candidate))}` : '') : ''}</p>
      <div class="grid g4" style="margin:12px 0">${Object.entries(sc).map(([k, v]) => `<div class="tile"><div class="v">${fmt(v)}</div><div class="l">${esc(label(k))}</div></div>`).join('')}</div>
      ${codes(ex.reason_codes)}<ul>${ex.evidence.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>`;
    for (const [k, v] of Object.entries(ex.explain || {})) html += contributions(v, `${label(k)} score`);
    html += `<h3>History</h3>${spark(hist.series, isStock ? ['momentum', 'participation'] : ['momentum', 'emergence'], ['var(--s-emerging)', 'var(--s-weakening)'])}<p class="note">${esc(hist.note)}</p>`;
    if (isStock) {
      const e = detail.entity;
      html += `<h3>Setup</h3><p>${e.setups.length ? e.setups.map((s) => `<span class="code">${esc(s)}</span>`).join('') : '<span class="muted">none</span>'} ${e.gate ? `<span class="muted">· ${esc(e.gate)}</span>` : ''}</p>
        <p class="note">Breakout level ${fmt(e.levels.breakout_level_adj, 2)} · invalidation ${fmt(e.levels.invalidation_adj, 2)} · 20-session average ${fmt(e.levels.average_20_adj, 2)} (adjusted prices)</p>
        <h3>Features</h3>${table('feat', Object.entries(e.features).map(([k, v]) => ({ k, ...v })), [
          { k: 'k', n: 'Feature', l: true, v: (f) => f.k }, { k: 'raw', n: 'Raw', v: (f) => f.raw, h: (f) => fmt(f.raw, 4) },
          { k: 'score', n: 'Score', v: (f) => f.score, h: (f) => fmt(f.score) }, { k: 'pct', n: 'Percentile', v: (f) => f.pct, h: (f) => fmt(f.pct, 0) }])}`;
    } else {
      html += `<h3>Constituents</h3>${table('cons', detail.constituents, [
        { k: 'id', n: 'Stock', l: true, v: (s) => s.id, h: (s) => `${esc(s.id)}${s.valid ? '' : ' <span class="muted">not valid</span>'}` },
        { k: 'c', n: 'Contribution', v: (s) => s.contribution_pct, h: (s) => `<span class="${cls(s.contribution_pct)}">${signed(s.contribution_pct, 3, ' pp')}</span>` },
        { k: 'rs', n: 'RS 20d', v: (s) => s.rs_20_pct, h: (s) => `<span class="${cls(s.rs_20_pct)}">${signed(s.rs_20_pct)}</span>` },
        { k: 'm', n: 'Momentum', v: (s) => s.scores?.momentum, h: (s) => fmt(s.scores?.momentum) }], (s) => `data-open="${esc(s.id)}"`)}
        <p class="note">Contribution = the stock's 20-session relative return / valid members: they add up to the group's mean.</p>`;
    }
    body.innerHTML = html + `<p class="note">${esc(ex.note)}</p>`;
  } catch (err) {
    body.innerHTML = `<p class="note">${esc(err.message)}</p>`;
  }
}
$('#drawerClose').addEventListener('click', () => { $('#drawer').hidden = true; });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') $('#drawer').hidden = true; });

// ---- tooltip on the map ----------------------------------------------------------------------------
document.addEventListener('mousemove', (e) => {
  const g = e.target.closest && e.target.closest('[data-tip]');
  const tip = $('#tip');
  if (!g) { tip.hidden = true; return; }
  const i = JSON.parse(g.dataset.tip);
  tip.innerHTML = `<b>${esc(i.name)}</b>${badge(i.state)}<br>RS 20d ${signed(i.x_rs_20_pct)} · acceleration ${signed(i.y_acceleration_pct)}<br>Momentum ${fmt(i.momentum)} · emergence ${fmt(i.emergence)}<br>Breadth ${fmt(i.breadth_pct, 0, '%')} · N eff ${fmt(i.n_eff, 1)} · ${i.members} members`;
  tip.hidden = false;
  tip.style.left = `${Math.min(e.clientX + 14, innerWidth - 320)}px`;
  tip.style.top = `${e.clientY + 14}px`;
});

// ---- live updates: the server pushes when it publishes a snapshot ---------------------------------------
function listen() {
  let generation = null;
  const source = new EventSource('/api/rotation/stream');
  source.addEventListener('snapshot', (e) => {
    const data = JSON.parse(e.data);
    if (generation !== null && data.generation !== generation) { cache.clear(); render(); }
    generation = data.generation;
  });
  source.onerror = () => { source.close(); setTimeout(listen, 15000); };
}
window.addEventListener('hashchange', () => { const v = location.hash.slice(1); if (v && v !== state.view) { state.view = v; render(); } });
render();
listen();
