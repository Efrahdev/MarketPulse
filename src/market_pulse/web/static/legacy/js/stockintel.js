// Momentum intelligence: the compact rotation module inside the canonical stock card (Stocks tab and the side tray).
//
// It reads /api/rotation/stock-intel/<symbol> for the day in the dashboard's date picker (point in time: a past day
// shows that session's completed reading; today follows the Auto clock). The reply is built from the published
// generation on the server; nothing here computes a score. Three levels: the reading (insight), "Why?" (evidence:
// signed contributions, weights, missing inputs, selection reasons) and the sources (verification).
import { api, h, s, v, mixc, isNum, tip, icon, ICON, state } from './core.js';
import { openTab } from './links.js';
import { BUCKET, LABEL, GROUP_STATE, reasonText, bucketChip, chip, sg, nf, pickedDate } from './rotation.js';

const cache = new Map();   // url -> promise (kept for two minutes: a new generation arrives at most every 15)
function fetchIntel(sym) {
  const d = pickedDate(), url = `/api/rotation/stock-intel/${encodeURIComponent(sym)}?clock=auto${d ? '&date=' + d : ''}`;
  const hit = cache.get(url);
  if (hit && Date.now() - hit.at < 120000) return hit.p;
  const p = api(url);
  cache.set(url, { p, at: Date.now() });
  p.catch(() => cache.delete(url));
  return p;
}


/** The three headline tiles reuse the exact same date/clock-keyed promise as the capsule and full module.
 *  Rotation is a session snapshot, not a historical candle replay: show its own timestamp on every tile. */
export function compactIntelTiles(sym) {
  const tile = (area, label) => {
    const body = h('div', { class: 'sc2-intel-body', 'aria-live': 'polite' }, h('span', { class: 'muted small', text: 'Loading…' }));
    const node = h('div', { class: `bx kpi sc2-intel ${area}` }, h('span', { class: 'bx-l', text: label }), body);
    return { node, body };
  };
  const m = tile('k-mom', 'Momentum'), r = tile('k-rs', 'Relative strength'), q = tile('k-quality', 'Quality & risk');
  const tiles = [m, r, q];
  const signedTone = (x) => !isNum(x) ? 'muted' : x > 0 ? 'c-up' : x < 0 ? 'c-down' : '';
  const stamp = (x) => h('span', { class: 'sc2-intel-stamp', title: 'Rotation snapshot, independent of the selected candle' },
    x.provisional ? `${x.session} · ${(x.as_of || '').slice(11, 16) || 'intraday'}${x.as_of ? ' IST' : ''} · provisional` : `${x.session} · close`);
  const metric = (label, value, cutoff, invert, meaning) => {
    const valid = isNum(value), pass = valid && (invert ? value < cutoff : value >= cutoff);
    const color = !valid ? 'muted' : pass ? 'c-up' : 'c-down';
    return h('div', { class: 'sc2-quality-row', title: `${meaning}; selection gate ${invert ? 'below' : 'at least'} ${cutoff} (missing inputs are shown as unavailable).` },
      h('span', { class: 'sc2-quality-label', text: label }),
      h('span', { class: 'sc2-quality-track', 'aria-hidden': 'true' }, valid ? h('i', { class: color, style: { width: Math.max(0, Math.min(100, value)) + '%' } }) : null),
      h('b', { class: color, text: nf(value, 1), 'aria-label': valid ? `${label}: ${nf(value, 1)} out of 100` : `${label}: unavailable` }));
  };
  fetchIntel(sym).then(({ stock: x }) => {
    const sc = x.scores, rel = x.relative;
    m.node.title = 'Stock Momentum M, 0–100; not a probability. Change measured against the previous completed session.';
    m.body.replaceChildren(
      h('span', { class: 'bx-v' }, h('span', { text: nf(sc.M, 1) }), h('span', { class: 'of', text: '/100' })),
      h('span', { class: 'sc2-intel-change' }, h('b', { class: signedTone(sc.M_change_today), text: isNum(sc.M_change_today) ? sg(sc.M_change_today, 1, ' pts') : '–' }), h('span', { class: 'muted', text: 'vs prev. close' })),
      h('span', { class: 'sc2-intel-change' }, h('b', { class: signedTone(sc.M_change_5), text: isNum(sc.M_change_5) ? sg(sc.M_change_5, 1, ' pts') : '–' }), h('span', { class: 'muted', text: 'over 5 sessions' })),
      stamp(x));
    r.node.title = `Market-relative log returns against the ${rel.benchmark}; positive means outperformance, not necessarily an absolute price gain.`;
    r.body.replaceChildren(h('div', { class: 'sc2-rs-pair' },
      ...[['5 sessions', rel.rs5_pct], ['20 sessions', rel.rs20_pct]].map(([label, value]) =>
        h('div', { class: 'sc2-rs-cell' }, h('span', { class: 'muted', text: label }),
          h('b', { class: signedTone(value), text: isNum(value) ? sg(value, 2, '%') : '–' })))),
      h('span', { class: 'bx-s', text: 'vs equal-weight tracked universe' }), stamp(x));
    q.node.title = 'Rotation scores, 0–100. Higher participation, entry quality and confidence are preferred; lower risk is preferred. Colours indicate the standard selection gates, not a buy/sell signal.';
    q.body.replaceChildren(h('div', { class: 'sc2-quality-list' },
      metric('Participation', sc.P, 55, false, 'Volume, delivery and OI support'),
      metric('Entry quality', sc.Q, 65, false, 'Quality of entry location'),
      metric('Risk ↓', sc.R, 60, true, 'Lower is better'),
      metric('Confidence', sc.C, 80, false, 'Momentum input reliability, not win probability')),
      stamp(x));
  }).catch((e) => {
    const msg = e.status === 503 ? 'Rotation not published' : e.status === 404 ? 'No Rotation reading' : 'Rotation unavailable';
    for (const t of tiles) {
      t.node.title = e.message || msg;
      t.body.replaceChildren(h('span', { class: 'bx-v muted', text: '–' }), h('span', { class: 'bx-s', text: msg }));
    }
  });
  return { momentum: m.node, relative: r.node, quality: q.node };
}

/** The bucket capsule in the card's header (it replaced the PWM capsule): opens Rotation's candidates on this stock. */
export function bucketCapsule(sym) {
  const el = h('button', { type: 'button', class: 'rt-capsule na', title: 'Rotation classification (opens Rotation in a new tab)' }, h('span', { class: 'rt-cap-k', text: 'Rotation' }), h('span', { class: 'rt-cap-v', text: '…' }));
  el.addEventListener('click', () => openTab('rotation', { v: 'candidates', sym }));
  fetchIntel(sym).then((j) => {
    const c = j.stock.classification, b = c.bucket;
    el.classList.remove('na');
    el.style.setProperty('--c', v(b ? BUCKET[b].c : 'ink3'));
    el.querySelector('.rt-cap-v').textContent = b ? (LABEL[c.label] || BUCKET[b].t) + (c.shortlisted ? ` · #${c.shortlisted}` : '') : `M ${nf(j.stock.scores.M)}`;
    el.title = b ? `${BUCKET[b].t}: ${BUCKET[b].d} Opens Rotation in a new tab.` : 'Not in a Rotation bucket at this reading. Opens Rotation in a new tab.';
  }).catch(() => { el.querySelector('.rt-cap-v').textContent = 'n/a'; el.title = 'No rotation reading for this stock and day.'; });
  return el;
}

/** The full-width module placed after the card's chart grid. */
export function intelModule(sym) {
  const box = h('section', { class: 'bx rt-intel', 'aria-label': `${sym} momentum intelligence` }, h('div', { class: 'rt-in-h' }, h('b', { text: 'Momentum intelligence' }), h('span', { class: 'muted small', text: 'Loading the rotation reading…' })));
  fetchIntel(sym).then((j) => fill(box, j)).catch((e) => {
    box.replaceChildren(h('div', { class: 'rt-in-h' }, h('b', { text: 'Momentum intelligence' }),
      h('span', { class: 'muted small', text: e.status === 404 ? `${sym} is not in the rotation universe, or this day is outside the sessions kept in memory.` : e.status === 503 ? 'The rotation engine has not published yet.' : `Not available: ${e.message}` })));
  });
  return box;
}

function fill(box, j) {
  const x = j.stock, sc = x.scores, rel = x.relative, grp = x.group, cl = x.classification;
  const prov = x.provisional;
  const head = h('div', { class: 'rt-in-h' }, h('b', { text: 'Momentum intelligence' }),
    prov ? h('span', { class: 'rt-prov', text: 'PROVISIONAL' }) : h('span', { class: 'rt-final', text: 'COMPLETED' }),
    h('span', { class: 'muted small', text: `${prov ? 'Intraday reading to ' + (x.as_of || '').slice(11, 16) + ' IST' : 'Close of ' + x.session} · confidence ${nf(sc.C)} (input reliability, not a probability)` }),
    h('span', { class: 'grow' }), bucketChip(cl.bucket, cl.label), cl.shortlisted ? h('span', { class: 'rt-sl', text: `shortlist #${cl.shortlisted}` }) : cl.cap ? h('span', { class: 'rt-cap', text: cl.cap }) : null);
  const mBlock = h('div', { class: 'rt-in-m' },
    h('div', { class: 'rt-tk', text: 'Momentum M' }), h('div', { class: 'rt-in-big', text: nf(sc.M) }),
    h('div', { class: 'rt-ts' }, `pre-market ${nf(sc.M_pre)} · today `, h('b', { class: tone(sc.M_change_today), text: sg(sc.M_change_today, 0) }), ' · 5 sessions ', h('b', { class: tone(sc.M_change_5), text: sg(sc.M_change_5, 0) })),
    spark(x.momentum_history, prov));
  const relB = h('div', { class: 'rt-in-rel' }, h('div', { class: 'rt-tk', text: `Relative strength vs the ${rel.benchmark}` }),
    h('div', { class: 'rt-rs' }, ...[['Today', rel.today_pct], ['5 sessions', rel.rs5_pct], ['20 sessions', rel.rs20_pct], ['60 sessions', rel.rs60_pct], [`Peer (${rel.peer_benchmark || '–'}) 20`, rel.peer_rs20_pct], ['Acceleration', rel.acceleration_pct]].map(([k, val]) =>
      h('div', { class: 'rt-rs-c' }, h('span', { class: 'muted2', text: k }), h('b', { class: tone(val), text: isNum(val) ? sg(val, 1, k === 'Acceleration' ? ' pp' : '%') : 'n/a' })))));
  const ind = (k, val, note, invert) => h('div', { class: 'rt-ind' }, h('span', { class: 'muted2', text: k }), h('b', { text: nf(val) }),
    h('span', { class: 'rt-ind-bar' }, isNum(val) ? h('i', { style: { width: val + '%', background: v(invert ? (val >= 60 ? 'warn' : 'ink3') : val >= 65 ? 'up' : 'ink3') } }) : null), h('span', { class: 'muted small', text: note }));
  const inds = h('div', { class: 'rt-in-ind' }, ind('Participation P', sc.P, 'higher = more volume, OI and delivery support'), ind('Entry quality Q', sc.Q, 'higher is better'), ind('Risk R', sc.R, 'higher is worse', true), ind('Confidence C', sc.C, 'input reliability'));
  const gB = h('div', { class: 'rt-in-g' }, h('div', { class: 'rt-tk', text: `Its group: ${grp.level === 'industry' ? 'industry' : 'sector'}` }),
    h('div', {}, h('b', { text: grp.name }), ' ', chip(grp.state, GROUP_STATE)),
    h('div', { class: 'rt-ts' }, `Group emergence E ${nf(grp.emergence)} · group momentum ${nf(grp.momentum)}`),
    h('div', { class: 'muted small', text: grp.fallback ? `${grp.fallback}. Industry: ${grp.industry}.` : `Sector: ${grp.sector}.` }),
    h('div', { class: 'muted small', text: grp.note }));
  const sum = h('p', { class: 'rt-sum', text: sentence(x) });
  const imp = impulseLine(x);
  const why = h('details', { class: 'rt-why' }, h('summary', {}, 'Why? Contributions, reasons and sources'), whyBody(x));
  box.replaceChildren(head, h('div', { class: 'rt-in-grid' }, mBlock, relB, gB, inds), imp, sum, why);
}
const IMP = { relative_today: 'relative today', persistence_today: 'persistence', directional_volume: 'directional volume', acceleration: 'intraday acceleration', price_oi: 'price and OI', breadth_today: 'breadth today' };
/** Today's Rotation Impulse (intraday research diagnostic, 50 = neutral), with its components; absent on completed days. */
function impulseLine(x) {
  const st = x.impulse_status, imp = x.impulse;
  if (!x.provisional) return null;
  if (!imp || imp.score == null) return h('p', { class: 'rt-imp muted small', text: `Rotation Impulse: ${imp?.note || st?.detail || 'not available for this reading'}.` });
  const comps = Object.entries(imp.components).map(([k, c]) => `${IMP[k] || k} ${c.score == null ? 'n/a' : Math.round(c.score)}`).join(' · ');
  return h('p', { class: 'rt-imp small' }, h('b', { text: `Rotation Impulse ${nf(imp.score)}` }), h('span', { class: 'muted2', text: `  (50 = neutral; same-time calibration over ${st?.history_sessions ?? '–'} sessions, slot ${st?.slot ?? '–'}). ${comps}${imp.note ? ' · ' + imp.note : ''}. A diagnostic, not part of any score.` }));
}
const tone = (x) => (isNum(x) ? (x > 0 ? 'up' : x < 0 ? 'down' : '') : '');

/** Momentum on its fixed 0–100 scale over the last 20 sessions; the provisional point is hollow. */
function spark(hist, prov) {
  const W = 220, H = 54, P = 3, n = hist.length;
  const X = (i) => P + (n > 1 ? (i / (n - 1)) * (W - 2 * P) : 0), Y = (y) => P + (1 - y / 100) * (H - 2 * P);
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'rt-spark', role: 'img', 'aria-label': 'Momentum, last 20 sessions, 0 to 100' });
  s('rect', { x: P, y: Y(100), width: W - 2 * P, height: Y(0) - Y(100), class: 'rt-spark-bg' }, svg);
  s('line', { x1: P, x2: W - P, y1: Y(50), y2: Y(50), class: 'rt-zero' }, svg);
  s('line', { x1: P, x2: W - P, y1: Y(65), y2: Y(65), class: 'rt-gl' }, svg);
  let d = '', pen = false;
  hist.forEach(([, y], i) => { if (!isNum(y)) { pen = false; return; } d += `${pen ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(y).toFixed(1)}`; pen = true; });
  s('path', { d, fill: 'none', stroke: v('price'), 'stroke-width': 2, 'stroke-linejoin': 'round' }, svg);
  const last = hist[n - 1];
  if (last && isNum(last[1])) s('circle', { cx: X(n - 1), cy: Y(last[1]), r: 3.4, fill: prov ? v('surface') : v('price'), stroke: v('price'), 'stroke-width': 1.6 }, svg);
  const hit = s('rect', { x: 0, y: 0, width: W, height: H, fill: 'transparent' }, svg);
  hit.addEventListener('pointermove', (e) => {
    const bb = svg.getBoundingClientRect(), i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - bb.left) / bb.width) * (n - 1))));
    tip.show(e, hist[i][0] + (prov && i === n - 1 ? ' (provisional)' : ''), [{ color: v('price'), label: 'Momentum M', value: nf(hist[i][1], 1) }], 'Fixed 0–100 scale; the dashed line is 50 (neutral), the faint one 65.');
  });
  hit.addEventListener('pointerleave', () => tip.hide());
  return svg;
}

/** A deterministic summary of the evidence. No forecast, no claim about who is buying. */
function sentence(x) {
  const sc = x.scores, rel = x.relative, g = x.group, cl = x.classification, out = [];
  out.push(`Momentum ${nf(sc.M)}${isNum(sc.M_pre) ? `, ${sc.M_change_today >= 0 ? 'up' : 'down'} ${Math.abs(sc.M_change_today).toFixed(0)} from ${nf(sc.M_pre)} at the previous close` : ''}${isNum(sc.M_change_5) ? ` and ${sg(sc.M_change_5, 0)} over 5 sessions` : ''}.`);
  if (isNum(rel.rs5_pct) || isNum(rel.rs20_pct)) out.push(`Against the equal-weight universe it is ${sg(rel.rs5_pct, 1, '%')} over 5 sessions and ${sg(rel.rs20_pct, 1, '%')} over 20${isNum(rel.peer_rs20_pct) ? `; ${sg(rel.peer_rs20_pct, 1, '%')} against its ${rel.peer_benchmark} peers` : ''}.`);
  out.push(`Its ${g.level} (${g.name}) is ${((GROUP_STATE[g.state] || {}).t || g.state || 'unmeasured').toLowerCase()} with emergence ${nf(g.emergence)}.`);
  if (cl.bucket) out.push(`Classified ${(LABEL[cl.label] || BUCKET[cl.bucket].t).toLowerCase()}${cl.shortlisted ? `, shortlist position ${cl.shortlisted}` : cl.cap ? ` but not shortlisted (${cl.cap})` : ''}.`);
  else {
    const miss = (cl.reasons || []).filter((r) => r.startsWith('not_')).slice(0, 3).map(reasonText);
    out.push(`Not in a candidate bucket${miss.length ? ': ' + miss.join('; ').toLowerCase() : ''}.`);
  }
  return out.join(' ');
}

const NAME = {
  rs_market: 'Relative strength vs market', rs_peer: 'Relative strength vs peers', acceleration: 'Acceleration', persistence: 'Persistence', absolute_trend: 'Absolute trend',
  directional_volume: 'Directional volume', delivery: 'Delivery (lagged)', price_oi: 'Price and OI', turnover_migration: 'Turnover migration',
};
const SCORE = { momentum: 'Momentum M', participation: 'Participation P', entry_quality: 'Entry quality Q', risk: 'Risk R' };
function whyBody(x) {
  const wrap = h('div', { class: 'rt-why-b' });
  for (const [k, wf] of Object.entries(x.waterfall)) {
    const parts = wf.parts, mx = Math.max(1, ...parts.map((p) => Math.abs(p.contribution || 0)));
    const total = parts.reduce((a, p) => a + (p.contribution || 0), 0);
    wrap.append(h('div', { class: 'rt-wf' }, h('div', { class: 'rt-wf-h' }, h('b', { text: SCORE[k] || k }), h('span', { class: 'muted small', text: `${nf(wf.score, 1)} = 50 ${total >= 0 ? '+' : '−'} ${Math.abs(total).toFixed(1)} (signed contributions; missing inputs are left out and the rest reweighted)` })),
      ...parts.map((p) => h('div', { class: 'rt-wf-r' + (p.contribution == null ? ' na' : '') },
        h('span', { text: NAME[p.name] || p.name.replace(/_/g, ' ') }), h('span', { class: 'muted2 r', text: `${Math.round(p.weight * 100)}%` }), h('span', { class: 'muted2 r', text: p.score == null ? 'missing' : nf(p.score) }),
        h('span', { class: 'rt-cb-bar' }, isNum(p.contribution) ? h('i', { class: (p.contribution >= 0) !== (k === 'risk') ? 'pos' : 'neg', style: { width: (50 * Math.abs(p.contribution)) / mx + '%', [p.contribution >= 0 ? 'left' : 'right']: '50%' } }) : null),
        h('b', { class: 'r', text: p.contribution == null ? '–' : sg(p.contribution, 2) })))));
  }
  const cl = x.classification;
  wrap.append(h('div', { class: 'rt-wf' }, h('div', { class: 'rt-wf-h' }, h('b', { text: 'Selection tests' }), h('span', { class: 'muted small', text: x.sources.selection })),
    h('ul', { class: 'rt-ul' }, ...(cl.reasons || []).map((r) => h('li', { class: r.startsWith('not_') ? 'no' : 'yes', text: reasonText(r) }))),
    cl.setups && cl.setups.length ? h('p', { class: 'small', text: 'Qualifying setups: ' + cl.setups.join(', ') }) : null));
  const src = x.sources;
  wrap.append(h('div', { class: 'rt-wf' }, h('div', { class: 'rt-wf-h' }, h('b', { text: 'Sources' })),
    h('ul', { class: 'rt-ul' }, h('li', { text: `Prices: ${src.prices}` }), h('li', { text: `Delivery: NSE, observation of ${src.delivery || '–'}${src.lagged && src.lagged.length ? ' (lagged on the intraday reading: published after the close)' : ''}` }),
      h('li', { text: `Model ${src.model}; ${src.selection}` }), h('li', { text: `Extension ${isNum(x.relative.extension_atr) ? x.relative.extension_atr.toFixed(1) + ' ATR above SMA20' : 'n/a'}` }))));
  if (x.live) wrap.append(h('p', { class: 'small', text: `Live shortlist: ${x.live.status}${x.live.reason ? ' · ' + x.live.reason : ''}${x.live.entered_at ? ' · entered ' + x.live.entered_at.slice(11, 16) : ''}` }));
  return wrap;
}
