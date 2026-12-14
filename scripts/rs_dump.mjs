// The Relative Strength chart's own arithmetic (rs-model.js, the file the browser runs) on two saved replies, as JSON.
// Used by scripts/rs_check.py to compare the chart with an independent Python join on real data.
//   node scripts/rs_dump.mjs <atlas.json> <workspace.json>
import { readFileSync } from 'node:fs';

const M = await import(new URL('../src/market_pulse/web/static/legacy/js/rs-model.js', import.meta.url));
const [atlasPath, wsPath] = process.argv.slice(2);
const P = JSON.parse(readFileSync(atlasPath, 'utf8')), R = JSON.parse(readFileSync(wsPath, 'utf8'));
const g = M.gate({ atlas: { kind: 'map', map: P }, picked: null, ws: { data: R } });
const out = { gate: g.state, text: g.text || null, url: g.url || null };
if (g.state === 'ready') {
  const m = M.build(P, R);
  out.session = m.session; out.reference = m.reference; out.evidence = m.evidence;
  out.layers = {};
  for (const scope of ['sectors', 'stocks']) for (const hz of [5, 20]) {
    const L = M.layer(m, scope, hz);
    out.layers[`${scope}:${hz}`] = { total: L.total, excluded: L.excluded, xHalf: L.xHalf, yHalf: L.yHalf, beyond: L.beyond,
      points: Object.fromEntries(L.points.map((p) => [p.id, [p.X, p.Y]])) };
  }
}
process.stdout.write(JSON.stringify(out));
