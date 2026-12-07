// The old Data tab's parts (shown on Setup since 1 Dec 2026): start live data (remove the demo), display settings,
// the day's scans, data quality, datasets and the metric registry. Destructive buttons ask twice, inline (no browser pop-ups).
import { state, RD as D, RA as A, cfg, api, store, hooks, toast, section, pageHead, seg, h, icon, ICON } from './core.js';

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

async function afterChange(msg) {
  state.follow = true;
  await hooks.refresh(true);
  if (msg) toast(msg);
}

/** The parts of the old Data tab, drawn inside Setup since 1 Dec 2026 (setup.js). A part needing a scan is null without one. */
export function dataParts() {
  const meta = state.meta, d = D();
  const days = meta.days, liveDays = days.filter((x) => !x.eod);
  return {
    start: startCard(liveDays), display: displayCard(),
    scans: d && d.T ? scansCard(d) : null, quality: d && d.T ? qualityCard(d) : null,
    datasets: datasetsCard(days), registry: registryCard(),
  };
}
/** The old Data tab as one page. No tab opens it any more (an old #data address lands on Setup); kept for reference. */
export function renderData(el) {
  const p = dataParts();
  el.replaceChildren(...[
    pageHead('Data', 'Your scans, the demo day and how the page looks. Everything stays on this computer, in data/sector_pulse.db.'),
    h('div', { class: 'row2' }, p.start, p.display), p.scans, p.quality, p.datasets, p.registry,
  ].filter(Boolean));
}

// ---------------------------------------------------------------- start live data
function startCard(liveDays) {
  const step = (n, title, ...body) => h('li', { class: 'step' }, h('span', { class: 'crit-n', text: String(n) }), h('div', {}, h('b', { text: title }), h('div', { class: 'step-b' }, ...body)));
  const steps = h('ol', { class: 'steps' },
    step(1, 'Open the Zerodha session', 'The collector supplies minute candles for intraday views. Setup and the NSE daily reports work before sign-in.'),
    step(2, 'Fetch NSE reports', 'Use the daily-run controls above to fetch, validate and load all published reports.'),
    step(3, 'Import an NSE delivery file', 'The original security-wise NSE delivery CSV goes in this uploader. Other official NSE files can be placed in the inbox shown above and picked up by the next full run.',
      h('div', { class: 'step-a' }, h('button', { type: 'button', class: 'btn', onclick: () => hooks.openUpload() }, icon(ICON.plus, 13), 'Import delivery report'))),
    step(4, 'Follow the latest session', `The page checks for new data every ${cfg().poll_seconds} seconds. When a day has only official closes, the date picker marks it NSE close.`));
  const status = liveDays.length
    ? h('div', { class: 'okline' }, h('i', { class: 'live-dot' }), `Latest Zerodha scan: ${fmtDay(liveDays[0].date)} at ${liveDays[0].last} IST.`)
    : h('div', { class: 'muted small', text: 'No Zerodha minute candles are available yet.' });
  const card = section('Start with live data', 'Zerodha intraday data and NSE end-of-day reports.', null, h('div', { class: 'pad' }, steps, status));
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
  const exp = h('a', { class: 'btn ghost sm', href: `/api/export.csv?dataset=${encodeURIComponent(d.dataset)}&date=${encodeURIComponent(d.date)}`, download: `market-pulse-${d.date}.csv` }, icon(ICON.download, 13), 'Export this day as CSV');
  const cols = '120px 90px 80px 170px 70px minmax(120px, 1fr) 110px 96px';
  const head = h('div', { class: 'tb-row tb-head', style: { gridTemplateColumns: cols } }, ...['Candle (IST)', 'Timeframe', 'Candles', 'Interval', 'Rows', 'Source', 'Warnings', ''].map((t) => h('span', { text: t })));
  const rows = d.scans.map((x, t) => h('div', { class: 'tb-row' + (t === a ? ' sel' : ''), style: { gridTemplateColumns: cols } },
    h('a', { href: '#', class: 'b', text: x.range, title: `Captured at ${x.time} IST`, onclick: (ev) => { ev.preventDefault(); hooks.setAsof(t); } }),
    h('span', { text: x.eod ? 'Daily' : `${x.tf} min` }), h('span', { text: x.eod ? '—' : String(x.candles) }),
    h('span', { class: x.span > 1 || (t > 0 && !x.comparable) ? 'warn' : 'muted2', text: x.eod ? 'NSE close' : t === 0 ? 'first scan' : !x.comparable ? 'not comparable' : x.span === 1 ? '1 candle' : `${x.span} candles (a scan was missed)` }),
    h('span', { text: String(x.rows) }), h('span', { class: 'muted2 ell', title: [x.source, x.scan_id && `Scan ID ${x.scan_id}`, x.sha && `SHA-256 ${x.sha}…`].filter(Boolean).join(' · '), text: [x.scan_id && `ID ${x.scan_id}`, x.source].filter(Boolean).join(' · ') }),
    x.warnings.length ? h('details', { class: 'warns' }, h('summary', { text: `${x.warnings.length} warning${x.warnings.length === 1 ? '' : 's'}` }), h('ul', {}, ...x.warnings.map((w) => h('li', { text: w })))) : h('span', { class: 'muted', text: 'none' }),
    h('span', {})));
  return section(`Scans on ${fmtDay(d.date, true)}`, d.scans[a].eod ? 'Official NSE end-of-day figures.' : `${d.T} Zerodha scan${d.T === 1 ? '' : 's'}.`, exp,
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
  if (d.scans[a].eod) return section('Data quality · NSE close', 'Official NSE reports for the selected date.', null,
    h('ul', { class: 'qlist' },
      h('li', { text: `${q.stocks} mapped stocks and ${q.benchmarks.length} benchmarks.` }),
      h('li', { text: 'Intraday candle and OI event readings are unavailable for this date.' })));
  const li = (label, items, empty) => h('li', {}, h('b', { text: label + ': ' }), items && items.length ? items.join(', ') : h('span', { class: 'muted', text: empty || 'none' }));
  const miss = Object.entries(q.missing || {}).map(([k, x]) => `${k} (${x.length}: ${x.slice(0, 6).join(', ')}${x.length > 6 ? '…' : ''})`);
  return section(`Data quality · ${d.scans[a].range} candle`, 'What this scan contains, and anything odd in it.', null, h('ul', { class: 'qlist' },
    h('li', {}, h('b', { text: 'Rows: ' }), `${q.rows} (${q.stocks} mapped stocks, ${q.unmapped.length} unmapped, ${q.benchmarks.length} index or futures rows). ${(cfg().ignore_symbols || []).join(', ')} are ignored on upload.`),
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
function datasetsCard(days) {
  const eod = days.filter((day) => day.eod);
  const live = days.filter((day) => !day.eod);
  const row = (label, text) => h('div', { class: 'ds-row' },
    h('span', { class: 'ds-n' }, h('b', { text: label })), h('span', { class: 'muted2', text }));
  return section('Datasets', 'Reports and candles in the local DuckDB.', null,
    h('div', { class: 'pad' },
      h('div', { class: 'ds-list' },
        row('NSE end of day', `${eod.length} sessions with the official close in view`),
        row('Zerodha intraday', `${live.reduce((n, day) => n + day.scans, 0)} scans across ${live.length} sessions`)),
      h('div', { class: 'ds-actions' },
        h('button', { type: 'button', class: 'btn ghost sm', onclick: async () => {
          try {
            const report = await api('/api/reload-reference', {});
            await afterChange(`NSE classifications refreshed for ${report.stocks} stocks in ${report.sectors} sectors.`);
          } catch (e) { toast(e.message); }
        } }, 'Reload sector and industry classifications'))));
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
