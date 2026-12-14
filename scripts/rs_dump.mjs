// The Relative Strength chart's own arithmetic (rs-model.js, the file the browser runs) on saved replies, as JSON.
// Used by scripts/rs_check.py to compare the chart with an independent Python join on real data, and to run the
// chart's own gate on deliberately altered copies of those replies (the fail-closed probes).
//   node scripts/rs_dump.mjs <atlas.json> <status.json> <workspace.json>
// status.json is the `atlas` object of GET /api/rotation/atlas/status.
import { readFileSync } from 'node:fs';

const M = await import(new URL('../src/market_pulse/web/static/legacy/js/rs-model.js', import.meta.url));
const [atlasPath, statusPath, wsPath] = process.argv.slice(2);
const read = (p) => JSON.parse(readFileSync(p, 'utf8'));
const P = read(atlasPath), S = read(statusPath), R = read(wsPath);
const g = M.gate({ atlas: { kind: 'map', map: P }, picked: null, ev: { status: { data: S }, ws: { data: R } } });
const out = { gate: g.state, text: g.text || null, url: M.workspaceUrl(M.freezeOf(P)), key: g.key || null };
if (g.state === 'ready') {
  const m = M.build(P, R);
  out.session = m.session; out.reference = m.reference; out.evidence = m.evidence; out.snapshot = m.rotation.snapshot;
  out.why = Object.fromEntries([...m.sectors, ...m.stocks].map((r) => [r.kind + ':' + r.id, r.why]));
  out.layers = {};
  for (const scope of ['sectors', 'stocks']) for (const hz of [5, 20]) {
    const L = M.layer(m, scope, hz);
    out.layers[`${scope}:${hz}`] = { total: L.total, excluded: L.excluded, xHalf: L.xHalf, yHalf: L.yHalf, beyond: L.beyond,
      points: Object.fromEntries(L.points.map((p) => [p.id, [p.X, p.Y]])) };
  }
}
process.stdout.write(JSON.stringify(out));
