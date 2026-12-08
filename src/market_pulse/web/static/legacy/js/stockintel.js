// Momentum intelligence: the compact rotation module inside the canonical stock card (Stocks tab and the side tray).
//
// It reads /api/rotation/stock-intel/<symbol> for the day in the dashboard's date picker (point in time: a past day
// shows that session's completed reading; today follows the Auto clock). The reply is built from the published
// generation on the server; nothing here computes a score. Drawn in the handover prototype's style (.pz, rotation.css). Three levels: the reading (insight), "Why?" (evidence:
// signed contributions, weights, missing inputs, selection reasons) and the sources (verification).
import { api, h, v, isNum } from './core.js';
import { openTab } from './links.js';
import { BUCKET, LABEL, GROUP_STATE, reasonText, sg, nf, pickedDate, BUCKET_C, toneC, bar, plotSeries } from './rotation.js';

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

/** The full-width module placed after the card's chart grid, drawn as the prototype's stock intelligence block. */
export function intelModule(sym) {
  const box = h('section', { class: 'pz pz-intel', 'aria-label': `${sym} momentum intelligence` }, h('div', { class: 'eyebrow', text: 'Momentum & relative strength' }), h('p', { class: 'small muted', text: 'Loading the rotation reading…' }));
  fetchIntel(sym).then((j) => fill(box, j)).catch((e) => {
    box.replaceChildren(h('div', { class: 'eyebrow', text: 'Momentum & relative strength' }),
      h('p', { class: 'small muted', text: e.status === 404 ? `${sym} is not in the rotation universe, or this day is outside the sessions kept in memory.` : e.status === 503 ? 'The rotation engine has not published yet.' : `Not available: ${e.message}` }));
  });
  return box;
}

const HEAT = (val) => (val >= 80 ? '#15775e' : val >= 65 ? '#285f57' : val >= 50 ? '#465b67' : val >= 40 ? '#675060' : '#914652');
function fill(box, j) {
  const x = j.stock, sc = x.scores, rel = x.relative, grp = x.group, cl = x.classification, prov = x.provisional;
  const bc = cl.bucket ? BUCKET_C[cl.bucket] : 'var(--pz-muted)';
  const bucketName = cl.bucket ? (LABEL[cl.label] || (cl.bucket === 'fading' ? 'Fading / fatigue' : BUCKET[cl.bucket].t)) : 'Not classified';
  const mC = isNum(sc.M) && sc.M >= 65 ? 'var(--pz-green)' : 'var(--pz-muted)';
  const when = prov ? `provisional intraday to ${(x.as_of || '').slice(11, 16)} IST` : `completed session ${x.session}`;
  const hist = (x.momentum_history || []).slice(-8), vals = hist.map((p) => p[1]);
  const labels = hist.map((_, i) => (i === hist.length - 1 ? 'Now' : '−' + (hist.length - 1 - i)));
  const chart = h('div', { html: plotSeries([{ v: vals, c: toneC(sc.M_change_5) === 'var(--pz-muted)' ? 'var(--pz-blue)' : toneC(sc.M_change_5) }], { labels, hollowLast: prov }) });
  const heat = h('div', { class: 'heat' }, ...hist.map(([day, val]) => h('span', { style: { background: isNum(val) ? HEAT(val) : 'var(--pz-track)' }, title: `${day}: momentum ${nf(val, 1)}`, text: nf(val) })));
  const rsTile = (n, val, unit = '%') => h('div', { class: 'metric' }, h('small', { text: n }), h('b', { style: { fontSize: '23px', color: toneC(val) }, text: isNum(val) ? sg(val, 1, unit) : 'n/a' }));
  const ind = (n, val, c) => h('div', { class: 'metric' }, h('small', { text: n }), h('b', { style: { fontSize: '23px', color: c }, text: nf(val) }), bar(val, c));
  const setupTxt = (cl.setups && cl.setups.length ? cl.setups.join(', ') : 'No qualifying setup');
  box.replaceChildren(...[
    h('div', { class: 'row' },
      h('div', {}, h('div', { class: 'eyebrow', text: `Momentum & relative strength · ${when}` }),
        h('h3', { style: { margin: '5px 0', color: bc }, text: bucketName + (cl.shortlisted ? ` · shortlist #${cl.shortlisted}` : '') }),
        h('p', { class: 'small', text: `${setupTxt} · ${grp.name} E ${nf(grp.emergence)} · ${(GROUP_STATE[grp.state] || {}).t || grp.state || 'unmeasured'}${cl.cap && !cl.shortlisted ? ' · not shortlisted: ' + cl.cap : ''}` })),
      h('div', { style: 'text-align:right' }, h('span', { class: 'label', text: 'Momentum' }), h('div', { class: 'pz-mbig', style: { color: mC }, text: nf(sc.M) }),
        h('span', { style: { color: toneC(sc.M_change_5) }, text: `${sg(sc.M_change_5, 0)} pts / 5D` }),
        h('div', { class: 'small muted', text: `pre-market ${nf(sc.M_pre)} · today ${sg(sc.M_change_today, 0)}` }))),
    h('div', { class: 'two' },
      h('div', {}, h('div', { class: 'small muted', text: `${hist.length === 8 ? 'Eight' : hist.length}-session score trajectory · 50 neutral${prov ? ' · last point provisional' : ''}` }), chart, heat),
      h('div', {}, h('div', { class: 'grid', style: 'grid-template-columns:repeat(2,1fr)' },
        rsTile('RS 5D', rel.rs5_pct), rsTile('RS 20D', rel.rs20_pct), rsTile('RS 60D', rel.rs60_pct), rsTile(`Peer RS 20D${rel.peer_benchmark ? ' · ' + rel.peer_benchmark : ''}`, rel.peer_rs20_pct)),
      h('p', { class: 'small muted', text: `Relative log return · ${rel.benchmark || 'universe equal weight'}; peer benchmark excludes self where supported. Today ${sg(rel.today_pct, 1, '%')} · acceleration ${sg(rel.acceleration_pct, 1, ' pp')}.` }))),
    h('div', { class: 'grid', style: 'grid-template-columns:repeat(4,minmax(0,1fr))' },
      ind('Participation', sc.P, 'var(--pz-green)'), ind('Entry quality', sc.Q, isNum(sc.Q) && sc.Q >= 65 ? 'var(--pz-green)' : 'var(--pz-amber)'),
      ind('Risk · lower better', sc.R, isNum(sc.R) && sc.R >= 60 ? 'var(--pz-red)' : 'var(--pz-muted)'), ind('Confidence', sc.C, 'var(--pz-muted)')),
    impulseLine(x),
    h('p', { class: 'callout', style: { borderLeftColor: bc }, text: sentence(x) }),
    h('details', {}, h('summary', { text: 'Why? Momentum factor anatomy' }), whyBody(x)),
    h('p', { class: 'small muted', text: `${prov ? 'Provisional intraday reading' : 'Completed-session reading'} · model ${x.sources.model} · confidence is input reliability, not a probability · research evidence, no trading instruction` })].filter(Boolean));
}
const IMP = { relative_today: 'relative today', persistence_today: 'persistence', directional_volume: 'directional volume', acceleration: 'intraday acceleration', price_oi: 'price and OI', breadth_today: 'breadth today' };
/** Today's Rotation Impulse (intraday research diagnostic, 50 = neutral), with its components; absent on completed days. */
function impulseLine(x) {
  const st = x.impulse_status, imp = x.impulse;
  if (!x.provisional) return null;
  if (!imp || imp.score == null) return h('p', { class: 'small muted', text: `Rotation Impulse: ${imp?.note || st?.detail || 'not available for this reading'}.` });
  const comps = Object.entries(imp.components).map(([k, c]) => `${IMP[k] || k} ${c.score == null ? 'n/a' : Math.round(c.score)}`).join(' · ');
  return h('p', { class: 'small' }, h('b', { text: `Rotation Impulse ${nf(imp.score)}` }), h('span', { class: 'muted', text: `  (50 = neutral; same-time calibration over ${st?.history_sessions ?? '–'} sessions, slot ${st?.slot ?? '–'}). ${comps}${imp.note ? ' · ' + imp.note : ''}. A diagnostic, not part of any score.` }));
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
  const wrap = h('div', {});
  wrap.append(h('p', { class: 'small muted', text: 'Signed contributions from the engine (not recomputed here): each score is 50 plus the sum of its weighted parts; missing inputs are left out and the rest reweighted. For Risk, higher is worse.' }));
  for (const [k, wf] of Object.entries(x.waterfall)) {
    const parts = wf.parts, mx = Math.max(1, ...parts.map((p) => Math.abs(p.contribution || 0)));
    const total = parts.reduce((a, p) => a + (p.contribution || 0), 0);
    wrap.append(h('div', { class: 'row pz-wf-h' }, h('strong', { text: SCORE[k] || k }), h('span', { class: 'small muted', text: `${nf(wf.score, 1)} = 50 ${total >= 0 ? '+' : '−'} ${Math.abs(total).toFixed(2)}` })));
    for (const p of parts) {
      const c = p.contribution, good = isNum(c) && ((c >= 0) !== (k === 'risk')), col = !isNum(c) || c === 0 ? 'var(--pz-muted)' : good ? 'var(--pz-green)' : 'var(--pz-red)';
      wrap.append(h('div', { class: 'row small' }, h('span', { text: `${NAME[p.name] || p.name.replace(/_/g, ' ')} · ${Math.round(p.weight * 100)}% · input ${p.score == null ? 'missing' : nf(p.score)}` }), h('b', { style: { color: col }, text: isNum(c) ? sg(c, 2) : '–' })),
        bar(isNum(c) ? (100 * Math.abs(c)) / mx : 0, col));
    }
  }
  const cl = x.classification;
  wrap.append(h('div', { class: 'row pz-wf-h' }, h('strong', { text: 'Selection tests' }), h('span', { class: 'small muted', text: x.sources.selection })),
    h('ul', { class: 'pz-ul small' }, ...(cl.reasons || []).map((r) => h('li', { class: r.startsWith('not_') ? 'no' : 'yes', text: (r.startsWith('not_') ? '✕ ' : '✓ ') + reasonText(r) }))),
    cl.setups && cl.setups.length ? h('p', { class: 'small', text: 'Qualifying setups: ' + cl.setups.join(', ') }) : null);
  const src = x.sources;
  wrap.append(h('div', { class: 'row pz-wf-h' }, h('strong', { text: 'Sources' })),
    h('ul', { class: 'pz-ul small' }, h('li', { text: `Prices: ${src.prices}` }), h('li', { text: `Delivery: NSE, observation of ${src.delivery || '–'}${src.lagged && src.lagged.length ? ' (lagged on the intraday reading: published after the close)' : ''}` }),
      h('li', { text: `Model ${src.model}; ${src.selection}` }), h('li', { text: `Extension ${isNum(x.relative.extension_atr) ? x.relative.extension_atr.toFixed(1) + ' ATR above SMA20' : 'n/a'}` })));
  if (x.live) wrap.append(h('p', { class: 'small', text: `Live shortlist: ${x.live.status}${x.live.reason ? ' · ' + x.live.reason : ''}${x.live.entered_at ? ' · entered ' + x.live.entered_at.slice(11, 16) : ''}` }));
  return wrap;
}
