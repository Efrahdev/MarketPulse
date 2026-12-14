// Forward Atlas: the map's arithmetic on a published payload (contract MarketPulse.atlas/1). No DOM, no network.
//
// The payload is built once per new daily input on the server (intelligence/atlas.py); this file only reads it.
// It follows the approved prototype's rules (rot.js, pinned revision 11b1c98d…f53c) with the canonical binding:
//   x = R, supported H40 expected-loss episode resilience; y = L, continuous H20 robust peer-relative score.
//   A stock's stage comes from its gate states (positive / not positive), never from the sign of a score.
//   A stock is plotted only when it is eligible and both gate states are known; otherwise it is listed as not
//   plotted with its reason. Sector points are the server's medians (each axis over its own known stocks).
// Units differ by axis, so each axis has its own range (payload.ranges), unlike the prototype's shared range.

export const Q = { lead: 'Leadership', emer: 'Emerging', frag: 'Leader only', none: 'Neither' };
export const QSUB = { lead: 'strong and holding up', emer: 'holding up, not yet strong', frag: 'strong, not holding up', none: 'weak on both' };
export const JOINT = { '++': 'Both positive', '-+': 'Emerging', '?+': 'Resilient · L unknown', '+-': 'Leader only', '+?': 'Leader · R unknown',
  '--': 'Neither · control', '?-': 'Incomplete', '-?': 'Incomplete', '??': 'Unassessable' };
export const QORD = { lead: 0, emer: 1, frag: 2, none: 3 };
export const quad = (L, R) => L == null || R == null ? null : R > 0 ? (L > 0 ? 'lead' : 'emer') : (L > 0 ? 'frag' : 'none');
const STAGE = { 'positive|positive': 'lead', 'not_positive|positive': 'emer', 'positive|not_positive': 'frag', 'not_positive|not_positive': 'none' };
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'], DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
export const WK = 5;          // crossings window: the last five freezes
export const SHOWN = 10;      // freezes on the stepper (the latest ten)
const ARROW = ['→', '↗', '↑', '↖', '←', '↙', '↓', '↘'];
const REF = 1.6;              // the prototype's half-width; drift thresholds are kept in that frame

export function prettySector(id, name) {
  if (name && name !== id) return name;
  const s = String(id || '').replace(/^sector:/, '').replace(/-/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Display aliases for long NSE sector names. IDs and the payload are unchanged; the full name stays in tooltips and
 *  accessible text. Each alias is unique, so a short label never stands for two sectors. */
export const SHORT = {
  'Automobile and Auto Components': 'Auto', 'Fast Moving Consumer Goods': 'FMCG', 'Information Technology': 'IT',
  'Financial Services': 'Financials', 'Oil, Gas & Consumable Fuels': 'Oil & Gas', 'Metals & Mining': 'Metals',
  'Media, Entertainment & Publication': 'Media', 'Consumer Durables': 'Durables', 'Consumer Services': 'Consumer Svcs',
  'Construction Materials': 'Constr. Materials', 'Telecommunication': 'Telecom',
};
export const shortName = name => SHORT[name] || name;

/**
 * Collision-aware label placement. Points never move: each label is placed beside its own point, or further out
 * with a leader line back to it. `list` items: {id, x, y, r (point radius), w, h (measured label size), must}.
 * `obstacles`: boxes [x0, y0, x1, y1] that labels avoid (the points). Returns {placed: [{id, x, y, anchor, box,
 * leader}], dropped: [ids], overlaps: n} where overlaps counts forced labels whose box still touches another label or
 * point. A leader may pass over a point in a dense cluster; it is drawn under the labels.
 */
/** The stored dashboard day for a freeze's own session date ('live|2026-12-01'), chosen as the dashboard chooses its
 *  default day (the first that is not the demo set); null when that date is not stored. Never another date. */
export function freezeDayKey(days, iso) {
  if (!iso || !Array.isArray(days)) return null;
  const same = days.filter(d => d && d.date === iso);
  const d = same.find(x => x.dataset !== 'demo');
  return d ? `${d.dataset}|${d.date}` : null;
}
/** The stock card pinned to that day: no follow ('live'), no scan or window carried over from the current view. */
export function frozenCardHref(base, key, sym) {
  const q = new URLSearchParams({ day: key, sym: String(sym || '').replace(/^NSE:/i, '').trim().toUpperCase() });
  return `${base}#stock?${q.toString().replace(/%7C/gi, '|')}`;
}

export function placeLabels(list, bounds, obstacles = []) {
  const taken = obstacles.map(b => b.slice()), lines = [], placed = [], dropped = [];
  let overlaps = 0;
  const hit = (a, b) => !(a[2] <= b[0] || a[0] >= b[2] || a[3] <= b[1] || a[1] >= b[3]);
  const inside = b => b[0] >= bounds[0] && b[1] >= bounds[1] && b[2] <= bounds[2] && b[3] <= bounds[3];
  const segHits = (l, b) => {      // does segment l cross box b (sampled; boxes are larger than the step)
    for (let t = 0.08; t <= 0.92; t += 0.04) { const x = l[0] + (l[2] - l[0]) * t, y = l[1] + (l[3] - l[1]) * t; if (x > b[0] && x < b[2] && y > b[1] && y < b[3]) return true; }
    return false;
  };
  for (const it of list) {
    const cands = [];
    const near = it.r + 5;
    for (const [dx, dy] of [[1, 0], [-1, 0], [0, -1], [0, 1], [1, -1], [1, 1], [-1, -1], [-1, 1]]) cands.push([dx, dy, near, false]);
    if (it.must) for (const k of [1.9, 2.8, 3.8, 5, 6.5, 8.5, 11]) for (let a = 0; a < 16; a++) { const t = a / 16 * 2 * Math.PI; cands.push([Math.cos(t), Math.sin(t), near * k + 6, true]); }
    let best = null, bestCost = Infinity;
    for (const [dx, dy, dist, far] of cands) {
      const ax = it.x + dx * dist, ay = it.y + dy * dist;
      const x0 = Math.abs(dx) < 0.3 ? ax - it.w / 2 : dx > 0 ? ax : ax - it.w;
      const y0 = Math.abs(dy) < 0.3 ? ay - it.h / 2 : dy > 0 ? ay : ay - it.h;
      const box = [x0, y0, x0 + it.w, y0 + it.h];
      if (!inside(box)) continue;
      const cx = Math.max(box[0], Math.min(it.x, box[2])), cy = Math.max(box[1], Math.min(it.y, box[3]));
      const len = Math.hypot(cx - it.x, cy - it.y) || 1;
      const leader = far ? [it.x + (cx - it.x) / len * it.r, it.y + (cy - it.y) / len * it.r, cx, cy] : null;
      let cost = 0;
      for (const b of taken) if (hit(box, b)) cost += 1e6 + (Math.min(box[2], b[2]) - Math.max(box[0], b[0])) * (Math.min(box[3], b[3]) - Math.max(box[1], b[1]));
      if (leader) { for (const b of taken) if (segHits(leader, b)) cost += 100; for (const l of lines) if (segHits(l, box)) cost += 100; cost += dist * 0.5; }
      if (cost === 0) { best = { box, leader, ax, ay, dx }; bestCost = 0; break; }
      if (cost < bestCost) { best = { box, leader, ax, ay, dx }; bestCost = cost; }
    }
    if (!best || (bestCost >= 1e6 && !it.must) || (!it.must && best.leader)) { dropped.push(it.id); continue; }
    if (bestCost >= 1e6) overlaps++;
    const b = best.box;
    taken.push(b); if (best.leader) lines.push(best.leader);
    placed.push({ id: it.id, x: b[0], y: b[3] - 3, anchor: 'start', box: b, leader: best.leader });
  }
  return { placed, dropped, overlaps };
}

/** The model over one payload. Throws if the payload is not the expected contract. */
export function model(P) {
  if (!P || P.contract !== 'MarketPulse.atlas/1') throw new Error('Unexpected Atlas payload contract');
  const F = P.freezes, N = F.length, IN = N - 1, FW0 = 0;
  // A one-freeze map is the latest-only release: the latest completed EOD freeze and nothing earlier. Every reading
  // that needs an earlier freeze (since, crossings, drift, trails, the headline's changes) is unavailable, not empty.
  const latestOnly = N === 1, I0 = latestOnly ? IN : Math.max(FW0 + 1, IN - SHOWN + 1);
  const ST = P.states, C = P.cells;
  const SECTORS = P.sectors.map(s => { const name = prettySector(s.id, s.name); return { id: s.id, name, short: shortName(name) }; });
  const SECN = Object.fromEntries(SECTORS.map(s => [s.id, s.name]));
  const SECS = Object.fromEntries(SECTORS.map(s => [s.id, s.short]));
  const SYMS = Object.keys(C).sort();

  const cell = (sym, i) => C[sym]?.[i] || null;
  const elig = (sym, i) => !!cell(sym, i)?.[5];
  const secOf = (sym, i) => cell(sym, i)?.[4] || null;
  /** A stock at a freeze: null when not eligible there. q is the gated stage, or null when a gate is unknown. */
  const stk = (sym, i) => {
    const c = cell(sym, i); if (!c || !c[5]) return null;
    const ls = ST[c[2]], rs = ST[c[3]], q = STAGE[ls + '|' + rs] || null;
    return { L: c[0], R: c[1], q: q && c[0] != null && c[1] != null ? q : null, ls, rs };
  };
  const SECP = Object.fromEntries(SECTORS.map(s => [s.id, P.sector_points[s.id]]));
  const sp = (id, i) => SECP[id]?.[i] || null;

  const sinceOf = (get, i) => { const q = get(i); let j = i; while (j - 1 >= FW0 && get(j - 1) === q) j--; return j; };
  const secSince = (id, i) => (latestOnly ? null : sinceOf(k => sp(id, k)?.q ?? null, i));
  const stkSince = (sym, i) => (latestOnly ? null : sinceOf(k => stk(sym, k)?.q ?? null, i));
  const crossOf = (sym, i) => {
    const b = stk(sym, i)?.q; if (!b) return null;
    for (let k = i; k > Math.max(FW0, i - WK); k--) {
      const p = stk(sym, k)?.q, a = stk(sym, k - 1)?.q; if (!p || !a) return null;
      if (p !== a) return p === b ? { k, a, b } : null;
    }
    return null;
  };

  const dateOf = i => F[i]?.session;
  const dl = (i, long) => {
    const s = dateOf(i); if (!s) return '';
    const [y, m, d] = s.split('-').map(Number);
    return long ? `${DOW[new Date(Date.UTC(y, m - 1, d)).getUTCDay()]} ${d} ${MON[m - 1]}` : `${d} ${MON[m - 1]}`;
  };
  /** "Tue 8 Dec 09:15" from the freeze's effective time (IST wall clock as published), or null. */
  const effectiveLabel = i => {
    const e = F[i]?.effective; if (!e) return null;
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(e); if (!m) return null;
    const dt = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
    return `${DOW[dt.getUTCDay()]} ${+m[3]} ${MON[+m[2] - 1]} ${m[4]}:${m[5]}`;
  };

  const range = (mode, drilled) => (mode === 'sectors' && !drilled ? P.ranges.sectors : P.ranges.stocks);
  /** Drift over the last five freezes, judged in the prototype's frame so its thresholds keep their meaning. */
  function drift(p, p5, dom) {
    if (!p || !p5 || p.L == null || p.R == null || p5.L == null || p5.R == null) return null;
    const dx = p.R - p5.R, dy = p.L - p5.L, nx = dx / dom.x * REF, ny = dy / dom.y * REF, s = Math.hypot(nx, ny);
    const g = ARROW[((Math.round(Math.atan2(ny, nx) / (Math.PI / 4)) % 8) + 8) % 8];
    const nq = quad(p.L + dy, p.R + dx), q = p.q;
    let txt;
    if (s < 0.08) txt = 'steady';
    else if (nq !== q) txt = 'heading for ' + Q[nq];
    else {
      const rx = p.R / dom.x * REF, ry = p.L / dom.y * REF;
      const tx = Math.sign(nx) === -Math.sign(rx) && Math.abs(nx) >= 0.05 ? Math.abs(nx) : 0;
      const ty = Math.sign(ny) === -Math.sign(ry) && Math.abs(ny) >= 0.05 ? Math.abs(ny) : 0;
      if (tx || ty) txt = 'edging toward ' + Q[tx >= ty ? quad(p.L, -p.R) : quad(-p.L, p.R)];
      else txt = q === 'none' ? 'weakening' : 'strengthening';
    }
    return { g, sp: s, nq, txt };
  }

  /** The sentence above the map: stage changes of plotted sectors over the last five freezes. */
  function headline(i, em = q => Q[q]) {
    if (latestOnly) {
      const ld = SECTORS.filter(s => sp(s.id, i)?.q === 'lead').map(s => s.name);
      return `Latest freeze only, so stage changes over time are not shown${ld.length ? `; ${ld.join(' and ')} ${ld.length > 1 ? 'are' : 'is'} in ${em('lead')}` : ''}.`;
    }
    const lo = Math.max(FW0 + 1, i - 4), parts = [];
    for (const s of SECTORS) {
      const ch = [];
      for (let k = lo; k <= i; k++) { const a = sp(s.id, k - 1)?.q, b = sp(s.id, k)?.q; if (a && b && a !== b) ch.push(k); }
      if (!ch.length) continue;
      const cur = sp(s.id, i)?.q, prev = sp(s.id, ch[0] - 1)?.q; if (!cur || !prev) continue;
      if (ch.length >= 2) parts.push({ o: 2, k: ch.at(-1), html: `${s.name} is flipping between ${em(prev === cur ? sp(s.id, ch[0]).q : prev)} and ${em(cur)}` });
      else parts.push({ o: QORD[cur] < QORD[prev] ? 0 : 1, k: ch[0], html: `${s.name} ${cur === 'lead' ? 'moved into' : cur === 'none' ? 'slipped to' : 'turned'} ${em(cur)} on ${dl(ch[0])}` });
    }
    parts.sort((a, b) => a.o - b.o || b.k - a.k);
    if (parts.length) return parts.slice(0, 3).map(p => p.html).join('; ') + '.';
    const n = comparable(SECTORS.map(s => k => sp(s.id, k)?.q), i);
    if (!n) return 'Not enough comparable history to tell whether any sector changed stage this week: no sector is plotted on two consecutive freezes.';
    const ld = SECTORS.filter(s => sp(s.id, i)?.q === 'lead').map(s => s.name);
    const among = n < SECTORS.length ? ` among the ${n} of ${SECTORS.length} sectors plotted on consecutive freezes` : '';
    return `No sector changed stage this week${among}${ld.length ? `; ${ld.join(' and ')} ${ld.length > 1 ? 'hold' : 'holds'} ${em('lead')}` : ''}.`;
  }
  /** How many series have a known stage on two consecutive freezes in the last five (a change could be seen). */
  function comparable(series, i) {
    const lo = Math.max(FW0 + 1, i - WK + 1);
    return series.filter(q => { for (let k = lo; k <= i; k++) if (q(k - 1) && q(k)) return true; return false; }).length;
  }

  const reason = c => (c == null ? null : P.reasons[c]);
  /** Why a stock is not on the map at freeze i (or null when it is plotted). */
  function whyNot(sym, i) {
    const c = cell(sym, i); if (!c) return 'no row';
    if (!c[5]) return 'not eligible';
    const ls = ST[c[2]], rs = ST[c[3]], out = [];
    if (!(ls === 'positive' || ls === 'not_positive')) out.push('strength unknown' + (reason(c[6]) ? ': ' + reason(c[6]) : ''));
    if (!(rs === 'positive' || rs === 'not_positive')) out.push('resilience unknown' + (reason(c[7]) ? ': ' + reason(c[7]) : ''));
    return out.length ? out.join('; ') : null;
  }
  /** Why a sector has no point: the side whose median is missing. */
  const secWhy = p => !p ? 'no data' : [p.L == null ? 'no stock with known strength' : null, p.R == null ? 'no stock with supported resilience' : null].filter(Boolean).join(' and ');

  /** Stage totals over every eligible stock at freeze i (unknown = a gate unknown). Sums the sector rings. */
  function totals(i) {
    const all = { lead: 0, emer: 0, frag: 0, none: 0, unk: 0 }; let lk = 0, rk = 0, pk = 0, el = 0;
    for (const s of SECTORS) { const p = sp(s.id, i); if (!p) continue; for (const q in all) all[q] += p.mix[q]; lk += p.lk; rk += p.rk; pk += p.pk; el += p.elig; }
    return { all, tot: el, lk, rk, pk };
  }

  /** Discovery reading of the gates at freeze i (P01 joint states). Signs come from the gate states, never from the
   *  sign of a score: '+' positive, '-' not positive, '?' unknown or ineligible. */
  const sign = c => (ST[c] === 'positive' ? '+' : ST[c] === 'not_positive' ? '-' : '?');
  function disc(sym, i) {
    const c = cell(sym, i); if (!c) return null;
    const pc = i > FW0 ? cell(sym, i - 1) : null;
    const L = sign(c[2]), R = sign(c[3]), eligible = !!c[5];
    const pv = pc ? { L: pc[5] ? sign(pc[2]) : '?', R: pc[5] ? sign(pc[3]) : '?' } : null;
    const union = eligible && (L === '+' || R === '+');
    return { i, L, R, eligible, prev: pv, union, joint: eligible ? JOINT[L + R] : 'Ineligible',
             freshUnion: union && !!pv && pv.L === '-' && pv.R === '-',
             freshRes: eligible && !!pv && pv.R === '-' && R === '+',
             resUnproven: eligible && (!pv || pv.R === '?') && R === '+',
             cohort: eligible && R === '+',      // R+ at this freeze: the pre-open cohort for the next session
             lReason: reason(c[6]), rReason: reason(c[7]), episodes: c[10], rDiag: c[9], Lv: c[0], Rv: c[1] };
  }

  return { P, F, N, IN, FW0, I0, latestOnly, SECTORS, SECN, SECS, SYMS, cell, elig, secOf, stk, sp, secSince, stkSince, crossOf, disc,
           dateOf, dl, effectiveLabel, range, drift, headline, comparable, whyNot, secWhy, reason, totals,
           category: c => (c == null ? null : P.categories[c]) };
}

/** Axis ticks for a half-width d: about four a side, tidy steps; labels keep enough decimals for the step. */
export function ticks(d) {
  const steps = [0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10];
  const step = steps.find(s => s >= d / 5) || Math.ceil(d / 5);
  const dec = step < 0.1 ? 2 : step < 1 ? 1 : 0, out = [];
  for (let k = 1; k * step <= d + 1e-9; k++) out.push(+(k * step).toFixed(6), -(+(k * step).toFixed(6)));
  return { step, dec, values: out.sort((a, b) => a - b) };
}

/** Consecutive runs of a trail [[x, y, k], ...]: a freeze with no point (unknown) breaks the line. */
export function runs(trail) {
  const out = [];
  for (const p of trail) { const r = out.at(-1); if (r && p[2] === r.at(-1)[2] + 1) r.push(p); else out.push([p]); }
  return out;
}

/** Catmull-Rom segments [p1, c1, c2, p2] inside each run only, so no curve or control reaches across a gap. */
export function trailSegments(trail) {
  const segs = [];
  for (const run of runs(trail)) {
    const n = run.length, P = j => run[Math.max(0, Math.min(n - 1, j))], t = 1 / 6;
    for (let j = 1; j < n; j++) {
      const p0 = P(j - 2), p1 = P(j - 1), p2 = P(j), p3 = P(j + 1);
      segs.push([p1, [p1[0] + (p2[0] - p0[0]) * t, p1[1] + (p2[1] - p0[1]) * t],
                 [p2[0] - (p3[0] - p1[0]) * t, p2[1] - (p3[1] - p1[1]) * t], p2]);
    }
  }
  return segs;
}
