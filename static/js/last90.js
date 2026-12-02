// Last 90 (redesigned 1 Dec 2026, Arhaan): the BTST / STBT board for the last 90 minutes, built to be scanned.
// The server scores every F&O stock (sdash/strategy_api.py → last90_board, rules in 5_scripts/strategy/intraday.py);
// this file only shows, filters and sorts what it sends. Nothing here changes a score, a veto or a plan.
//
//   head      : the day, the six late candles (filled up to the newest scan, 15:15 is the decision), the status
//   tiles     : qualifying · pass the score · near miss · long vs short · tide
//   insight   : the one blocker that stops the most stocks, said in words, when it matters
//   board     : search, status, side, sector, blocker chips; one sortable table; a row opens its full plan
import { api, h, toast, state, hooks, openStock, store, icon, ICON } from './core.js';
import { cache, load, refresh } from './strategy.js';

// ------------------------------------------------------------------ fixed facts (from strategy_config.json → last90)
const READ = [
  // key, short, name, points, the rule in plain words
  ['late_build', 'LB', 'Late build', 25, '3 or more units of the stock’s average OI addition after 14:00, and in the top 20% of its own last 20 sessions'],
  ['persistence', 'PE', 'Persistence', 20, '3 or more of the 5 late candles add above-average OI'],
  ['evenness', 'EV', 'Evenness', 10, 'No single candle holds more than half of the late OI additions'],
  ['close_strength', 'CS', 'Close strength', 20, 'Close in the top quarter of the day’s range (bottom quarter for a short), on the right side of VWAP, small give-back in the last candle'],
  ['direction', 'DI', 'Direction', 15, 'Price moved with the side since 14:00 and beat Nifty over the same time'],
  ['holding', 'HO', 'Holding', 10, 'Late OI change ÷ late futures volume (the OV ratio) above its usual level'],
];
const LATE = ['14:15', '14:30', '14:45', '15:00', '15:15', '15:30'];
const SIZE_VETO = 'one lot already breaks the risk limit';
const STATUS = {
  go: { rank: 0, label: 'Qualifies', cls: 'go' },
  size: { rank: 1, label: 'Lot too big', cls: 'size' },
  veto: { rank: 2, label: 'Vetoed', cls: 'veto' },
  near: { rank: 3, label: 'Near miss', cls: 'near' },
  no: { rank: 4, label: 'Below bar', cls: 'no' },
};
/** A veto, said in a few words for the table and as a blocker chip. The full sentence stays in the detail. */
function vetoShort(x) {
  const s = String(x);
  if (s === SIZE_VETO) return 'One lot over risk limit';
  if (s.startsWith('direction and close disagree')) return 'Direction and close disagree';
  if (s.startsWith('tide against')) return `Tide against (${s.match(/\(([^)]+)\)/)?.[1] || 'tide'})`;
  if (s.startsWith('block rule')) return 'Algo Trail on the other side';
  if (s.startsWith('price flat')) return 'Flat since 14:00';
  if (s.startsWith('expiry day')) return 'Expiry day';
  if (s.startsWith('rollover session')) return 'Rollover session';
  if (s.startsWith('stop is')) return 'Stop too wide';
  if (s.startsWith('futures liquidity')) return 'Thin futures';
  if (s.startsWith('cooked data')) return 'Cooked data';
  if (s.startsWith('results next')) return 'Results next morning';
  return s.length > 30 ? s.slice(0, 29) + '…' : s;
}

// ------------------------------------------------------------------ view state (kept in this browser)
const SAVED = store.get('l90', {});
const ui = {
  q: '', status: SAVED.status || 'all', side: SAVED.side || 'all', sector: '', blockers: new Set(),
  sort: SAVED.sort || 'status', dir: SAVED.dir || 1, open: new Set(), draft: {}, focusQ: false, caret: 0,
};
const save = () => store.set('l90', { status: ui.status, side: ui.side, sort: ui.sort, dir: ui.dir });

// ------------------------------------------------------------------ formatting
const isN = (x) => typeof x === 'number' && Number.isFinite(x);
const n = (x, d = 0) => (isN(x) ? x.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }) : '–');
const sgn = (x, d = 2, unit = '') => (isN(x) ? `${x > 0 ? '+' : x < 0 ? '−' : ''}${Math.abs(x).toFixed(d)}${unit}` : '–');
const pctOf = (x) => (isN(x) ? `${Math.round(x * 100)}%` : '–');
const dayLabel = (d) => { try { return new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' }); } catch { return d; } };
function istMinutes() {
  const p = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date()).replace('.', ':').split(':');
  return Number(p[0]) * 60 + Number(p[1]);
}
const mins = (t) => { const [a, b] = String(t).split(':').map(Number); return a * 60 + b; };

// ------------------------------------------------------------------ derived per row
function statusOf(r) {
  if (r.qualifies) return 'go';
  if (r.total >= r.need) return r.vetoes.length && r.vetoes.every((x) => x === SIZE_VETO) ? 'size' : 'veto';
  if (r.total >= r.need - 10) return 'near';
  return 'no';
}
const passes = (r) => READ.filter(([k]) => r.readings && r.readings[k] && r.readings[k].pass).length;
const relMove = (r) => { const d = r.readings && r.readings.direction; return d && isN(d.stock_pct) ? d.stock_pct : null; };
const SORTS = {
  status: (r) => [STATUS[r._st].rank, -r.total],
  sym: (r) => [r.symbol],
  side: (r) => [r.side || 'z', -r.total],
  total: (r) => [r.total],
  reads: (r) => [passes(r), r.total],
  units: (r) => [isN(r.units) ? r.units : -1e9],
  move: (r) => [isN(relMove(r)) ? relMove(r) : -1e9],
  entry: (r) => [r.plan && isN(r.plan.entry) ? r.plan.entry : -1e9],
  rr: (r) => [r.plan && isN(r.plan.rr) ? r.plan.rr : -1e9],
};
// the first click on a heading: high first for numbers, A→Z for names, best first for status
const FIRST_DIR = { status: 1, sym: 1, side: 1, total: -1, reads: -1, units: -1, move: -1, entry: -1, rr: -1 };
function cmp(a, b) {
  for (let i = 0; i < a.length; i++) {
    if (a[i] === b[i]) continue;
    return typeof a[i] === 'string' ? String(a[i]).localeCompare(String(b[i])) : a[i] - b[i];
  }
  return 0;
}

// ------------------------------------------------------------------ the page
export function renderLast90(el, later = []) {
  const c = cache.last90 || {};
  load('last90', '/api/last90', 10000);
  if (!c.data) {
    el.append(h('div', { class: 'l9' }, head(null), h('div', { class: 'card l9-empty' }, c.error ? `Could not load Last 90: ${c.error}` : 'Loading Last 90…')));
    return;
  }
  const d = c.data;
  const rows = (d.rows || []).map((r) => ({ ...r, _st: statusOf(r), vetoes: r.vetoes || [] }));
  const wrap = h('div', { class: 'l9' });
  wrap.append(head(d));
  const warn = warnings(d);
  if (warn) wrap.append(warn);
  if (!d.date) { wrap.append(h('div', { class: 'card l9-empty' }, 'No live scans stored yet. Add a scan, or drop TradingView exports into 6_pipeline\\inbox during the day.')); el.append(wrap); return; }
  wrap.append(tiles(d, rows));
  const ins = insight(d, rows);
  if (ins) wrap.append(ins);
  const picks = rows.filter((r) => (d.picks || []).includes(r.symbol));
  if (picks.length) wrap.append(h('div', { class: 'l9-picks' }, ...picks.map((r, i) => pickCard(r, i + 1))));
  wrap.append(board(d, rows, later));
  el.append(wrap);
}

// ------------------------------------------------------------------ head: the day, the six late candles, the status
function head(d) {
  const latest = d && d.latest_scan ? mins(d.latest_scan) : null;
  const dec = d && d.decision_scan ? d.decision_scan : '15:15';
  const isToday = d && d.date && state.meta && d.date === state.meta.today_ist;
  const now = istMinutes();
  const tl = h('div', { class: 'l9-tl', 'aria-label': 'The six late candles: filled ones have a scan' },
    ...LATE.map((t) => {
      const have = latest !== null && mins(t) <= latest, isDec = t === dec;
      return h('div', { class: 'l9-tl-c' + (have ? ' on' : '') + (isDec ? ' dec' : '') + (latest !== null && mins(t) === latest ? ' cur' : ''), title: isDec ? `${t}: the decision scan (the list is final from here)` : `${t} scan${have ? '' : ': not in yet'}` },
        h('i'), h('span', { text: t }));
    }));
  let pill;
  if (!d || !d.date) pill = h('span', { class: 'l9-pill idle' }, h('i'), 'Waiting for scans');
  else if (d.final) pill = h('span', { class: 'l9-pill fin' }, icon(ICON.check, 12), `Final list · ${dec} scan in`);
  else {
    const left = isToday ? mins(dec) - now : null;
    pill = h('span', { class: 'l9-pill live' }, h('i'), `Live · ${d.latest_scan || 'no late scan'}`, isN(left) && left > 0 ? h('em', { text: ` · decision in ${left} min` }) : null);
  }
  return h('div', { class: 'page-h l9-ph' },
    h('div', {},
      h('div', { class: 'eyebrow', text: `BTST and STBT · the last 90 minutes${d && d.date ? ' · ' + dayLabel(d.date) : ''}` }),
      h('h1', { text: 'Last 90' }),
      h('p', { text: 'Which F&O stocks built fresh positions into the close, and are worth carrying overnight. Decide on the 15:15 scan, enter 15:15 to 15:30, exit by 10:30 next morning.' })),
    h('div', { class: 'l9-phr' }, tl, h('div', { class: 'l9-phs' }, pill,
      h('span', { class: 'badge l9-prov', title: 'Not yet validated: the rules come from a short history. Paper trade first.', text: 'PROVISIONAL' }))));
}

/** Only the notes that change what you should do today. The rules live in “How it scores”. */
function warnings(d) {
  const out = [];
  if (d.expiry_day) out.push(['alert', 'Today is a stock expiry day: the rules say never trade BTST or STBT today.']);
  if (d.roll_window) out.push(['warn', 'Rollover session: late OI is mostly rolls, so every stock is vetoed today.']);
  if (d.date && !d.context_as_of) out.push(['warn', 'No nightly run yet, so there are no plans (they need ATR). Press “Fetch EOD data and run strategy” on Setup.']);
  else if (d.date && d.context_as_of && !d.context_stale && d.context_as_of < d.date) out.push(['info', `Daily context (ATR, the engine’s side, vetoes) is from ${dayLabel(d.context_as_of)}.`]);
  if (d.date && !d.capital_set) out.push(['info', 'Set your capital on Setup to see sizes in lots.']);
  if (!out.length) return null;
  return h('div', { class: 'l9-notes' }, ...out.map(([k, t]) => h('div', { class: 'note ' + (k === 'info' ? '' : k) }, icon(k === 'info' ? ICON.info : ICON.alert, 14), h('span', { text: t }))));
}

// ------------------------------------------------------------------ the summary tiles
function tiles(d, rows) {
  const cnt = (f) => rows.filter(f).length;
  const go = cnt((r) => r._st === 'go'), pass = cnt((r) => ['go', 'size', 'veto'].includes(r._st)), size = cnt((r) => r._st === 'size');
  const near = cnt((r) => r._st === 'near'), L = cnt((r) => r.side === 'long'), S = cnt((r) => r.side === 'short');
  const need = rows.length ? rows[0].need : 70;
  const tide = d.tide ? String(d.tide).replace('_', '-') : null;
  const tideNote = d.tide === 'risk_on' ? 'Shorts are vetoed' : d.tide === 'risk_off' ? 'Longs are vetoed' : 'Neither side is vetoed';
  const tile = (k, big, sub, cls = '', on = null, extra = null) => h(on ? 'button' : 'div', { class: 'l9-tile ' + cls, type: on ? 'button' : null, onclick: on, title: on ? 'Show these in the table' : null },
    h('span', { class: 'l9-tk', text: k }), h('b', { class: 'l9-tv', text: big }), extra, h('span', { class: 'l9-ts', text: sub }));
  const pick = (st) => () => { ui.status = st; save(); hooks.render(); requestAnimationFrame(() => document.querySelector('.l9-board')?.scrollIntoView({ behavior: 'smooth', block: 'start' })); };
  const split = L + S ? h('div', { class: 'l9-split', 'aria-hidden': 'true' }, h('i', { class: 'l', style: { flexGrow: L } }), h('i', { class: 's', style: { flexGrow: S } })) : null;
  return h('div', { class: 'card l9-tiles' },
    tile('Qualifying now', String(go), go ? `${(d.picks || []).length} in the top picks` : `of ${rows.length} stocks scored`, go ? 'go' : '', pick('go')),
    tile('Pass the score', String(pass), size ? `score ${need}+ · ${size} stopped only by lot size` : `score ${need} or more`, pass ? 'pass' : '', pick('pass')),
    tile('Near miss', String(near), 'within 10 points of the bar', '', pick('near')),
    tile('Long vs short', `${L} · ${S}`, `${L} long, ${S} short${rows.length - L - S ? `, ${rows.length - L - S} flat` : ''}`, 'ls', null, split),
    tile('Tide', tide ? tide[0].toUpperCase() + tide.slice(1) : '–', tide ? tideNote : 'No nightly run yet', d.tide === 'risk_on' ? 'up' : d.tide === 'risk_off' ? 'down' : ''));
}

/** One sentence when a single blocker decides the day (for example: every stock that passes is too big for one lot). */
function insight(d, rows) {
  const pass = rows.filter((r) => r.total >= r.need);
  const size = pass.filter((r) => r._st === 'size');
  if (pass.length && size.length && size.length >= Math.ceil(pass.length / 2)) {
    return h('div', { class: 'note warn l9-ins' }, icon(ICON.alert, 14),
      h('span', {}, h('b', { text: `${size.length} of ${pass.length} stocks that pass the score are stopped only by size: ` }),
        'one lot risks more than your BTST risk limit (capital × risk %). Check the capital on Setup, or treat these as paper trades.'),
      h('button', { type: 'button', class: 'btn sm ghost', onclick: () => { ui.status = 'size'; save(); hooks.render(); } }, 'Show them'));
  }
  return null;
}

// ------------------------------------------------------------------ top picks
function pickCard(r, rank) {
  const p = r.plan || {};
  return h('div', { class: `card l9-pick ${r.side || ''}` },
    h('div', { class: 'l9-pick-h' }, h('span', { class: 'l9-rank', text: `#${rank}` }), symBtn(r, 'l9-pick-sym'), cap(r.side), h('div', { class: 'grow' }),
      h('span', { class: 'l9-pick-sc' }, h('b', { text: String(r.total) }), h('em', { text: `/${r.need}` }))),
    h('div', { class: 'l9-pick-sub', text: `${r.sector || ''} · late OI ${n(r.units, 1)}× average · ${passes(r)} of 6 readings` }),
    strip(r, true),
    h('div', { class: 'l9-pick-plan' }, kv('Entry', n(p.entry, 2)), kv('Stop', n(p.stop, 2), 'down'), kv('Target', n(p.target, 2), 'up'), kv('R:R', n(p.rr, 2)), kv('Lots', p.lots ? String(p.lots) : '–')),
    h('div', { class: 'l9-pick-f' }, h('span', { class: 'muted small', text: `Exit by ${p.time_exit || 'next session 10:30'}` }), takeForm(r, true)));
}

// ------------------------------------------------------------------ the board
const COLS = [
  // key, label, sub, align, sortable
  ['rank', '#', '', 'r', false],
  ['sym', 'Stock', 'sector', '', true],
  ['side', 'Side', '', 'c', true],
  ['total', 'Score', 'of the bar', 'r', true],
  ['reads', 'Readings', 'six checks · engine', '', true],
  ['units', 'Late OI', '× average add', 'r', true],
  ['move', 'Since 14:00', '', 'r', true],
  ['entry', 'Entry', '', 'r', true],
  ['stop', 'Stop', '', 'r', false],
  ['target', 'Target', '', 'r', false],
  ['rr', 'R:R', '', 'r', true],
  ['status', 'Status', 'and the main blocker', '', true],
  ['chev', '', '', '', false],
];
function board(d, rows, later) {
  const nifty = rows.find((r) => r.readings && r.readings.direction && isN(r.readings.direction.nifty_pct));
  const niftyPct = nifty ? nifty.readings.direction.nifty_pct : null;
  const sectors = [...new Set(rows.map((r) => r.sector).filter(Boolean))].sort();
  if (ui.sector && !sectors.includes(ui.sector)) ui.sector = '';
  // the filters other than status and side, so their counts read “what this choice would show”
  const base = rows.filter((r) => (!ui.sector || r.sector === ui.sector) && [...ui.blockers].every((b) => r.vetoes.some((x) => vetoShort(x) === b)));
  const stOk = (r, st) => st === 'all' || (st === 'pass' ? ['go', 'size', 'veto'].includes(r._st) : r._st === st);
  const sideOk = (r, sd) => sd === 'all' || r.side === sd;
  const count = (f) => base.filter(f).length;

  const q = h('input', { class: 'l9-qi', type: 'search', placeholder: 'Find a stock or sector', value: ui.q, 'aria-label': 'Find a stock or sector', autocomplete: 'off', spellcheck: 'false' });
  const shown = h('span', { class: 'l9-count' });
  const body = h('div', { class: 'l9-body', role: 'rowgroup' });
  const draw = () => {
    const ql = ui.q.trim().toLowerCase();
    const list = base.filter((r) => stOk(r, ui.status) && sideOk(r, ui.side) && (!ql || r.symbol.toLowerCase().includes(ql) || (r.sector || '').toLowerCase().includes(ql)));
    const key = SORTS[ui.sort] || SORTS.status;
    list.sort((a, b) => ui.dir * cmp(key(a), key(b)) || a.symbol.localeCompare(b.symbol));
    shown.replaceChildren(h('b', { text: String(list.length) }), ` of ${rows.length} stocks`);
    body.replaceChildren(...(list.length ? list.flatMap((r, i) => rowOf(r, i + 1)) : [h('div', { class: 'l9-none' }, 'No stock matches these filters. ', h('button', { type: 'button', class: 'l9-link', onclick: reset }, 'Clear the filters'))]));
  };
  q.addEventListener('input', () => { ui.q = q.value; ui.caret = q.selectionStart || 0; draw(); });
  q.addEventListener('focus', () => { ui.focusQ = true; });
  q.addEventListener('blur', () => { ui.focusQ = false; });
  q.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && q.value) { ev.preventDefault(); q.value = ''; ui.q = ''; draw(); } });
  if (ui.focusQ) later.push(() => { q.focus(); try { q.setSelectionRange(ui.caret, ui.caret); } catch { /* type=search */ } });

  const segOf = (opts, cur, set, aria) => h('div', { class: 'seg l9-seg', role: 'group', 'aria-label': aria },
    ...opts.map(([k, t, c, dot]) => h('button', { type: 'button', class: cur === k ? 'on' : '', 'aria-pressed': String(cur === k), onclick: () => { set(k); save(); hooks.render(); } },
      dot ? h('i', { class: 'dot', style: { background: `var(--${dot})` } }) : null, t, h('span', { class: 'n', text: String(c) }))));
  const stSeg = segOf([
    ['all', 'All', count((r) => sideOk(r, ui.side))],
    ['go', 'Qualifying', count((r) => r._st === 'go' && sideOk(r, ui.side))],
    ['pass', 'Pass the score', count((r) => stOk(r, 'pass') && sideOk(r, ui.side))],
    ['size', 'Lot too big', count((r) => r._st === 'size' && sideOk(r, ui.side))],
    ['near', 'Near miss', count((r) => r._st === 'near' && sideOk(r, ui.side))],
  ], ui.status, (k) => { ui.status = k; }, 'Status');
  const sdSeg = segOf([
    ['all', 'Both', count((r) => stOk(r, ui.status))],
    ['long', 'Long', count((r) => r.side === 'long' && stOk(r, ui.status)), 'up'],
    ['short', 'Short', count((r) => r.side === 'short' && stOk(r, ui.status)), 'down'],
  ], ui.side, (k) => { ui.side = k; }, 'Side');
  const sec = h('select', { class: 'select l9-sel', 'aria-label': 'Sector', onchange: (ev) => { ui.sector = ev.target.value; hooks.render(); } },
    h('option', { value: '', text: 'All sectors' }), ...sectors.map((s) => h('option', { value: s, selected: s === ui.sector, text: `${s} (${rows.filter((r) => r.sector === s).length})` })));
  const dirty = ui.q || ui.status !== 'all' || ui.side !== 'all' || ui.sector || ui.blockers.size;
  function reset() { ui.q = ''; ui.status = 'all'; ui.side = 'all'; ui.sector = ''; ui.blockers.clear(); save(); hooks.render(); }

  // the blockers: every veto on the board, most common first; a click keeps only the stocks it blocks
  const bc = new Map();
  for (const r of rows) for (const x of new Set(r.vetoes.map(vetoShort))) bc.set(x, (bc.get(x) || 0) + 1);
  const blockers = [...bc.entries()].sort((a, b) => b[1] - a[1]);
  const chips = blockers.length ? h('div', { class: 'l9-blk' }, h('span', { class: 'l9-blk-k', text: 'Blockers' }),
    ...blockers.map(([t, c]) => h('button', { type: 'button', class: 'l9-chip' + (ui.blockers.has(t) ? ' on' : '') + (t === vetoShort(SIZE_VETO) ? ' size' : ''), 'aria-pressed': String(ui.blockers.has(t)),
      title: ui.blockers.has(t) ? 'Showing only the stocks this blocks. Click to undo.' : 'Show only the stocks this blocks',
      onclick: () => { ui.blockers.has(t) ? ui.blockers.delete(t) : ui.blockers.add(t); hooks.render(); } }, t, h('span', { text: String(c) })))) : null;

  const headRow = h('div', { class: 'l9-g l9-head', role: 'row' }, ...COLS.map(([k, label, sub, al, sortable]) => {
    const subTxt = k === 'move' ? (isN(niftyPct) ? `Nifty ${sgn(niftyPct, 2, '%')}` : 'price') : sub;
    const inner = h('span', { class: 'l9-hl' }, h('span', { text: label }), subTxt ? h('em', { text: subTxt }) : null);
    if (!sortable) return h('div', { class: `l9-c ${al}`, role: 'columnheader' }, inner);
    const on = ui.sort === k;
    return h('div', { class: `l9-c ${al}`, role: 'columnheader', 'aria-sort': on ? (ui.dir > 0 ? 'ascending' : 'descending') : 'none' },
      h('button', { type: 'button', class: 'l9-sb' + (on ? ' on' : ''), title: `Sort by ${label.toLowerCase()}`,
        onclick: () => { if (ui.sort === k) ui.dir = -ui.dir; else { ui.sort = k; ui.dir = FIRST_DIR[k] || -1; } save(); hooks.render(); } },
        inner, h('i', { class: 'l9-sa', text: on ? (ui.dir > 0 ? '▲' : '▼') : '' })));
  }));
  draw();
  return h('section', { class: 'card l9-board' },
    h('div', { class: 'l9-tools' },
      h('label', { class: 'l9-q' }, icon(ICON.search, 14), q),
      stSeg, sdSeg, sec,
      h('div', { class: 'grow' }), shown,
      dirty ? h('button', { type: 'button', class: 'btn sm ghost', onclick: reset }, icon(ICON.close, 12), 'Clear') : null),
    chips,
    h('div', { class: 'l9-scroll' }, h('div', { class: 'l9-tbl', role: 'table', 'aria-label': 'Every scored stock' }, headRow, body)),
    rules(d));
}

function rowOf(r, i) {
  const p = r.plan || {}, st = STATUS[r._st], open = ui.open.has(r.symbol);
  const why = r._st === 'go' ? (r.late_absorption ? 'Late absorption' : 'All checks pass')
    : r._st === 'near' || r._st === 'no' ? (r.vetoes.filter((x) => x !== SIZE_VETO).map(vetoShort)[0] || `${r.need - r.total} points short`)
      : r.vetoes.filter((x) => r._st === 'size' || x !== SIZE_VETO).map(vetoShort)[0] || '';
  const more = r._st === 'go' ? 0 : Math.max(0, r.vetoes.length - 1);
  const mv = relMove(r);
  const toggle = () => { open ? ui.open.delete(r.symbol) : ui.open.add(r.symbol); hooks.render(); };
  const row = h('div', { class: `l9-g l9-r st-${st.cls}` + (open ? ' open' : ''), role: 'row', tabindex: '0', 'aria-expanded': String(open),
    onclick: (ev) => { if (!ev.target.closest('button, a, input')) toggle(); },
    onkeydown: (ev) => { if ((ev.key === 'Enter' || ev.key === ' ') && ev.target === row) { ev.preventDefault(); toggle(); } } },
    h('div', { class: 'l9-c r l9-i', text: String(i) }),
    h('div', { class: 'l9-c l9-nm' }, symBtn(r), h('span', { class: 'l9-sec', text: r.sector || '' })),
    h('div', { class: 'l9-c c' }, cap(r.side)),
    h('div', { class: 'l9-c r' }, h('span', { class: 'l9-sc ' + st.cls }, h('b', { text: String(r.total) }), h('em', { text: `/${r.need}` }))),
    h('div', { class: 'l9-c' }, strip(r)),
    h('div', { class: 'l9-c r num' + (isN(r.units) && r.units >= 3 ? ' hi' : '') + (isN(r.units) && r.units < 0 ? ' neg' : ''), text: isN(r.units) ? `${sgn(r.units, 1)}×` : '–' }),
    h('div', { class: 'l9-c r num ' + (isN(mv) ? (mv > 0 ? 'up' : mv < 0 ? 'down' : '') : ''), text: sgn(mv, 2, '%') }),
    h('div', { class: 'l9-c r num', text: n(p.entry, 2) }),
    h('div', { class: 'l9-c r num dim', text: n(p.stop, 2) }),
    h('div', { class: 'l9-c r num dim', text: n(p.target, 2) }),
    h('div', { class: 'l9-c r num', text: n(p.rr, 2) }),
    h('div', { class: 'l9-c l9-st' }, h('span', { class: 'l9-tag ' + st.cls, text: st.label }), h('span', { class: 'l9-why', title: r.vetoes.join('\n') || '' }, why, more ? h('em', { text: ` +${more}` }) : null)),
    h('div', { class: 'l9-c l9-chev' }, icon(open ? ICON.chevD : ICON.chevR, 13)));
  return open ? [row, detail(r)] : [row];
}

/** The six readings as one strip, each part as wide as its points; a filled part passed. Then the daily engine. */
function strip(r, big = false) {
  const rd = r.readings || {};
  const parts = READ.map(([k, ab, name, w]) => {
    const ok = rd[k] && rd[k].pass;
    return h('i', { class: ok ? 'ok' : '', style: { flexGrow: w }, title: `${name} (${w}): ${ok ? 'passed' : 'not passed'}` }, big ? h('span', { text: ab }) : null);
  });
  const ctx = r.context || 0;
  return h('span', { class: 'l9-strip' + (big ? ' big' : '') + (r.side ? ' ' + r.side : '') },
    h('span', { class: 'l9-bars' }, ...parts),
    h('span', { class: 'l9-ctx ' + (ctx > 0 ? 'pos' : ctx < 0 ? 'neg' : ''), title: `Daily engine: ${ctx > 0 ? 'agrees with this side' : ctx < 0 ? 'against this side' : 'no view'} (${ctx > 0 ? '+' : ''}${ctx})`, text: ctx > 0 ? `+${ctx}` : ctx < 0 ? `−${Math.abs(ctx)}` : '0' }));
}

function detail(r) {
  const rd = r.readings || {}, p = r.plan || {};
  const val = {
    late_build: () => `${isN(rd.late_build?.units) ? n(rd.late_build.units, 2) : '–'} units`,
    persistence: () => `${rd.persistence?.candles ?? '–'} of 5 candles`,
    evenness: () => `largest candle ${pctOf(rd.evenness?.largest_share)}`,
    close_strength: () => {
      const t = rd.close_strength?.tests || {};
      const sub = [['range', 'range'], ['vwap', 'VWAP'], ['giveback', 'give-back']].filter(([k]) => k in t).map(([k, l]) => `${l} ${t[k] ? '✓' : '✗'}`).join(' · ');
      return `at ${pctOf(rd.close_strength?.position_in_range)} of range${sub ? ' · ' + sub : ''}`;
    },
    direction: () => `stock ${sgn(rd.direction?.stock_pct, 2, '%')} · Nifty ${sgn(rd.direction?.nifty_pct, 2, '%')}`,
    holding: () => `${isN(rd.holding?.value) ? n(rd.holding.value, 1) + '%' : '–'} vs usual ${isN(rd.holding?.usual) ? n(rd.holding.usual, 1) + '%' : '–'}`,
  };
  const ctx = r.context || 0;
  const reads = h('div', { class: 'l9-dc' }, h('div', { class: 'eyebrow', text: `The readings · ${r.score} + engine ${ctx > 0 ? '+' : ctx < 0 ? '−' : ''}${Math.abs(ctx)} = ${r.total}` }),
    ...READ.map(([k, , name, w, rule]) => {
      const ok = rd[k] && rd[k].pass;
      return h('div', { class: 'l9-rd' + (ok ? ' ok' : ''), title: rule },
        h('span', { class: 'l9-rd-i', text: ok ? '✓' : '✗' }), h('b', { text: name }), h('span', { class: 'l9-rd-v', text: val[k]() }), h('span', { class: 'l9-rd-p', text: ok ? `+${w}` : `0/${w}` }));
    }),
    h('div', { class: 'l9-rd' + (ctx > 0 ? ' ok' : ctx < 0 ? ' bad' : '') },
      h('span', { class: 'l9-rd-i', text: ctx > 0 ? '+' : ctx < 0 ? '−' : '·' }), h('b', { text: 'Daily engine' }),
      h('span', { class: 'l9-rd-v', text: ctx > 0 ? 'agrees with this side' : ctx < 0 ? 'leans the other way' : 'no strong view' }), h('span', { class: 'l9-rd-p', text: ctx > 0 ? `+${ctx}` : ctx < 0 ? `−${Math.abs(ctx)}` : '0' })));
  const plan = h('div', { class: 'l9-dc' }, h('div', { class: 'eyebrow', text: 'The plan' }),
    r.plan ? h('div', { class: 'l9-kvs' },
      kv('Entry', `${n(p.entry, 2)}`, '', p.entry_window || '15:15 to 15:30'), kv('Stop', n(p.stop, 2), 'down', isN(p.risk_atr) ? `${n(p.risk_atr, 2)} ATR away` : ''),
      kv('Target', n(p.target, 2), 'up'), kv('Reward ÷ risk', n(p.rr, 2)),
      kv('Size', p.lots ? `${p.lots} lot${p.lots === 1 ? '' : 's'}` : '0 lots', '', r.lot_size ? `lot of ${n(r.lot_size)}` : ''),
      kv('Exit by', p.time_exit || '–'), kv('Use', p.instrument || 'futures'))
      : h('div', { class: 'muted small', text: r.side ? 'No plan yet: it needs ATR from the nightly run.' : 'No plan: price is flat since 14:00, so there is no side.' }));
  const why = h('div', { class: 'l9-dc' }, h('div', { class: 'eyebrow', text: r.qualifies ? 'Ready' : 'What stops it' }),
    r.vetoes.length || r.total < r.need ? h('ul', { class: 'l9-ul' },
      r.total < r.need ? h('li', {}, h('b', { text: `Score ${r.total} is below the bar of ${r.need}` }), r.special_day ? ' (Friday or the day before a holiday)' : '') : null,
      ...r.vetoes.map((x) => h('li', { text: x[0].toUpperCase() + x.slice(1) }))) : h('div', { class: 'muted small', text: 'Every check passes.' }),
    (r.notes || []).length || (r.fallbacks || []).length ? h('ul', { class: 'l9-ul muted' }, ...[...(r.notes || []), ...(r.fallbacks || [])].map((x) => h('li', { text: x[0].toUpperCase() + x.slice(1) }))) : null,
    h('div', { class: 'l9-act' },
      h('button', { type: 'button', class: 'btn sm ghost', onclick: () => openStock(r.tv_symbol || r.symbol) }, 'Open the stock card', icon(ICON.chevR, 12)),
      r.plan && r.side ? takeForm(r, false) : null));
  return h('div', { class: 'l9-det', role: 'row' }, reads, plan, why);
}

// ------------------------------------------------------------------ small parts
const cap = (s) => h('span', { class: 'l9-cap ' + (s || 'flat'), text: s === 'long' ? 'LONG' : s === 'short' ? 'SHORT' : 'FLAT' });
const symBtn = (r, cls = '') => h('button', { type: 'button', class: 'l9-sym ' + cls, title: 'Open the stock card', text: r.symbol, onclick: (ev) => { ev.stopPropagation(); openStock(r.tv_symbol || r.symbol); } });
function kv(k, v, cls = '', sub = '') { return h('div', { class: 'l9-kv' }, h('span', { text: k }), h('b', { class: cls, text: v }), sub ? h('em', { text: sub }) : null); }

/** Mark as taken, inline: your real entry and lots, then save to the trade journal (no browser pop-ups). */
function takeForm(r, compact) {
  const p = r.plan || {};
  const dr = ui.draft[r.symbol] || (ui.draft[r.symbol] = { entry: p.entry ?? '', lots: p.lots || 1 });
  const e = h('input', { class: 'input l9-in', type: 'number', step: 'any', value: dr.entry, 'aria-label': `${r.symbol} entry price`, title: 'Your actual entry price', oninput: (ev) => { dr.entry = ev.target.value; } });
  const l = h('input', { class: 'input l9-in sm', type: 'number', step: '1', min: '1', value: dr.lots, 'aria-label': `${r.symbol} lots`, title: 'Lots', oninput: (ev) => { dr.lots = ev.target.value; } });
  const go = h('button', { type: 'button', class: 'btn sm primary', onclick: async (ev) => {
    ev.stopPropagation();
    go.disabled = true;
    try {
      await api('/api/trade', { action: 'take', symbol: r.symbol, side: r.side, playbook: r.side === 'long' ? 'btst' : 'stbt', entry_price: dr.entry, stop: p.stop, target: p.target, lots: dr.lots, time_exit: p.time_exit, instrument: 'futures' });
      toast(`${r.symbol} ${r.side} saved to the trade journal`); refresh('strategy'); refresh('last90'); hooks.render();
    } catch (err) { toast(`Not saved: ${err.message}`); go.disabled = false; }
  } }, icon(ICON.check, 12), 'Mark as taken');
  return h('div', { class: 'l9-take' + (compact ? ' c' : ''), onclick: (ev) => ev.stopPropagation() },
    h('label', {}, h('span', { text: 'Entry' }), e), h('label', {}, h('span', { text: 'Lots' }), l), go);
}

function rules(d) {
  return h('details', { class: 'l9-rules' }, h('summary', {}, icon(ICON.info, 13), 'How it scores'),
    h('div', { class: 'l9-rules-b' },
      h('div', { class: 'l9-rules-g' }, ...READ.map(([, ab, name, w, rule]) => h('div', { class: 'l9-rule' }, h('span', { class: 'l9-rule-ab', text: ab }), h('div', {}, h('b', { text: `${name} · ${w} points` }), h('p', { text: rule }))))),
      h('p', { class: 'muted small', text: 'The daily engine adds +10 when its conviction agrees with the side, and takes 15 when it leans the other way. A stock qualifies at 70 (80 on Fridays and the day before a holiday) with the tide not against it and no veto. Late OI is net OI added after 14:00, in multiples of the stock’s average addition (OI is open interest: futures contracts still open). The list is final at the 15:15 scan; later scans do not change it. Every number here is provisional until paper trading proves it.' })));
}
