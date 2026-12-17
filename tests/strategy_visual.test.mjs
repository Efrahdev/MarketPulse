// Strategy tab look (17 Dec 2026, owner: "a classic, polished, modern design"): plans.css is presentation only,
// scoped to .view-plans, with both palettes in 6-digit hex and every text colour readable on the surfaces it sits on.
// plans.js keeps its values and formats; the layout adds labels for the phone cards and draws stored numbers only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const dir = new URL('../src/market_pulse/web/static/legacy/', import.meta.url);
const css = readFileSync(new URL('plans.css', dir), 'utf8');
const js = readFileSync(new URL('js/plans.js', dir), 'utf8');
const rules = css.replace(/\/\*[\s\S]*?\*\//g, '');
const block = (sel) => { const i = rules.indexOf(sel + ' {'); assert.ok(i >= 0, sel); return rules.slice(i, rules.indexOf('}', i)); };
const vars = (b) => Object.fromEntries([...b.matchAll(/(--[\w-]+):([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
const lum = (hx) => { const c = [1, 3, 5].map((i) => parseInt(hx.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
const PALETTES = ['.mp-light .view-plans', '.mp-dark .view-plans'];

test('every selector is scoped to the Strategy view', () => {
  const body = rules.replace(/@keyframes[^{]+\{(?:[^{}]*\{[^}]*\})*[^}]*\}/g, '');
  const sels = [...body.matchAll(/(^|[{}])\s*([^{}@]+?)\s*\{/g)].map((m) => m[2]).filter((s) => !/^(from|to|\d+%)$/.test(s));
  assert.ok(sels.length > 80, String(sels.length));
  const top = (s) => { const out = []; let d = 0, cur = ''; for (const ch of s) { if (ch === '(') d++; if (ch === ')') d--; if (ch === ',' && !d) { out.push(cur); cur = ''; } else cur += ch; } return [...out, cur]; };
  for (const s of sels) for (const part of top(s)) assert.match(part, /\.view-plans/, part);
});

test('both palettes are complete and in 6-digit hex', () => {
  const keys = ['--pl-panel', '--pl-head', '--pl-well', '--pl-hover', '--pl-rule', '--pl-rule2', '--pl-ink', '--pl-ink2', '--pl-mute', '--pl-faint',
    '--pl-up', '--pl-up-bg', '--pl-down', '--pl-down-bg', '--pl-amber', '--pl-amber-bg', '--pl-acc', '--pl-acc-bg', '--pl-acc-line'];
  for (const sel of PALETTES) {
    const p = vars(block(sel));
    for (const k of keys) assert.match(p[k] || '', /^#[0-9a-f]{6}$/, `${sel} ${k}`);
  }
});

test('text colours keep at least 4.5:1 on every surface, and tinted chips on their own tint', () => {
  for (const sel of PALETTES) {
    const p = vars(block(sel));
    for (const fg of ['--pl-ink', '--pl-ink2', '--pl-mute', '--pl-up', '--pl-down', '--pl-amber', '--pl-acc'])
      for (const bg of ['--pl-panel', '--pl-head', '--pl-well', '--pl-hover'])
        assert.ok(ratio(p[fg], p[bg]) >= 4.5, `${sel} ${fg} on ${bg}: ${ratio(p[fg], p[bg]).toFixed(2)}`);
    for (const [fg, bg] of [['--pl-up', '--pl-up-bg'], ['--pl-down', '--pl-down-bg'], ['--pl-amber', '--pl-amber-bg'], ['--pl-acc', '--pl-acc-bg'], ['--pl-ink', '--pl-acc-bg']])
      assert.ok(ratio(p[fg], p[bg]) >= 4.5, `${sel} ${fg} on ${bg}: ${ratio(p[fg], p[bg]).toFixed(2)}`);
  }
});

test('sizes come from the type scale: no new font sizes beyond the scale and the phone card label', () => {
  const sizes = [...rules.matchAll(/font:\s*[\w-]*\s*(\d+(?:\.\d+)?)px/g)].map((m) => Number(m[1]));
  assert.deepEqual([...new Set(sizes)].sort((a, b) => a - b), [10]);   // the uppercase side badge and phone labels
  assert.doesNotMatch(rules, /font-size:\s*\d/);
});

test('the layout labels every cell for the phone cards and keeps the page read-only', () => {
  assert.match(js, /const td = \(label, attrs, \.\.\.kids\) => h\('td', \{ 'data-l': label/);
  assert.match(rules, /content:attr\(data-l\)/);
  // the odds track places the stored p, p_low and p_high; nothing else is derived
  assert.match(js, /left: at\(k\.p_low\)/);
  assert.match(js, /left: at\(k\.p\)/);
  // the counts and the neighbouring runs are the server's own
  assert.match(js, /const c = d\.counts \|\| \{\};/);
  assert.match(js, /btn\(d\.earlier, 'prev'\), btn\(d\.later, 'next'\)/);
  // the detail opener says what it opens and whether it is open
  assert.match(js, /'aria-expanded': 'false', 'aria-controls': id/);
});

test('the values keep their formats: rupees with 2 decimals, signed R, odds with their range', () => {
  for (const s of [
    "const inr = (x, d = 2) =>", "const sR = (x) => (isNum(x) ? `${x > 0 ? '+' : x < 0 ? M : ''}${Math.abs(x).toFixed(2)}R` : '–');",
    "isNum(k.target2) ? `${inr(k.target1)} / ${inr(k.target2)}` : inr(k.target1)", "`${k.time_stop_sessions} d`", "num(k.rr, 2)",
    "`${pc(k.p_low)}–${pc(k.p_high)}`", "`Filled ${inr(e.entry)} · ${dshort(e.execution_date)}`", "`Skipped · ${e.reason || 'no reason recorded'}`",
  ]) assert.ok(js.includes(s), s);
});
