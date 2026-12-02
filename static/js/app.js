// The shell: header, scan timeline, notices, footer, the upload and change-log sheets, the render
// loop and polling. Each tab lives in its own module and draws only from the scan in view.
import {
  state, TABS, NAV_TABS, TAB_LABEL, tabOf, hooks, store, D, A, RD, RA, winPicks, setPicks, cfg, st, val, api, loadMeta, pickDefaultDay, loadDay, go, toast,
  h, s, v, mixc, isNum, fmtSigned, fmtPx, minutes, hhmm, tip, icon, ICON, ocPct, ocChip,
} from './core.js';
import { LOC_LONG } from './util.js';
import { renderPulse } from './pulse.js';
import { renderOI } from './oi.js';
import { renderMomentum } from './momentum.js';
import { renderSectors } from './sectors.js';
import { renderStocks } from './stocks.js';
import { display, fmtDay } from './data.js';
import { alertBanner } from './strategy.js';
import { renderLast90 } from './last90.js';
import { renderSetup } from './setup.js';
import { renderScan } from './scan.js';
import { mountSearch } from './search.js';
import { renderStrategy } from './shortterm.js';
import { renderTray } from './tray.js';
import { openStockPage } from './core.js';
import { OWN_DATA_TABS } from './core.js';
import { parseHash, routeDay, applyRoute } from './links.js';

const $ = (id) => document.getElementById(id);
// The Data tab folded into Setup on 1 Dec 2026 (Arhaan): its parts are drawn by setup.js, and an old '#data' lands on Setup.
const RENDER = { pulse: renderPulse, momentum: renderMomentum, oi: renderOI, sectors: renderSectors, stocks: renderStocks,
  last90: renderLast90, strategy: renderStrategy, setup: renderSetup, scan: renderScan };

function istNow() {
  const f = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false });
  return f.format(new Date()).replace('.', ':');
}

// ---------------------------------------------------------------- header
/** Phones: the full header scrolls away and this compact bar (tabs, the candle in view, step, latest) slides in. */
function renderMbar() {
  const d = RD(), a = RA(), el = $('mbar');
  const nav = h('nav', { class: 'mbar-nav', 'aria-label': 'Views' }, ...TABS.map((t) => h('a', { href: '#' + t, class: 'mtab' + (t === state.tab ? ' on' : ''), 'aria-current': t === state.tab ? 'page' : null, text: TAB_LABEL[t],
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
      h('div', { class: 'mtime' }, h('b', { text: sc.label }), h('span', { text: `${sc.tf}m · ${sc.range}` })),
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
  const N = d.cols.length, tf = d.tf, first = d.open;
  const lastStart = d.scans[last].start;
  const picked = new Set(winPicks() || [a]), upto = state.win.mode !== 'snap';
  const keep = el.scrollLeft;
  const kids = [];
  for (let k = 0; k < N; k++) {
    const m = first + k * tf, t = d.colScan[k];
    const lab = hhmm(m), end = hhmm(Math.min(d.close, m + tf));
    if (t == null) {
      const future = m > lastStart;
      kids.push(h('span', { class: 'rchip off' + (future ? ' fut' : ' gap'), title: future ? `${lab}–${end}: not scanned yet` : `${lab}–${end}: no scan for this candle`, text: lab }));
    } else {
      const on = upto ? t <= a : picked.has(t);
      kids.push(h('button', { type: 'button', class: 'rchip' + (on ? ' on' : '') + (t === a ? ' cur' : ''), 'aria-pressed': String(on),
        'aria-label': `${lab} to ${end} candle${t === last ? ', latest scan' : ''}`,
        title: `${lab}–${end} candle${t === last ? ' · latest' : ''}${upto ? '' : ' · Shift-click: range · Ctrl/Cmd-click: add or drop'}`,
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
  const live = $('liveBtn'), asof = $('asof');
  sessionPill(d);
  if (!d || !d.T) {
    asof.classList.remove('behind');
    asof.replaceChildren(h('div', { class: 'ri-k', text: 'No scans yet' }), h('div', { class: 'ri-t', text: '--:--' }), h('div', { class: 'ri-s', text: 'Add a scan to begin' }));
    $('idxBar').replaceChildren();
    $('chips').replaceChildren();
    $('tbScan').replaceChildren();
    $('railMode').replaceChildren();
    $('prevScan').disabled = true; $('nextScan').disabled = true;
    liveState(live, state.follow ? 'live' : 'paused', null, false);
    return;
  }
  const a = RA(), sc = d.scans[a], last = d.T - 1, behind = a < last;
  const today = d.date === state.meta.today_ist;
  const cv = coverage(d, a);
  const picks = winPicks() || [a], many = picks.length > 1;
  const dt = new Date(d.date + 'T00:00:00');
  const dayK = `${dt.getDate()} ${dt.toLocaleString('en-GB', { month: 'short' })} ${dt.getFullYear()} · ${sc.tf} min`;
  const first = d.scans[picks[0]], contiguous = picks.every((t, i) => !i || t === picks[i - 1] + 1);
  const spanTxt = many ? (contiguous ? `${first.label}–${hhmm(Math.min(d.close, sc.start + sc.tf))}` : `${picks.length} candles`) : sc.range;
  const note = many ? `${picks.length} picked · ${cv.n} stocks at ${sc.label}` : behind ? `${cv.n} stocks · ${last - a} before latest` : cv.broad ? `${cv.n} stocks` : `${cv.n} of ${cv.mx} stocks`;
  asof.classList.toggle('behind', behind);
  asof.replaceChildren(
    h('div', { class: 'ri-k', text: dayK }),
    h('div', { class: 'ri-t', title: many ? `Picked candles: ${picks.map((t) => d.scans[t].label).join(', ')}` : 'The candle this scan holds, named by its start as on TradingView, IST' }, h('span', { text: spanTxt })),
    h('div', { class: 'ri-s', title: `Scan ${a + 1} of ${d.T} · ${cv.n} names read · ${sc.candles} candle${sc.candles === 1 ? '' : 's'} so far` }, note));
  // the index readings in the masthead follow the window: the latest picked candle, and a line through the picked candles
  { const wd = D(), wa = A(); $('idxBar').replaceChildren(...wd.indices.map((ix) => indexReading(wd, ix, wa))); }
  renderChips(d, a);
  $('tbScan').replaceChildren(
    h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Previous scan', disabled: a <= 0, onclick: () => setAsof(a - 1, true) }, icon(ICON.chevL, 14)),
    h('span', { class: 'tb-t' }, h('b', { text: sc.label }), ` ${sc.tf}m`),
    h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Next scan', disabled: a >= last, onclick: () => setAsof(a + 1, true) }, icon(ICON.chevR, 14)));
  $('prevScan').disabled = a <= 0;
  $('nextScan').disabled = a >= last;
  liveState(live, state.follow ? 'live' : behind ? 'back' : 'paused', d.scans[last].label, today);
  renderMode();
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
function renderNotices() {
  const el = $('notices'), d = RD();
  el.replaceChildren();
  const ab = state.tab !== 'strategy' ? alertBanner() : null;  // an open-trade alert shows on every tab
  if (ab) el.append(ab);
  if (!d) return;
  if (!d.T) return;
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
  const left = msgs.filter((m) => !hidden.has(warnKind(m)));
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
function emptyState(el) {
  el.replaceChildren(h('div', { class: 'empty' },
    h('div', { class: 'eyebrow', text: 'No scans yet' }),
    h('h1', { text: 'Add your first scan to start the day.' }),
    h('p', { text: 'Export the Pine Screener table as CSV just after a candle closes, then add it with its capture time and candle timeframe. Every view fills in from the first scan; the “since the previous scan” views start with the second.' }),
    h('div', { class: 'empty-a' },
      h('button', { type: 'button', class: 'btn primary', onclick: () => openUpload() }, icon(ICON.plus, 14), 'Add your first scan'),
      h('button', { type: 'button', class: 'btn ghost', onclick: () => go('setup') }, 'Setup')),
    cfg().inbox_enabled ? h('p', { class: 'muted small' }, 'You can also save the file into the ', h('code', { text: 'inbox' }), ' folder named like ', h('code', { text: `${state.meta.today_ist}_0930_15m.csv` }), '.') : null));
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
  if (!state.meta) return;
  display.apply();
  renderHeader();
  renderSubbar();
  renderMbar();
  renderNotices();
  const d = D(), holdY = window.scrollY, later = [];
  // Momentum and Last 90 do not read the scan in view (whole sessions; the newest day's late session), so the scan rail steps aside there
  document.documentElement.classList.toggle('no-rail', state.tab === 'momentum' || state.tab === 'last90' || state.tab === 'scan');
  const el = h('div', { class: 'view view-' + state.tab });
  try {
    if (OWN_DATA_TABS.includes(state.tab)) RENDER[state.tab](el, later);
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
function setAsof(t, fromUser = true, keepPicks = false) {
  const d = RD();
  if (!d || !d.T) return;
  if (!keepPicks) { setPicks([]); selAnchor = null; }
  const nt = Math.max(0, Math.min(d.T - 1, t));
  if (nt === state.asof && !fromUser) return;
  state.asof = nt;
  // several picked candles are a fixed view: a new scan must not wipe them, so they stop following
  if (fromUser) state.follow = nt === d.T - 1 && !(keepPicks && state.win.picks.length > 1);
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

// ---------------------------------------------------------------- upload
/** Every candle of the session at this timeframe, named by its start as TradingView does.
 * The value stored is the capture time: the candle's close (the last one may be cut short by the close). */
function sessionCandles(tf) {
  const c = cfg(), open = minutes(c.market_open), close = minutes(c.market_close), out = [];
  for (let m = open; m < close; m += tf) out.push({ start: m, end: Math.min(close, m + tf) });
  return out;
}
const candleOf = (closeT, tf) => sessionCandles(tf).find((x) => x.end === minutes(closeT));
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
  if (clock != null && (last == null || clock > last)) return [hhmm(clock), 'the latest closed candle by the clock'];
  if (last != null && last + tf <= close) return [hhmm(last + tf), 'the candle after your last scan'];
  return ['', ''];
}
function fillTimes(keep, want) {
  const u = state.up, sel = $('upTime');
  const have = existingTimes($('upDate').value, upDataset()), c = cfg(), open = minutes(c.market_open);
  let chosen = want || (keep ? sel.value : '');
  if (want) u.timeSource = 'the Scan ID';
  else if (!keep || !chosen) { const [t, why] = suggestTime(); chosen = t; u.timeSource = why; }
  sel.replaceChildren(h('option', { value: '', text: 'Choose the candle' }));
  for (const x of sessionCandles(u.tf)) {
    const t = hhmm(x.end);
    sel.append(h('option', { value: t, selected: t === chosen, text: `${hhmm(x.start)}   (${hhmm(x.start)} – ${t})${have.has(t) ? '  · has a scan' : ''}` }));
  }
  // a Scan ID candle off the usual grid still gets its own line, so the locked field shows it
  if (want && ![...sel.options].some((o) => o.value === want)) sel.append(h('option', { value: want, selected: true, text: `${u.info?.sid?.start || want}   (from the Scan ID, captured ${want})` }));
  if (chosen && sel.value !== chosen) sel.value = '';
  validateUpload();
}
function renderTfTags() {
  const tfs = [...(cfg().timeframes || [5, 15, 30, 75])], lock = idLock();
  if (!tfs.includes(state.up.tf)) tfs.push(state.up.tf);
  $('upTf').replaceChildren(...tfs.sort((a, b) => a - b).map((tf) => h('button', { type: 'button', class: 'tft' + (state.up.tf === tf ? ' on' : ''), role: 'radio', 'aria-checked': String(state.up.tf === tf), disabled: lock && state.up.tf !== tf,
    onclick: () => { if (idLock()) return; state.up.tf = tf; store.set('tf', tf); renderTfTags(); fillTimes(true); } }, String(tf), h('small', { text: ' min' }))));
}
/** Screener 2's Scan ID (2.07+): YYMMDDHHMM in India time + the chart interval in 2 digits, HHMM = the candle's
 * start (261127091505 = the 09:15 candle of 27 Nov 2026 on 5 min). Excel shows it as 2.61127E+11, which keeps
 * only the date (status 'date'). Same rules as the server's parse_scan_id. */
function parseScanId(raw) {
  const s = String(raw ?? '').trim().replace(/^"|"$/g, '').replace(/[,\s\u00a0]/g, '');
  if (!s || ['-', '—', '–', 'na', 'n/a', 'nan', 'none', 'null', '∅'].includes(s.toLowerCase())) return null;
  const bad = { raw: s, status: 'bad' };
  let digits, known, m = s.match(/^(\d+)(?:\.0*)?$/);
  if (m) { digits = m[1]; known = digits.length; } else {
    m = s.match(/^(\d)(?:\.(\d*))?[eE]\+?(\d{1,2})$/);
    if (!m) return bad;
    const mant = m[1] + (m[2] || ''), total = +m[3] + 1;
    if (mant.length > total) return bad;
    digits = mant.padEnd(total, '0'); known = Math.min(mant.length, total);
  }
  if (digits.length !== 12) return bad;
  const y = 2000 + +digits.slice(0, 2), mo = +digits.slice(2, 4), dd = +digits.slice(4, 6), dt = new Date(Date.UTC(y, mo - 1, dd));
  if (mo < 1 || mo > 12 || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== dd) return bad;
  const date = `${y}-${digits.slice(2, 4)}-${digits.slice(4, 6)}`;
  if (known < 12) return known >= 6 ? { raw: s, status: 'date', date } : bad;
  const hh = +digits.slice(6, 8), mi = +digits.slice(8, 10), tf = +digits.slice(10, 12);
  if (hh > 23 || mi > 59 || tf < 1) return bad;
  return { raw: s, status: 'full', id: digits, date, start: `${digits.slice(6, 8)}:${digits.slice(8, 10)}`, tf };
}
/** The capture time stored for a Scan ID: the candle's close, cut at the session close. */
const sidCapture = (sid) => { const st0 = minutes(sid.start), cl = minutes(cfg().market_close); return hhmm(st0 < cl ? Math.min(st0 + sid.tf, cl) : st0 + sid.tf); };
const idLock = () => state.up.info?.sid?.status === 'full';
const fmtIso = (iso) => { const [y, m, d] = iso.split('-'); return `${+d} ${'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[+m - 1]} ${y}`; };
function validateUpload() {
  const u = state.up, errs = [], time = $('upTime').value, date = $('upDate').value;
  if (!u.file) errs.push('Choose the screener CSV.');
  else if (!/\.csv$/i.test(u.file.name)) errs.push('Only CSV files are accepted. Export the Pine Screener table as CSV.');
  else if (u.info && u.info.error) errs.push(u.info.error);
  if (!date) errs.push('Pick the date.');
  if (!u.tf) errs.push('Pick the candle timeframe.');
  if (!time) errs.push(u.info?.sid?.status === 'date' ? 'Pick the candle: Excel cut the Scan ID short, so only the date is known.' : 'Pick the candle (IST). It is required.');
  $('upSubmit').disabled = errs.length > 0 || u.busy;
  const box = $('upErrors');
  box.hidden = !(u.touched && errs.length);
  box.replaceChildren(...errs.map((e) => h('div', { text: e })));
  const hint = $('timeHint');
  const cd = time ? candleOf(time, u.tf) : null;
  if (cd) {
    const c = cfg(), n = sessionCandles(u.tf).filter((x) => x.end <= cd.end).length, sid = u.info?.sid;
    const have = existingTimes(date, upDataset()).has(time), fromId = idLock();
    // replaceChildren would print a null as the word 'null', so the optional lines are filtered out first
    hint.replaceChildren(...[
      h('div', { class: 'cand' }, h('span', { class: 'cand-l', text: `${u.tf}-min candle` }), h('b', { text: hhmm(cd.start) }), h('span', { class: 'cand-a', text: '→' }), h('b', { text: hhmm(cd.end) }), h('span', { class: 'cand-z', text: 'IST' }),
        fromId ? h('span', { class: 'sid-tag', title: `Scan ID ${sid.id}` }, icon(ICON.check, 11), 'from the Scan ID') : null),
      fromId
        ? h('div', {}, `Scan ID `, h('code', { text: sid.id }), ` names the ${sid.start} candle of ${fmtIso(sid.date)} on ${sid.tf} min, so the date, interval and candle are set for you. Candle ${n} of the day since ${c.market_open}.`)
        : h('div', {}, `TradingView labels this candle ${hhmm(cd.start)}. Export the screener once it has closed, at ${hhmm(cd.end)} or later. Candle ${n} of the day since ${c.market_open}.`),
      !fromId && u.timeSource && time === suggestTime()[0] ? h('div', { class: 'muted', text: `Suggested: ${u.timeSource}.` }) : null,
      sid?.status === 'date' ? h('div', { class: 'warn', text: `The Scan ID reads ${sid.raw}: Excel cut it short, so only the date came from it.` }) : null,
      have ? h('div', { class: 'warn', text: 'A scan of this candle is already stored. You will be asked: skip this file, or overwrite it.' }) : null].filter(Boolean));
  } else if (u.info?.sid?.status === 'date') {
    hint.replaceChildren(h('div', { class: 'warn', text: `The Scan ID reads ${u.info.sid.raw}: the file was opened in Excel, which cut the number short. Only the date (${fmtIso(u.info.sid.date)}) is known, so pick the interval and the candle. Next time drop TradingView’s CSV straight in, without opening it, and the Scan ID does this for you.` }));
  } else hint.textContent = `Required. Pick the candle by its start time, as TradingView shows it. ${u.tf}-min candles run from ${cfg().market_open} to ${cfg().market_close} IST. A Screener 2 file with a Scan ID (version 2.07 or later) fills this in by itself.`;
  return errs;
}
/** One line of a CSV or TSV, quotes respected (a description may hold a comma). */
function splitLine(line, delim) {
  if (delim === '\t') return line.split('\t').map((c) => c.replace(/^"|"$/g, ''));
  const out = [];
  let cur = '', q = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (q) { if (ch === '"') { if (line[i + 1] === '"') { cur += '"'; i++; } else q = false; } else cur += ch; }
    else if (ch === '"') q = true;
    else if (ch === delim) { out.push(cur); cur = ''; }
    else cur += ch;
  }
  out.push(cur);
  return out;
}
const normHead = (x) => x.replace(/\ufeff/g, '').toLowerCase().replace(/%/g, ' % ').replace(/[^a-z0-9%!&]+/g, ' ').trim().replace(/\s+/g, ' ');
async function readFileInfo(file) {
  try {
    const text = await file.text();
    const lines = text.replace(/\r/g, '').split('\n').filter((l) => l.trim());
    if (!lines.length) return { error: 'The file is empty.' };
    const l0 = lines[0], delim = l0.includes('\t') ? '\t' : (l0.split(';').length > l0.split(',').length ? ';' : ',');
    const head = splitLine(l0, delim).map(normHead);
    if (!head.some((x) => x === 'symbol' || x === 'ticker')) return { rows: lines.length, cols: head.length, warn: 'No Symbol header found: the app will try the standard column order.' };
    const info = { rows: lines.length - 1, cols: head.length, ov: head.filter((x) => /^ov % (fut|cash)/.test(x)).length, bars: head.filter((x) => /^oi (added|reduced) bars?$/.test(x)).length,
      v207: head.includes('avg oi added k') || head.includes('ov % of avg') };
    const ci = head.findIndex((x) => x === 'scan id' || x === 'scanid' || x === 'scan id last');
    if (ci < 0) return info;
    // every row of one run carries the same ID; the most common full ID wins (the server applies the same rule)
    const full = new Map(), cut = new Map();
    let bad = 0;
    for (const ln of lines.slice(1)) {
      const sid = parseScanId(splitLine(ln, delim)[ci]);
      if (!sid) continue;
      if (sid.status === 'full') full.set(sid.id, (full.get(sid.id) || 0) + 1);
      else if (sid.status === 'date') cut.set(sid.date, [(cut.get(sid.date)?.[0] || 0) + 1, sid.raw]);
      else bad++;
    }
    const top = (mp) => [...mp.entries()].sort((a, b) => (b[1][0] ?? b[1]) - (a[1][0] ?? a[1]))[0];
    if (full.size) { const [id, n] = top(full); info.sid = { ...parseScanId(id), n, others: info.rows - n }; }
    else if (cut.size) { const [date, [n, raw]] = top(cut); info.sid = { status: 'date', date, raw, n }; }
    else info.sid = { status: bad ? 'bad' : 'blank' };
    return info;
  } catch { return { error: 'The file could not be read.' }; }
}
/** Date, interval and candle from the Scan ID; the three fields are locked while it decides. */
function applyScanId() {
  const u = state.up, sid = u.info?.sid, lock = idLock();
  $('upDate').disabled = lock || sid?.status === 'date';
  $('upTime').disabled = lock;
  document.querySelectorAll('#upload .field').forEach((f) => f.classList.toggle('by-id', lock));
  if (sid?.status === 'full') {
    $('upDate').value = sid.date;
    u.tf = sid.tf;
    renderTfTags();
    fillTimes(false, sidCapture(sid));
  } else if (sid?.status === 'date') {
    $('upDate').value = sid.date;
    renderTfTags();
    fillTimes(false);
    $('upTime').value = ''; // the candle is unknown: no guess, the person picks it
    validateUpload();
  } else renderTfTags();
}
async function setUploadFile(file) {
  const u = state.up, fi = $('fileInfo');
  const wasLocked = idLock() || u.info?.sid?.status === 'date';
  u.file = file; u.info = null; u.dup = null;
  $('upResult').replaceChildren();
  if (!file) {
    fi.hidden = true; $('drop').classList.remove('has');
    applyScanId();
    if (wasLocked) { u.tf = store.get('tf', 15); $('upDate').value = state.meta.today_ist; renderTfTags(); fillTimes(false); }
    validateUpload(); return;
  }
  u.info = await readFileInfo(file);
  $('drop').classList.add('has');
  fi.hidden = false;
  const sid = u.info.sid, ver = sid ? 'Screener 2 2.07+' : u.info.bars ? 'Screener 2.05' : u.info.ov ? 'Screener 2 before 2.05' : '';
  const sidText = !sid ? '' : sid.status === 'full' ? ` · Scan ID ${sid.id}${sid.others > 0 ? ` (${sid.others} row${sid.others === 1 ? '' : 's'} differ)` : ''}`
    : sid.status === 'date' ? ` · Scan ID cut short by Excel (${sid.raw})` : sid.status === 'bad' ? ' · Scan ID unreadable' : ' · Scan ID column empty';
  fi.replaceChildren(h('span', { class: 'fi-ico', text: (file.name.split('.').pop() || 'file').slice(0, 4).toUpperCase() }),
    h('div', { class: 'fi-t' }, h('div', { class: 'fi-name', text: file.name }),
      h('div', { class: 'fi-meta', text: u.info.error ? u.info.error : `${u.info.rows} rows · ${u.info.cols} columns${ver ? ' · ' + ver : ''}${sidText}${u.info.warn ? ' · ' + u.info.warn : ''}` })),
    h('button', { type: 'button', class: 'iconbtn ghost', 'aria-label': 'Remove file', onclick: () => { $('upFile').value = ''; setUploadFile(null); } }, icon(ICON.close, 14)));
  if (sid || wasLocked) applyScanId();
  validateUpload();
}
function openUpload(file) {
  if (!state.meta) return;
  const u = state.up;
  u.touched = false; u.busy = false;
  $('upDate').value = state.meta.today_ist;
  $('upDate').disabled = false; $('upTime').disabled = false;
  u.info = null; u.tf = store.get('tf', 15);
  $('upDataset').value = store.get('dataset', 'live');
  $('upResult').replaceChildren();
  renderTfTags();
  fillTimes(false);
  openSheet('upload');
  setUploadFile(file || null);
  $('upFile').value = '';
}
/** The file is already stored (same bytes, SHA-256) or its candle already has a scan: the person chooses. */
function duplicateBox(dup) {
  const u = state.up, ex = dup.existing, inc = dup.incoming;
  const skip = () => {
    u.dup = null; $('upFile').value = ''; setUploadFile(null);
    closeSheets(); toast(`Skipped ${dup.kind === 'same_file' ? 'the duplicate file' : 'the file'}: nothing was changed.`);
  };
  return h('div', { class: 'result dup' },
    h('div', { class: 'r-t' }, icon(ICON.alert, 14), dup.kind === 'same_file' ? 'This file is already stored' : 'This candle already has a scan'),
    h('div', { text: dup.message }),
    h('dl', { class: 'dup-g' },
      h('dt', { text: 'Stored' }), h('dd', { text: `${ex.start} candle · ${ex.tf} min · ${ex.rows} rows · added ${ex.ingested_at.slice(11, 16)} on ${fmtIso(ex.ingested_at.slice(0, 10))}` }),
      h('dt', { text: 'This file' }), h('dd', { text: `${inc.start} candle · ${inc.tf} min · ${inc.rows} rows${inc.scan_id ? ` · Scan ID ${inc.scan_id}` : ''}` })),
    dup.also_replaces ? h('div', { class: 'muted', text: `Overwrite also replaces the scan stored for the ${dup.also_replaces.time} capture.` }) : null,
    dup.kind === 'same_file' ? h('div', { class: 'muted', text: 'Same file: identical byte for byte (SHA-256).' }) : null,
    h('div', { class: 'dup-a' },
      h('button', { type: 'button', class: 'btn', onclick: skip }, 'Skip this file'),
      h('button', { type: 'button', class: 'btn primary', onclick: (e) => submitUpload(e, 'overwrite') }, 'Overwrite the stored scan')));
}
async function submitUpload(ev, onDuplicate = 'ask') {
  ev.preventDefault();
  const u = state.up;
  u.touched = true;
  if (validateUpload().length) return;
  u.busy = true; $('upSubmit').disabled = true; $('upSubmit').textContent = onDuplicate === 'overwrite' ? 'Overwriting…' : 'Adding…';
  const out = $('upResult');
  out.replaceChildren();
  try {
    const buf = new Uint8Array(await u.file.arrayBuffer());
    let bin = '';
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    const body = { dataset: upDataset(), date: $('upDate').value, time: $('upTime').value, timeframe: u.tf, file_b64: btoa(bin), filename: u.file.name, on_duplicate: onDuplicate };
    store.set('dataset', body.dataset);
    let r;
    try {
      r = await api('/api/ingest', body);
      if (r.skipped) { // the exact same file is already stored: ignored, nothing changed
        setUploadFile(null); $('upFile').value = ''; closeSheets();
        toast(`Already stored, ignored: ${r.duplicate?.message || 'this exact file is in the database.'}`);
        return;
      }
    } catch (e) {
      if (e.data?.duplicate) { u.dup = e.data.duplicate; out.replaceChildren(duplicateBox(u.dup)); return; }
      throw e;
    }
    if (!r.ok) throw new Error(r.error || 'The scan was not added.');
    const cdl = candleOf(r.time, r.timeframe || state.up.tf), what = `${onDuplicate === 'overwrite' ? 'Overwrote' : r.replaced ? 'Replaced' : 'Added'} the ${cdl ? `${hhmm(cdl.start)}–${hhmm(cdl.end)}` : r.time} candle${r.scan_id ? ` (Scan ID ${r.scan_id})` : ''} · ${r.rows} rows · ${r.candles} candles`;
    state.follow = true;
    state.dayKey = `${r.dataset}|${r.date}`;
    await loadMeta();
    await loadDay(state.dayKey);
    setUploadFile(null); $('upFile').value = '';
    // ignore_symbols rows (ES1!, USDINR1!, ...) are dropped silently on the server: nothing about them is shown here
    if (!r.warnings.length && !r.new_columns.length) { closeSheets(); toast(what); }
    else {
      out.replaceChildren(h('div', { class: 'result ok' }, h('div', { class: 'r-t', text: what }),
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
    state.asof = RD().T - 1;
    render();
  });
  $('prevScan').addEventListener('click', () => setAsof(RA() - 1, true));
  $('nextScan').addEventListener('click', () => setAsof(RA() + 1, true));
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
  // never jumps; once stuck, the rail inside tightens to one line (the time, the candles and the step buttons).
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
  // an address may carry '?day=…' after the tab (a link opened in a new tab, links.js): only the tab is read here
  window.addEventListener('hashchange', () => { const t = parseHash().tab; if (t && t !== state.tab) go(t); });
}

(async function main() {
  display.apply();
  wire();
  // a link opened in a new tab (links.js) names its tab, day, scan, window and selection: '#stocks?day=…&at=…&sym=…'
  const route = parseHash();
  if (route.tab) state.tab = route.tab;
  if (location.hash === '#carry') { try { history.replaceState(null, '', '#momentum'); } catch (e) { /* file:// */ } }
  try {
    await loadMeta();
    display.apply();
    const x = pickDefaultDay(), linked = route.tab && [...route.q.keys()].length ? routeDay(route.q) : null;
    if (linked) state.follow = false;
    if (linked) await loadDay(linked); else if (x) await loadDay(`${x.dataset}|${x.date}`);
    if (route.tab && [...route.q.keys()].length) {
      const note = applyRoute(route.tab, route.q);
      if (route.q.get('day') && !linked) toast('The day in this link is no longer stored, so the newest day is shown.');
      else if (note) toast(note);
    }
    render();
    if (D() && D().dataset === 'demo') demoNotice();
  } catch (e) {
    console.error(e);
    $('main').replaceChildren(h('div', { class: 'card pad' }, h('h2', { text: 'Cannot load data' }), h('p', { class: 'muted', text: `${e.message}. Start the app with python app.py and open the address it prints.` })));
  }
  setInterval(() => refresh(false), Math.max(2, state.meta?.config.poll_seconds || 5) * 1000);
})();
