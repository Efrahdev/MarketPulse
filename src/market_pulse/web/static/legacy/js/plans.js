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
const STATE = { observed: 'Observed', qualified: 'Qualified', hypothetical: 'Paper', authorised: 'Authorised' };
const RESULT = { win: 'Target hit', loss: 'Stopped', timeout: 'Time stop', open: 'Open', unfilled: 'Not filled' };
const EVENT = { detected: 'Results inside the window', verified_none: 'No results in the window', unknown: 'Results date unknown' };
const FLAG = { fno_ban: 'F&O ban', thin_futures: 'Thin futures' };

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
const side = (s) => h('span', { class: `mq-side ${s || 'none'}`, text: s === 'long' ? 'LONG' : s === 'short' ? 'SHORT' : '—' });

function execCell(k) {
  const e = k.execution;
  // The fill is decided at the next session's official open, from NSE's end-of-day file: until a nightly run has
  // loaded that session there is no execution record, even when the session's minutes are already stored.
  if (!e) return h('span', { class: 'muted', title: 'Recorded by the nightly run that loads the next session', text: 'Awaits next nightly run' });
  if (e.filled) return h('span', { class: 'pl-fill', title: `${e.from === 'played forward' ? 'From the played-forward record. ' : ''}Reward to risk at the open ${num(e.rr_at_entry, 2)}` },
    `Filled ${inr(e.entry)} · ${dshort(e.execution_date)}`);
  return h('span', { class: 'pl-skip', title: e.reason || '' }, `Skipped · ${e.reason || 'no reason recorded'}`);
}
function resultCell(k) {
  const o = k.outcome;
  if (!o) return h('span', { class: 'muted', text: k.stage === 'setup' ? '' : 'Not followed' });
  const cls = o.result === 'win' ? 'up' : o.result === 'loss' ? 'down' : '';
  return h('span', { class: `pl-res ${cls}`, title: o.matches_plan ? '' : 'The played-forward record used other levels than this plan (code or corporate actions changed since).' },
    h('b', { text: RESULT[o.result] || o.result || '–' }),
    isNum(o.r_multiple) ? ` ${sR(o.r_multiple)}` : '',
    o.exit_date && o.result !== 'unfilled' ? ` · ${dshort(o.exit_date)}` : '',
    o.matches_plan ? null : h('em', { class: 'pl-warn', text: ' levels differ' }));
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
  return h('dl', { class: 'pl-dl' }, ...lines.flatMap(([a, b]) => [h('dt', { text: a }), h('dd', { text: b })]));
}

function plansTable(list) {
  const head = ['Stock', 'Side', 'Playbook', 'State', 'Entry ref', 'Stop', 'Target', 'Time stop', 'R:R', 'Win odds', 'Exp. R', 'Next open', 'Result so far'];
  const numeric = new Set(['Entry ref', 'Stop', 'Target', 'Time stop', 'R:R', 'Win odds', 'Exp. R']);
  const body = [];
  for (const k of list) {
    const open = h('button', { type: 'button', class: 'pl-more', 'aria-expanded': 'false', title: 'Why, odds and size', text: '+' });
    const tr = h('tr', { class: (k.passed ? 'pass' : 'fail') + (k.wrong_side_target ? ' wrong' : '') },
      h('td', {}, open, sym(k)), h('td', {}, side(k.side)), h('td', { text: k.playbook_name }),
      h('td', {}, k.wrong_side_target
        ? h('span', { class: 'pl-state wrong', title: 'The target is on the wrong side of the entry reference', text: 'Target wrong side' })
        : h('span', { class: `pl-state ${k.state}`, title: k.passed ? 'Passed every test' : (k.reject_reason || ''), text: k.passed ? STATE[k.state] || k.state : 'Rejected' })),
      h('td', { class: 'n', text: inr(k.entry) }), h('td', { class: 'n', text: inr(k.stop) }),
      h('td', { class: 'n', text: isNum(k.target2) ? `${inr(k.target1)} / ${inr(k.target2)}` : inr(k.target1) }),
      h('td', { class: 'n', text: isNum(k.time_stop_sessions) ? `${k.time_stop_sessions} d` : '–' }),
      h('td', { class: 'n', text: num(k.rr, 2) }),
      h('td', { class: 'n', title: isNum(k.p) ? `range ${pc(k.p_low)} to ${pc(k.p_high)} · ${num(k.cases)} cases in this bucket` : '', text: isNum(k.p) ? `${pc(k.p)} (${pc(k.p_low)}–${pc(k.p_high)})` : '–' }),
      h('td', { class: 'n', text: sR(k.ev_r) }),
      h('td', {}, execCell(k)), h('td', {}, resultCell(k)));
    const more = h('tr', { class: 'pl-detail', hidden: true }, h('td', { colspan: head.length }, planDetail(k)));
    open.onclick = () => { const x = more.hidden; more.hidden = !x; open.textContent = x ? '−' : '+'; open.setAttribute('aria-expanded', String(x)); };
    body.push(tr, more);
  }
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t' },
    h('thead', {}, h('tr', {}, ...head.map((x) => h('th', { class: numeric.has(x) ? 'n' : null, text: x })))), h('tbody', {}, ...body)));
}

function setupsTable(list) {
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t' },
    h('thead', {}, h('tr', {}, ...['Stock', 'Side', 'Playbook', 'Conviction', 'Triggers on'].map((x) => h('th', { class: x === 'Conviction' ? 'n' : null, text: x })))),
    h('tbody', {}, ...list.map((k) => h('tr', {}, h('td', {}, sym(k)), h('td', {}, side(k.side)), h('td', { text: k.playbook_name }),
      h('td', { class: 'n', text: num(k.conviction) }), h('td', { class: 'pl-wrap', text: k.trigger_text || '–' }))))));
}

function vetoedTable(list) {
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t' },
    h('thead', {}, h('tr', {}, ...['Stock', 'Side', 'Playbook', 'Reason'].map((x) => h('th', { text: x })))),
    h('tbody', {}, ...list.map((k) => h('tr', {}, h('td', {}, sym(k)), h('td', {}, side(k.side)), h('td', { text: k.playbook_name }),
      h('td', { class: 'pl-wrap', text: k.reject_reason || '–' }))))));
}

function trackTable(rows, current) {
  const head = ['Session', 'Triggered', 'Passed', 'Paper', 'Setups', 'Target hit', 'Stopped', 'Time stop', 'Open', 'Not filled', 'Mean R'];
  return h('div', { class: 'pl-scroll' }, h('table', { class: 'pl-t pl-track' },
    h('thead', {}, h('tr', {}, ...head.map((x, i) => h('th', { class: i ? 'n' : null, text: x })))),
    h('tbody', {}, ...rows.map((r) => h('tr', { class: String(r.session) === current ? 'on' : '', tabindex: 0, title: `Open ${r.session}`,
      onclick: () => goSession(String(r.session)), onkeydown: (ev) => { if (ev.key === 'Enter') goSession(String(r.session)); } },
      h('td', { text: dshort(r.session) }), ...[r.triggered, r.passed, r.paper, r.setups, r.wins, r.losses, r.timeouts, r.still_open, r.unfilled]
        .map((x) => h('td', { class: 'n' + (x ? '' : ' muted'), text: num(x) })),
      h('td', { class: 'n ' + (isNum(r.r_mean) ? (r.r_mean > 0 ? 'up' : r.r_mean < 0 ? 'down' : '') : 'muted'), text: sR(r.r_mean) }))))));
}

function rulesBlock(rules) {
  if (!rules) return null;
  const pb = rules.playbooks.map((x) => h('div', { class: 'pl-rule' },
    h('h3', { text: `${x.long} · ${x.short}` }),
    h('dl', { class: 'pl-dl' }, ...[['Setup', x.setup], ['Trigger', x.trigger], ['Stop', x.stop], ['Target', x.target], ['Time stop', x.time_stop]]
      .flatMap(([a, b]) => [h('dt', { text: a }), h('dd', { text: b })]))));
  const c = rules.common;
  const common = h('div', { class: 'pl-rule wide' }, h('h3', { text: 'Every playbook' }),
    h('dl', { class: 'pl-dl' }, ...[['Entry', c.entry], ['Exit', c.exit], ['Passes when', c.passes], ['Vetoes', c.vetoes], ['Act', c.act], ['Costs', c.costs]]
      .flatMap(([a, b]) => [h('dt', { text: a }), h('dd', { text: b })])));
  return h('details', { class: 'card pl-rules' }, h('summary', { text: 'Rules' }), h('div', { class: 'pl-rule-grid' }, common, ...pb));
}

function section(title, count, info, body) {
  return h('section', { class: 'card pl-sec' },
    h('header', { class: 'pl-sec-h' }, h('h2', { text: title }), h('span', { class: 'pl-n', text: num(count) }), info),
    body);
}

export function renderPlans(el) {
  const date = session();
  el.append(h('header', { class: 'su-mast pl-mast' }, h('div', {}, h('h1', { text: 'Strategy' }),
    h('p', { text: date ? `Plans made after the close of ${fmtDay(date, true)}` : 'No session' }))));
  if (!date) return;
  const key = 'plans:' + date;
  load(key, '/api/plans?date=' + encodeURIComponent(date), 60000);   // starts the read; redraws the page when it lands
  render(el, date, cache[key]);
}

/** Drawn from the cache entry strategy.js keeps (load() redraws the page when the reply arrives). */
function render(el, date, entry) {
  const d = entry?.data;
  if (!d) {
    el.append(h('div', { class: 'card pad muted', role: 'status', text: entry?.error ? `Could not load the plans: ${entry.error}` : 'Loading the plans…' }));
    return;
  }
  const status = [];
  if (d.act_frozen) status.push(h('span', { class: 'mq-pill stop', text: 'Act frozen · watch only' }),
    pulseInfo('pl-frozen', 'Act frozen', 'No playbook has passed a backtest on real data yet, so no plan is decided act. Plans that pass every test stay on the watch list and their cash size is paper only. Follow them here as a forward test.'));
  if (d.run) status.push(h('span', { class: 'pl-meta', text: `Run ${d.run.run_id} · ${String(d.run.finished_at || '').slice(0, 16).replace('T', ' ')} · rules ${d.run.config_version || '–'}` }));
  el.append(h('div', { class: 'pl-status' }, ...status));
  if (!d.run) {
    el.append(h('div', { class: 'card pad pl-none', role: 'status' },
      h('b', { text: `No strategy run for ${fmtDay(date, true)}.` }),
      d.earlier ? h('button', { type: 'button', class: 'btn ghost sm', onclick: () => goSession(String(d.earlier)), text: `Open ${fmtDay(String(d.earlier))}` }) : null,
      d.later ? h('button', { type: 'button', class: 'btn ghost sm', onclick: () => goSession(String(d.later)), text: `Open ${fmtDay(String(d.later))}` }) : null));
  } else {
    el.append(section('Triggered plans', d.plans.length,
      pulseInfo('pl-i-plans', 'Triggered plans', 'Each plan was fixed at the signal close: the entry reference is that close, then the stop, target and time stop. The next session decides at its official open: filled there, or skipped when the open is through the stop, beyond the target, or leaves too little reward for the risk. The result follows the plan on daily bars from that open. Rejected plans are followed too: their results are the evidence the odds are learned from.'),
      d.plans.length ? plansTable(d.plans) : h('p', { class: 'muted pad', text: 'No playbook triggered after this close.' })));
    el.append(section('Setups', d.setups.length,
      pulseInfo('pl-i-setups', 'Setups', 'Not triggered yet. Each line is the close that would trigger it.'),
      d.setups.length ? setupsTable(d.setups) : h('p', { class: 'muted pad', text: 'No setups after this close.' })));
    if (d.vetoed.length) el.append(h('details', { class: 'card pl-sec pl-vetoed' }, h('summary', {}, h('h2', { text: 'Vetoed' }), h('span', { class: 'pl-n', text: num(d.vetoed.length) })), vetoedTable(d.vetoed)));
  }
  el.append(section('Track record', d.track.length,
    pulseInfo('pl-i-track', 'Track record', 'One row per session with a strategy run: its triggered plans and how they have played out so far. Mean R is over finished plans only (target, stop or time stop), gross of costs. Click a row to open that session.'),
    d.track.length ? trackTable(d.track, date) : h('p', { class: 'muted pad', text: 'No strategy runs stored yet.' })));
  el.append(rulesBlock(d.rules));
}
