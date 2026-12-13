// Setup (1 Dec 2026, Arhaan): one page for everything you set up or check. The old Data tab now lives here.
//   1. Daily run    : fetch EOD data and run the strategy, your capital, the NSE files got or missing, the routine
//   2. Scans & data : add scans and start live data, display, today's scans, data quality, datasets, metric registry
//   3. Glossary     : the daily NSE files, then the Screener 2 columns (always last)
// The daily-run parts read /api/setup; the scan parts read the stored day, so each still shows if the other fails.
import { api, h, toast, hooks, RD, RA, val } from './core.js';
import { s, isNum, fmtPx } from './util.js';
import { cache, load, refresh, kv } from './strategy.js';
import { dataParts } from './data.js';

const GROUPS = [['su-feed', 'Futures coverage'], ['su-run', 'Daily run'], ['su-data', 'Scans and data'], ['su-display', 'Display'], ['su-quality', 'Data quality'], ['su-datasets', 'Datasets'], ['su-registry', 'Metric registry'], ['su-glossary', 'Glossary']];

let pollT = null;
let activeGroup = 'su-feed';
let pendingFocus = null;
/** Scroll to a section once it is drawn (an old End of day link names 'su-run'). Scrolling only: nothing runs. */
export function focusSetupGroup(id) { if (GROUPS.some(([g]) => g === id)) { pendingFocus = id; activeGroup = id; } }
export function renderSetup(el) {
  const c = cache.setup || {};
  load('setup', '/api/setup', 8000);
  const d = c.data, p = (d && d.pipeline) || {};
  const coverage = coverageData(d);
  el.append(h('header', { class: 'su-mast' }, h('div', {},
    h('div', { class: 'su-kicker', text: 'System architecture & instrument registry' }),
    h('h1', { text: 'Setup' }), h('p', { text: 'The nightly run, scans, data, display and reference definitions.' })), coverageKpis(coverage, d)));

  const nav = h('nav', { class: 'su-nav', 'aria-label': 'On this page' }, h('span', { class: 'su-nav-k', text: 'On this page' }),
    ...GROUPS.map(([id, t]) => h('a', { href: '#' + id, 'aria-current': activeGroup === id ? 'location' : null, text: t, onclick: (ev) => {
      ev.preventDefault(); const target = document.getElementById(id); if (!target) return;
      activeGroup = id; nav.querySelectorAll('a').forEach(a => a.removeAttribute('aria-current')); ev.currentTarget.setAttribute('aria-current', 'location');
      target.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
    } })));
  el.append(nav);
  el.append(groupHead('su-feed', 'Futures coverage', 'Cash, near and next contracts from the Kite instrument list.'),
    feedCoverage(d, coverage));

  // ---------------------------------------------------------------- 1. daily run
  el.append(groupHead('su-run', 'Daily run', 'Fetch NSE’s end-of-day files, rebuild the strategy, and check which files arrived.'));
  if (pendingFocus) {
    const id = pendingFocus;
    // keep aiming until the daily run has loaded, because the parts above it change height when it does
    if (d || c.error) pendingFocus = null;
    requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ block: 'start' }));
  }
  if (!d) {
    el.append(h('div', { class: 'card pad muted', text: c.error ? `Could not load the daily run: ${c.error}` : 'Loading the daily run…' }));
  } else {
    const log = h('pre', { class: 'mq-log', text: (p.lines || []).join('\n') || 'No run yet in this session.' });
    const run = (mode, allow) => async () => {
      try { await api('/api/pipeline/run', { mode, allow_missing: allow }); toast(mode === 'strategy' ? 'Strategy run started' : 'Fetch and run started'); refresh('setup'); hooks.render(); poll(); } catch (e) { toast(e.message); }
    };
    el.append(h('div', { class: 'card mq-run' },
      // the saved close the strategy last read (strategy_latest.json as_of); never the day picked on the scan rail
      h('b', { class: 'su-close', text: d.snapshot_as_of ? 'NSE close · ' + d.snapshot_as_of : 'No saved close' }),
      h('div', { class: 'mq-run-b' },
        h('button', { type: 'button', class: 'btn primary', disabled: p.running, onclick: run('full', false) }, 'Fetch EOD data and run strategy'),
        h('button', { type: 'button', class: 'btn', disabled: p.running, onclick: run('strategy', false) }, 'Run strategy only'),
        h('button', { type: 'button', class: 'btn ghost', disabled: p.running, title: 'Use what is here even if a file is still missing (the missing file is still named)', onclick: run('full', true) }, 'Fetch and carry on if a file is missing'),
        h('span', { class: 'mq-pill' + (p.running ? '' : p.rc === 0 ? ' fin' : ''), text: p.running ? `Running since ${p.started}…` : p.rc === null || p.rc === undefined ? 'Idle' : p.rc === 0 ? 'Last run finished OK' : `Last run stopped (code ${p.rc})` })),
      h('div', { class: 'muted small', text: 'Download (SKILL.md rules) → check every file → load into the database → rebuild clean, signals and the strategy → refresh the screens. Best after about 19:30, when NSE has published.' }),
      log));
    if (p.running) poll();
    // capital
    const cap = h('input', { class: 'input', type: 'number', step: '1000', value: d.capital ?? '', placeholder: 'e.g. 1000000' });
    el.append(h('div', { class: 'card mq-run' }, h('div', { class: 'eyebrow', text: 'Your capital (for sizes in lots)' }),
      h('div', { class: 'mq-run-b' }, cap, h('button', { type: 'button', class: 'btn', onclick: async () => { try { await api('/api/capital', { capital: cap.value }); toast('Capital saved. Run strategy only to re-size the cards.'); refresh('setup'); refresh('strategy'); refresh('last90'); } catch (e) { toast(e.message); } } }, 'Save')),
      h('div', { class: 'muted small', text: `Stored in ${d.strategy_config} (sizing → capital_rupees). The change is logged.` })));
    // file status grid
    const fl = d.glossary.nse_files;
    el.append(h('h2', { class: 'mq-h2', text: 'Daily NSE files: got or missing (last 12 weekdays)' }));
    el.append(h('div', { class: 'card mq-table-w' }, h('table', { class: 'mq-table mq-status' },
      h('thead', {}, h('tr', {}, h('th', { text: 'Day' }), ...fl.map((f) => h('th', { title: f.title, text: String(f.n) })))),
      h('tbody', {}, ...d.status.map((r) => h('tr', {}, h('td', {}, h('b', { text: r.date }), ' ', h('span', { class: 'muted', text: r.weekday })),
        ...fl.map((f) => { const s = r.holiday ? 'holiday' : r.files[f.folder]; return h('td', { class: 'mq-st-' + s, title: `${f.title}: ${s}`, text: s === 'got' ? '✓' : s === 'missing' ? '✗' : s === 'holiday' ? 'H' : '·' }); })))))));
    el.append(h('div', { class: 'muted small mq-sub', text: '✓ got · ✗ missing · H holiday (no cash file) · · by hand. A missing file on today’s row is normal before NSE publishes. The numbers are the files in the glossary at the bottom of this page.' }));
    // routine
    el.append(h('h2', { class: 'mq-h2', text: 'What you do each day' }));
    el.append(h('ol', { class: 'card pad mq-ol' }, ...d.glossary.daily_routine.map((t) => h('li', { text: t }))));
    el.append(h('div', { class: 'muted small mq-sub', text: `Inbox: ${d.inbox}. The full EOD run picks up official NSE reports from this folder.` }));
  }

  // ---------------------------------------------------------------- 2. scans and data (the old Data tab)
  el.append(groupHead('su-data', 'Scans and data', 'Import NSE delivery reports, check the Zerodha feed and review the data in the local DuckDB.'));
  let parts = null;
  try { if (RD()?.dataset === 'demo') { el.append(h('div', { class: 'card pad muted', text: 'Synthetic session excluded from Setup. Select a recorded session for scan diagnostics.' })); } else { parts = dataParts(); } } catch (e) { console.error(e); el.append(h('div', { class: 'card pad muted', text: `Could not draw the scans and data: ${e.message}` })); }
  if (parts) {
    el.append(h('div', { class: 'row2' }, parts.start, anchor('su-display', parts.display)));
    if (parts.scans) el.append(parts.scans);
    if (parts.quality) el.append(anchor('su-quality', parts.quality));
    else el.append(h('div', { id: 'su-quality', class: 'su-anchor' }));
    el.append(anchor('su-datasets', parts.datasets));
    el.append(anchor('su-registry', parts.registry));
  }

  // ---------------------------------------------------------------- 3. glossary (always last)
  el.append(groupHead('su-glossary', 'Glossary', 'What each daily NSE file holds and how the retained dashboard metrics are defined.'));
  if (!d) { el.append(h('div', { class: 'card pad muted', text: c.error ? 'The glossary comes with the daily run data, which could not load.' : 'Loading the glossary…' })); return; }
  const fl = d.glossary.nse_files;
  el.append(h('h2', { class: 'mq-h2', text: 'The daily NSE files' }));
  el.append(h('div', { class: 'mq-grid' }, ...fl.map((f) => h('div', { class: 'card mq-gl' }, h('div', { class: 'mq-card-h' }, h('span', { class: 'mq-n', text: f.n }), h('b', { text: f.title })),
    h('p', { text: f.what }), kv('Used for', f.used_for), kv('When', f.when), h('code', { class: 'small', text: `${f.folder}\\YYYY-MM\\${f.name_pattern}` })))));
  el.append(h('h2', { class: 'mq-h2', text: 'The Screener 2 columns (v2.09, 44 columns, OI and volume in shares)' }));
  el.append(h('div', { class: 'card mq-table-w' }, h('table', { class: 'mq-table' },
    h('thead', {}, h('tr', {}, ...['#', 'Column', 'Status', 'What it means'].map((t) => h('th', { text: t })))),
    h('tbody', {}, ...d.glossary.intraday_columns.map((x) => h('tr', {}, h('td', { text: x.n }), h('td', {}, h('b', { text: x.name })),
      h('td', {}, h('span', { class: 'badge', text: x.status.toUpperCase() })), h('td', { text: x.meaning })))))));
}


const ledger = { query: '', sector: '', exceptions: false, sort: 'symbol', dir: 1, compact: false, selected: null };
const number = n => n == null ? '—' : Number(n).toLocaleString('en-IN');
const monthOf = leg => leg.expiry?.slice(0, 7);
function coverageData(setup) {
  load('feedRoster', '/api/watchlist', 180000, null);
  const roster = cache.feedRoster || {};
  if (!Array.isArray(roster.data)) return { error: roster.error, stocks: null };
  // Retain the existing calendar-month contract mapping; never manufacture a symbol or token.
  const months = roster.data.filter(row => row.resolved).flatMap(row => (row.instruments || []).map(monthOf)).filter(Boolean).sort();
  const nearMonth = months[0];
  const [year, month] = nearMonth?.split('-').map(Number) || [];
  const nextMonth = nearMonth ? new Date(Date.UTC(year, month, 1)).toISOString().slice(0, 7) : null;
  const stocks = roster.data.filter(row => !row.benchmark).map(row => ({
    ...row, cashLeg: row.resolved ? (row.instruments || []).find(leg => leg.id === row.cash) : null,
    nearLeg: row.resolved && nearMonth ? (row.instruments || []).find(leg => monthOf(leg) === nearMonth) : null,
    nextLeg: row.resolved && nextMonth ? (row.instruments || []).find(leg => monthOf(leg) === nextMonth) : null,
  }));
  const missing = (setup?.collector?.missing_mappings || []).filter(x => x.startsWith('no current future for '))
    .map(x => x.slice('no current future for '.length));
  return { stocks, missing, nearMonth, nextMonth };
}
function coverageKpis(c, setup) {
  const count = key => c.stocks == null ? null : c.stocks.filter(row => row[key]).length;
  const cells = [
    ['Registry stocks', c.stocks?.length], ['Cash mapped', count('cashLeg')],
    ['Near mapped', count('nearLeg')], ['Next mapped', count('nextLeg')],
    ['Kite request windows', setup?.requests], ['Failed requests', setup?.failed_requests],
  ];
  return h('div', { class: 'su-kpis', 'aria-label': 'Current registry and historical request totals' },
    ...cells.map(([label, value]) => h('div', { class: 'su-kpi' },
      h('strong', { class: label === 'Failed requests' && value > 0 ? 'warn' : '', text: number(value) }),
      h('span', { text: label }))));
}
const partial = row => !row.resolved || !row.cashLeg || !row.nearLeg || !row.nextLeg;
const status = row => !row.resolved ? 'Unresolved' : partial(row) ? 'Partial mapping' : 'Mapped';
const legLink = (leg, type) => {
  if (!leg) return h('span', { class: 'su-missing', text: 'Unavailable' });
  return h('a', { class: 'su-contract su-' + type, href: '/chart?' + new URLSearchParams({ instrument: leg.id, interval: '1' }),
    target: '_blank', rel: 'noopener', title: leg.expiry ? 'Expiry ' + leg.expiry : 'Open cash chart', text: leg.symbol });
};
function filteredRows(stocks) {
  const q = ledger.query.trim().toLowerCase();
  const value = (r, key) => r[key]?.symbol ?? r[key] ?? '';
  return stocks.filter(r => (!ledger.sector || r.sector === ledger.sector) && (!ledger.exceptions || partial(r))
    && (!q || [r.symbol, r.sector, r.industry, r.cashLeg?.symbol, r.nearLeg?.symbol, r.nextLeg?.symbol].some(v => String(v ?? '').toLowerCase().includes(q))))
    .sort((a, b) => ledger.dir * String(value(a, ledger.sort)).localeCompare(String(value(b, ledger.sort))) || String(a.symbol).localeCompare(String(b.symbol)));
}
function exportCoverage(rows) {
  const cell = value => {
    let x = String(value ?? '');
    if (/^[=+@\-\t\r]/.test(x)) x = "'" + x;
    return '"' + x.replaceAll('"', '""') + '"';
  };
  const values = [['Stock','NSE sector','NSE industry','Cash','Near','Next','Status'],
    ...rows.map(r => [r.symbol,r.sector,r.industry,r.cashLeg?.symbol,r.nearLeg?.symbol,r.nextLeg?.symbol,status(r)])];
  const url = URL.createObjectURL(new Blob([values.map(row => row.map(cell).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' }));
  const a = h('a', { href: url, download: 'market-pulse-current-futures-coverage.csv' });
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function recordedSpark(row) {
  const d = RD(), a = RA(), stock = d?.dataset === 'demo' ? null : d?.stockBy?.[row.symbol];
  if (!stock || !d?.scans?.[a]) return h('p', { class: 'muted small', text: 'Recorded stock readings unavailable for the selected session.' });
  const vals = d.scans.slice(0, a + 1).map((scan, i) => !scan.eod && stock.pres[i] ? val(stock, 'price_pct', i) : null);
  const actual = vals.filter(isNum), current = stock.pres[a] ? val(stock, 'price_pct', a) : null;
  const box = h('div', { class: 'su-spark' }, h('div', { class: 'su-spark-head' },
    h('span', { text: d.date + ' · ' + d.scans[a].range + ' IST' }),
    h('strong', { text: isNum(current) ? fmtPx(current) : 'Unavailable' })));
  box.append(h('div', { class: 'muted small', text: 'Change from previous close · recorded scans through the selected time' }));
  if (actual.length < 2) { box.append(h('p', { class: 'muted small', text: 'Not enough intraday readings for a line.' })); return box; }
  const lo = Math.min(...actual), hi = Math.max(...actual), range = hi - lo;
  const first = d.scans[0].start, last = d.scans[a].start;
  const X = i => 8 + (d.scans[i].start - first) / Math.max(1, last - first) * 344;
  const Y = v => range ? 8 + (hi - v) / range * 54 : 35;
  const svg = s('svg', { viewBox: '0 0 360 70', width: '100%', role: 'img', 'aria-label': 'Recorded percentage change; missing readings break the line' });
  let path = '', previous = false;
  vals.forEach((v, i) => { if (!isNum(v)) { previous = false; return; }
    const contiguous = i > 0 && d.scans[i].start - d.scans[i - 1].start === d.scans[i - 1].tf;
    path += (previous && contiguous ? ' L ' : ' M ') + X(i) + ' ' + Y(v); previous = true;
    s('circle', { cx: X(i), cy: Y(v), r: 1.6, fill: 'var(--su-accent)' }, svg);
  });
  s('path', { d: path, fill: 'none', stroke: 'var(--su-accent)', 'stroke-width': 1.5 }, svg);
  box.append(svg); return box;
}
function inspector(row, close) {
  return h('aside', { class: 'su-inspector', 'aria-label': row.symbol + ' instrument inspector', tabindex: -1,
    onkeydown: e => { if (e.key === 'Escape') close(); } },
    h('div', { class: 'su-inspector-head' }, h('div', {},
      h('div', { class: 'su-kicker', text: 'Instrument inspector' }), h('h2', { text: row.symbol }),
      h('p', { text: [row.sector, row.industry].filter(Boolean).join(' · ') || 'Classification unavailable' })),
      h('button', { class: 'btn ghost', type: 'button', onclick: close, 'aria-label': 'Close inspector', text: '×' })),
    recordedSpark(row),
    h('div', { class: 'su-kicker', text: 'Current Kite instrument mapping' }),
    ...[['Cash',row.cashLeg,'cash'],['Near',row.nearLeg,'near'],['Next',row.nextLeg,'next']].map(([name,leg,type]) =>
      h('div', { class: 'su-detail' }, h('span', { text: name }), h('div', {}, legLink(leg,type),
        leg?.expiry ? h('div', { class: 'muted small', text: 'Expiry ' + leg.expiry }) : null))),
    h('div', { class: 'su-detail' }, h('span', { text: 'Mapping status' }), h('strong', { text: status(row) })));
}
function feedCoverage(setup, c) {
  if (c.stocks == null) return h('div', { class: 'card pad muted', text: c.error ? 'Could not load Kite contracts: ' + c.error : 'Loading Kite contracts…' });
  const stocks = c.stocks, body = h('tbody'), count = h('span', { class: 'su-count', role: 'status' });
  const dock = h('div'), sectorBar = h('div', { class: 'su-filters' });
  const oldSearch = document.activeElement?.id === 'su-ledger-search' ? document.activeElement : null;
  const selection = oldSearch ? [oldSearch.selectionStart, oldSearch.selectionEnd] : null;
  const search = h('input', { id: 'su-ledger-search', class: 'input', type: 'search', value: ledger.query, placeholder: 'Filter stock, sector or contract…', 'aria-label': 'Filter instrument registry', oninput: e => { ledger.query = e.target.value; draw(); } });
  if (selection) queueMicrotask(() => { if (search.isConnected && document.activeElement === document.body) { search.focus({ preventScroll: true }); if (selection[0] != null) search.setSelectionRange(...selection); } });
  const density = h('button', { class: 'btn ghost', type: 'button', text: ledger.compact ? 'Compact' : 'Comfortable', 'aria-pressed': String(ledger.compact), onclick: () => {
    ledger.compact = !ledger.compact; density.textContent = ledger.compact ? 'Compact' : 'Comfortable';
    density.setAttribute('aria-pressed', String(ledger.compact)); frame.classList.toggle('su-compact', ledger.compact);
  } });
  const headers = [['symbol','Stock'],['sector','NSE sector'],['industry','NSE industry'],['cashLeg','Cash'],['nearLeg','Near'],['nextLeg','Next']];
  const head = h('tr');
  function drawHead() {
    head.replaceChildren(...headers.map(([key, label]) => h('th', { scope: 'col', 'aria-sort': ledger.sort === key ? (ledger.dir === 1 ? 'ascending' : 'descending') : 'none' },
      h('button', { class: 'su-sort', type: 'button', text: label + (ledger.sort === key ? ledger.dir === 1 ? ' ↑' : ' ↓' : ' ↕'), onclick: () => {
        ledger.dir = ledger.sort === key ? -ledger.dir : 1; ledger.sort = key; draw();
      } }))), h('th', { scope: 'col', text: 'Status' }));
  }
  const frame = h('div', { class: 'mq-table-w su-ledger' + (ledger.compact ? ' su-compact' : '') },
    h('table', { class: 'mq-table' }, h('thead', {}, head), body));
  const sectors = [...new Set(stocks.map(x => x.sector).filter(Boolean))].sort();
  if (ledger.sector && !sectors.includes(ledger.sector)) ledger.sector = '';
  function drawFilters() {
    const choices = [['', 'All', stocks.length], ...sectors.map(sec => [sec, sec, stocks.filter(x => x.sector === sec).length])];
    sectorBar.replaceChildren(...choices.map(([key,label,n]) => h('button', { type: 'button', class: 'su-filter', 'aria-pressed': String(!ledger.exceptions && ledger.sector === key), text: label + ' (' + n + ')',
      onclick: () => { ledger.sector = key; ledger.exceptions = false; draw(); } })),
      h('button', { type: 'button', class: 'su-filter su-exception', 'aria-pressed': String(ledger.exceptions), text: 'Exceptions (' + stocks.filter(partial).length + ')',
        onclick: () => { ledger.sector = ''; ledger.exceptions = !ledger.exceptions; draw(); } }));
  }
  function showInspector(symbol, focus = false) {
    ledger.selected = symbol;
    const row = stocks.find(x => x.symbol === symbol);
    dock.replaceChildren(...(row ? [inspector(row, () => { ledger.selected = null; dock.replaceChildren(); })] : []));
    if (focus && row) dock.firstElementChild.focus();
  }
  function draw() {
    const rows = filteredRows(stocks); count.textContent = rows.length + ' of ' + stocks.length + ' shown'; drawHead(); drawFilters();
    body.replaceChildren(...rows.map(row => h('tr', {},
      h('th', { scope: 'row' }, h('button', { class: 'su-stock', type: 'button', onclick: () => showInspector(row.symbol, true), text: row.symbol })),
      h('td', { text: row.sector || 'Unavailable' }), h('td', { text: row.industry || 'Unavailable' }),
      h('td', {}, legLink(row.cashLeg,'cash')), h('td', {}, legLink(row.nearLeg,'near')), h('td', {}, legLink(row.nextLeg,'next')),
      h('td', {}, h('span', { class: 'su-status' + (partial(row) ? ' su-exception' : '') }, h('i'), status(row))))));
    if (!rows.length) body.append(h('tr', {}, h('td', { colspan: 7, class: 'su-empty', text: 'No matching instruments.' })));
  }
  draw(); if (ledger.selected) showInspector(ledger.selected);
  return h('div', { class: 'su-coverage' },
    h('div', { class: 'su-diagnostic' },
      h('div', {}, h('span', { class: 'su-kicker', text: 'Current registry · not historical' }),
        h('div', { text: 'Near: ' + (c.nearMonth || 'Unavailable') + ' · Next: ' + (c.nextMonth || 'Unavailable') })),
      c.missing.length ? h('div', { class: 'su-exceptions' }, h('span', { text: 'Collector reports no current future:' }),
        ...c.missing.map(symbol => h('button', { class: 'su-filter su-exception', type: 'button', disabled: !stocks.some(x => x.symbol === symbol), onclick: () => showInspector(symbol, true), text: symbol }))) : null,
      setup?.requests == null ? null : h('div', { class: 'muted small', text: 'Kite minute history: ' + number(setup.requests) + ' request windows · ' + number(setup.failed_requests) + ' failed' })),
    h('div', { class: 'su-toolbar' }, search, count, density,
      h('button', { class: 'btn ghost', type: 'button', onclick: () => exportCoverage(filteredRows(stocks)), text: 'Export CSV' })),
    sectorBar, frame, dock);
}

function groupHead(id, title, sub) {
  return h('div', { id, class: 'su-group' }, h('div', { class: 'su-group-n' }, h('h2', { text: title }), h('p', { text: sub })));
}
/** Give a card an id so the “On this page” links can reach it. */
function anchor(id, node) { if (node) { node.id = id; node.classList.add('su-anchor'); } return node; }

function poll() {
  clearTimeout(pollT);
  pollT = setTimeout(async () => {
    const s = await api('/api/pipeline/status').catch(() => null);
    if (s && cache.setup && cache.setup.data) { cache.setup.data.pipeline = s; hooks.render(); }
    if (s && s.running) poll();
    else { refresh('setup'); refresh('strategy'); refresh('last90'); }
  }, 1500);
}
