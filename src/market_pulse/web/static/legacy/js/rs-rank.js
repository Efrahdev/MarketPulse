// Relative Strength: ranking, pinning and peer comparison (15 Dec 2026). Pure functions over the joined model that
// rs-model.js builds; nothing here fetches, caches market data or changes a record. Presentation state (sort, pins,
// the reference peer) lives in rotation.js's rvState and is passed in.
//
// Units, as published: RS 5D / RS 20D are equal-weight-market-relative LOG returns in percent (Atlas map x5, x20;
// sectors the members' median). A difference of two of them is a difference of log returns, in percentage points of log return
// ("log pp"), never an ordinary percentage return. Atlas R (H40 expected-loss episode resilience) is a robust,
// MAD-scaled score with no unit; R above 0 is the published R+ gate (atlas.py: "R+ needs a supported score above
// zero"), so 0 is the only boundary drawn on that axis.
import { isNum, WHY } from './rs-model.js';

export const METRICS = {
  rs5: { key: 'rs5', label: 'RS 5D', long: 'Relative strength over 5 sessions', unit: '%', diffUnit: 'log pp' },
  rs20: { key: 'rs20', label: 'RS 20D', long: 'Relative strength over 20 sessions', unit: '%', diffUnit: 'log pp' },
  R: { key: 'R', label: 'Atlas R', long: 'Atlas R, H40 loss resilience', unit: '', diffUnit: 'R' },
};
export const SORTABLE = ['rs5', 'rs20', 'R'];
export const MAX_PINS = 4;

// Why a record has no value, by side. A reason on the Atlas side (R) leaves the Rotation side's returns valid, as the
// workspace published them; any reason about identity, membership or the Rotation reply itself withholds every value.
const R_ONLY = new Set(['not_in_atlas', 'ineligible', 'r_unknown', 'r_contradictory', 'no_r', 'no_support']);

/** The value a record carries for one metric, or null (shown as N/A), with the reason when it is null. */
export function cell(rec, key) {
  if (!rec) return { v: null, why: 'not in this reading' };
  if (key === 'R') {
    if (rec.why) return { v: null, why: WHY[rec.why] || rec.why };
    return isNum(rec.R) ? { v: rec.R, why: null } : { v: null, why: 'no R' };
  }
  if (rec.why && !R_ONLY.has(rec.why)) return { v: null, why: WHY[rec.why] || rec.why };
  const hz = key === 'rs5' ? 5 : 20, v = rec.x ? rec.x[hz] : null;
  return isNum(v) ? { v, why: null } : { v: null, why: WHY.no_x };
}
export const value = (rec, key) => cell(rec, key).v;

/** One comparator for every RS ordering on the page. Finite values first, in the asked direction, on the raw number
 *  (never a formatted or rounded one); missing and non-finite values last in both directions; ties broken by the
 *  stable entity id, ascending, so the order never depends on the input order. */
export function comparator(key, dir = 'desc', rec = (x) => x) {
  const sign = dir === 'asc' ? 1 : -1;
  return (a, b) => {
    const ra = rec(a), rb = rec(b), va = value(ra, key), vb = value(rb, key), fa = isNum(va), fb = isNum(vb);
    if (fa !== fb) return fa ? -1 : 1;
    if (fa && va !== vb) return sign * (va < vb ? -1 : 1);
    const ia = ra ? ra.id : a.id, ib = rb ? rb.id : b.id;
    return ia < ib ? -1 : ia > ib ? 1 : 0;
  };
}
/** The sort state, made valid: a known column and a direction (default RS 20D, highest first). */
export const cleanSort = (sort) => ({ key: SORTABLE.includes(sort?.key) ? sort.key : 'rs20', dir: sort?.dir === 'asc' ? 'asc' : 'desc' });
/** A sorted copy; the input (the shared model's array) is never reordered. rec reads the record from an item. */
export const sorted = (rows, sort, rec) => { const s = cleanSort(sort); return rows.slice().sort(comparator(s.key, s.dir, rec)); };

/** The next state of a header press: a new column starts descending (strongest first); the same column flips. */
export const nextSort = (sort, key) => (sort && sort.key === key ? { key, dir: sort.dir === 'desc' ? 'asc' : 'desc' } : { key, dir: 'desc' });

/** Pins for one universe after a toggle: at most MAX_PINS, order kept (the first is the default reference). */
export function togglePin(pins, id) {
  const list = Array.isArray(pins) ? pins.filter((x) => typeof x === 'string') : [];
  if (list.includes(id)) return list.filter((x) => x !== id);
  return list.length >= MAX_PINS ? list : [...list, id];
}

/** Pinned identities resolved against the reading on screen. An id that the reading does not carry stays pinned and
 *  shows N/A with its reason, so a date or horizon change never silently swaps one entity for another. */
export function resolvePins(model, scope, pins) {
  const kind = scope === 'stocks' ? 'stock' : 'sector';
  return (Array.isArray(pins) ? pins : []).map((id, i) => {
    const rec = model ? model.byId.get(kind + ':' + id) || null : null;
    return { id, n: i + 1, rec, name: rec ? (kind === 'sector' ? rec.name : rec.id) : id, missing: !rec };
  });
}

/** Signed differences of each peer against the reference peer, metric by metric, in the metric's own unit. Every peer
 *  comes from the one reading on screen (one Atlas freeze, one daily snapshot, one benchmark), so the only reason a
 *  difference is N/A is a missing value on either side, named. */
export function compare(model, scope, pins, refId) {
  const peers = resolvePins(model, scope, pins);
  const ref = peers.find((p) => p.id === refId) || peers[0] || null;
  const rows = peers.map((p) => {
    const out = { ...p, isRef: !!ref && p.id === ref.id, vals: {}, diffs: {} };
    for (const key of SORTABLE) {
      const a = cell(p.rec, key), r = ref ? cell(ref.rec, key) : { v: null, why: 'no reference' };
      out.vals[key] = a;
      if (out.isRef) out.diffs[key] = { v: null, why: 'reference' };
      else if (!isNum(a.v)) out.diffs[key] = { v: null, why: a.why };
      else if (!isNum(r.v)) out.diffs[key] = { v: null, why: `reference: ${r.why}` };
      else out.diffs[key] = { v: a.v - r.v, why: null };
    }
    return out;
  });
  return { ref: ref ? ref.id : null, rows, session: model ? model.session : null, snapshot: model ? model.rotation.snapshot : null };
}

/** The first five seconds: who leads and lags on the shown horizon, and whether the leaders also have R above 0.
 *  Over every record the ledger ranks (a stock with a valid RS but no Atlas R still leads or lags; it only cannot be
 *  counted as having R above 0). Counts and names only, in the order of the shown value; no score, blend or
 *  recommendation. Items come back as copies of the record with X (the shown RS) and Y (R, or null). */
export function glance(recs, horizon, n = 5) {
  const key = horizon === 5 ? 'rs5' : 'rs20';
  const valid = recs.filter((r) => isNum(value(r, key)));
  const wrap = (r) => ({ ...r, X: value(r, key), Y: value(r, 'R') });
  const hasR = (r) => { const y = value(r, 'R'); return isNum(y) && y > 0; };
  const desc = valid.slice().sort(comparator(key, 'desc'));
  const ahead = valid.filter((r) => value(r, key) > 0), aheadR = ahead.filter(hasR);
  const top = desc.slice(0, Math.min(10, desc.length));
  return { key, lead: desc.slice(0, n).map(wrap), lag: valid.slice().sort(comparator(key, 'asc')).slice(0, n).map(wrap),
    ahead: ahead.length, aheadR: aheadR.length, total: valid.length, topR: top.filter(hasR).length, top: top.length,
    candidates: desc.filter((r) => value(r, key) > 0 && hasR(r)).slice(0, n).map(wrap) };
}
