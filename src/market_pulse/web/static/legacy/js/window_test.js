// Self-check for the window (window.js). Run in the page console:
//   (await import('/static/js/window_test.js')).run()
// 1. Up to = Snapshot of every scan from the open: windowDay(day, [0..a]) must give, field by field, the very
//    figures the server stored for scan a (and every scan before it). Any difference is a bug in the window.
// 2. Snapshot rules: running counts use the picked scans only; per-candle readings add up across picks.
import { state } from './core.js';
import { windowDay, STOCK_INTERVAL_KEYS } from './window.js';

const isNum = (x) => typeof x === 'number' && Number.isFinite(x);
const norm = (x) => (x === true ? 1 : x === false ? 0 : x === undefined ? null : x);
const eq = (x, y) => {
  x = norm(x); y = norm(y);
  if (isNum(x) && isNum(y)) return Math.abs(x - y) <= 1e-9 * Math.max(1, Math.abs(x), Math.abs(y));
  return JSON.stringify(x) === JSON.stringify(y);
};

export function run(day = state.day, { maxErr = 40 } = {}) {
  const errs = [], err = (s) => { if (errs.length < maxErr) errs.push(s); };
  let checks = 0;
  const T = day.T;
  // ---- 1. prefix equality
  for (let a = 0; a < T; a++) {
    const P = [...Array(a + 1).keys()], w = windowDay(day, P);
    for (const [list, wl] of [[day.stocks, w.stocks], [day.benchmarks, w.benchmarks]]) {
      list.forEach((m, i) => {
        const x = wl[i];
        for (const k of Object.keys(m.d)) for (let j = 0; j <= a; j++) { checks++; if (!eq(x.d[k][j], m.d[k][j])) err(`a=${a} ${m.sym} d.${k}[${j}] window=${JSON.stringify(x.d[k][j])} stored=${JSON.stringify(m.d[k][j])}`); }
        for (const k of Object.keys(m.m)) for (let j = 0; j <= a; j++) {
          if (k === 'day_open') continue; // carried forward by design
          checks++; if (!eq(x.m[k][j], m.m[k][j])) err(`a=${a} ${m.sym} m.${k}[${j}]`);
        }
        for (let j = 0; j <= a; j++) { checks++; if (!eq(x.pres[j], m.pres[j] || 0)) err(`a=${a} ${m.sym} pres[${j}]`); }
      });
    }
    for (const lvl of Object.keys(day.groups)) for (const [key, g] of Object.entries(day.groups[lvl])) {
      const wg = w.groups[lvl][key];
      for (let j = 0; j <= a; j++) for (const k of Object.keys(g.series[j] || {})) {
        checks++;
        if (!eq(wg.series[j][k], g.series[j][k])) err(`a=${a} ${lvl}/${key} series[${j}].${k} window=${JSON.stringify(wg.series[j][k])} stored=${JSON.stringify(g.series[j][k])}`);
      }
    }
    checks++; if (w.T !== a + 1 || w.xs.length !== a + 1) err(`a=${a} T/xs length`);
  }
  // ---- 2. Snapshot rules
  const picksList = [];
  for (let t = 0; t < T; t++) picksList.push([t]);
  if (T >= 3) picksList.push([T - 3, T - 2, T - 1], [0, T - 1], [1, Math.floor(T / 2), T - 1].filter((x, i, s) => x < T && s.indexOf(x) === i));
  for (const P of picksList) {
    const w = windowDay(day, P), n = P.length - 1;
    w.stocks.forEach((x) => {
      const m = x._real;
      for (const [kind, k] of [['add', 'add_k'], ['red', 'red_k']]) {
        // the scans picked from the open onwards keep the stored count; each later pick adds its own candle
        let s = null, i = 0;
        while (i < P.length && P[i] === i) i++;
        if (i) s = m.d[k][i - 1] ?? null;
        for (const t of P.slice(i)) if (isNum(m.d[kind + '_new'][t])) s = (s ?? 0) + m.d[kind + '_new'][t];
        checks++; if (!eq(x.d[k][n], s)) err(`picks ${P} ${m.sym} ${k}=${x.d[k][n]} expected ${s}`);
      }
      for (const k of ['price_pct', 'oi_pct', 'rvol_pct']) if (m.m[k]) { checks++; if (!eq(x.m[k][n], m.m[k][P[n]])) err(`picks ${P} ${m.sym} ${k}`); }
      if (P.length > 1) for (const k of STOCK_INTERVAL_KEYS) {
        let s = null; for (const t of P) if (isNum(m.d[k][t])) s = (s ?? 0) + m.d[k][t];
        checks++; if (!eq(x.comb[k], s)) err(`picks ${P} ${m.sym} comb.${k}`);
      }
    });
    for (const lvl of Object.keys(w.groups)) for (const [key, g] of Object.entries(w.groups[lvl])) {
      const mem = (g.members || []).map((s) => w.stockBy[s]).filter(Boolean);
      let s = null; for (const m of mem) if (m.pres[n] && isNum(m.d.add_k[n])) s = (s ?? 0) + m.d.add_k[n];
      checks++; if (!eq(g.series[n].add_k, s)) err(`picks ${P} ${lvl}/${key} add_k`);
    }
  }
  const out = { day: `${day.dataset}/${day.date}`, scans: T, checks, failures: errs.length, errs };
  console.log('[window_test]', JSON.stringify(out, null, 1));
  return out;
}
