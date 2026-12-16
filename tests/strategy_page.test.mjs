// Strategy tab (16 Dec 2026, owner): the nightly strategy's plans for the session in the date menu (plans.js, /api/plans).
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.location = { hash: '' };
const dir = new URL('../src/market_pulse/web/static/legacy/js/', import.meta.url);
const js = (f) => readFileSync(new URL(f, dir), 'utf8');
const { parseHash } = await import(new URL('links.js', dir));
const { tabOf, TABS, NAV_TABS, OWN_DATA_TABS, TAB_LABEL } = await import(new URL('core.js', dir));

test('Strategy is a navigation tab that draws without a scan, and old strategy links land on it', () => {
  assert.ok(TABS.includes('plans') && NAV_TABS.includes('plans') && OWN_DATA_TABS.includes('plans'));
  assert.equal(TAB_LABEL.plans, 'Strategy');
  assert.equal(tabOf('strategy'), 'plans');
  assert.equal(parseHash('#strategy').tab, 'plans');
  const r = parseHash('#plans?day=live%7C2026-12-09');
  assert.equal(r.tab, 'plans');
  assert.equal(r.q.get('day'), 'live|2026-12-09');
});

test('app.js mounts the Strategy view and hides the scan rail on it', () => {
  const app = js('app.js');
  assert.match(app, /import \{ renderPlans \} from '\.\/plans\.js';/);
  assert.match(app, /plans: renderPlans/);
  assert.match(app, /state\.tab === 'plans'\);/);
});

test('the page reads the session in the date menu and asks /api/plans for that date only', () => {
  const src = js('plans.js');
  // the picked day is read at once (state.requestedDay), not after that day's dashboard board has loaded
  assert.match(src, /String\(state\.requestedDay \|\| state\.dayKey \|\| ''\)\.split\('\|'\)\[1\]/);
  // no execution record yet says why, never "not in"
  assert.match(src, /Awaits next nightly run/);
  assert.doesNotMatch(src, /Next session not in/);
  // a target on the wrong side is shown as such, never as a plan to follow
  assert.match(src, /wrong_side_target/);
  assert.match(src, /'\/api\/plans\?date=' \+ encodeURIComponent\(date\)/);
  // a session without a run says so; nothing here borrows another night's plans
  assert.match(src, /No strategy run for /);
  assert.doesNotMatch(src, /strategy_latest|\/api\/strategy|\/api\/eod/);
  // nothing is computed on the page: no odds, R or size arithmetic
  assert.doesNotMatch(src, /\bentry\s*-\s*k\.stop|\(k\.target1\s*-|Math\.floor\(/);
});

test('picking a day or following a link on Strategy draws the page before the day board loads', () => {
  const app = js('app.js');
  assert.match(app, /if \(state\.tab === 'plans'\) render\(\);/);
  assert.match(app, /route\.tab === 'plans'[\s\S]{0,200}state\.requestedDay = key; render\(\);/);
});

test('index.html loads the module and its style sheet before the type system', () => {
  const html = readFileSync(new URL('../index.html', dir), 'utf8');
  assert.match(html, /modulepreload" href="\/static\/js\/plans\.js"/);
  assert.ok(html.indexOf('/static/plans.css') > 0 && html.indexOf('/static/plans.css') < html.indexOf('/static/type.css'));
});
