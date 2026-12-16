// Atlas: the approved Forward Atlas design (13 Dec 2026, Arhaan) as a dashboard tab beside Rotation.
//
// The Rotation view is the approved prototype's map (rot.js, pinned revision 11b1c98d…f53c) ported as it is:
// the same layout, field, bubbles with stage rings, trails over the last ten freezes, ladder, crossings, keys and
// replay. Only its data changed: it reads the published map from GET /api/rotation/atlas (built once per new daily
// input on the server, never in the browser or per request) instead of the prototype's built-in demo generator.
//   x = R, supported H40 expected-loss episode resilience; y = L, continuous H20 robust peer-relative score.
//   Colours and rings use the gate states (L+ / R+), never the sign of a score. Sector points are medians of
//   eligible stocks, each axis over its own known stocks, with L-known, R-known and paired counts shown.
//   Every freeze is reconstructed from the stored daily data with the reference assumed; none is shown as a
//   decision recorded at the time.
// The Evidence view keeps the approved layout for what has a verified source on main: each stock's gate
// evidence across the ten freezes. Minute replay, swing and intraday policy states, fills, the ledger and the
// scorecard have no producer on main, so their places say unavailable. Nothing invented is ever shown.
//
// Data: one GET when the tab is opened (no polling). Until a map is published the tab says so.
// Rollback: core.js ATLAS_ENABLED = false hides the tab ('#atlas' then lands on Rotation); config/atlas.json
// producer_enabled = false stops the producer. Nothing else in the dashboard depends on this file.
import { state, api } from './core.js';
import { pulseInfo } from './util.js';
import { Q, QSUB, QORD, WK, model, ticks, trailSegments, placeLabels, freezeDayKey, frozenCardHref } from './atlas-model.js';
import { createFollower, mapKey } from './atlas-poll.js';

const NS = 'http://www.w3.org/2000/svg';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const f2 = v => v == null ? '?' : (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(2);
const COL = { lead: 'var(--lead)', emer: 'var(--emer)', frag: 'var(--frag)', none: 'var(--none)' };
const BG = { lead: 'var(--lead-bg)', emer: 'var(--emer-bg)', frag: 'var(--frag-bg)', none: 'var(--none-bg)' };
const em = q => `<em class="e-${q}">${Q[q]}</em>`;

let ROOT = null, M = null, KEY = '', ERR = null, BOUND = false;
const rot = { i: 0, mode: 'sectors', sec: null, sym: null, hl: null, play: null, view: 'rot' };
const $ = s => ROOT.querySelector(s);
const $$ = s => ROOT.querySelectorAll(s);

// ---------------------------------------------------------------- shell (the approved markup)
const SHELL = `
<header class="top">
 <nav class="views" role="tablist" aria-label="Views">
  <button role="tab" id="tRot" aria-selected="true" aria-controls="vRot" data-view="rot">Rotation <kbd>R</kbd></button>
  <button role="tab" id="tEv" aria-selected="false" aria-controls="vEv" data-view="ev">Evidence <kbd>E</kbd></button>
 </nav>
 <div class="r"><span class="demo" id="prov">Daily map · reconstructed · no orders</span><button class="kbtn" id="keysBtn" aria-haspopup="dialog">Keys <kbd style="background:none;border-color:#3a4252;color:inherit">?</kbd></button></div>
</header>
<div id="state" class="rot" hidden></div>
<section id="vRot" role="tabpanel" aria-labelledby="tRot" class="rot">
 <div class="rhead"><h1 id="rTitle">Sector rotation</h1><div class="rmeta" id="rMeta"></div></div>
 <div class="rgrid">
  <div class="fwrap" id="fwrap">
   <div class="fbar">
    <div class="seg" role="group" aria-label="What the map shows"><button data-mode="sectors" aria-pressed="true">Sectors</button><button data-mode="stocks" aria-pressed="false">All stocks</button></div>
    <span class="crumb" id="crumb"></span>
    <div class="fz" aria-label="Daily freeze"><button class="stp" id="fzPrev" aria-label="Previous freeze">‹</button><div class="fzd" id="fzd"></div><button class="stp" id="fzNext" aria-label="Next freeze">›</button><button class="stp" id="fzPlay" aria-label="Replay the last ten freezes">▶</button><span class="fzl" id="fzl"></span></div>
    <span class="finfo" id="fInfo"></span>
    <button class="fx" id="fExpand" type="button" aria-haspopup="dialog" aria-controls="radarDlg" aria-expanded="false" aria-label="Expand the map" title="Expand the map"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5 9 7M2.5 13.5 7 9"/></svg></button>
   </div>
   <svg class="field" id="field" role="group" aria-label="Resilience against peer strength"></svg>
   <div class="tip" id="tip" role="status"></div>
  </div>
  <aside class="side stagep">
   <section><div class="sh"><h2>Sectors by stage</h2><span class="s" id="ladS">last 10 freezes</span><span class="finfo" id="ladInfo"></span></div><div class="ribh" aria-hidden="true"><span id="ribd"></span><span id="ribx">5-day drift</span></div><div class="lad" id="ladder"></div></section>
  </aside>
 </div>
 <div class="rlow">
  <section id="pickSec"><div id="pick"></div></section>
  <section id="crossSec"><div class="sh"><h2 id="crossT">Crossed this week</h2><span class="s" id="crossS"></span></div><div class="cx" id="cross"></div></section>
 </div>
</section>
<section id="vEv" role="tabpanel" aria-labelledby="tEv" hidden>
<section class="bar" aria-label="Replay clock">
 <div class="asof"><div class="lbl">As received by</div><div class="clk"><strong id="clk"></strong><span id="clkd"></span></div></div>
 <div class="track"><div class="days" id="days"></div><div class="rail" id="rail" title="Minute replay unavailable: no verified minute record contract on main"><div class="ln"></div><div class="past" id="past"></div><div id="ticks"></div><input type="range" id="slider" aria-label="Replay time (unavailable)" min="0" max="0" step="1" disabled aria-disabled="true"><div class="knob" id="knob"></div></div><div class="hours" id="hours" aria-hidden="true"></div></div>
 <div class="ctl"><button id="evPrev" aria-label="Previous freeze" title="Previous freeze ([)">⟨⟨</button><button id="b5" aria-label="Back 5 minutes (unavailable)" title="Minute replay unavailable: no verified minute record contract on main" disabled>−5m</button><button id="f5" aria-label="Forward 5 minutes (unavailable)" title="Minute replay unavailable: no verified minute record contract on main" disabled>+5m</button><button id="evNext" aria-label="Next freeze" title="Next freeze (])">⟩⟩</button><button id="evLatest" class="latest" title="Latest (L)">Latest</button></div>
 <div class="sub" id="sub"></div>
</section>
<main class="shell">
 <section class="changed" id="changed" aria-live="polite"></section>
 <div class="secs" id="secs" aria-label="Sectors at this freeze"></div>
 <div class="desk">
  <section class="panel tapep" aria-label="Stocks">
   <div class="filters" id="filters"><button class="pill on" data-f="all">All</button><button class="pill" data-f="changed" disabled aria-disabled="true" title="Unavailable: no session record store on main">Changed · 30 min</button><button class="pill" data-f="union">Union</button><button class="pill" data-f="cohort">Intraday cohort</button><button class="pill" data-f="evidence">Evidence gaps</button><div class="search"><label class="sr" for="atlasQ">Search stocks</label><input id="atlasQ" type="search" placeholder="Search  /" autocomplete="off"></div></div>
   <div class="scope" id="scope"></div>
   <div class="tw"><table class="tape"><thead><tr><th style="width:15%">Stock</th><th style="width:21%">Discovery</th><th style="width:22%">Swing</th><th style="width:22%">Intraday long</th><th style="width:20%">Short (diagnostic)</th></tr></thead><tbody id="rows"></tbody></table></div>
   <div class="legend"><span class="g pass">qualified</span><span class="g wait">waiting</span><span class="g open">open</span><span class="g done">closed</span><span class="g fail">rejected</span><span class="g exp">expired</span><span class="g miss">missed</span><span class="g unk">unknown</span><span class="g unres">unresolved</span><span class="g na">unavailable</span></div>
  </section>
  <aside class="panel insp" id="insp" aria-label="Stock inspector"></aside>
 </div>
 <section class="panel record" aria-label="Forward record"><div class="rtabs" role="tablist" id="rtabs"><button data-r="tape" class="on">Session</button><button data-r="ledger">Ledger</button><button data-r="score">Scorecard</button><button data-r="contract">Open contract items</button><button data-r="about">Sources</button></div><div class="rbody" id="rbody"></div></section>
</main>
</section>
<footer id="afoot" hidden></footer>
<dialog id="keys" class="atlas-dlg" aria-labelledby="keysT"><div class="dh"><strong id="keysT">Keys</strong><button id="keysX">Close</button></div><div class="db">
<h4>Anywhere on Atlas</h4><table><tr><td><kbd>R</kbd> <kbd>E</kbd></td><td>Rotation or Evidence</td></tr><tr><td><kbd>?</kbd></td><td>This list</td></tr></table>
<h4>Rotation</h4><table><tr><td><kbd>←</kbd> <kbd>→</kbd></td><td>Previous or next freeze</td></tr><tr><td><kbd>Tab</kbd> then <kbd>Enter</kbd></td><td>Open a sector or pick a stock</td></tr><tr><td><kbd>S</kbd></td><td>Sectors or all stocks</td></tr><tr><td><kbd>Esc</kbd></td><td>Back to sectors</td></tr><tr><td><kbd>O</kbd></td><td>Open the picked stock in Evidence</td></tr><tr><td><kbd>P</kbd></td><td>Replay the last ten freezes</td></tr></table>
<h4>Evidence</h4><table><tr><td><kbd>←</kbd> <kbd>→</kbd> or <kbd>[</kbd> <kbd>]</kbd></td><td>Previous or next freeze (minute steps are unavailable)</td></tr><tr><td><kbd>L</kbd></td><td>Latest freeze</td></tr><tr><td><kbd>J</kbd> <kbd>K</kbd></td><td>Next or previous stock</td></tr><tr><td><kbd>1</kbd> to <kbd>4</kbd></td><td>Discovery, Swing, Intraday, Record</td></tr><tr><td><kbd>/</kbd></td><td>Search</td></tr></table>
</div></dialog>
<dialog id="radarDlg" class="atlas-dlg radar-dlg" aria-labelledby="radarT"><div class="dh"><strong id="radarT">Resilience against peer strength</strong><button id="radarX" type="button" aria-label="Close the expanded map">Close</button></div><div class="rdb" id="radarBody"></div></dialog>`;

// ---------------------------------------------------------------- field geometry
let W = 900, H = 760; const MG = { l: 46, r: 14, t: 14, b: 38 };
const dom = () => M.range(rot.mode, rot.sec);
const clamp = (v, d) => Math.max(-d, Math.min(d, v));
const sx = v => { const d = dom().x; return MG.l + (clamp(v, d) + d) / (2 * d) * (W - MG.l - MG.r); };
const sy = v => { const d = dom().y; return MG.t + (d - clamp(v, d)) / (2 * d) * (H - MG.t - MG.b); };

function staticLayer() {
  const x0 = sx(0), y0 = sy(0), xl = MG.l, xr = W - MG.r, yt = MG.t, yb = H - MG.b, d = dom();
  let g = `<rect x="${x0}" y="${yt}" width="${xr - x0}" height="${y0 - yt}" class="qf" style="fill:${BG.lead}"/><rect x="${x0}" y="${y0}" width="${xr - x0}" height="${yb - y0}" class="qf" style="fill:${BG.emer}"/><rect x="${xl}" y="${yt}" width="${x0 - xl}" height="${y0 - yt}" class="qf" style="fill:${BG.frag}"/><rect x="${xl}" y="${y0}" width="${x0 - xl}" height="${yb - y0}" class="qf" style="fill:${BG.none}"/>`;
  const tx = ticks(d.x), ty = ticks(d.y), tf = (v, k) => (v > 0 ? '+' : '−') + Math.abs(v).toFixed(k);
  for (const r of tx.values) g += `<line class="gr" x1="${sx(r)}" x2="${sx(r)}" y1="${yt}" y2="${yb}"/><text class="tk" x="${sx(r)}" y="${yb + 13}" text-anchor="middle">${tf(r, tx.dec)}</text>`;
  for (const r of ty.values) g += `<line class="gr" y1="${sy(r)}" y2="${sy(r)}" x1="${xl}" x2="${xr}"/><text class="tk" x="${xl - 6}" y="${sy(r) + 3}" text-anchor="end">${tf(r, ty.dec)}</text>`;
  g += `<line class="ax" x1="${x0}" x2="${x0}" y1="${yt}" y2="${yb}"/><line class="ax" y1="${y0}" y2="${y0}" x1="${xl}" x2="${xr}"/>`;
  const lab = (q, x, y, anc) => `<text class="ql" x="${x}" y="${y}" text-anchor="${anc}" style="fill:${COL[q]}">${Q[q]}</text><text class="qs" x="${x}" y="${y + 14}" text-anchor="${anc}">${QSUB[q]}</text>`;
  g += lab('lead', xr - 10, yt + 18, 'end') + lab('frag', xl + 10, yt + 18, 'start') + lab('emer', xr - 10, yb - 24, 'end') + lab('none', xl + 10, yb - 24, 'start');
  g += `<text class="axl" x="${xr}" y="${H - 6}" text-anchor="end">Resilience (R, H40) →</text><text class="axl" transform="translate(12,${yt}) rotate(-90)" text-anchor="end">Peer strength (L, H20) →</text>`;
  return g;
}

// ---------------------------------------------------------------- points
function trailOf(get, i) { const a = []; for (let k = Math.max(M.FW0, i - 9); k <= i; k++) { const p = get(k); if (p && p.L != null && p.R != null) a.push([sx(p.R), sy(p.L), k]); } return a; }
function poolAt(i) { return M.SYMS.filter(s => M.elig(s, i) && (!rot.sec || M.secOf(s, i) === rot.sec)); }
function items() {
  const i = rot.i, out = [];
  if (rot.mode === 'sectors' && !rot.sec) {
    for (const s of M.SECTORS) { const p = M.sp(s.id, i); if (!p || p.L == null || p.R == null) continue;
      out.push({ k: 's:' + s.id, kind: 'sec', id: s.id, name: s.name, label: s.short, p, trail: trailOf(k => M.sp(s.id, k), i) }); }
    return out;
  }
  for (const sym of poolAt(i)) { const p = M.stk(sym, i); if (!p || p.q === null) continue; const cx = M.crossOf(sym, i);
    out.push({ k: 'k:' + sym, kind: 'stk', id: sym, name: sym, sec: M.secOf(sym, i), p, crossed: cx ? cx.a : null, ck: cx ? cx.k : null,
               trail: rot.sym === sym || rot.hl === sym ? trailOf(k => M.stk(sym, k), i) : null }); }
  return out;
}
function unplotted() {
  const i = rot.i;
  if (rot.mode === 'sectors' && !rot.sec) return M.SECTORS.filter(s => { const p = M.sp(s.id, i); return p && p.elig && (p.L == null || p.R == null); })
    .map(s => ({ sec: s.id, name: s.name, why: M.secWhy(M.sp(s.id, i)) }));
  return M.SYMS.filter(s => M.cell(s, i) && (!rot.sec || M.secOf(s, i) === rot.sec)).map(s => ({ sym: s, why: M.whyNot(s, i) })).filter(u => u.why);
}
function donut(mix, r) {
  const tot = Object.values(mix).reduce((a, b) => a + b, 0); if (!tot) return ''; let a0 = -Math.PI / 2, s = '';
  for (const q of ['lead', 'emer', 'frag', 'none', 'unk']) { const n = mix[q]; if (!n) continue; const a1 = a0 + n / tot * Math.PI * 2 - (tot > 1 ? 0.06 : 0);
    const big = a1 - a0 > Math.PI ? 1 : 0; const p = (a) => `${(r * Math.cos(a)).toFixed(2)},${(r * Math.sin(a)).toFixed(2)}`;
    s += n === tot ? `<circle r="${r}" fill="none" stroke="${q === 'unk' ? 'var(--faint)' : COL[q]}" stroke-width="4"/>` : `<path d="M${p(a0)} A${r},${r} 0 ${big} 1 ${p(a1)}" fill="none" stroke="${q === 'unk' ? 'var(--faint)' : COL[q]}" stroke-width="4" ${q === 'unk' ? 'stroke-dasharray="2 2"' : ''}/>`;
    a0 = a1 + (tot > 1 ? 0.06 : 0); }
  return s;
}
function trailPath(tr, q, strong) {
  if (tr.length < 2) return ''; const n = tr.length, k0 = tr[0][2], span = Math.max(1, tr[n - 1][2] - k0); let s = '';
  for (const [p1, c1, c2, p2] of trailSegments(tr)) { const f = (p2[2] - k0) / span, o = (0.12 + 0.78 * f) * (strong ? 1 : 0.7);
    s += `<path d="M${p1[0].toFixed(1)},${p1[1].toFixed(1)} C${c1[0].toFixed(1)},${c1[1].toFixed(1)} ${c2[0].toFixed(1)},${c2[1].toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)}" class="trail" style="stroke:${COL[q] || 'var(--faint)'};opacity:${o.toFixed(2)};stroke-width:${(1.2 + 1.6 * f).toFixed(1)}"/>`; }
  s += tr.slice(0, -1).map((p, j) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="${j === 0 ? 2.4 : 1.9}" style="fill:${COL[q] || 'var(--faint)'};opacity:${(0.25 + 0.6 * (p[2] - k0) / span).toFixed(2)}"><title>${M.dl(p[2])}</title></circle>`).join('');
  return s;
}

const svg = () => $('#field');
let LAYER = null;
function ensureLayers() {
  const f = svg(); if (LAYER && LAYER.root === f.firstChild) return;
  f.innerHTML = `<defs><marker id="cyA" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10" fill="none" stroke="var(--faint)"/></marker></defs><g id="fStatic"></g><g id="fGhost"></g><g id="fTrails"></g><g id="fPts"></g><g id="fLbl"></g>`;
  LAYER = { root: f.firstChild, st: f.querySelector('#fStatic'), gh: f.querySelector('#fGhost'), tr: f.querySelector('#fTrails'), pts: f.querySelector('#fPts'), lb: f.querySelector('#fLbl'), nodes: new Map(), key: '' };
}
function measure() { const f = svg(); const w = f.clientWidth || f.getBoundingClientRect?.().width || 0, h = f.clientHeight || 0; W = w > 50 ? w : 900; H = h > 50 ? h : Math.round(W / 1.18); f.setAttribute('viewBox', `0 0 ${W} ${H}`); }

let LAST_LABELS = null; const TW = new Map();
/** Measured boxes of the quadrant names and subtitles: labels are placed around them as fixed obstacles. */
function staticBoxes() {
  const out = [];
  for (const t of LAYER.st.querySelectorAll('text.ql, text.qs')) { try { const b = t.getBBox(); if (b.width > 0) out.push([b.x - 2, b.y - 1, b.x + b.width + 2, b.y + b.height + 1]); } catch (x) { /* not laid out */ } }
  return out;
}
/** Rendered width of a label in the field's own font (cached); an estimate only until the field is laid out. */
function textWidth(str, big) {
  const key = (big ? 'b|' : 's|') + str; if (TW.has(key)) return TW.get(key);
  let w = 0;
  try { const t = document.createElementNS(NS, 'text'); t.setAttribute('class', big ? 'lbl' : 'lbl s'); t.setAttribute('visibility', 'hidden'); t.textContent = str; LAYER.lb.appendChild(t); w = t.getComputedTextLength(); t.remove(); } catch (x) { w = 0; }
  if (!(w > 0)) return str.length * (big ? 7.6 : 6.6);
  TW.set(key, w); return w;
}
/** The point a pointer event means: its label, else the nearest point centre within that point's reach, so a point
 *  drawn on top never takes a click aimed at the centre of another. */
function fieldTarget(e) {
  const lb = e.target.closest && e.target.closest('[data-lk]'); if (lb) return LAYER.nodes.get(lb.dataset.lk) || null;
  if (!e.target.closest || !e.target.closest('#field')) return null;
  const r = svg().getBoundingClientRect(); if (!r.width) return e.target.closest('.pt');
  const x = (e.clientX - r.left) * W / r.width, y = (e.clientY - r.top) * H / r.height;
  let best = null, bd = Infinity;
  for (const n of LAYER.nodes.values()) { const reach = n.dataset.kind === 'sec' ? 22 : rot.sec ? 13 : 11.5;
    const dd = Math.hypot(+n.dataset.x - x, +n.dataset.y - y); if (dd <= reach && dd < bd) { bd = dd; best = n; } }
  return best;
}
function drawField() {
  ensureLayers(); measure();
  const d = dom(), key = W + 'x' + H + ':' + d.x + ':' + d.y; if (LAYER.key !== key) { LAYER.st.innerHTML = staticLayer(); LAYER.key = key; LAYER.fixed = staticBoxes(); }
  const its = items(), seen = new Set(), sel = rot.mode === 'sectors' && !rot.sec ? null : rot.sym;
  const focusId = rot.hl;
  LAYER.gh.innerHTML = rot.sec ? (() => { const p = M.sp(rot.sec, rot.i); if (!p || p.L == null || p.R == null) return ''; const tr = trailOf(k => M.sp(rot.sec, k), rot.i);
    return trailPath(tr, p.q, false).replace(/class="trail"/g, 'class="trail" stroke-dasharray="3 3"') + `<circle cx="${sx(p.R)}" cy="${sy(p.L)}" r="11" fill="none" stroke="${COL[p.q]}" stroke-width="2" stroke-dasharray="3 2"/><text class="lbl s" x="${sx(p.R) + 15}" y="${sy(p.L) + 4}" style="fill:var(--muted)">${esc(M.SECN[rot.sec])} median</text>`; })() : '';
  LAYER.tr.innerHTML = its.filter(it => it.trail).map(it => trailPath(it.trail, it.p.q, it.kind === 'sec' ? (!focusId || focusId === it.id) : true)).join('');
  for (const it of its) { seen.add(it.k); let n = LAYER.nodes.get(it.k);
    if (!n) { n = document.createElementNS(NS, 'g'); n.setAttribute('class', 'pt'); n.setAttribute('tabindex', '0'); n.setAttribute('role', 'button'); n.dataset.k = it.k; n.dataset.kind = it.kind; n.dataset.id = it.id; LAYER.pts.appendChild(n); LAYER.nodes.set(it.k, n);
      n.style.transform = `translate(${sx(it.p.R)}px,${sy(it.p.L)}px)`; }
    const x = sx(it.p.R), y = sy(it.p.L); n.style.transform = `translate(${x}px,${y}px)`; n.dataset.x = x; n.dataset.y = y;
    if (it.kind === 'sec') { const r = 15; const isHl = !focusId || focusId === it.id;
      n.innerHTML = `<circle class="hit" r="${r + 7}" fill="transparent"/>${donut(it.p.mix, r + 2)}<circle r="${r - 3}" style="fill:${COL[it.p.q]}"/><text text-anchor="middle" y="4" style="font:700 10px var(--sans);fill:#fff">${it.p.elig}</text>`;
      n.classList.toggle('dim', !isHl);
      n.setAttribute('aria-label', `${it.name}: ${Q[it.p.q]} since ${M.dl(M.secSince(it.id, rot.i))}. Resilience ${f2(it.p.R)}, peer strength ${f2(it.p.L)}. Open its stocks.`); }
    else { const isSel = sel === it.id, inHl = !focusId || focusId === it.id || focusId === it.sec; const r = rot.sec ? 7 : 5.5;
      n.innerHTML = `<circle class="hit" r="${r + 6}" fill="transparent"/>${it.crossed ? `<circle r="${r + 4}" fill="none" stroke="${COL[it.p.q]}" stroke-width="1.5"/>` : ''}<circle r="${r}" style="fill:${COL[it.p.q]}" stroke="var(--bg)" stroke-width="1.2"/>${isSel ? `<circle r="${r + 6.5}" fill="none" stroke="var(--ink)" stroke-width="2.5"/>` : ''}`;
      n.classList.toggle('dim', !inHl && !isSel);
      n.setAttribute('aria-label', `${it.name}, ${M.SECN[it.sec] || 'no sector'}: ${Q[it.p.q]}${it.crossed ? `, crossed from ${Q[it.crossed]} on ${M.dl(it.ck)}` : ''}. Resilience ${f2(it.p.R)}, peer strength ${f2(it.p.L)}.`); }
    n.setAttribute('aria-pressed', String(sel === it.id || rot.sec === it.id)); }
  for (const [k, n] of LAYER.nodes) if (!seen.has(k)) { n.remove(); LAYER.nodes.delete(k); }
  // labels: measured, placed beside their own point or further out with a leader; points and scales never move
  const pri = it => it.kind === 'sec' ? 0 : it.id === sel ? 1 : it.id === focusId ? 2 : it.crossed ? 3 : 4 + 1 / (1 + Math.abs(it.p.L / d.y) + Math.abs(it.p.R / d.x));
  const want = [...its].sort((a, b) => pri(a) - pri(b));
  const rad = it => it.kind === 'sec' ? 17 : it.id === sel ? 12 : rot.sec ? 8 : 6;
  const obstacles = [...(LAYER.fixed || []), ...its.map(it => { const x = sx(it.p.R), y = sy(it.p.L), r = rad(it); return [x - r, y - r, x + r, y + r]; })];
  const lab = it => it.label || it.name;
  const res = placeLabels(want.map(it => { const big = it.kind === 'sec'; return { id: it.k, x: sx(it.p.R), y: sy(it.p.L), r: rad(it),
    w: textWidth(lab(it), big) + 4, h: big ? 15 : 13, must: big || it.id === sel || !!rot.sec }; }), [MG.l, MG.t, W - MG.r, H - MG.b], obstacles);
  LAST_LABELS = res;
  const byK = new Map(its.map(it => [it.k, it]));
  const out = res.placed.map(pl => { const it = byK.get(pl.id), big = it.kind === 'sec';
    const dim = focusId && focusId !== it.id && focusId !== it.sec && it.id !== sel;
    return `${pl.leader ? `<line class="ldr${dim ? ' dim' : ''}" x1="${pl.leader[0].toFixed(1)}" y1="${pl.leader[1].toFixed(1)}" x2="${pl.leader[2].toFixed(1)}" y2="${pl.leader[3].toFixed(1)}"/>` : ''}<text class="lbl ${big ? '' : 's'}${dim ? ' dim' : ''}" data-lk="${esc(it.k)}" x="${pl.x.toFixed(1)}" y="${pl.y.toFixed(1)}" text-anchor="start"><title>${esc(it.name)}</title>${esc(lab(it))}</text>`; });
  LAYER.lb.innerHTML = out.join('');
  svg().setAttribute('aria-label', rot.mode === 'sectors' && !rot.sec ? `${its.length} sectors on resilience against peer strength at the ${M.dl(rot.i)} freeze` : `${its.length} stocks${rot.sec ? ' in ' + M.SECN[rot.sec] : ''} on resilience against peer strength at the ${M.dl(rot.i)} freeze`);
}

// ---------------------------------------------------------------- side panels
function ribbon(get, i) { let s = ''; for (let k = i - 9; k <= i; k++) { const q = k >= M.FW0 ? get(k) : undefined; s += `<i class="${q === undefined ? '' : q ? 'b-' + q : 'b-unk'}${k === i ? ' cur' : ''}" title="${k >= M.FW0 ? M.dl(k) + ': ' + (q ? Q[q] : 'not plotted') : M.latestOnly ? 'Unavailable: ' + NA.earlier : 'before the published window'}"></i>`; } return `<div class="rib" aria-hidden="true">${s}</div>`; }
function mixBar(mix, tot) { return tot ? ['lead', 'emer', 'frag', 'none', 'unk'].filter(q => mix[q]).map(q => `<i class="b-${q}" style="width:${mix[q] / tot * 100}%" title="${mix[q]} ${q === 'unk' ? 'unknown' : Q[q]}"></i>`).join('') : ''; }
const cov = p => `L ${p.lk} · R ${p.rk} · paired ${p.pk} of ${p.elig}`;
/** 'since 4 Dec', or unavailable when the map has no earlier freeze (latest-only). */
const since = k => (k == null ? 'since: unavailable' : 'since ' + M.dl(k));
const COVT = 'Eligible stocks with known peer strength (L), with supported resilience (R), and with both. Each median uses its own axis’s known stocks.';
function renderLadder() {
  const i = rot.i; $('#ribd').textContent = M.latestOnly ? 'Ribbon: earlier unavailable, ' + M.dl(i) : 'Ribbon: ' + M.dl(Math.max(M.FW0, i - 9)) + ' to ' + M.dl(i);
  $('#ladS').textContent = M.latestOnly ? 'latest freeze only' : 'last 10 freezes'; $('#ribx').textContent = M.latestOnly ? '5-day drift: unavailable' : '5-day drift';
  const rows = M.SECTORS.map(s => ({ s, p: M.sp(s.id, i) })).filter(r => r.p)
    .sort((a, b) => (a.p.q ? QORD[a.p.q] : 9) - (b.p.q ? QORD[b.p.q] : 9) || ((b.p.L ?? 0) / dom().y + (b.p.R ?? 0) / dom().x) - ((a.p.L ?? 0) / dom().y + (a.p.R ?? 0) / dom().x));
  $('#ladder').innerHTML = rows.map(({ s, p }) => { const d = M.drift(p, M.sp(s.id, i - 5), M.P.ranges.sectors); const tot = p.elig;
    const stage = p.q ? `<small class="c-${p.q}">${Q[p.q]}</small>` : `<small class="c-none" title="${esc(M.secWhy(p))}">Not plotted</small>`;
    return `<button class="lr ${rot.sec === s.id ? 'on' : ''} ${rot.hl === s.id ? 'ax-hov' : ''}" data-rsec="${esc(s.id)}" aria-pressed="${rot.sec === s.id}" aria-label="${esc(s.name)}: ${p.q ? Q[p.q] + ' ' + since(M.secSince(s.id, i)) : 'not plotted, ' + esc(M.secWhy(p))}${d ? ', ' + d.txt : ''}. Show its stocks.">
     <span class="nm" title="${esc(s.name)}">${esc(s.short)}${stage}</span>${ribbon(k => M.sp(s.id, k)?.q ?? null, i)}<span class="dir">${d ? `<b>${d.g}</b>${d.txt}` : ''}</span>
     <span></span><span class="mb">${mixBar(p.mix, tot)}</span><span></span>
     <span class="rb"><span>${p.q ? since(M.secSince(s.id, i)) : esc(M.secWhy(p))}</span><span>${p.mix.lead} of ${tot} names in Leadership</span><span style="margin-left:auto" title="${COVT}">${cov(p)}</span></span></button>`; }).join('');
}
function renderCross() {
  // A latest-only release can never show a crossing, so the panel is hidden rather than left as an empty block, and the
  // row under the map goes too when nothing is picked (owner, 15 Dec 2026). The map's one notice says why.
  $('#crossSec').hidden = M.latestOnly; $('.rlow').hidden = $('#pickSec').hidden && M.latestOnly;
  if (M.latestOnly) { $('#cross').replaceChildren(); return; }
  const i = rot.i, list = [];
  for (const sym of poolAt(i)) { const c = M.crossOf(sym, i); if (c) list.push({ sym, sec: M.secOf(sym, i), ...c }); }
  list.sort((u, v) => v.k - u.k || QORD[u.b] - QORD[v.b] || (u.sym < v.sym ? -1 : 1));
  $('#crossT').textContent = 'Crossed this week';
  $('#crossS').textContent = `${M.latestOnly ? M.dl(i) + ' only' : `${M.dl(Math.max(M.FW0 + 1, i - WK + 1))} to ${M.dl(i)}`} · ${rot.sec ? M.SECN[rot.sec] : 'all sectors'}`;
  $('#cross').innerHTML = list.length ? list.map(c => `<button class="cr ${rot.sym === c.sym ? 'on' : ''}" data-rsym="${esc(c.sym)}"><b>${esc(c.sym)}</b><span class="ar"><span class="stg c-${c.a}">${Q[c.a]}</span><span class="muted">→</span><span class="stg c-${c.b}">${Q[c.b]}</span></span><span class="tag">${M.dl(c.k)}${rot.sec ? '' : ' · ' + esc(M.SECN[c.sec] || '')}</span></button>`).join('') : `<p class="empty">${noCross(i)}</p>`;
}
/** An empty crossings list: no change seen, or too little comparable history to see one. */
function noCross(i) {
  if (M.latestOnly) return `Unavailable: ${NA.earlier}, so no stage change can be seen.`;
  const pool = poolAt(i), n = M.comparable(pool.map(sym => k => M.stk(sym, k)?.q), i), where = rot.sec ? ' in ' + esc(M.SECN[rot.sec]) : '';
  if (!n) return `Not enough comparable history${where}: no stock has a known stage on two consecutive freezes in the last ${WK}.`;
  return `No stock changed stage in the last ${WK} freezes${where}${n < pool.length ? ` among the ${n} of ${pool.length} with a known stage on consecutive freezes` : ''}.`;
}
function renderPick() {
  const el = $('#pick'), i = rot.i; $('#pickSec').hidden = false;
  if (!rot.sym) {
    if (rot.sec) { const p = M.sp(rot.sec, i); const d = M.drift(p, M.sp(rot.sec, i - 5), M.P.ranges.sectors);
      el.innerHTML = `<div class="pk"><h3>${esc(M.SECN[rot.sec])} <small>${p.elig} eligible${p.inel ? ` · ${p.inel} ineligible` : ''}</small></h3><div class="sc2"><div><label>Stage</label><strong class="${p.q ? 'c-' + p.q : ''}">${p.q ? Q[p.q] : 'Not plotted'}</strong></div><div><label>Resilience</label><strong>${f2(p.R)}</strong></div><div><label>Rel. strength</label><strong>${f2(p.L)}</strong></div></div><div class="ps">${p.q ? `<div><span>Since</span><span>${M.latestOnly ? na(NA.earlier) : M.dl(M.secSince(rot.sec, i))}</span></div>` : `<div><span>Not plotted</span><span>${esc(M.secWhy(p))}</span></div>`}${d ? `<div><span>5-day drift</span><span>${d.g} ${d.txt}</span></div>` : ''}<div><span title="${COVT}">Coverage</span><span>${cov(p)}</span></div></div></div>`; return; }
    el.replaceChildren(); $('#pickSec').hidden = true; return; }
  const sym = rot.sym, p = M.stk(sym, i), c = M.cell(sym, i), unk = !p || p.q == null, cat = c ? M.category(c[8]) : null;
  el.innerHTML = `<div class="pk"><h3>${esc(sym)} <small>${esc(M.SECN[M.secOf(sym, i)] || 'no sector')}${p ? '' : ' · not eligible'}</small></h3>
   <div class="sc2"><div><label>Stage</label><strong class="${unk ? '' : 'c-' + p.q}">${unk ? 'Not plotted' : Q[p.q]}</strong></div><div><label>Resilience</label><strong>${p && p.R != null ? f2(p.R) : '?'}</strong></div><div><label>Rel. strength</label><strong>${p && p.L != null ? f2(p.L) : '?'}</strong></div></div>
   ${ribbon(k => M.stk(sym, k)?.q ?? null, i)}
   <div class="ps">${unk ? `<div><span>Not plotted</span><span>${esc(M.whyNot(sym, i) || '')}</span></div>` : `<div><span>Since</span><span>${M.latestOnly ? na(NA.earlier) : M.dl(M.stkSince(sym, i))}</span></div>`}<div><span>Discovery</span><span>${cat ? esc(cat) : '<span class="muted">unknown</span>'}</span></div>
   <div><span>Swing</span><span class="muted">No verified producer on main</span></div><div><span>Intraday</span><span class="muted">No verified producer on main</span></div></div>
   <button class="btn" data-open="${esc(sym)}">Open evidence <kbd style="background:none;border-color:currentColor;color:inherit;opacity:.7">O</kbd></button> ${cardButton(sym, i)}</div>`;
}
function freezeLine(i) {
  const eff = M.effectiveLabel(i), f = M.F[i];
  return `Freeze <b>${M.dl(i, true)}</b> · ${f.evidence}, reference ${esc(f.reference)}${eff ? ` · usable from ${eff}` : ''}`;
}
function renderHead() {
  const i = rot.i; $('#rTitle').innerHTML = M.headline(i, em);
  const { all, tot, lk, rk, pk } = M.totals(i);
  $('#rMeta').innerHTML = `<div>${freezeLine(i)}</div><div><b>${tot}</b> eligible stocks: ${['lead', 'emer', 'frag', 'none'].map(q => `<span class="c-${q}"><b class="c-${q}">${all[q]}</b> ${Q[q]}</span>`).join(' · ')}${all.unk ? ` · ${all.unk} unknown` : ''} <span class="muted" title="${COVT}">· L ${lk} · R ${rk} · paired ${pk}</span><div class="mix" aria-hidden="true">${mixBar(all, tot)}</div></div>`;
}
function renderBar() {
  const i = rot.i; $$('[data-mode]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === rot.mode && !(rot.mode === 'sectors' && rot.sec))));
  $('#crumb').innerHTML = rot.sec ? `<button data-back="1">All sectors</button> / <b style="color:var(--ink)">${esc(M.SECN[rot.sec])}</b> stocks` : '';
  let d = ''; for (let k = M.I0; k <= M.IN; k++) d += `<button data-fz="${k}" aria-label="${M.dl(k, true)} freeze" aria-current="${k === i}" title="${M.dl(k)}"><i></i></button>`;
  $('#fzd').innerHTML = d; $('#fzl').textContent = M.dl(i, true);
  $('#fzPrev').disabled = i <= M.I0; $('#fzNext').disabled = i >= M.IN; $('#fzPlay').textContent = rot.play ? '❚❚' : '▶'; $('#fzPlay').setAttribute('aria-label', rot.play ? 'Pause' : M.latestOnly ? 'Replay unavailable: ' + NA.earlier : 'Replay the last ten freezes');
  $('#fzPlay').disabled = M.latestOnly; $('#fzPlay').title = M.latestOnly ? 'Replay unavailable: ' + NA.earlier : '';
  renderMapAvailability();
}
// Availability belongs in the existing map note, not in a row below the radar (laptop release, 15 Dec 2026).
function renderMapAvailability() {
  const panel = $('#atlas-map-availability'); if (!panel) return;
  // what the latest-only release cannot show stays with the list (one concise notice, d701361)
  const gaps = M.latestOnly ? ['Latest freeze only: no trails or crossings'] : [];
  const omissions = unplotted(), list = document.createElement('ul');
  const rows = omissions.map(u => {
    const li = document.createElement('li'), button = document.createElement('button');
    button.type = 'button'; button.className = 'btnl'; button.dataset.atlasOmitted = u.sec || u.sym;
    button.textContent = u.sec ? u.name : u.sym;
    button.addEventListener('click', () => {
      closeOpenNote(ROOT);
      if (u.sec) drill(u.sec); else pickStock(u.sym);
      $('#fInfo button')?.focus();
    });
    li.append(button, document.createTextNode(' (' + u.why + ')'));
    return li;
  });
  list.append(...rows);
  const title = document.createElement('h4'); title.textContent = 'Not plotted';
  const notices = gaps.map(g => { const n = document.createElement('p'); n.textContent = g; return n; });
  panel.replaceChildren(...notices, ...(rows.length ? [title, list] : [])); panel.hidden = rows.length === 0 && notices.length === 0;
}
function renderFoot() {
  const P = M.P, s = P.source;
  const footer = $('#afoot'); footer.hidden = rot.view !== 'ev';
  footer.innerHTML = `<span>Model ${esc(P.model.version.slice(0, 12))} · gates ${esc(P.model.gates.commit.slice(0, 7))} · source ${esc(s.fingerprint.slice(0, 12))} (${esc(s.first)} to ${esc(s.last)}, ${s.sessions} sessions) · published ${esc(P.published_at || 'unknown')}</span>`;
  const source = $('#atlas-map-provenance'); if (source) source.textContent = footer.textContent;
}
function renderRot() { if (RADAR_HOME && !$('#radarDlg').open) restoreMap(false); renderHead(); renderBar(); drawField(); renderLadder(); renderPick(); renderCross(); fitLadder(); }
/** Sectors by stage shows every sector at once (owner brief 22, 23): no cap and no inner scroll. Kept as a hook so an
 *  older cap set by an earlier build is cleared. */
function fitLadder() { const lad = $('#ladder'); if (lad) lad.style.removeProperty('--lad-max'); }

// ---------------------------------------------------------------- tooltip
function showTip(n) {
  const kind = n.dataset.kind, id = n.dataset.id, i = rot.i; let h;
  if (kind === 'sec') { const p = M.sp(id, i); h = `<b>${esc(M.SECN[id])}</b> · ${Q[p.q]} since ${M.dl(M.secSince(id, i))}<br><span class="tm">Resilience ${f2(p.R)} · strength ${f2(p.L)} · ${p.mix.lead}/${p.elig} names in Leadership · ${cov(p)}</span>`; }
  else { const p = M.stk(id, i), cx = M.crossOf(id, i); h = `<b>${esc(id)}</b> · ${esc(M.SECN[M.secOf(id, i)] || '')}<br>${Q[p.q]} since ${M.dl(M.stkSince(id, i))}${cx ? ` (was ${Q[cx.a]})` : ''}<br><span class="tm">Resilience ${f2(p.R)} · strength ${f2(p.L)}</span>`; }
  const t = $('#tip'); t.innerHTML = h; const f = svg().getBoundingClientRect(), w = $('#fwrap').getBoundingClientRect(); const sc = f.width / W || 1;
  const x = f.left - w.left + (+n.dataset.x) * sc, y = f.top - w.top + (+n.dataset.y) * sc; t.style.left = Math.min(Math.max(0, x + 14), w.width - 250) + 'px'; t.style.top = Math.max(0, y - 54) + 'px'; t.classList.add('on');
}
function hideTip() { ROOT && $('#tip').classList.remove('on'); }

// ---------------------------------------------------------------- Evidence view
// The approved structure, filled only from the published map. Discovery comes from the gate states. Swing, intraday,
// short, session records, the ledger, the scorecard's path rows, notes and the minute chart have no verified producer
// or store on main, so each control shows why in place and stays disabled. Nothing is estimated.
const NA = {
  minute: 'no verified minute record contract on main',
  swing: 'no verified swing producer on main (P02 watch, trigger and entry are not produced)',
  intraday: 'no verified intraday producer on main (P04 opening range, clocks and baskets are not produced)',
  records: 'no append-only record store on main',
  notes: 'no note store on main',
  price: 'prices are not part of the Atlas map contract',
  earlier: 'this release shows only the latest completed EOD freeze',
};
const CONTRACT = [
  ['C1', 'Swing', 'Whether U and L (prior-5 high and low) include the discovery session.'],
  ['C2', 'Swing', 'The immediate next-open comparator’s exit is not restated in the register.'],
  ['C3', 'Swing', 'Whether a close below L before any trigger ends the breakout watch.'],
  ['C4', 'Intraday', 'Exact recross convention for the exit.'],
  ['C5', 'Intraday', 'Handling of a basket member with no bar at a decision clock.'],
  ['C6', 'Intraday', 'The register assigns no policy ID to the frozen intraday comparator.'],
  ['C7', 'Intraday', 'What happens if the +1 minute bar trades no volume.'],
  ['C8', 'Resilience', 'Resilience-only Breakout, Pullback and Reclaim thresholds (P03) are not frozen. The resilience-only reading admits nothing.'],
];
const ev = { sym: null, f: 'all', q: '', r: 'tape', tab: 'discovery', sheet: false, mine: false };
const na = (why, txt = 'unavailable') => `<span class="g na" title="Unavailable: ${esc(why)}">${esc(txt)}</span>`;
const naBox = why => `<p class="na-why">Unavailable: ${esc(why)}. Nothing is shown in its place.</p>`;
const vv = s => ({ pass: '<span class="v pass">PASS</span>', fail: '<span class="v fail">FAIL</span>', unknown: '<span class="v unk">?</span>', na: '<span class="v na">—</span>', info: '<span class="v info">INFO</span>' })[s];
const ck = (s, a, b) => `<div class="ck">${vv(s)}<div>${a}${b ? `<small>${b}</small>` : ''}</div></div>`;
const cn = id => { const c = CONTRACT.find(x => x[0] === id); return `<span class="cn" title="${esc(c[2])}">⚑ contract item ${id}</span>`; };
const yn = (b, unknown) => unknown ? 'unknown' : b ? 'pass' : 'fail';
/** Stock card for the freeze in view: opens the dashboard's card pinned to that freeze's own stored day (no follow,
 *  no later day). When that day is not stored the button says so and stays disabled; it never opens the latest day. */
function cardButton(sym, i) {
  const iso = M.dateOf(i), key = freezeDayKey(state.meta?.days, iso);
  return key ? `<button class="btnl" data-card="${esc(sym)}" data-fi="${i}" title="Stock card as of ${esc(M.dl(i))} (${esc(key)})">Stock card · ${esc(M.dl(i))} ↗</button>`
    : `<button class="btnl" disabled title="The dashboard has no stored day for ${esc(M.dl(i))}, so the stock card for this freeze is unavailable. It does not open a later day.">Stock card · ${esc(M.dl(i))} unavailable</button>`;
}
const nextSession = i => (i < M.N - 1 ? M.dl(i + 1) : 'the next session');
const sessionTitle = i => (i < M.N - 1 ? `Session ${M.dl(i + 1)}` : 'Next session');

function discCell(sym, i) {
  const x = M.disc(sym, i); if (!x) return na('no row at this freeze');
  if (!x.eligible) return `<span class="g none">Ineligible</span><div class="xs muted">${esc(x.lReason || x.rReason || 'not eligible today')}</div>`;
  const cls = x.union ? 'pass' : x.L === '?' || x.R === '?' ? 'unk' : 'none';
  const tags = [x.union ? '<span class="chip green">Union</span>' : '', x.freshUnion ? '<span class="chip blue">Fresh watch</span>' : '',
    x.freshRes ? '<span class="chip grey">Fresh R · reading</span>' : '', x.resUnproven ? '<span class="chip amber">R fresh unproven</span>' : ''].join(' ');
  return `<span class="g ${cls}">${esc(x.joint)}</span><div class="xs muted n">L${x.L} R${x.R} · ${M.dl(i)} freeze</div><div style="margin-top:3px;display:flex;gap:4px;flex-wrap:wrap">${tags}</div>`;
}
const pathCell = (k, why) => `<div class="a"><span class="k">${k}</span>${na(why)}</div>`;

function evRows() {
  const i = rot.i, q = ev.q.toLowerCase();
  return M.SYMS.filter(s => M.cell(s, i)).filter(s => {
    if (rot.sec && M.secOf(s, i) !== rot.sec) return false;
    if (q && !(s + ' ' + (M.SECN[M.secOf(s, i)] || '')).toLowerCase().includes(q)) return false;
    const x = M.disc(s, i);
    if (ev.f === 'union') return x.union;
    if (ev.f === 'cohort') return x.cohort;
    if (ev.f === 'evidence') return !x.eligible || x.L === '?' || x.R === '?';
    return true;
  });
}
function renderEvBar() {
  const i = rot.i, eff = M.effectiveLabel(i), f = M.F[i];
  $('#clk').textContent = M.dl(i, true); $('#clkd').textContent = eff ? `freeze · usable from ${eff}` : 'freeze';
  let d = ''; for (let k = M.I0; k <= M.IN; k++) d += `<button data-fz="${k}" class="${k === i ? 'on' : ''}" aria-pressed="${k === i}">${M.dl(k, true)}</button>`;
  $('#days').innerHTML = d + `<span class="mode">${i >= M.IN ? '<b>Latest</b>' : '<b>Review</b>'} · ${f.evidence === 'reconstructed' ? 'reconstructed' : esc(f.evidence)}, reference ${esc(f.reference)}</span>`;
  $('#ticks').innerHTML = ''; $('#past').style.width = '0'; $('#knob').hidden = true;
  $('#hours').innerHTML = `<span class="na">Minute replay unavailable: ${esc(NA.minute)}</span>`;
  $('#evPrev').disabled = i <= M.I0; $('#evNext').disabled = i >= M.IN; $('#evLatest').disabled = i >= M.IN;
  $('#sub').innerHTML = `<span>Daily context in force: <b>${M.dl(i)} freeze</b></span><span>Intraday decisions: <b>unavailable</b> (${esc(NA.intraday)})</span><span>Each freeze is reconstructed from stored daily data, not recorded at the time</span>`;
}
function renderEv() {
  const i = rot.i;
  renderEvBar();
  $('#changed').className = 'changed';
  $('#changed').innerHTML = `<div><div class="lbl">${M.latestOnly ? 'Latest freeze only' : 'Last five freezes'} · as of the ${M.dl(i, true)} freeze</div><h1>${M.headline(i, q => Q[q])}</h1></div>
   <ul aria-label="Recent records"><li class="muted xs">Session records unavailable: ${esc(NA.records)}</li><li class="muted xs">Intraday sector breadth unavailable: ${esc(NA.intraday)}</li></ul>`;
  $('#secs').innerHTML = M.SECTORS.map(s => { const p = M.sp(s.id, i); if (!p || !p.elig) return '';
    return `<button class="sec ${rot.sec === s.id ? 'on' : ''}" data-esec="${esc(s.id)}" aria-pressed="${rot.sec === s.id}"><div class="hd"><span class="nm" title="${esc(s.name)}"><span aria-hidden="true">${esc(s.short)}</span><span class="vh">${esc(s.name)}</span></span><span class="q ${p.q ? 'c-' + p.q : ''}">${p.q ? Q[p.q] : 'Not plotted'}</span></div>
     <div class="xs muted n" title="${COVT}">R ${f2(p.R)} · L ${f2(p.L)} · ${cov(p)}</div><div class="mix" aria-hidden="true">${mixBar(p.mix, p.elig)}</div>
     <div class="ibar na" aria-hidden="true" title="Intraday breadth unavailable"></div></button>`; }).join('');
  $$('#filters .pill').forEach(b => { b.classList.toggle('on', b.dataset.f === ev.f); b.setAttribute('aria-pressed', String(b.dataset.f === ev.f)); });
  const rows = evRows();
  if (!ev.sym || !rows.includes(ev.sym)) ev.sym = rot.sym && rows.includes(rot.sym) ? rot.sym : rows[0] || null;
  const fl = { union: 'Union', cohort: `R+ cohort for ${nextSession(i)}`, evidence: 'Evidence gaps' }[ev.f];
  $('#scope').innerHTML = `<span><b>${rows.length}</b> of ${M.SYMS.filter(s => M.cell(s, i)).length} stocks</span>${rot.sec ? `<span>Sector: <b>${esc(M.SECN[rot.sec])}</b> <button data-esec="">clear</button></span>` : ''}${fl ? `<span>Filter: <b>${esc(fl)}</b></span>` : ''}${ev.q ? `<span>Search: <b>${esc(ev.q)}</b></span>` : ''}<span style="margin-left:auto">by symbol</span>`;
  $('#rows').innerHTML = rows.map(s => `<tr class="${ev.sym === s ? 'sel' : ''}" aria-selected="${ev.sym === s}" data-esym="${esc(s)}"><td class="c0" data-l="Stock"><span class="tk">${esc(s)}<small>${esc(M.SECN[M.secOf(s, i)] || '')}</small></span></td>
     <td class="c1" data-l="Discovery">${discCell(s, i)}</td>
     <td class="c2" data-l="Swing · frozen union">${pathCell('Immediate', NA.swing)}${pathCell('Breakout', NA.swing)}</td>
     <td class="c3" data-l="Intraday long">${pathCell('Plain', NA.intraday)}${pathCell('Aligned', NA.intraday)}</td>
     <td class="c4" data-l="Short · diagnostic">${pathCell('Plain', NA.intraday)}${pathCell('Aligned', NA.intraday)}</td></tr>`).join('') || `<tr><td colspan="5" class="muted" style="padding:24px">No stocks match.</td></tr>`;
  renderInsp(); renderRecord();
}

function paneDiscovery(sym, i) {
  const x = M.disc(sym, i), lo = Math.max(M.FW0, i - 9), hist = [];
  for (let k = lo; k <= i; k++) hist.push(k);
  const dot = s => `<span class="${s === '+' ? 'p' : s === '-' ? 'm' : 'u'}">${s === '+' ? '+' : s === '-' ? '−' : '?'}</span>`;
  const at = k => M.disc(sym, k) || { L: '?', R: '?' };
  const pub = M.P.published_at ? String(M.P.published_at).slice(11, 16) : '';
  const lState = x.L === '+' ? 'positive' : x.L === '-' ? 'not positive' : 'unknown';
  const rState = x.R === '+' ? 'positive' : x.R === '-' ? 'not positive' : 'unknown';
  return `<div class="box ax-key"><h3>${esc(x.joint)} <span class="n muted">L${x.L} R${x.R}</span><span class="sp xs muted">${M.dl(i)} freeze${pub ? `, published ${esc(pub)}` : ''}</span></h3>
   <div class="checks">${ck(x.eligible ? (x.union ? 'pass' : x.L === '?' || x.R === '?' ? 'unknown' : 'fail') : 'fail', 'Legacy union', 'Eligible, L or R known positive')}
   ${ck(!x.union ? 'fail' : x.freshUnion ? 'pass' : x.prev && (x.prev.L === '+' || x.prev.R === '+') ? 'fail' : 'unknown', 'Fresh union watch', x.prev ? `Previous L${x.prev.L} R${x.prev.R}` : M.latestOnly ? 'Unavailable: ' + NA.earlier : 'No earlier freeze in the map')}
   ${ck(yn(x.cohort, x.eligible && x.R === '?'), `R+ pre-open cohort for ${nextSession(i)}`, x.R === '?' ? 'Unknown R does not qualify' : '')}</div></div>
  <div class="box diag"><h3>Resilience-only reading <span class="sp xs muted" title="Proposed. Admits nothing: P03 thresholds are not frozen.">proposed · admits nothing</span> ${cn('C8')}</h3>
   <div class="checks">${ck('na', 'Class', 'Unavailable: P03 thresholds are not frozen')}
   ${ck(x.freshRes ? 'pass' : x.resUnproven ? 'unknown' : 'fail', 'Fresh resilience', x.resUnproven ? (M.latestOnly && !x.prev ? 'Unavailable: ' + NA.earlier : 'Previous R unknown') : '')}</div>
   ${x.freshRes && !x.freshUnion && x.union ? '<p>Fresh on resilience, persistent on the union (L was already positive).</p>' : ''}</div>
  <div class="box"><h3>Last ten freezes${M.latestOnly ? ` <span class="sp">${na(NA.earlier)}</span>` : ''}</h3><div class="dots" style="grid-template-columns:22px repeat(${hist.length},1fr)"><b></b>${hist.map(k => `<b style="text-align:center">${M.dl(k).split(' ')[0]}</b>`).join('')}<b>L</b>${hist.map(k => dot(at(k).L)).join('')}<b>R</b>${hist.map(k => dot(at(k).R)).join('')}</div></div>
  <div class="box"><h3>Inputs at this freeze</h3><table class="mini"><tbody>
   <tr><td>Eligibility (Phase L1)</td><td>${x.eligible ? '<span class="st fresh">eligible</span>' : '<span class="st missing">not eligible</span>'}</td></tr>
   <tr><td>L · H20 robust peer-relative score</td><td>${x.Lv != null ? `<span class="n">${f2(x.Lv)}</span> · gate ${lState}` : `<span class="st missing">unknown</span>`}${x.lReason && x.L !== '+' ? ` <span class="xs muted">${esc(x.lReason)}</span>` : ''}</td></tr>
   <tr><td>R · H40 supported episode resilience</td><td>${x.Rv != null ? `<span class="n">${f2(x.Rv)}</span> · gate ${rState}` : x.rDiag != null ? `<span class="st stale" title="unsupported diagnostic, never plotted">unsupported (${f2(x.rDiag)})</span>` : `<span class="st missing">unknown</span>`}${x.rReason && x.R !== '+' ? ` <span class="xs muted">${esc(x.rReason)}</span>` : ''}</td></tr>
   <tr><td>Completed stress episodes</td><td class="n">${x.episodes ?? '<span class="st missing">unknown</span>'}</td></tr>
   <tr><td>Source freshness per input</td><td>${na('the map records one source fingerprint, not per-input freshness')}</td></tr></tbody></table>
   <p class="xs muted">Source ${esc(M.P.source.fingerprint.slice(0, 12))} · ${esc(M.P.source.first)} to ${esc(M.P.source.last)} · reconstructed with the current reference assumed.</p></div>`;
}
function paneSwing(sym, i) {
  const x = M.disc(sym, i);
  const kvs = ['U · prior-5 high', 'L · prior-5 low', 'D · median prior-20 range'].map(l => `<div><label>${l}</label><strong>${na(NA.swing, '—')}</strong></div>`).join('');
  return `<div class="box ax-key"><h3>Frozen union watch from the ${M.dl(i)} freeze <span class="sp xs muted">P02</span></h3>
   <p>${x.union && !x.prev && M.latestOnly ? `Fresh union watch unknown: ${esc(NA.earlier)}.` : x.freshUnion ? 'This stock is a fresh union watch at this freeze, so P02 would open a watch.' : `No fresh union watch: ${esc(x.joint)}${x.union ? ' · in union, not fresh' : ''}${x.freshRes ? ' · fresh resilience (admits nothing)' : ''}.`}</p>
   <div class="kv">${kvs}</div><p>${cn('C1')}</p>
   <table class="mini"><thead><tr><th>#</th><th>Session</th><th class="r">Close</th><th>Close &gt; U</th><th>Close &lt; L</th></tr></thead><tbody><tr><td colspan="5">${naBox(NA.swing)}</td></tr></tbody></table></div>
  <div class="box"><h3>Delayed breakout <span class="sp">${na(NA.swing)}</span></h3>
   <div class="checks">${ck('na', 'Trigger: close > U (strict)', 'Unavailable')}${ck('na', 'Entry: next open if 0 ≤ (open − U)/D ≤ 1', 'Unavailable')}${ck('info', 'Exit: close < L → next open, else close of day 5', '')}</div>
   <div class="rec" style="margin-top:8px">${naBox(NA.records)}</div><p>${cn('C3')}</p></div>
  <div class="box"><h3>Immediate next-open comparator <span class="sp">${na(NA.swing)}</span></h3><p>${cn('C2')}</p><div class="rec" style="margin-top:6px">${naBox(NA.records)}</div></div>`;
}
function paneIntraday(sym, i) {
  const x = M.disc(sym, i), d = nextSession(i);
  if (!x.cohort) return `<div class="box"><h3>Not in the R+ cohort for ${esc(d)}</h3><p>${M.dl(i)} freeze L${x.L} R${x.R}${x.R === '?' ? ' (unknown R does not qualify)' : ''}. No intraday path.</p></div>`;
  const block = side => ['plain', 'aligned'].map(vn => `<div class="box ${side < 0 ? 'diag' : vn === 'aligned' ? 'ax-key' : ''}"><h3>${side > 0 ? 'Long' : 'Short'} ${vn === 'aligned' ? 'peer-confirmed (aligned)' : 'plain breakout'}${side < 0 ? ' · diagnostic' : vn === 'plain' ? ' · comparator' : ''}<span class="sp">${na(NA.intraday)}</span></h3>
     <div class="strip" aria-label="Decision clocks (unavailable)" title="Unavailable: ${esc(NA.intraday)}"></div>
     <div class="checks">${ck('na', `Completed 5-minute close ${side > 0 ? '>' : '<'} opening-range ${side > 0 ? 'high' : 'low'}`, 'Unavailable')}
     ${vn === 'aligned' ? ck('na', `Stock ${side > 0 ? '>' : '<'} sector peer mean`, 'Unavailable') + ck('na', `Sector peer mean ${side > 0 ? '>' : '<'} other-sector mean`, 'Unavailable') : ''}
     ${ck('info', 'Exit: recross checks through 14:50, else the 14:55 decision with a 14:56 proxy (14:58 sensitivity)', '')}<div style="margin-left:60px">${cn('C4')}</div></div>
     ${vn === 'aligned' ? `<div style="margin-top:8px"><button class="btnl" disabled title="Unavailable: ${esc(NA.intraday)}">Show the 5 sector peers and 20 other-sector names</button> ${cn('C5')}</div>` : ''}</div>`).join('');
  return `<div class="box"><h3>${esc(sessionTitle(i))} <span class="sp xs muted">P04 frozen intraday comparator</span></h3>
   <p>In the R+ pre-open cohort from the ${M.dl(i)} freeze.</p>
   <div class="kv"><div><label>Opening range high</label><strong>${na(NA.intraday, '—')}</strong></div><div><label>Opening range low</label><strong>${na(NA.intraday, '—')}</strong></div><div><label>Decision clocks</label><strong>09:35–14:45</strong></div></div>
   <p class="xs muted">Range 09:15–09:29 · missing path = unresolved ${cn('C6')} ${cn('C7')}</p></div>
   ${block(1)}${block(-1)}`;
}
function paneRecord() {
  return `<div class="box"><h3>Append-only record <span class="sp xs muted">corrections are new records</span></h3></div>
   <div class="rec">${naBox(NA.records)}</div>
   <div class="box"><h3>Manual note <span class="sp xs muted">unavailable: ${esc(NA.notes)}</span></h3><label class="sr" for="nt">Note text</label><textarea id="nt" maxlength="400" disabled placeholder="Notes are unavailable: ${esc(NA.notes)}"></textarea><div style="margin-top:6px"><button class="btnl" id="addnote" disabled title="Unavailable: ${esc(NA.notes)}">Append note</button></div></div>`;
}
const TABS = [['discovery', 'Discovery'], ['swing', 'Swing'], ['intraday', 'Intraday'], ['record', 'Record']];
function renderInsp() {
  const el = $('#insp'), sym = ev.sym;
  if (!sym) { el.innerHTML = `<p class="empty">Pick a stock.</p>`; el.classList.remove('open'); return; }
  const i = rot.i, c = M.cell(sym, i);
  const pane = { discovery: paneDiscovery, swing: paneSwing, intraday: paneIntraday, record: paneRecord }[ev.tab](sym, i);
  const keep = el.scrollTop;
  el.innerHTML = `<div class="ih"><div class="row"><h2>${esc(sym)}</h2><span class="px" title="Unavailable: ${esc(NA.price)}">—</span></div><div class="meta"><span>${esc(M.SECN[M.secOf(sym, i)] || 'no sector')} · ${c && c[5] ? 'eligible' : 'not eligible'}</span><span>Price unavailable: ${esc(NA.price)}</span></div><div class="row" style="margin-top:6px"><span class="meta">As known at the ${M.dl(i, true)} freeze</span>${cardButton(sym, i)}<button class="close" id="shut" aria-label="Close inspector">Close</button></div></div>
   <div class="cw"><svg class="chart" viewBox="0 0 400 150" role="img" aria-label="Minute chart unavailable"><text x="12" y="70">Minute chart unavailable:</text><text x="12" y="88">${esc(NA.minute)}.</text></svg><div class="ckey"><span title="Unavailable"><i style="border-color:var(--faint)"></i>observed closes</span><span title="Unavailable"><i style="border-color:var(--faint);border-top-style:dashed"></i>opening range</span><span title="Unavailable"><i style="border-color:var(--faint);border-top-style:dashed"></i>swing U</span><label style="display:flex;gap:5px;align-items:center" title="Unavailable: ${esc(NA.minute)}"><input type="checkbox" id="hind" disabled> Show data that arrived later (H)</label></div></div>
   <div class="tabs" role="tablist">${TABS.map(([k, l], n) => `<button role="tab" data-itab="${k}" class="${ev.tab === k ? 'on' : ''}" aria-selected="${ev.tab === k}">${l}<kbd>${n + 1}</kbd></button>`).join('')}</div>
   <div class="pane" role="tabpanel">${pane}</div>`;
  el.classList.toggle('open', ev.sheet); el.scrollTop = keep;
}
function renderRecord() {
  $$('#rtabs button').forEach(b => { b.classList.toggle('on', b.dataset.r === ev.r); b.setAttribute('aria-selected', String(b.dataset.r === ev.r)); });
  const P = M.P, s = P.source, el = $('#rbody'), i = rot.i, row = (n, why) => `<tr><td colspan="${n}">${naBox(why)}</td></tr>`;
  if (ev.r === 'tape') {
    el.innerHTML = `<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:8px"><span class="sm muted">Session records · ${M.dl(i)}</span><label class="sm" style="margin-left:auto;display:flex;gap:6px;align-items:center" title="Unavailable: ${esc(NA.records)}"><input type="checkbox" id="mine" disabled> Only ${esc(ev.sym || 'this stock')}</label></div>
     <div class="scroll"><table class="led"><thead><tr><th>Received</th><th>Effective</th><th>Stock</th><th>Path</th><th>Record</th><th>Price kind</th></tr></thead><tbody>${row(6, NA.records)}</tbody></table></div>`;
  } else if (ev.r === 'ledger') {
    el.innerHTML = `<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:8px"><span class="chip grey" title="Unavailable: ${esc(NA.records)}">Hash chain unavailable</span><label class="sm" style="margin-left:auto;display:flex;gap:6px;align-items:center" title="Unavailable: ${esc(NA.records)}"><input type="checkbox" id="quiet" disabled> Include basket records</label></div>
     <div class="scroll"><table class="led"><thead><tr><th class="r">#</th><th>Received</th><th>Effective</th><th>Stock</th><th>Policy</th><th>Record</th><th class="r">Price</th><th>Hash</th></tr></thead><tbody>${row(8, NA.records)}</tbody></table></div>`;
  } else if (ev.r === 'score') {
    const syms = M.SYMS.filter(x => M.cell(x, i)), shortlist = syms.filter(x => M.disc(x, i).union).length;
    const fresh = syms.filter(x => M.disc(x, i).freshRes).length;
    const paths = [['Swing · immediate next open (frozen union)', NA.swing], ['Swing · delayed breakout (frozen union)', NA.swing], ['Intraday · long plain breakout (comparator)', NA.intraday], ['Intraday · long peer-confirmed (aligned)', NA.intraday], ['Short plain · diagnostic', NA.intraday], ['Short aligned · diagnostic', NA.intraday]];
    el.innerHTML = `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px"><span class="sm">Scope:</span><button class="pill" disabled title="Unavailable: ${esc(NA.records)}">All replay days to this moment</button><button class="pill" disabled title="Unavailable: ${esc(NA.records)}">${M.dl(i)} only (swing keeps all)</button></div>
     <div class="scroll"><table class="led sc"><thead><tr><th>Path</th><th class="r">Opportunities</th><th class="r">Closed</th><th class="r">Open or waiting</th><th class="r">Rejected</th><th class="r">Missed (no fill)</th><th class="r">Expired</th><th class="r">Unresolved</th><th class="r">Mean per closed trade (gross)</th><th class="r">Mean per opportunity</th></tr></thead><tbody>
     <tr><td>Discovery shortlist (legacy union, ${M.dl(i)} freeze)</td><td class="r big">${shortlist}</td><td colspan="8" class="muted">Shortlist, no P&amp;L</td></tr>
     <tr><td>Resilience-only reading (proposed)</td><td class="r big">0</td><td colspan="8" class="muted">${fresh} with fresh resilience, none admitted (P03 not frozen)</td></tr>
     ${paths.map(([l, why]) => `<tr><td>${l}</td><td colspan="9">${na(why)} <span class="xs muted">${esc(why)}</span></td></tr>`).join('')}</tbody></table></div>
     <p class="note">Path counts and returns need a forward record that does not exist on main. Nothing is counted or estimated in their place.</p>`;
  } else if (ev.r === 'contract') {
    el.innerHTML = `<div class="cgrid">${CONTRACT.map(([id, where, text]) => `<div class="box"><h3><span class="cn">⚑ ${id}</span> ${where}</h3><p>${esc(text)}</p></div>`).join('')}</div>`;
  } else {
    el.innerHTML = `<div class="cgrid"><div class="box"><h3>Map source</h3><p>Model ${esc(P.model.version)}<br>Gates: rulebook ${esc(P.model.gates.commit)}<br>Source fingerprint ${esc(s.fingerprint)}<br>${esc(s.procedure)}, ${s.sessions} sessions, ${esc(s.first)} to ${esc(s.last)}<br>Published ${esc(P.published_at || 'unknown')}</p></div>
     <div class="box"><h3>What a freeze is</h3><p>Each freeze is rebuilt from the stored daily data with today’s reference assumed for earlier dates. It is not a decision recorded at the time, and it may first be used at the next open shown beside it.</p></div>
     <div class="box"><h3>Not produced on main</h3><p>Swing, intraday and short paths, session records, the ledger, notes, prices and minute bars. Each shows its reason in place.</p></div></div>`;
  }
}

// ---------------------------------------------------------------- actions
function setI(i) { rot.i = Math.max(M.I0, Math.min(M.IN, i)); paint(); }
function drill(id) { rot.sec = id; rot.hl = null; if (rot.sym && M.secOf(rot.sym, rot.i) !== id) rot.sym = null; paint(); }
function back() { rot.sec = null; rot.sym = null; rot.hl = null; rot.mode = 'sectors'; paint(); }
function pickStock(sym) { if (!M.cell(sym, rot.i)) return; if (rot.mode === 'sectors' && !rot.sec) rot.sec = M.secOf(sym, rot.i); rot.sym = sym; paint(); }
function stopPlay() { if (rot.play) { clearInterval(rot.play); rot.play = null; ROOT && renderBar(); } }
function togglePlay() { if (rot.play) return stopPlay(); if (M.latestOnly) return; rot.i = rot.i >= M.IN ? M.I0 : rot.i; rot.play = setInterval(() => { if (!ROOT?.isConnected || rot.i >= M.IN) return stopPlay(); setI(rot.i + 1); }, matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches ? 900 : 650); renderRot(); }
function setView(v) { rot.view = v; const r = v === 'rot'; $('#vRot').hidden = !r; $('#vEv').hidden = r; $('#afoot').hidden = r; $('#tRot').setAttribute('aria-selected', String(r)); $('#tEv').setAttribute('aria-selected', String(!r)); if (!r) { stopPlay(); hideTip(); if ($('#radarDlg').open) $('#radarDlg').close(); } paint(); }   // E or O inside the expanded map: Evidence never opens under it
function openEvidence(sym) { ev.sym = sym; setView('ev'); try { window.scrollTo(0, 0); } catch (x) { /* ignore */ } }
function paint() { if (!M) return; if (rot.view === 'rot') renderRot(); else renderEv(); }
const live = () => !!ROOT && ROOT.isConnected && state.tab === 'atlas' && !!M;   // keys and resize act only on a shown map
// An open (i) note owns Esc: close it and give focus back to its button. The view (sector, stock, freeze) is left alone.
function closeOpenNote(root) {
  let pop = null; try { pop = root.querySelector('.pulse-info-pop:popover-open'); } catch (x) { return false; }   // no :popover-open, no native popover
  if (!pop) return false;
  pop.hidePopover();
  const b = root.querySelector('[popovertarget="' + pop.id + '"]'); if (b) b.focus();
  return true;
}

/* The map's own notes, on demand (owner brief 17): what the axes, bubbles and trails mean, and where the data comes from. */
function mapNotes() {
  $('#fInfo').replaceChildren(pulseInfo('atlas-map-info', 'Reading the map',
    { h: 'Axes' },
    { p: [{ b: 'Resilience (x)' }, ' is the supported H40 expected-loss episode score. ', { b: 'Peer strength (y)' }, ' is the continuous H20 robust peer-relative score: Atlas’s own, while the RS columns elsewhere are against the equal-weight F&O market. Neither is a percentage.'] },
    { p: ['A stock’s colour is its ', { u: 'gate stage' }, ' (L+ and R+), not the sign of its score, so a stock can sit above zero without being L+.'] },
    { h: 'Sectors' },
    { ul: [['Bubble: the median of the sector’s eligible names, each axis over its own known stocks.'], ['Number: eligible names. Ring: members by stage.'], ['Trail: the last 10 freezes, faint to strong.'], ['Points beyond the axis range sit on its edge.']] },
    { h: 'All stocks' },
    { ul: [['Every eligible stock with both gates known, coloured by stage.'], ['A ringed point crossed stage this week.'], ['Hover or pick a stock for its trail.']] },
    { h: 'Rotation' },
    { p: ['Usual order: ' + Q.none + ' → ' + Q.emer + ' → ' + Q.lead + ' → ' + Q.frag + '. A reading guide, ', { b: 'not a rule' }, '.'] },
    { h: 'Source' },
    'Every freeze is reconstructed from stored daily data; none is a decision recorded at the time. No orders.',
    'A release that holds only the latest completed freeze has no trails, replay, drift or crossings: those need an earlier freeze, so they are marked unavailable or left out.',
    { p: ['Select a sector to see its stocks; ', { k: 'Esc' }, ' goes back to sectors.'] }));
  const note = $('#atlas-map-info');
  const availability = document.createElement('section'); availability.id = 'atlas-map-availability'; availability.hidden = true;
  const provenance = document.createElement('p'); provenance.id = 'atlas-map-provenance';
  note.append(availability, provenance);
  $('#ladInfo').replaceChildren(pulseInfo('atlas-ladder-info', 'Reading Sectors by stage',
    { ul: [[{ b: 'Ribbon' }, ': the sector’s stage on each of the last 10 freezes, oldest on the left.'], [{ b: 'Drift' }, ': how the sector point moved over the last 5 freezes.'], [{ b: 'Bar' }, ': its eligible names by stage.'], [{ b: 'Coverage' }, ': ' + COVT]] },
    { p: ['Sorted by stage, then by position on the map. Select a sector to see its stocks.'] }));
}
/* The expanded map (owner brief 21): the same map moved into a dialog of about 90% of the viewport, then moved back.
   One map element, so every point, label, key and click behaves exactly as on the page. */
let RADAR_HOME = null;
function expandMap() {
  const d = $('#radarDlg'), fw = $('#fwrap'); if (!d || d.open || !fw) return;
  RADAR_HOME = { parent: fw.parentNode, next: fw.nextSibling };
  $('#radarBody').append(fw); fw.classList.add('expanded'); $('#fExpand').setAttribute('aria-expanded', 'true');
  d.showModal(); drawField(); $('#radarX').focus();
}
function restoreMap(focus = true) {
  const fw = $('#fwrap'); if (!fw || !RADAR_HOME) return;
  fw.classList.remove('expanded'); RADAR_HOME.parent.insertBefore(fw, RADAR_HOME.next); RADAR_HOME = null;
  $('#fExpand').setAttribute('aria-expanded', 'false');
  if (rot.view === 'rot' && focus) { drawField(); fitLadder(); }
  if (focus) $('#fExpand').focus();
}
function bind() {
  if (BOUND) return; BOUND = true;
  mapNotes();
  const radar = $('#radarDlg');
  radar.addEventListener('close', () => restoreMap(true));
  // a click on the dimmed backdrop (the dialog box itself, outside its content) closes it
  radar.addEventListener('click', e => { if (e.target === radar) radar.close(); });
  ROOT.addEventListener('click', e => {
    if (!M) return;
    const tb = e.target.closest('[data-view]'); if (tb) { setView(tb.dataset.view); return; }
    if (e.target.closest('#keysBtn')) { $('#keys').showModal(); return; }
    if (e.target.closest('#keysX')) { $('#keys').close(); return; }
    if (e.target.closest('#fExpand')) { expandMap(); return; }
    if (e.target.closest('#radarX')) { $('#radarDlg').close(); return; }
    const n = LAYER && fieldTarget(e); if (n) { if (n.dataset.kind === 'sec') drill(n.dataset.id); else pickStock(n.dataset.id); return; }
    const tr = e.target.closest('tr[data-esym]'); if (tr) { ev.sym = tr.dataset.esym; ev.sheet = innerWidth <= 900; renderEv(); return; }
    const it = e.target.closest('[data-itab]'); if (it) { ev.tab = it.dataset.itab; renderInsp(); return; }
    if (e.target.closest('#shut')) { ev.sheet = false; renderInsp(); return; }
    const b = e.target.closest('button'); if (!b) return; const d = b.dataset;
    if (d.card) { const key = freezeDayKey(state.meta?.days, M.dateOf(+d.fi));
      if (!key) { b.disabled = true; return; }
      const w = window.open(frozenCardHref(location.pathname + location.search, key, d.card), '_blank'); if (w) { try { w.opener = null; } catch (x) { /* cross-origin */ } }
      return; }
    if (d.mode) { stopPlay(); rot.mode = d.mode; rot.sec = null; if (d.mode === 'sectors') rot.sym = null; paint(); return; }
    if (d.back) { back(); return; }
    if (d.fz) { stopPlay(); setI(+d.fz); return; }
    if (d.rsec !== undefined) { drill(rot.sec === d.rsec && rot.mode === 'sectors' ? null : d.rsec); if (!rot.sec) back(); return; }
    if (d.esec !== undefined) { rot.sec = d.esec && rot.sec !== d.esec ? d.esec : null; paint(); return; }
    if (d.rsym) { pickStock(d.rsym); return; }
    if (d.open) { openEvidence(d.open); return; }
    if (d.f) { ev.f = d.f; renderEv(); return; }
    if (d.r) { ev.r = d.r; renderRecord(); return; }
    if (b.id === 'fzPrev' || b.id === 'evPrev') { stopPlay(); setI(rot.i - 1); } else if (b.id === 'fzNext' || b.id === 'evNext') { stopPlay(); setI(rot.i + 1); } else if (b.id === 'evLatest') setI(M.IN); else if (b.id === 'fzPlay') togglePlay();
  });
  ROOT.addEventListener('input', e => { if (e.target.id === 'atlasQ') { ev.q = e.target.value; renderEv(); } });
  const hov = (id, on) => { if (on ? rot.hl === id : rot.hl !== id) return; rot.hl = on ? id : null; drawField(); $$('.lr').forEach(r => r.classList.toggle('ax-hov', r.dataset.rsec === rot.hl)); };
  const field = $('#field'), lad = $('#ladder');
  let over = null, mv = 0;
  field.addEventListener('pointermove', e => { cancelAnimationFrame(mv); mv = requestAnimationFrame(() => {
    const n = LAYER && fieldTarget(e), id = n ? n.dataset.id : null; if (id === over) return;
    if (over) hov(over, false); over = id; if (n) { showTip(n); hov(id, true); } else hideTip(); }); });
  field.addEventListener('pointerleave', () => { cancelAnimationFrame(mv); if (over) hov(over, false); over = null; hideTip(); });
  field.addEventListener('focusin', e => { const n = e.target.closest('.pt'); if (n) showTip(n); });
  field.addEventListener('focusout', hideTip);
  lad.addEventListener('pointerover', e => { const r = e.target.closest('.lr'); if (r && !rot.sec) hov(r.dataset.rsec, true); });
  lad.addEventListener('pointerleave', () => { if (rot.hl) hov(rot.hl, false); });
  // capture phase, so the dashboard's own arrow keys (scan stepping) do not also run while Atlas is open
  document.addEventListener('keydown', e => {
    if (!live()) return;
    if (e.key === 'Escape' && closeOpenNote(ROOT)) { e.preventDefault(); e.stopImmediatePropagation(); return; }   // before the dialog and back-out cases
    const tag = (e.target.tagName || '').toLowerCase(); if (tag === 'input' && e.target.type !== 'checkbox' && e.target.type !== 'range' || tag === 'textarea' || tag === 'select' || e.metaKey || e.ctrlKey || e.altKey) return;
    if ($('#keys').open || document.querySelector('.sheet.open')) return;
    if ($('#radarDlg').open && e.key === 'Escape') return;   // the dialog closes itself and returns focus to its button
    const own = (fn) => { e.preventDefault(); e.stopImmediatePropagation(); fn(); };
    if (e.key === '?') return own(() => $('#keys').showModal());
    if (e.key === 'r' || e.key === 'R') return own(() => setView('rot'));
    if (e.key === 'e' || e.key === 'E') return own(() => setView('ev'));
    if (e.key === 'ArrowLeft') return own(() => { stopPlay(); setI(rot.i - 1); });
    if (e.key === 'ArrowRight') return own(() => { stopPlay(); setI(rot.i + 1); });
    if (rot.view === 'ev') {
      if (e.key === '/') return own(() => $('#atlasQ').focus());
      if (e.key === '[') return own(() => setI(rot.i - 1));
      if (e.key === ']') return own(() => setI(rot.i + 1));
      if (e.key === 'l' || e.key === 'L') return own(() => setI(M.IN));
      if (e.key >= '1' && e.key <= '4') return own(() => { ev.tab = TABS[+e.key - 1][0]; renderInsp(); });
      if (e.key === 'Escape' && ev.sheet) return own(() => { ev.sheet = false; renderInsp(); });
      if (e.key === 'j' || e.key === 'k' || e.key === 'J' || e.key === 'K') return own(() => { const rows = evRows(), j = rows.indexOf(ev.sym); ev.sym = rows[Math.max(0, Math.min(rows.length - 1, j + (e.key.toLowerCase() === 'j' ? 1 : -1)))] || null; renderEv(); });
      return;
    }
    const n = e.target.closest && e.target.closest('.pt');
    switch (e.key) {
      case 'Enter': case ' ': if (n) own(() => { const id = n.dataset.id, k = n.dataset.kind; k === 'sec' ? drill(id) : pickStock(id); const m = LAYER.nodes.get('k:' + id) || svg().querySelector('.pt'); m && m.focus && m.focus(); }); break;
      case 'Escape': own(() => { if (rot.sym && rot.sec) { rot.sym = null; renderRot(); } else back(); }); break;
      case 's': case 'S': own(() => { stopPlay(); rot.mode = rot.mode === 'sectors' || rot.sec ? 'stocks' : 'sectors'; rot.sec = null; renderRot(); }); break;
      case 'o': case 'O': if (rot.sym) own(() => openEvidence(rot.sym)); break;
      case 'p': case 'P': own(togglePlay); break;
    }
  }, true);
  let rz = null;
  if (window.ResizeObserver) new ResizeObserver(() => { cancelAnimationFrame(rz); rz = requestAnimationFrame(() => { if (live() && rot.view === 'rot') { drawField(); fitLadder(); } }); }).observe($('#field'));
}

// ---------------------------------------------------------------- loading and the tab entry point
function showState(html) {
  const st = $('#state'); st.hidden = !html; st.innerHTML = html || '';
  $('#vRot').hidden = !!html || rot.view !== 'rot'; $('#vEv').hidden = !!html || rot.view !== 'ev';
}
/** Why the server refused the map (503): it fails closed, and a last good map is named only as a dated record. */
export function notCurrent(st) {
  const lg = st && st.last_good, when = lg ? ` The last good map was for ${esc(lg.last_session)}, published ${esc(String(lg.published_at || '').slice(0, 16).replace('T', ' '))}. It is not shown because it is not current.` : '';
  switch (st && st.state) {
    case 'disabled': return `The Atlas map is switched off.${when}`;
    case 'unavailable': return 'The server did not report the Atlas map\'s status, so no map is shown. The server may be running a version without the Atlas service, for example after a rollback. Refresh this page once the server is updated; the map comes back by itself when the server reports it again.';
    case 'pending': return `The Atlas map for the latest daily data is being built.${when}`;
    case 'ready': return 'A newer Atlas map has been published and is loading. The map shown before is withdrawn because it is no longer current.';
    case 'stale': case 'failed': return `The Atlas map for the latest daily data could not be built (${esc(st.detail || 'unknown reason')}).${st.retry ? ' ' + esc(st.retry) : ''}${when}`;
    default: return 'No Atlas map is published yet. It is built after the daily data for the latest session is in; until then nothing is shown in its place.';
  }
}
function render() {
  if (!ROOT) return;
  if (M) { showState(''); renderFoot(); paint(); $('#prov').textContent = ERR ? `Map for ${M.dateOf(M.IN)} loaded earlier · could not refresh · may not be current` : 'Daily map · reconstructed · no orders'; }
  else showState(`<div class="rhead"><h1>Forward Atlas</h1></div><p class="empty">${ERR}</p>`);
}
function onPoll(r) {
  if (r.kind === 'map') {
    const P = r.map, key = mapKey(P);
    if (key !== KEY) {
      const fresh = !M; M = model(P); KEY = key;
      if (fresh || rot.i > M.IN || rot.i < M.I0) rot.i = M.IN;
      if (rot.sec && !M.SECN[rot.sec]) { rot.sec = null; rot.sym = null; }
      LAYER = null;
    }
    ERR = null;
  } else if (r.kind === 'notReady') { stopPlay(); M = null; KEY = ''; LAYER = null; ERR = notCurrent(r.status); }   // fail closed
  else ERR = `The Atlas map could not be loaded (${esc(r.error?.message || r.error)}).`;
  render();
}
const visible = () => !!ROOT && ROOT.isConnected && state.tab === 'atlas' && document.visibilityState !== 'hidden';
const FOLLOW = createFollower({ getMap: () => api('/api/rotation/atlas'), show: onPoll, active: visible });
/** Called by app.js on every existing /api/version tick (no timer or connection of the Atlas's own). */
export function atlasReadiness(st) { FOLLOW.status(st); }
document.addEventListener('visibilitychange', () => { if (visible()) FOLLOW.enter(); });

/** Dashboard tab entry: keeps one root (state survives re-renders) and loads the map once per visit. */
export function renderAtlas(el) {
  const entering = !ROOT || !ROOT.isConnected;
  if (!ROOT) { ROOT = document.createElement('div'); ROOT.className = 'atlas'; ROOT.innerHTML = SHELL; }
  el.replaceChildren(ROOT);
  bind();
  if (entering) {
    if (!M) showState(`<div class="rhead"><h1>Forward Atlas</h1></div><p class="empty">Loading the published map…</p>`);
    FOLLOW.enter();
  } else if (M) requestAnimationFrame(paint);
}

/** For tests: the current model and view state. */
export const __atlas = { get model() { return M; }, get labels() { return LAST_LABELS; }, rot, ev, follow: FOLLOW };
