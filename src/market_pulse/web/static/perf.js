"use strict";
// Market Pulse: build check and light browser timings (Phase 0 of the latency plan).
// 1. Every server reply carries X-Market-Pulse-Build. If it differs from the build this page was
//    served with, the server was restarted with new code: show a bar asking to reload.
// 2. Pages call window.mpPerf.note(name, ms, extra) for things only the browser can time
//    (bars drawn on screen, dashboard data fetched and parsed). Notes go to /api/perf/client
//    in small batches every 10 s, with long main-thread tasks (over 50 ms) counted alongside.
(() => {
  const pageBuild = document.querySelector('meta[name="mp-build"]')?.content || null;
  const nativeFetch = window.fetch.bind(window);
  const queue = [];
  let warned = false, longTasks = 0, longest = 0;

  function warn(build) {
    if (warned) return;
    warned = true;
    const bar = document.createElement("div");
    bar.setAttribute("role", "status");
    bar.style.cssText = "position:fixed;left:0;right:0;top:0;z-index:2147483647;display:flex;gap:12px;align-items:center;" +
      "justify-content:center;padding:8px 12px;background:#e4002b;color:#fff;font:600 14px/1.3 system-ui,sans-serif";
    const text = document.createElement("span");
    text.textContent = `Market Pulse was restarted with new code (build ${build}). Reload this page to use it.`;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Reload";
    button.style.cssText = "font:inherit;padding:4px 12px;border:0;border-radius:4px;background:#fff;color:#e4002b;cursor:pointer";
    button.addEventListener("click", () => location.reload());
    bar.append(text, button);
    document.body.append(bar);
  }

  window.fetch = async (...args) => {
    const response = await nativeFetch(...args);
    const build = response.headers.get("X-Market-Pulse-Build");
    if (pageBuild && build && build !== pageBuild) warn(build);
    return response;
  };

  try {
    new PerformanceObserver(list => {
      for (const entry of list.getEntries()) { longTasks += 1; longest = Math.max(longest, entry.duration); }
    }).observe({type: "longtask", buffered: true});
  } catch { /* Long-task timing is not available in every browser. */ }

  function note(n, ms, extra = {}) {
    if (!Number.isFinite(ms) || queue.length >= 200) return;
    queue.push({n, ms: Math.round(ms * 100) / 100, page: location.pathname, ...extra});
  }
  function flush() {
    if (longTasks) { note("long-tasks", longest, {count: longTasks}); longTasks = 0; longest = 0; }
    if (!queue.length) return;
    const body = JSON.stringify(queue.splice(0, queue.length));
    nativeFetch("/api/perf/client", {method: "POST", headers: {"Content-Type": "application/json"}, body, keepalive: true})
      .catch(() => {});
  }
  setInterval(flush, 10000);
  addEventListener("pagehide", flush);
  window.mpPerf = {note, build: pageBuild};
})();

// ---------------------------------------------------------------------------------------------
// Info icons (8 Dec 2026, Arhaan: "I don't need to see proactively any text"). Pages show only data,
// labels and headings. Explanatory text (rationale, definitions, captions, notes) is hidden and
// reached through a very small (i) next to the heading it belongs to; a click opens a popover.
// mpInfo.start(rules) watches the page. A rule is a CSS selector, or {sel, to, inline, inner, text}:
//   sel     the explanatory elements; they get class ix-hid (display: none)
//   to      where the icon goes: a selector (nearest match before the element) or a function(el);
//           default: the nearest heading before it (h1-h6, legend, .eyebrow)
//   inline  put the icon where the text was (table cells, rows without a heading)
//   inner   hide only the element's own text (wrapped in span.ix-src), keep its buttons and links
//   text    a RegExp the text must match; checked again on every change, so a caption that turns
//           into a status message (e.g. "Loading…") shows again
// The popover copies the hidden text when it opens, so it always shows the latest words. Hover
// titles are not touched (they never show without the pointer). Styles: .ix and .ix-pop in each
// page's CSS (legacy/app.css, chart/app.css, control.css). Shared by the dashboard and the chart
// (this file, /perf.js) and copied into control.js for the Control Centre.
// ---------------------------------------------------------------------------------------------
(() => {
  if (window.mpInfo) return;
  const HEADS = 'h1,h2,h3,h4,h5,h6,legend,.eyebrow';
  const ACTIVE = 'button,a,summary,label,select';
  const owner = new WeakMap(); // matched element -> {btn, hid}
  const tracked = new Set();
  let pop = null, popFor = null, rules = [], queued = false;

  const svg = () => {
    const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg');
    s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('aria-hidden', 'true');
    const p = document.createElementNS(ns, 'path');
    p.setAttribute('d', 'M8 7.2v3.9M8 4.9v.1M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0Z');
    s.append(p); return s;
  };
  function close() {
    if (!pop) return;
    pop.remove(); pop = null;
    if (popFor) { popFor.setAttribute('aria-expanded', 'false'); popFor.classList.remove('on'); }
    popFor = null;
  }
  function place(btn) {
    const r = btn.getBoundingClientRect(), w = pop.offsetWidth, hgt = pop.offsetHeight, m = 8;
    let x = r.left - 10, y = r.bottom + 6;
    x = Math.max(m, Math.min(x, innerWidth - w - m));
    if (y + hgt > innerHeight - m && r.top - hgt - 6 > m) y = r.top - hgt - 6;
    pop.style.left = x + 'px'; pop.style.top = Math.max(m, y) + 'px';
  }
  function open(btn) {
    if (popFor === btn) { close(); return; }
    close();
    const parts = (btn._ix || []).filter((el) => el.isConnected);
    if (!parts.length) return;
    pop = document.createElement('div');
    pop.className = 'ix-pop'; pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', btn.getAttribute('aria-label') || 'Information');
    for (const el of parts) {
      const c = el.cloneNode(true);
      c.classList.remove('ix-hid'); c.removeAttribute('hidden'); c.removeAttribute('id');
      c.querySelectorAll('[id]').forEach((n) => n.removeAttribute('id'));
      c.querySelectorAll('.ix-hid').forEach((n) => n.classList.remove('ix-hid'));
      c.querySelectorAll('.ix').forEach((n) => n.remove());
      c.classList.add('ix-part');
      pop.append(c);
    }
    document.body.append(pop);
    popFor = btn; btn.setAttribute('aria-expanded', 'true'); btn.classList.add('on');
    place(btn);
  }
  /** A tiny (i). Inside a button, link or summary it is a span with the button role (no nested buttons). */
  function icon(label, host) {
    const nested = host && host.closest(ACTIVE);
    const b = document.createElement(nested ? 'span' : 'button');
    if (nested) { b.setAttribute('role', 'button'); b.tabIndex = 0; } else b.type = 'button';
    b.className = 'ix';
    b.setAttribute('aria-label', label ? `About ${label}` : 'More information');
    b.setAttribute('aria-expanded', 'false');
    b.append(svg());
    b._ix = [];
    return b;
  }
  const before = (x, el) => !x.contains(el) && !!(x.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
  function headOf(el, to) {
    const want = to || HEADS;
    for (let s = el.previousElementSibling; s; s = s.previousElementSibling) {
      if (s.matches(want)) return s;
      const inner = [...s.querySelectorAll(want)].pop();
      if (inner) return inner;
    }
    for (let p = el.parentElement, depth = 0; p && depth < 5 && p !== document.body; p = p.parentElement, depth++) {
      if (to && p.matches(to)) return p;
      const hit = [...p.querySelectorAll(want)].filter((x) => before(x, el)).pop();
      if (hit) return hit;
    }
    return null;
  }
  function wrapText(el) {
    const keep = (n) => n.nodeType === 1 && (n.matches(ACTIVE + ',input,.ix') || n.querySelector(ACTIVE + ',input'));
    const nodes = [...el.childNodes].filter((n) => !keep(n) && !(n.nodeType === 1 && n.classList.contains('ix-src')));
    const old = el.querySelector(':scope > .ix-src');
    if (!nodes.some((n) => (n.textContent || '').trim())) return old;
    const span = old || document.createElement('span');
    span.className = 'ix-src';
    if (!span.isConnected) nodes[0].before(span);
    span.append(...nodes);
    return span;
  }
  function release(el, rec) {
    rec.hid.classList.remove('ix-hid');
    const b = rec.btn; b._ix = b._ix.filter((x) => x !== rec.hid);
    if (!b._ix.length) { if (popFor === b) close(); b.remove(); }
    owner.delete(el); tracked.delete(el);
  }
  function attach(el, rule) {
    const rec = owner.get(el);
    const txt = (el.textContent || '').trim();
    if (rec) {
      if (rule.text && !rule.text.test(txt)) { release(el, rec); return; }
      if (rec.btn.isConnected && rec.hid.isConnected && rec.hid.classList.contains('ix-hid')
        && (!rule.inner || ![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()))) return;
    }
    if (!txt || (rule.text && !rule.text.test(txt))) return;
    const hid = rule.inner ? wrapText(el) : el;
    if (!hid) return;
    hid.classList.add('ix-hid');
    let btn = rec && rec.btn.isConnected ? rec.btn : null;
    if (!btn) {
      const anchor = rule.inline ? null : (typeof rule.to === 'function' ? rule.to(el) : headOf(el, rule.to));
      if (anchor) {
        btn = [...anchor.children].find((c) => c.classList && c.classList.contains('ix'));
        if (!btn) { btn = icon(anchor.textContent.trim().slice(0, 60), anchor); anchor.append(btn); }
      } else {
        btn = icon('', hid); btn.classList.add('ix-inl');
        hid.before(btn);
      }
    }
    if (!btn._ix.includes(hid)) btn._ix.push(hid);
    owner.set(el, { btn, hid }); tracked.add(el);
  }
  function sweep() {
    queued = false;
    for (const el of tracked) if (!el.isConnected) tracked.delete(el);
    for (const rule of rules) {
      for (const el of document.querySelectorAll(rule.sel)) {
        if (!el.closest('.ix-pop')) attach(el, rule);
      }
    }
  }
  // Swept straight from the observer (a microtask, before the next paint), so a caption never flashes
  // on screen and hidden tabs stay right too. The sweep's own changes cause one more, empty, pass.
  function queue() { if (!queued) { queued = true; queueMicrotask(sweep); } }
  function start(list) {
    rules = rules.concat(list.map((r) => (typeof r === 'string' ? { sel: r } : r)));
    if (!start.on) {
      start.on = true;
      document.addEventListener('click', (e) => {
        const b = e.target.closest && e.target.closest('.ix');
        if (b) { e.preventDefault(); e.stopPropagation(); open(b); return; }
        if (pop && !pop.contains(e.target)) close();
      }, true);
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && pop) { const b = popFor; close(); if (b) b.focus(); return; }
        const b = e.target.closest && e.target.closest('span.ix');
        if (b && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); e.stopPropagation(); open(b); }
      }, true);
      addEventListener('resize', close);
      document.addEventListener('scroll', (e) => { if (pop && !pop.contains(e.target)) close(); }, true);
      new MutationObserver(queue).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
    }
    queue();
  }
  window.mpInfo = { start, close, sweep: queue };
})();

// Market Pulse dashboard: which texts are explanatory (8 Dec 2026). Data, labels, headings and status
// messages stay visible; everything listed here moves behind an (i). Keep this list next to the views.
if (document.getElementById('main') && document.getElementById('tabbar')) {
  const PZ = ':not(.rt-drawer *):not(button *)';
  const notStatus = /^(?!\s*(Intraday|Daily|Completed|Loading|Could not|No |Waiting))/;
  mpInfo.start([
    // every tab: page and card subtitles, group subtitles, side-sheet subtitles, footer notes
    { sel: '.card-hl > p', text: notStatus }, { sel: '.page-h p', text: notStatus }, '.su-group-n > p', { sel: '.sheet-s', to: (el) => el.previousElementSibling },
    { sel: '#foot > span:first-child, #foot > .grow.r', to: (el) => el.parentElement },
    // Sectors
    '.sg-tl > .pc-sub', { sel: '.sg-title > p', to: '.sg-tl h2' }, { sel: '.sg-leg', to: '.sg-tl h2' },
    { sel: '.legend > .ramp + span', to: (el) => el.closest('.card')?.querySelector('.card-hl h2') },
    // Stocks: stock card and side tray
    { sel: '.k-c > .bx-s, .k-s > .bx-s', to: '.bx-l' },
    { sel: '.bx.k-w > .muted.small', to: (el) => el.closest('.sc2-l, .sc2')?.querySelector('.k-c .bx-l') },
    '.dblock > p.muted.small',
    { sel: '.si-h > .bx-hs', to: (el) => el.parentElement.querySelector('h3') },
    { sel: '.si-tiles .bx-v > .of', text: /^vs /, to: (el) => el.closest('.bx').querySelector('.bx-l') },
    { sel: '.si p.bx-s > b + span', to: (el) => el.previousElementSibling },
    { sel: '#trayBody .muted.small', text: /^Weekly picture/, inline: true },
    // Rotation
    { sel: '.pz .metric > .label ~ small', to: (el) => el.parentElement.querySelector('.label') },
    { sel: '.pz details > p.small.muted', to: (el) => el.parentElement.querySelector(':scope > summary') },
    { sel: `.pz-view > p.small.muted${PZ}`, to: (el) => el.parentElement.querySelector('h3') },
    { sel: `.pz .panel > p.small.muted${PZ}`, text: notStatus },
    { sel: `.pz .row > .small.muted${PZ}`, text: notStatus },
    { sel: `.pz p.muted${PZ}, .pz span.muted.small${PZ}`, text: notStatus },
    // End of day
    '.st-sec-h > p',
    // Setup: daily run, capital, file grid, routine, inbox, live-data steps, display, registry, glossary
    { sel: '.mq-run > .muted.small', text: /^(Download|Stored in)/ },
    '.mq-sub', { sel: '.mq-ol', to: (el) => el.previousElementSibling },
    { sel: '.step-b', inner: true, to: (el) => el.previousElementSibling },
    { sel: '.set-row .muted.small', to: (el) => el.previousElementSibling },
    { sel: '.pad.set > .muted.small' },
    { sel: '.tb .wrapt', inline: true },
    { sel: '.mq-gl > :not(.mq-card-h)', to: (el) => el.parentElement.querySelector('.mq-card-h b') },
    { sel: '.mq-table:not(.mq-status) td:last-child', inner: true, inline: true },
  ]);
}

// ---------------------------------------------------------------------------------------------
// mpChartMark (8 Dec 2026, Arhaan): a tiny chart mark, raised like a ® sign, after every stock name on the
// dashboard. A click opens that stock's chart (/chart, 3 min, live) in a new browser tab, with no stock card in
// between; clicking the name itself still opens the stock card. Teal candles without a circle, so it never
// looks like the grey (i) info icons. Names are checked against /api/watchlist (kept 10 min in localStorage),
// so only stocks the chart knows get a mark. Styles: .cm in legacy/app.css. To mark a new kind of name, add
// its selector to NAMES below.
// ---------------------------------------------------------------------------------------------
if (document.getElementById('main') && document.getElementById('tabbar') && !window.mpChartMark) (() => {
  const NAMES = [
    '#market-startup .mq-table tbody th',            // Home: market data table
    '.sym-cell > .sym', '.det-t > h2',                // Stocks: table, stock card heading
    '#trayHead .sheet-t',                            // side tray heading
    '.ld-sym', '.oc-sym', '.tm-sym', '.osc-sym',     // OI lists, cards, treemap tiles, Pulse chips
    'a.chip', '.lx-names > span', '.mo-id > b',       // chip lists, Pulse names, Momentum rows
    '.sbx-sym', '.l9-sym', '.mq-symlink', '.mq-table td > b', // Scan, Last 90, End of day, open trades
    '.pz-stock .row > strong', '.pz-line-row > span > a', '.pz-line-row > a', // Rotation
  ].join(',');
  const AFTER = 'a,button';          // a name that is itself a link or button gets the mark after it
  const KEY = 'mp.chartIds.v1', TTL = 10 * 60 * 1000;
  let ids = null, queued = false;

  const glyph = () => {
    const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg');
    s.setAttribute('viewBox', '0 0 12 12'); s.setAttribute('aria-hidden', 'true');
    s.setAttribute('width', '8'); s.setAttribute('height', '8'); s.setAttribute('fill', 'currentColor'); // tiny even before the CSS loads
    const p = document.createElementNS(ns, 'path');  // two candles: wick + body each
    p.setAttribute('d', 'M3.5 1.5v9M2 4h3v4H2zM8.5 0.5v8M7 2h3v4H7z');
    s.append(p); return s;
  };
  const symOf = (el) => {
    let t = '';
    for (const n of el.childNodes) if (n.nodeType === 3) t += n.textContent;
    if (!t.trim()) t = el.textContent || '';
    return t.replace(/^NSE:/i, '').trim().toUpperCase();
  };
  function mark(el, sym) {
    const after = el.matches(AFTER);
    let m = after ? el.nextElementSibling : el.lastElementChild;
    if (!(m && m.classList.contains('cm'))) {
      m = document.createElement('span');
      m.className = 'cm'; m.setAttribute('role', 'link'); m.tabIndex = 0;
      m.append(glyph());
      if (after) el.after(m); else el.append(m);
    }
    if (m.dataset.sym !== sym) {
      m.dataset.sym = sym;
      m.title = `${sym} chart`;
      m.setAttribute('aria-label', `Open ${sym} chart in a new tab`);
    }
  }
  function sweep() {
    queued = false;
    if (!ids) return;
    for (const el of document.querySelectorAll(NAMES)) {
      if (el.closest('.ix-pop, .cm')) continue;
      const sym = symOf(el);
      if (ids.has(sym)) mark(el, sym);
    }
  }
  const queue = () => { if (!queued) { queued = true; queueMicrotask(sweep); } };
  function open(m) {
    const id = ids && ids.get(m.dataset.sym);
    if (!id) return false;
    const w = window.open('/chart?' + new URLSearchParams({ instrument: id, interval: '3' }), '_blank');
    if (w) { try { w.opener = null; } catch (e) { /* nothing to clear */ } }
    return true;
  }
  // Capture phase on the document: runs before the row, tile or button the name sits in, so only the chart opens.
  for (const type of ['pointerdown', 'mousedown', 'click']) {
    document.addEventListener(type, (e) => {
      const m = e.target.closest && e.target.closest('.cm');
      if (!m) return;
      e.stopPropagation(); e.preventDefault();
      if (type === 'click') open(m);
    }, true);
  }
  document.addEventListener('keydown', (e) => {
    const m = e.target.closest && e.target.closest('.cm');
    if (m && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); e.stopPropagation(); open(m); }
  }, true);
  function use(list) {
    ids = new Map();
    for (const g of list || []) if (g && g.symbol && g.instrument) ids.set(String(g.symbol).toUpperCase(), g.instrument);
    if (ids.size) queue(); else ids = null;
  }
  async function load() {
    try {
      const c = JSON.parse(localStorage.getItem(KEY) || 'null');
      if (c && Date.now() - c.at < TTL && c.list && c.list.length) { use(c.list); return; }
    } catch (e) { /* no storage */ }
    try {
      const r = await fetch('/api/watchlist', { cache: 'no-store' });
      const data = r.ok ? await r.json() : [];
      const list = (data || []).map((g) => [g.symbol, g.instrument]).filter((x) => x[0] && x[1]).map(([symbol, instrument]) => ({ symbol, instrument }));
      use(list);
      if (list.length) { try { localStorage.setItem(KEY, JSON.stringify({ at: Date.now(), list })); } catch (e) { /* full */ } }
    } catch (e) { /* server busy */ }
    if (!ids) setTimeout(load, 5000);   // before Kite sign-in the list is empty: try again
  }
  new MutationObserver(queue).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  // open(sym): the same chart from an explicit button (Relative Strength rows); false when the chart does not know the stock
  window.mpChartMark = { sweep: queue, open: (sym) => open({ dataset: { sym: String(sym || '').replace(/^NSE:/i, '').trim().toUpperCase() } }) };
  load();
})();

// Chart page (/chart, /preview): keyboard hint in symbol search and the style drawer's footnote.
if (document.getElementById('plot') && document.querySelector('.topbar')) {
  mpInfo.start([{ sel: '.search-hint', inline: true }, { sel: '.drawer-foot .muted', inline: true }]);
}
