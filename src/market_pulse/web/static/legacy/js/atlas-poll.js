/**
 * Forward Atlas: keeps an open, visible Atlas tab in step with the published map.
 *
 * It has no timer and no connection of its own. The dashboard's existing feed-status request (app.js, every 15 s,
 * one memory read on the server) now carries the Atlas status too, and hands it to `status()`:
 *   not ready (waiting, pending, stale, failed, disabled): the shown map is dropped at once and the reason shown
 *   ready with a map not yet loaded (first map, or a replacement): the map is fetched at once, once per published map
 *   ready and loaded: nothing
 * A failed map fetch is retried on later status ticks only, at most MAX_TRIES times for the same published map.
 * Entering the tab, or making it visible again, acts on the last status seen; with none yet it fetches the map once
 * (a refused map carries its status, so that one request answers both).
 */
export const MAX_TRIES = 3;

export const statusKey = st => (st && st.state === 'ready' ? [st.model_version, st.source_fingerprint, st.published_at].join('|') : null);
export const mapKey = P => [P?.model?.version, P?.source?.fingerprint, P?.published_at].join('|');

/**
 * getMap() -> payload (throws {status: 503, data} when refused);
 * show({kind: 'map', map} | {kind: 'notReady', status} | {kind: 'error', error, final}); active() -> visible Atlas tab.
 */
export function createFollower({ getMap, show, active }) {
  let last = null, seen = false, loaded = null, shownNotReady = null, busy = null, tries = 0, triedKey, requests = 0;

  function notReady(st) {
    loaded = null;
    const k = JSON.stringify([st?.state, st?.detail, st?.retry, st?.last_good?.published_at]);
    if (k !== shownNotReady) { shownNotReady = k; show({ kind: 'notReady', status: st }); }
  }

  async function fetchMap(want) {
    if (want !== triedKey) { triedKey = want; tries = 0; }
    if (tries >= MAX_TRIES) return;
    tries++; requests++;
    try {
      const P = await getMap();
      loaded = mapKey(P); shownNotReady = null; tries = 0;
      show({ kind: 'map', map: P });
    } catch (e) {
      if (e && e.status === 503) { last = e.data?.atlas || null; seen = true; notReady(last); }
      else show({ kind: 'error', error: e, final: tries >= MAX_TRIES });
    }
  }

  function reconcile() {
    if (!active()) return Promise.resolve();
    if (busy) return busy;
    const run = (async () => {
      if (!seen) return fetchMap(null);
      const key = statusKey(last);
      if (key === null) return notReady(last);
      if (key !== loaded) return fetchMap(key);
      return undefined;
    })();
    busy = run.finally(() => { busy = null; });   // set after the run starts, cleared only when it settles
    return busy;
  }

  return {
    /** A status from the shared feed tick (on any tab); acted on only while the Atlas tab is visible. */
    status(st) { if (st && typeof st === 'object') { last = st; seen = true; } return reconcile(); },
    /** Tab entered or made visible again: a fresh visit gets fresh tries. */
    enter() { triedKey = undefined; return reconcile(); },
    get loaded() { return loaded; },
    get requests() { return requests; },
  };
}
