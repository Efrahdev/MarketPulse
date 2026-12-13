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
import { state, api, openStockPage } from './core.js';
import { Q, QSUB, QORD, WK, model, ticks, trailSegments } from './atlas-model.js';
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
   </div>
   <svg class="field" id="field" role="group" aria-label="Resilience against relative strength"></svg>
   <div class="tip" id="tip" role="status"></div>
   <div class="fleg" id="fleg"></div>
  </div>
  <aside class="side">
   <section><div class="sh"><h2>Sectors by stage</h2><span class="s" id="ladS">last 10 freezes</span></div><div class="ribh" aria-hidden="true"><span></span><span id="ribd"></span><span style="text-align:right">5-day drift</span></div><div class="lad" id="ladder"></div></section>
   <section id="pickSec"><div id="pick"></div></section>
   <section><div class="sh"><h2 id="crossT">Crossed this week</h2><span class="s" id="crossS"></span></div><div class="cx" id="cross"></div></section>
  </aside>
 </div>
 <div class="rfoot" id="rfoot"></div>
</section>
<section id="vEv" role="tabpanel" aria-labelledby="tEv" hidden>
 <section class="bar" aria-label="Freeze">
  <div class="asof"><div class="lbl">Daily freeze</div><div class="clk"><strong id="clk"></strong><span id="clkd"></span></div></div>
  <div class="track"><div class="days" id="days"></div><div class="sub" id="evNote"></div></div>
  <div class="ctl"><button id="evPrev" aria-label="Previous freeze">⟨⟨</button><button id="evNext" aria-label="Next freeze">⟩⟩</button><button id="evLatest" class="latest">Latest</button></div>
  <div class="sub" id="sub"></div>
 </section>
 <main class="shell">
  <section class="changed" id="changed" aria-live="polite"></section>
  <div class="secs" id="secs" aria-label="Sectors at this freeze"></div>
  <div class="desk">
   <section class="panel tapep" aria-label="Stocks">
    <div class="filters" id="filters"><button class="pill on" data-f="all">All</button><button class="pill" data-f="crossed">Crossed this week</button><button class="pill" data-f="gaps">Evidence gaps</button><div class="search"><label class="sr" for="atlasQ">Search stocks</label><input id="atlasQ" type="search" placeholder="Search  /" autocomplete="off"></div></div>
    <div class="scope" id="scope"></div>
    <div class="tw"><table class="tape"><thead><tr><th style="width:15%">Stock</th><th style="width:21%">Discovery</th><th style="width:22%">Swing</th><th style="width:22%">Intraday long</th><th style="width:20%">Short (diagnostic)</th></tr></thead><tbody id="rows"></tbody></table></div>
    <div class="legend"><span class="g pass">positive</span><span class="g none">not positive</span><span class="g unk">unknown</span><span class="g exp">not eligible</span><span class="g unres">no producer on main</span></div>
   </section>
   <aside class="panel insp" id="insp" aria-label="Stock inspector"></aside>
  </div>
  <section class="panel record" aria-label="Forward record"><div class="rtabs" role="tablist" id="rtabs"><button data-r="tape" class="on">Session</button><button data-r="ledger">Ledger</button><button data-r="score">Scorecard</button><button data-r="about">Sources</button></div><div class="rbody" id="rbody"></div></section>
 </main>
</section>
<footer id="afoot"></footer>
<dialog id="keys" class="atlas-dlg" aria-labelledby="keysT"><div class="dh"><strong id="keysT">Keys</strong><button id="keysX">Close</button></div><div class="db">
<h4>Anywhere on Atlas</h4><table><tr><td><kbd>R</kbd> <kbd>E</kbd></td><td>Rotation or Evidence</td></tr><tr><td><kbd>?</kbd></td><td>This list</td></tr></table>
<h4>Rotation</h4><table><tr><td><kbd>←</kbd> <kbd>→</kbd></td><td>Previous or next freeze</td></tr><tr><td><kbd>Tab</kbd> then <kbd>Enter</kbd></td><td>Open a sector or pick a stock</td></tr><tr><td><kbd>S</kbd></td><td>Sectors or all stocks</td></tr><tr><td><kbd>Esc</kbd></td><td>Back to sectors</td></tr><tr><td><kbd>O</kbd></td><td>Open the picked stock in Evidence</td></tr><tr><td><kbd>P</kbd></td><td>Replay the last ten freezes</td></tr></table>
<h4>Evidence</h4><table><tr><td><kbd>←</kbd> <kbd>→</kbd></td><td>Previous or next freeze</td></tr><tr><td><kbd>J</kbd> <kbd>K</kbd></td><td>Next or previous stock</td></tr><tr><td><kbd>/</kbd></td><td>Search</td></tr></table>
</div></dialog>`;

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
  g += `<text class="axl" x="${xr}" y="${H - 6}" text-anchor="end">Resilience (R, H40) →</text><text class="axl" transform="translate(12,${yt}) rotate(-90)" text-anchor="end">Relative strength (L, H20) →</text>`;
  return g;
}

// ---------------------------------------------------------------- points
function trailOf(get, i) { const a = []; for (let k = Math.max(M.FW0, i - 9); k <= i; k++) { const p = get(k); if (p && p.L != null && p.R != null) a.push([sx(p.R), sy(p.L), k]); } return a; }
function poolAt(i) { return M.SYMS.filter(s => M.elig(s, i) && (!rot.sec || M.secOf(s, i) === rot.sec)); }
function items() {
  const i = rot.i, out = [];
  if (rot.mode === 'sectors' && !rot.sec) {
    for (const s of M.SECTORS) { const p = M.sp(s.id, i); if (!p || p.L == null || p.R == null) continue;
      out.push({ k: 's:' + s.id, kind: 'sec', id: s.id, name: s.name, p, trail: trailOf(k => M.sp(s.id, k), i) }); }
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

function drawField() {
  ensureLayers(); measure();
  const d = dom(), key = W + 'x' + H + ':' + d.x + ':' + d.y; if (LAYER.key !== key) { LAYER.st.innerHTML = staticLayer(); LAYER.key = key; }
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
      n.setAttribute('aria-label', `${it.name}: ${Q[it.p.q]} since ${M.dl(M.secSince(it.id, rot.i))}. Resilience ${f2(it.p.R)}, relative strength ${f2(it.p.L)}. Open its stocks.`); }
    else { const isSel = sel === it.id, inHl = !focusId || focusId === it.id || focusId === it.sec; const r = rot.sec ? 7 : 5.5;
      n.innerHTML = `<circle class="hit" r="${r + 6}" fill="transparent"/>${it.crossed ? `<circle r="${r + 4}" fill="none" stroke="${COL[it.p.q]}" stroke-width="1.5"/>` : ''}<circle r="${r}" style="fill:${COL[it.p.q]}" stroke="var(--bg)" stroke-width="1.2"/>${isSel ? `<circle r="${r + 6.5}" fill="none" stroke="var(--ink)" stroke-width="2.5"/>` : ''}`;
      n.classList.toggle('dim', !inHl && !isSel);
      n.setAttribute('aria-label', `${it.name}, ${M.SECN[it.sec] || 'no sector'}: ${Q[it.p.q]}${it.crossed ? `, crossed from ${Q[it.crossed]} on ${M.dl(it.ck)}` : ''}. Resilience ${f2(it.p.R)}, relative strength ${f2(it.p.L)}.`); }
    n.setAttribute('aria-pressed', String(sel === it.id || rot.sec === it.id)); }
  for (const [k, n] of LAYER.nodes) if (!seen.has(k)) { n.remove(); LAYER.nodes.delete(k); }
  const boxes = [], out = [], want = [...its];
  const pri = it => it.kind === 'sec' ? 0 : it.id === sel ? 1 : it.id === focusId ? 2 : it.crossed ? 3 : 4 + 1 / (1 + Math.abs(it.p.L / d.y) + Math.abs(it.p.R / d.x));
  want.sort((a, b) => pri(a) - pri(b));
  for (const it of its) if (it.kind === 'stk') { const x = sx(it.p.R), y = sy(it.p.L), r = it.id === sel ? 12 : rot.sec ? 8 : 6; boxes.push([x - r, y - r, x + r, y + r]); }
  for (const it of want) { const x = sx(it.p.R), y = sy(it.p.L), big = it.kind === 'sec', w = it.name.length * (big ? 7.6 : 6.6) + 4, h = big ? 15 : 13, off = big ? 22 : (it.id === sel ? 16 : rot.sec ? 11 : 9);
    const cands = [[x + off, y + 4, 'start'], [x - off, y + 4, 'end'], [x, y - off - 2, 'middle'], [x, y + off + 10, 'middle'], [x + off, y - 9, 'start'], [x + off, y + 16, 'start'], [x - off, y - 9, 'end'], [x - off, y + 16, 'end']];
    let pick = null; for (const [lx, ly, anc] of cands) { const bx = anc === 'start' ? lx : anc === 'end' ? lx - w : lx - w / 2, b = [bx, ly - h + 3, bx + w, ly + 3];
      if (b[0] < MG.l || b[2] > W - MG.r || b[1] < MG.t || b[3] > H - MG.b) continue; if (boxes.some(o => !(b[2] < o[0] || b[0] > o[2] || b[3] < o[1] || b[1] > o[3]))) continue; pick = [lx, ly, anc, b]; break; }
    if (!pick) { if (!big && it.id !== sel && !rot.sec) continue; pick = [x + off, y + 4, 'start', [0, 0, 0, 0]]; }
    boxes.push(pick[3]); const dim = focusId && focusId !== it.id && focusId !== it.sec && it.id !== sel;
    out.push(`<text class="lbl ${big ? '' : 's'}${dim ? ' dim' : ''}" x="${pick[0]}" y="${pick[1]}" text-anchor="${pick[2]}">${esc(it.name)}</text>`); }
  LAYER.lb.innerHTML = out.join('');
  svg().setAttribute('aria-label', rot.mode === 'sectors' && !rot.sec ? `${its.length} sectors on resilience against relative strength at the ${M.dl(rot.i)} freeze` : `${its.length} stocks${rot.sec ? ' in ' + M.SECN[rot.sec] : ''} on resilience against relative strength at the ${M.dl(rot.i)} freeze`);
}

// ---------------------------------------------------------------- side panels
function ribbon(get, i) { let s = ''; for (let k = i - 9; k <= i; k++) { const q = k >= M.FW0 ? get(k) : undefined; s += `<i class="${q === undefined ? '' : q ? 'b-' + q : 'b-unk'}${k === i ? ' cur' : ''}" title="${k >= M.FW0 ? M.dl(k) + ': ' + (q ? Q[q] : 'not plotted') : 'before the published window'}"></i>`; } return `<div class="rib" aria-hidden="true">${s}</div>`; }
function mixBar(mix, tot) { return tot ? ['lead', 'emer', 'frag', 'none', 'unk'].filter(q => mix[q]).map(q => `<i class="b-${q}" style="width:${mix[q] / tot * 100}%" title="${mix[q]} ${q === 'unk' ? 'unknown' : Q[q]}"></i>`).join('') : ''; }
const cov = p => `L ${p.lk} · R ${p.rk} · paired ${p.pk} of ${p.elig}`;
const COVT = 'Eligible stocks with known relative strength (L), with supported resilience (R), and with both. Each median uses its own axis’s known stocks.';
function renderLadder() {
  const i = rot.i; $('#ribd').innerHTML = `<span>${M.dl(Math.max(M.FW0, i - 9))}</span><span>${M.dl(i)}</span>`;
  const rows = M.SECTORS.map(s => ({ s, p: M.sp(s.id, i) })).filter(r => r.p)
    .sort((a, b) => (a.p.q ? QORD[a.p.q] : 9) - (b.p.q ? QORD[b.p.q] : 9) || ((b.p.L ?? 0) / dom().y + (b.p.R ?? 0) / dom().x) - ((a.p.L ?? 0) / dom().y + (a.p.R ?? 0) / dom().x));
  $('#ladder').innerHTML = rows.map(({ s, p }) => { const d = M.drift(p, M.sp(s.id, i - 5), M.P.ranges.sectors); const tot = p.elig;
    const stage = p.q ? `<small class="c-${p.q}">${Q[p.q]}</small>` : `<small class="c-none" title="${esc(M.secWhy(p))}">Not plotted</small>`;
    return `<button class="lr ${rot.sec === s.id ? 'on' : ''} ${rot.hl === s.id ? 'hl' : ''}" data-rsec="${esc(s.id)}" aria-pressed="${rot.sec === s.id}" aria-label="${esc(s.name)}: ${p.q ? Q[p.q] + ' since ' + M.dl(M.secSince(s.id, i)) : 'not plotted, ' + esc(M.secWhy(p))}${d ? ', ' + d.txt : ''}. Show its stocks.">
     <span class="nm">${esc(s.name)}${stage}</span>${ribbon(k => M.sp(s.id, k)?.q ?? null, i)}<span class="dir">${d ? `<b>${d.g}</b>${d.txt}` : ''}</span>
     <span></span><span class="mb">${mixBar(p.mix, tot)}</span><span></span>
     <span class="rb"><span>${p.q ? 'since ' + M.dl(M.secSince(s.id, i)) : esc(M.secWhy(p))}</span><span>${p.mix.lead} of ${tot} names in Leadership</span><span style="margin-left:auto" title="${COVT}">${cov(p)}</span></span></button>`; }).join('');
}
function renderCross() {
  const i = rot.i, list = [];
  for (const sym of poolAt(i)) { const c = M.crossOf(sym, i); if (c) list.push({ sym, sec: M.secOf(sym, i), ...c }); }
  list.sort((u, v) => v.k - u.k || QORD[u.b] - QORD[v.b] || (u.sym < v.sym ? -1 : 1));
  $('#crossT').textContent = 'Crossed this week';
  $('#crossS').textContent = `${M.dl(Math.max(M.FW0 + 1, i - WK + 1))} to ${M.dl(i)} · ${rot.sec ? M.SECN[rot.sec] : 'all sectors'}`;
  $('#cross').innerHTML = list.length ? list.map(c => `<button class="cr ${rot.sym === c.sym ? 'on' : ''}" data-rsym="${esc(c.sym)}"><b>${esc(c.sym)}</b><span class="ar"><span class="stg c-${c.a}">${Q[c.a]}</span><span class="muted">→</span><span class="stg c-${c.b}">${Q[c.b]}</span></span><span class="tag">${M.dl(c.k)}${rot.sec ? '' : ' · ' + esc(M.SECN[c.sec] || '')}</span></button>`).join('') : `<p class="empty">${noCross(i)}</p>`;
}
/** An empty crossings list: no change seen, or too little comparable history to see one. */
function noCross(i) {
  const pool = poolAt(i), n = M.comparable(pool.map(sym => k => M.stk(sym, k)?.q), i), where = rot.sec ? ' in ' + esc(M.SECN[rot.sec]) : '';
  if (!n) return `Not enough comparable history${where}: no stock has a known stage on two consecutive freezes in the last ${WK}.`;
  return `No stock changed stage in the last ${WK} freezes${where}${n < pool.length ? ` among the ${n} of ${pool.length} with a known stage on consecutive freezes` : ''}.`;
}
function renderPick() {
  const el = $('#pick'), i = rot.i;
  if (!rot.sym) {
    if (rot.sec) { const p = M.sp(rot.sec, i); const d = M.drift(p, M.sp(rot.sec, i - 5), M.P.ranges.sectors);
      el.innerHTML = `<div class="pk"><h3>${esc(M.SECN[rot.sec])} <small>${p.elig} eligible${p.inel ? ` · ${p.inel} ineligible` : ''}</small></h3><div class="sc2"><div><label>Stage</label><strong class="${p.q ? 'c-' + p.q : ''}">${p.q ? Q[p.q] : 'Not plotted'}</strong></div><div><label>Resilience</label><strong>${f2(p.R)}</strong></div><div><label>Rel. strength</label><strong>${f2(p.L)}</strong></div></div><div class="ps">${p.q ? `<div><span>Since</span><span>${M.dl(M.secSince(rot.sec, i))}</span></div>` : `<div><span>Not plotted</span><span>${esc(M.secWhy(p))}</span></div>`}${d ? `<div><span>5-day drift</span><span>${d.g} ${d.txt}</span></div>` : ''}<div><span title="${COVT}">Coverage</span><span>${cov(p)}</span></div></div><p class="empty">Pick a stock on the map or in the list below.</p></div>`; return; }
    el.innerHTML = `<p class="empty">Click a sector to see its stocks, or switch to all stocks.</p>`; return; }
  const sym = rot.sym, p = M.stk(sym, i), c = M.cell(sym, i), unk = !p || p.q == null, cat = c ? M.category(c[8]) : null;
  el.innerHTML = `<div class="pk"><h3>${esc(sym)} <small>${esc(M.SECN[M.secOf(sym, i)] || 'no sector')}${p ? '' : ' · not eligible'}</small></h3>
   <div class="sc2"><div><label>Stage</label><strong class="${unk ? '' : 'c-' + p.q}">${unk ? 'Not plotted' : Q[p.q]}</strong></div><div><label>Resilience</label><strong>${p && p.R != null ? f2(p.R) : '?'}</strong></div><div><label>Rel. strength</label><strong>${p && p.L != null ? f2(p.L) : '?'}</strong></div></div>
   ${ribbon(k => M.stk(sym, k)?.q ?? null, i)}
   <div class="ps">${unk ? `<div><span>Not plotted</span><span>${esc(M.whyNot(sym, i) || '')}</span></div>` : `<div><span>Since</span><span>${M.dl(M.stkSince(sym, i))}</span></div>`}<div><span>Discovery</span><span>${cat ? esc(cat) : '<span class="muted">unknown</span>'}</span></div>
   <div><span>Swing</span><span class="muted">No verified producer on main</span></div><div><span>Intraday</span><span class="muted">No verified producer on main</span></div></div>
   <button class="btn" data-open="${esc(sym)}">Open evidence <kbd style="background:none;border-color:currentColor;color:inherit;opacity:.7">O</kbd></button> <button class="btnl" data-card="${esc(sym)}">Stock card ↗</button></div>`;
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
  $('#crumb').innerHTML = rot.sec ? `<button data-back="1">All sectors</button> / <b style="color:var(--ink)">${esc(M.SECN[rot.sec])}</b> stocks` : rot.mode === 'stocks' ? 'Every eligible stock with both gates known' : 'Sector medians, ring shows members by stage';
  let d = ''; for (let k = M.I0; k <= M.IN; k++) d += `<button data-fz="${k}" aria-label="${M.dl(k, true)} freeze" aria-current="${k === i}" title="${M.dl(k)}"><i></i></button>`;
  $('#fzd').innerHTML = d; $('#fzl').textContent = M.dl(i, true);
  $('#fzPrev').disabled = i <= M.I0; $('#fzNext').disabled = i >= M.IN; $('#fzPlay').textContent = rot.play ? '❚❚' : '▶'; $('#fzPlay').setAttribute('aria-label', rot.play ? 'Pause' : 'Replay the last ten freezes');
  const un = unplotted(), dot = q => `<svg viewBox="-7 -7 14 14"><circle r="5" style="fill:${COL[q]}"/></svg>`;
  $('#fleg').innerHTML = (rot.mode === 'sectors' && !rot.sec ? `<span><svg viewBox="-7 -7 14 14"><circle r="5" fill="var(--ink2)"/><circle r="6.3" fill="none" stroke="var(--lead)" stroke-width="1.5"/></svg>Bubble: sector median · number: eligible names · ring: members by stage</span><span>Trail: last 10 freezes, faint to strong</span>` : `<span>${dot('lead')}${dot('emer')}${dot('frag')}${dot('none')} Stock stage (from the L and R gates)</span><span><svg viewBox="-8 -8 16 16"><circle r="3.5" fill="var(--ink2)"/><circle r="6.5" fill="none" stroke="var(--ink2)" stroke-width="1.3"/></svg>Crossed this week</span><span>Hover or pick a stock for its trail</span>`)
    + `<span>Usual order of a rotation: Neither → Emerging → Leadership → Leader only (a reading guide, not a rule)</span>`
    + (un.length ? `<span>Not plotted: ${un.map(u => u.sec ? `<button class="btnl" data-rsec="${esc(u.sec)}">${esc(u.name)}</button> (${esc(u.why)})` : `<button class="btnl" data-rsym="${esc(u.sym)}">${esc(u.sym)}</button> (${esc(u.why)})`).join(', ')}</span>` : '');
}
function renderFoot() {
  const P = M.P, s = P.source;
  $('#rfoot').innerHTML = `<span>Resilience (x) is the supported H40 expected-loss episode score; relative strength (y) is the continuous H20 robust peer-relative score. Neither is a percentage. A stock’s colour is its gate stage (L+ and R+), not the sign of its score, so a stock can sit above zero without being L+.</span><span>Sector point: median of its eligible names, each axis over its own known stocks. Points beyond the axis range sit on its edge.</span>`;
  $('#afoot').innerHTML = `<span>Model ${esc(P.model.version.slice(0, 12))} · gates ${esc(P.model.gates.commit.slice(0, 7))} · source ${esc(s.fingerprint.slice(0, 12))} (${esc(s.first)} to ${esc(s.last)}, ${s.sessions} sessions) · published ${esc(P.published_at || 'unknown')}</span><span>Every freeze is reconstructed from stored daily data; none is a decision recorded at the time. No orders.</span>`;
}
function renderRot() { renderHead(); renderBar(); drawField(); renderLadder(); renderPick(); renderCross(); }

// ---------------------------------------------------------------- tooltip
function showTip(n) {
  const kind = n.dataset.kind, id = n.dataset.id, i = rot.i; let h;
  if (kind === 'sec') { const p = M.sp(id, i); h = `<b>${esc(M.SECN[id])}</b> · ${Q[p.q]} since ${M.dl(M.secSince(id, i))}<br><span class="tm">Resilience ${f2(p.R)} · strength ${f2(p.L)} · ${p.mix.lead}/${p.elig} names in Leadership · ${cov(p)}</span>`; }
  else { const p = M.stk(id, i), cx = M.crossOf(id, i); h = `<b>${esc(id)}</b> · ${esc(M.SECN[M.secOf(id, i)] || '')}<br>${Q[p.q]} since ${M.dl(M.stkSince(id, i))}${cx ? ` (was ${Q[cx.a]})` : ''}<br><span class="tm">Resilience ${f2(p.R)} · strength ${f2(p.L)}</span>`; }
  const t = $('#tip'); t.innerHTML = h; const f = svg().getBoundingClientRect(), w = $('#fwrap').getBoundingClientRect(); const sc = f.width / W || 1;
  const x = f.left - w.left + (+n.dataset.x) * sc, y = f.top - w.top + (+n.dataset.y) * sc; t.style.left = Math.min(Math.max(0, x + 14), w.width - 250) + 'px'; t.style.top = Math.max(0, y - 54) + 'px'; t.classList.add('on');
}
function hideTip() { ROOT && $('#tip').classList.remove('on'); }

// ---------------------------------------------------------------- Evidence view (gate evidence; the rest unavailable)
const ev = { sym: null, f: 'all', q: '', r: 'tape' };
const gstate = s => s === 'positive' ? ['pass', 'positive'] : s === 'not_positive' ? ['none', 'not positive'] : s === 'ineligible' ? ['exp', 'not eligible'] : ['unk', 'unknown'];
function evRows() {
  const i = rot.i, q = ev.q.toLowerCase();
  return M.SYMS.filter(s => M.cell(s, i)).filter(s => {
    if (rot.sec && M.secOf(s, i) !== rot.sec) return false;
    if (q && !(s + ' ' + (M.SECN[M.secOf(s, i)] || '')).toLowerCase().includes(q)) return false;
    if (ev.f === 'crossed') return !!M.crossOf(s, i);
    if (ev.f === 'gaps') return !!M.whyNot(s, i);
    return true;
  });
}
function renderEv() {
  const i = rot.i, eff = M.effectiveLabel(i), f = M.F[i];
  $('#clk').textContent = M.dl(i, true); $('#clkd').textContent = eff ? `usable from ${eff}` : '';
  let d = ''; for (let k = M.I0; k <= M.IN; k++) d += `<button data-fz="${k}" class="${k === i ? 'on' : ''}" aria-pressed="${k === i}">${M.dl(k, true)}</button>`;
  $('#days').innerHTML = d + `<span class="mode"><b>${f.evidence === 'reconstructed' ? 'Reconstructed' : esc(f.evidence)}</b> · reference ${esc(f.reference)}</span>`;
  $('#evNote').innerHTML = `<span>Minute replay: unavailable, no verified producer on main.</span>`;
  $('#evPrev').disabled = i <= M.I0; $('#evNext').disabled = i >= M.IN; $('#evLatest').disabled = i >= M.IN;
  $('#sub').innerHTML = `<span>Daily context: <b>${M.dl(i)} freeze</b></span><span>Intraday decisions: <b>unavailable</b></span><span>Each freeze is reconstructed from stored daily data, not recorded at the time</span>`;
  $('#changed').className = 'changed';
  $('#changed').innerHTML = `<div><div class="lbl">Last five freezes · as of ${M.dl(i, true)}</div><h1>${M.headline(i, q => Q[q])}</h1></div>`;
  $('#secs').innerHTML = M.SECTORS.map(s => { const p = M.sp(s.id, i); if (!p || !p.elig) return '';
    return `<button class="sec ${rot.sec === s.id ? 'on' : ''}" data-esec="${esc(s.id)}" aria-pressed="${rot.sec === s.id}"><div class="hd"><span class="nm">${esc(s.name)}</span><span class="q ${p.q ? 'c-' + p.q : ''}">${p.q ? Q[p.q] : 'Not plotted'}</span></div>
     <div class="xs muted n" title="${COVT}">R ${f2(p.R)} · L ${f2(p.L)} · ${cov(p)}</div><div class="mix" aria-hidden="true">${mixBar(p.mix, p.elig)}</div></button>`; }).join('');
  $$('#filters .pill').forEach(b => b.classList.toggle('on', b.dataset.f === ev.f));
  const rows = evRows();
  if (!ev.sym || !rows.includes(ev.sym)) ev.sym = rot.sym && rows.includes(rot.sym) ? rot.sym : rows[0] || null;
  $('#scope').innerHTML = `<span><b>${rows.length}</b> stocks${rot.sec ? ' in ' + esc(M.SECN[rot.sec]) + ` · <button data-esec="">all sectors</button>` : ''}</span><span>Discovery shows the lane category from the gates</span>`;
  const na = `<span class="g unres">unavailable</span>`;
  $('#rows').innerHTML = rows.map(s => { const c = M.cell(s, i), p = M.stk(s, i), [lc, lt] = gstate(M.P.states[c[2]]), [rc, rt] = gstate(M.P.states[c[3]]);
    return `<tr class="${ev.sym === s ? 'sel' : ''}" data-esym="${esc(s)}"><td class="c0"><div class="tk">${esc(s)}<small>${esc(M.SECN[c[4]] || '')}</small></div></td>
     <td data-l="Discovery"><div class="a"><span class="k">L</span><span class="g ${lc}">${lt}</span></div><div class="a"><span class="k">R</span><span class="g ${rc}">${rt}</span></div><div class="a"><span class="k">Stage</span><span>${p && p.q ? `<span class="c-${p.q}">${Q[p.q]}</span>` : c[5] ? 'not plotted' : 'not eligible'}</span></div></td>
     <td data-l="Swing">${na}</td><td data-l="Intraday long">${na}</td><td data-l="Short (diagnostic)">${na}</td></tr>`; }).join('') || `<tr><td colspan="5" class="muted">No stocks match.</td></tr>`;
  renderInsp(); renderRecord();
}
function renderInsp() {
  const el = $('#insp'), sym = ev.sym;
  if (!sym) { el.innerHTML = `<p class="empty">Pick a stock.</p>`; return; }
  const i = rot.i, lo = Math.max(M.FW0, i - 9), c = M.cell(sym, i), cat = c ? M.category(c[8]) : null;
  let tr = ''; for (let k = i; k >= lo; k--) { const x = M.cell(sym, k); if (!x) continue; const p = M.stk(sym, k), [lc, lt] = gstate(M.P.states[x[2]]), [rc, rt] = gstate(M.P.states[x[3]]);
    tr += `<tr><td class="n">${M.dl(k)}</td><td class="n">${x[0] != null ? f2(x[0]) : '—'}</td><td><span class="g ${lc}">${lt}</span>${x[6] != null && lc !== 'pass' ? `<div class="xs muted">${esc(M.reason(x[6]))}</div>` : ''}</td><td class="n">${x[1] != null ? f2(x[1]) : x[9] != null ? `<span class="muted" title="unsupported diagnostic">(${f2(x[9])})</span>` : '—'}</td><td><span class="g ${rc}">${rt}</span>${x[7] != null && rc !== 'pass' ? `<div class="xs muted">${esc(M.reason(x[7]))}</div>` : ''}</td><td class="n">${x[10] ?? '—'}</td><td>${p && p.q ? `<span class="c-${p.q}">${Q[p.q]}</span>` : '—'}</td></tr>`; }
  el.innerHTML = `<div class="ih"><div class="row"><h2>${esc(sym)}</h2><button class="btnl" data-card="${esc(sym)}">Stock card ↗</button></div><div class="meta"><span>${esc(M.SECN[M.secOf(sym, i)] || 'no sector')}</span><span>${c && c[5] ? 'eligible' : 'not eligible'} at the ${M.dl(i)} freeze</span><span>Discovery: ${cat ? esc(cat) : 'unknown'}</span></div></div>
   <div class="pane"><div class="box"><h3>Gate evidence, last ten freezes</h3><div class="scroll"><table class="led"><thead><tr><th>Freeze</th><th class="r">L</th><th>L gate</th><th class="r">R</th><th>R gate</th><th class="r">Episodes</th><th>Stage</th></tr></thead><tbody>${tr}</tbody></table></div>
   <p>R in brackets is an unsupported diagnostic (fewer than five completed stress episodes); it is never plotted.</p></div>
   <div class="box diag"><h3>Swing, intraday and short paths</h3><p>Unavailable: no verified producer on main. Nothing is estimated here.</p></div></div>`;
}
function renderRecord() {
  $$('#rtabs button').forEach(b => { b.classList.toggle('on', b.dataset.r === ev.r); b.setAttribute('aria-selected', b.dataset.r === ev.r); });
  const P = M.P, s = P.source, el = $('#rbody');
  if (ev.r === 'about') {
    el.innerHTML = `<div class="cgrid"><div class="box"><h3>Map source</h3><p>Model ${esc(P.model.version)}<br>Gates: rulebook ${esc(P.model.gates.commit)}<br>Source fingerprint ${esc(s.fingerprint)}<br>${esc(s.procedure)}, ${s.sessions} sessions, ${esc(s.first)} to ${esc(s.last)}<br>Published ${esc(P.published_at || 'unknown')}</p></div>
     <div class="box"><h3>What a freeze is</h3><p>Each freeze is rebuilt from the stored daily data with today’s reference assumed for earlier dates. It is not a decision recorded at the time, and it may first be used at the next open shown beside it.</p></div></div>`;
    return;
  }
  const what = { tape: 'Session records', ledger: 'The forward ledger', score: 'The scorecard' }[ev.r];
  el.innerHTML = `<p class="note">${what}: unavailable. No verified producer on main, so nothing is shown in its place.</p>`;
}

// ---------------------------------------------------------------- actions
function setI(i) { rot.i = Math.max(M.I0, Math.min(M.IN, i)); paint(); }
function drill(id) { rot.sec = id; rot.hl = null; if (rot.sym && M.secOf(rot.sym, rot.i) !== id) rot.sym = null; paint(); }
function back() { rot.sec = null; rot.sym = null; rot.hl = null; rot.mode = 'sectors'; paint(); }
function pickStock(sym) { if (!M.cell(sym, rot.i)) return; if (rot.mode === 'sectors' && !rot.sec) rot.sec = M.secOf(sym, rot.i); rot.sym = sym; paint(); }
function stopPlay() { if (rot.play) { clearInterval(rot.play); rot.play = null; ROOT && renderBar(); } }
function togglePlay() { if (rot.play) return stopPlay(); rot.i = rot.i >= M.IN ? M.I0 : rot.i; rot.play = setInterval(() => { if (!ROOT?.isConnected || rot.i >= M.IN) return stopPlay(); setI(rot.i + 1); }, matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches ? 900 : 650); renderRot(); }
function setView(v) { rot.view = v; const r = v === 'rot'; $('#vRot').hidden = !r; $('#vEv').hidden = r; $('#tRot').setAttribute('aria-selected', String(r)); $('#tEv').setAttribute('aria-selected', String(!r)); if (!r) { stopPlay(); hideTip(); } paint(); }
function openEvidence(sym) { ev.sym = sym; setView('ev'); try { window.scrollTo(0, 0); } catch (x) { /* ignore */ } }
function paint() { if (!M) return; if (rot.view === 'rot') renderRot(); else renderEv(); }
const live = () => !!ROOT && ROOT.isConnected && state.tab === 'atlas' && !!M;   // keys and resize act only on a shown map

function bind() {
  if (BOUND) return; BOUND = true;
  ROOT.addEventListener('click', e => {
    if (!M) return;
    const tb = e.target.closest('[data-view]'); if (tb) { setView(tb.dataset.view); return; }
    if (e.target.closest('#keysBtn')) { $('#keys').showModal(); return; }
    if (e.target.closest('#keysX')) { $('#keys').close(); return; }
    const n = e.target.closest('.pt'); if (n) { if (n.dataset.kind === 'sec') drill(n.dataset.id); else pickStock(n.dataset.id); return; }
    const tr = e.target.closest('tr[data-esym]'); if (tr) { ev.sym = tr.dataset.esym; renderEv(); return; }
    const b = e.target.closest('button'); if (!b) return; const d = b.dataset;
    if (d.card) { openStockPage(d.card); return; }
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
  const hov = (id, on) => { if (on ? rot.hl === id : rot.hl !== id) return; rot.hl = on ? id : null; drawField(); $$('.lr').forEach(r => r.classList.toggle('hl', r.dataset.rsec === rot.hl)); };
  const field = $('#field'), lad = $('#ladder');
  field.addEventListener('pointerover', e => { const n = e.target.closest('.pt'); if (!n) return; showTip(n); hov(n.dataset.id, true); });
  field.addEventListener('pointerout', e => { const n = e.target.closest('.pt'); if (!n || n.contains(e.relatedTarget)) return; hideTip(); hov(n.dataset.id, false); });
  field.addEventListener('focusin', e => { const n = e.target.closest('.pt'); if (n) showTip(n); });
  field.addEventListener('focusout', hideTip);
  lad.addEventListener('pointerover', e => { const r = e.target.closest('.lr'); if (r && !rot.sec) hov(r.dataset.rsec, true); });
  lad.addEventListener('pointerleave', () => { if (rot.hl) hov(rot.hl, false); });
  // capture phase, so the dashboard's own arrow keys (scan stepping) do not also run while Atlas is open
  document.addEventListener('keydown', e => {
    if (!live()) return;
    const tag = (e.target.tagName || '').toLowerCase(); if (tag === 'input' && e.target.type !== 'checkbox' && e.target.type !== 'range' || tag === 'textarea' || tag === 'select' || e.metaKey || e.ctrlKey || e.altKey) return;
    if ($('#keys').open || document.querySelector('.sheet.open')) return;
    const own = (fn) => { e.preventDefault(); e.stopImmediatePropagation(); fn(); };
    if (e.key === '?') return own(() => $('#keys').showModal());
    if (e.key === 'r' || e.key === 'R') return own(() => setView('rot'));
    if (e.key === 'e' || e.key === 'E') return own(() => setView('ev'));
    if (e.key === 'ArrowLeft') return own(() => { stopPlay(); setI(rot.i - 1); });
    if (e.key === 'ArrowRight') return own(() => { stopPlay(); setI(rot.i + 1); });
    if (rot.view === 'ev') {
      if (e.key === '/') return own(() => $('#atlasQ').focus());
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
  if (window.ResizeObserver) new ResizeObserver(() => { cancelAnimationFrame(rz); rz = requestAnimationFrame(() => { if (live() && rot.view === 'rot') drawField(); }); }).observe($('#field'));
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
    case 'pending': return `The Atlas map for the latest daily data is being built.${when}`;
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
export const __atlas = { get model() { return M; }, rot, ev, follow: FOLLOW };
