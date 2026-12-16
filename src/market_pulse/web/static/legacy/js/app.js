// The shell: header, scan timeline, notices, footer, the upload and change-log sheets, the render
// loop and polling. Each tab lives in its own module and draws only from the scan in view.
import {
  state, TABS, NAV_TABS, TAB_LABEL, tabOf, hooks, store, D, A, RD, RA, winPicks, setPicks, cfg, st, val, api, loadMeta, pickDefaultDay, loadDay, go, toast,
  h, s, v, mixc, isNum, fmtSigned, fmtPx, minutes, hhmm, tip, icon, ICON, ocPct, ocChip,
} from './core.js';
import { LOC_LONG } from './util.js';
import { renderPulse } from './pulse.js';
import { renderSectors } from './sectors.js';
import { renderStocks, renderStockPage } from './stocks.js';
import { display, fmtDay } from './data.js';
import { alertBanner } from './strategy.js';
import { renderSetup, focusSetupGroup } from './setup.js';
import { renderRotation, relativeStrengthReadiness } from './rotation.js';
import { renderAtlas, atlasReadiness } from './atlas.js';
import { renderPlans } from './plans.js';
import { useSectorCodes } from './atlas-model.js';
import { mountSearch } from './search.js';
import { renderTray } from './tray.js';
import { openStockPage } from './core.js';
import { OWN_DATA_TABS } from './core.js';
import { parseHash, routeDay, applyRoute } from './links.js';

const $ = (id) => document.getElementById(id);
// The Data tab folded into Setup on 1 Dec 2026 (Arhaan): its parts are drawn by setup.js, and an old '#data' lands on Setup.
const RENDER = { pulse: renderPulse, sectors: renderSectors, stocks: renderStocks, stock: renderStockPage, setup: renderSetup, rotation: renderRotation, atlas: renderAtlas, plans: renderPlans };

const fmtIso = (iso) => { const [y, m, d] = iso.split('-'); return `${+d} ${'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[+m - 1]} ${y}`; };

// ---------------------------------------------------------------- header
/** Phones: the full header scrolls away and this compact bar (tabs, the candle in view, step, latest) slides in. */
function renderMbar() {
  const d = RD(), a = RA(), el = $('mbar');
  const nav = h('nav', { class: 'mbar-nav', 'aria-label': 'Views' }, ...TABS.filter((t) => t !== 'stock').map((t) => h('a', { href: '#' + t, class: 'mtab' + (t === state.tab ? ' on' : ''), 'aria-current': t === state.tab ? 'page' : null, text: TAB_LABEL[t],
    onclick: (ev) => { ev.preventDefault(); go(t); } })));
  if (!d || !d.T) { el.replaceChildren(h('div', { class: 'wr mbar-in' }, nav)); return; }
  const sc = d.scans[a], last = d.T - 1;
  const wd = D(), wa = A();
  const ix = wd.indices.map((x) => { const p = x.b.pres[wa] ? val(x.b, 'price_pct', wa) : null; return h('span', { class: 'mix', style: { '--c': !isNum(p) || p === 0 ? v('ink3') : p > 0 ? v('up') : v('down') } }, h('span', { text: x.name.replace(' 50', '') }), h('b', { text: fmtPx(p) })); });
  const live = a < last ? h('button', { type: 'button', class: 'mlive back', onclick: () => $('liveBtn').click(), title: `Jump to the latest scan (${d.scans[last].label})` }, icon(ICON.refresh, 14), 'Latest')
    : null;
  el.replaceChildren(h('div', { class: 'wr mbar-in' }, nav,
    h('div', { class: 'mbar-t' },
      h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Previous scan', disabled: a <= 0, onclick: () => setAsof(a - 1, true) }, icon(ICON.chevL, 15)),
      h('div', { class: 'mtime' }, h('b', { text: sc.label }), h('span', { text: sc.eod ? 'NSE close' : `${sc.tf}m · ${sc.range}` })),
      h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Next scan', disabled: a >= last, onclick: () => setAsof(a + 1, true) }, icon(ICON.chevR, 15)),
      h('div', { class: 'mixs' }, ...ix), live)));
}
function renderHeader() {
  const d = D(), a = A();
  $('brand').classList.toggle('on', state.tab === 'pulse');
  $('brand').setAttribute('aria-current', state.tab === 'pulse' ? 'page' : 'false');
  $('nav').replaceChildren(...NAV_TABS.map((t) => h('a', { href: '#' + t, class: 'navl' + (t === state.tab ? ' on' : ''), 'aria-current': t === state.tab ? 'page' : null, text: TAB_LABEL[t],
    onclick: (ev) => { ev.preventDefault(); go(t); } })));
  const has = d && d.T && d.groups.market;
  const n = (k) => (has ? st(d.groups.market[k], a).n ?? '–' : '–');
  $('scope').replaceChildren(...[['all', 'All stocks', 'Every stock in the scan, including ones outside the sector map'], ['fo', 'F&O map', 'Only the names in your F&O sector map']].map(([k, t, title]) =>
    h('button', { type: 'button', class: state.scope === k ? 'on' : '', 'aria-pressed': String(state.scope === k), title, onclick: () => { state.scope = k; store.set('scope', k); render(); } }, t, h('span', { class: 'n', text: String(n(k)) }))));
  const sel = $('daySel'), shownKey = pickingDay || state.dayKey;
  sel.replaceChildren();
  for (const x of state.meta.days) {
    const key = `${x.dataset}|${x.date}`;
    sel.append(h('option', { value: key, selected: key === shownKey, text: `${fmtDay(x.date)}${x.dataset !== 'live' ? ' · ' + x.dataset : ''} · ${x.eod ? 'NSE close' : x.scans + (x.scans === 1 ? ' scan' : ' scans')}` }));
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
const titleCase = (x) => x.toLowerCase().replace(/\b[a-z]/g, (c) => c.toUpperCase());
/** One index in the masthead: name, the change on the day and a sparkline of the session up to the scan in view. */
function indexReading(d, ix, a) {
  const p = ix.b.pres[a] ? val(ix.b, 'price_pct', a) : null, l = ix.b.d.loc[a];
  const dir = !isNum(p) || p === 0 ? 'flat' : p > 0 ? 'up' : 'down';
  const pts = [];
  for (let t = 0; t <= a; t++) { const y = ix.b.pres[t] ? val(ix.b, 'price_pct', t) : null; if (isNum(y)) pts.push([t, y]); }
  const W = 56, H = 22, svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: 'spark', 'aria-hidden': 'true' });
  if (pts.length > 1) {
    const ys = pts.map((q) => q[1]), lo = Math.min(...ys, 0), hi = Math.max(...ys, 0), rg = hi - lo || 1, n = Math.max(1, d.T - 1);
    const X = (t) => 1 + (t / n) * (W - 2), Y = (y) => 2 + (1 - (y - lo) / rg) * (H - 4);
    if (lo < 0 && hi > 0) s('line', { x1: 0, x2: W, y1: Y(0), y2: Y(0), class: 'spark-0' }, svg);
    s('polyline', { points: pts.map(([t, y]) => `${X(t).toFixed(1)},${Y(y).toFixed(1)}`).join(' '), class: 'spark-l' }, svg);
  }
  return h('span', { class: 'mix-i ' + dir, title: `${ix.name} ${fmtPx(p)} on the day${l == null ? '' : ` · ${LOC_LONG[l]}`}. The line runs from the open to the scan in view.` },
    h('span', { class: 'mix-n', text: titleCase(ix.name) }), h('span', { class: 'mix-v', text: fmtPx(p) }), ix.b.pres[a] ? ocChip(ocPct(ix.b, a), 'mast') : null, svg);
}
/** The session label in the masthead: live today, archived for an earlier day, demo for the demo day. */
function sessionPill(d) {
  const el = $('sessPill');
  if (!d) { el.className = 'sess-pill'; el.replaceChildren(h('i'), 'No session'); return; }
  const today = d.date === state.meta.today_ist;
  const k = d.dataset === 'demo' ? 'demo' : today ? 'live' : 'arch';
  el.className = 'sess-pill ' + k + (k === 'live' && state.follow ? ' on' : '');
  el.title = k === 'demo' ? 'The demo day: synthetic scans. Remove it on Setup.' : k === 'live' ? 'Today’s session' : `An earlier session: ${fmtDay(d.date, true)}`;
  el.replaceChildren(h('i'), k === 'demo' ? 'Demo session' : k === 'live' ? 'Live session' : 'Archived session');
}
/** Broad coverage: the scan read at least 80% of the most names any scan of the day read. */
function coverage(d, t) {
  const M = d.groups.market[state.scope] || d.groups.market.all;
  let mx = 0; for (let i = 0; i < d.T; i++) mx = Math.max(mx, st(M, i).n || 0);
  const n = st(M, t).n || 0;
  return { n, mx, broad: mx > 0 && n >= 0.8 * mx };
}
// Scan-row state lives in the shared window (core.js: state.win). Up to shades every candle from the open to the one in
// view; Snapshot shades only the picked candle(s), and every tab then reads only those candles (window.js).
let selAnchor = null;
/** A click on a candle. Up to: moves the view there. Snapshot: click picks one, Shift-click a range, Ctrl/Cmd-click adds or drops one. */
function pickScan(t, ev) {
  const d = RD(); if (!d || !d.T) return;
  if (state.win.mode !== 'snap') { setPicks([]); setAsof(t, true); return; }
  const cur = winPicks() || [RA()];
  let next;
  if (ev && ev.shiftKey) {
    const from = selAnchor != null ? selAnchor : RA(), lo = Math.min(from, t), hi = Math.max(from, t);
    next = []; for (let i = lo; i <= hi; i++) next.push(i);
    selAnchor = from;
  } else if (ev && (ev.ctrlKey || ev.metaKey)) {
    next = cur.includes(t) ? (cur.length > 1 ? cur.filter((x) => x !== t) : cur) : [...cur, t];
    selAnchor = t;
  } else { next = [t]; selAnchor = t; }
  next.sort((x, y) => x - y);
  setPicks(next);
  setAsof(next[next.length - 1], true, true);
}
/** One chip per candle of the session at the day's interval, each with its own time, in one scrolling row. */
function renderChips(d, a) {
  const el = $('chips'), last = d.T - 1;
  if (d.scans[a].eod) {
    el.replaceChildren(h('span', { class: 'rchip on cur rchip-close', text: 'NSE close' }));
    return;
  }
  const N = d.cols.length, tf = d.tf, first = d.open;
  const lastStart = d.scans[last].start;
  const picked = new Set(winPicks() || [a]), upto = state.win.mode !== 'snap';
  const keep = el.scrollLeft;
  const kids = [];
  // Shared chronometer: only recorded scan row counts (coverage), never estimated market activity.
  const recorded = d.dataset !== 'demo';
  const maxRows = recorded ? Math.max(0, ...d.scans.map(sc => isNum(sc.rows) && sc.rows >= 0 ? sc.rows : 0)) : 0;
  for (let k = 0; k < N; k++) {
    const m = first + k * tf, t = d.colScan[k];
    const lab = hhmm(m), end = hhmm(Math.min(d.close, m + tf));
    if (t == null) {
      const future = m > lastStart;
      kids.push(h('span', { class: 'rchip off' + (future ? ' fut' : ' gap'), title: future ? `${lab}–${end}: not scanned yet` : `${lab}–${end}: no scan for this candle`, text: lab }));
    } else {
      const on = upto ? t <= a : picked.has(t);
      const rows = d.scans[t].rows;
      const known = recorded && isNum(rows) && rows >= 0;
      const bar = known && maxRows > 0;
      kids.push(h('button', { type: 'button', class: 'rchip' + (on ? ' on' : '') + (t === a ? ' cur' : '') + (bar ? ' su-has-rows' : ''), 'aria-pressed': String(on),
        style: bar ? { '--rail-row-height': (100 * rows / maxRows) + '%' } : null,
        'aria-label': `${lab} to ${end} candle${t === last ? ', latest scan' : ''}`,
        title: `${lab}–${end} candle${t === last ? ' · latest' : ''}${known ? ' · ' + rows + ' recorded scan rows' : ' · recorded scan coverage unavailable'}${upto ? '' : ' · Shift-click: range · Ctrl/Cmd-click: add or drop'}`,
        onclick: (ev) => pickScan(t, ev), text: lab }));
    }
  }
  el.replaceChildren(...kids);
  el.scrollLeft = keep;
  const cur = el.querySelector('.rchip.cur');
  if (cur) {
    // positions measured against the row itself (offsetLeft would count from whichever parent is positioned)
    const box = el.getBoundingClientRect(), r = cur.getBoundingClientRect(), x = r.left - box.left + el.scrollLeft;
    if (r.left < box.left || r.right > box.right) el.scrollLeft = Math.max(0, x - el.clientWidth / 2 + r.width / 2);
  }
}
/** The Up to / Snapshot switch beside the candles. */
function renderMode() {
  const el = $('railMode');
  const opt = (k, t, title) => h('button', { type: 'button', class: state.win.mode === k ? 'on' : '', 'aria-pressed': String(state.win.mode === k), title,
    onclick: () => { if (state.win.mode === k) return; state.win.mode = k; store.set('railMode', k); setPicks([]); selAnchor = null; render(); }, text: t });
  el.replaceChildren(
    opt('upto', 'Up to', 'Up to: every candle from the open to the one in view is shaded. Click a candle to move the view there.'),
    opt('snap', 'Snapshot', 'Snapshot: only the picked candle is shaded. Shift-click picks a range, Ctrl/Cmd-click adds or drops one.'));
}
function renderSubbar() {
  const d = RD();
  const live = $('liveBtn'), asof = $('asof'), slider = $('scanSlider');
  // Rotation and EOD have their own analytical clocks; the common scan rail is a reference there.
  const reference = state.tab === 'rotation';
  const refLabel = reference ? h('div', { class: 'ri-ref', title: 'Relative Strength uses its own clocks and selected trading date; scan selection does not replay its results.', text: 'Scan reference only' }) : null;
  slider.hidden = !d?.T;
  sessionPill(d);
  if (!d || !d.T) {
    slider.disabled = true;
    asof.classList.remove('behind');
    asof.replaceChildren(h('div', { class: 'ri-k', text: 'No scans yet' }), h('div', { class: 'ri-t', text: '--:--' }), h('div', { class: 'ri-s', text: 'Add a scan to begin' }), ...(refLabel ? [refLabel] : []));
    $('idxBar').replaceChildren();
    $('chips').replaceChildren();
    $('tbScan').replaceChildren();
    $('railMode').replaceChildren();
    $('prevScan').disabled = true; $('nextScan').disabled = true;
    liveState(live, state.follow ? 'live' : 'paused', null, false);
    return;
  }
  const a = RA(), sc = d.scans[a], last = d.T - 1, behind = a < last;
  slider.max = last;
  slider.valueAsNumber = a;
  slider.disabled = last === 0;
  slider.setAttribute('aria-valuetext', `${sc.range} IST`);
  const today = d.date === state.meta.today_ist;
  const cv = coverage(d, a);
  const picks = winPicks() || [a], many = picks.length > 1;
  const dt = new Date(d.date + 'T00:00:00');
  const intervalLabel = sc.eod ? 'EOD' : `${sc.tf} min${sc.forming ? ' · Forming' : ''}`;
  const dayK = `${dt.getDate()} ${dt.toLocaleString('en-GB', { month: 'short' })} ${dt.getFullYear()} · ${intervalLabel}`;
  const first = d.scans[picks[0]], contiguous = picks.every((t, i) => !i || t === picks[i - 1] + 1);
  const spanTxt = many ? (contiguous ? `${first.label}–${hhmm(Math.min(d.close, sc.start + sc.tf))}` : `${picks.length} candles`) : sc.range;
  const note = many ? `${picks.length} picked · ${cv.n} stocks at ${sc.label}` : behind ? `${cv.n} stocks · ${last - a} before latest` : cv.broad ? `${cv.n} stocks` : `${cv.n} of ${cv.mx} stocks`;
  asof.classList.toggle('behind', behind);
  asof.replaceChildren(
    h('div', { class: 'ri-k', text: dayK }),
    h('div', { class: 'ri-t', title: sc.eod ? 'Official NSE end-of-day values' : many ? `Picked candles: ${picks.map((t) => d.scans[t].label).join(', ')}` : 'Zerodha candle in view, labelled by its start in IST' }, h('span', { text: spanTxt })),
    h('div', { class: 'ri-s', title: sc.eod ? `${cv.n} stocks in the NSE report` : `Scan ${a + 1} of ${d.T} · ${cv.n} names read · ${sc.candles} candle${sc.candles === 1 ? '' : 's'} so far` }, note), ...(refLabel ? [refLabel] : []));
  // the index readings in the masthead follow the window: the latest picked candle, and a line through the picked candles
  { const wd = D(), wa = A(); $('idxBar').replaceChildren(...wd.indices.map((ix) => indexReading(wd, ix, wa))); }
  renderChips(d, a);
  $('tbScan').replaceChildren(
    h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Previous scan', disabled: a <= 0, onclick: () => setAsof(a - 1, true) }, icon(ICON.chevL, 14)),
    h('span', { class: 'tb-t' }, h('b', { text: sc.label }), sc.eod ? '' : ` ${sc.tf}m`),
    h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Next scan', disabled: a >= last, onclick: () => setAsof(a + 1, true) }, icon(ICON.chevR, 14)));
  $('prevScan').disabled = a <= 0;
  $('nextScan').disabled = a >= last;
  liveState(live, state.follow ? 'live' : behind ? 'back' : 'paused', d.scans[last].label, today);
  if (sc.eod) $('railMode').replaceChildren(); else renderMode();
}
/** The follow control: Live (follows new scans), Paused (on the latest scan, not following) or Back to latest. */
function liveState(btn, mode, latest, today) {
  btn.className = 'live ' + mode + (mode === 'live' ? ' on' : '') + (mode === 'live' && !today ? ' still' : '');
  btn.setAttribute('aria-pressed', String(mode === 'live'));
  if (mode === 'back') {
    btn.replaceChildren(icon(ICON.refresh, 15), h('span', { text: 'Latest scan' }), h('span', { class: 'lt wide-only', text: latest }));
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
// Dismissed scan warnings: hidden for the rest of that trading day, by kind, so the same kind does not return on
// every scan. Stored in localStorage as { date: 'YYYY-MM-DD', kinds: [...] }; another date starts empty again.
// A kind is the warning's first 8 words with every number turned into '#', so the candle, Scan ID and row counts
// can change from scan to scan and it is still the same kind.
const warnKind = (msg) => String(msg).toLowerCase().replace(/\d+/g, '#').split(/\s+/).slice(0, 8).join(' ');
// Mixed-date rows are already excluded by Scan ID, so their drop and the resulting row-count change do not need
// to interrupt the live board. The detailed counts remain available in the scan's data-quality view.
const quietLiveNotice = (msg) => /^Left out \d+ row\(s\) whose Scan ID names a different candle\b/i.test(msg)
  || /^This scan has \d+ rows; the .* scan had \d+\.$/i.test(msg);
function dismissedKinds(date) {
  const x = store.get('dismissed_warn', null);
  return new Set(x && x.date === date ? x.kinds : []);
}
function dismissWarn(date, kind) {
  const k = dismissedKinds(date); k.add(kind);
  store.set('dismissed_warn', { date, kinds: [...k] });
  renderNotices();
}
const dismissBtn = (date, kind) => h('button', { type: 'button', class: 'iconbtn ghost note-x', title: 'Hide this warning for the rest of the day',
  'aria-label': 'Hide this warning for the rest of the day', onclick: () => dismissWarn(date, kind) }, icon(ICON.close, 13));
let historyError = '';
let historyRetryAt = 0;
let pickingDay = null;  // the day picked in the date menu while it loads (its key), shown in the menu and a notice
let dayNote = '';
let historyNote = '';
// A busy server (503) is retried a few times with growing gaps, then left: today's overview stays on screen
// with its time, and the next refresh (or the Retry button) tries again. Leaving the day stops the retries.
const HISTORY_RETRY_GAPS = [1000, 2000, 4000];
// An earlier day picked in the date menu is built once on the server and then kept on disk (web/day_store.py), so a
// later pick opens at once. While its first build runs, a busy reply (503) or the browser's 60 s limit is not a
// failure: the build goes on, and the day is asked for again for up to PICK_PATIENCE_MS while it is still the pick.
const PICK_PATIENCE_MS = 5 * 60 * 1000;
async function loadHistoricalMetrics() {
  if (!RD()?.overview || state.requestedDay) return false;
  const key = state.dayKey;
  const version = state.meta.version;
  state.requestedDay = key;
  historyError = '';
  historyNote = '';
  renderNotices();
  try {
    for (let attempt = 0; ; attempt++) {
      try {
        if (!await loadDay(key, {full: true})) return false;
        break;
      } catch (error) {
        if (error.status !== 503 || attempt >= HISTORY_RETRY_GAPS.length) throw error;
        historyNote = `The server is busy. Trying again (${attempt + 1} of ${HISTORY_RETRY_GAPS.length})…`;
        renderNotices();
        await new Promise(resolve => setTimeout(resolve, HISTORY_RETRY_GAPS[attempt]));
        if (state.requestedDay !== key || state.dayKey !== key) return false;
      }
    }
    state.fullDay = key;
    renderedVersion = version;
    render();
    return true;
  } catch (error) {
    if (state.dayKey === key && state.requestedDay === key) {
      const shown = RD()?.scans?.at(-1)?.label;
      historyError = (error.name === 'TimeoutError' ? 'Historical metrics timed out.'
        : error.status === 503 ? 'Historical metrics are busy on the server.' : error.message)
        + (shown ? ` Showing today’s overview as of ${shown}; trying again shortly.` : ' Trying again shortly.');
      historyRetryAt = Date.now() + 15000;
    }
    return false;
  } finally {
    historyNote = '';
    if (state.requestedDay === key) state.requestedDay = null;
    renderNotices();
  }
}

function renderNotices() {
  const el = $('notices'), d = RD();
  el.replaceChildren();
  const ab = !OWN_DATA_TABS.includes(state.tab) ? alertBanner() : null;  // an open-trade alert shows on every tab
  if (ab) el.append(ab);
  // A day picked in the date menu: say it is loading (an earlier day is built on the server, a few seconds).
  if (pickingDay) {
    el.append(h('div', { class: 'note', role: 'status' },
      h('span', { text: dayNote || `Loading ${fmtDay(pickingDay.split('|')[1])}…` })));
  }
  if (!d) return;
  if (!d.T) return;
  // Stale badge (latency plan Phase 3): when a refresh fails, say how old the board on screen is until one works.
  if (refreshFailedAt) {
    const shown = d.scans?.at(-1)?.label;
    el.append(h('div', { class: 'note warn', role: 'status' },
      h('span', { text: `Could not refresh at ${refreshFailedAt}. Showing the board as of ${shown || 'the last load'}; retrying.` })));
  }
  if (d.overview && !OWN_DATA_TABS.includes(state.tab)) {
    el.append(h('div', { class: 'note', role: 'status' },
      h('span', { text: historyError || historyNote || 'Loading historical metrics for today’s dashboard…' }),
      historyError ? h('button', { type: 'button', class: 'btn ghost sm', text: 'Retry historical metrics',
        onclick: loadHistoricalMetrics }) : null));
  }
  const a = RA(), q = d.quality[a], sc = d.scans[a];
  const msgs = [...((q && q.warnings) || [])];
  const chk = (q && q.bars_chk) || [];
  if (chk.length) msgs.push(`Screener 2 cross-check: the OI bar count disagrees with the OI added/reduced % reading for ${[...new Set(chk.map((x) => x.sym))].slice(0, 6).join(', ')}${chk.length > 6 ? ' and others' : ''}. See Setup, Data quality.`);
  if (a > 0 && !sc.comparable) msgs.push('This scan uses a different timeframe from the one before it, so the “since the previous scan” views are skipped.');
  // every candle of the day so far that no scan read: date, time and interval, so the file can be made again
  const hidden = dismissedKinds(d.date);
  const miss = d.missing || [];
  if (miss.length && !hidden.has('missing scans')) {
    const m0 = miss[0], shown = miss.slice(0, 12);
    el.append(h('div', { class: 'note warn alert miss', role: 'status' }, icon(ICON.alert, 15),
      h('span', {}, h('b', { text: `${miss.length} scan${miss.length === 1 ? '' : 's'} missing on ${fmtIso(m0.date)}, ${m0.tf} min: ` }),
        ...shown.flatMap((x, i) => [i ? ', ' : '', h('span', { class: 'miss-c', title: `Scan ID ${x.scan_id}` }, `${x.start}–${x.end}`)]),
        miss.length > shown.length ? ` and ${miss.length - shown.length} more` : '',
        '. Their OI readings are unknown until added. Run Screener 2 with Candle set to each start time and drop the files in: the Scan ID places each one.'),
      dismissBtn(d.date, 'missing scans')));
  }
  // one line per warning, each with its own ✕
  const left = msgs.filter((m) => !quietLiveNotice(m) && !hidden.has(warnKind(m)));
  if (left.length) el.append(h('div', { class: 'note warn alert', role: 'alert' }, icon(ICON.alert, 15),
    h('span', {}, h('b', { text: `Scan ${sc.label} (${sc.range}):` }),
      ...left.map((m) => h('span', { class: 'note-line' }, h('span', { text: m }), dismissBtn(d.date, warnKind(m)))))));
}
function renderFooter() {
  const d = RD(), c = cfg();
  const mid = d && d.dataset === 'demo'
    ? `Demo day: ${d.T} synthetic scans built around the real 26 Nov 12:15 paste (OI added/reduced % and the bar counts are synthetic throughout)`
    : `Updated ${new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`;
  $('foot').replaceChildren(h('span', { text: `Runs only on this computer · checks for new scans every ${c.poll_seconds} s` }), h('span', { text: mid }),
    h('span', { class: 'grow r', text: 'Every figure follows fixed rules in reference/config.json' }));
}
async function refreshFeedStatus() {
  const el = $('feedStatus');
  let label = 'Local feed status unavailable';
  try {
    const { collector = {} } = await api('/api/status?feed=1');
    const time = collector.last_exchange_ist?.slice(11, 19);
    const recent = Date.now() - Date.parse(collector.updated_ist) < 60000;
    if (recent && collector.stage === 'collecting') {
      label = time ? `Kite connected · Latest quote ${time} IST` : 'Kite connected · Waiting for quotes';
    } else if (recent && ['connecting', 'reconnecting'].includes(collector.stage)) {
      label = time ? `Kite reconnecting · Stored through ${time} IST` : 'Connecting to Kite';
    } else {
      label = time ? `Kite feed idle · Last saved quote ${time} IST` : 'Waiting for Kite sign-in';
    }
  } catch { /* Keep the last displayed board available while the service recovers. */ }
  if (el.textContent !== label) el.textContent = label;
  setTimeout(refreshFeedStatus, 15000);
}
function emptyState(el, d) {
  // An earlier day picked in the date menu that holds nothing says so, by date: never the first-run screen (16 Dec 2026).
  if (d && d.date && d.date !== state.meta?.today_ist) {
    el.replaceChildren(h('div', { class: 'empty', role: 'status' },
      h('div', { class: 'eyebrow', text: 'No data' }),
      h('h1', { text: `Nothing is stored for ${fmtDay(d.date, true)}.` }),
      h('p', { text: 'No Zerodha candles and no NSE end-of-day rows for this session. Pick another day in the date menu.' })));
    return;
  }
  el.replaceChildren(h('div', { class: 'empty' },
    h('div', { class: 'eyebrow', text: 'No scans yet' }),
    h('h1', { text: 'Waiting for market data.' }),
    h('p', { text: 'Open Setup to load NSE EOD reports. Intraday views populate as the Zerodha feed receives candles.' }),
    h('div', { class: 'empty-a' },
      h('button', { type: 'button', class: 'btn primary', onclick: () => openUpload() }, icon(ICON.plus, 14), 'Import delivery report'),
      h('button', { type: 'button', class: 'btn ghost', onclick: () => go('setup') }, 'Setup')),
    h('p', { class: 'muted small', text: 'Use Setup for the NSE file inbox and nightly run.' })));
}

// ---------------------------------------------------------------- the demo notice
/** Shown as a pop-up once on each full page load while the demo day is open, so it never takes room on the page. */
function demoNotice() {
  const prev = document.activeElement;
  const close = () => { wrap.remove(); document.body.classList.remove('locked'); document.removeEventListener('keydown', key, true); if (prev && prev.focus) prev.focus(); };
  const key = (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); } };
  const stay = h('button', { type: 'button', class: 'btn ghost md-close', onclick: close }, 'Keep exploring');
  const wrap = h('div', { class: 'md-wrap', onclick: (e) => { if (e.target === wrap) close(); } },
    h('div', { class: 'md', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'mdT', 'aria-describedby': 'mdP' },
      h('div', { class: 'md-ic', 'aria-hidden': 'true' }, icon(ICON.alert, 18)),
      h('h2', { id: 'mdT', text: 'You are looking at the demo day' }),
      h('p', { id: 'mdP', text: 'These scans are synthetic, built around one real 12:15 paste, so you can see every view filled in. To start with your own scans, remove the demo on Setup, then add your first scan.' }),
      h('div', { class: 'md-a' }, stay,
        h('button', { type: 'button', class: 'btn primary', onclick: () => { close(); go('setup'); } }, 'Start live data', icon(ICON.arrowR, 12)))));
  document.body.append(wrap);
  document.body.classList.add('locked');
  document.addEventListener('keydown', key, true);
  stay.focus();
}

// ---------------------------------------------------------------- table headings that stay in view
// Every table heading stays under the top menu and the scan rail while its table scrolls past. A copy of the heading
// sits in a bar fixed to the screen. It shows only while the real heading has scrolled away and its table is still in
// view, it follows the table's sideways scroll, and a click on it goes to the real heading, so sorting works the same.
// (A heading inside a sideways-scrolling table cannot simply be made sticky: the scrolling box would hold it.)
const HEAD_SEL = ['.ld-head', '.sx-hd', '.hg-axis', '.st-head', '.tb-head', '.oc-cols', '.mv-hd', '.gb-head', '.bt-head', '.mo-head', '.l9-head'].map((x) => '#main ' + x).join(', ');
const heads = new Map();
let stickTop = 0;
function boxOf(head) {
  for (let n = head.parentElement; n && n.id !== 'main'; n = n.parentElement) {
    const o = getComputedStyle(n).overflowX;
    if (o !== 'visible' && o !== 'clip') return n;
  }
  return head.parentElement;
}
function makeBar(head) {
  const box = boxOf(head), sc = /auto|scroll/.test(getComputedStyle(box).overflowX) ? box : null;
  const clone = head.cloneNode(true);
  clone.querySelectorAll('[id]').forEach((e) => e.removeAttribute('id'));
  clone.querySelectorAll('button, a, [tabindex]').forEach((e) => e.setAttribute('tabindex', '-1'));
  // the containers between the box and the heading, rebuilt around the copy, so it keeps the styles they give it
  let top = clone, inner = null;
  for (let n = head.parentElement; n && n !== box; n = n.parentElement) {
    const w = document.createElement(n.tagName); w.className = `${n.className} sh-w`;
    const st = n.getAttribute('style'); if (st) w.setAttribute('style', st);
    w.append(top); top = w; inner = n;
  }
  const bar = document.createElement(box.tagName);
  bar.className = `${box.className} sh-bar`; bar.setAttribute('aria-hidden', 'true');
  const bst = box.getAttribute('style'); if (bst) bar.setAttribute('style', bst);
  bar.append(top);
  clone.addEventListener('click', (ev) => {
    const path = [];
    for (let e = ev.target; e && e !== clone; e = e.parentElement) path.unshift([...e.parentElement.children].indexOf(e));
    let o = head; for (const i of path) o = o && o.children[i];
    (o || head).click();
  });
  bar.addEventListener('wheel', (ev) => { if (sc && Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) { sc.scrollLeft += ev.deltaX; ev.preventDefault(); } }, { passive: false });
  box.after(bar);
  const o = { bar, box, sc, inner, top, clone, on: false, k: '' };
  if (sc) {
    o.sync = () => { if (o.on) bar.scrollLeft = sc.scrollLeft; bar.classList.toggle('sl', sc.classList.contains('sl')); bar.classList.toggle('sr', sc.classList.contains('sr')); };
    sc.addEventListener('scroll', o.sync, { passive: true });
  }
  return o;
}
function placeHeads() {
  for (const [head, o] of heads) {
    const hr = head.getBoundingClientRect(), br = o.box.getBoundingClientRect();
    const hh = hr.height, show = hh > 0 && hr.top < stickTop - 0.5 && br.bottom > stickTop + hh + 12;
    if (show !== o.on) { o.on = show; o.bar.classList.toggle('on', show); }
    if (!show) continue;
    const y = Math.round(stickTop + Math.min(0, br.bottom - (stickTop + hh + 12)));
    const iw = o.inner ? o.inner.getBoundingClientRect().width : hr.width;
    const k = `${y}|${br.left}|${br.width}|${iw}`;
    if (k !== o.k) {
      o.k = k;
      Object.assign(o.bar.style, { top: y + 'px', left: br.left + 'px', width: br.width + 'px' });
      o.top.style.width = o.top.style.minWidth = o.top.style.maxWidth = iw + 'px';
    }
    if (o.sync) o.sync();
  }
}
function syncHeads(dirty) {
  for (const [head, o] of heads) {
    if (!head.isConnected || !o.box.isConnected || (dirty && dirty.has(head))) { o.bar.remove(); if (o.sc && o.sync) o.sc.removeEventListener('scroll', o.sync); heads.delete(head); }
  }
  for (const head of document.querySelectorAll(HEAD_SEL)) if (!heads.has(head) && !head.closest('.sh-bar')) heads.set(head, makeBar(head));
  placeHeads();
}

// ---------------------------------------------------------------- render loop
let lastW = 0;
function render() {
  tip.hide();
  if (!state.meta?.config) return;
  display.apply();
  renderHeader();
  renderSubbar();
  renderMbar();
  renderNotices();
  const d = D(), holdY = window.scrollY, later = [];
  const existingLedger = state.tab === 'stocks' && d?.T ? $('main').querySelector('.view-stocks') : null;
  // All retained dashboard tabs show the shared scan chronometer. Retired whole-session views remain unchanged.
  document.documentElement.classList.toggle('no-rail', state.tab === 'momentum' || state.tab === 'atlas' || state.tab === 'plans');  // Atlas has its own freeze stepper; Strategy reads the nightly run, not a scan
  const el = existingLedger || h('div', { class: 'view view-' + state.tab });
  try {
    if (state.tab === 'stock' || OWN_DATA_TABS.includes(state.tab)) RENDER[state.tab](el, later);
    else if (!d || !d.T) emptyState(el, d);
    else RENDER[state.tab](el, later);
  } catch (e) {
    console.error(e);
    el.replaceChildren(h('div', { class: 'card pad' }, h('h2', { text: 'This view could not be drawn' }), h('p', { class: 'muted', text: String(e && e.message ? e.message : e) })));
  }
  if (!existingLedger) $('main').replaceChildren(el);
  for (const f of later) { try { f(); } catch (e) { console.error(e); } }
  window.scrollTo({ top: holdY });
  renderFooter();
  if ($('logSheet').classList.contains('open')) renderLog();
  lastW = window.innerWidth;
}
function setAsof(t, fromUser = true, keepPicks = false) {
  const d = RD();
  if (!d || !d.T) return;
  if (!keepPicks) { setPicks([]); selAnchor = null; }
  const nt = Math.max(0, Math.min(d.T - 1, t));
  if (nt === state.asof && !fromUser) return;
  state.asof = nt;
  // several picked candles are a fixed view: a new scan must not wipe them, so they stop following.
  // Only today can be followed: on an earlier day its last scan is not "live", and following would send the
  // page back to today at the next refresh (refresh() loads the default day while following).
  if (fromUser) state.follow = nt === d.T - 1 && d.date === state.meta.today_ist && !(keepPicks && state.win.picks.length > 1);
  render();
}
let renderedVersion = null;
let refreshFailedAt = null;
async function refresh(force) {
  if (state.requestedDay) return;
  if (!OWN_DATA_TABS.includes(state.tab) && RD()?.overview && Date.now() >= historyRetryAt && state.meta.version != null) {
    await loadHistoricalMetrics();
    return;
  }
  try {
    const r = await api('/api/version');
    atlasReadiness(r.atlas); relativeStrengthReadiness(r.atlas);   // the Atlas map's readiness rides on this tick, for the Atlas tab and the Relative Strength R axis; each acts only while its own tab is visible
    if (!force && r.version === renderedVersion) {
      if (refreshFailedAt) { refreshFailedAt = null; renderNotices(); }
      return;
    }
    await loadMeta();
    if (state.requestedDay) return;
    let key = state.dayKey;
    const exists = key && state.meta.days.some((x) => `${x.dataset}|${x.date}` === key);
    if (state.follow || !exists) { const x = pickDefaultDay(); key = x ? `${x.dataset}|${x.date}` : null; }
    if (key) {
      if (!await loadDay(key)) return;
    } else { state.day = null; state.dayKey = null; state.asof = 0; }
    refreshFailedAt = null;
    render();
    renderedVersion = state.version;
  } catch (e) {
    console.error(e);
    refreshFailedAt = new Date().toLocaleTimeString('en-GB', { timeZone: 'Asia/Kolkata', hour12: false });
    renderNotices();
    toast(RD() ? 'Market Pulse could not refresh. Showing the last loaded data.' : 'Market Pulse could not load data. Retrying…');
  }
}

async function paintTodayFirst() {
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Kolkata' }).format(new Date());
  state.meta = { today_ist: today, days: [] };
  state.scope = 'fo';
  try { await loadDay(`live|${today}`); } catch { return false; }
  const day = RD();
  if (!day?.T) return false;
  state.meta.config = day.config;
  useSectorCodes(day.config?.sector_codes);
  state.meta.days = [{ dataset: day.dataset, date: day.date, scans: day.T, eod: Boolean(day.scans[0].eod) }];
  render();
  return true;
}
hooks.render = render;
hooks.setAsof = (t) => setAsof(t, true);
hooks.openLog = () => openLog();
hooks.openUpload = () => openUpload();
hooks.refresh = refresh;
// the stock tray: any stock click opens its weekly card at the side; its button opens the full stock page
hooks.openTray = (sym) => { openSheet('tray'); renderTray(sym, $('trayBody'), $('trayHead')); };
window.__mpOpenStockPage = (sym) => { closeSheets(); openStockPage(sym); };
// the tray's "Full page" button (next to its close button): enabled when the stock is in the day on screen
window.__mpTrayReady = (sym) => {
  const b = $('trayFull'), ok = !!(D() && D().stockBy && D().stockBy[sym]);
  b.disabled = !ok;
  b.title = ok ? `Open ${sym}’s full page on the Stocks tab` : `${sym} is not in the scans of the day on screen`;
  b.onclick = () => { if (ok) window.__mpOpenStockPage(sym); };
};

// ---------------------------------------------------------------- earlier scans (change log)
function renderLog() {
  const d = RD();
  if (!d || !d.T) { $('logBody').replaceChildren(h('div', { class: 'muted', text: 'No scans yet.' })); return; }
  const a = RA();
  $('logSub').textContent = `What each scan changed, up to the ${d.scans[a].label} candle, newest first`;
  const items = [];
  for (let t = a; t >= 0; t--) {
    const evs = (d.log[t] && d.log[t].events) || [];
    items.push(h('div', { class: 'log-i' + (t === a ? ' on' : '') },
      h('a', { href: '#', class: 'log-t', text: d.scans[t].label, title: d.scans[t].range, onclick: (ev) => { ev.preventDefault(); setAsof(t, true); } }),
      h('ul', {}, ...evs.map((e) => h('li', {}, h('i', { class: 'tone', style: { background: e.tone === 'up' ? v('up') : e.tone === 'down' ? v('down') : e.tone === 'warn' ? v('oired') : v('line2') } }), h('span', { text: e.text }))))));
  }
  $('logBody').replaceChildren(...items);
}
function openLog() { renderLog(); openSheet('logSheet'); }

// ---------------------------------------------------------------- sheets
const SHEETS = ['upload', 'logSheet', 'tray'];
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

// ---------------------------------------------------------------- NSE delivery upload
function setUploadFile(file) {
  const u = state.up;
  u.file = file;
  const info = $('fileInfo'), errors = $('upErrors');
  const message = !file ? '' : !/\\.csv$/i.test(file.name) ? 'Choose the original NSE delivery CSV.' : file.size > 5 * 1024 * 1024 ? 'Choose an NSE CSV under 5 MB.' : '';
  info.hidden = !file;
  $('drop').classList.toggle('has', !!file);
  errors.hidden = !message;
  errors.textContent = message;
  $('upSubmit').disabled = !file || !!message || u.busy;
  if (file) {
    info.replaceChildren(h('span', { class: 'fi-ico', text: 'CSV' }),
      h('div', { class: 'fi-t' }, h('div', { class: 'fi-name', text: file.name })),
      h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Remove file',
        onclick: () => { $('upFile').value = ''; setUploadFile(null); } }, icon(ICON.close, 14)));
  }
}
function openUpload(file) {
  if (!state.meta || state.up.busy) return;
  $('upFile').value = '';
  $('upResult').replaceChildren();
  setUploadFile(file || null);
  openSheet('upload');
}
async function submitUpload(ev) {
  ev.preventDefault();
  const u = state.up;
  if ($('upSubmit').disabled) return;
  u.busy = true;
  $('upSubmit').disabled = true;
  $('upSubmit').textContent = 'Importing…';
  const out = $('upResult');
  out.replaceChildren();
  try {
    const r = await fetch('/api/setup/delivery?name=' + encodeURIComponent(u.file.name), {
      method: 'POST', headers: { 'Content-Type': 'text/csv' }, body: u.file,
    });
    const result = await r.json();
    if (!r.ok) throw new Error(result.error || 'The report could not be imported.');
    $('upFile').value = '';
    setUploadFile(null);
    closeSheets();
    toast(result.duplicate ? 'This report was already stored.' : 'Imported ' + result.rows + ' delivery rows for ' + result.day + '.');
    await refresh(true);
  } catch (error) {
    out.replaceChildren(h('div', { class: 'result bad' }, h('div', { class: 'r-t', text: 'Import failed' }), h('div', { text: error.message })));
  } finally {
    u.busy = false;
    $('upSubmit').textContent = 'Import report';
    setUploadFile(u.file);
  }
}

// ---------------------------------------------------------------- wiring
function wire() {
  $('brand').addEventListener('click', (ev) => { ev.preventDefault(); go('pulse'); });
  $('daySel').addEventListener('change', async (ev) => {
    const key = ev.target.value;
    if (!key.includes('|')) return;
    state.follow = false; state.sector = null; state.stocks.sel = null;
    state.requestedDay = key;
    pickingDay = key; dayNote = '';
    renderNotices();
    if (state.tab === 'plans') render();  // Strategy reads its own data for the picked day; the board loads behind it
    try {
      const started = Date.now();
      for (let attempt = 0; ; attempt++) {
        try {
          if (await loadDay(key)) {
            state.asof = Math.max(0, RD().T - 1);
            render();
          }
          break;
        } catch (error) {
          const waiting = error.status === 503 || error.name === 'TimeoutError';
          if (!waiting || Date.now() - started > PICK_PATIENCE_MS) throw error;
          dayNote = `Preparing ${fmtDay(key.split('|')[1])} for the first time. It is kept afterwards and opens at once.`;
          renderNotices();
          await new Promise(resolve => setTimeout(resolve, HISTORY_RETRY_GAPS[Math.min(attempt, HISTORY_RETRY_GAPS.length - 1)]));
          if (state.requestedDay !== key) return;
        }
      }
    } catch (error) {
      if (state.requestedDay === key) {
        pickingDay = null;
        render();
        toast(`Could not load ${fmtDay(key.split('|')[1])}: ${error.message}`);
      }
    } finally {
      if (state.requestedDay === key) state.requestedDay = null;
      if (pickingDay === key) { pickingDay = null; dayNote = ''; renderNotices(); renderHeader(); }
    }
  });
  $('prevScan').addEventListener('click', () => setAsof(RA() - 1, true));
  $('nextScan').addEventListener('click', () => setAsof(RA() + 1, true));
  $('scanSlider').addEventListener('input', (ev) => setAsof(ev.currentTarget.valueAsNumber, true));
  // the mouse wheel scrolls the candle row sideways (the row has no visible scrollbar, to keep it one slim line)
  $('chips').addEventListener('wheel', (ev) => { const c = $('chips'); if (c.scrollWidth > c.clientWidth + 2 && Math.abs(ev.deltaY) > Math.abs(ev.deltaX)) { ev.preventDefault(); c.scrollLeft += ev.deltaY; } }, { passive: false });
  $('liveBtn').addEventListener('click', () => {
    const d = RD();
    if (!state.follow && d && d.T && RA() < d.T - 1) { setAsof(d.T - 1, true); return; }
    state.follow = !state.follow;
    if (state.follow) refresh(true); else render();
  });
  $('themeBtn').addEventListener('click', () => { store.set('theme', display.theme() === 'dark' ? 'light' : 'dark'); display.apply(); render(); });
  // Add scan left the masthead on 1 Dec 2026 (Arhaan): it sits on Setup, and a CSV dropped anywhere still opens it
  mountSearch($('mSearch'));
  $('scrim').addEventListener('click', closeSheets);
  document.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', closeSheets));
  $('upForm').addEventListener('submit', (e) => submitUpload(e));
  $('upFile').addEventListener('change', () => setUploadFile($('upFile').files[0] || null));
  const drop = $('drop');
  drop.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); $('upFile').click(); } });
  ['dragenter', 'dragover'].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); ev.stopPropagation(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); ev.stopPropagation(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (ev) => { const f = ev.dataTransfer?.files?.[0]; if (f) { setUploadFile(f); } });
  let depth = 0;
  window.addEventListener('dragenter', (ev) => { if ($('upload').classList.contains('open') || !ev.dataTransfer?.types?.includes('Files')) return; depth++; $('dropCover').hidden = false; });
  window.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) $('dropCover').hidden = true; });
  window.addEventListener('dragover', (ev) => { if (ev.dataTransfer?.types?.includes('Files')) ev.preventDefault(); });
  window.addEventListener('drop', (ev) => { if ($('upload').classList.contains('open')) return; ev.preventDefault(); depth = 0; $('dropCover').hidden = true; const f = ev.dataTransfer?.files?.[0]; if (f && state.meta) openUpload(f); });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { closeSheets(); tip.hide(); return; }
    if (ev.target.closest && ev.target.closest('input, textarea, select') || document.querySelector('.sheet.open')) return;
    if (ev.key === 'ArrowLeft') { ev.preventDefault(); setAsof(RA() - 1, true); }
    if (ev.key === 'ArrowRight') { ev.preventDefault(); setAsof(RA() + 1, true); }
    if (ev.key === 'Home' && ev.target.closest && ev.target.closest('#chips')) { ev.preventDefault(); setAsof(0, true); }
    if (ev.key === 'End' && ev.target.closest && ev.target.closest('#chips')) { ev.preventDefault(); const d = RD(); if (d && d.T) setAsof(d.T - 1, true); }
  });
  let rt;
  window.addEventListener('resize', () => { if (window.innerWidth === lastW) return; clearTimeout(rt); rt = setTimeout(render, 160); });
  // the pinned header. Its height never changes with scrolling: a sticky header that shrinks once scrolled pulls
  // the page up under the reader, the browser's scroll anchoring pulls it back, and the two fight (flicker).
  // So scrolling only adds a shadow (paint only), and --hdr-h is written only when the height really changes.
  // The scan rail sticks under the top menu (desktop). Its wrap keeps the rail's full height in the page, so the page
  // never jumps; once stuck, the rail hides the extra scan details and keeps the controls accessible.
  const tabbar = $('tabbar'), rail = $('rail'), mbar = $('mbar'), wrapEl = $('railWrap'), shell = $('railShell'), root = document.documentElement, phone = () => window.innerWidth <= 760;
  let lastH = -1, lastS = -1, shadow = false, mshow = false, pinned = false, queued = false, stuck = false, wrapH = -1;
  const setH = (px) => { if (px !== lastH) { lastH = px; root.style.setProperty('--hdr-h', px + 'px'); } };
  const setS = (px) => { stickTop = px; if (px !== lastS) { lastS = px; root.style.setProperty('--stick-top', px + 'px'); } };
  const pin = () => {
    queued = false;
    const rb = rail.getBoundingClientRect().bottom;
    if (phone()) {
      if (pinned) { pinned = false; tabbar.classList.remove('pinned', 'mini'); }
      const show = rb < 0;
      if (show !== mshow) { mshow = show; mbar.classList.toggle('show', show); mbar.inert = !show; }
      setH(show ? mbar.offsetHeight : 0);
      if (stuck) { stuck = false; wrapEl.classList.remove('stuck'); }
      if (wrapH !== -1) { wrapH = -1; wrapEl.style.height = ''; }
      setS(show ? mbar.offsetHeight : 0);
    } else {
      if (mshow) { mshow = false; mbar.classList.remove('show'); mbar.inert = true; }
      const tb = tabbar.getBoundingClientRect(), sh = tb.top <= 0.5 && window.scrollY > 4, pn = false;
      if (sh !== shadow) { shadow = sh; tabbar.classList.toggle('mini', sh); }
      if (pn !== pinned) { pinned = pn; tabbar.classList.toggle('pinned', pn); }
      const th = tabbar.offsetHeight;
      setH(th);
      const st = window.scrollY > 12 && wrapEl.getBoundingClientRect().top <= th + 0.5;
      if (!st) { const full = shell.offsetHeight; if (full !== wrapH) { wrapH = full; wrapEl.style.height = full + 'px'; } }
      if (st !== stuck) { stuck = st; wrapEl.classList.toggle('stuck', st); }
      setS(th + (stuck ? shell.offsetHeight : 0));
    }
    placeHeads();
  };
  const queue = () => { if (!queued) { queued = true; requestAnimationFrame(pin); } };
  if (window.ResizeObserver) { const ro = new ResizeObserver(queue); ro.observe(tabbar); ro.observe(rail); }
  mbar.inert = true; pin();
  const mo = new MutationObserver((recs) => {
    let dirty = null, any = false;
    for (const r of recs) {
      const t = r.target.nodeType === 1 ? r.target : r.target.parentElement;
      if (t && t.closest('.sh-bar')) continue;
      any = true;
      const hd = t && t.closest(HEAD_SEL);
      if (hd && heads.has(hd)) (dirty || (dirty = new Set())).add(hd);
    }
    if (any) syncHeads(dirty);
  });
  mo.observe($('main'), { childList: true, subtree: true, characterData: true });
  window.addEventListener('scroll', queue, { passive: true }); window.addEventListener('resize', queue);
  window.addEventListener('hashchange', async () => {
    const hash = location.hash, route = parseHash(hash);
    if (!route.tab || !state.meta) return;
    if (route.focus) { landOnSetup(route.focus); return; }
    if (!route.q.size) {
      if (route.tab !== state.tab) go(route.tab);
      return;
    }
    try {
      const key = routeDay(route.q);
      if (key && key !== state.dayKey) {
        state.follow = false;
        if (route.tab === 'plans') {  // Strategy draws the linked session at once, not after its dashboard board
          state.tab = 'plans'; state.requestedDay = key; render();
          try { if (!await loadDay(key) || hash !== location.hash) return; }
          finally { if (state.requestedDay === key) state.requestedDay = null; }
        } else if (!await loadDay(key) || hash !== location.hash) return;
      }
      const note = applyRoute(route.tab, route.q);
      if (route.q.get('day') && !key) toast('That trading day is unavailable. Showing the loaded day.');
      else if (note) toast(note);
      render();
    } catch (error) {
      toast(error.message);
    }
  });
}

/** An old End of day address ('#eod', '/eod', saved tab): show Setup at its Daily run without a new history entry, so
 * Back and Forward still step through the addresses as they were. It only scrolls; nothing runs and no day changes. */
function landOnSetup(group) {
  focusSetupGroup(group);
  if (state.tab !== 'setup') { state.sc.open = new Set(); state.tab = 'setup'; store.set('tab', 'setup'); }
  render();
}

(async function main() {
  refreshFeedStatus();
  // a link opened in a new tab (links.js) names its tab, day, scan, window and selection: '#stocks?day=…&at=…&sym=…'
  if (!location.hash && ['/scan', '/sectors', '/stocks', '/setup', '/eod'].includes(location.pathname)) {
    // '/eod?…' keeps its query (End of day now lands on Setup's Daily run)
    history.replaceState(null, '', location.pathname + (location.pathname === '/eod' ? location.search : '') + '#' + location.pathname.slice(1));
  }
  const route = parseHash();
  if (route.tab) state.tab = route.tab;
  if (route.focus) focusSetupGroup(route.focus);
  try {
    display.apply();
    wire();
    const own = OWN_DATA_TABS.includes(state.tab);
    const paintedToday = !own && route.q.size === 0 && await paintTodayFirst();
    await loadMeta();
    display.apply();
    renderHeader();
    renderMbar();
    const x = pickDefaultDay(), linked = route.tab && [...route.q.keys()].length ? routeDay(route.q) : null;
    if (linked) state.follow = false;
    const key = linked || (x ? `${x.dataset}|${x.date}` : null);
    const keepToday = paintedToday && key === state.dayKey;
    if (own && !linked) render();
    if (key && !keepToday) await loadDay(key);
    if (route.tab && [...route.q.keys()].length) {
      const note = applyRoute(route.tab, route.q);
      if (route.q.get('day') && !linked) toast('The day in this link is no longer stored, so the newest day is shown.');
      else if (note) toast(note);
    }
    render();
    if (!keepToday) renderedVersion = state.version;
    if (!OWN_DATA_TABS.includes(state.tab) && RD()?.overview) loadHistoricalMetrics();
    if (D() && D().dataset === 'demo') demoNotice();
  } catch (e) {
    console.error(e);
    if (RD()?.T) toast('Today’s data is available. Market Pulse will retry loading the session list.');
    else {
      $('main').replaceChildren(h('div', { class: 'card pad' }, h('h2', { text: 'Cannot open the dashboard' }),
        h('p', { class: 'muted', text: e.message }),
        h('button', { type: 'button', class: 'btn', onclick: () => location.reload() }, 'Retry dashboard'),
        h('a', { class: 'btn', href: '/chart' }, 'Open chart')));
      return;
    }
  }
  const pollDelay = Math.max(2, state.meta?.config?.poll_seconds || 5) * 1000;
  async function poll() {
    await refresh(false);
    setTimeout(poll, pollDelay);
  }
  setTimeout(poll, pollDelay);
})();
