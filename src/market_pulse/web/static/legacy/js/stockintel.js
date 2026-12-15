// Momentum intelligence: the compact rotation module inside the canonical stock card (Stocks tab and the side tray).
//
// It reads /api/rotation/stock-intel/<symbol> for the day in the dashboard's date picker (point in time: a past day
// shows that session's completed reading; today follows the Auto clock). The reply is built from the published
// generation on the server; nothing here computes a score. Drawn as the stock card's own tiles (.si, rotation.css). Three levels: the reading (insight), "Why?" (evidence:
// signed contributions, weights, missing inputs, selection reasons) and the sources (verification).
import { api, h, v, isNum } from './core.js';
import { openTab } from './links.js';
import { pulseInfo } from './util.js';
import { BUCKET, LABEL, GROUP_STATE, reasonText, sg, nf, pickedDate } from './rotation.js';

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

/** The three headline tiles and RS20 marker reuse one date/clock-keyed promise.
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
  const stamp = (x) => h('span', { class: 'sc2-intel-stamp sc2-sr', title: 'Rotation snapshot, independent of the selected candle' },
    x.provisional ? `${x.session} · ${(x.as_of || '').slice(11, 16) || 'intraday'}${x.as_of ? ' IST' : ''} · provisional` : `${x.session} · close`);
  const metric = (label, value, cutoff, invert, meaning) => {
    const valid = isNum(value), pass = valid && (invert ? value < cutoff : value >= cutoff);
    const color = !valid ? 'muted' : pass ? 'c-up' : 'c-down';
    return h('div', { class: 'sc2-quality-row', title: `${meaning}; selection gate ${invert ? 'below' : 'at least'} ${cutoff} (missing inputs are shown as unavailable).` },
      h('span', { class: 'sc2-quality-label', text: label }),
      h('span', { class: 'sc2-quality-track', 'aria-hidden': 'true' }, valid ? h('i', { class: color, style: { width: Math.max(0, Math.min(100, value)) + '%' } }) : null),
      h('b', { class: color, text: nf(value, 1), 'aria-label': valid ? `${label}: ${nf(value, 1)} out of 100` : `${label}: unavailable` }));
  };
  const snapshot = fetchIntel(sym);
  snapshot.then(({ stock: x }) => {
    const sc = x.scores, rel = x.relative;
    m.node.title = 'Stock Momentum M, 0–100; not a probability. Change measured against the previous completed session.';
    m.body.replaceChildren(
      h('span', { class: 'bx-v' }, h('span', { text: nf(sc.M, 1) }), h('span', { class: 'of', text: '/100' })),
      h('span', { class: 'sc2-intel-change' }, h('b', { class: signedTone(sc.M_change_today), text: isNum(sc.M_change_today) ? sg(sc.M_change_today, 1, ' pts') : '–' }), h('span', { class: 'muted', text: 'today' })),
      h('span', { class: 'sc2-momentum-spark' }, spark((x.momentum_history || []).slice(-8), x.provisional, true)),
      stamp(x));
    r.node.title = `Market-relative log returns against the ${rel.benchmark}; positive means outperformance, not necessarily an absolute price gain.`;
    r.body.replaceChildren(h('div', { class: 'sc2-rs-pair' },
      ...[['5 sessions', rel.rs5_pct], ['20 sessions', rel.rs20_pct]].map(([label, value]) =>
        h('div', { class: 'sc2-rs-cell' }, h('span', { class: 'muted', text: label }),
          h('b', { class: signedTone(value), text: isNum(value) ? sg(value, 2, '%') : '–' })))),
      stamp(x));
    q.node.title = 'Rotation scores, 0–100. Higher participation, entry quality and data coverage are preferred; lower risk is preferred. Colours indicate the standard selection gates, not a buy/sell signal.';
    q.body.replaceChildren(h('div', { class: 'sc2-quality-list' },
      metric('Participation', sc.P, 55, false, 'Volume, delivery and OI support'),
      metric('Entry quality', sc.Q, 65, false, 'Quality of entry location'),
      metric('Risk', sc.R, 60, true, 'Lower is better'),
      metric('Data coverage', sc.D, 80, false, 'Share of the momentum inputs present and fresh; not a win probability')),
      stamp(x));
  }).catch((e) => {
    const msg = e.status === 503 ? 'Rotation not published' : e.status === 404 ? 'No Rotation reading' : 'Rotation unavailable';
    for (const t of tiles) {
      t.node.title = e.message || msg;
      t.body.replaceChildren(h('span', { class: 'bx-v muted', text: '–' }), h('span', { class: 'bx-s', text: msg }));
    }
  });
  return { momentum: m.node, relative: r.node, quality: q.node, snapshot };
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

/** The full-width section placed after the card's chart grid: four tiles in the card's own style, then the evidence. */
export function intelModule(sym) {
  const box = h('section', { class: 'si', 'aria-label': `${sym} rotation intelligence` }, h('div', { class: 'si-h' }, h('h3', { class: 'bx-t', text: 'Rotation intelligence' }), h('span', { class: 'bx-hs', text: 'Loading…' })));
  fetchIntel(sym).then((j) => fill(box, j)).catch((e) => {
    box.replaceChildren(h('div', { class: 'si-h' }, h('h3', { class: 'bx-t', text: 'Rotation intelligence' }),
      h('span', { class: 'bx-hs', text: e.status === 404 ? `${sym} is not in the rotation universe, or this day is outside the sessions kept in memory.` : e.status === 503 ? 'The rotation engine has not published yet.' : `Not available: ${e.message}` })));
  });
  return box;
}

const tok = (x) => (isNum(x) ? (x > 0 ? 'up' : x < 0 ? 'down' : 'ink3') : 'ink3');
/** Momentum over the last sessions as a small line on a fixed 0–100 scale; 50 dashed; last point hollow if provisional. */
function spark(hist, prov, compact = false) {
  const W = 150, H = 34, n = hist.length, X = (i) => 2 + (n > 1 ? (i / (n - 1)) * (W - 6) : 0), Y = (y) => 3 + (1 - y / 100) * (H - 6);
  let d = '', pen = false;
  hist.forEach(([, y], i) => { if (!isNum(y)) { pen = false; return; } d += `${pen ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(y).toFixed(1)}`; pen = true; });
  const last = hist[n - 1], c = v(compact ? 'up' : 'price');
  const svg = h('span', { class: 'si-spark', title: hist.map(([day, y]) => `${day}: ${nf(y)}`).join('\n'),
    html: `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${compact ? '' : `<path d="M2 ${Y(50)}H${W - 2}" stroke="currentColor" opacity=".3" stroke-dasharray="3 3"/>`}<path d="${d}" fill="none" stroke="${c}" stroke-width="1.8" stroke-linejoin="round"/>${!compact && last && isNum(last[1]) ? `<circle cx="${X(n - 1)}" cy="${Y(last[1])}" r="2.8" fill="${prov ? 'none' : c}" stroke="${c}" stroke-width="1.5"/>` : ''}</svg>` });
  return svg;
}
function fill(box, j) {
  const x = j.stock, sc = x.scores, rel = x.relative, grp = x.group, cl = x.classification, prov = x.provisional;
  const bk = cl.bucket, bc = bk ? BUCKET[bk].c : 'ink3';
  const bucketName = bk ? (LABEL[cl.label] || (bk === 'fading' ? 'Fading' : BUCKET[bk].t)) : 'Not classified';
  const when = prov ? `Provisional intraday reading to ${(x.as_of || '').slice(11, 16)} IST` : `Completed session ${new Date(x.session + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}`;
  const gst = (GROUP_STATE[grp.state] || {}).t || grp.state || 'unmeasured';
  const tile = (label, value, sub, extra) => h('div', { class: 'bx kpi' }, h('span', { class: 'bx-l', text: label }), value, extra || null, sub ? h('span', { class: 'bx-s', text: sub }) : null);
  const score = (k, val, good) => h('div', { class: 'si-sc' }, h('span', { class: 'si-sk', text: k }), h('b', { text: nf(val) }),
    h('span', { class: 'si-bar' }, h('i', { style: { width: `${isNum(val) ? val : 0}%`, background: v(good) } })));
  const tiles = h('div', { class: 'si-tiles' },
    tile('Rotation bucket', h('span', { class: 'bx-v' }, h('span', { style: { color: v(bc) }, text: bucketName }), cl.shortlisted ? h('span', { class: 'of', text: `#${cl.shortlisted} on shortlist` }) : null),
      `${cl.setups && cl.setups.length ? cl.setups.join(', ') : 'No qualifying setup'} · ${grp.name} E ${nf(grp.emergence)}, ${gst.toLowerCase()}${cl.cap && !cl.shortlisted ? ' · ' + cl.cap : ''}`),
    tile('Momentum', h('span', { class: 'bx-v' }, h('span', { text: nf(sc.M) }), h('span', { class: 'of', style: { color: v(tok(sc.M_change_5)) }, text: `${sg(sc.M_change_5, 0)} in 5 sessions` })),
      `pre-market ${nf(sc.M_pre)} · today ${sg(sc.M_change_today, 0)} · last 8 sessions`, spark((x.momentum_history || []).slice(-8), prov)),
    tile('Relative strength · 20D', h('span', { class: 'bx-v' }, h('span', { style: { color: v(tok(rel.rs20_pct)) }, text: sg(rel.rs20_pct, 1, '%') }), h('span', { class: 'of', text: 'vs equal-weight universe' })),
      `5D ${sg(rel.rs5_pct, 1, '%')} · 60D ${isNum(rel.rs60_pct) ? sg(rel.rs60_pct, 1, '%') : 'n/a'} · vs ${rel.peer_benchmark || 'peers'} ${sg(rel.peer_rs20_pct, 1, '%')} · accel. ${sg(rel.acceleration_pct, 1, ' pp')}`),
    h('div', { class: 'bx kpi' }, h('span', { class: 'bx-l', text: 'Scores · 0 to 100' }),
      h('div', { class: 'si-scs' }, score('Participation', sc.P, isNum(sc.P) && sc.P >= 55 ? 'up' : 'ink3'), score('Entry quality', sc.Q, isNum(sc.Q) && sc.Q >= 65 ? 'up' : 'warn'),
        score('Risk (lower is better)', sc.R, isNum(sc.R) && sc.R >= 60 ? 'down' : 'ink3'), score('Data coverage', sc.D, 'ink3'))));
  const why = h('details', { class: 'si-why' }, h('summary', {}, 'Why? Signed contributions, selection tests and sources'), whyBody(x));
  box.replaceChildren(...[
    h('div', { class: 'si-h' }, h('h3', { class: 'bx-t' }, h('span', { class: 'bx-sw', style: { background: v(bc) } }), 'Rotation intelligence'), h('span', { class: 'bx-hs', text: `${when} · data coverage is input completeness, not a probability` })),
    tiles,
    h('div', { class: 'bx si-read' }, h('p', { text: sentence(x) }), impulseLine(x), why)].filter(Boolean));
}
const IMP = { relative_today: 'relative today', persistence_today: 'persistence', directional_volume: 'directional volume', acceleration: 'intraday acceleration', price_oi: 'price and OI', breadth_today: 'breadth today' };
/** Today's Rotation Impulse (intraday research diagnostic, 50 = neutral), with its components; absent on completed days. */
function impulseLine(x) {
  const st = x.impulse_status, imp = x.impulse;
  if (!x.provisional) return null;
  if (!imp || imp.score == null) return h('p', { class: 'bx-s', text: `Rotation Impulse: ${imp?.note || st?.detail || 'not available for this reading'}.` });
  const comps = Object.entries(imp.components).map(([k, c]) => `${IMP[k] || k} ${c.score == null ? 'n/a' : Math.round(c.score)}`).join(' · ');
  return h('p', { class: 'bx-s' }, h('b', { text: `Rotation Impulse ${nf(imp.score)}` }), h('span', { text: `  ${comps}${imp.note ? ' · ' + imp.note : ''}` }),
    pulseInfo('si-impulse-info', 'Rotation Impulse', { p: [{ b: '50 = neutral.' }, ` Same-time calibration over ${st?.history_sessions ?? '–'} sessions, slot ${st?.slot ?? '–'}.`] }, 'A diagnostic, not part of any score.'));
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
    h('ul', { class: 'rt-ul' }, ...(cl.reasons || []).map((r) => h('li', { class: r.startsWith('not_') ? 'no' : r.startsWith('futures_flag_') ? 'flag' : 'yes', text: reasonText(r) }))),
    cl.setups && cl.setups.length ? h('p', { class: 'small', text: 'Qualifying setups: ' + cl.setups.join(', ') }) : null));
  const src = x.sources;
  wrap.append(h('div', { class: 'rt-wf' }, h('div', { class: 'rt-wf-h' }, h('b', { text: 'Sources' })),
    h('ul', { class: 'rt-ul' }, h('li', { text: `Prices: ${src.prices}` }), h('li', { text: `Delivery: NSE, observation of ${src.delivery || '–'}${src.lagged && src.lagged.length ? ' (lagged on the intraday reading: published after the close)' : ''}` }),
      h('li', { text: `Model ${src.model}; ${src.selection}` }), h('li', { text: `Extension ${isNum(x.relative.extension_atr) ? x.relative.extension_atr.toFixed(1) + ' ATR above SMA20' : 'n/a'}` }))));
  if (x.live) wrap.append(h('p', { class: 'small', text: `Live shortlist: ${x.live.status}${x.live.reason ? ' · ' + x.live.reason : ''}${x.live.entered_at ? ' · entered ' + x.live.entered_at.slice(11, 16) : ''}` }));
  return wrap;
}
