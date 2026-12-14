// Relative Strength workspace: the chart's arithmetic on two published replies. No DOM, no network, no scoring.
//
// X  tracked-universe equal-weight benchmark-relative log return (%), over exactly 5 or 20 trading sessions.
//    Stocks: /api/rotation/workspace  workspace.stocks[symbol].rs5_pct | rs20_pct
//    Sectors: workspace.groups.sector[] rs5 | x   (the sector's own equal-weight return against the same market
//    benchmark; never an average or median of stock RS). Never y (the old radar's acceleration RS5 - RS20 / 4).
// Y  Atlas R: the supported H40 expected-loss episode resilience, dimensionless, unchanged.
//    Stocks: /api/rotation/atlas cells[symbol][freeze] column R, used only when the stock is eligible at the freeze
//    and its R gate state is known (positive | not_positive). r_diagnostic is never a coordinate.
//    Sectors: sector_points[id][freeze].R, the median over eligible members with a known R, with its coverage.
// Both replies are anchored to the same latest completed Atlas EOD freeze: the workspace is requested with
// clock=daily&date=<freeze> and refused unless it comes back as that same completed session from the daily clock.
// Joins: stocks by exact symbol; sectors by canonical id ('sector:' + slug(name), the server's rule on both sides);
// a stock's sector is cross-checked between the two replies. Anything missing, thin or contradictory is counted and
// shown as unavailable, never as zero. Quadrants and signs are descriptive positions, not admissions or R+ claims.

export const CONTRACT = 'MarketPulse.atlas/1';
export const SCOPES = ['sectors', 'stocks'];
export const HORIZONS = [5, 20];
const KNOWN = new Set(['positive', 'not_positive']);
const NEED = ['R', 'r_state', 'sector', 'eligible', 'r_reason', 'r_episodes'];
export const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

/** The server's group-id slug (intelligence/benchmarks.py): lower-case letters and digits, every other run is '-'. */
export function slug(text) {
  let out = '';
  for (const ch of String(text ?? '')) out += /[\p{L}\p{N}]/u.test(ch) ? ch.toLowerCase() : '-';
  return out.replace(/-{2,}/g, '-').replace(/^-+|-+$/g, '');
}
export const sectorId = (name) => (typeof name === 'string' && slug(name) ? 'sector:' + slug(name) : null);
export const industryId = (name) => (typeof name === 'string' && slug(name) ? 'industry:' + slug(name) : null);

/** numpy.quantile (linear interpolation) on a sorted array. */
export function quantile(sorted, q) {
  if (!sorted.length) return NaN;
  const pos = (sorted.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}
/** Half-width of an axis, as atlas.domain does on the server: the 99th percentile of |value| padded by 10%, rounded
 *  up to a tidy step. Values beyond it are pinned to the edge and counted, never dropped silently. */
export function domain(values, { q = 0.99, pad = 1.1, floor = 0.1 } = {}) {
  const a = values.filter(isNum).map(Math.abs).sort((x, y) => x - y);
  const raw = Math.max(a.length ? quantile(a, q) * pad : floor, floor);
  for (const step of [0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5]) if (raw <= step * 8) return +(Math.ceil(raw / step - 1e-9) * step).toFixed(6);
  return Math.ceil(raw);
}
/** Round tick values inside [-half, half], zero included. */
export function ticks(half) {
  const steps = [0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50];
  const step = steps.find((s) => s >= half / 3.2) || Math.ceil(half / 3);
  const out = [0];
  for (let k = 1; k * step <= half + 1e-9; k++) out.push(+(k * step).toFixed(6), -(+(k * step).toFixed(6)));
  return { step, values: out.sort((a, b) => a - b), dec: step < 0.1 ? 2 : step < 1 ? 1 : 0 };
}

// ---------------------------------------------------------------- the two replies
export function freezeOf(P) {
  const f = Array.isArray(P?.freezes) ? P.freezes.at(-1) : null;
  return f && /^\d{4}-\d{2}-\d{2}$/.test(f.session || '') ? f : null;
}
/** The Atlas map as this chart needs it, or the reason it cannot be used. */
export function checkAtlas(P) {
  if (!P || typeof P !== 'object') return 'The Atlas reply is empty.';
  if (P.contract !== CONTRACT) return `The Atlas reply has contract ${P.contract || 'none'}, not ${CONTRACT}.`;
  if (!freezeOf(P)) return 'The Atlas map names no completed freeze.';
  const cols = Array.isArray(P.columns) ? P.columns : [];
  const missing = NEED.filter((c) => !cols.includes(c));
  if (missing.length) return `The Atlas map lacks the column${missing.length > 1 ? 's' : ''} ${missing.join(', ')}.`;
  if (!Array.isArray(P.states) || !P.states.includes('positive') || !P.states.includes('not_positive')) return 'The Atlas map lacks its gate-state list.';
  if (!P.cells || typeof P.cells !== 'object' || !P.sector_points || typeof P.sector_points !== 'object') return 'The Atlas map lacks its stock cells or sector points.';
  const n = P.freezes.length;
  for (const [sym, seq] of Object.entries(P.cells)) if (!Array.isArray(seq) || seq.length !== n) return `The Atlas cells for ${sym} do not match its ${n} freeze${n === 1 ? '' : 's'}.`;
  for (const [id, seq] of Object.entries(P.sector_points)) if (!Array.isArray(seq) || seq.length !== n) return `The Atlas sector points for ${id} do not match its freezes.`;
  return null;
}
/** The address of the one workspace reply that may be paired with this freeze. */
export const workspaceUrl = (freeze) => `/api/rotation/workspace?clock=daily&date=${freeze.session}`;
/** The Rotation reply must be the same completed session as the freeze, from the daily clock (no silent fallback). */
export function checkWorkspace(reply, freeze) {
  const w = reply?.workspace, row = w?.row;
  if (!row || typeof row.session !== 'string') return 'The Rotation reply has no session.';
  if (row.session !== freeze.session) return `Rotation answered for ${row.session}, not for the Atlas freeze ${freeze.session}, so the two axes would come from different sessions.`;
  if (row.provisional) return `Rotation answered with a provisional intraday reading for ${row.session}, not the completed session.`;
  if (reply.clock && reply.clock.served && reply.clock.served !== 'daily') return `Rotation served its ${reply.clock.served} clock, not the completed daily clock.`;
  if (reply.requested_date != null && reply.requested_date !== freeze.session) return `Rotation answered a request for ${reply.requested_date}, not ${freeze.session}.`;
  if (!w.stocks || typeof w.stocks !== 'object' || Array.isArray(w.stocks)) return 'The Rotation reply has no stock index.';
  if (!Array.isArray(w.groups?.sector)) return 'The Rotation reply has no sector rows.';
  return null;
}
export const REFERENCE = {
  verified: 'Observed reference: the membership on this date was recorded at the time',
  assumed: 'Assumed reference: no membership record for this date, so today’s membership is assumed',
  unknown: 'Unknown reference: no membership is known for this date',
};
/** Why the Atlas map is not shown (the server refuses anything that is not the current map). */
export function atlasStatusText(st) {
  const lg = st && st.last_good, when = lg ? ` The last good map was for ${lg.last_session}; it is not current, so it is not used.` : '';
  switch (st && st.state) {
    case 'disabled': return `The Atlas map is switched off, so R is unavailable.${when}`;
    case 'pending': return `The Atlas map for the latest daily data is being built. The chart appears when it is published.${when}`;
    case 'ready': return 'A newer Atlas map has been published and is loading.';
    case 'stale': case 'failed': return `The Atlas map for the latest daily data could not be built (${st.detail || 'unknown reason'}).${when}`;
    case 'unavailable': return 'The server did not report the Atlas map’s status, so R is unavailable.';
    default: return 'No Atlas map is published yet, so R is unavailable. It is built after the latest daily data is in.';
  }
}

// ---------------------------------------------------------------- the joined model
export const WHY = {
  not_in_rotation: 'not in the Rotation reading',
  not_in_atlas: 'not in the Atlas map',
  sector_mismatch: 'sector differs between Rotation and Atlas',
  membership_mismatch: 'members classified differently by Rotation and Atlas',
  ineligible: 'not eligible at the freeze',
  r_unknown: 'R not supported at the freeze',
  r_contradictory: 'R gate known but no score',
  thin: 'too few valid members (thin)',
  no_r: 'no eligible member with a supported R',
  duplicate: 'identity appears twice',
  no_x: 'no return over this horizon',
};

/** Join the Atlas map and the matching workspace into one record per stock and per sector. Pure. */
export function build(P, reply) {
  const freeze = freezeOf(P), k = P.freezes.length - 1, w = reply.workspace;
  const col = Object.fromEntries(P.columns.map((c, i) => [c, i]));
  const st = (i) => (Number.isInteger(i) ? P.states[i] : null);
  const ws = w.stocks, cells = P.cells;
  const syms = [...new Set([...Object.keys(ws), ...Object.keys(cells)])].sort();
  const stocks = [], badSectors = new Set();
  for (const sym of syms) {
    const s = Object.prototype.hasOwnProperty.call(ws, sym) ? ws[sym] : null;
    const a = Object.prototype.hasOwnProperty.call(cells, sym) ? cells[sym][k] : null;
    const rotSector = sectorId(s?.sector), atlasSector = a ? a[col.sector] || null : null;
    const rec = {
      kind: 'stock', id: sym, name: sym, sector: rotSector || atlasSector, sectorName: s?.sector || null,
      industry: industryId(s?.industry), industryName: s?.industry || null,
      x: { 5: isNum(s?.rs5_pct) ? s.rs5_pct : null, 20: isNum(s?.rs20_pct) ? s.rs20_pct : null },
      R: null, rState: a ? st(a[col.r_state]) : null, eligible: a ? !!a[col.eligible] : null,
      rReason: a && Number.isInteger(a[col.r_reason]) ? (P.reasons || [])[a[col.r_reason]] ?? null : null,
      episodes: a && isNum(a[col.r_episodes]) ? a[col.r_episodes] : null, atlasSector, why: null,
    };
    if (!s) rec.why = 'not_in_rotation';
    else if (!a) rec.why = 'not_in_atlas';
    else if (rotSector && atlasSector && rotSector !== atlasSector) { rec.why = 'sector_mismatch'; badSectors.add(rotSector); badSectors.add(atlasSector); }
    else if (!rec.eligible) rec.why = 'ineligible';
    else if (!KNOWN.has(rec.rState)) rec.why = 'r_unknown';
    else if (!isNum(a[col.R])) rec.why = 'r_contradictory';
    else rec.R = a[col.R];
    stocks.push(rec);
  }
  const rows = new Map(), dup = new Set();
  for (const g of w.groups.sector) { if (rows.has(g.id)) dup.add(g.id); rows.set(g.id, g); }
  const names = new Map((P.sectors || []).map((x) => [x.id, x.name]));
  const ids = [...new Set([...rows.keys(), ...Object.keys(P.sector_points)])].sort();
  const sectors = ids.map((id) => {
    const g = rows.get(id) || null, pt = P.sector_points[id] ? P.sector_points[id][k] : null;
    const rec = {
      kind: 'sector', id, name: g?.name || names.get(id) || id, sector: id, sectorName: g?.name || names.get(id) || id,
      x: { 5: isNum(g?.rs5) ? g.rs5 : null, 20: isNum(g?.x) ? g.x : null }, R: null,
      cov: pt ? { elig: pt.elig, rk: pt.rk, lk: pt.lk, pk: pt.pk, inel: pt.inel } : null,
      valid: g ? g.valid : null, members: g ? g.eligible : null, thin: g ? !!g.thin : null, why: null,
    };
    if (dup.has(id)) rec.why = 'duplicate';
    else if (!g) rec.why = 'not_in_rotation';
    else if (!pt) rec.why = 'not_in_atlas';
    else if (g.thin) rec.why = 'thin';
    else if (badSectors.has(id)) rec.why = 'membership_mismatch';
    else if (!isNum(pt.R)) rec.why = 'no_r';
    else rec.R = pt.R;
    return rec;
  });
  return {
    freeze, session: freeze.session, reference: freeze.reference || 'unknown', evidence: freeze.evidence || null,
    published_at: P.published_at || null, model: P.model?.version || null, source: P.source?.fingerprint || null,
    rotation: { model: w.versions?.model || null, snapshot: w.snapshot?.snapshot_id ?? null, replayed: !!w.snapshot?.replayed },
    ranges: { sectors: isNum(P.ranges?.sectors?.x) ? P.ranges.sectors.x : null, stocks: isNum(P.ranges?.stocks?.x) ? P.ranges.stocks.x : null },
    sectors, stocks, byId: new Map([...sectors, ...stocks].map((r) => [r.kind + ':' + r.id, r])),
  };
}

/** What one scope and horizon draws: plottable points, the axes' half-widths and every exclusion counted. */
export function layer(model, scope, horizon) {
  const recs = model[scope === 'stocks' ? 'stocks' : 'sectors'], points = [], excluded = {};
  const add = (why) => { excluded[why] = (excluded[why] || 0) + 1; };
  for (const r of recs) {
    if (r.why) { add(r.why); continue; }
    if (!isNum(r.x[horizon])) { add('no_x'); continue; }
    points.push({ ...r, X: r.x[horizon], Y: r.R });
  }
  const xHalf = domain(points.map((p) => p.X), { floor: 0.5 });
  const yPub = model.ranges[scope === 'stocks' ? 'stocks' : 'sectors'];
  const yHalf = isNum(yPub) && yPub > 0 ? yPub : domain(points.map((p) => p.Y));
  let beyond = 0;
  for (const p of points) { p.out = Math.abs(p.X) > xHalf || Math.abs(p.Y) > yHalf; if (p.out) beyond++; }
  return { scope, horizon, points, excluded, total: recs.length, xHalf, yHalf, beyond };
}
/** Descriptive position only: which side of each zero line a point sits. */
export function side(X, Y) {
  if (!isNum(X) || !isNum(Y)) return null;
  return (X > 0 ? 'ahead' : X < 0 ? 'behind' : 'level') + '|' + (Y > 0 ? 'above' : Y < 0 ? 'below' : 'zero');
}
/** Members of a focused sector or industry, by the Rotation reply's own classification. */
export function members(model, groupId) {
  if (!groupId) return new Set();
  const key = groupId.startsWith('industry:') ? 'industry' : 'sector';
  return new Set(model.stocks.filter((r) => r[key] === groupId).map((r) => r.id));
}
/** The chart's state machine: what to request and what to show. Pure, so every refusal is testable. */
export function gate({ atlas, picked, ws }) {
  if (!atlas) return { state: 'loading', text: 'Loading the published Atlas map…' };
  if (atlas.kind === 'notReady') return { state: 'refused', text: atlasStatusText(atlas.status) };
  if (atlas.kind === 'error') return { state: 'refused', text: `The Atlas map could not be loaded (${atlas.error?.message || atlas.error || 'unknown error'}).` };
  const P = atlas.map, bad = checkAtlas(P);
  if (bad) return { state: 'refused', text: bad };
  const freeze = freezeOf(P);
  if (picked && picked !== freeze.session) return { state: 'refused', freeze, text: `The chart is published only for the latest completed session, ${freeze.session}. The dashboard date is ${picked}, so the chart is not drawn rather than mix sessions.` };
  const url = workspaceUrl(freeze);
  if (!ws || (!ws.data && !ws.error)) return { state: 'loading', freeze, url, text: `Loading the completed Rotation reading for ${freeze.session}…` };
  if (ws.error) return { state: 'refused', freeze, url, text: ws.error.status === 503 ? 'Rotation has not published its completed reading yet, so X is unavailable.' : `The Rotation reading could not be loaded (${ws.error.message || ws.error.status}).` };
  const wrong = checkWorkspace(ws.data, freeze);
  if (wrong) return { state: 'refused', freeze, url, text: wrong };
  return { state: 'ready', freeze, url };
}
