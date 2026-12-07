// Setup (1 Dec 2026, Arhaan): one page for everything you set up or check. The old Data tab now lives here.
//   1. Daily run    : fetch EOD data and run the strategy, your capital, the NSE files got or missing, the routine
//   2. Scans & data : add scans and start live data, display, today's scans, data quality, datasets, metric registry
//   3. Glossary     : the daily NSE files, then the Screener 2 columns (always last)
// The daily-run parts read /api/setup; the scan parts read the stored day, so each still shows if the other fails.
import { api, h, toast, hooks, pageHead } from './core.js';
import { cache, load, refresh, kv } from './strategy.js';
import { dataParts } from './data.js';

const GROUPS = [['su-feed', 'Futures coverage'], ['su-run', 'Daily run'], ['su-data', 'Scans and data'], ['su-display', 'Display'], ['su-quality', 'Data quality'], ['su-datasets', 'Datasets'], ['su-registry', 'Metric registry'], ['su-glossary', 'Glossary']];

let pollT = null;
export function renderSetup(el) {
  const c = cache.setup || {};
  load('setup', '/api/setup', 8000);
  const d = c.data, p = (d && d.pipeline) || {};
  el.append(pageHead('Setup', 'The nightly run, your scans and data, how the page looks, and what every file and column means.'));
  el.append(h('nav', { class: 'su-nav', 'aria-label': 'On this page' }, h('span', { class: 'su-nav-k', text: 'On this page' }),
    ...GROUPS.map(([id, t]) => h('a', { href: '#' + id, text: t, onclick: (ev) => { ev.preventDefault(); document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }); } }))));
  el.append(groupHead('su-feed', 'Futures coverage', 'Cash, near and next contracts from the Kite instrument list.'),
    feedCoverage(d));

  // ---------------------------------------------------------------- 1. daily run
  el.append(groupHead('su-run', 'Daily run', 'Fetch NSE’s end-of-day files, rebuild the strategy, and check which files arrived.'));
  if (!d) {
    el.append(h('div', { class: 'card pad muted', text: c.error ? `Could not load the daily run: ${c.error}` : 'Loading the daily run…' }));
  } else {
    const log = h('pre', { class: 'mq-log', text: (p.lines || []).join('\n') || 'No run yet in this session.' });
    const run = (mode, allow) => async () => {
      try { await api('/api/pipeline/run', { mode, allow_missing: allow }); toast(mode === 'strategy' ? 'Strategy run started' : 'Fetch and run started'); refresh('setup'); hooks.render(); poll(); } catch (e) { toast(e.message); }
    };
    el.append(h('div', { class: 'card mq-run' },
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
  try { parts = dataParts(); } catch (e) { console.error(e); el.append(h('div', { class: 'card pad muted', text: `Could not draw the scans and data: ${e.message}` })); }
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

function feedCoverage(setup) {
  load('feedRoster', '/api/watchlist', 180000, null);
  const roster = cache.feedRoster || {};
  if (!roster.data) return h('div', { class: 'card pad muted', text: roster.error || 'Loading Kite contracts…' });

  const expiryMonth = leg => leg.expiry?.slice(0, 7);
  const listedMonths = roster.data.flatMap(row => row.instruments.map(expiryMonth)).filter(Boolean).sort();
  const nearMonth = listedMonths[0];
  const [year, month] = nearMonth?.split('-').map(Number) || [];
  const nextMonth = nearMonth ? new Date(Date.UTC(year, month, 1)).toISOString().slice(0, 7) : null;
  const stocks = roster.data.filter(row => !row.benchmark && row.resolved).map(row => ({
    ...row, cashLeg: row.instruments.find(leg => leg.id === row.cash),
    nearLeg: nearMonth ? row.instruments.find(leg => expiryMonth(leg) === nearMonth) : null,
    nextLeg: nextMonth ? row.instruments.find(leg => expiryMonth(leg) === nextMonth) : null,
  }));
  const missing = (setup?.collector?.missing_mappings || [])
    .filter(value => value.startsWith('no current future for ')).map(value => value.slice('no current future for '.length));
  const count = key => stocks.filter(row => row[key]).length;
  const link = leg => leg ? h('a', { href: '/chart?' + new URLSearchParams({ instrument: leg.id, interval: '1' }),
    target: '_blank', rel: 'noopener', text: leg.symbol, title: leg.expiry ? `Expiry ${leg.expiry}` : 'Open cash chart' }) : 'Unavailable';
  const label = `${stocks.length} stocks · ${count('cashLeg')} cash · ${count('nearLeg')} near · ${count('nextLeg')} next`;
  const headers = ['Stock', 'NSE sector', 'NSE industry', 'Cash', 'Near', 'Next'];
  const rows = stocks.map(row => h('tr', {}, h('th', { scope: 'row', text: row.symbol }),
    h('td', { text: row.sector }), h('td', { text: row.industry }),
    h('td', {}, link(row.cashLeg)), h('td', {}, link(row.nearLeg)), h('td', {}, link(row.nextLeg))));
  return h('div', { class: 'card pad' }, h('b', { text: label }),
    missing.length ? h('p', { class: 'muted small', text: `Configured stocks without a current future in Kite: ${missing.join(', ')}.` }) : null,
    setup?.requests == null ? null : h('p', { class: 'muted small', text: `Kite minute history: ${setup.requests} request windows · ${setup.failed_requests} failed.` }),
    h('div', { class: 'mq-table-w' }, h('table', { class: 'mq-table' },
      h('thead', {}, h('tr', {}, ...headers.map(text => h('th', { scope: 'col', text })))),
      h('tbody', {}, ...rows))));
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
