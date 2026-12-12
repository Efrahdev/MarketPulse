// Signals tab view model (rulebook v3.0): pure functions from /api/signals replies to the rows the tab draws.
// No DOM and no imports, so tests/test_rulebook_signals_tab.py checks it with node.

export const LANE = {
  A: { label: 'A · leader and resilient', tone: 'up' },
  B: { label: 'B · resilient, not leading', tone: 'mid' },
  C: { label: 'C · resilient, leadership unknown', tone: 'warn' },
};
const CORE = new Set(['rank', 'security_id', 'symbol', 'lane', 'fresh', 'h40_score', 'episodes', 'median_traded_value']);
const CAP_NAME = { crash: 'Crash cap (beta)', volatility: 'Volatility cap', stress: 'Stress regime cap', drawdown: 'Drawdown ladder' };

export const isNum = (x) => typeof x === 'number' && Number.isFinite(x);
export const pct = (x, d = 1) => (isNum(x) ? `${(100 * x).toFixed(d)}%` : '–');
export const signedPct = (x, d = 1) => (isNum(x) ? `${x > 0 ? '+' : x < 0 ? '−' : ''}${Math.abs(100 * x).toFixed(d)}%` : '–');
export const pts = (x, d = 1) => (isNum(x) ? `${x > 0 ? '+' : x < 0 ? '−' : ''}${Math.abs(100 * x).toFixed(d)} pts` : '–');
export function rupees(x) {
  if (!isNum(x)) return '–';
  const a = Math.abs(x);
  const t = a >= 1e7 ? `${(a / 1e7).toFixed(2)} cr` : a >= 1e5 ? `${(a / 1e5).toFixed(2)} L` : Math.round(a).toLocaleString('en-IN');
  return `${x < 0 ? '−' : ''}₹${t}`;
}

/** Days between an ISO session and today's ISO date (null when either is missing). */
export function ageDays(session, today) {
  if (!session || !today) return null;
  return Math.round((Date.parse(today + 'T00:00:00Z') - Date.parse(session + 'T00:00:00Z')) / 864e5);
}

/** Header facts for one evening record ({session, published_at, sha256, verified, body}). */
export function headline(rec, today) {
  const b = rec.body || {}, d = b.decision || {};
  const age = ageDays(rec.session, today);
  const caps = Object.entries(d.caps || {}).map(([k, v]) => ({ key: k, name: CAP_NAME[k] || k, cap: v.cap, why: v.why, binding: k === d.binding }))
    .sort((x, y) => (x.cap ?? 9) - (y.cap ?? 9));
  return {
    session: rec.session, verified: rec.verified === true, age,
    stale: age !== null && age > 4,
    engine: b.engine || '–', equity: d.equity, drawdown: d.drawdown, exposure: d.allowed_exposure,
    binding: CAP_NAME[d.binding] || d.binding || '–', stress: d.stress_state || 'unknown',
    dueSleeve: d.due_sleeve ?? null, dataOk: d.data_ok !== false, caps,
    frozen: (b.freeze || {}).status === 'frozen', freezeNote: (b.freeze || {}).status || 'no freeze record',
    paper: b.paper ? { era: b.paper.era, first: b.paper.first_session, evenings: b.paper.evenings,
      restated: b.paper.restated || [], reviews: b.paper.reviews_recorded ?? 0 } : null,
    buys: (b.orders || []).filter((o) => o.side === 'buy').length,
    sells: (b.orders || []).filter((o) => o.side === 'sell').length,
    notes: b.notes || [],
  };
}

/** Orders, sells first (they free the cash the buys use), then buys in rank order. */
export function orders(rec) {
  const o = [...((rec.body || {}).orders || [])];
  o.sort((x, y) => (x.side === y.side ? (x.rank ?? 1e9) - (y.rank ?? 1e9) : x.side === 'sell' ? -1 : 1));
  return o.map((x) => ({ ...x, value: x.planned_value, laneInfo: LANE[x.lane] || null }));
}

/** The ranked shortlist with each row's logged labels split out (anything beyond the core fields). */
export function shortlist(rec, { lane = 'all', limit = 50 } = {}) {
  const rows = ((rec.body || {}).ranked || []).filter((r) => lane === 'all' || r.lane === lane);
  return rows.slice(0, limit).map((r) => ({
    ...r, laneInfo: LANE[r.lane] || null,
    labels: Object.entries(r).filter(([k, v]) => !CORE.has(k) && v !== null && v !== undefined && typeof v !== 'object')
      .map(([k, v]) => ({ key: k, text: `${k.replace(/_/g, ' ')}: ${isNum(v) ? (Math.abs(v) < 10 ? v.toFixed(2) : Math.round(v)) : v}` })),
  }));
}

export function laneCounts(rec) {
  const out = { A: 0, B: 0, C: 0 };
  for (const r of (rec.body || {}).ranked || []) if (r.lane in out) out[r.lane] += 1;
  return out;
}

/** Challenger books as rows, live first, then by gap to live; with the promotion verdict when present. */
export function challengers(report) {
  const books = (report && report.books) || {};
  const verdict = {};
  for (const v of (report && report.promotion && report.promotion.verdicts) || []) verdict[v.book] = v.status;
  const rows = Object.entries(books).map(([name, s]) => ({
    name, cagr: s.cagr, maxDrawdown: s.max_drawdown, gap: s.cagr_minus_live ?? null, deeper: s.max_drawdown_minus_live ?? null,
    note: s.note || null, status: verdict[name] || (name === 'live' ? 'live book' : name.startsWith('C2') ? 'control' : name === 'C3' ? 'benchmark' : null),
  }));
  rows.sort((a, b) => (a.name === 'live' ? -1 : b.name === 'live' ? 1 : (b.gap ?? -9) - (a.gap ?? -9)));
  const fam = report && report.promotion && report.promotion.family_check;
  return { rows, family: fam || null, notes: (report && report.notes) || [] };
}

/** Matched comparisons, one row per lens and horizon; `signal` only when the adjusted p is below 5% and the
 * estimate is outside the minimum detectable effect. */
export function matched(rows) {
  return (rows || []).map((r) => ({
    lens: r.lens.replace(/_/g, ' '), horizon: r.horizon, estimate: r.estimate, se: r.se, q: r.p_adjusted,
    dates: r.dates, effective: r.effective_dates, pairs: r.pairs_matched, keys: (r.keys || []).join(', '),
    underpowered: r.underpowered !== false,
    signal: isNum(r.p_adjusted) && r.p_adjusted < 0.05 && r.underpowered === false,
  }));
}

/** The paper book after tonight's close: holdings by value, with cash and the invested share. */
export function holdings(rec) {
  const book = (rec.body || {}).book || {};
  const rows = [...(book.positions || [])].sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
  const invested = rows.reduce((t, r) => t + (isNum(r.value) ? r.value : 0), 0);
  const total = invested + (isNum(book.cash) ? book.cash : 0);
  return { rows: rows.map((r) => ({ ...r, laneInfo: LANE[r.lane] || null, weight: total > 0 && isNum(r.value) ? r.value / total : null })),
    cash: book.cash ?? null, invested, share: total > 0 ? invested / total : null };
}

const WATCH = { 'L+R-': 'Leader without resilience', 'L+R?': 'Leader, resilience not yet measurable' };
/** Leaders never bought (R3 watch list). */
export function watch(rec) {
  return (((rec.body || {}).watch) || []).filter((w) => w && typeof w === 'object')
    .map((w) => ({ ...w, label: WATCH[w.state] || w.state }));
}

/** The last nightly attempt from /api/signals/status: whether the shown evening is stale and why. */
export function nightly(status) {
  const n = (status && status.nightly) || null;
  if (!n) return { known: false, stale: false, text: null };
  const when = n.session ? ` for ${n.session}` : '';
  const text = n.status === 'failed' ? `Tonight’s run${when} failed, so the evening shown is the last good one. ${n.message || ''}`.trim()
    : n.status === 'waiting' ? (n.message || 'The paper log is waiting for its history.')
      : status.stale ? `A newer run${when} finished but its evening is not published.` : null;
  return { known: true, stale: status.stale === true, failed: n.status === 'failed', waiting: n.status === 'waiting',
    text, restated: n.restated || [], overBudget: n.over_budget === true, seconds: n.seconds ?? null };
}
