// The stock tray: click any stock anywhere and its card slides in from the right.
// Top: the weekly picture (last 5 sessions, from the nightly run): one of five categories, why, and each day's
// price, VWAP, previous-day levels, delivery and OI. Below: today so far (the newest scans) and its live signals.
import { api, h, state } from './core.js';
import { intelModule } from './stockintel.js';

const CAT = {
  'Strong bullish': 'sbull', Bullish: 'bull', Range: 'range', Bearish: 'bear', 'Strong bearish': 'sbear',
};
const n = (x, d = 0) => (x === null || x === undefined || Number.isNaN(x) ? '–' : Number(x).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }));
const sg = (x, d = 1) => (x === null || x === undefined ? '–' : `${x > 0 ? '+' : ''}${n(x, d)}`);
const yes = (b, t, f) => (b === null || b === undefined ? h('span', { class: 'muted', text: '–' }) : h('span', { class: b ? 'up' : 'down', text: b ? t : f }));
const BUILD = { price_up_oi_up: ['Long BU', 'up', 'Long build-up: price up, OI up'], price_down_oi_up: ['Short BU', 'down', 'Short build-up: price down, OI up'], price_up_oi_down: ['Covering', 'up', 'Short covering: price up, OI down'], price_down_oi_down: ['Unwinding', 'down', 'Long unwinding: price down, OI down'] };

let current = null, currentTv = null;
export async function renderTray(sym, el, head, {standalone=false}={}) {
  current = sym; currentTv = sym;
  if (!standalone && window.__mpTrayReady) window.__mpTrayReady(sym);
  head.replaceChildren(h('div', { class: 'sheet-t', text: sym }), h('div', { class: 'sheet-s', text: 'Loading the weekly picture…' }));
  el.replaceChildren();
  let d;
  try { d = await api(`/api/card?sym=${encodeURIComponent(sym)}`); } catch (e) {
    if (current === sym) el.replaceChildren(h('div', { class: 'note warn', text: `Could not load the card: ${e.message}` }));
    return;
  }
  if (current !== sym) return;
  currentTv = d.tv_symbol || sym;
  if (!standalone && window.__mpTrayReady) window.__mpTrayReady(currentTv);
  const w = d.weekly;
  head.replaceChildren(
    h('div', { class: 'mpt-h' }, h('div', { class: 'sheet-t', text: d.symbol }),
      w ? h('span', { class: `mpt-cat ${CAT[w.category] || ''}`, text: w.category || 'No category' }) : null,
      w ? h('span', { class: 'mpt-score', title: 'Weekly score, −100 (strongly bearish) to +100 (strongly bullish)', text: sg(w.score, 0) }) : null),
    h('div', { class: 'sheet-s', text: w ? `${w.sector || ''} · last ${w.days.length} sessions to ${w.as_of}` : 'No weekly card yet: it is built by the nightly run.' }));
  const parts = [];
  if (w) {
    parts.push(h('div', { class: 'mpt-sum' },
      kv('Week', `${sg(w.week_move_pct, 2)}%`), kv('Range', w.range_atr ? `${n(w.range_atr, 1)} ATR` : '–'),
      kv('High / low', `${n(w.week_high, 2)} / ${n(w.week_low, 2)}`), kv('20-day avg', n(w.sma20, 2))));
    parts.push(h('ul', { class: 'mpt-why' }, ...w.why.map((t) => h('li', { text: t }))));
    parts.push(h('div', { class: 'mpt-reads' }, ...Object.entries(w.readings).map(([k, v]) => dbar(k.replace('_', '-'), v))));
    parts.push(h('div', { class: 'eyebrow', text: 'Day by day' }));
    parts.push(h('div', { class: 'mpt-tw' }, h('table', { class: 'mq-table mpt-t' },
      h('thead', {}, h('tr', {}, ...[['Day'], ['Close'], ['%', 'Change on the day'], ['VWAP', 'Close against the day’s VWAP'], ['20d', 'Close against the 20-day average'], ['Delivery', 'Delivery % and against its 20-day normal'], ['OI %', 'Futures OI change'], ['Futures', 'Build-up type'], ['Steady', 'Steady OI build-up: side and score (★ = strong)'], ['L90', 'Last 90: side and score']].map(([t, ti]) => h('th', { text: t, title: ti || '' })))),
      h('tbody', {}, ...w.days.slice().reverse().map((r) => {
        const b = BUILD[r.buildup] || null;
        return h('tr', {},
          h('td', { text: r.date.slice(5) }), h('td', { text: n(r.close, 2) }),
          h('td', { class: r.ret_pct > 0 ? 'up' : r.ret_pct < 0 ? 'down' : '', text: sg(r.ret_pct, 2) }),
          h('td', {}, yes(r.above_vwap, '▲', '▼')), h('td', {}, yes(r.above_sma20, '▲', '▼')),
          h('td', { title: 'Delivery % (and against its 20-day normal)', text: r.delivery_pct === null ? '–' : `${n(r.delivery_pct, 0)}% · ${n(r.deliv_vs_normal, 1)}x` }),
          h('td', { text: sg(r.oi_chg_pct, 1) }),
          h('td', {}, b ? h('span', { class: b[1], title: b[2], text: b[0] }) : '–'),
          h('td', {}, r.steady ? h('span', { class: r.steady.strong ? (r.steady.side === 'long' ? 'up' : 'down') : 'muted', text: r.steady.side ? `${r.steady.side === 'long' ? 'L' : 'S'} ${n(r.steady.score)}${r.steady.strong ? '★' : ''}` : '–' }) : '–'),
          h('td', {}, r.last90 && r.last90.side ? h('span', { class: r.last90.qualifies ? (r.last90.side === 'long' ? 'up' : 'down') : 'muted', text: `${r.last90.side === 'long' ? 'L' : 'S'} ${n(r.last90.score)}` }) : '–'));
      })))));
  }
  // today so far
  const t = d.today || [];
  if (t.length) {
    const now = t[t.length - 1];
    parts.push(h('div', { class: 'eyebrow mpt-gap', text: `Today so far · ${d.today_date} · ${now.time} scan (${d.today_interval} min)` }));
    parts.push(h('div', { class: 'mpt-sum' },
      kv('Price', `${n(now.close, 2)} (${sg(now.price_pct, 2)}%)`),
      kv('Against VWAP', now.vwap ? (now.close > now.vwap ? `above ${n(now.vwap, 2)}` : `below ${n(now.vwap, 2)}`) : '–'),
      kv('Previous day', now.pd_high ? (now.close > now.pd_high ? 'above its high' : now.close < now.pd_low ? 'below its low' : 'inside its range') : '–'),
      kv('Day ΔOI', now.day_doi === null || now.day_doi === undefined ? '–' : `${sg(now.day_doi / 1e5, 1)} lakh (${sg(now.oi_pct, 2)}%)`),
      kv('RVOL', now.rvol_pct ? `${n(now.rvol_pct)}%` : '–'),
      kv('Above-average OI candles', n(now.oi_added_bars))));
    parts.push(spark(t));
  } else {
    parts.push(h('div', { class: 'note', text: 'No scan for this stock today yet.' }));
  }
  if (d.steady) {
    const s = d.steady;
    parts.push(h('div', { class: 'eyebrow mpt-gap', text: `Steady OI build-up · ${d.intraday_as_of || ''} run` }));
    parts.push(h('div', { class: 'mpt-sum' },
      kv('Side', s.side ? s.side.toUpperCase() : 'none'), kv('Score', `${n(s.score)}${s.strong ? ' · STRONG' : ''}`),
      kv('Above-average candles', `${s.added_candles} of ${s.usable_candles}`), kv('OV against usual', s.ov_vs_usual ? `${n(s.ov_vs_usual, 2)}x` : '–'),
      kv('Price agrees', s.price_ok === null ? '–' : s.price_ok ? 'yes' : 'no'), kv('Net OI', s.net_units === null ? '–' : `${n(s.net_units, 1)} avg candles`)));
    if (s.notes && s.notes.length) parts.push(h('div', { class: 'note', text: s.notes.join(' · ') }));
  }
  if (d.signals && d.signals.length) {
    parts.push(h('div', { class: 'eyebrow mpt-gap', text: 'Strategy signals today' }));
    parts.push(h('ul', { class: 'mpt-why' }, ...d.signals.map((k) => h('li', {},
      h('b', { text: `${k.playbook_name} (${k.side})` }), ` · conviction rank ${n(k.conviction)} · `,
      h('span', { class: 'muted', text: k.decision === 'act' ? 'ACT' : k.reject_reason || k.trigger_text || '' })))));
  }
  parts.push(h('div', { class: 'mpt-foot' },
    h('span', { class: 'muted small', text: 'Weekly picture: rebuilt every night from the last 5 sessions. Provisional. “Full page” at the top opens the stock’s own page.' })));
  // the same momentum intelligence module as the full stock card (7 Dec 2026, rotation rebuild)
  parts.push(intelModule(sym));
  el.replaceChildren(...parts);
}
const kv = (k, v) => h('div', { class: 'mq-kv' }, h('span', { text: k }), h('b', { text: v }));
function dbar(label, v) {
  const w = v === null || v === undefined ? 0 : Math.min(50, Math.abs(v) * 50);
  return h('div', { class: 'mpt-db', title: `${label}: ${v === null || v === undefined ? 'no data' : sg(v, 2)} (−1 bearish to +1 bullish)` },
    h('span', { class: 'mpt-db-l', text: label }),
    h('span', { class: 'mpt-db-t' }, h('i', { class: v > 0 ? 'up' : 'down', style: { width: `${w}%`, [v > 0 ? 'left' : 'right']: '50%' } })),
    h('b', { text: v === null || v === undefined ? '–' : sg(v, 1) }));
}
function spark(t) {
  const xs = t.map((x) => x.close).filter((x) => x !== null && x !== undefined);
  if (xs.length < 2) return h('span');
  const W = 460, H = 56, lo = Math.min(...xs), hi = Math.max(...xs), rg = hi - lo || 1;
  const pts = xs.map((x, i) => `${(i * W) / (xs.length - 1)},${H - 4 - ((x - lo) * (H - 8)) / rg}`).join(' ');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'mpt-spark'); svg.setAttribute('aria-hidden', 'true');
  const vw = t[t.length - 1].vwap;
  if (vw) { const y = H - 4 - ((vw - lo) * (H - 8)) / rg; const l = document.createElementNS(svg.namespaceURI, 'line'); l.setAttribute('x1', 0); l.setAttribute('x2', W); l.setAttribute('y1', y); l.setAttribute('y2', y); l.setAttribute('class', 'vw'); svg.append(l); }
  const p = document.createElementNS(svg.namespaceURI, 'polyline'); p.setAttribute('points', pts); svg.append(p);
  return h('div', { class: 'mpt-sp', title: 'Price through today (the dashed line is today’s VWAP)' }, svg);
}
export const trayState = () => currentTv;
export { state };
