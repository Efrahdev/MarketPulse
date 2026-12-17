// Setup (14 Dec 2026, owner: "remove all the clutter"). Two things only:
//   1. End of day data : the NSE reports the evening pull fetches, how each one stands on the last five weekdays,
//                        one button that pulls them all, and what the last pull did
//   2. From Zerodha    : what the Kite feed and Kite history saved each session, then the selected day's scans
// Gone from this page (still in the code base): futures coverage registry, capital, display settings, data quality,
// datasets, metric registry, glossary. Capital lives in config/nse_strategy.json (sizing → capital_rupees).
// The End of day part reads /api/setup; the scans read the stored day, so each still shows if the other fails.
import { api, h, toast, hooks, RD } from './core.js';
import { cache, load, refresh } from './strategy.js';
import { dataParts, fmtDay } from './data.js';
import { pulseInfo } from './util.js';

const GROUPS = [['su-run', 'End of day data'], ['su-kite', 'From Zerodha']];
const DAYS_SHOWN = 5;  // weekdays of report status beside each report
let pollT = null;
let pendingFocus = null;

/** Scroll to a section once it is drawn (an old End of day link names 'su-run'). Scrolling only: nothing runs. */
export function focusSetupGroup(id) { if (GROUPS.some(([g]) => g === id)) pendingFocus = id; }
export function renderSetup(el) {
  const c = cache.setup || {};
  load('setup', '/api/setup', 8000);
  const d = c.data, p = (d && d.pipeline) || {};
  el.append(h('header', { class: 'su-mast' }, h('div', {},
    h('h1', { text: 'Setup' }), h('p', { text: 'The NSE end-of-day reports, and the data Zerodha sent each day.' }))));

  // ---------------------------------------------------------------- 1. end of day data
  el.append(groupHead('su-run', 'End of day data', 'Each evening the app downloads these NSE reports, checks every file and loads it.',
    { p: [{ b: 'By hand' }, ': a file you dropped in the inbox yourself.'] }, 'Today shows missing until NSE publishes, usually after 19:30.'));
  if (pendingFocus) {
    const id = pendingFocus;
    // keep aiming until the reports have loaded, because the parts above the target change height when they do
    if (d || c.error) pendingFocus = null;
    requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ block: 'start' }));
  }
  if (!d) {
    el.append(h('div', { class: 'card pad muted', text: c.error ? `Could not load the reports: ${c.error}` : 'Loading the reports…' }));
  } else {
    // In market hours the server queues the run for their end (nse/pipeline.Nightly); force runs it now anyway.
    const ask = async (call, done) => {
      try {
        const s = await call();
        if (cache.setup?.data) cache.setup.data.pipeline = s;
        toast(s.running ? 'Pulling all data' : s.queued ? `Waits for ${s.queued.starts_at}` : done);
        refresh('setup'); hooks.render(); poll();
      } catch (e) { toast(e.message); }
    };
    const run = (force) => ask(() => api('/api/pipeline/run', { mode: 'full', allow_missing: false, force }), 'Pulling all data');
    const pull = () => run(false);
    const force = () => run(true);
    const cancel = () => ask(() => api('/api/pipeline/cancel', {}), 'Queued pull cancelled');
    const q = p.queued;
    const outcome = p.running ? `Running since ${p.started}…` : q ? `Waits for ${q.starts_at}`
      : p.rc === null || p.rc === undefined ? 'Not run since the app started'
      : p.rc === 0 ? 'Last run finished OK' : `Last run stopped (code ${p.rc})`;
    el.append(h('div', { class: 'card su-pull' },
      h('div', { class: 'su-pull-h' },
        q ? h('button', { type: 'button', class: 'btn primary', onclick: force }, 'Run now anyway')
          : h('button', { type: 'button', class: 'btn primary', disabled: p.running, onclick: pull }, 'Pull all data'),
        q ? h('button', { type: 'button', class: 'btn', onclick: cancel }, 'Cancel') : null,
        h('span', { class: 'mq-pill' + (p.running || q ? '' : p.rc === 0 ? ' fin' : p.rc ? ' stop' : ''), role: 'status', text: outcome }),
        // the saved close the strategy last read (strategy_latest.json as_of); never the day picked on the scan rail
        h('b', { class: 'su-close', text: d.snapshot_as_of ? 'NSE close · ' + d.snapshot_as_of : 'No saved close' })),
      reports(d),
      lastRun(p)));
    if (p.running || q) poll();
  }

  // ---------------------------------------------------------------- 2. from zerodha
  el.append(groupHead('su-kite', 'From Zerodha', 'One-minute candles saved from the Kite live feed and from Kite history, per session.'));
  el.append(received(d, c.error));
  try {
    const scans = RD()?.dataset === 'demo' ? null : dataParts().scans;
    if (scans) el.append(scans);
  } catch (e) { console.error(e); el.append(h('div', { class: 'card pad muted', text: `Could not draw the day's scans: ${e.message}` })); }
}

/** One bullet per NSE report: its name, what it holds, and got / missing on the last DAYS_SHOWN weekdays. */
function reports(d) {
  const days = d.status.slice(0, DAYS_SHOWN);
  const mark = { got: '✓', missing: '✗', holiday: 'H', manual: 'by hand' };
  const short = (date) => new Date(date + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  return h('div', { class: 'su-reports' },
    h('div', { class: 'su-rep su-rep-head', 'aria-hidden': 'true' }, h('span', {}),
      ...days.map((r) => h('span', { class: 'su-day', text: short(r.date) }))),
    h('ul', { class: 'su-rep-list' }, ...d.glossary.nse_files.map((f) => h('li', { class: 'su-rep' },
      h('span', { class: 'su-rep-n' }, h('b', { text: f.title }), h('span', { class: 'muted small', text: firstSentence(f.what) })),
      ...days.map((r) => {
        const s = r.holiday ? 'holiday' : r.files[f.folder];
        return h('span', { class: 'su-st su-st-' + s, title: `${f.title}, ${fmtDay(String(r.date), true)}: ${s === 'got' ? 'received' : s}`, text: mark[s] || '·' });
      })))),
    h('div', { class: 'muted small', text: '✓ received · ✗ missing · H holiday · by hand' }));
}
const firstSentence = (text) => String(text || '').split(/(?<=\.)\s/)[0];

/** What the last pull did, step by step (the run's own progress lines), folded. */
function lastRun(p) {
  const lines = p.lines || [];
  if (!lines.length) return null;
  return h('details', { class: 'su-run-log', open: !!p.running },
    h('summary', { text: p.running ? 'What the pull is doing' : 'What the last pull did' }),
    h('pre', { class: 'mq-log', text: lines.join('\n') }));
}

/** Per session: minutes saved from the live feed and from Kite history, instruments, minutes with OI, latest save. */
function received(d, error) {
  const rows = d?.received;
  if (!rows) return h('div', { class: 'card pad muted', text: error ? `Could not load what Zerodha sent: ${error}` : 'Loading…' });
  if (!rows.length) return h('div', { class: 'card pad muted', text: 'Nothing received from Zerodha in the last two weeks.' });
  const n = (x) => (x == null ? '–' : Number(x).toLocaleString('en-IN'));
  // the latest save, in IST: its time, with the date too when it came on a later day (history filled in afterwards)
  const at = (x, day) => (!x ? '–' : x.slice(0, 10) === String(day) ? x.slice(11, 16)
    : `${new Date(x.slice(0, 10) + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })} ${x.slice(11, 16)}`);
  return h('div', { class: 'card mq-table-w' }, h('table', { class: 'mq-table mq-status su-recv' },
    h('thead', {}, h('tr', {}, ...['Session', 'Live feed', 'Kite history', 'Instruments', 'With OI', 'Last saved'].map((t) => h('th', { text: t })))),
    h('tbody', {}, ...rows.map((r) => h('tr', {},
      h('td', {}, h('b', { text: fmtDay(String(r.day)) })),
      h('td', { class: 'num', text: n(r.live) }), h('td', { class: 'num', text: n(r.history) }),
      h('td', { class: 'num', text: n(r.instruments) }), h('td', { class: 'num', text: n(r.with_oi) }),
      h('td', { class: 'num', title: r.last_saved || '', text: at(r.last_saved, r.day) }))))));
}

// The explanation sits behind an (i) note beside the heading (owner brief 05-07), not under it.
function groupHead(id, title, sub, ...more) {
  return h('div', { id, class: 'su-group' }, h('div', { class: 'su-group-n' }, h('h2', { text: title }), pulseInfo(id + '-info', title, sub, ...more)));
}

function poll() {
  clearTimeout(pollT);
  pollT = setTimeout(async () => {
    const s = await api('/api/pipeline/status').catch(() => null);
    if (s && cache.setup && cache.setup.data) { cache.setup.data.pipeline = s; hooks.render(); }
    if (s && s.running) poll();
    else if (s && s.queued) { clearTimeout(pollT); pollT = setTimeout(poll, 30000); }  // waiting for the hours to end
    else { refresh('setup'); refresh('strategy'); }
  }, 1500);
}
