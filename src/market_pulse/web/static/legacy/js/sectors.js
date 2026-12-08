// Sectors: the scorecard (every sector side by side, full width; a click unfolds its industries),
// then one card per sector (price and OI events through the day), then rotation through the day.
import {
  state, D, A, realOf, isMulti, gNow, cfg, st, val, mkt, idxs, series, present, sectorRows, industryRows, pill, scoreMeta, whyText, hasOV, hasOIK, evThr, thinN,
  section, seg, codeChip, udPair, go, goSector, openStock, hooks, store,
  h, v, mixc, ocPct, isNum, fmtSigned, rawSigned, fmtAdapt, fmtPx, fmt, pcs, hhmm, hover, icon, ICON, clamp,
} from './core.js';
import { downloadCSV, MINUS } from './util.js';
import { sectorGrid } from './pulse.js';
import { spark } from './charts.js';
import { sectorRotationContext, GROUP_STATE, nf, sg } from './rotation.js';

/** Sectors in the order the rotation grid uses: net breadth share, then median Price %;
 * thin sectors after the main ones, Unmapped last. `get` swaps in another measure. */
export function rankRows(rows, get = (x) => (x.n ? (x.up - x.down) / x.n : null)) {
  const k = (r) => (r.unmapped ? 2 : r.thin ? 1 : 0);
  return [...rows].sort((p, q) => k(p) - k(q) || (get(q.x) ?? -1e9) - (get(p.x) ?? -1e9) || (q.x.med ?? -1e9) - (p.x.med ?? -1e9));
}
/** Explicit minimum: sector size is the mapped universe, not today's winners.
 * Also require six assessed names and the existing thin-group guard. No relative cut-off. */
export const MAJOR_MIN = 6;
export const majorEnabled = () => state.sc.major !== false;
export function majorKeys(rows) {
  return new Set(rows.filter((r) => !r.unmapped && !r.thin &&
    Number.isInteger(r.map_n) && r.map_n >= MAJOR_MIN && r.x.n >= MAJOR_MIN).map((r) => r.key));
}
function toggleMajor() {
  sc().major = !majorEnabled();
  save(); hooks.render();
}
export function majorSwitch(shown, total) {
  const mj = majorEnabled();
  return h('button', { type: 'button', class: 'btn sx-major' + (mj ? ' on' : ''), role: 'switch', 'aria-checked': String(mj), onclick: toggleMajor,
    title: 'Major sectors: at least ' + MAJOR_MIN + ' mapped and assessed stocks, excluding thin and unmapped groups. Does not change the ranking.' },
    h('i', { class: 'sw', 'aria-hidden': 'true' }), h('span', { class: 't', text: 'Major sectors' }), mj ? h('em', { text: `${shown} of ${total}` }) : null);
}
export function renderSectors(el, later) {
  if (!SORTS[sc().sort]) { sc().sort = 'breadth'; sc().dir = -1; }
  sc().hide = sc().hide.filter((k) => COLS.some((c) => c.k === k));
  const rt = sectorRotationContext();
  const all = sectorRows(), mapped = all.filter((r) => !r.unmapped);
  const major = majorEnabled() ? majorKeys(mapped) : null; // null: every sector shows
  const rows = (major ? mapped.filter((r) => major.has(r.key)) : mapped)
    .map((r) => ({ ...r, rt: rt.sector(r.key) }));
  const box = h('section', { class: 'card sx v2', id: 'scorecard', 'aria-label': 'Sector scorecard' });
  const sortM = sortMenu(() => paint());
  const paint = () => { paintScorecard(box, rows, paint, rt); sortM.refresh(); };
  el.replaceChildren(scoreHead(rows, mapped.length, sortM, paint, rt), h('p', { class: 'muted small', role: 'status', text: rt.label }), box, sectorGrid(A(), later, major), rotationCard(rankRows(major ? all.filter((r) => major.has(r.key)) : all)));
  paint();
}

// ---------------------------------------------------------------- scorecard
const SORTS = {
  breadth: { t: 'Breadth', get: (x) => (x.n ? x.up / x.n : null) },
  px: { t: 'Price %', get: (x) => x.med },
  oc: { t: 'Open → close', get: (x) => x.oc_med },
  score: { t: 'Score', get: (x) => x.score },
  emergence: { t: 'Rotation emergence', get: (x, r) => r.rt?.E },
  momentum: { t: 'Rotation momentum', get: (x, r) => r.rt?.M },
  n: { t: 'Stocks', get: (x) => x.n },
  vwap: { t: 'Above PDV', get: (x) => (x.vwap_n ? x.vwap_k / x.vwap_n : null) },
  oi: { t: 'Net OI', get: (x) => x.oi_med },
  name: { t: 'Sector name', get: null },
};
// The score, breadth, where the names closed against yesterday's VWAP, net OI and the day's path.
// w is each column's minimum width; spare width is shared out so the row always fills the card.
const COLS = [
  { k: 'score', t: 'Score', w: 104, fr: 0.6 },
  { k: 'rotation_state', t: 'Rotation state', w: 120, fr: 0.8, nosort: true },
  { k: 'emergence', t: 'Emergence', s: '0–100 · Δ pre-market', w: 104, fr: 0.7 },
  { k: 'momentum', t: 'Momentum', s: '0–100 · Δ pre-market', w: 104, fr: 0.7 },
  { k: 'breadth', t: 'Breadth', s: '% up · up / down', w: 112, fr: 1 },
  { k: 'px', t: 'Price', s: 'median · O→C', w: 112, fr: 0.9 },
  { k: 'vwap', t: 'Above PDV', s: '% of names', w: 100, fr: 1 },
  { k: 'oi', t: 'Net OI', s: 'median vs prev. session', w: 122, fr: 1 },
  { k: 'day', t: 'Through the day', s: 'median price %', w: 112, fr: 1, nosort: true },
];
const SEC_MIN = 200, SEC_FR = 2.4, GAP = 16;
const tone = (q) => (!isNum(q) || q === 0 ? '' : q > 0 ? 'up' : 'down');
const sc = () => state.sc;
const save = () => store.set('sc', { sort: sc().sort, dir: sc().dir, hide: sc().hide, major: majorEnabled() });
const sign = (q, pos, neg) => (isNum(q) && q > 0 ? pos : isNum(q) && q < 0 ? neg : '');

function sortList(list) {
  const { sort, dir } = sc();
  return sortSectors(list, sort, dir);
}
/** The scorecard's ranking, shared with Pulse's Top 5 sectors so the two always agree.
 * key: one of SORTS (breadth = share of names up); dir: -1 high first, 1 low first. */
export function sortSectors(list, key = 'breadth', dir = -1) {
  const get = (SORTS[key] || SORTS.breadth).get;
  return [...list].sort((p, q) => {
    if (!get) return p.label.localeCompare(q.label) * dir;
    const a = get(p.x, p), b = get(q.x, q);
    if (a == null || b == null) return (a == null) - (b == null) || p.label.localeCompare(q.label);
    return (a - b) * dir || ((p.x.med ?? 0) - (q.x.med ?? 0)) * dir || p.label.localeCompare(q.label);
  });
}
function setSort(k) {
  if (sc().sort === k) sc().dir = -sc().dir;
  else { sc().sort = k; sc().dir = k === 'name' ? 1 : -1; }
  save();
}

/** A small drop-down: a button and a list that closes on Escape or a click outside. */
function menu(label, items, aria) {
  const wrap = h('div', { class: 'mnu' });
  const btn = h('button', { type: 'button', class: 'btn mnu-b', 'aria-haspopup': 'true', 'aria-expanded': 'false', 'aria-label': aria });
  const pop = h('div', { class: 'mnu-p', role: 'menu', hidden: true });
  const refresh = () => btn.replaceChildren(...label(), icon(ICON.chevD, 14));
  const outside = (e) => { if (!wrap.contains(e.target)) close(); };
  const key = (e) => {
    if (e.key === 'Escape') { close(); btn.focus(); return; }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const all = [...pop.querySelectorAll('button')], i = all.indexOf(document.activeElement);
    all[(i + (e.key === 'ArrowDown' ? 1 : -1) + all.length) % all.length]?.focus(); e.preventDefault();
  };
  function close() { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); document.removeEventListener('pointerdown', outside, true); document.removeEventListener('keydown', key, true); }
  const fill = () => pop.replaceChildren(...items({ refresh, close, fill }));
  btn.addEventListener('click', () => {
    if (!pop.hidden) { close(); return; }
    fill(); pop.hidden = false; btn.setAttribute('aria-expanded', 'true');
    document.addEventListener('pointerdown', outside, true); document.addEventListener('keydown', key, true);
    (pop.querySelector('.on') || pop.querySelector('button'))?.focus();
  });
  refresh();
  wrap.append(btn, pop);
  return { el: wrap, refresh };
}
const mItem = (text, on, onclick, box = false) => h('button', { type: 'button', role: box ? 'menuitemcheckbox' : 'menuitemradio', 'aria-checked': String(!!on),
  class: 'mnu-i' + (box ? ' box' : '') + (on ? ' on' : ''), onclick }, h('span', { class: 'ck' }, on ? icon(ICON.check, 12) : null), text);

function sortMenu(paint) {
  return menu(() => ['Sort: ', h('b', { text: (SORTS[sc().sort] || SORTS.breadth).t })], ({ refresh, close }) => {
    const name = sc().sort === 'name';
    return [h('div', { class: 'mnu-h', text: 'Sort sectors by' }),
      ...Object.entries(SORTS).map(([k, o]) => mItem(o.t, sc().sort === k, () => { sc().sort = k; sc().dir = k === 'name' ? 1 : -1; save(); paint(); refresh(); close(); })),
      h('div', { class: 'mnu-sep' }),
      mItem(name ? 'A to Z' : 'Highest first', sc().dir === (name ? 1 : -1), () => { sc().dir = name ? 1 : -1; save(); paint(); close(); }),
      mItem(name ? 'Z to A' : 'Lowest first', sc().dir === (name ? -1 : 1), () => { sc().dir = name ? -1 : 1; save(); paint(); close(); })];
  }, 'Sort sectors');
}
function colsMenu(paint) {
  return menu(() => ['Columns'], ({ fill }) => [h('div', { class: 'mnu-h', text: 'Show columns' }),
    ...COLS.map((c) => {
      const on = !sc().hide.includes(c.k);
      return mItem(c.t, on, () => {
        if (on && COLS.length - sc().hide.length <= 1) return; // keep at least one
        sc().hide = on ? [...sc().hide, c.k] : sc().hide.filter((k) => k !== c.k); save(); paint(); fill();
        document.querySelector('.mnu-p:not([hidden]) [data-k="' + c.k + '"]')?.focus();
      }, true);
    }).map((b, i) => { b.dataset.k = COLS[i].k; return b; }),
    h('div', { class: 'mnu-sep' }),
    h('button', { type: 'button', class: 'mnu-i', role: 'menuitem', disabled: !sc().hide.length, onclick: () => { sc().hide = []; save(); paint(); fill(); } }, h('span', { class: 'ck' }), 'Show all columns')], 'Choose columns');
}

function scoreHead(rows, total, sortM, paint, rt) {
  const x = st(mkt(), A());
  const q = h('input', { type: 'search', placeholder: 'Search sectors', value: sc().q, 'aria-label': 'Search sectors', oninput: (e) => { sc().q = e.target.value; paint(); } });
  const major = majorSwitch(rows.length, total);
  const exp = h('button', { type: 'button', class: 'btn mnu-b sx-exp', title: 'Export CSV', 'aria-label': 'Export CSV', onclick: () => exportCSV(rows, rt) }, icon(ICON.export, 15), h('span', { class: 't', text: 'Export CSV' }));
  const hn = (val0, lab, cls, title) => h('span', { class: 'sx-hn-i', title: title || null }, h('b', { class: cls || '', text: val0 }), h('span', { text: lab }));
  return h('div', { class: 'sx-head v2' },
    h('h1', { text: 'Sector scorecard' }),
    h('div', { class: 'sx-hn', role: 'group', 'aria-label': 'Whole market at this scan' },
      hn(String(x.n ?? 0), 'names'),
      hn(pcs(x.up, x.n), 'breadth up', 'up', `${x.up ?? 0} up · ${x.down ?? 0} down`),
      hn(x.vwap_n ? pcs(x.vwap_k, x.vwap_n) : '–', 'above PDV', '', x.vwap_n ? `${x.vwap_k} of ${x.vwap_n} names above the previous day’s VWAP` : ''),
      hn(fmtSigned(x.oi_med, 2, '%'), 'net OI', sign(x.oi_med, 'add', 'red'), 'Median net OI vs the previous session')),
    h('div', { class: 'sx-ctrls' }, h('label', { class: 'search sx-search' }, icon(ICON.search, 15), q), major, sortM.el, colsMenu(paint).el, exp));
}

/** Shared scales: one per column, over every sector, so bar lengths compare straight down. */
function scales(rows) {
  const oi = rows.map((r) => r.x.oi_med).filter(isNum), lo = Math.min(0, ...oi), hi = Math.max(0, ...oi, 0.5);
  return { oiLo: lo, oiHi: hi, oiZ: -lo / (hi - lo || 1) };
}
function rotationScore(r, key) {
  const now = r.rt?.[key], pre = r.rt?.[key + '_pre'];
  const delta = isNum(now) && isNum(pre) ? now - pre : null;
  return h('div', { class: 'sx-px', title: 'Rotation · ' + (key === 'E' ? 'Emergence' : 'Momentum') +
    ' · pre-market ' + nf(pre) + ' · change ' + sg(delta, 0) + ' points' },
    h('b', { text: nf(now) }),
    h('span', { class: 'pxoc' }, h('em', { text: 'Δ' }), h('i', { class: tone(delta), text: sg(delta, 0) })));
}
const CELL = {
  rotation_state: (x, r) => {
    const m = GROUP_STATE[r.rt?.state];
    return h('span', { class: 'b', style: { color: v(m?.c || 'ink3') }, text: m?.t || '–' });
  },
  emergence: (x, r) => rotationScore(r, 'E'),
  momentum: (x, r) => rotationScore(r, 'M'),
  score: (x, r) => {
    const m = scoreMeta(x.score), dd = x.score_d, strong = Math.abs(x.score) === 2;
    const el = h('span', { class: 'sx-sp' + (strong ? ' strong' : '') + (dd ? '' : ' mix'), style: { '--t': dd > 0 ? v('up') : dd < 0 ? v('down') : v('amber') } },
      h('span', { class: 'g', text: dd > 0 ? (strong ? '▲▲' : '▲') : dd < 0 ? (strong ? '▼▼' : '▼') : '◆' }), m.label);
    hover(el, () => [`${r.label}: ${m.label}`, [], whyText(x)]);
    return el;
  },
  breadth: (x, r) => {
    const n = x.n || 0, f = (k) => (n ? ((100 * (k || 0)) / n).toFixed(1) + '%' : '0');
    const el = h('div', { class: 'sx-br' }, h('div', { class: 'top' }, h('b', { text: pcs(x.up, n) }), h('span', {}, h('em', { class: 'u', text: String(x.up ?? 0) }), ' / ', h('em', { class: 'd', text: String(x.down ?? 0) }))),
      h('div', { class: 'bar' }, x.up ? h('i', { class: 'u', style: { width: f(x.up) } }) : null, x.down ? h('i', { class: 'd', style: { width: f(x.down) } }) : null));
    hover(el, () => [`${r.label} · breadth`, [{ color: v('up'), label: 'up', value: `${x.up ?? 0} of ${n}` }, { color: v('down'), label: 'down', value: `${x.down ?? 0} of ${n}` },
      { color: v('mid'), label: 'flat', value: String(n - (x.up || 0) - (x.down || 0)) }]]);
    return el;
  },
  // the median move on the day, and under it the median move since today's open: a gap can hide the day's real direction
  px: (x, r) => {
    const el = h('div', { class: 'sx-px' }, h('b', { class: tone(x.med), text: fmtPx(x.med) }),
      h('span', { class: 'pxoc' }, h('em', { text: 'O→C' }), h('i', { class: tone(x.oc_med), text: isNum(x.oc_med) ? fmtPx(x.oc_med) : '–' })));
    hover(el, () => [`${r.label} · price`, [
      { color: v(tone(x.med) || 'ink3'), label: 'median vs previous close', value: fmtPx(x.med) },
      { color: v(tone(x.oc_med) || 'ink3'), label: 'median open → close', value: isNum(x.oc_med) ? fmtPx(x.oc_med) : 'needs today’s open' },
      { label: 'names up since the open', value: x.oc_n ? `${x.oc_up} of ${x.oc_n}` : '–' }], 'A gap up or down shows in the first figure; the second shows how the day has run since the open.']);
    return el;
  },
  vwap: (x) => {
    const f = x.vwap_n ? x.vwap_k / x.vwap_n : null;
    return h('div', { class: 'sx-num vw', title: x.vwap_n ? `${x.vwap_k} of ${x.vwap_n} names above the previous day’s VWAP (PDV)` : '' },
      h('span', { class: 'trk vw' }, f != null ? h('i', { style: { width: (100 * f).toFixed(1) + '%' } }) : null), h('span', { class: 'v', text: f == null ? '–' : pcs(x.vwap_k, x.vwap_n) }));
  },
  oi: (x, r, S) => {
    const q = x.oi_med, W = 72, X = (p) => 4 + p * (W - 8), z = X(S.oiZ);
    let mk = null;
    if (isNum(q)) {
      const p = X(clamp((q - S.oiLo) / (S.oiHi - S.oiLo || 1), 0, 1)), hue = v(q >= 0 ? 'oiadd' : 'oired');
      mk = [h('i', { class: 'ln', style: { left: Math.min(p, z).toFixed(1) + 'px', width: Math.abs(p - z).toFixed(1) + 'px', background: mixc(q >= 0 ? 'oiadd' : 'oired', 55, v('line2')) } }),
        h('i', { class: 'mk', style: { left: (p - 4).toFixed(1) + 'px', background: hue } })];
    }
    const el = h('div', { class: 'sx-num oi' }, h('span', { class: 'lol', style: { width: W + 'px' }, 'aria-hidden': 'true' }, h('i', { class: 'ax', style: { left: z.toFixed(1) + 'px' } }), mk),
      h('span', { class: 'v', text: fmtSigned(q, 2, '%') }));
    hover(el, () => [`${r.label} · net OI`, [{ label: 'median net OI % vs previous session', value: fmtSigned(q, 2, '%') },
      { color: v('oiadd'), label: 'names with OI up', value: x.oi_n ? `${x.oi_up} of ${x.oi_n}` : '–' }, { color: v('oired'), label: 'names with OI down', value: x.oi_n ? `${x.oi_down} of ${x.oi_n}` : '–' }]]);
    return el;
  },
  day: (x, r) => {
    const vals = r.g ? series(r.g, 'med') : [];
    const el = h('div', { class: 'sx-day' }, spark({ kind: 'zero', w: 116, h: 26, values: vals, minSpan: 0.4, label: `${r.label}: median price % through the day` }));
    const lastV = [...vals].reverse().find(isNum);
    hover(el, () => [`${r.label} · through the day`, [{ label: 'median price % now', value: fmtPx(lastV) }], 'From the open to the scan in view.']);
    return el;
  },
};

function paintScorecard(box, rows, paint, rt) {
  const qq = sc().q.trim().toLowerCase(), open = sc().open || (sc().open = new Set());
  // an industry clicked on a stock card: unfold its sector once, then bring the industry's row into view
  const jumpInd = state.secInd; state.secInd = null;
  if (jumpInd && state.sector) open.add(state.sector);
  const secHit = (r) => !qq || r.label.toLowerCase().includes(qq) || r.code.toLowerCase().includes(qq);
  // a search for an industry finds its sector too, opened on the matching industries
  const indHit = (r) => !!qq && industryRows(r.key).some((q) => q.label.toLowerCase().includes(qq));
  const hit = (r) => secHit(r) || indHit(r);
  const main = sortList(rows.filter((r) => !r.thin && hit(r))), thin = sortList(rows.filter((r) => r.thin && hit(r)));
  if (!rows.some((r) => r.key === state.sector)) state.sector = sortList(rows.filter((r) => !r.thin))[0]?.key || rows[0]?.key || null;
  const cols = COLS.filter((c) => !sc().hide.includes(c.k)), S = scales(rows), { sort, dir } = sc();
  const wrapOld = box.querySelector('.sx-tw'), left = wrapOld ? wrapOld.scrollLeft : 0;
  const pick = (key, how) => {
    state.sector = key; store.set('sector', key);
    if (how === 'key') box.querySelector(`.sx-row[data-k="${CSS.escape(key)}"]`)?.focus();
  };
  const thBtn = (k, t0, sub) => {
    const on = sort === k, arrowT = k === 'name' ? (dir > 0 ? 'A–Z' : 'Z–A') : dir < 0 ? '↓' : '↑';
    return h('button', { type: 'button', class: 'sx-th' + (on ? ' on' : ''), title: `Sort by ${k === 'name' ? 'sector name' : (SORTS[k] || {}).t || t0}`, onclick: () => { setSort(k); paint(); } },
      h('span', { class: 'l' }, t0, on ? h('span', { class: 'dir', text: arrowT }) : null), sub ? h('small', { text: sub }) : null);
  };
  const plain = (t0, sub) => h('span', { class: 'sx-th static' }, h('span', { class: 'l', text: t0 }), sub ? h('small', { text: sub }) : null);
  // two sizes: the full one, and a tighter one (narrower name column, smaller gaps) for 1181 to 1320 px screens
  const gridOf = (secMin) => [`minmax(${secMin}px, ${SEC_FR}fr)`, ...cols.map((c) => `minmax(${c.w}px, ${c.fr}fr)`), '14px'].join(' ');
  const minOf = (secMin, gap) => secMin + cols.reduce((q, c) => q + c.w, 0) + 14 + gap * (cols.length + 1) + 32;
  // one industry inside an opened sector: the same columns, one level down; a click opens its stocks
  const indRow = (sec, r, i, onPick = null) => {
    const x = r.x, go2 = onPick || (() => goSector(sec.key, r.key));
    return h('div', { class: 'sx-row ind' + (r.thin ? ' thin' : ''), role: 'row', tabindex: '0', 'data-ind': r.key, style: { '--i': i }, title: `Open the ${r.label} stocks`,
      onclick: go2, onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); go2(); } else if (e.key === 'ArrowLeft' || e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); toggle(sec.key, false); box.querySelector(`.sx-row[data-k="${CSS.escape(sec.key)}"]`)?.focus(); } } },
    h('div', { class: 'sx-c sx-sec', role: 'rowheader' }, h('i', { class: 'tw', 'aria-hidden': 'true' }), h('span', { class: 'nm', text: r.label, title: r.label }),
      h('span', { class: 'cnt', title: `${x.n} assessed of ${r.map_n || x.n} mapped`, text: `${x.n}/${r.map_n || x.n}` })),
    ...cols.map((c) => h('div', { class: 'sx-c c-' + c.k, role: 'cell' }, CELL[c.k](x, r, S))),
    h('div', { class: 'sx-c sx-chev', 'aria-hidden': 'true' }, icon(ICON.arrowR, 13)));
  };
  const drawer = (r) => {
    let inds = sortList(industryRows(r.key).map((q) => ({ ...q, rt: rt.industry(r.key, q.key) })));
    if (qq && !secHit(r)) inds = inds.filter(q => q.label.toLowerCase().includes(qq));
    const expanded = sc().industries || (sc().industries = new Set());
    const nodes = inds.flatMap((q,i) => {
      const key = JSON.stringify([r.key,q.key]), on = expanded.has(key);
      const members = () => h('div',{class:'mp-industry-members',role:'group','aria-label':q.label+' stocks'},
        ...present(A()).filter(m=>m.sector===r.key&&m.industry===q.key).sort((a,b)=>a.sym.localeCompare(b.sym)).map(m=>h('a',{href:'#',onclick:e=>{e.preventDefault();openStock(m.sym);},text:m.sym})));
      const toggleMembers = () => {
        if(expanded.has(key)){expanded.delete(key);if(row.nextElementSibling?.classList.contains('mp-industry-members'))row.nextElementSibling.remove();}
        else {expanded.add(key);row.after(members());}
        row.setAttribute('aria-expanded',String(expanded.has(key)));
      };
      const row=indRow(r,q,i,toggleMembers);
      row.setAttribute('aria-expanded',String(on));
      row.title='Expand '+q.label+' stocks';
      return on?[row,members()]:[row];
    });
    return h('div',{class:'sx-sub',role:'rowgroup','aria-label':r.label+': industries'},...nodes,inds.length?null:h('div',{class:'sx-empty',text:'No industry has names in this scan.'}));
  };
  const isOpen = (r) => open.has(r.key) || (!!qq && !secHit(r) && indHit(r));
  function toggle(key, force) {
    const el = box.querySelector(`.sx-row[data-k="${CSS.escape(key)}"]`), r = rows.find((q) => q.key === key);
    if (!el || !r) return;
    const now = el.classList.contains('open'), on = force ?? !now;
    if (on === now) return;
    if (on) { open.add(key); el.after(drawer(r)); } else { open.delete(key); if (el.nextElementSibling?.classList.contains('sx-sub')) el.nextElementSibling.remove(); }
    el.classList.toggle('open', on); el.setAttribute('aria-expanded', String(on));
  }
  const row = (r) => {
    const x = r.x, op = isOpen(r);
    const el = h('div', { class: 'sx-row' + (r.thin ? ' thin' : '') + (op ? ' open' : ''), role: 'row', tabindex: '0', 'data-k': r.key,
      'aria-expanded': String(op), title: op ? `Fold ${r.label}` : `Show the industries in ${r.label}`,
      onclick: () => { pick(r.key, 'click'); toggle(r.key); },
      onkeydown: (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(r.key, 'key'); toggle(r.key); return; }
        // left and right fold and open here; they must not also step the scan rail
        if (e.key === 'ArrowRight') { e.preventDefault(); e.stopPropagation(); toggle(r.key, true); return; }
        if (e.key === 'ArrowLeft') { e.preventDefault(); e.stopPropagation(); toggle(r.key, false); return; }
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
        e.preventDefault();
        const all = [...box.querySelectorAll('.sx-row:not(.ind)')], i = all.findIndex((q) => q.dataset.k === r.key), nx = all[i + (e.key === 'ArrowDown' ? 1 : -1)];
        if (nx) pick(nx.dataset.k, 'key');
      } },
    h('div', { class: 'sx-c sx-sec', role: 'rowheader' }, codeChip(r.code), h('span', { class: 'nm', text: r.label, title: r.label }), h('span', { class: 'cnt', title: `${x.n} assessed of ${r.map_n || x.n} mapped`, text: `${x.n}/${r.map_n || x.n}` })),
    ...cols.map((c) => h('div', { class: 'sx-c c-' + c.k, role: 'cell' }, CELL[c.k](x, r, S))),
    h('div', { class: 'sx-c sx-chev', 'aria-hidden': 'true' }, icon(ICON.chevR, 14)));
    return op ? [el, drawer(r)] : el;
  };
  const head = h('div', { class: 'sx-hd', role: 'row' },
    h('div', { class: 'sx-c sx-sec', role: 'columnheader', 'aria-sort': sort === 'name' ? (dir < 0 ? 'descending' : 'ascending') : null }, thBtn('name', 'Sector', 'assessed / mapped')),
    ...cols.map((c) => h('div', { class: 'sx-c c-' + c.k, role: 'columnheader', 'aria-sort': sort === c.k ? (dir < 0 ? 'descending' : 'ascending') : null }, c.nosort ? plain(c.t, c.s) : thBtn(c.k, c.t, c.s))),
    h('div', { class: 'sx-c' }));
  const list = h('div', { class: 'sx-list', role: 'table', 'aria-label': 'Sectors', style: { '--sxg': gridOf(SEC_MIN), '--sxgn': gridOf(180), '--sxgap': GAP + 'px', '--sxmin': minOf(SEC_MIN, GAP) + 'px', '--sxminn': minOf(180, 12) + 'px' } },
    head, ...main.map(row),
    !main.length && !thin.length ? h('div', { class: 'sx-empty', text: `No sector matches “${sc().q.trim()}”.` }) : null,
    thin.length ? h('div', { class: 'sx-thinh' }, h('b', { text: 'Thin groups' }), ` · fewer than ${thinN()} assessed names`,
      h('span', { class: 'sx-i', title: `Sectors with fewer than ${thinN()} names in this scan. One stock can swing their median and breadth, so they sit apart.` }, icon(ICON.info, 13))) : null,
    ...thin.map(row));
  const tw = h('div', { class: 'sx-tw' }, list);
  box.replaceChildren(tw);
  tw.scrollLeft = left;
  if (jumpInd) requestAnimationFrame(() => {
    const el = box.querySelector(`.sx-row.ind[data-ind="${CSS.escape(jumpInd)}"]`);
    if (!el) return;
    el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    el.focus({ preventScroll: true });
    el.classList.add('jumped');
    setTimeout(() => el.classList.remove('jumped'), 2400);
  });
}

function howCard() {
  const c = cfg(), share = Math.round(c.score_breadth_share * 100);
  const item = (t, ...b) => h('div', {}, h('b', { text: t }), ...b);
  return h('details', { class: 'card sx-how', open: sc().how || null, ontoggle: (e) => { sc().how = e.currentTarget.open; } },
    h('summary', {}, icon(ICON.chevD, 16), h('b', { class: 'ht', text: 'How scoring works' }),
      h('span', { class: 'sx-hs' }, h('b', { text: 'Up / Down:' }), ` at least ${share}% of names agree; otherwise Mixed. `, h('b', { text: 'Strong' }), ' also requires OI building. Shared scales within each metric.'),
      h('span', { class: 'sx-hs' }, h('i', { class: 'sq add' }), 'Qualifying addition /', h('i', { class: 'sq red' }), 'reduction: candle magnitude above its own average.'),
      h('span', { class: 'sx-hs' }, 'Net OI is vs previous session.')),
    h('div', { class: 'sx-hb' },
      item('Score', `Up when at least ${share}% of the names are up and the median price is above zero. Down is the mirror. Anything else is Mixed. Strong also needs OI building: median net OI at least +${c.score_oi_high_pct}%, or up ${c.score_oi_rise_pp} pts since the previous scan.`),
      item('Breadth', 'Share of names up. The counts read down / up; flat names are the grey part of the bar.'),
      item('Above PD VWAP', 'Share of names trading above the previous day’s VWAP.'),
      item('Net OI', 'Median net OI % of the sector’s names against the previous session (near + next futures).'),
      item('Qualifying events', `Shown for the selected sector, on the right: qualifying candles since the open. A candle qualifies when its OI added % (or OI reduced %) is above ${evThr()}: above that candle type’s own average, built from earlier days. Additions and reductions keep separate averages.`),
      item('Thin groups', `Sectors with fewer than ${thinN()} assessed names sit apart, under the main list.`),
      item('Shared scales', 'Bars in one column share one scale, so lengths compare straight down. Search and sorting never rescale them.')));
}

function exportCSV(rows, rt) {
  const d = D(), a = A(), M = { label: state.scope === 'fo' ? 'F&O map' : 'All stocks', code: '', x: gNow(mkt(), a), map_n: null, thin: false };
  const out = [['sector', 'code', 'names', 'mapped', 'thin', 'score', 'pct_up', 'up', 'down', 'median_price_pct', 'median_open_to_close_pct', 'last_candle_up', 'last_candle_down', 'above_pd_vwap_pct', 'median_net_oi_pct', 'median_rvol', 'oi_added_events', 'oi_reduced_events', 'rotation_state', 'rotation_emergence', 'rotation_emergence_pre', 'rotation_momentum', 'rotation_momentum_pre', 'rotation_context']];
  for (const r of [M, ...sortList(rows.filter((q) => !q.thin)), ...sortList(rows.filter((q) => q.thin))]) {
    const x = r.x;
    out.push([r.label, r.code, x.n, r.map_n ?? '', r.thin ? 1 : 0, r === M ? '' : scoreMeta(x.score).label, x.n ? Math.round((100 * x.up) / x.n) : '', x.up, x.down, x.med?.toFixed(2), x.oc_med?.toFixed(2) ?? '',
      x.i_up ?? '', x.i_down ?? '', x.vwap_n ? Math.round((100 * x.vwap_k) / x.vwap_n) : '', x.oi_med?.toFixed(2), x.rvol_med?.toFixed(0), x.add_k ?? 0, x.red_k ?? 0, r.rt?.state ?? '', r.rt?.E ?? '', r.rt?.E_pre ?? '', r.rt?.M ?? '', r.rt?.M_pre ?? '', r === M ? '' : rt.label]);
  }
  downloadCSV(`sector_scorecard_${d.date}_${d.scans[a].label.replace(':', '')}.csv`, out);
}

// ---------------------------------------------------------------- OI readings shared with the OI tab
/** The key under every table that shows the OI readings. */
export function oiLegend() {
  const thr = evThr();
  return h('span', { class: 'legend' },
    h('span', { class: 'lk' }, h('span', { class: 'mini-seis' }, h('i', { style: { height: '5px', background: mixc('ink3', 45) } }), h('i', { style: { height: '9px', background: v('oiadd') } }), h('i', { style: { height: '14px', background: v('oiadd') } }), h('i', { class: 'unk' })),
      `one bar per candle: its OI addition against its average; coloured above ${thr} (unusual), dashed = not uploaded`),
    h('span', { class: 'lk' }, h('b', { text: 'Added % · Reduced %' }), ` this candle’s reading, ${thr} = average, n/a = blank in the scan`),
    h('span', { class: 'lk' }, h('b', { text: 'Δ OI %' }), deltaWindow()));
}
/** What the Δ OI % column covers at the selected scan. */
export function deltaWindow() {
  const d = D(), a = A(), sc = d.scans[a];
  if (sc.i === 0) return 'change in OI % since the previous scan; starts with the second scan';
  if (!sc.comparable) return 'not shown: the previous scan used another timeframe';
  const word = `change in OI % since the ${sc.prevLabel} candle${sc.span === 1 ? ' (one candle)' : ` (${sc.span} candles: a scan was missed)`}`;
  return isMulti() ? `${word}, added up over the ${d.T} picked candles` : word;
}
const nowCell = (x, hue) => {
  const thr = evThr();
  if (!isNum(x)) return h('span', { class: 'r muted', text: 'n/a', title: 'Blank in this scan: no valid ΔOI or no average yet' });
  return h('span', { class: 'r' + (x > thr ? '' : ' muted2'), title: x === 0 ? 'This candle did not ' + (hue === 'oiadd' ? 'add' : 'cut') + ' OI' : `${(x / 100).toFixed(2)}× the average` },
    x > thr ? h('b', { style: { color: v(hue) }, text: String(Math.round(x)) }) : String(Math.round(x)));
};
export { nowCell };

// ---------------------------------------------------------------- rotation through the day
export function heatDefs() {
  const c = cfg(), full = c.rotation_full_gap_pts || 70;
  const dv = (q, lim, pos = 'up', neg = 'down') => (isNum(q) ? (Math.abs(q) < 1e-9 ? v('mid') : mixc(q > 0 ? pos : neg, 12 + 88 * Math.min(1, Math.abs(q) / lim), v('mid'))) : null);
  const sq = (q, lo, hi, hue) => (isNum(q) ? mixc(hue, 8 + 92 * clamp((q - lo) / (hi - lo), 0, 1), v('mid')) : null);
  return {
    net: { label: 'Net breadth', get: (x) => (x.n ? (100 * (x.up - x.down)) / x.n : null), color: (q) => dv(q, full), now: (x) => (x.n ? udPair(x.up, x.down, 'sm') : '–'),
      rows: (x) => [{ color: v('up'), label: 'up', value: `${x.up}/${x.n} · ${pcs(x.up, x.n)}` }, { color: v('down'), label: 'down', value: `${x.down}/${x.n} · ${pcs(x.down, x.n)}` }],
      legend: ['More names down', 'More names up', 'down', 'up'], note: `Full colour at a ${full}-point gap between up and down.` },
    med: { label: 'Median %', get: (x) => x.med, color: (q) => dv(q, c.heat_clamp_price_pct), now: (x) => fmtPx(x.med),
      rows: (x) => [{ label: 'median Price %', value: fmtPx(x.med) }], legend: [fmtPx(-c.heat_clamp_price_pct), fmtPx(c.heat_clamp_price_pct), 'down', 'up'], note: 'Median Price % of the names in the group.' },
    last: { label: 'Last candle', get: (x) => x.i_med, color: (q) => dv(q, c.heat_clamp_interval_pp), now: (x) => (x.i_n ? udPair(x.i_up, x.i_down, 'sm') : '–'),
      rows: (x) => [{ label: 'median change, pts', value: rawSigned(x.i_med, 1) }, { color: v('up'), label: 'rose', value: x.i_n ? `${x.i_up}/${x.i_n}` : '–' }, { color: v('down'), label: 'fell', value: x.i_n ? `${x.i_down}/${x.i_n}` : '–' }],
      legend: [fmtSigned(-c.heat_clamp_interval_pp, 1), fmtSigned(c.heat_clamp_interval_pp, 1), 'down', 'up'], note: 'Median change since the previous scan, matched names, in points of the previous close.' },
    vwap: { label: '> PDV', get: (x) => (x.vwap_n ? (100 * x.vwap_k) / x.vwap_n : null), color: (q) => dv(isNum(q) ? q - 50 : null, 50), now: (x) => (x.vwap_n ? `${x.vwap_k} · ${pcs(x.vwap_k, x.vwap_n)}` : '–'),
      rows: (x) => [{ label: 'above PDV', value: `${x.vwap_k}/${x.vwap_n} · ${pcs(x.vwap_k, x.vwap_n)}` }], legend: ['None above', 'All above', 'down', 'up'], note: 'Share of names above the previous day’s VWAP; grey at half.' },
    oi: { label: 'Net OI', get: (x) => x.oi_med, color: (q) => dv(q, c.heat_clamp_oi_pct, 'oiadd', 'oired'), now: (x) => fmtSigned(x.oi_med, 2, '%'),
      rows: (x) => [{ label: 'median net OI %', value: fmtSigned(x.oi_med, 2, '%') }, { color: v('oiadd'), label: 'net OI up', value: x.oi_n ? `${x.oi_up}/${x.oi_n}` : '–' }, { color: v('oired'), label: 'net OI down', value: x.oi_n ? `${x.oi_down}/${x.oi_n}` : '–' }],
      legend: [fmtSigned(-c.heat_clamp_oi_pct, 0, '%'), fmtSigned(c.heat_clamp_oi_pct, 0, '%'), 'oired', 'oiadd'], note: 'Median net OI % (near + next futures) of the names in the group.' },
    rvol: { label: 'RVOL', get: (x) => x.rvol_med, color: (q) => sq(q, 40, c.heat_rvol_max, 'rvol'), now: (x) => fmt(x.rvol_med, 0),
      rows: (x) => [{ color: v('rvol'), label: 'median RVOL', value: fmt(x.rvol_med, 0) }, { label: `RVOL above ${c.rvol_active}`, value: x.rvol_n ? `${x.rvol_k}/${x.rvol_n}` : '–' }],
      legend: ['40', `${c.heat_rvol_max}+`, 'mid', 'rvol'], note: 'Median RVOL of the group’s names (100 = usual volume for this time).' },
  };
}
/** Shared HTML heat grid: one row per group, one cell per candle, then a value column and an extra column. */
export function heatGrid(opts) {
  const d = D(), a = A(), C = d.cols.length;
  const tmpl = `236px 56px repeat(${C}, minmax(14px, 1fr)) ${opts.nowW || 96}px ${opts.extraW || 130}px`;
  const lowCol = opts.lowCol;
  const axis = h('div', { class: 'hg-row hg-axis', style: { gridTemplateColumns: tmpl } }, h('span', { class: 'hl', text: 'Sector' }), h('span', { class: 'hl r', text: 'Names' }),
    ...d.cols.map((m, j) => {
      const isCur = d.colScan[j] === a, s0 = m - d.tf, hour = s0 % 60 === 0;
      return h('span', { class: 'hg-tick' + (isCur ? ' cur' : '') }, isCur ? h('b', { text: d.scans[a].label }) : hour ? h('span', { class: 'tt', text: hhmm(s0) }) : null, j === lowCol ? h('span', { class: 'low', text: 'market low' }) : null);
    }), h('span', { class: 'hl', text: opts.nowHead || 'Now' }), h('span', { class: 'hl', text: opts.extraHead || '' }));
  const box = h('div', { class: 'hg' }, axis);
  for (const r of opts.rows) {
    const row = h('div', { class: 'hg-row' + (r.pin ? ' pin' : '') + (r.faded ? ' faded' : '') + (r.onClick ? ' click' : ''), style: { gridTemplateColumns: tmpl }, onclick: r.onClick || null },
      h('span', { class: 'hg-name' }, r.pin ? null : codeChip(r.code), h('span', { class: 'nm' + (r.pin ? ' b' : ''), text: r.label })),
      h('span', { class: 'hg-n', text: r.nText }));
    d.cols.forEach((m, j) => {
      const t = d.colScan[j];
      if (t === undefined || t > a) { row.append(h('span', { class: 'hc empty' + (t === undefined && j < (d.scans[a].candles) ? ' gap' : '') })); return; }
      const x = st(r.g, t), q = x.n ? opts.def.get(x) : null, col = opts.def.color(q);
      const cell = h('span', { class: 'hc' + (t === a ? ' cur' : ''), style: { background: col || v('sunk') } });
      hover(cell, () => {
        const movers = [...(x.top_up || []), ...(x.top_down || [])].map((mm) => { const q = ocPct(D().stockBy[mm[0]], t); return `${mm[0]} ${fmtPx(mm[1])}${isNum(q) ? ` (O→C ${fmtPx(q)})` : ''}`; });
        return [`${r.label} · ${d.scans[t].range} candle`, x.n ? [...opts.def.rows(x), { label: 'names up / down', value: `${x.up} / ${x.down} of ${x.n}` }] : [{ label: '', value: 'no names' }], movers.length ? 'Largest moves: ' + movers.join(', ') : null];
      });
      cell.addEventListener('click', (ev) => { ev.stopPropagation(); hooks.setAsof(realOf(t)); });
      row.append(cell);
    });
    row.append(h('span', { class: 'hg-now' }, opts.def.now(gNow(r.g, a))), h('span', { class: 'hg-x' }, r.extra || ''));
    box.append(row);
  }
  return h('div', { class: 'hg-scroll' }, box);
}
function legendRamp(def) {
  const [lo, hi, neg, pos] = def.legend;
  const ramp = neg === 'mid' ? [8, 30, 55, 78, 100].map((k) => mixc(pos, k, v('mid')))
    : [...[100, 70, 40].map((k) => mixc(neg, k, v('mid'))), v('mid'), ...[40, 70, 100].map((k) => mixc(pos, k, v('mid')))];
  return h('div', { class: 'ramp' }, h('span', { text: lo }), ...ramp.map((c) => h('i', { style: { background: c } })), h('span', { text: hi }));
}
function rotationCard(rows) {
  const d = D(), a = A(), defs = heatDefs(), key = defs[state.rot.measure] ? state.rot.measure : 'net', def = defs[key];
  const M = mkt();
  const mapped = rows.filter((r) => !r.unmapped);
  const list = state.rot.ranked ? rankRows(mapped, def.get) : mapped;
  const shares = idxs().map((t) => (st(M, t).n ? st(M, t).up / st(M, t).n : null));
  let lowT = -1; shares.forEach((q, t) => { if (isNum(q) && (lowT < 0 || q < shares[lowT])) lowT = t; });
  const lowCol = lowT >= 0 && lowT !== a ? d.scans[lowT].candles - 1 : null;
  const grid = heatGrid({ def, lowCol, nowHead: 'Now', extraHead: 'Score',
    rows: [{ pin: true, label: state.scope === 'fo' ? 'F&O map' : 'All stocks', g: M, nText: String(st(M, a).n), extra: '' },
      ...list.map((r) => ({ code: r.code, label: r.label, g: r.g, nText: `${r.x.n}${r.map_n ? '/' + r.map_n : ''}`, faded: r.thin,
        extra: pill(r.x, r.label, { sm: true }), onClick: () => {
          state.sector = r.key; store.set('sector', r.key); sc().open.add(r.key); hooks.render();
          requestAnimationFrame(() => { const el = document.querySelector(`#scorecard .sx-row[data-k="${CSS.escape(r.key)}"]`); if (!el) return; el.scrollIntoView({ behavior: 'smooth', block: 'center' }); el.classList.add('jumped'); setTimeout(() => el.classList.remove('jumped'), 2400); });
        } }))] });
  const right = h('div', { class: 'ctrls' },
    seg(Object.entries(defs).map(([k, q]) => ({ v: k, t: q.label })), key, (k) => { state.rot.measure = k; store.set('rot', state.rot); hooks.render(); }, 'Measure'),
    seg([{ v: 'rank', t: `Ranked at ${d.scans[a].label}` }, { v: 'fixed', t: 'Fixed order' }], state.rot.ranked ? 'rank' : 'fixed', (k) => { state.rot.ranked = k === 'rank'; store.set('rot', state.rot); hooks.render(); }, 'Order'));
  return section('Sector rotation through the day', `One row per sector, one cell per ${d.tf}-minute candle. Green when more of its names are up, red when more are down. Read across to see who turned, and when.`, null,
    h('div', { class: 'ctrl-row' }, right), grid,
    h('div', { class: 'card-f' }, h('span', { class: 'legend' }, legendRamp(def), h('span', { text: `${def.note} Faded rows have fewer than ${cfg().thin_group_n} names; Unmapped names are left out here. Hover a cell for counts and the largest movers; click it to view that scan. Click a sector name to open it in the scorecard.` }))));
}
