// The strategy data and parts: the cache, the cards and the trade journal. Setup (setup.js), the alert banner and
// the session runs use the parts exported below; the Short-term and Last 90 pages were removed on 15 Dec 2026.
// Each fetches its own data from the local server and redraws itself; nothing here changes the other tabs.
import { api, h, toast, state, hooks, openStock } from './core.js';

export const cache = {};
export async function load(key, path, ttl = 15000, version = state.version) {
  const c = cache[key];
  if (c && (c.busy || (c.v === version && Date.now() - c.at < ttl))) return c;
  cache[key] = { ...(c || {}), busy: true, v: version };
  try {
    cache[key] = { data: await api(path), at: Date.now(), v: version, busy: false };
  } catch (e) {
    cache[key] = { error: e.message, at: Date.now(), v: version, busy: false };
  }
  hooks.render();
  return cache[key];
}
export function refresh(key) { if (cache[key]) cache[key].at = 0; }
/** The newest intraday strategy run, for Pulse's steady build-up cards. Uses the same cache as this tab, so it costs no extra call. */
export function liveRun() {
  if (!state.day?.overview) load('strategy', '/api/strategy', 20000);
  const c = cache.strategy || {};
  return { live: c.data ? c.data.intraday || null : null, ready: !!c.data, error: c.error || null };
}

// Pulse reads the selected trading session, including after midnight and historical days.
// Reuse the existing strategy cache for today; older sessions have independent keys.
export function sessionLiveRun() {
  const day = String(state.dayKey || '').split('|')[1];
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return { live: null, ready: false, error: 'No trading session selected' };
  const today = day === state.meta?.today_ist;
  const key = today ? 'strategy' : 'strategy-session:' + day;
  const path = today ? '/api/strategy' : '/api/strategy?day=' + encodeURIComponent(day);
  load(key, path, today ? 20000 : 300000);
  const c = cache[key] || {};
  return { live: c.data?.intraday || null, history: c.data?.intraday_history || [], ready: !!c.data, error: c.error || null };
}

export const n = (x, d = 0) => (x === null || x === undefined || Number.isNaN(x) ? '–' : Number(x).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }));
export const pct = (x) => (x === null || x === undefined ? '–' : `${Math.round(x * 100)}%`);
// plan B4: the results event state and the conviction's ingredient coverage, as the card shows them
export const EVENT = { detected: 'results inside the window', verified_none: 'none in the window (verified)', unknown: 'unknown: check the date' };
export const coverageText = (k) => (k.conviction_coverage === null || k.conviction_coverage === undefined ? '–'
  : `${pct(k.conviction_coverage)} of the ingredients${k.conviction_coverage < 1 ? ' (incomplete)' : ''}`);
export const symLink = (k) => h('a', { href: '#', class: 'mq-symlink', title: 'Open the stock card', text: k.symbol, onclick: (ev) => { ev.preventDefault(); openStock(k.tv_symbol || k.symbol, { page: true }); } });
export const sideTag = (s) => h('span', { class: `mq-side ${s || 'none'}`, text: s === 'long' ? 'LONG' : s === 'short' ? 'SHORT' : '—' });
export const prov = () => h('span', { class: 'badge mq-prov', title: 'Not yet validated: odds come from a short history. Paper trade first.', text: 'PROVISIONAL' });
function bar(label, value, max = 100, title) {
  const w = value === null || value === undefined ? 0 : Math.max(0, Math.min(100, (100 * value) / max));
  return h('div', { class: 'mq-bar', title: title || '' }, h('span', { class: 'mq-bar-l', text: label }),
    h('span', { class: 'mq-bar-t' }, h('span', { class: 'mq-bar-f', style: { width: w + '%' } })), h('b', { text: value === null || value === undefined ? '–' : n(value) }));
}

// ============================================================ alerts (red banner)
export function alertBanner() {
  if (!state.day?.overview) load('strategy', '/api/strategy', 20000);
  const c = cache.strategy;
  const al = c && c.data ? (c.data.alerts || []).filter((a) => a.level === 'alert' && a.today) : [];
  if (!al.length) return null;
  return h('div', { class: 'note mq-alert', role: 'alert' }, h('b', { text: `${al.length} open-trade alert${al.length === 1 ? '' : 's'}: ` }),
    h('span', { text: al.slice(0, 3).map((a) => a.message).join(' · ') }),
    h('a', { href: '#strategy', class: 'mq-alert-a', text: 'Open trades' }));
}

// ============================================================ SETUP
// Setup (with everything the old Data tab held) is drawn by setup.js.

export const kv = (k, v) => h('div', { class: 'mq-kv' }, h('span', { text: k }), h('b', { text: v }));

// ============================================================ SHORT-TERM STRATEGY: shared parts
export function swingCard(k, bucket) {
  const why = k.why || {};
  return h('div', { class: 'card mq-card ' + bucket },
    h('div', { class: 'mq-card-h' }, h('b', { class: 'mq-sym' }, symLink(k)), sideTag(k.side), h('span', { class: 'mq-pb', text: k.playbook_name }), h('div', { class: 'grow' }),
      h('span', { class: 'mq-score', title: `Conviction rank (0-100, against every F&O stock-day of the last 60 sessions). The bar for this side is ${n(k.side_threshold)}.`, text: n(k.conviction) })),
    k.intraday ? h('div', { class: 'note warn mq-confirm', text: k.confirm || 'Intraday trigger: confirm it holds into the close' }) : null,
    h('div', { class: 'muted small', text: `${k.sector || ''} · phase ${k.phase || '–'} · tide ${(k.tide || '').replace('_', '-')}` }),
    h('div', { class: 'mq-bars' }, bar('Energy', k.energy), bar('Absorption', k.absorption), bar('Sponsorship', k.sponsorship), bar('Ignition', k.ignition)),
    bucket === 'watch'
      ? h('div', { class: 'mq-trig' }, h('span', { class: 'eyebrow', text: 'What would trigger it' }), h('div', { text: k.trigger_text || '–' }))
      : h('div', {},
        h('div', { class: 'mq-plan' }, kv('Entry', `${n(k.entry, 2)} (reference: tonight's close)`), kv('Stop', n(k.stop, 2)), kv('Target 1', n(k.target1, 2)),
          k.target2 ? kv('Target 2', n(k.target2, 2)) : null, kv('Time stop', `${k.time_stop_sessions} sessions`), kv('R:R', n(k.rr, 2)),
          kv('Odds', k.p !== null && k.p !== undefined ? `${pct(k.p)} (range ${pct(k.p_low)}–${pct(k.p_high)}, break-even ${pct(k.break_even)}, ${k.playbook_cases} independent past cases)` : 'no history'),
          kv('Expected value', k.ev_r !== null && k.ev_r !== undefined ? `${k.ev_r >= 0 ? '+' : ''}${n(k.ev_r, 2)}R` : '–'),
          kv('State', k.state || 'observed'), kv('Coverage', coverageText(k)), kv('Results', EVENT[k.event_state] || '–'),
          kv('Size', k.shares ? `${k.shares} shares, paper (risk ₹${n(k.risk_rupees)}, value ₹${n(k.notional_rupees)})` : (k.not_executed || 'not sized'))),
        h('div', { class: 'mq-plan-r' }, takeButton({ symbol: k.symbol, side: k.side, playbook: k.playbook, entry: k.entry, stop: k.stop, target: k.target1, lots: k.lots, time_exit: `${k.time_stop_sessions} sessions` }))),
    h('details', { class: 'mq-det' }, h('summary', { text: 'Why: the chain' }),
      h('div', { class: 'mq-chain', text: why.odds || '' }), h('div', { class: 'mq-chain', text: why.evidence || '' }),
      why.notes || k.notes ? h('div', { class: 'mq-chain muted', text: why.notes || k.notes }) : null,
      why.readings ? readingsTable(why.readings) : null));
}
export function readingsTable(R) {
  return h('table', { class: 'mq-mini' }, h('tbody', {}, ...Object.entries(R).flatMap(([ing, parts]) => [
    h('tr', {}, h('th', { colspan: 2, text: ing[0].toUpperCase() + ing.slice(1) })),
    ...Object.entries(parts).map(([k, v]) => h('tr', {}, h('td', { text: k.replace(/_/g, ' ') }), h('td', { text: v === null ? 'no data (weight shared out)' : n(v) }))),
  ])));
}
export function openTrades(data) {
  const open = data.trades.filter((t) => t.status === 'open'), closed = data.trades.filter((t) => t.status !== 'open').slice(0, 15);
  const al = data.alerts || [];
  const box = h('div', {});
  if (al.some((a) => a.level === 'alert')) box.append(h('div', { class: 'note mq-alert', role: 'alert' }, h('b', { text: 'ALERT: ' }), al.filter((a) => a.level === 'alert').map((a) => `${a.message} (${a.at.slice(11, 16)})`).join(' · ')));
  box.append(h('div', { class: 'card mq-table-w' }, h('table', { class: 'mq-table' },
    h('thead', {}, h('tr', {}, ...['#', 'Stock', 'Side', 'Playbook', 'Entry', 'Stop', 'Target', 'Lots', 'Live price', 'Checks', ''].map((t) => h('th', { text: t })))),
    h('tbody', {}, ...(open.length ? open.map((t) => h('tr', { class: al.some((a) => a.trade_id === t.trade_id && a.level === 'alert') ? 'mq-bad' : '' },
      h('td', { text: t.trade_id }), h('td', {}, h('b', { text: t.symbol })), h('td', {}, sideTag(t.side)), h('td', { text: t.playbook || '–' }),
      h('td', { text: `${n(t.entry_price, 2)} (${t.entry_date || ''})` }), h('td', { text: n(t.stop, 2) }), h('td', { text: n(t.target, 2) }), h('td', { text: t.lots || '–' }),
      h('td', { text: t.live_price ? `${n(t.live_price, 2)} at ${String(t.live_time).slice(11)}` : '–' }),
      h('td', { class: 'small', text: [...(t.eod_messages || []), ...al.filter((a) => a.trade_id === t.trade_id).map((a) => a.message)].join(' · ') || 'all fine' }),
      h('td', {}, h('button', { type: 'button', class: 'btn sm', onclick: () => closeTrade(t) }, 'Close')))) : [h('tr', {}, h('td', { colspan: 11, class: 'muted', text: 'No open trades. Use “Mark as taken” on a card, or the form below.' }))])))));
  box.append(tradeForm());
  if (closed.length) box.append(h('details', { class: 'mq-det' }, h('summary', { text: `Closed trades (${closed.length} latest)` }),
    h('table', { class: 'mq-table' }, h('tbody', {}, ...closed.map((t) => h('tr', {}, h('td', { text: t.trade_id }), h('td', { text: t.symbol }), h('td', { text: t.side }),
      h('td', { text: `${n(t.entry_price, 2)} → ${n(t.exit_price, 2)}` }), h('td', { text: t.closed_date || '' }),
      h('td', {}, h('button', { type: 'button', class: 'btn sm ghost', onclick: () => post({ action: 'reopen', trade_id: t.trade_id }, 'Trade reopened') }, 'Reopen'))))))));
  return box;
}
async function post(body, okText) {
  try { await api('/api/trade', body); toast(okText); refresh('strategy'); hooks.render(); } catch (e) { toast(`Not saved: ${e.message}`); }
}
function takeButton(p) {
  return h('button', { type: 'button', class: 'btn sm primary', onclick: () => {
    const entry = prompt(`Mark ${p.symbol} ${p.side} as taken.\nYour actual entry price:`, p.entry ?? '');
    if (entry === null) return;
    const lots = prompt('Lots:', p.lots ?? 1);
    if (lots === null) return;
    post({ action: 'take', symbol: p.symbol, side: p.side, playbook: p.playbook, entry_price: entry, stop: p.stop, target: p.target, lots, time_exit: p.time_exit, instrument: 'futures' }, `${p.symbol} marked as taken`);
  } }, 'Mark as taken');
}
function closeTrade(t) {
  const px = prompt(`Close trade #${t.trade_id} ${t.symbol}. Exit price:`, t.live_price ?? '');
  if (px === null) return;
  post({ action: 'close', trade_id: t.trade_id, exit_price: px }, `Trade #${t.trade_id} closed`);
}
function tradeForm() {
  const f = h('form', { class: 'card mq-form' },
    h('div', { class: 'eyebrow', text: 'Add a trade by hand' }),
    ...[['symbol', 'Stock (NSE symbol)', 'text'], ['entry_price', 'Entry', 'number'], ['stop', 'Stop', 'number'], ['target', 'Target', 'number'], ['lots', 'Lots', 'number']].map(([k, l, t]) =>
      h('label', { class: 'mq-f' }, h('span', { text: l }), h('input', { class: 'input', name: k, type: t, step: 'any', required: k !== 'target' }))),
    h('label', { class: 'mq-f' }, h('span', { text: 'Side' }), h('select', { class: 'select', name: 'side' }, h('option', { value: 'long', text: 'Long' }), h('option', { value: 'short', text: 'Short' }))),
    h('label', { class: 'mq-f' }, h('span', { text: 'Playbook' }), h('input', { class: 'input', name: 'playbook', placeholder: 'e.g. btst' })),
    h('button', { type: 'submit', class: 'btn primary', text: 'Save trade' }));
  f.addEventListener('submit', (ev) => { ev.preventDefault(); const fd = Object.fromEntries(new FormData(f)); post({ action: 'take', ...fd }, `${fd.symbol} saved`); });
  return f;
}
