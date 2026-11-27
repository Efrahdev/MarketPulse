// The shell: header, scan timeline, notices, footer, the upload and change-log sheets, the render
// loop and polling. Each tab lives in its own module and draws only from the scan in view.
import {
  state, TABS, TAB_LABEL, hooks, store, D, A, cfg, st, api, loadMeta, pickDefaultDay, loadDay, go, toast,
  h, s, v, mixc, isNum, minutes, hhmm, tip, icon, ICON,
} from './core.js';
import { timeline } from './charts.js';
import { renderPulse } from './pulse.js';
import { renderOI } from './oi.js';
import { renderSectors } from './sectors.js';
import { renderStocks } from './stocks.js';
import { renderFlows } from './flows.js';
import { renderData, display, fmtDay } from './data.js';

const $ = (id) => document.getElementById(id);
const RENDER = { pulse: renderPulse, oi: renderOI, sectors: renderSectors, stocks: renderStocks, flows: renderFlows, data: renderData };

function istNow() {
  const f = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false });
  return f.format(new Date()).replace('.', ':');
}

// ---------------------------------------------------------------- header
function renderHeader() {
  const d = D(), a = A();
  $('nav').replaceChildren(...TABS.map((t) => h('a', { href: '#' + t, class: 'navl' + (t === state.tab ? ' on' : ''), 'aria-current': t === state.tab ? 'page' : null, text: TAB_LABEL[t],
    onclick: (ev) => { ev.preventDefault(); go(t); } })));
  const has = d && d.T && d.groups.market;
  const n = (k) => (has ? st(d.groups.market[k], a).n ?? '–' : '–');
  $('scope').replaceChildren(...[['all', 'All stocks', 'Every stock in the scan, including ones outside the sector map'], ['fo', 'F&O map', 'Only the names in your F&O sector map']].map(([k, t, title]) =>
    h('button', { type: 'button', class: state.scope === k ? 'on' : '', 'aria-pressed': String(state.scope === k), title, onclick: () => { state.scope = k; store.set('scope', k); render(); } }, t, h('span', { class: 'n', text: String(n(k)) }))));
  const sel = $('daySel');
  sel.replaceChildren();
  for (const x of state.meta.days) {
    const key = `${x.dataset}|${x.date}`;
    sel.append(h('option', { value: key, selected: key === state.dayKey, text: `${fmtDay(x.date)}${x.dataset !== 'live' ? ' · ' + x.dataset : ''} · ${x.scans} scan${x.scans === 1 ? '' : 's'}` }));
  }
  if (!state.meta.days.length) sel.append(h('option', { value: '', text: 'No scans yet' }));
  const isDemo = d && d.dataset === 'demo';
  $('dayBtn').replaceChildren(...[icon(ICON.cal, 14), h('span', { text: d ? fmtDay(d.date) : 'No scans yet' }),
    isDemo ? h('span', { class: 'badge', text: 'DEMO' }) : d && d.dataset !== 'live' ? h('span', { class: 'badge', text: d.dataset.toUpperCase() }) : null, icon(ICON.chevD, 12)].filter(Boolean));
  sel.setAttribute('aria-label', d ? `Trading day: ${fmtDay(d.date, true)}${isDemo ? ', demo data' : ''}` : 'Trading day');
  const dark = display.theme() === 'dark';
  const tb = $('themeBtn');
  tb.replaceChildren(icon(dark ? ICON.sun : ICON.moon, 15));
  tb.title = dark ? 'Switch to the light theme' : 'Switch to the dark theme';
  tb.setAttribute('aria-label', tb.title);
}
function renderSubbar() {
  const d = D();
  const live = $('liveBtn'), asof = $('asof');
  if (!d || !d.T) {
    asof.classList.remove('behind');
    asof.replaceChildren(h('div', { class: 'asof-t' }, h('span', { class: 'big', text: '--:--' }), h('span', { class: 'z', text: 'IST' })), h('div', { class: 'asof-s' }, h('span', { text: 'No scans yet' })));
    $('timeline').replaceChildren();
    $('timeline').removeAttribute('role'); $('timeline').removeAttribute('tabindex');
    $('prevScan').disabled = true; $('nextScan').disabled = true;
    liveState(live, state.follow ? 'live' : 'paused', null, false);
    return;
  }
  const a = A(), sc = d.scans[a], last = d.T - 1, behind = a < last, isClose = minutes(sc.time) >= d.close;
  const today = d.date === state.meta.today_ist;
  asof.classList.toggle('behind', behind);
  asof.replaceChildren(
    h('div', { class: 'asof-t' },
      h('span', { class: 'big', text: sc.time }), h('span', { class: 'z', text: isClose ? 'IST · close' : 'IST' }),
      behind
        ? h('span', { class: 'asof-tag back', title: `Looking back: ${last - a} scan${last - a === 1 ? '' : 's'} before the latest one (${d.scans[last].time}). Nothing after ${sc.time} is used.` }, 'Earlier', h('span', { class: 'wide-only', text: ' scan' }))
        : h('span', { class: 'asof-tag now', title: 'The newest scan of this day' }, 'Latest', h('span', { class: 'wide-only', text: ' scan' }))),
    h('div', { class: 'asof-s' },
      h('span', { class: 'tf', text: `${sc.tf} min`, title: 'Candle timeframe of this scan' }),
      h('span', { text: `Scan ${a + 1} of ${d.T}` }),
      h('span', { text: `${sc.candles} candle${sc.candles === 1 ? '' : 's'}` })));
  $('prevScan').disabled = a <= 0;
  $('nextScan').disabled = a >= last;
  liveState(live, state.follow ? 'live' : behind ? 'back' : 'paused', d.scans[last].time, today);
  const M = d.groups.market[state.scope] || d.groups.market.all;
  timeline($('timeline'), {
    open: d.open, close: d.close, asof: a, tf: sc.tf, nowMinute: today ? minutes(istNow()) : null,
    scans: d.scans.map((x, t) => { const y = st(M, t); return { minute: minutes(x.time), time: x.time, share: y.n ? (100 * y.up) / y.n : null, label: y.n ? `${y.up} up, ${y.down} down (${Math.round((100 * y.up) / y.n)}% up) · ${x.candles} candles` : `${x.candles} candles` }; }),
    onPick: (i) => setAsof(i, true),
  });
}
/** The follow control: Live (follows new scans), Paused (on the latest scan, not following) or Back to latest. */
function liveState(btn, mode, latest, today) {
  btn.className = 'live ' + mode + (mode === 'live' ? ' on' : '') + (mode === 'live' && !today ? ' still' : '');
  btn.setAttribute('aria-pressed', String(mode === 'live'));
  if (mode === 'back') {
    btn.replaceChildren(h('span', { class: 'wide-only', text: 'Back to latest' }), h('span', { class: 'narrow-only', text: 'Latest' }), h('span', { class: 'lt', text: latest }), icon(ICON.arrowR, 12));
    btn.title = `Jump to the latest scan (${latest}) and follow new scans as they arrive`;
  } else if (mode === 'live') {
    btn.replaceChildren(h('span', { class: 'live-dot' }), h('span', { text: 'Live' }));
    btn.title = 'Following: the newest scan is shown as soon as it arrives. Click to pause.';
  } else {
    btn.replaceChildren(h('span', { class: 'live-dot' }), h('span', { text: 'Paused' }));
    btn.title = 'Not following new scans. Click to follow them again.';
  }
  btn.setAttribute('aria-label', btn.title);
}
function renderNotices() {
  const el = $('notices'), d = D();
  el.replaceChildren();
  if (!d) return;
  if (d.dataset === 'demo' && state.tab !== 'data') {
    el.append(h('div', { class: 'note' }, icon(ICON.info, 14), h('span', {}, h('b', { text: 'You are looking at the demo day. ' }), 'To start with your own scans, remove it in Data, then add your first scan.'),
      h('button', { type: 'button', class: 'btn ghost sm', onclick: () => go('data') }, 'Start live data', icon(ICON.arrowR, 12))));
  }
  if (!d.T) return;
  const a = A(), q = d.quality[a], sc = d.scans[a];
  const msgs = [...((q && q.warnings) || [])];
  if (a > 0 && sc.comparable && sc.span > 1) msgs.push(`${sc.span - 1} candle${sc.span > 2 ? 's' : ''} before this one ${sc.span > 2 ? 'were' : 'was'} not uploaded (${(q?.unread || []).slice(-(sc.span - 1)).join(', ')}), so ${sc.span > 2 ? 'their' : 'its'} OI added/reduced % ${sc.span > 2 ? 'are' : 'is'} unknown. To fill the gap, run Screener 2 with Candle set to that time and add it with that capture time.`);
  const chk = (q && q.bars_chk) || [];
  if (chk.length) msgs.push(`Screener 2 cross-check: the OI bar count disagrees with the OI added/reduced % reading for ${[...new Set(chk.map((x) => x.sym))].slice(0, 6).join(', ')}${chk.length > 6 ? ' and others' : ''}. See Data quality.`);
  if (a > 0 && !sc.comparable) msgs.push('This scan uses a different timeframe from the one before it, so the “since the previous scan” views are skipped.');
  if (msgs.length) el.append(h('div', { class: 'note warn' }, icon(ICON.info, 14), h('span', {}, h('b', { text: `Scan ${sc.time}: ` }), msgs.join(' '))));
}
function renderFooter() {
  const d = D(), c = cfg();
  const mid = d && d.dataset === 'demo'
    ? `Demo day: ${d.T} synthetic scans built around the real 26 Nov 12:15 paste (OI added/reduced % and the bar counts are synthetic throughout)`
    : `Updated ${new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`;
  $('foot').replaceChildren(h('span', { text: `Runs only on this computer · checks for new scans every ${c.poll_seconds} s` }), h('span', { text: mid }),
    h('span', { class: 'grow r', text: 'Every figure follows fixed rules in reference/config.json' }));
}
function emptyState(el) {
  el.replaceChildren(h('div', { class: 'empty' },
    h('div', { class: 'eyebrow', text: 'No scans yet' }),
    h('h1', { text: 'Add your first scan to start the day.' }),
    h('p', { text: 'Export the Pine Screener table as CSV just after a candle closes, then add it with its capture time and candle timeframe. Every view fills in from the first scan; the “since the previous scan” views start with the second.' }),
    h('div', { class: 'empty-a' },
      h('button', { type: 'button', class: 'btn primary', onclick: () => openUpload() }, icon(ICON.plus, 14), 'Add your first scan'),
      h('button', { type: 'button', class: 'btn ghost', onclick: () => go('data') }, 'Data and settings')),
    cfg().inbox_enabled ? h('p', { class: 'muted small' }, 'You can also save the file into the ', h('code', { text: 'inbox' }), ' folder named like ', h('code', { text: `${state.meta.today_ist}_0930_15m.csv` }), '.') : null));
}

// ---------------------------------------------------------------- render loop
let lastW = 0;
function render() {
  tip.hide();
  if (!state.meta) return;
  display.apply();
  renderHeader();
  renderSubbar();
  renderNotices();
  const d = D(), holdY = window.scrollY, later = [];
  const el = h('div', { class: 'view view-' + state.tab });
  try {
    if (state.tab === 'data') renderData(el);
    else if (!d || !d.T) emptyState(el);
    else RENDER[state.tab](el, later);
  } catch (e) {
    console.error(e);
    el.replaceChildren(h('div', { class: 'card pad' }, h('h2', { text: 'This view could not be drawn' }), h('p', { class: 'muted', text: String(e && e.message ? e.message : e) })));
  }
  $('main').replaceChildren(el);
  for (const f of later) { try { f(); } catch (e) { console.error(e); } }
  window.scrollTo({ top: holdY });
  renderFooter();
  if ($('logSheet').classList.contains('open')) renderLog();
  lastW = window.innerWidth;
}
function setAsof(t, fromUser = true) {
  const d = D();
  if (!d || !d.T) return;
  const nt = Math.max(0, Math.min(d.T - 1, t));
  if (nt === state.asof && !fromUser) return;
  state.asof = nt;
  if (fromUser) state.follow = nt === d.T - 1;
  render();
}
async function refresh(force) {
  try {
    const r = await api('/api/version');
    if (!force && r.version === state.version) return;
    await loadMeta();
    let key = state.dayKey;
    const exists = key && state.meta.days.some((x) => `${x.dataset}|${x.date}` === key);
    if (state.follow || !exists) { const x = pickDefaultDay(); key = x ? `${x.dataset}|${x.date}` : null; }
    if (key) await loadDay(key); else { state.day = null; state.dayKey = null; state.asof = 0; }
    render();
  } catch (e) {
    console.error(e);
    toast('Cannot reach the local server. Is python app.py still running?');
  }
}
hooks.render = render;
hooks.setAsof = (t) => setAsof(t, true);
hooks.openLog = () => openLog();
hooks.openUpload = () => openUpload();
hooks.refresh = refresh;

// ---------------------------------------------------------------- earlier scans (change log)
function renderLog() {
  const d = D();
  if (!d || !d.T) { $('logBody').replaceChildren(h('div', { class: 'muted', text: 'No scans yet.' })); return; }
  const a = A();
  $('logSub').textContent = `What each scan changed, up to ${d.scans[a].time}, newest first`;
  const items = [];
  for (let t = a; t >= 0; t--) {
    const evs = (d.log[t] && d.log[t].events) || [];
    items.push(h('div', { class: 'log-i' + (t === a ? ' on' : '') },
      h('a', { href: '#', class: 'log-t', text: d.scans[t].time, onclick: (ev) => { ev.preventDefault(); setAsof(t, true); } }),
      h('ul', {}, ...evs.map((e) => h('li', {}, h('i', { class: 'tone', style: { background: e.tone === 'up' ? v('up') : e.tone === 'down' ? v('down') : e.tone === 'warn' ? v('oired') : v('line2') } }), h('span', { text: e.text }))))));
  }
  $('logBody').replaceChildren(...items);
}
function openLog() { renderLog(); openSheet('logSheet'); }

// ---------------------------------------------------------------- sheets
const SHEETS = ['upload', 'logSheet'];
function openSheet(id) {
  for (const x of SHEETS) { const el = $(x), on = x === id; el.classList.toggle('open', on); el.setAttribute('aria-hidden', String(!on)); }
  $('scrim').hidden = false;
  document.body.classList.add('locked');
  setTimeout(() => { const f = $(id).querySelector('[data-close]'); if (f) f.focus(); }, 30);
}
function closeSheets() {
  for (const x of SHEETS) { $(x).classList.remove('open'); $(x).setAttribute('aria-hidden', 'true'); }
  $('scrim').hidden = true;
  document.body.classList.remove('locked');
}

// ---------------------------------------------------------------- upload
function sessionTimes(tf) {
  const c = cfg(), open = minutes(c.market_open), close = minutes(c.market_close), step = tf === 5 ? 5 : 15, out = [];
  for (let m = open + step; m <= close; m += step) out.push(m);
  return out;
}
function existingTimes(date, dataset) {
  const day = state.meta.days.find((x) => x.date === date && x.dataset === dataset);
  return new Set((day?.times || []).map((x) => x.split('/')[0]));
}
const upDataset = () => $('upDataset').value.trim() || 'live';
function suggestTime() {
  const c = cfg(), date = $('upDate').value, tf = state.up.tf;
  const open = minutes(c.market_open), close = minutes(c.market_close);
  const have = [...existingTimes(date, upDataset())].sort();
  const last = have.length ? minutes(have[have.length - 1]) : null;
  let clock = null;
  if (date === state.meta.today_ist) {
    const now = minutes(istNow());
    if (now >= open + tf) clock = Math.min(close, open + Math.floor((now - open) / tf) * tf);
  }
  if (clock != null && (last == null || clock > last)) return [hhmm(clock), 'the latest candle close by the clock'];
  if (last != null && last + tf <= close) return [hhmm(last + tf), `the next candle after your ${hhmm(last)} scan`];
  return ['', ''];
}
function fillTimes(keep) {
  const u = state.up, sel = $('upTime');
  const have = existingTimes($('upDate').value, upDataset()), c = cfg(), open = minutes(c.market_open);
  let chosen = keep ? sel.value : '';
  if (!keep || !chosen) { const [t, why] = suggestTime(); chosen = t; u.timeSource = why; }
  sel.replaceChildren(h('option', { value: '', text: 'Choose the capture time' }));
  for (const m of sessionTimes(u.tf)) {
    const t = hhmm(m), atClose = (m - open) % u.tf === 0 || m === minutes(c.market_close);
    sel.append(h('option', { value: t, selected: t === chosen, text: `${t}${have.has(t) ? '  · has a scan' : ''}${atClose ? '' : '  · mid-candle'}` }));
  }
  if (chosen && sel.value !== chosen) sel.value = '';
  validateUpload();
}
function renderTfTags() {
  $('upTf').replaceChildren(...(cfg().timeframes || [5, 15, 30, 75]).map((tf) => h('button', { type: 'button', class: 'tft' + (state.up.tf === tf ? ' on' : ''), role: 'radio', 'aria-checked': String(state.up.tf === tf),
    onclick: () => { state.up.tf = tf; store.set('tf', tf); renderTfTags(); fillTimes(true); } }, String(tf), h('small', { text: ' min' }))));
}
function validateUpload() {
  const u = state.up, errs = [], time = $('upTime').value, date = $('upDate').value;
  if (!u.file) errs.push('Choose the screener CSV.');
  else if (!/\.csv$/i.test(u.file.name)) errs.push('Only CSV files are accepted. Export the Pine Screener table as CSV.');
  else if (u.info && u.info.error) errs.push(u.info.error);
  if (!date) errs.push('Pick the date.');
  if (!u.tf) errs.push('Pick the candle timeframe.');
  if (!time) errs.push('Pick the capture time (IST). It is required.');
  $('upSubmit').disabled = errs.length > 0 || u.busy;
  const box = $('upErrors');
  box.hidden = !(u.touched && errs.length);
  box.replaceChildren(...errs.map((e) => h('div', { text: e })));
  const hint = $('timeHint');
  if (time) {
    const c = cfg(), open = minutes(c.market_open), close = minutes(c.market_close);
    const n = Math.max(0, Math.min(Math.floor((minutes(time) - open) / u.tf), Math.ceil((close - open) / u.tf)));
    const have = existingTimes(date, upDataset()).has(time);
    hint.replaceChildren(h('b', { text: `${n} completed ${u.tf}-min candle${n === 1 ? '' : 's'}` }), ` since ${c.market_open}.`,
      u.timeSource && time === suggestTime()[0] ? ` Suggested: ${u.timeSource}.` : '', have ? h('span', { class: 'warn', text: ' A scan at this time exists and will be replaced.' }) : '');
  } else hint.textContent = `Required. Times run to ${cfg().market_close} IST in steps of ${u.tf === 5 ? 5 : 15} minutes.`;
  return errs;
}
async function readFileInfo(file) {
  try {
    const text = await file.text();
    const lines = text.replace(/\r/g, '').split('\n').filter((l) => l.trim());
    if (!lines.length) return { error: 'The file is empty.' };
    const head = lines[0].split(lines[0].includes('\t') ? '\t' : ',').map((x) => x.replace(/^"|"$/g, '').trim().toLowerCase());
    if (!head.some((x) => x === 'symbol' || x === 'ticker')) return { rows: lines.length, cols: head.length, warn: 'No Symbol header found: the app will try the standard column order.' };
    return { rows: lines.length - 1, cols: head.length, ov: head.filter((x) => x.startsWith('ov')).length, bars: head.filter((x) => /^oi (added|reduced) bars?$/.test(x)).length };
  } catch { return { error: 'The file could not be read.' }; }
}
async function setUploadFile(file) {
  const u = state.up, fi = $('fileInfo');
  u.file = file; u.info = null;
  if (!file) { fi.hidden = true; $('drop').classList.remove('has'); validateUpload(); return; }
  u.info = await readFileInfo(file);
  $('drop').classList.add('has');
  fi.hidden = false;
  fi.replaceChildren(h('span', { class: 'fi-ico', text: (file.name.split('.').pop() || 'file').slice(0, 4).toUpperCase() }),
    h('div', { class: 'fi-t' }, h('div', { class: 'fi-name', text: file.name }),
      h('div', { class: 'fi-meta', text: u.info.error ? u.info.error : `${u.info.rows} rows · ${u.info.cols} columns${u.info.bars ? ' · OI bar counts found (Screener 2.05)' : u.info.ov ? ' · OV % columns found (Screener 2 before 2.05)' : ''}${u.info.warn ? ' · ' + u.info.warn : ''}` })),
    h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Remove file', onclick: () => { $('upFile').value = ''; setUploadFile(null); } }, icon(ICON.close, 14)));
  validateUpload();
}
function openUpload(file) {
  if (!state.meta) return;
  const u = state.up;
  u.touched = false; u.busy = false;
  $('upDate').value = state.meta.today_ist;
  $('upDataset').value = store.get('dataset', 'live');
  $('upResult').replaceChildren();
  renderTfTags();
  fillTimes(false);
  openSheet('upload');
  setUploadFile(file || null);
  $('upFile').value = '';
}
async function submitUpload(ev) {
  ev.preventDefault();
  const u = state.up;
  u.touched = true;
  if (validateUpload().length) return;
  u.busy = true; $('upSubmit').disabled = true; $('upSubmit').textContent = 'Adding…';
  const out = $('upResult');
  out.replaceChildren();
  try {
    const buf = new Uint8Array(await u.file.arrayBuffer());
    let bin = '';
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    const body = { dataset: upDataset(), date: $('upDate').value, time: $('upTime').value, timeframe: u.tf, file_b64: btoa(bin), filename: u.file.name };
    store.set('dataset', body.dataset);
    const r = await api('/api/ingest', body);
    if (!r.ok) throw new Error(r.error || 'The scan was not added.');
    const what = `${r.replaced ? 'Replaced' : 'Added'} ${r.time} · ${r.rows} rows · ${r.candles} candles`;
    state.follow = true;
    state.dayKey = `${r.dataset}|${r.date}`;
    await loadMeta();
    await loadDay(state.dayKey);
    setUploadFile(null); $('upFile').value = '';
    if (!r.warnings.length && !r.new_columns.length) { closeSheets(); toast(what + (r.ignored?.length ? ` · ignored ${r.ignored.join(', ')}` : '')); }
    else {
      out.replaceChildren(h('div', { class: 'result ok' }, h('div', { class: 'r-t', text: what }),
        r.ignored?.length ? h('div', { class: 'muted', text: `Ignored: ${r.ignored.join(', ')}` }) : null,
        r.new_columns.length ? h('div', { text: `New columns stored: ${r.new_columns.join(', ')}` }) : null,
        r.warnings.length ? h('ul', {}, ...r.warnings.map((w) => h('li', { text: w }))) : null));
      fillTimes(false);
    }
    render();
  } catch (e) {
    out.replaceChildren(h('div', { class: 'result bad' }, h('div', { class: 'r-t', text: 'Not added' }), h('div', { text: e.message })));
  } finally {
    u.busy = false; $('upSubmit').textContent = 'Add scan'; validateUpload();
  }
}

// ---------------------------------------------------------------- wiring
function wire() {
  $('brand').addEventListener('click', (ev) => { ev.preventDefault(); go('pulse'); });
  $('daySel').addEventListener('change', async (ev) => {
    if (!ev.target.value.includes('|')) return;
    state.follow = false; state.sector = null; state.stocks.sel = null;
    await loadDay(ev.target.value);
    state.asof = D().T - 1;
    render();
  });
  $('prevScan').addEventListener('click', () => setAsof(A() - 1, true));
  $('nextScan').addEventListener('click', () => setAsof(A() + 1, true));
  $('liveBtn').addEventListener('click', () => {
    const d = D();
    if (!state.follow && d && d.T && A() < d.T - 1) { setAsof(d.T - 1, true); return; }
    state.follow = !state.follow;
    if (state.follow) refresh(true); else render();
  });
  $('themeBtn').addEventListener('click', () => { store.set('theme', display.theme() === 'dark' ? 'light' : 'dark'); display.apply(); render(); });
  $('addBtn').addEventListener('click', () => openUpload());
  $('scrim').addEventListener('click', closeSheets);
  document.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', closeSheets));
  $('upForm').addEventListener('submit', submitUpload);
  $('upFile').addEventListener('change', () => { state.up.touched = true; setUploadFile($('upFile').files[0] || null); });
  $('upTime').addEventListener('change', () => { state.up.touched = true; validateUpload(); });
  $('upDate').addEventListener('change', () => fillTimes(false));
  $('upDataset').addEventListener('change', () => fillTimes(true));
  const drop = $('drop');
  drop.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); $('upFile').click(); } });
  ['dragenter', 'dragover'].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); ev.stopPropagation(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); ev.stopPropagation(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (ev) => { const f = ev.dataTransfer?.files?.[0]; if (f) { state.up.touched = true; setUploadFile(f); } });
  let depth = 0;
  window.addEventListener('dragenter', (ev) => { if ($('upload').classList.contains('open') || !ev.dataTransfer?.types?.includes('Files')) return; depth++; $('dropCover').hidden = false; });
  window.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) $('dropCover').hidden = true; });
  window.addEventListener('dragover', (ev) => { if (ev.dataTransfer?.types?.includes('Files')) ev.preventDefault(); });
  window.addEventListener('drop', (ev) => { if ($('upload').classList.contains('open')) return; ev.preventDefault(); depth = 0; $('dropCover').hidden = true; const f = ev.dataTransfer?.files?.[0]; if (f && state.meta) openUpload(f); });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { closeSheets(); tip.hide(); return; }
    if (ev.target.closest && ev.target.closest('input, textarea, select') || document.querySelector('.sheet.open')) return;
    if (ev.key === 'ArrowLeft') { ev.preventDefault(); setAsof(A() - 1, true); }
    if (ev.key === 'ArrowRight') { ev.preventDefault(); setAsof(A() + 1, true); }
    if (ev.key === 'Home' && ev.target.closest && ev.target.closest('#timeline')) { ev.preventDefault(); setAsof(0, true); }
    if (ev.key === 'End' && ev.target.closest && ev.target.closest('#timeline')) { ev.preventDefault(); const d = D(); if (d && d.T) setAsof(d.T - 1, true); }
  });
  let rt;
  window.addEventListener('resize', () => { if (window.innerWidth === lastW) return; clearTimeout(rt); rt = setTimeout(render, 160); });
  window.addEventListener('hashchange', () => { const t = location.hash.slice(1); if (TABS.includes(t) && t !== state.tab) go(t); });
}

(async function main() {
  display.apply();
  wire();
  const fromHash = location.hash.slice(1);
  if (TABS.includes(fromHash)) state.tab = fromHash;
  try {
    await loadMeta();
    display.apply();
    const x = pickDefaultDay();
    if (x) await loadDay(`${x.dataset}|${x.date}`);
    render();
  } catch (e) {
    console.error(e);
    $('main').replaceChildren(h('div', { class: 'card pad' }, h('h2', { text: 'Cannot load data' }), h('p', { class: 'muted', text: `${e.message}. Start the app with python app.py and open the address it prints.` })));
  }
  setInterval(() => refresh(false), Math.max(2, state.meta?.config.poll_seconds || 5) * 1000);
})();
