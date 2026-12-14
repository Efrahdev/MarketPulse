// Relative Strength: which two replies the chart may pair, and when to ask for them. No timer of its own.
//
// The Atlas map itself is followed by atlas-poll.js (the dashboard's existing /api/version tick). For the map in hand
// this controller asks two small questions, and only on these events:
//   a new map is shown (or withdrawn)      -> the Atlas status (which daily snapshot the map was built for), then
//                                            the prepared workspace for that freeze (clock=daily, prepared=1)
//   the existing status tick              -> only while the pair is not yet settled (status not ready, workspace
//                                            not prepared, a network failure); a settled pair asks nothing
//   the existing Rotation stream event    -> when the daily snapshot it names is not the one bound, the pair is
//                                            withdrawn at once (superseded) and asked again
// The newest daily snapshot the stream announced is kept as a constraint of its own (`latest`): until a status and a
// workspace for that snapshot arrive, an older pair, however consistent with itself, is not shown again.
// A stream report with no published daily snapshot (a restarted engine that has not published yet) withdraws the chart
// at once and asks nothing until the stream names a valid snapshot; a repeat of an announcement already in hand never
// discards the question in flight (it is asked once more after it), so repeats cannot slow recovery.
// One question at a time (single flight). An answer to a question asked before the latest event is discarded, so a
// delayed reply can never pair with newer evidence. A contract fault (final) is not asked again until the map or the
// daily snapshot changes. Intraday publications never touch the bound pair.
import { STATUS_URL, checkStatus, freezeOf, workspaceUrl } from './rs-model.js';

const NONE = 'none';   // the stream reported no published daily snapshot

export function createEvidence({ fetchJson, onChange = () => {} }) {
  let map = null, status = null, ws = null, superseded = null, bound = null, final = false, latest = null;
  let seq = 0, busy = false, again = false;
  const stats = { status: 0, workspace: 0, discarded: 0, superseded: 0 };

  // Settled: a status and a workspace are in hand and name the same daily snapshot. A pair whose snapshots differ is a
  // moment between two publications (the map is retargeted, or Rotation moved first), so the next tick asks again; any
  // other workspace fault is the server's contract and is not asked again until the map or the daily snapshot changes.
  const settled = () => !!(map && !superseded && status?.data && ws?.data && ws.data?.meta?.snapshot_id === bound && !stale(bound));
  // older than the newest daily snapshot the stream announced (no constraint before the first announcement)
  const stale = (id) => latest !== null && id !== latest;
  const WITHDRAWN = 'The daily Rotation data changed after this chart was drawn. It is withdrawn until the Atlas map for the new data is published and both agree.';
  const UNPUBLISHED = 'The Rotation engine reports no published daily data (it has restarted or not published yet). The chart is withdrawn until it publishes and the Atlas map for that data agrees.';
  function reset() { status = null; ws = null; bound = null; final = false; seq++; }

  async function resolve() {
    if (!map || latest === NONE) return;
    if (busy) { again = true; return; }
    busy = true; again = false;
    const s = seq, P = map;
    try {
      let st;
      stats.status++;
      try { st = { data: (await fetchJson(STATUS_URL))?.atlas }; } catch (e) { st = { error: e }; }
      if (s !== seq || P !== map) { stats.discarded++; return; }
      status = st; ws = null;
      const ok = st.data ? checkStatus(st.data, P) : { refused: true, final: false };
      if (ok.refused) { superseded = null; final = !!ok.final; onChange(); return; }
      // a status still naming an older daily snapshot than the stream announced: not paired, asked again on the tick
      if (stale(ok.target.daily_snapshot_id)) { superseded = WITHDRAWN; onChange(); return; }
      superseded = null;
      bound = ok.target.daily_snapshot_id;
      onChange();
      let w;
      stats.workspace++;
      try { w = { data: await fetchJson(workspaceUrl(freezeOf(P))) }; } catch (e) {
        w = e && e.status === 503 && e.data && e.data.prepared === false ? { pending: true } : { error: e };
      }
      if (s !== seq || P !== map) { stats.discarded++; return; }
      ws = w;
      if (w.data && stale(w.data?.meta?.snapshot_id)) superseded = WITHDRAWN;
      onChange();
    } finally {
      busy = false;
      if (again) resolve();
    }
  }

  return {
    /** The follower showed a map (or withdrew it: null). */
    setMap(P) {
      if (P === map) return;
      map = P || null; superseded = latest === NONE ? UNPUBLISHED : null; reset(); onChange();
      if (map) resolve();
    },
    /** The existing status tick (or the tab became visible): ask again only if the pair is not settled. */
    tick() {
      if (!map || latest === NONE || settled() || final || busy) return;
      reset(); resolve();
    },
    /** The existing Rotation stream: `clocks.daily.snapshot_id` is the daily evidence now published. */
    daily(clocks) {
      if (!clocks || typeof clocks !== 'object') return;   // not a stream report
      const raw = clocks.daily ? clocks.daily.snapshot_id : undefined;
      const id = Number.isSafeInteger(raw) && raw > 0 ? raw : NONE;
      if (id === latest) {
        // a repeat: nothing new to withdraw; an unsettled pair is asked once more, never by discarding the question
        // already in flight
        if (id === NONE || !map || settled() || final) return;
        if (busy) { again = true; return; }
        reset(); resolve(); return;
      }
      latest = id;   // remembered even with no map yet: it is what any later pair must name
      if (!map || id === bound) return;
      if (bound !== null) stats.superseded++;
      superseded = id === NONE ? UNPUBLISHED : bound !== null ? WITHDRAWN : null;
      reset(); onChange(); resolve();
    },
    view: () => ({ status, ws, superseded }),
    stats: () => ({ ...stats, bound, final, busy, latest }),
  };
}
