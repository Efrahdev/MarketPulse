// Strategy (16 Dec 2026, owner: "where are the names, what rules should I apply, what are we forward-testing?").
// One page for the nightly strategy of the session picked in the date menu (data: /api/plans, web/plans.py):
//   1. Triggered plans : the forward test. Each plan was fixed at the signal close: entry reference, stop, targets, time
//                        stop, odds and the paper cash size; then the morning execution record at the next open and the
//                        result so far, followed on daily bars
//   2. Setups          : not triggered yet, with the exact close that would trigger them
//   3. Vetoed          : with the reason
//   4. Track record    : every earlier session's plans and how they played out
//   5. Rules           : the playbooks as the engine applies them, with tonight's numbers
// Nothing is computed here: every value is the server's, from the strategy's insert-only run tables.
//
// Look (17 Dec 2026, owner: "a classic, polished, modern design"): a page head with the neighbouring runs, one status
// bar, the server's counts as tiles, then one panel per section. A plan row reads in two lines (stock over side and
// playbook; fill over result), the win odds draw their stored range on a 0-100% track, and the details open into a
// labelled panel. Under 760 px every table row becomes a card (the cells' data-l labels). Styles: plans.css.
import { h, state, isNum } from './core.js';
import { cache, load } from './strategy.js';
import { pulseInfo } from './util.js';
import { fmtDay } from './data.js';

const M = '−';
const inr = (x, d = 2) => (isNum(x) ? x.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }) : '–');
const num = (x, d = 0) => (isNum(x) ? x.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }) : '–');
const pc = (x) => (isNum(x) ? `${Math.round(x * 100)}%` : '–');
const sR = (x) => (isNum(x) ? `${x > 0 ? '+' : x < 0 ? M : ''}${Math.abs(x).toFixed(2)}R` : '–');
const dshort = (d) => (d ? fmtDay(String(d).slice(0, 10)) : '–');
const tone = (x) => (isNum(x) ? (x > 0 ? 'up' : x < 0 ? 'down' : 'flat') : 'none');
const STATE = { observed: 'Observed', qualified: 'Qualified', hypothetical: 'Paper', authorised: 'Authorised' };
const RESULT = { win: 'Target hit', loss: 'Stopped', timeout: 'Time stop', open: 'Open', unfilled: 'Not filled' };
const EVENT = { detected: 'Results inside the window', verified_none: 'No results in the window', unknown: 'Results date unknown' };
const FLAG = { fno_ban: 'F&O ban', thin_futures: 'Thin futures' };
const SECTIONS = { plans: 'pl-sec-plans', setups: 'pl-sec-setups', vetoed: 'pl-sec-vetoed', track: 'pl-sec-track' };
let detailSeq = 0;

/** The session the page reads: the day picked in the date menu, else the newest stored day. */
function session() {
  // A day picked in the menu is read at once: the page does not wait for that day's dashboard board to load.
  const picked = String(state.requestedDay || state.dayKey || '').split('|')[1];
  return /^\d{4}-\d{2}-\d{2}$/.test(picked || '') ? picked : (state.meta?.days?.[0]?.date || state.meta?.today_ist || null);
}
/** Open another session on this page: the same route a link uses, so the date menu follows. */
function goSession(date) { location.hash = '#plans?day=' + encodeURIComponent('live|' + date); }

function sym(k) {
  return h('span', { class: 'pl-sym' },
    h('a', { href: '#', class: 'mq-symlink', 'data-sym': k.symbol, title: 'Open the stock card', text: k.symbol,
      onclick: (ev) => { ev.preventDefault(); window.__mpOpenStockPage?.(k.symbol); } }));
}
const side = (s) => h('span', { class: `pl-side ${s === 'long' || s === 'short' ? s : 'none'}`, text: s === 'long' ? 'Long' : s === 'short' ? 'Short' : '—' });
/** A table cell that carries its column name, so a phone can draw the row as a labelled card. */
const td = (label, attrs, ...kids) => h('td', { 'data-l': label, ...attrs }, ...kids);
const th = (label, cls) => h('th', { class: cls || null, scope: 'col', text: label });

/** Stock over side and playbook: the row's identity in one cell. */
function who(k, lead) {
  return h('div', { class: 'pl-who' }, lead || null,
    h('div', { class: 'pl-who-t' }, sym(k),
      h('span', { class: 'pl-who-s' }, side(k.side), h('span', { class: 'pl-pb' + (k.retired ? ' retired' : ''), text: k.playbook_name || '–' }))));
}

function execCell(k) {
  const e = k.execution;
  // The fill is decided at the next session's official open, from NSE's end-of-day file: until a nightly run has
  // loaded that session there is no execution record, even when the session's minutes are already stored.
  if (!e) return h('span', { class: 'pl-ex wait', title: 'Recorded by the nightly run that loads the next session' }, h('i', { class: 'pl-dot' }), 'Awaits next nightly run');
  if (e.filled) return h('span', { class: 'pl-ex fill', title: `${e.from === 'played forward' ? 'From the played-forward record. ' : ''}Reward to risk at the open ${num(e.rr_at_entry, 2)}` },
    h('i', { class: 'pl-dot' }), `Filled ${inr(e.entry)} · ${dshort(e.execution_date)}`);
  return h('span', { class: 'pl-ex skip', title: e.reason || '' }, h('i', { class: 'pl-dot' }), `Skipped · ${e.reason || 'no reason recorded'}`);
}
function resultCell(k) {
  const o = k.outcome;
  if (!o) return k.stage === 'setup' ? null : h('span', { class: 'pl-res none', text: 'Not followed' });
  const cls = o.result === 'win' ? 'up' : o.result === 'loss' ? 'down' : o.result === 'open' ? 'open' : 'flat';
  return h('span', { class: `pl-res ${cls}`, title: o.matches_plan ? '' : 'The played-forward record used other levels than this plan (code or corporate actions changed since).' },
    h('b', { text: RESULT[o.result] || o.result || '–' }),
    isNum(o.r_multiple) ? h('span', { class: 'pl-r ' + tone(o.r_multiple), text: sR(o.r_multiple) }) : null,
    o.exit_date && o.result !== 'unfilled' ? h('span', { class: 'pl-when', text: dshort(o.exit_date) }) : null,
    o.matches_plan ? null : h('em', { class: 'pl-warn', text: 'levels differ' }));
}

/** The stored win odds and their stored range, drawn on a 0-100% track (placement only, no new value). */
function oddsCell(k) {
  if (!isNum(k.p)) return h('span', { class: 'pl-na', text: '–' });
  const at = (x) => `${Math.min(100, Math.max(0, x * 100))}%`;
  const ranged = isNum(k.p_low) && isNum(k.p_high);
  return h('div', { class: 'pl-odds', title: `range ${pc(k.p_low)} to ${pc(k.p_high)} · ${num(k.cases)} cases in this bucket` },
    h('div', { class: 'pl-odds-v' }, h('b', { text: pc(k.p) }), ranged ? h('span', { text: `${pc(k.p_low)}–${pc(k.p_high)}` }) : null),
    h('div', { class: 'pl-odds-t', 'aria-hidden': 'true' },
      ranged ? h('i', { class: 'band', style: { left: at(k.p_low), right: `calc(100% - ${at(k.p_high)})` } }) : null,
      h('i', { class: 'pt', style: { left: at(k.p) } })));
}

function stateChip(k) {
  if (k.wrong_side_target) return h('span', { class: 'pl-chip bad', title: 'The target is on the wrong side of the entry reference', text: 'Target wrong side' });
  return h('span', { class: `pl-chip ${k.passed ? 'ok ' + (k.state || '') : 'off'}`, title: k.passed ? 'Passed every test' : (k.reject_reason || ''),
    text: k.passed ? STATE[k.state] || k.state : 'Rejected' });
}

function planDetail(k) {
  const lines = [
    ['Why', k.why?.evidence],
    ['Odds', k.why?.odds],
    ['Target', k.wrong_side_target ? 'On the wrong side of the entry reference (reward to risk at or below 0): not a plan to follow' : null],
    [k.passed ? 'Decided' : 'Did not pass', k.passed && k.decision && !['act', 'frozen', 'watch'].includes(k.decision)
      ? `${k.decision}${k.reject_reason ? ' · ' + k.reject_reason : ''} (sizing could still remove a plan before 15 Dec 2026)`
      : k.reject_reason],
    ['Notes', k.why?.notes],
    ['Results', k.event_state ? EVENT[k.event_state] || k.event_state : null],
    ['Futures flags', (k.futures_flags || []).map((f) => FLAG[f] || f).join(', ') || null],
    ['Paper size', isNum(k.shares) ? `${num(k.shares)} shares · ₹${num(k.notional_rupees)} · risk ₹${num(k.paper_risk_rupees)}` : (k.not_executed || null)],
    ['Conviction', isNum(k.conviction) ? `${num(k.conviction)} (bar ${num(k.side_threshold)}) · ${isNum(k.conviction_coverage) ? pc(k.conviction_coverage) + ' of the ingredients' : 'coverage –'}` : null],
    ['Ingredients', ['energy', 'absorption', 'sponsorship', 'ignition'].filter((x) => isNum(k[x])).map((x) => `${x[0].toUpperCase()}${x.slice(1)} ${num(k[x])}`).join(' · ') || null],
    ['Phase · tide', [k.phase, k.tide && k.tide.replace('_', '-')].filter(Boolean).join(' · ') || null],
    ['Trigger', k.trigger_text],
  ].filter(([, v]) => v);
  // Sentences take the whole width; short facts sit side by side.
  const wide = new Set(['Why', 'Odds', 'Target', 'Did not pass', 'Decided', 'Notes', 'Trigger']);
  return h('dl', { class: 'pl-dl' }, ...lines.map(([a, b]) => h('div', { class: 'pl-dl-i' + (wide.has(a) ? ' wide' : '') }, h('dt', { text: a }), h('dd', { text: b }))));
}

function plansTable(list) {
  const cols = [['Stock'], ['State'], ['Entry ref', 'n'], ['Stop', 'n'], ['Target', 'n'], ['Time stop', 'n'], ['R:R', 'n'], ['Win odds'], ['Exp. R', 'n'], ['Next open · result so far']];
  const body = [];
  for (const k of list) {
    const id = 'pl-d-' + (++detailSeq);
    const open = h('button', { type: 'button', class: 'pl-more', 'aria-expanded': 'false', 'aria-controls': id, 'aria-label': `Why, odds and size for ${k.symbol}`, title: 'Why, odds and size' });
    const tr = h('tr', { class: 'pl-row ' + (k.passed ? 'pass' : 'fail') + (k.wrong_side_target ? ' wrong' : '') },
      td('Stock', { class: 'pl-c-who' }, who(k, open)),
      td('State', { class: 'pl-c-state' }, stateChip(k)),
      td('Entry ref', { class: 'n' }, inr(k.entry)),
      td('Stop', { class: 'n pl-lv stop' }, inr(k.stop)),
      td('Target', { class: 'n pl-lv tgt' }, isNum(k.target2) ? `${inr(k.target1)} / ${inr(k.target2)}` : inr(k.target1)),
      td('Time stop', { class: 'n' }, isNum(k.time_stop_sessions) ? `${k.time_stop_sessions} d` : '–'),
      td('R:R', { class: 'n' }, num(k.rr, 2)),
      td('Win odds', { class: 'pl-c-odds' }, oddsCell(k)),
      td('Exp. R', { class: 'n' }, h('span', { class: 'pl-r ' + tone(k.ev_r), text: sR(k.ev_r) })),
      td('Next open · result', { class: 'pl-c-fwd' }, h('div', { class: 'pl-fwd' }, execCell(k), resultCell(k))));
    // the detail row spans the table; on a phone it opens under the card
    const more = h('tr', { class: 'pl-detail', id, hidden: true }, h('td', { colspan: cols.length }, h('div', { class: 'pl-detail-in' }, planDetail(k))));
    open.onclick = () => {
      const show = more.hidden; more.hidden = !show;
      open.setAttribute('aria-expanded', String(show)); tr.classList.toggle('open', show);
    };
    body.push(tr, more);
  }
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t pl-plans' },
    h('thead', {}, h('tr', {}, ...cols.map(([x, c]) => th(x, c)))), h('tbody', {}, ...body)));
}

function setupsTable(list) {
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t pl-setups' },
    h('thead', {}, h('tr', {}, th('Stock'), th('Conviction', 'n'), th('Triggers on'))),
    h('tbody', {}, ...list.map((k) => h('tr', { class: 'pl-row' },
      td('Stock', { class: 'pl-c-who' }, who(k)),
      td('Conviction', { class: 'n' }, h('b', { class: 'pl-conv', text: num(k.conviction) })),
      td('Triggers on', { class: 'pl-wrap' }, k.trigger_text || '–'))))));
}

function vetoedTable(list) {
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t pl-vetoes' },
    h('thead', {}, h('tr', {}, th('Stock'), th('Reason'))),
    h('tbody', {}, ...list.map((k) => h('tr', { class: 'pl-row' },
      td('Stock', { class: 'pl-c-who' }, who(k)),
      td('Reason', { class: 'pl-wrap' }, k.reject_reason || '–'))))));
}

function trackTable(rows, current) {
  const plans = [['Triggered', 'triggered'], ['Passed', 'passed'], ['Paper', 'paper'], ['Setups', 'setups']];
  const outs = [['Target hit', 'wins', 'up'], ['Stopped', 'losses', 'down'], ['Time stop', 'timeouts', 'flat'], ['Open', 'still_open', 'open'], ['Not filled', 'unfilled', 'none']];
  const head = h('thead', {},
    h('tr', { class: 'pl-grp' }, h('th', { class: 'pl-c-day' }), h('th', { scope: 'colgroup', colspan: plans.length, text: 'Plans' }),
      h('th', { scope: 'colgroup', colspan: outs.length, class: 'pl-g2', text: 'Outcomes' }), h('th', {})),
    h('tr', {}, th('Session', 'pl-c-day'), ...plans.map(([x]) => th(x, 'n')),
      ...outs.map(([x, , c], i) => h('th', { class: 'n' + (i ? '' : ' pl-g2'), scope: 'col' }, h('i', { class: 'pl-key ' + c, 'aria-hidden': 'true' }), x)),
      th('Mean R', 'n')));
  const cell = (label, x, cls = '') => td(label, { class: 'n ' + cls + (x ? '' : ' zero') }, num(x));
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t pl-track' }, head,
    h('tbody', {}, ...rows.map((r) => h('tr', { class: 'pl-row' + (String(r.session) === current ? ' on' : ''), tabindex: 0, title: `Open ${r.session}`,
      'aria-current': String(r.session) === current ? 'date' : null,
      onclick: () => goSession(String(r.session)), onkeydown: (ev) => { if (ev.key === 'Enter') goSession(String(r.session)); } },
      td('Session', { class: 'pl-c-day' }, h('span', { class: 'pl-day', text: dshort(r.session) })),
      ...plans.map(([x, f]) => cell(x, r[f])),
      ...outs.map(([x, f], i) => cell(x, r[f], i ? '' : 'pl-g2')),
      td('Mean R', { class: 'n' }, h('span', { class: 'pl-r pill ' + tone(r.r_mean), text: sR(r.r_mean) })))))));
}

function rulesBlock(rules) {
  if (!rules) return null;
  const dl = (pairs) => h('dl', { class: 'pl-rdl' }, ...pairs.filter(([, b]) => b).map(([a, b]) => h('div', { class: 'pl-rdl-i' }, h('dt', { text: a }), h('dd', { text: b }))));
  const pb = rules.playbooks.map((x) => h('article', { class: 'pl-rule' },
    h('header', { class: 'pl-rule-h' }, h('h3', {}, side('long'), h('span', { text: x.long })), h('p', {}, side('short'), h('span', { text: x.short }))),
    dl([['Setup', x.setup], ['Trigger', x.trigger], ['Stop', x.stop], ['Target', x.target], ['Time stop', x.time_stop]])));
  const c = rules.common;
  const common = h('article', { class: 'pl-rule wide' }, h('header', { class: 'pl-rule-h' }, h('h3', {}, h('span', { text: 'Every playbook' }))),
    dl([['Entry', c.entry], ['Exit', c.exit], ['Passes when', c.passes], ['Vetoes', c.vetoes], ['Act', c.act], ['Costs', c.costs]]));
  return h('details', { class: 'pl-panel pl-fold pl-rules' },
    h('summary', { class: 'pl-sec-h' }, h('span', { class: 'pl-sec-t' }, h('h2', { text: 'Rules' }), h('span', { class: 'pl-n', text: num(rules.playbooks.length) })), h('span', { class: 'pl-fold-ic', 'aria-hidden': 'true' })),
    h('div', { class: 'pl-rule-grid' }, common, ...pb));
}

function section(key, title, count, info, body) {
  return h('section', { class: 'pl-panel pl-sec', id: SECTIONS[key], 'aria-label': title },
    h('header', { class: 'pl-sec-h' }, h('span', { class: 'pl-sec-t' }, h('h2', { text: title }), h('span', { class: 'pl-n', text: num(count) }), info)),
    body);
}
const empty = (text) => h('p', { class: 'pl-empty', text });

/** The server's counts for the run, as tiles that jump to their section. */
function tiles(d) {
  const c = d.counts || {};
  const go = (key) => () => document.getElementById(SECTIONS[key])?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  const tile = (label, value, key, cls = '') => h('button', { type: 'button', class: 'pl-tile ' + cls, onclick: go(key), title: `Go to ${label.toLowerCase()}` },
    h('span', { class: 'pl-tile-l', text: label }), h('b', { class: 'pl-tile-v', text: num(value) }));
  return h('div', { class: 'pl-tiles' },
    tile('Triggered', c.plans, 'plans'), tile('Passed', c.passed, 'plans', 'ok'), tile('Setups', c.setups, 'setups'),
    tile('Vetoed', c.vetoed, d.vetoed?.length ? 'vetoed' : 'plans'),
    c.wrong_side_target ? tile('Target wrong side', c.wrong_side_target, 'plans', 'bad') : null);
}

/** The neighbouring sessions with a strategy run (server: earlier, later). */
function stepper(d) {
  if (!d || (!d.earlier && !d.later)) return null;
  const btn = (date, dir) => h('button', { type: 'button', class: 'pl-step ' + dir, disabled: !date, onclick: date ? () => goSession(String(date)) : null,
    'aria-label': date ? `Open ${fmtDay(String(date), true)}` : (dir === 'prev' ? 'No earlier run' : 'No later run') },
    h('span', { class: 'pl-step-k', text: dir === 'prev' ? 'Earlier run' : 'Later run' }),
    h('span', { class: 'pl-step-v', text: date ? fmtDay(String(date)) : '–' }));
  return h('nav', { class: 'pl-stepper', 'aria-label': 'Neighbouring strategy runs' }, btn(d.earlier, 'prev'), btn(d.later, 'next'));
}

export function renderPlans(el) {
  const date = session();
  const key = date ? 'plans:' + date : null;
  if (key) load(key, '/api/plans?date=' + encodeURIComponent(date), 60000);   // starts the read; redraws the page when it lands
  const entry = key ? cache[key] : null;
  const page = h('div', { class: 'pl-page' });
  page.append(h('header', { class: 'pl-head' },
    h('div', { class: 'pl-head-t' }, h('span', { class: 'pl-eyebrow', text: 'Nightly strategy' }), h('h1', { text: 'Strategy' }),
      h('p', { text: date ? `Plans made after the close of ${fmtDay(date, true)}` : 'No session' })),
    stepper(entry?.data)));
  el.append(page);
  if (!date) return;
  render(page, date, entry);
}

/** Drawn from the cache entry strategy.js keeps (load() redraws the page when the reply arrives). */
function render(el, date, entry) {
  const d = entry?.data;
  if (!d) {
    if (entry?.error) {
      el.append(h('div', { class: 'pl-panel pl-note bad', role: 'alert' }, h('b', { text: 'Could not load the plans' }), h('span', { text: entry.error })));
      return;
    }
    el.append(h('div', { class: 'pl-panel pl-loading', role: 'status' },
      h('span', { class: 'pl-sr', text: 'Loading the plans…' }),
      ...[92, 78, 86, 64, 72].map((w) => h('i', { class: 'pl-skel', style: { '--w': `${w}%` } }))));
    return;
  }
  const status = [];
  if (d.act_frozen) status.push(h('span', { class: 'pl-flag warn' }, h('i', { class: 'pl-dot' }), 'Act frozen · watch only'),
    pulseInfo('pl-frozen', 'Act frozen', 'No playbook has passed a backtest on real data yet, so no plan is decided act. Plans that pass every test stay on the watch list and their cash size is paper only. Follow them here as a forward test.'));
  if (d.run) status.push(h('span', { class: 'pl-meta' },
    h('span', {}, h('span', { class: 'k', text: 'Run' }), String(d.run.run_id)),
    h('span', {}, h('span', { class: 'k', text: 'Finished' }), String(d.run.finished_at || '').slice(0, 16).replace('T', ' ') || '–'),
    h('span', {}, h('span', { class: 'k', text: 'Rules' }), d.run.config_version || '–')));
  if (status.length) el.append(h('div', { class: 'pl-status' }, ...status));
  if (!d.run) {
    el.append(h('div', { class: 'pl-panel pl-none', role: 'status' },
      h('div', { class: 'pl-none-ic', 'aria-hidden': 'true' }),
      h('div', { class: 'pl-none-t' }, h('b', { text: `No strategy run for ${fmtDay(date, true)}.` }),
        h('div', { class: 'pl-none-a' },
          d.earlier ? h('button', { type: 'button', class: 'btn ghost sm', onclick: () => goSession(String(d.earlier)), text: `Open ${fmtDay(String(d.earlier))}` }) : null,
          d.later ? h('button', { type: 'button', class: 'btn ghost sm', onclick: () => goSession(String(d.later)), text: `Open ${fmtDay(String(d.later))}` }) : null))));
  } else {
    el.append(tiles(d));
    el.append(section('plans', 'Triggered plans', d.plans.length,
      pulseInfo('pl-i-plans', 'Triggered plans', 'Each plan was fixed at the signal close: the entry reference is that close, then the stop, target and time stop. The next session decides at its official open: filled there, or skipped when the open is through the stop, beyond the target, or leaves too little reward for the risk. The result follows the plan on daily bars from that open. Rejected plans are followed too: their results are the evidence the odds are learned from.'),
      d.plans.length ? plansTable(d.plans) : empty('No playbook triggered after this close.')));
    el.append(section('setups', 'Setups', d.setups.length,
      pulseInfo('pl-i-setups', 'Setups', 'Not triggered yet. Each line is the close that would trigger it.'),
      d.setups.length ? setupsTable(d.setups) : empty('No setups after this close.')));
    if (d.vetoed.length) el.append(h('details', { class: 'pl-panel pl-fold pl-vetoed', id: SECTIONS.vetoed },
      h('summary', { class: 'pl-sec-h' }, h('span', { class: 'pl-sec-t' }, h('h2', { text: 'Vetoed' }), h('span', { class: 'pl-n', text: num(d.vetoed.length) })), h('span', { class: 'pl-fold-ic', 'aria-hidden': 'true' })),
      vetoedTable(d.vetoed)));
  }
  el.append(section('track', 'Track record', d.track.length,
    pulseInfo('pl-i-track', 'Track record', 'One row per session with a strategy run: its triggered plans and how they have played out so far. Mean R is over finished plans only (target, stop or time stop), gross of costs. Click a row to open that session.'),
    d.track.length ? trackTable(d.track, date) : empty('No strategy runs stored yet.')));
  const rules = rulesBlock(d.rules);
  if (rules) el.append(rules);
}
