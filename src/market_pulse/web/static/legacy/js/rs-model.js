// Relative Strength workspace: the chart's arithmetic on two published replies. No DOM, no network, no scoring.
//
// Both axes come from one Atlas run (tracker item 14): one universe (the Atlas eligibility at each close), one return
// definition (the Atlas's accepted close-to-close returns) and one freeze.
// X  RS over exactly 5 or 20 sessions, in %: 100 x the sum of daily log returns relative to the equal-weight market of
//    the stocks eligible at the previous close (the one RS kernel, relative_strength.py, run by the Atlas producer).
//    Stocks: /api/rotation/atlas cells[symbol][freeze] columns x5 | x20.
//    Sectors: sector_points[id][freeze].x5 | x20, the median over the same eligible members as the sector's R.
//    Never y (the old radar's acceleration RS5 - RS20 / 4) and never the Rotation workspace's own RS.
// Y  Atlas R: the supported H40 expected-loss episode resilience, dimensionless, unchanged.
//    Stocks: cells[symbol][freeze] column R, used only when the stock is eligible at the freeze and its R gate state is
//    known (positive | not_positive). r_diagnostic is never a coordinate.
//    Sectors: sector_points[id][freeze].R, the median over eligible members with a known R, with its coverage.
// The Rotation workspace supplies names, industries and the sector roster only. It is bound to the same daily
// evidence generation: the Atlas status names the daily Rotation snapshot row its map was built for
// (target.daily_snapshot_id, with the session), and the workspace is requested with clock=daily&date=<freeze>&prepared=1
// and refused unless its meta names that same snapshot row, the same completed session and the daily clock, with every
// marker present and of the right type. A same-day correction writes a new snapshot row, so a map or a workspace from
// before it no longer pairs. The two sides' fingerprints are different things and are never compared with each other.
// Joins: stocks by exact symbol; sectors by canonical id ('sector:' + slug(name), the server's rule on both sides);
// a stock's sector is cross-checked between the two replies. Anything missing, thin or contradictory is counted and
// shown as unavailable, never as zero. Quadrants and signs are descriptive positions, not admissions or R+ claims.

export const CONTRACT = 'MarketPulse.atlas/1';
export const SCOPES = ['sectors', 'stocks'];
export const HORIZONS = [5, 20];
const KNOWN = new Set(['positive', 'not_positive']);
const NEED = ['R', 'r_state', 'sector', 'eligible', 'r_reason', 'r_episodes', 'x5', 'x20'];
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
/** The address of the one workspace reply that may be paired with this freeze. prepared=1: the server answers only
 *  from what the engine has already built (503 {prepared: false} otherwise), so the chart never starts a build. */
export const workspaceUrl = (freeze) => `/api/rotation/workspace?clock=daily&date=${freeze.session}&prepared=1`;
export const STATUS_URL = '/api/rotation/atlas/status';
const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
const isId = (v) => Number.isSafeInteger(v) && v > 0;
/** The Atlas status (GET /api/rotation/atlas/status, its `atlas` object) must be ready, name exactly the map in hand
 *  and name the daily evidence it was built for. Returns { target } or { refused, final }. final: retrying cannot help
 *  until the map or the daily evidence changes (a contract fault, not a state still settling). */
export function checkStatus(st, P) {
  const freeze = freezeOf(P);
  if (!isObj(st) || typeof st.state !== 'string') return { refused: 'The server did not report the Atlas map’s status, so the evidence behind R cannot be checked.', final: true };
  if (st.state !== 'ready') return { refused: atlasStatusText(st), final: false };
  if (st.model_version !== P.model?.version || st.source_fingerprint !== P.source?.fingerprint || st.published_at !== P.published_at)
    return { refused: 'The Atlas status names a different map than the one loaded, so the map is not used until they agree.', final: false };
  const t = st.target;
  if (!isObj(t) || typeof t.session !== 'string') return { refused: 'The Atlas status does not say which daily data its map was built for.', final: true };
  if (t.session !== freeze.session) return { refused: `The Atlas map's freeze is ${freeze.session} but its status names daily data for ${t.session}.`, final: true };
  if (!isId(t.daily_snapshot_id)) return { refused: 'The Atlas status does not name the daily Rotation snapshot its map was built for, so the two axes cannot be shown to share evidence.', final: true };
  return { target: t };
}
/** The Rotation reply must be the very daily evidence the Atlas map was built for: same snapshot row, same completed
 *  session, the daily clock, the date asked for, nothing provisional. Every marker must be present and typed; a
 *  missing one refuses (no silent fallback, no default). */
export function checkWorkspace(reply, freeze, target) {
  const w = reply?.workspace, row = w?.row, c = reply?.clock, m = reply?.meta;
  if (!isObj(reply) || !isObj(w)) return 'The Rotation reply is empty.';
  if (!isObj(c) || typeof c.served !== 'string' || typeof c.provisional !== 'boolean' || typeof c.generation_session !== 'string') return 'The Rotation reply lacks its clock markers (served clock, session, provisional).';
  if (!isObj(m) || typeof m.clock !== 'string' || typeof m.session !== 'string' || typeof m.provisional !== 'boolean' || !isId(m.snapshot_id)) return 'The Rotation reply lacks its snapshot markers (clock, session, provisional, snapshot).';
  if (!isObj(row) || typeof row.session !== 'string' || typeof row.provisional !== 'boolean') return 'The Rotation reply lacks its row markers (session, provisional).';
  if (typeof reply.requested_date !== 'string') return 'The Rotation reply does not echo the date asked for.';
  if (row.session !== freeze.session) return `Rotation answered for ${row.session}, not for the Atlas freeze ${freeze.session}, so the two axes would come from different sessions.`;
  if (reply.requested_date !== freeze.session) return `Rotation answered a request for ${reply.requested_date}, not ${freeze.session}.`;
  if (c.served !== 'daily' || m.clock !== 'daily') return `Rotation served its ${c.served !== 'daily' ? c.served : m.clock} clock, not the completed daily clock.`;
  if (c.provisional || m.provisional || row.provisional) return `Rotation answered with a provisional reading for ${row.session}, not the completed session.`;
  if (c.generation_session !== freeze.session || m.session !== freeze.session) return `Rotation's daily snapshot is for ${m.session}, not for the Atlas freeze ${freeze.session}.`;
  if (target && m.snapshot_id !== target.daily_snapshot_id) return `Rotation's daily snapshot (${m.snapshot_id}) is not the one the Atlas map was built for (${target.daily_snapshot_id}): the daily data changed between them, so the chart waits for both to agree.`;
  if (!isObj(w.stocks)) return 'The Rotation reply has no stock index.';
  if (!Array.isArray(w.groups?.sector)) return 'The Rotation reply has no sector rows.';
  return null;
}
/** One key for the evidence a model was built from: map identity, freeze, and the daily snapshot row. */
export const evidenceKey = (P, target) => [P?.model?.version, P?.source?.fingerprint, P?.published_at, freezeOf(P)?.session, target?.daily_snapshot_id].join('|');
export const REFERENCE = {
  verified: 'Observed reference: the membership on this date was recorded at the time',
  assumed: 'Assumed reference: no membership record for this date, so today’s membership is assumed',
  unknown: 'Unknown reference: no membership is known for this date',
};
// The server's build phases (atlas_publisher.PHASES), as the page names them.
const PHASE = { queued: 'waiting for its turn to read the database', reading: 'reading the database inputs', building: 'building in the background' };
const hhmm = (t) => (typeof t === 'string' && /T\d\d:\d\d/.test(t) ? t.slice(11, 16) : null);
/** Where an unpublished map stands, from the server's own progress note: the session, the phase and since when. */
export function progressText(st) {
  const p = st && st.progress;
  if (!p || typeof p !== 'object' || !PHASE[p.phase]) return '';
  const day = typeof p.target_session === 'string' ? ` for ${p.target_session}` : '', at = hhmm(p.at), q = hhmm(p.queued_at);
  return ` The map${day} is ${PHASE[p.phase]}${at ? ` since ${at}` : ''}${q && q !== at ? `, queued at ${q}` : ''}.`;
}
/** Why the Atlas map is not shown (the server refuses anything that is not the current map). */
export function atlasStatusText(st) {
  const lg = st && st.last_good, when = lg ? ` The last good map was for ${lg.last_session}; it is not current, so it is not used.` : '';
  const retry = st && typeof st.retry === 'string' ? ` ${st.retry}` : '';
  switch (st && st.state) {
    case 'disabled': return `The Atlas map is switched off, so R is unavailable.${when}`;
    case 'pending': return `The Atlas map for the latest daily data is being built. The chart appears when it is published.${progressText(st)}${when}`;
    case 'ready': return 'A newer Atlas map has been published and is loading.';
    case 'stale': case 'failed': return `The Atlas map for the latest daily data could not be built (${st.detail || 'unknown reason'}).${retry}${when}`;
    case 'unavailable': return 'The server did not report the Atlas map’s status, so R is unavailable.';
    default: return `No Atlas map is published yet, so R is unavailable. It is built after the latest daily data is in.${progressText(st)}`;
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
  no_support: 'R given without a positive supported-member count',
  duplicate: 'identity appears twice',
  no_sector: 'no sector in the reply',
  unknown_sector: 'sector not in the Atlas sector list',
  bad_identity: 'id does not match its name',
  bad_eligibility: 'eligibility is not a true or false value',
  bad_state: 'R gate state is not one of the published states',
  bad_flags: 'thin flag or member count is malformed',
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
  const atlasNames = new Map((Array.isArray(P.sectors) ? P.sectors : []).filter((x) => isObj(x) && typeof x.id === 'string').map((x) => [x.id, x.name]));
  const atlasIds = new Set(atlasNames.keys());
  for (const sym of syms) {
    const s = Object.prototype.hasOwnProperty.call(ws, sym) ? ws[sym] : null;
    const a = Object.prototype.hasOwnProperty.call(cells, sym) ? cells[sym][k] : null;
    const rotSector = sectorId(s?.sector), atlasSector = a && typeof a[col.sector] === 'string' && a[col.sector] ? a[col.sector] : null;
    const elig = a ? a[col.eligible] : null, stateIx = a ? a[col.r_state] : null;
    const rec = {
      kind: 'stock', id: sym, name: sym, sector: rotSector || atlasSector, sectorName: s?.sector || null,
      industry: industryId(s?.industry), industryName: s?.industry || null,
      x: { 5: a && isNum(a[col.x5]) ? a[col.x5] : null, 20: a && isNum(a[col.x20]) ? a[col.x20] : null },
      R: null, rState: a ? st(stateIx) : null, eligible: typeof elig === 'boolean' ? elig : null,
      rReason: a && Number.isInteger(a[col.r_reason]) ? (P.reasons || [])[a[col.r_reason]] ?? null : null,
      episodes: a && isNum(a[col.r_episodes]) ? a[col.r_episodes] : null, atlasSector, why: null,
    };
    // a qualified same-session roster: in both replies, one sector each, the same canonical sector on both sides,
    // that sector known to the Atlas map, and typed eligibility and gate state
    if (!s || !isObj(s)) rec.why = 'not_in_rotation';
    else if (!a || !Array.isArray(a)) rec.why = 'not_in_atlas';
    else if (!rotSector || !atlasSector) rec.why = 'no_sector';
    else if (!atlasIds.has(atlasSector)) rec.why = 'unknown_sector';
    else if (rotSector !== atlasSector) { rec.why = 'sector_mismatch'; badSectors.add(rotSector); badSectors.add(atlasSector); }
    else if (typeof elig !== 'boolean') rec.why = 'bad_eligibility';
    else if (!elig) rec.why = 'ineligible';
    else if (stateIx !== null && stateIx !== undefined && !(Number.isInteger(stateIx) && stateIx >= 0 && stateIx < P.states.length)) rec.why = 'bad_state';
    else if (!KNOWN.has(rec.rState)) rec.why = 'r_unknown';
    else if (!isNum(a[col.R])) rec.why = 'r_contradictory';
    else rec.R = a[col.R];
    stocks.push(rec);
  }
  const rows = new Map(), dup = new Set();
  for (const g of w.groups.sector) { if (rows.has(g.id)) dup.add(g.id); rows.set(g.id, g); }
  const names = atlasNames;
  const ids = [...new Set([...rows.keys(), ...Object.keys(P.sector_points)])].sort();
  const sectors = ids.map((id) => {
    const g = rows.get(id) || null, pt = P.sector_points[id] ? P.sector_points[id][k] : null;
    const rec = {
      kind: 'sector', id, name: g?.name || names.get(id) || id, sector: id, sectorName: g?.name || names.get(id) || id,
      x: { 5: isNum(pt?.x5) ? pt.x5 : null, 20: isNum(pt?.x20) ? pt.x20 : null }, R: null,
      cov: pt ? { elig: pt.elig, rk: pt.rk, lk: pt.lk, pk: pt.pk, inel: pt.inel } : null,
      valid: g ? g.valid : null, members: g ? g.eligible : null, thin: g && typeof g.thin === 'boolean' ? g.thin : null, why: null,
    };
    const named = (nm) => typeof nm === 'string' && sectorId(nm) === id;
    // supported coverage must be coherent: a positive count of members with a known R, no more than the eligible
    const support = pt && Number.isInteger(pt.rk) && Number.isInteger(pt.elig) && pt.rk >= 1 && pt.rk <= pt.elig;
    if (dup.has(id)) rec.why = 'duplicate';
    else if (!g) rec.why = 'not_in_rotation';
    else if (!pt) rec.why = 'not_in_atlas';
    else if (!named(g.name) || (names.has(id) && !named(names.get(id)))) rec.why = 'bad_identity';
    else if (typeof g.thin !== 'boolean' || !Number.isInteger(g.valid) || g.valid < 0) rec.why = 'bad_flags';
    else if (g.thin || g.valid < 1) rec.why = 'thin';
    else if (badSectors.has(id)) rec.why = 'membership_mismatch';
    else if (!isNum(pt.R)) rec.why = 'no_r';
    else if (!support) rec.why = 'no_support';
    else rec.R = pt.R;
    return rec;
  });
  return {
    freeze, session: freeze.session, reference: freeze.reference || 'unknown', evidence: freeze.evidence || null,
    published_at: P.published_at || null, model: P.model?.version || null, source: P.source?.fingerprint || null,
    rotation: { model: w.versions?.model || null, snapshot: reply.meta?.snapshot_id ?? null, generated: reply.meta?.as_of || null },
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
/** The chart's state machine: what to show, from the followed Atlas map and the evidence controller's two replies
 *  (rs-evidence.js). Pure, so every refusal is testable. ev = { status, ws, superseded } where status is
 *  {data: atlas status} | {error}, ws is {data} | {error} | {pending: true}, and superseded is a reason text. */
export function gate({ atlas, picked, newest = null, ev = {} }) {
  if (!atlas) return { state: 'loading', text: 'Loading the published Atlas map…' };
  if (atlas.kind === 'notReady') return { state: 'refused', text: atlasStatusText(atlas.status) };
  if (atlas.kind === 'error') return { state: 'refused', text: `The Atlas map could not be loaded (${atlas.error?.message || atlas.error || 'unknown error'}).` };
  const P = atlas.map, bad = checkAtlas(P);
  if (bad) return { state: 'refused', text: bad };
  const freeze = freezeOf(P);
  // The dashboard on its newest stored day, later than the freeze, is treated like today: nothing newer exists, so the
  // latest completed freeze is the reading as of that day (no look-ahead) and is drawn under its own date, with the
  // dashboard date named beside it. Any other dashboard date that is not the freeze's is refused, with a way to jump.
  const lead = picked && picked !== freeze.session && picked === newest && picked > freeze.session ? picked : null;
  if (picked && picked !== freeze.session && !lead) return { state: 'refused', freeze, mismatch: picked, text: `The chart is published only for the latest completed session, ${freeze.session}. The dashboard date is ${picked}, so the chart is not drawn rather than mix sessions.` };
  const url = workspaceUrl(freeze);
  if (ev.superseded) return { state: 'refused', freeze, url, text: ev.superseded };
  const { status, ws } = ev;
  if (!status) return { state: 'loading', freeze, url, text: 'Checking which daily data the Atlas map was built for…' };
  if (status.error) return { state: 'refused', freeze, url, text: status.error.status === 503 ? atlasStatusText(status.error.data?.atlas) : `The Atlas status could not be read (${status.error.message || status.error.status}).` };
  const ok = checkStatus(status.data, P);
  if (ok.refused) return { state: 'refused', freeze, url, text: ok.refused };
  const target = ok.target;
  if (!ws) return { state: 'loading', freeze, url, target, text: `Loading the completed Rotation reading for ${freeze.session}…` };
  if (ws.pending) return { state: 'loading', freeze, url, target, text: `Rotation is still preparing its completed reading for ${freeze.session}. The chart draws when it is ready.` };
  if (ws.error) return { state: 'refused', freeze, url, target, text: ws.error.status === 503 ? 'Rotation has not published its completed reading yet, so X is unavailable.' : `The Rotation reading could not be loaded (${ws.error.message || ws.error.status}).` };
  const wrong = checkWorkspace(ws.data, freeze, target);
  if (wrong) return { state: 'refused', freeze, url, target, text: wrong };
  return { state: 'ready', freeze, url, target, key: evidenceKey(P, target), lead };
}
