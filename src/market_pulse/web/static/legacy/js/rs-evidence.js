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
// One question at a time (single flight). An answer to a question asked before the latest event is discarded, so a
// delayed reply can never pair with newer evidence. A contract fault (final) is not asked again until the map or the
// daily snapshot changes. Intraday publications never touch the bound pair.
import { STATUS_URL, checkStatus, freezeOf, workspaceUrl } from './rs-model.js';

export function createEvidence({ fetchJson, onChange = () => {} }) {
  let map = null, status = null, ws = null, superseded = null, bound = null, final = false;
  let seq = 0, busy = false, again = false;
  const stats = { status: 0, workspace: 0, discarded: 0, superseded: 0 };

  // Settled: a status and a workspace are in hand and name the same daily snapshot. A pair whose snapshots differ is a
  // moment between two publications (the map is retargeted, or Rotation moved first), so the next tick asks again; any
  // other workspace fault is the server's contract and is not asked again until the map or the daily snapshot changes.
  const settled = () => !!(map && !superseded && status?.data && ws?.data && ws.data?.meta?.snapshot_id === bound);
  function reset() { status = null; ws = null; bound = null; final = false; seq++; }

  async function resolve() {
    if (!map) return;
    if (busy) { again = true; return; }
    busy = true; again = false;
    const s = seq, P = map;
    try {
      let st;
      stats.status++;
      try { st = { data: (await fetchJson(STATUS_URL))?.atlas }; } catch (e) { st = { error: e }; }
      if (s !== seq || P !== map) { stats.discarded++; return; }
      status = st; ws = null; superseded = null;
      const ok = st.data ? checkStatus(st.data, P) : { refused: true, final: false };
      if (ok.refused) { final = !!ok.final; onChange(); return; }
      bound = ok.target.daily_snapshot_id;
      onChange();
      let w;
      stats.workspace++;
      try { w = { data: await fetchJson(workspaceUrl(freezeOf(P))) }; } catch (e) {
        w = e && e.status === 503 && e.data && e.data.prepared === false ? { pending: true } : { error: e };
      }
      if (s !== seq || P !== map) { stats.discarded++; return; }
      ws = w;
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
      map = P || null; superseded = null; reset(); onChange();
      if (map) resolve();
    },
    /** The existing status tick (or the tab became visible): ask again only if the pair is not settled. */
    tick() {
      if (!map || settled() || final || busy) return;
      reset(); resolve();
    },
    /** The existing Rotation stream: `clocks.daily.snapshot_id` is the daily evidence now published. */
    daily(clocks) {
      const id = clocks && clocks.daily ? clocks.daily.snapshot_id : undefined;
      if (!map || id === undefined || id === bound) return;
      if (bound !== null) {
        stats.superseded++;
        superseded = 'The daily Rotation data changed after this chart was drawn. It is withdrawn until the Atlas map for the new data is published and both agree.';
      }
      reset(); onChange(); resolve();
    },
    view: () => ({ status, ws, superseded }),
    stats: () => ({ ...stats, bound, final, busy }),
  };
}
