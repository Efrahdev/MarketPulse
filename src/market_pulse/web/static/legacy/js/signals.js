// Signals tab (rulebook v3.0, build plan step 27): tonight's frozen decision, the ranked shortlist with its lanes
// and labels, and the paper-only research (challenger books, promotion, matched comparisons). Reads only the
// read-only /api/signals routes, which serve files the nightly run published; nothing here computes a signal.
import { api, h, hooks, state, openStock } from './core.js';
import * as M from './signals_model.js';

const cache = new Map();
const ui = { day: null, lane: 'all', research: false };

function load(path, ttl = 60000) {
  const c = cache.get(path);
  if (c && (c.busy || Date.now() - c.at < ttl)) return c;
  const next = { ...(c || {}), busy: true, at: Date.now() };
  cache.set(path, next);
  api(path).then((data) => cache.set(path, { data, at: Date.now(), busy: false }))
    .catch((e) => cache.set(path, { error: e, at: Date.now(), busy: false }))
    .finally(() => { if (state.tab === 'signals') hooks.render(); });
  return next;
}

const sym = (r) => h('a', { href: '#', class: 'sg-sym', title: 'Open the stock card', text: r.symbol || r.security_id,
  onclick: (ev) => { ev.preventDefault(); openStock(r.symbol, { page: true }); } });
const laneTag = (lane) => (M.LANE[lane] ? h('span', { class: `sg-lane ${M.LANE[lane].tone}`, title: M.LANE[lane].label, text: lane }) : h('span', { class: 'muted', text: '–' }));
const kpi = (k, v, title) => h('div', { class: 'sg-kpi', title: title || '' }, h('span', { class: 'sg-k', text: k }), h('b', { text: v }));

function table(cols, rows, empty) {
  if (!rows.length) return h('p', { class: 'muted sg-empty', text: empty });
  return h('div', { class: 'mq-table-w' }, h('table', { class: 'mq-table sg-table' },
    h('thead', {}, h('tr', {}, ...cols.map((c) => h('th', { class: c.num ? 'num' : '', title: c.title || '', text: c.label })))),
    h('tbody', {}, ...rows.map((r) => h('tr', { class: r._cls || '' }, ...cols.map((c) => {
      const v = c.cell(r);
      return h('td', { class: c.num ? 'num' : '' }, v instanceof Node ? v : String(v ?? '–'));
    }))))));
}

function emptyState(el, err) {
  const none = err && err.status === 404;
  el.append(h('section', { class: 'card pad sg-none' },
    h('div', { class: 'eyebrow', text: 'Rulebook v3.0 · paper only' }),
    h('h2', { text: none ? 'No evening has been published yet' : 'Signals could not be loaded' }),
    h('p', { class: 'muted', text: none
      ? 'The nightly run publishes tonight’s order sheet after the end-of-day data is in. Until then this tab has nothing to show.'
      : (err && err.message) || 'Unknown error' }),
    h('div', { class: 'controls' }, h('button', { type: 'button', class: 'btn', onclick: () => { cache.clear(); hooks.render(); } }, 'Try again'))));
}

function header(rec, evenings) {
  const k = M.headline(rec, state.meta?.today_ist);
  const pick = h('select', { class: 'sg-pick', 'aria-label': 'Evening', onchange: (ev) => { ui.day = ev.target.value; hooks.render(); } },
    ...evenings.map((d) => h('option', { value: d, selected: d === rec.session, text: d })));
  const badges = [
    h('span', { class: 'badge sg-paper', title: 'Decisions are logged on paper; nothing is sent to a broker.', text: 'PAPER ONLY' }),
    k.verified ? h('span', { class: 'badge sg-ok', title: 'The evening rehashes to the hash it was published with.', text: 'VERIFIED' })
      : h('span', { class: 'badge sg-bad', title: 'The file no longer matches its published hash. Do not act on it.', text: 'NOT VERIFIED' }),
    k.stale ? h('span', { class: 'badge sg-warn', text: `${k.age} DAYS OLD` }) : null,
    k.dataOk ? null : h('span', { class: 'badge sg-warn', title: 'Data was missing tonight: no new buys, exits still run.', text: 'DATA MISSING' }),
    k.frozen ? h('span', { class: 'badge sg-ok', title: 'Frozen before 23:59 IST on its day: this is the logged paper decision.', text: 'FROZEN' })
      : h('span', { class: 'badge sg-warn', title: k.freezeNote, text: 'NOT FROZEN' }),
  ];
  return h('header', { class: 'sg-mast' },
    h('div', {}, h('div', { class: 'eyebrow', text: `Rulebook v3.0 · ${k.engine}` }),
      h('h1', { text: 'Signals' }),
      h('p', { class: 'muted', text: 'Decided each evening from end-of-day data, carried out at the next morning’s open.' }),
      k.paper ? h('p', { class: 'muted small', text: `Paper evening ${k.paper.evenings} of the 6-month test that began ${k.paper.first} (era ${k.paper.era}).`
        + (k.paper.restated.length ? ` Restated after a data fix: ${k.paper.restated.join(', ')}.` : '') }) : null,
      h('div', { class: 'sg-badges' }, ...badges.filter(Boolean))),
    h('div', { class: 'sg-mast-r' }, h('label', { class: 'sg-k', text: 'Evening' }), pick));
}

function decision(rec) {
  const k = M.headline(rec, state.meta?.today_ist);
  const lc = M.laneCounts(rec);
  return h('section', { class: 'card sg-decision' },
    h('div', { class: 'sg-kpis' },
      kpi('Equity', M.rupees(k.equity)), kpi('From peak', M.pct(-(k.drawdown ?? NaN))),
      kpi('Allowed in stocks', M.pct(k.exposure, 0), 'The tightest of the crash, volatility, stress and drawdown caps'),
      kpi('Binding cap', k.binding), kpi('Market regime', k.stress),
      kpi('Orders', `${k.buys} buy · ${k.sells} sell`),
      kpi('Shortlist', `A ${lc.A} · B ${lc.B} · C ${lc.C}`, 'Ranked candidates by lane')),
    h('div', { class: 'sg-caps' }, ...k.caps.map((c) => h('div', { class: 'sg-cap' + (c.binding ? ' on' : '') },
      h('span', { text: c.name }), h('span', { class: 'sg-cap-t' }, h('span', { class: 'sg-cap-f', style: { width: `${Math.max(0, Math.min(100, 100 * (c.cap ?? 0)))}%` } })),
      h('b', { text: M.pct(c.cap, 0) }), h('small', { class: 'muted', text: c.why || '' })))),
    k.notes.length ? h('ul', { class: 'sg-notes muted' }, ...k.notes.map((n) => h('li', { text: n }))) : null);
}

function orderTable(rec) {
  const rows = M.orders(rec).map((o) => ({ ...o, _cls: o.side === 'buy' ? 'sg-buy' : 'sg-sell' }));
  return h('section', { class: 'card sg-sec' }, h('div', { class: 'eyebrow', text: 'Tomorrow’s orders at the open' }),
    table([
      { label: 'Side', cell: (o) => h('span', { class: `sg-side ${o.side}`, text: o.side.toUpperCase() }) },
      { label: 'Stock', cell: sym },
      { label: 'Shares', num: true, cell: (o) => (M.isNum(o.shares) ? o.shares.toLocaleString('en-IN') : '–') },
      { label: 'Planned value', num: true, title: 'Shares at tonight’s close; the fill is at the open', cell: (o) => M.rupees(o.value) },
      { label: 'Lane', cell: (o) => laneTag(o.lane) },
      { label: 'Rank', num: true, cell: (o) => o.rank ?? '–' },
      { label: 'Why', cell: (o) => o.reason || '–' },
    ], rows, 'No orders tonight.'));
}

function shortlistTable(rec) {
  const seg = h('div', { class: 'seg sg-seg', role: 'group', 'aria-label': 'Lane' }, ...['all', 'A', 'B', 'C'].map((l) =>
    h('button', { type: 'button', class: ui.lane === l ? 'on' : '', 'aria-pressed': String(ui.lane === l), text: l === 'all' ? 'All lanes' : `Lane ${l}`,
      onclick: () => { ui.lane = l; hooks.render(); } })));
  const rows = M.shortlist(rec, { lane: ui.lane });
  return h('section', { class: 'card sg-sec' }, h('div', { class: 'sg-sec-h' }, h('div', { class: 'eyebrow', text: 'Ranked shortlist (R3)' }), seg),
    table([
      { label: '#', num: true, cell: (r) => r.rank },
      { label: 'Stock', cell: sym },
      { label: 'Lane', cell: (r) => laneTag(r.lane) },
      { label: 'Fresh', cell: (r) => (r.fresh ? h('span', { class: 'sg-fresh', title: String(r.fresh), text: 'new' }) : '') },
      { label: 'H40 score', num: true, title: 'Supported resilience score: higher ranks first', cell: (r) => (M.isNum(r.h40_score) ? r.h40_score.toFixed(3) : '–') },
      { label: 'Episodes', num: true, cell: (r) => r.episodes ?? '–' },
      { label: 'Liquidity', num: true, title: '20-session median traded value', cell: (r) => M.rupees(r.median_traded_value) },
      { label: 'Logged labels', cell: (r) => h('span', { class: 'sg-labels' }, ...r.labels.map((x) => h('span', { class: 'sg-label', text: x.text }))) },
    ], rows, 'No candidates in this lane tonight.'));
}

function statusBanner() {
  const st = load('/api/signals/status', 60000);
  const n = M.nightly(st.data);
  if (!n.text && !n.overBudget) return null;
  return h('section', { class: `card pad sg-banner ${n.failed || n.stale ? 'warn' : ''}`, role: 'status' },
    n.text ? h('p', { text: n.text }) : null,
    n.overBudget ? h('p', { class: 'muted small', text: `The last run took ${Math.round(n.seconds)} s, over the 60 s budget.` }) : null);
}

function holdingsTable(rec) {
  const v = M.holdings(rec);
  return h('section', { class: 'card sg-sec' }, h('div', { class: 'sg-sec-h' }, h('div', { class: 'eyebrow', text: 'Paper book after tonight’s close' }),
    h('span', { class: 'muted small', text: `Cash ${M.rupees(v.cash)} · in stocks ${M.pct(v.share, 0)}` })),
    table([
      { label: 'Stock', cell: sym },
      { label: 'Sleeve', num: true, cell: (r) => r.sleeve ?? '–' },
      { label: 'Shares', num: true, cell: (r) => (M.isNum(r.shares) ? r.shares.toLocaleString('en-IN') : '–') },
      { label: 'Bought', cell: (r) => r.bought || '–' },
      { label: 'Value', num: true, cell: (r) => M.rupees(r.value) },
      { label: 'Weight', num: true, cell: (r) => M.pct(r.weight) },
      { label: 'Gain', num: true, title: 'Close against the fill price, before charges', cell: (r) => M.signedPct(r.gain) },
      { label: 'Lane', cell: (r) => laneTag(r.lane) },
    ], v.rows, 'The paper book holds no stocks tonight.'));
}

function watchTable(rec) {
  const rows = M.watch(rec);
  return h('section', { class: 'card sg-sec' }, h('div', { class: 'eyebrow', text: 'Watch list: leaders never bought (R3)' }),
    table([
      { label: 'Stock', cell: sym },
      { label: 'State', cell: (r) => r.label },
      { label: 'H20 percentile', num: true, cell: (r) => (M.isNum(r.h20_percentile) ? r.h20_percentile.toFixed(0) : '–') },
      { label: 'H40 score', num: true, cell: (r) => (M.isNum(r.h40_score) ? r.h40_score.toFixed(3) : '–') },
    ], rows.slice(0, 30), 'No leaders on the watch list tonight.'));
}

function booksTable(sec, report, title) {
  const v = M.challengers(report);
  sec.append(h('h3', { text: title }), table([
    { label: 'Book', cell: (r) => r.name },
    { label: 'CAGR', num: true, cell: (r) => M.signedPct(r.cagr) },
    { label: 'Worst fall', num: true, cell: (r) => M.pct(r.maxDrawdown) },
    { label: 'Gap to live', num: true, cell: (r) => (r.name === 'live' ? '' : M.pts(r.gap)) },
    { label: 'Fall vs live', num: true, cell: (r) => (r.name === 'live' ? '' : M.pts(r.deeper)) },
    { label: 'Promotion', cell: (r) => r.status || '–' },
  ], v.rows, 'No books in this report.'));
  if (v.family) sec.append(h('p', { class: 'muted small', text: `Best of ${v.family.books.length} books: ${v.family.best ?? '–'}. Chance the lead is luck of picking the best (reality check): ${M.isNum(v.family.p) ? v.family.p.toFixed(2) : '–'}.` }));
}

function research() {
  const btn = h('button', { type: 'button', class: 'btn', 'aria-expanded': String(ui.research), onclick: () => { ui.research = !ui.research; hooks.render(); } },
    ui.research ? 'Hide research' : 'Show research (paper only)');
  const sec = h('section', { class: 'card sg-sec' }, h('div', { class: 'sg-sec-h' },
    h('div', { class: 'eyebrow', text: 'Research: challenger books and matched comparisons' }), btn));
  if (!ui.research) {
    sec.append(h('p', { class: 'muted', text: 'Evidence, not proof. A challenger can replace a live rule only after beating the live book by 3 points with no more than 1 point deeper fall and beating both controls, two 6-month windows in a row.' }));
    return sec;
  }
  const pp = load('/api/signals/paper', 300000);
  if (pp.data) booksTable(sec, pp.data.report, `Paper era books (the real 6-month test) · ${pp.data.file}`);
  else if (pp.error && pp.error.status !== 404) sec.append(h('p', { class: 'muted', text: pp.error.message }));
  const ch = load('/api/signals/challengers', 300000);
  if (ch.error) sec.append(h('p', { class: 'muted', text: ch.error.message }));
  else if (ch.data) booksTable(sec, ch.data.report, `Backtest books (evidence, not proof) · ${ch.data.file}`);
  else sec.append(h('p', { class: 'muted', text: 'Loading challenger books…' }));
  const mt = load('/api/signals/matched', 300000);
  if (mt.error) sec.append(h('p', { class: 'muted', text: mt.error.message }));
  else if (mt.data) {
    sec.append(h('h3', { text: `Matched comparisons · ${mt.data.file}` }), table([
      { label: 'Lens', cell: (r) => r.lens },
      { label: 'Days', num: true, cell: (r) => r.horizon },
      { label: 'Effect', num: true, title: 'Mean net log return gap to matched controls', cell: (r) => M.signedPct(r.estimate, 2) },
      { label: '± SE', num: true, cell: (r) => M.pct(r.se, 2) },
      { label: 'q (BH)', num: true, cell: (r) => (M.isNum(r.q) ? r.q.toFixed(3) : '–') },
      { label: 'Eff. dates', num: true, cell: (r) => (M.isNum(r.effective) ? Math.round(r.effective) : '–') },
      { label: 'Read', cell: (r) => (r.signal ? h('b', { text: 'signal' }) : r.underpowered ? h('span', { class: 'muted', text: 'underpowered' }) : 'no effect') },
    ], M.matched(mt.data.report).map((r) => ({ ...r, _cls: r.signal ? 'sg-signal' : '' })), 'No comparisons in this report.'));
  } else sec.append(h('p', { class: 'muted', text: 'Loading matched comparisons…' }));
  return sec;
}

export function renderSignals(el) {
  el.classList.add('sg');
  const list = load('/api/signals/evenings', 60000);
  const evenings = (list.data && list.data.sessions) || [];
  const path = ui.day ? `/api/signals/evening?date=${encodeURIComponent(ui.day)}` : '/api/signals/latest';
  const ev = load(path, ui.day ? 600000 : 60000);
  if (ev.error) { emptyState(el, ev.error); return; }
  if (!ev.data) { el.append(h('p', { class: 'card pad muted', role: 'status', text: 'Loading tonight’s signals…' })); return; }
  const rec = ev.data;
  el.append(...[header(rec, evenings.length ? evenings : [rec.session]), statusBanner(), decision(rec), orderTable(rec),
    holdingsTable(rec), shortlistTable(rec), watchTable(rec), research()].filter(Boolean));
}
