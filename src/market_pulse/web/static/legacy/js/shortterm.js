// Short-term strategy page: the nightly swing engine (from the close, with delivery) and the same engine re-run on
// every intraday scan (live). Four views: Live now, From the close, Trades, Odds and limits. Every list is a table
// that sorts on any column and filters by side, playbook and name. The page only reads /api/strategy (the same
// cache as the alert banner); it changes no data and does not follow the Pulse time window.
import { api, h, toast, hooks, store, v, mixc, isNum, hover, icon, ICON } from './core.js';
import { cache, load, refresh, n, pct, symLink, sideTag, prov, swingCard, readingsTable, openTrades, EVENT, coverageText } from './strategy.js';

// ---------------------------------------------------------------- page state (kept across redraws and reloads)
const VIEWS = [['live', 'Live now'], ['close', 'From the close'], ['trades', 'Trades'], ['odds', 'Odds and limits']];
const ST = {
  view: VIEWS.some(([k]) => k === store.get('st.view')) ? store.get('st.view') : 'live',
  sort: store.get('st.sort', {}),
  f: store.get('st.f', {}),
  open: new Set(),
};
const save = () => { store.set('st.view', ST.view); store.set('st.sort', ST.sort); store.set('st.f', ST.f); };
const TIDE = { risk_on: 'Risk-on', risk_off: 'Risk-off', neutral: 'Neutral' };
const INGR = [['energy', 'Energy', 'Coiled: a tight range against its ATR, ready to move'], ['absorption', 'Absorption', 'Supply or demand being soaked up (delivery, effort against result)'],
  ['sponsorship', 'Sponsorship', 'Big money behind it: steady OI build-up, relative strength'], ['fuel', 'Fuel', 'Trapped traders on the other side who must cover'], ['ignition', 'Ignition', 'The spark today: build-up, breakout on RVOL, delivery spike']];
const day = (d) => { if (!d) return '–'; const x = new Date(String(d).slice(0, 10) + 'T00:00:00'); return Number.isNaN(x.getTime()) ? String(d) : x.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }); };
const at = (s) => (s ? `${day(s)} ${String(s).slice(11, 16)}` : '–');

// ---------------------------------------------------------------- small visual parts
/** A 0-100 meter: a track, a fill and the number; `mark` draws the bar the score must clear. */
function meter(x, { mark = null, tone = '', max = 100, title = '' } = {}) {
  const w = isNum(x) ? Math.max(0, Math.min(100, (100 * x) / max)) : 0;
  const pass = isNum(x) && isNum(mark) ? x >= mark : null;
  return h('span', { class: `st-m ${tone}${pass === true ? ' pass' : pass === false ? ' fail' : ''}`, title: title || null },
    h('span', { class: 'st-mt' }, h('i', { class: 'st-mf', style: { width: `${w}%` } }), isNum(mark) ? h('i', { class: 'st-mk', style: { left: `${Math.min(100, (100 * mark) / max)}%` } }) : null),
    h('b', { text: isNum(x) ? n(x) : '–' }));
}
/** One 0-100 reading as a tinted cell: the stronger the reading, the deeper the tint. */
function heat(x, title) {
  return h('span', { class: 'st-heat', title, style: isNum(x) ? { background: mixc('kicker', Math.round(6 + 0.42 * Math.max(0, Math.min(100, x))), v('surface')), color: x >= 70 ? v('ink') : v('ink2') } : {} }, isNum(x) ? String(Math.round(x)) : '–');
}
const side = (s) => h('span', { class: `st-side ${s || 'none'}`, text: s === 'long' ? 'Long' : s === 'short' ? 'Short' : '—' });
const tick = (ok, yes = 'yes', no = 'no') => h('span', { class: 'st-ok ' + (ok ? 'y' : 'n'), title: ok ? yes : no, text: ok ? '✓' : '✗' });
function week(c) {
  if (!c) return h('span', { class: 'st-wk', text: '–' });
  const t = /bull/i.test(c) ? 'up' : /bear/i.test(c) ? 'down' : '';
  return h('span', { class: `st-wk ${t}${/strong/i.test(c) ? ' strong' : ''}`, text: c });
}
const stock = (k, sub) => h('span', { class: 'st-stk' }, symLink(k), sub ? h('span', { class: 'st-sub', text: sub }) : null);
const empty = (text) => h('div', { class: 'st-empty' }, text);

// ---------------------------------------------------------------- the sortable, filterable table
/**
 * id     key for the remembered sort and filters
 * cols   [{ k, t, title, get(row) -> value to sort on, cell(row) -> node, num, w, nosort }]
 * rows   the data
 * def    [column key, -1 high first | 1 low first]
 * filters [{ k, label, opts: [[value, label]], test(row, value) }]; '' is "all"
 * expand (row) -> node shown under a clicked row
 */
function table(id, { cols, rows, def, filters = [], search = true, expand = null, emptyText = 'Nothing here.', rowKey = (r) => `${r.symbol}|${r.side}|${r.playbook || ''}`, rowClass = null }) {
  const f = ST.f[id] || (ST.f[id] = {});
  const wrap = h('div', { class: 'st-tw' });
  const cnt = h('span', { class: 'st-cnt' });
  const sortOf = () => { const s0 = ST.sort[id]; return s0 && cols.some((c) => c.k === s0.k && !c.nosort) ? s0 : { k: def[0], d: def[1] }; };
  const fv = (F) => f[F.k] ?? F.def ?? '';
  const pass = (r) => filters.every((F) => !fv(F) || F.test(r, fv(F))) && (!f.q || String(r.symbol || '').toUpperCase().includes(f.q.toUpperCase()));
  const paint = () => {
    const s0 = sortOf(), col = cols.find((c) => c.k === s0.k) || cols[0];
    const get = col.get || ((r) => r[col.k]);
    const list = rows.filter(pass).sort((p, q) => {
      const a = get(p), b = get(q), an = a === null || a === undefined || a === '' || (typeof a === 'number' && Number.isNaN(a)), bn = b === null || b === undefined || b === '' || (typeof b === 'number' && Number.isNaN(b));
      if (an || bn) return an - bn || String(p.symbol).localeCompare(String(q.symbol));
      const c = typeof a === 'string' || typeof b === 'string' ? String(a).localeCompare(String(b)) : a - b;
      return c * s0.d || String(p.symbol).localeCompare(String(q.symbol));
    });
    const head = h('tr', {}, ...cols.map((c) => {
      const on = c.k === s0.k, aria = on ? (s0.d < 0 ? 'descending' : 'ascending') : 'none';
      const th = h('th', { class: (c.num ? 'r ' : '') + (on ? 'on' : ''), style: c.w ? { width: c.w } : null, 'aria-sort': c.nosort ? null : aria, title: c.title || null });
      if (c.nosort) th.append(h('span', { class: 'st-thl', text: c.t }));
      else th.append(h('button', { type: 'button', class: 'st-th', onclick: () => {
        ST.sort[id] = on ? { k: c.k, d: -s0.d } : { k: c.k, d: c.dir || (c.text ? 1 : -1) };
        save(); paint();
      } }, h('span', { text: c.t }), h('i', { class: 'st-ar', 'aria-hidden': 'true', text: on ? (s0.d < 0 ? '▼' : '▲') : '↕' })));
      return th;
    }));
    const body = h('tbody');
    for (const r of list) {
      const key = id + '|' + rowKey(r), isOpen = ST.open.has(key);
      const tr = h('tr', { class: [expand ? 'st-x' : '', isOpen ? 'open' : '', rowClass ? rowClass(r) : ''].filter(Boolean).join(' ') || null },
        ...cols.map((c) => h('td', { class: c.num ? 'r' : null }, c.cell ? c.cell(r) : String(r[c.k] ?? '–'))));
      if (expand) {
        tr.tabIndex = 0;
        tr.setAttribute('aria-expanded', String(isOpen));
        const flip = (ev) => { if (ev.target.closest('a,button,input,select,summary')) return; if (isOpen) ST.open.delete(key); else ST.open.add(key); paint(); };
        tr.addEventListener('click', flip);
        tr.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); flip(ev); } });
      }
      body.append(tr);
      if (expand && isOpen) body.append(h('tr', { class: 'st-xr' }, h('td', { colspan: cols.length }, expand(r))));
    }
    if (!list.length) body.append(h('tr', { class: 'st-none' }, h('td', { colspan: cols.length, text: rows.length ? 'No row matches the filters.' : emptyText })));
    cnt.textContent = list.length === rows.length ? `${rows.length} row${rows.length === 1 ? '' : 's'}` : `${list.length} of ${rows.length}`;
    wrap.replaceChildren(h('table', { class: 'st-t' }, h('thead', {}, head), body));
  };
  const bar = h('div', { class: 'st-tbar' });
  for (const F of filters) {
    const grp = h('div', { class: 'st-seg', role: 'group', 'aria-label': F.label });
    const draw = () => grp.replaceChildren(...F.opts.map(([val, lab]) => h('button', { type: 'button', class: fv(F) === val ? 'on' : '', 'aria-pressed': String(fv(F) === val), onclick: () => { f[F.k] = val; save(); draw(); paint(); } }, lab)));
    draw();
    bar.append(grp);
  }
  if (search) {
    const q = h('input', { class: 'st-q', type: 'search', placeholder: 'Find a stock', value: f.q || '', 'aria-label': 'Find a stock' });
    q.addEventListener('input', () => { f.q = q.value.trim(); save(); paint(); });
    bar.append(h('label', { class: 'st-qw' }, icon(ICON.search || ICON.info, 14), q));
  }
  bar.append(h('span', { class: 'grow' }), cnt);
  paint();
  return h('div', { class: 'st-tb' }, rows.length ? bar : null, wrap);
}
const SIDE_F = { k: 'side', label: 'Side', opts: [['', 'Both'], ['long', 'Long'], ['short', 'Short']], test: (r, x) => r.side === x };
const playbookF = (rows) => {
  const names = [...new Set(rows.map((r) => r.playbook_name).filter(Boolean))].sort();
  return names.length > 1 ? { k: 'pb', label: 'Playbook', opts: [['', 'All playbooks'], ...names.map((x) => [x, x])], test: (r, x) => r.playbook_name === x } : null;
};

// ---------------------------------------------------------------- columns shared by the setup tables
const ING_SHORT = { energy: 'Energy', absorption: 'Absorb', sponsorship: 'Sponsor', fuel: 'Fuel', ignition: 'Ignite' };
const C = {
  stock: { k: 'symbol', t: 'Stock', text: true, get: (r) => r.symbol, cell: (r) => stock(r, r.sector), w: '170px' },
  side: { k: 'side', t: 'Side', text: true, get: (r) => r.side, cell: (r) => side(r.side), w: '72px' },
  playbook: { k: 'playbook_name', t: 'Playbook', text: true, get: (r) => r.playbook_name, cell: (r) => h('span', { class: 'st-pb', text: r.playbook_name || '–' }) },
  conv: { k: 'conviction', t: 'Conviction', title: 'Conviction rank, 0 to 100, against every F&O stock-day of the last 60 sessions. The tick is the bar this side must clear today.', get: (r) => r.conviction, cell: (r) => meter(r.conviction, { mark: r.side_threshold, title: `Conviction ${n(r.conviction)} · the bar for this side is ${n(r.side_threshold)}` }), w: '150px' },
  week: { k: 'weekly_category', t: 'Week', title: 'The weekly picture for this stock', text: true, get: (r) => WK[r.weekly_category] ?? null, cell: (r) => week(r.weekly_category), w: '118px' },
  ingr: INGR.map(([k, t, ti]) => ({ k, t: ING_SHORT[k], title: `${t}: ${ti} (0 to 100)`, num: true, get: (r) => r[k], cell: (r) => heat(r[k], `${t} ${n(r[k])}`), w: '64px' })),
};
const WK = { 'Strong bearish': -2, Bearish: -1, Range: 0, Bullish: 1, 'Strong bullish': 2 };

/** What a setup row shows when it is opened: the trigger, the five readings and the chain of reasons. */
function setupDetail(k) {
  const why = k.why || {};
  return h('div', { class: 'st-det' },
    h('div', { class: 'st-det-a' },
      k.trigger_text ? h('div', { class: 'st-trig' }, h('span', { class: 'st-eb', text: k.stage === 'triggered' ? 'Triggered by' : 'What would trigger it' }), h('p', { text: k.trigger_text })) : null,
      k.reject_reason ? h('div', { class: 'st-trig no' }, h('span', { class: 'st-eb', text: 'Why it was not taken' }), h('p', { text: k.reject_reason })) : null,
      h('div', { class: 'st-ingr' }, ...INGR.map(([key, t, ti]) => h('div', { class: 'st-ingr-r', title: ti }, h('span', { text: t }), meter(k[key])))),
      h('div', { class: 'st-facts' },
        fact('Phase', k.phase && k.phase !== 'none' ? k.phase : '–'), fact('Tide', TIDE[k.tide] || k.tide || '–'), fact('Entry ref.', n(k.entry, 2)),
        k.stop ? fact('Stop', n(k.stop, 2)) : null, k.target1 ? fact('Target', n(k.target1, 2)) : null, k.rr ? fact('R:R', n(k.rr, 2)) : null,
        fact('Odds', isNum(k.p) ? `${pct(k.p)} (${pct(k.p_low)}–${pct(k.p_high)})` : 'no past cases yet'),
        isNum(k.ev_r) ? fact('Expected value', `${k.ev_r >= 0 ? '+' : ''}${n(k.ev_r, 2)}R`) : null,
        fact('State', k.state || 'observed'), fact('Coverage', coverageText(k)), fact('Results', EVENT[k.event_state] || '–'),
        fact('Size', isNum(k.shares) ? `${k.shares} shares (paper)` : (k.not_executed || '–')), fact('Time stop', k.time_stop_sessions ? `${k.time_stop_sessions} sessions` : '–'))),
    h('div', { class: 'st-det-b' },
      why.evidence ? h('p', { class: 'st-chain', text: why.evidence }) : null,
      why.odds ? h('p', { class: 'st-chain', text: `Odds: ${why.odds}` }) : null,
      why.notes || k.notes ? h('p', { class: 'st-chain muted', text: why.notes || k.notes }) : null,
      why.readings ? h('details', { class: 'st-rd' }, h('summary', { text: 'Every reading behind the five scores' }), readingsTable(why.readings)) : null));
}
const fact = (k, val) => h('div', { class: 'st-fact' }, h('span', { text: k }), h('b', { text: val }));

// ---------------------------------------------------------------- the page
export function renderStrategy(el) {
  const c = cache.strategy || {};
  load('strategy', '/api/strategy', 20000);
  if (!c.data) { el.append(h('div', { class: 'card pad', text: c.error ? `Could not load the strategy: ${c.error}` : 'Loading…' })); return; }
  const snap = c.data.snapshot, live = c.data.intraday, ls = c.data.intraday_status || {};
  const page = h('div', { class: 'st-page' });
  el.append(page);
  page.append(hero(c.data, snap, live, ls));
  if (!snap && !live) { page.append(empty('No strategy run yet. Go to Setup and press “Fetch EOD data and run strategy”.')); return; }
  page.append(nav(c.data, snap, live));
  const body = h('div', { class: 'st-view' });
  page.append(body);
  if (ST.view === 'live') liveView(body, live, ls);
  else if (ST.view === 'close') closeView(body, snap);
  else if (ST.view === 'trades') body.append(sec('Open trades', 'Trades you marked as taken. Checked on every scan upload: stop, target and evidence. Hard stops also sit with your broker.', openTrades(c.data)));
  else oddsView(body, snap);
}

function hero(data, snap, live, ls) {
  const tide = live && live.tide && !Array.isArray(live.tide) ? live.tide : (snap && snap.tide && snap.tide.length ? snap.tide[snap.tide.length - 1] : null);
  const steady = (live && live.steady) || [], strong = steady.filter((x) => x.strong);
  const open = (data.trades || []).filter((t) => t.status === 'open'), alerts = (data.alerts || []).filter((a) => a.level === 'alert');
  const status = ls.running ? `Re-running on the newest scan (since ${ls.started})…` : ls.queued ? 'Queued for the newest scan' : ls.rc === 0 ? `Last run ${ls.finished}: OK` : ls.rc ? `Last run stopped (code ${ls.rc})` : 'Runs after every scan you add';
  const runNow = h('button', { type: 'button', class: 'btn sm', onclick: async () => { try { await api('/api/intraday/run', {}); toast('Re-running every strategy on the newest scan'); setTimeout(() => { refresh('strategy'); hooks.render(); }, 4000); } catch (e) { toast(e.message); } } }, icon(ICON.refresh || ICON.arrowR, 14), 'Run now');
  const kpi = (view, label, val, sub, tone = '', title = '') => h('button', { type: 'button', class: `st-kpi ${tone}${ST.view === view ? ' on' : ''}`, title: title || null, onclick: () => { ST.view = view; save(); hooks.render(); } },
    h('span', { class: 'st-kl', text: label }), h('b', { class: 'st-kv', text: val }), h('span', { class: 'st-ks', text: sub }));
  const L = strong.filter((x) => x.side === 'long').length, S = strong.length - L;
  return h('header', { class: 'st-hero' },
    h('div', { class: 'st-hero-t' },
      h('div', {},
        h('div', { class: 'st-eb' }, 'Swing engine · 2 to 10 sessions ', prov()),
        h('h1', { class: 'st-h1', text: 'Short-term strategy' }),
        h('p', { class: 'st-meta' },
          live ? h('span', {}, h('i', { class: 'st-dot lv' }), h('b', { text: 'Live ' }), `${day(live.as_of)} · ${live.scan_time} scan (${live.interval_min} min)`) : h('span', { text: 'No intraday run yet' }),
          snap ? h('span', {}, h('i', { class: 'st-dot' }), h('b', { text: 'Nightly ' }), `close of ${day(snap.as_of)} · run ${at(snap.generated_at)}`) : h('span', { text: 'No nightly run yet' }))),
      h('div', { class: 'st-hero-r' }, h('span', { class: 'st-pill' + (ls.running ? ' busy' : ''), text: status }), runNow)),
    h('div', { class: 'st-kpis' },
      tide ? h('div', { class: `st-kpi tide ${tide.tide || 'neutral'}`, title: `F&O above their 20-day average: ${n(tide.above_sma20_pct)}% · Nifty ${tide.nifty_above_sma20 ? 'above' : 'below'} its 20-day average · India VIX ${n(tide.india_vix, 2)}` },
        h('span', { class: 'st-kl', text: 'The tide' }), h('b', { class: 'st-kv', text: TIDE[tide.tide] || '–' }), h('span', { class: 'st-ks', text: `Longs need ${n(tide.long_threshold)}+ · shorts ${n(tide.short_threshold)}+` })) : null,
      kpi('live', 'Act now', live ? String(live.act.length) : '–', 'live, on the newest scan', live && live.act.length ? 'good' : ''),
      kpi('live', 'Strong steady', String(strong.length), `${L} long · ${S} short`, '', 'Strong steady OI build-up on the newest scan'),
      kpi('live', 'Triggered', live ? String((live.triggered || []).filter((k) => k.decision !== 'act').length) : '–', 'live, not taken'),
      kpi('close', 'Watchlist', snap ? String(snap.watch.length) : '–', snap ? `from the close · ${snap.act.length} to act` : 'no nightly run'),
      kpi('trades', 'Open trades', String(open.length), alerts.length ? `${alerts.length} alert${alerts.length === 1 ? '' : 's'}` : 'all fine', alerts.length ? 'bad' : '')));
}

function nav(data, snap, live) {
  const alerts = (data.alerts || []).filter((a) => a.level === 'alert').length;
  const count = { live: live ? live.act.length + (live.steady || []).filter((x) => x.strong).length : null, close: snap ? snap.act.length + snap.watch.length : null, trades: (data.trades || []).filter((t) => t.status === 'open').length, odds: null };
  return h('nav', { class: 'st-nav', 'aria-label': 'Short-term views' }, ...VIEWS.map(([k, t]) => h('button', { type: 'button', class: ST.view === k ? 'on' : '', 'aria-current': ST.view === k ? 'page' : null, onclick: () => { ST.view = k; save(); hooks.render(); } },
    t, isNum(count[k]) ? h('span', { class: 'st-nc', text: String(count[k]) }) : null, k === 'trades' && alerts ? h('i', { class: 'st-alert-dot', title: `${alerts} alert${alerts === 1 ? '' : 's'}` }) : null)));
}

function sec(title, sub, ...kids) {
  return h('section', { class: 'st-sec' }, h('div', { class: 'st-sec-h' }, h('h2', { text: title }), sub ? h('p', { text: sub }) : null), ...kids);
}

// ---------------------------------------------------------------- Live now
function liveView(box, live, ls) {
  if (!live) { box.append(empty('No intraday run yet. Add a scan, or press Run now.')); return; }
  box.append(h('p', { class: 'st-lede', text: 'Every strategy is re-run on each scan you add (15- or 5-minute), all day. Delivery is only known after the close, so its weight is shared out until then. An intraday trigger can still fail: confirm it holds into the close.' }));
  if (live.roll_window) box.append(h('div', { class: 'note warn', text: 'Rollover session: TradingView shows next-month OI additions before the near-month unwinding, so steady build-up, Algo Trail and Last 90 are not trusted today.' }));
  box.append(sec(`Act now · ${live.act.length}`, 'The trigger fired on this scan and the expected value passed.',
    live.act.length ? h('div', { class: 'mq-grid st-cards' }, ...live.act.map((k) => swingCard(k, 'act'))) : empty('Nothing passes on this scan. That is a valid answer.')));
  const steady = live.steady || [];
  const strong = steady.filter((x) => x.strong);
  const minPulse = 80;
  box.append(sec(`Steady OI build-up · ${strong.length} strong`, 'Above-average OI additions candle after candle, OV ratio at or above the stock’s usual, price agreeing (above VWAP and the previous close for longs, below for shorts). Pulse shows the strong names scoring 80 or more.',
    table('steady', {
      rows: steady, def: ['score', -1], rowKey: (r) => `${r.symbol}|${r.side}`,
      rowClass: (r) => (r.strong && r.score >= minPulse ? 'top' : r.strong ? '' : 'weak'),
      filters: [SIDE_F, { k: 'str', label: 'Strength', def: 'strong', opts: [['strong', 'Strong only'], ['80', 'Strong, 80+'], ['all', 'All scored']], test: (r, x) => (x === 'all' ? true : x === '80' ? r.strong && r.score >= minPulse : r.strong) }],
      cols: [
        { k: 'symbol', t: 'Stock', text: true, get: (r) => r.symbol, cell: (r) => stock(r), w: '150px' },
        { k: 'side', t: 'Side', text: true, get: (r) => r.side, cell: (r) => side(r.side), w: '72px' },
        { k: 'score', t: 'Score', title: 'Steady build-up score, 0 to 100. Strong needs 70 or more plus the other tests; Pulse shows strong names at 80 or more.', get: (r) => r.score, cell: (r) => meter(r.score, { mark: 80, tone: r.side, title: `Steady score ${n(r.score)}${r.strong ? ' · strong' : ' · not strong'}` }), w: '160px' },
        { k: 'added', t: 'Above-avg candles', title: 'Candles that added OI above the stock’s own average, of the candles read today', get: (r) => r.added_candles, cell: (r) => candles(r), w: '190px' },
        { k: 'share', t: 'Share', title: 'Share of today’s candles that added OI above average', num: true, get: (r) => r.share, cell: (r) => h('span', { class: 'st-num', text: pct(r.share) }), w: '64px' },
        { k: 'ov', t: 'OV vs usual', title: 'OI to volume ratio today against the stock’s usual ratio (1.00× = usual)', num: true, get: (r) => r.ov_vs_usual, cell: (r) => ovCell(r.ov_vs_usual), w: '110px' },
        { k: 'net', t: 'Net OI', title: 'Net OI added today, in average candles', num: true, get: (r) => r.net_units, cell: (r) => h('span', { class: 'st-num', text: n(r.net_units, 1) }), w: '72px' },
        { k: 'even', t: 'Even', title: 'The additions are spread through the day, not one burst', get: (r) => (r.even ? 1 : 0), cell: (r) => tick(r.even, 'spread through the day', 'bunched'), w: '58px' },
        { k: 'price', t: 'Price agrees', title: 'Longs: above VWAP and the previous close. Shorts: below both.', get: (r) => (r.price_ok ? 1 : 0), cell: (r) => tick(r.price_ok), w: '96px' },
      ],
      emptyText: 'No steady build-up on this scan.',
    })));
  const tr = (live.triggered || []).filter((k) => k.decision !== 'act');
  box.append(sec(`Triggered on this scan, not taken · ${tr.length}`, 'The trigger fired but the engine said no. Open a row for the reason, the readings and the chain.',
    table('trig', { rows: tr, def: ['conviction', -1], filters: [SIDE_F, playbookF(tr)].filter(Boolean), expand: setupDetail, emptyText: 'Nothing triggered on this scan.',
      cols: [C.stock, C.side, C.playbook, C.conv, C.week, { k: 'why', t: 'Why not', text: true, get: (r) => r.reject_reason, cell: (r) => h('span', { class: 'st-why', title: r.reject_reason || '', text: r.reject_reason || '–' }) }] })));
  const w = live.watch || [];
  box.append(sec(`Loading on this scan · ${w.length}`, 'The setup is loading but has not triggered. Open a row for exactly what would trigger it.',
    table('lwatch', { rows: w, def: ['conviction', -1], filters: [SIDE_F, playbookF(w)].filter(Boolean), expand: setupDetail, emptyText: 'No setup is loading on this scan.',
      cols: [C.stock, C.side, C.playbook, C.conv, C.week, ...C.ingr] })));
}
function candles(r) {
  const k = r.added_candles ?? 0, nn = r.usable_candles ?? 0, all = Math.max(nn, r.candles ?? 0);
  return h('span', { class: 'st-cnd', title: `${k} of ${nn} usable candles added OI above average` },
    h('span', { class: 'st-cnd-d', 'aria-hidden': 'true' }, ...Array.from({ length: Math.min(all, 26) }, (_, i) => h('i', { class: i < k ? 'on' : i < nn ? '' : 'na' }))),
    h('b', { text: `${k}/${nn}` }));
}
function ovCell(x) {
  if (!isNum(x)) return h('span', { class: 'st-num', text: '–' });
  const w = Math.max(0, Math.min(100, (x / 2) * 100));
  return h('span', { class: 'st-ov' + (x >= 1 ? ' hi' : '') }, h('span', { class: 'st-ovt' }, h('i', { style: { width: `${w}%` } }), h('em', { 'aria-hidden': 'true' })), h('b', { text: `${n(x, 2)}×` }));
}

// ---------------------------------------------------------------- From the close
let eodPoll;
export function renderEod(el) {
  load('eod', '/api/eod', 15000);
  const entry = cache.eod || {};
  const data = entry.data;
  el.append(h('h1', {text: 'End of day'}));
  if (!data) {
    el.append(h('p', {text: entry.error || 'Loading the NSE close…'}));
    return;
  }
  const p = data.pipeline;
  const run = async (mode) => {
    try {
      await api('/api/pipeline/run', {mode, allow_missing: false});
      refresh('eod'); hooks.render();
    } catch (error) { toast(error.message); }
  };
  el.append(h('div', {class: 'card pad'},
    h('b', {text: data.snapshot?.as_of ? 'NSE close · ' + data.snapshot.as_of : 'No saved close'}),
    h('div', {class: 'mq-run-b'},
      h('button', {class: 'btn primary', disabled: p.running, onclick: () => run('full')}, 'Fetch EOD data and run strategy'),
      h('button', {class: 'btn', disabled: p.running, onclick: () => run('strategy')}, 'Run strategy only'),
      h('a', {class: 'btn', href: '/setup'}, 'NSE file status')),
    h('pre', {class: 'mq-log', text: (p.lines || []).slice(-5).join('\n')})));
  clearTimeout(eodPoll);
  if (p.running) eodPoll = setTimeout(() => { refresh('eod'); hooks.render(); }, 2000);
  closeView(el, data.snapshot?.as_of ? data.snapshot : null);
}

function closeView(box, snap) {
  if (!snap) { box.append(empty('No nightly run yet. Go to Setup and press “Fetch EOD data and run strategy”.')); return; }
  box.append(tidePanel(snap.tide || []));
  if (!snap.capital_set) box.append(h('div', { class: 'note warn', text: 'Capital is not set, so sizes show as “set capital”. Set it on the Setup tab.' }));
  box.append(sec(`Act from the close · ${snap.act.length}`, 'The trigger fired and the expected value passed (+0.25R or more, and the low end of the odds beats break-even).',
    snap.act.length ? h('div', { class: 'mq-grid st-cards' }, ...snap.act.map((k) => swingCard(k, 'act'))) : empty('Nothing passes tonight. That is a valid answer: no trade is a position.')));
  box.append(sec(`Watchlist · ${snap.watch.length}`, 'The setup is loading but has not triggered. Open a row for exactly what would trigger it. A Last 90 signal can promote a stock from here.',
    table('cwatch', { rows: snap.watch, def: ['conviction', -1], filters: [SIDE_F, playbookF(snap.watch)].filter(Boolean), expand: setupDetail, emptyText: 'No setups loading.',
      cols: [C.stock, C.side, C.playbook, { k: 'phase', t: 'Phase', text: true, get: (r) => r.phase, cell: (r) => h('span', { class: 'st-phase ' + (r.phase || ''), text: r.phase && r.phase !== 'none' ? r.phase : '–' }), w: '96px' }, C.conv, ...C.ingr] })));
  const rej = snap.rejected || [];
  if (rej.length) box.append(sec(`Triggered but not taken · ${rej.length}`, 'Shown so you can see why the engine said no.',
    table('crej', { rows: rej, def: ['conviction', -1], filters: [SIDE_F], expand: setupDetail,
      cols: [C.stock, C.side, C.playbook, C.conv, { k: 'p', t: 'Odds', num: true, get: (r) => r.p, cell: (r) => h('span', { class: 'st-num', text: isNum(r.p) ? `${pct(r.p)} (${pct(r.p_low)}–${pct(r.p_high)})` : '–' }) },
        { k: 'why', t: 'Why not', text: true, get: (r) => r.reject_reason, cell: (r) => h('span', { class: 'st-why', title: r.reject_reason || '', text: r.reject_reason || '–' }) }] })));
}
function tidePanel(rows) {
  const last = rows[rows.length - 1] || {};
  return h('section', { class: `card st-tide ${last.tide || 'neutral'}` },
    h('div', { class: 'st-tide-now' }, h('span', { class: 'st-eb', text: `The tide · close of ${day(last.trade_date)}` }), h('b', { text: TIDE[last.tide] || 'Not enough history' }),
      h('span', { class: 'st-tide-bar' }, h('span', {}, 'Longs need ', h('b', { text: `${n(last.long_threshold)}+` })), h('span', {}, 'Shorts need ', h('b', { text: `${n(last.short_threshold)}+` })))),
    h('div', { class: 'st-tide-facts' },
      tfact('F&O above their 20-day average', `${n(last.above_sma20_pct)}%`, last.above_sma20_pct),
      tfact('Nifty against its 20-day average', last.nifty_above_sma20 ? 'Above' : 'Below', null, last.nifty_above_sma20 ? 'up' : 'down'),
      tfact('India VIX', `${n(last.india_vix, 2)}`, last.vix_rank_60d, '', `rank ${n(last.vix_rank_60d)} of 100`)),
    h('div', { class: 'st-tide-days' }, h('span', { class: 'st-eb', text: 'Last 10 sessions' }),
      h('div', { class: 'st-tdays' }, ...rows.map((r) => h('span', { class: 'st-tday ' + (r.tide || 'neutral'), title: `${day(r.trade_date)}: ${TIDE[r.tide] || '–'} · ${n(r.above_sma20_pct)}% above the 20-day average`, text: String(r.trade_date).slice(8, 10) })))));
}
function tfact(label, val, bar, tone = '', extra = '') {
  return h('div', { class: 'st-tf' }, h('span', { text: label }),
    h('div', { class: 'st-tf-v' }, h('b', { class: tone, text: val }), extra ? h('em', { text: extra }) : null),
    isNum(bar) ? h('span', { class: 'st-tf-b' }, h('i', { style: { width: `${Math.max(0, Math.min(100, bar))}%` } })) : null);
}

// ---------------------------------------------------------------- Odds and limits
function oddsView(box, snap) {
  if (!snap) { box.append(empty('No nightly run yet.')); return; }
  const cs = snap.cases || {}, br = cs.by_result || {}, tot = cs.total || 0;
  const seg = [['win', 'Wins', 'up'], ['loss', 'Losses', 'down'], ['timeout', 'Timed out', 'warn'], ['open', 'Still open', 'ink3'], ['unfilled', 'Unfilled', 'ink2']];
  box.append(sec('Past cases', 'The odds use resolved trades. Unfilled signals and open trades are excluded.',
    h('div', { class: 'card st-cases' },
      h('div', { class: 'st-cases-n' }, h('b', { text: n(tot) }), h('span', { text: 'cases' })),
      h('div', { class: 'st-cases-b' },
        h('div', { class: 'st-stack', role: 'img', 'aria-label': seg.map(([k, t]) => `${t} ${br[k] || 0}`).join(', ') }, ...seg.map(([k, t, c]) => (br[k] ? h('i', { title: `${t}: ${br[k]}`, style: { flex: `${br[k]} 1 0`, background: v(c) } }) : null))),
        h('div', { class: 'st-stack-k' }, ...seg.map(([k, t, c]) => h('span', {}, h('i', { style: { background: v(c) } }), h('b', { text: n(br[k] || 0) }), t)))))));
  const odds = snap.odds || [];
  const tides = [...new Set(odds.map((r) => r.tide))];
  box.append(sec('Odds table', 'Probability = (wins + 20 × the playbook’s overall rate) / (cases + 20), per playbook × tide × score band. The bar shows the 80% range; the dot is the estimate.',
    table('odds', { rows: odds.map((r) => ({ ...r, symbol: r.playbook })), def: ['p', -1], search: false, rowKey: (r) => `${r.playbook}|${r.side}|${r.tide}|${r.score_band}`,
      filters: [SIDE_F, tides.length > 1 ? { k: 'tide', label: 'Tide', def: tides.includes('all') ? 'all' : 'every', opts: [...['all', 'risk_on', 'neutral', 'risk_off'].filter((x) => tides.includes(x)).map((x) => [x, x === 'all' ? 'All tides pooled' : TIDE[x]]), ['every', 'Every row']], test: (r, x) => x === 'every' || r.tide === x } : null].filter(Boolean),
      cols: [
        { k: 'playbook', t: 'Playbook', text: true, get: (r) => r.playbook, cell: (r) => h('b', { class: 'st-pbn', text: r.playbook.replace(/_/g, ' ') }) },
        { k: 'side', t: 'Side', text: true, get: (r) => r.side, cell: (r) => side(r.side), w: '72px' },
        { k: 'tide', t: 'Tide', text: true, get: (r) => r.tide, cell: (r) => h('span', { class: 'st-tg ' + r.tide, text: r.tide === 'all' ? 'All' : TIDE[r.tide] || r.tide }), w: '92px' },
        { k: 'band', t: 'Score band', text: true, get: (r) => r.score_band, cell: (r) => h('span', { class: 'st-num', text: r.score_band || '–' }), w: '96px' },
        { k: 'cases', t: 'Cases', num: true, get: (r) => r.cases, cell: (r) => h('span', { class: 'st-num', text: n(r.cases) }), w: '70px' },
        { k: 'wins', t: 'Wins', num: true, get: (r) => r.wins, cell: (r) => h('span', { class: 'st-num', text: n(r.wins) }), w: '64px' },
        { k: 'p', t: 'Hit rate', title: 'Estimated probability of reaching the target, with its 80% range', get: (r) => r.p, cell: (r) => oddsBar(r), w: '220px' },
        { k: 'prov', t: 'Sample', text: true, get: (r) => (r.provisional ? 'small' : 'minimum met'), cell: (r) => h('span', { class: 'st-st ' + (r.provisional ? 'prov' : 'ok'), text: r.provisional ? 'Small sample' : 'Minimum met' }), w: '104px' },
      ], emptyText: 'No finished past cases yet.' })));
  box.append(sec('Data gaps and limits', '', h('ul', { class: 'card st-gaps' }, ...(snap.data_gaps || []).map((t) => h('li', { text: t })))));
}
function oddsBar(r) {
  const L = (x) => `${Math.max(0, Math.min(100, 100 * x))}%`;
  return h('span', { class: 'st-odds' },
    h('span', { class: 'st-oddt' }, isNum(r.p_low) && isNum(r.p_high) ? h('i', { class: 'rg', style: { left: L(r.p_low), width: `calc(${L(r.p_high)} - ${L(r.p_low)})` } }) : null,
      isNum(r.p) ? h('i', { class: 'pt', style: { left: L(r.p) } }) : null, h('em', { style: { left: '50%' }, 'aria-hidden': 'true' })),
    h('b', { text: pct(r.p) }), h('span', { class: 'st-sub', text: isNum(r.p_low) ? `${pct(r.p_low)}–${pct(r.p_high)}` : '' }));
}
void hover;
