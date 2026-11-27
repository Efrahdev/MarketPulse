// Data: start live data (remove the demo), display settings, the day's scans, data quality,
// datasets and the metric registry. Destructive buttons ask twice, inline (no browser pop-ups).
import { state, D, A, cfg, api, store, hooks, toast, section, pageHead, seg, h, v, mixc, icon, ICON } from './core.js';

export const display = {
  theme: () => store.get('theme', (state.meta?.config?.theme || 'dark').toLowerCase().startsWith('light') ? 'light' : 'dark'),
  oic: () => store.get('oic', /blue|orange/i.test(state.meta?.config?.oi_colours || '') ? 'bo' : 'gr'),
  apply() {
    const r = document.documentElement;
    r.classList.toggle('mp-dark', this.theme() === 'dark');
    r.classList.toggle('mp-light', this.theme() === 'light');
    r.classList.toggle('oi-gr', this.oic() === 'gr');
    r.classList.toggle('oi-bo', this.oic() === 'bo');
  },
};
export function fmtDay(date, long = false) {
  try { return new Date(date + 'T00:00:00').toLocaleDateString('en-GB', long ? { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' } : { weekday: 'short', day: 'numeric', month: 'short' }); } catch { return date; }
}

/** A button that needs a second click within 4 seconds before it runs. */
function confirmBtn(label, confirmLabel, run, cls = 'btn danger') {
  const b = h('button', { type: 'button', class: cls, text: label });
  let armed = false, tm;
  b.addEventListener('click', async () => {
    if (!armed) { armed = true; b.textContent = confirmLabel; b.classList.add('armed'); tm = setTimeout(() => { armed = false; b.textContent = label; b.classList.remove('armed'); }, 4000); return; }
    clearTimeout(tm); b.disabled = true; b.textContent = 'Working…';
    try { await run(); } catch (e) { toast('Failed: ' + e.message); b.disabled = false; b.textContent = label; b.classList.remove('armed'); armed = false; }
  });
  return b;
}
async function afterChange(msg) {
  state.follow = true;
  await hooks.refresh(true);
  if (msg) toast(msg);
}

export function renderData(el) {
  const meta = state.meta, d = D();
  const days = meta.days, hasDemo = days.some((x) => x.dataset === 'demo'), liveDays = days.filter((x) => x.dataset !== 'demo');
  el.replaceChildren(...[
    pageHead('Data', 'Your scans, the demo day and how the page looks. Everything stays on this computer, in data/sector_pulse.db.'),
    h('div', { class: 'row2' }, startCard(hasDemo, liveDays), displayCard()),
    d && d.T ? scansCard(d) : null,
    d && d.T ? qualityCard(d) : null,
    datasetsCard(days, hasDemo),
    registryCard(),
  ].filter(Boolean));
}

// ---------------------------------------------------------------- start live data
function startCard(hasDemo, liveDays) {
  const c = cfg();
  const step = (n, title, ...body) => h('li', { class: 'step' }, h('span', { class: 'crit-n', text: String(n) }), h('div', {}, h('b', { text: title }), h('div', { class: 'step-b' }, ...body)));
  const tfs = (c.timeframes || [5, 15, 30, 75]).join(', ');
  const steps = h('ol', { class: 'steps' },
    step(1, hasDemo ? 'Remove the demo day' : 'Demo day removed',
      hasDemo ? 'It is sample data. Removing it leaves your own scans untouched, and it does not come back when you restart.' : 'The demo is gone and will not come back on restart. You can reload it below if you ever want it.',
      hasDemo ? h('div', { class: 'step-a' }, confirmBtn('Remove the demo', 'Click again to remove', async () => { const r = await api('/api/remove-demo', {}); await afterChange(`Removed ${r.deleted} demo scans. Your live scans are untouched.`); }, 'btn primary')) : null),
    step(2, 'Export your Pine Screener table as CSV', 'One CSV per scan, taken just after a candle closes. Keep the column headers as they are.'),
    step(3, 'Add it with its capture time',
      'Press ', h('b', { text: 'Add scan' }), ` (or drop the file anywhere on this page), then pick the date, the candle timeframe (${tfs} min) and the capture time in IST. The time is required.`,
      h('div', { class: 'step-a' }, h('button', { type: 'button', class: 'btn', onclick: () => hooks.openUpload() }, icon(ICON.plus, 13), 'Add scan')),
      c.inbox_enabled ? h('div', { class: 'muted small' }, 'Or save the file into the ', h('code', { text: 'inbox' }), ' folder named like ', h('code', { text: '2026-11-27_0930_15m.csv' }), ': it is picked up within a few seconds.') : null),
    step(4, 'Repeat after each candle', `The page checks for new scans every ${c.poll_seconds} seconds and moves to the newest one while Live is on.`));
  const status = liveDays.length
    ? h('div', { class: 'okline' }, h('i', { class: 'live-dot' }), `${liveDays.reduce((p, x) => p + x.scans, 0)} live scan${liveDays.reduce((p, x) => p + x.scans, 0) === 1 ? '' : 's'} on ${liveDays.length} day${liveDays.length === 1 ? '' : 's'}; the newest is ${fmtDay(liveDays[0].date)} at ${liveDays[0].last}.`)
    : h('div', { class: 'muted small', text: 'No live scans yet.' });
  const card = section('Start with live data', 'Four steps from the demo day to your own scans.', null, h('div', { class: 'pad' }, steps, status,
    h('details', { class: 'cli' }, h('summary', { text: 'The same from the command line' }),
      h('pre', { text: 'python app.py demo --remove     # remove the demo day only\npython app.py reset --yes        # delete every scan, live and demo\npython app.py ingest FILE --time 09:30 --tf 15' }))));
  card.classList.add('grow16');
  return card;
}

// ---------------------------------------------------------------- display settings
function displayCard() {
  const th = display.theme(), oc = display.oic();
  const sw = (a, b) => h('span', { class: 'sw' }, h('i', { style: { background: a } }), h('i', { style: { background: b } }));
  const card = section('Display', 'Saved in this browser only.', null, h('div', { class: 'pad set' },
    h('div', { class: 'set-row' }, h('div', {}, h('b', { text: 'Theme' }), h('div', { class: 'muted small', text: 'Dark is the default.' })),
      seg([{ v: 'dark', t: 'Dark' }, { v: 'light', t: 'Light' }], th, (k) => { store.set('theme', k); display.apply(); hooks.render(); }, 'Theme')),
    h('div', { class: 'set-row' }, h('div', {}, h('b', { text: 'OI colours' }), h('div', { class: 'muted small', text: 'Added and reduced open interest. Green/red matches price; blue/orange keeps OI apart from price.' })),
      h('div', { class: 'seg' },
        ...[['gr', 'Green / red', '#2FD0A0', '#F2605A'], ['bo', 'Blue / orange', '#5B9CFF', '#E08A2E']].map(([k, t, a, b]) => h('button', { type: 'button', class: oc === k ? 'on' : '', 'aria-pressed': String(oc === k),
          onclick: () => { store.set('oic', k); display.apply(); hooks.render(); } }, sw(a, b), t)))),
    h('div', { class: 'muted small', text: 'The default for both comes from reference/config.json ("theme" and "oi_colours").' })));
  card.classList.add('grow1');
  return card;
}

// ---------------------------------------------------------------- scans of this day
function scansCard(d) {
  const a = A();
  const exp = h('a', { class: 'btn ghost sm', href: `/api/export.csv?dataset=${encodeURIComponent(d.dataset)}&date=${encodeURIComponent(d.date)}` }, icon(ICON.download, 13), 'Export this day as CSV');
  const cols = '90px 90px 80px 170px 70px minmax(120px, 1fr) 110px 96px';
  const head = h('div', { class: 'tb-row tb-head', style: { gridTemplateColumns: cols } }, ...['Capture (IST)', 'Timeframe', 'Candles', 'Interval', 'Rows', 'Source', 'Warnings', ''].map((t) => h('span', { text: t })));
  const rows = d.scans.map((x, t) => h('div', { class: 'tb-row' + (t === a ? ' sel' : ''), style: { gridTemplateColumns: cols } },
    h('a', { href: '#', class: 'b', text: x.time, onclick: (ev) => { ev.preventDefault(); hooks.setAsof(t); } }),
    h('span', { text: `${x.tf} min` }), h('span', { text: String(x.candles) }),
    h('span', { class: x.span > 1 || (t > 0 && !x.comparable) ? 'warn' : 'muted2', text: t === 0 ? 'first scan' : !x.comparable ? 'not comparable' : x.span === 1 ? '1 candle' : `${x.span} candles (a scan was missed)` }),
    h('span', { text: String(x.rows) }), h('span', { class: 'muted2 ell', text: x.source || '' }),
    x.warnings.length ? h('details', { class: 'warns' }, h('summary', { text: `${x.warnings.length} warning${x.warnings.length === 1 ? '' : 's'}` }), h('ul', {}, ...x.warnings.map((w) => h('li', { text: w })))) : h('span', { class: 'muted', text: 'none' }),
    confirmBtn('Delete', 'Sure?', async () => { await api('/api/delete-snapshot', { id: x.id }); await afterChange(`Deleted the ${x.time} scan.`); }, 'btn ghost sm danger')));
  return section(`Scans on ${fmtDay(d.date, true)}`, `${d.dataset === 'demo' ? 'Demo dataset' : `Dataset “${d.dataset}”`} · ${d.T} scan${d.T === 1 ? '' : 's'}. Adding a scan at an existing time replaces it.`, exp,
    h('div', { class: 'tb-scroll' }, h('div', { class: 'tb' }, head, ...rows)));
}

// ---------------------------------------------------------------- data quality
const BARS_CHK = {
  over: 'count is above the candles so far (capture time too early?)',
  short: 'count is below the unusual readings already seen today',
  fell: 'count fell since the previous scan',
  step: 'count moved by a different amount than this candle’s reading says',
};
function qualityCard(d) {
  const a = A(), q = d.quality[a];
  if (!q) return null;
  const li = (label, items, empty) => h('li', {}, h('b', { text: label + ': ' }), items && items.length ? items.join(', ') : h('span', { class: 'muted', text: empty || 'none' }));
  const miss = Object.entries(q.missing || {}).map(([k, x]) => `${k} (${x.length}: ${x.slice(0, 6).join(', ')}${x.length > 6 ? '…' : ''})`);
  return section(`Data quality at ${q.time}`, 'What this scan contains, and anything odd in it.', null, h('ul', { class: 'qlist' },
    h('li', {}, h('b', { text: 'Rows: ' }), `${q.rows} (${q.stocks} mapped stocks, ${q.unmapped.length} unmapped, ${q.benchmarks.length} index or futures rows). ${(cfg().ignore_symbols || []).join(' and ')} are ignored on upload.`),
    h('li', {}, h('b', { text: 'Candles so far: ' }), `${q.candles}, of which ${q.candles - (q.unread || []).length} were read by a scan`),
    li('Candles no scan has read (their OI added/reduced % are unknown, not zero)', q.unread),
    li('Unmapped stocks (their own row; assign them in reference/instrument_overrides.csv)', q.unmapped),
    li('Index and futures rows (benchmarks, never counted in breadth)', q.benchmarks),
    li('Blank values among stocks (stored as missing, never as zero)', miss),
    li('Impossible PD flag combinations (location left blank)', q.loc_bad),
    li('OI added % and OI reduced % both above zero (one candle cannot do both; left out of event counts)', q.ev_both),
    h('li', {}, h('b', { text: 'Screener 2 bar counts (columns 9 and 10): ' }), q.bars_src
      ? `${q.bars_src} stock${q.bars_src === 1 ? '' : 's'} carry them; they are the unusual-candle counts (k of ${q.candles} candles).`
      : h('span', { class: 'muted', text: 'not in this scan (Screener 2 before 2.05), so counts are rebuilt from the readings the scans made' })),
    li('Bar-count cross-check failures (count vs this candle’s OI added/reduced %, never falling, never above the candles so far)',
      (q.bars_chk || []).map((x) => `${x.sym} ${x.side}: ${BARS_CHK[x.code] || x.code}`), 'none: every count agrees with the readings'),
    li(`Sectors with fewer than ${cfg().thin_group_n} names`, q.thin),
    a > 0 ? li('New since the previous scan', q.new_symbols) : null,
    a > 0 ? li('Missing since the previous scan', q.dropped_symbols) : null));
}

// ---------------------------------------------------------------- datasets and reset
function datasetsCard(days, hasDemo) {
  const names = [...new Set(days.map((x) => x.dataset))];
  const rows = names.map((name) => {
    const ds = days.filter((x) => x.dataset === name), n = ds.reduce((p, x) => p + x.scans, 0);
    return h('div', { class: 'ds-row' }, h('span', { class: 'ds-n' }, h('b', { text: name }), name === 'demo' ? h('span', { class: 'badge', text: 'DEMO' }) : null),
      h('span', { class: 'muted2', text: `${ds.length} day${ds.length === 1 ? '' : 's'} · ${n} scan${n === 1 ? '' : 's'} · ${ds.map((x) => fmtDay(x.date)).slice(0, 4).join(', ')}${ds.length > 4 ? '…' : ''}` }),
      name === 'demo'
        ? confirmBtn('Remove the demo', 'Click again to remove', async () => { const r = await api('/api/remove-demo', {}); await afterChange(`Removed ${r.deleted} demo scans.`); }, 'btn ghost sm danger')
        : confirmBtn(`Remove “${name}”`, `Remove all ${n}?`, async () => { await api('/api/delete-dataset', { dataset: name }); await afterChange(`Removed the ${name} dataset.`); }, 'btn ghost sm danger'));
  });
  const input = h('input', { class: 'input', placeholder: 'Type DELETE', 'aria-label': 'Type DELETE to confirm', autocomplete: 'off' });
  const wipe = h('button', { type: 'button', class: 'btn danger', disabled: true, text: 'Delete everything' });
  input.addEventListener('input', () => { wipe.disabled = input.value.trim() !== 'DELETE'; });
  wipe.addEventListener('click', async () => {
    wipe.disabled = true; wipe.textContent = 'Deleting…';
    try { const r = await api('/api/reset-all', { confirm: 'DELETE' }); await afterChange(`Deleted ${r.deleted} scans. The app is empty and ready for live data.`); } catch (e) { toast('Failed: ' + e.message); wipe.textContent = 'Delete everything'; }
  });
  return section('Datasets', '“live” holds your scans; “demo” holds the sample day.', null, h('div', { class: 'pad' },
    rows.length ? h('div', { class: 'ds-list' }, ...rows) : h('div', { class: 'muted', text: 'No scans stored.' }),
    h('div', { class: 'ds-actions' },
      h('button', { type: 'button', class: 'btn ghost sm', onclick: async () => { await api('/api/load-demo', {}); await afterChange('Demo day loaded.'); } }, hasDemo ? 'Reload the demo day' : 'Load the demo day again'),
      h('button', { type: 'button', class: 'btn ghost sm', onclick: async () => { const r = await api('/api/reload-reference', {}); await afterChange(`Sector map: ${r.stocks} stocks in ${r.sectors} sectors; ${r.overrides} override(s).`); } }, 'Reload sector map and overrides')),
    h('div', { class: 'danger-zone' }, h('div', {}, h('b', { text: 'Start completely empty' }), h('div', { class: 'muted small', text: 'Deletes every scan, live and demo. The sector map and your settings stay. This cannot be undone.' })),
      h('div', { class: 'dz-a' }, input, wipe))));
}

// ---------------------------------------------------------------- metric registry
function registryCard() {
  const cols = '150px 170px 90px 90px minmax(260px, 1fr)';
  const head = h('div', { class: 'tb-row tb-head', style: { gridTemplateColumns: cols } }, ...['Key', 'Column', 'Kind', 'Origin', 'Meaning'].map((t) => h('span', { text: t })));
  const rows = (state.meta.metrics || []).map((m) => h('div', { class: 'tb-row', style: { gridTemplateColumns: cols } },
    h('code', { text: m.key }), h('span', { text: m.label }), h('span', { class: 'muted2', text: m.kind }), h('span', { class: 'muted2', text: m.builtin ? 'registry' : 'auto' }), h('span', { class: 'wrapt', text: m.description || '' })));
  return section('Metric registry', 'Every column the app understands. Edit reference/metrics.json, then run python app.py reprocess.', null,
    h('div', { class: 'tb-scroll' }, h('div', { class: 'tb fluid' }, head, ...rows)));
}
