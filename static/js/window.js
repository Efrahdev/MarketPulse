// The window: which scans of the day the dashboard reads.
//
//   Up to     every scan from the open to the one in view. The stored day, untouched.
//   Snapshot  only the picked scans (one, a range, or several). windowDay() builds the day as if only those
//             scans existed: every history, count and streak is rebuilt from them alone, so no figure on any tab
//             can still carry candles that were not picked.
//
// The rules for a candle that was NOT picked are the same everywhere:
//   level readings (price %, RVOL, net OI %, PD high / low / VWAP) are read from the picked scan itself;
//   per-candle readings (names up in the candle, unusual OI events, ΔOI) belong to the scan's own candle;
//   running counts (unusual candles so far, peaks, streaks, the 4-candle window) use the picked scans only.
//   While every scan from the open is picked, the stored running counts are used as they are, so a Snapshot of the
//   open to scan t always equals Up to scan t, even where Screener 2's own bar count disagrees with the candle sums.
// With several scans picked, per-candle readings are also added together in `comb` (groups and stocks) for the
// "this candle" cards. Everything here is pure data in, data out, so it can be tested without a page.

export const PAT_DEFAULTS = { shock_min: 200, shock_max_bars: 2, steady_min_bars: 3, steady_min_share: 0.3, window_candles: 4, window_min_bars: 2 };
const isNum = (x) => typeof x === 'number' && Number.isFinite(x);
const take = (arr, P) => P.map((t) => (arr && arr[t] != null ? arr[t] : null));
const sumOf = (xs) => { let s = null; for (const x of xs) if (isNum(x)) s = (s ?? 0) + x; return s; };
/** Group fields that describe one candle's own interval (added together when several candles are picked). */
export const INTERVAL_KEYS = ['i_n', 'i_up', 'i_down', 'i_flat', 'rv_up', 'rv_dn', 'rv_in', 'oi_rise', 'oi_fall', 'oi_in'];
/** Stock fields that describe one candle's own interval. */
export const STOCK_INTERVAL_KEYS = ['add_new', 'red_new', 'dprice', 'drvol', 'doi'];

/** The running counts of one stock over the picked scans P (indices into the stored day), in the server's own rules
 * (analytics.derive_stock): the count of unusual candles, how many candles it covers, the peak reading, the four OI
 * patterns and the signal streaks. Written into dd, which already holds the picked scans' own per-candle values. */
function rebuildRunning(m, mm, dd, pres, P, scans, cfg) {
  const n = P.length, pat = { ...PAT_DEFAULTS, ...(cfg.oi_patterns || {}) }, d = m.d;
  const oi = mm.oi_pct || new Array(n).fill(null), fa = mm.oi_added_pct, fr = mm.oi_reduced_pct;
  const o = { add_k: [], red_k: [], ev_obs: [], ev_den: [], add_pk: [], red_pk: [], add_pk_c: [], red_pk_c: [], pat_shock: [], pat_steady: [], pat_conv: [], pat_unw: [], win_from: [], win_doi: [], win_dadd: [], win_dred: [], bull_streak: [], bear_streak: [] };
  let ka = null, kr = null, cover = 0;
  const read = new Map(); // candle number -> [added %, reduced %] as read by the latest picked scan of that candle
  for (let j = 0; j < n; j++) {
    const t = P[j], sc = scans[t], N = sc.candles, here = !!pres[j];
    const ax = here && fa && isNum(fa[j]) ? fa[j] : null, rx = here && fr && isNum(fr[j]) ? fr[j] : null;
    const both = !!d.ev_both[t];
    if (N >= 1 && !both && (ax != null || rx != null)) read.set(N, [ax, rx]);
    if (t === j) {
      // every scan from the open is picked so far: the stored count is the whole truth. It can be Screener 2's own
      // bar count, which may differ from the sum of the per-candle counts (for example when the screener's count
      // falls, the candle's own count is left blank), so it is taken as it is rather than rebuilt.
      ka = d.add_k[t] ?? null; kr = d.red_k[t] ?? null;
    } else {
      const na = d.add_new[t], nr = d.red_new[t];
      if (isNum(na)) ka = (ka ?? 0) + na;
      if (isNum(nr)) kr = (kr ?? 0) + nr;
    }
    cover += sc.span;
    const src = d.ev_src[t], den = src ? cover : read.size;
    let pa = null, pr = null;
    for (const [c, [x, y]] of read) {
      if (x != null && (!pa || x > pa[0] || (x === pa[0] && c > pa[1]))) pa = [x, c];
      if (y != null && (!pr || y > pr[0] || (y === pr[0] && c > pr[1]))) pr = [y, c];
    }
    o.add_pk[j] = pa ? pa[0] : null; o.add_pk_c[j] = pa ? pa[1] : null;
    o.red_pk[j] = pr ? pr[0] : null; o.red_pk_c[j] = pr ? pr[1] : null;
    o.ev_obs[j] = read.size; o.ev_den[j] = den; o.add_k[j] = ka; o.red_k[j] = kr;
    let shock = false, steady = false, conv = false, unw = false, wf = null, wo = null, wa = null, wr = null;
    if (here && ka != null) {
      shock = o.add_pk[j] != null && o.add_pk[j] >= pat.shock_min && ka <= pat.shock_max_bars;
      steady = den > 0 && ka >= pat.steady_min_bars && ka >= pat.steady_min_share * den;
      let ref = null;
      const target = N - pat.window_candles;
      if (target <= 0) ref = [0, 0, 0, 0]; // the open: nothing counted yet and OI % at zero
      else {
        for (let i = j - 1; i >= 0; i--) {
          const u = P[i];
          if (scans[u].tf !== sc.tf) break;
          if (scans[u].candles <= target) {
            if (pres[i] && oi[i] != null && o.add_k[i] != null && o.red_k[i] != null && d.ev_src[u] === src) ref = [scans[u].candles, oi[i], o.add_k[i], o.red_k[i]];
            break;
          }
        }
      }
      if (ref && oi[j] != null && kr != null) {
        wf = ref[0]; wo = oi[j] - ref[1]; wa = ka - ref[2]; wr = kr - ref[3];
        conv = wo > 0 && wa >= pat.window_min_bars;
        unw = wo < 0 && wr >= pat.window_min_bars;
      }
    }
    o.pat_shock[j] = shock ? 1 : 0; o.pat_steady[j] = steady ? 1 : 0; o.pat_conv[j] = conv ? 1 : 0; o.pat_unw[j] = unw ? 1 : 0;
    o.win_from[j] = wf; o.win_doi[j] = wo; o.win_dadd[j] = wa; o.win_dred[j] = wr;
    const contig = j > 0 && P[j - 1] === t - 1;
    o.bull_streak[j] = d.bull[t] ? (contig && o.bull_streak[j - 1] && pres[j - 1] ? o.bull_streak[j - 1] + 1 : 1) : 0;
    o.bear_streak[j] = d.bear[t] ? (contig && o.bear_streak[j - 1] && pres[j - 1] ? o.bear_streak[j - 1] + 1 : 1) : 0;
  }
  Object.assign(dd, o);
}

function winStock(m, P, scans, cfg) {
  const mm = {};
  for (const k of Object.keys(m.m)) mm[k] = take(m.m[k], P);
  // today's open is read from the last scan that carried it, even one that was not picked
  const open = m.m.day_open;
  if (open) { let c = null; const car = open.map((x) => { if (isNum(x)) c = x; return c; }); mm.day_open = P.map((t) => car[t]); }
  const pres = take(m.pres, P).map((x) => x || 0);
  const dd = {};
  for (const k of Object.keys(m.d)) dd[k] = take(m.d[k], P);
  rebuildRunning(m, mm, dd, pres, P, scans, cfg);
  const out = { ...m, pres, m: mm, d: dd, _real: m };
  if (P.length > 1) out.comb = Object.fromEntries(STOCK_INTERVAL_KEYS.map((k) => [k, sumOf(dd[k])]));
  return out;
}

function winGroup(g, P, stockBy) {
  const members = (g.members || []).map((s) => stockBy[s]).filter(Boolean);
  const series = P.map((t, j) => {
    const x = { ...g.series[t] };
    for (const key of ['add_k', 'red_k']) {
      let s = null, names = 0;
      for (const m of members) if (m.pres[j]) { const q = m.d[key][j]; if (isNum(q)) { s = (s ?? 0) + q; if (q > 0) names++; } }
      x[key] = s; x[key + '_names'] = names;
    }
    return x;
  });
  const out = { ...g, series, _real: g };
  if (P.length > 1) {
    const comb = {};
    for (const k of INTERVAL_KEYS) comb[k] = sumOf(series.map((x) => x[k]));
    comb.i_med = null; // a median of medians would mean nothing
    comb.add_new = sumOf(series.map((x) => x.add_new)); comb.red_new = sumOf(series.map((x) => x.red_new));
    comb.add_new_names = members.filter((m) => m.comb && m.comb.add_new > 0).length;
    comb.red_new_names = members.filter((m) => m.comb && m.comb.red_new > 0).length;
    out.comb = comb;
  }
  return out;
}

/** The day as the picked scans alone see it. P = the picked scans' indices in the stored day, ascending. */
export function windowDay(day, P) {
  const cfg = day.config;
  const scans = P.map((t) => ({ ...day.scans[t] }));
  const stocks = day.stocks.map((m) => winStock(m, P, day.scans, cfg));
  const stockBy = Object.fromEntries(stocks.map((m) => [m.sym, m]));
  const benchmarks = day.benchmarks.map((m) => winStock(m, P, day.scans, cfg));
  const benchBy = Object.fromEntries(benchmarks.map((m) => [m.sym, m]));
  const groups = {};
  for (const lvl of Object.keys(day.groups)) groups[lvl] = Object.fromEntries(Object.entries(day.groups[lvl]).map(([k, g]) => [k, winGroup(g, P, stockBy)]));
  const colScan = new Array(day.cols.length).fill(undefined);
  scans.forEach((x, j) => { if (x.candles >= 1 && x.candles <= day.cols.length) colScan[x.candles - 1] = j; });
  return { ...day, T: P.length, scans, xs: scans.map((x) => x.start), stocks, stockBy, benchmarks, benchBy, groups,
    indices: (day.indices || []).map((ix) => ({ ...ix, b: benchBy[ix.sym] })).filter((ix) => ix.b),
    quality: P.map((t) => day.quality[t]), log: P.map((t) => day.log[t]), colScan, real: P, full: day, multi: P.length > 1 };
}
