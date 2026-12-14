/**
 * Forward Atlas: keeps an open, visible Atlas tab in step with the published map.
 *
 * It has no timer and no connection of its own. The dashboard's existing feed-status request (app.js, every 15 s,
 * one memory read on the server) now carries the Atlas status too, and hands it to `status()`:
 *   not ready (waiting, pending, stale, failed, disabled): the shown map is dropped at once and the reason shown
 *   ready with a map not yet loaded (first map, or a replacement): the map is fetched at once, once per published map
 *   ready and loaded: nothing
 * One map request at most is in flight. A status that arrives while it is in flight is kept, never dropped, and the
 * same flight acts on it as soon as the request settles. A completed request is shown only if it is the map the
 * latest status names: a map that a newer status has superseded (disabled, pending or another map) is discarded,
 * and so is a refusal that a newer status has overtaken.
 * A shown map is withdrawn the moment a status no longer names it, before any request: a not-ready status shows its
 * reason, and a ready status for another map shows that a newer map is loading (state 'ready'). So a request that
 * hangs, or answers with the wrong map, never leaves the old map on screen as current. If the tries for the newer
 * map run out on wrong answers, a final error says so. An unchanged ready status changes nothing on screen.
 * A failed map fetch is retried on later status ticks only, at most MAX_TRIES times for the same published map.
 * Entering the tab, or making it visible again, acts on the last status seen; with none yet it fetches the map once
 * (a refused map carries its status, so that one request answers both).
 * status() is called only after a successful feed-status reply. A reply that carries no valid Atlas status (no
 * object, no state, or a ready state that names no map), as from a server rolled back to a version without the
 * Atlas service, counts as the status 'unavailable': the shown map and any request in flight are withdrawn, the
 * reason is shown, and the next valid status recovers. Entry before the first reply still fetches the map once.
 */
export const MAX_TRIES = 3;

// A publication id, when the server gives one (the offline-view proof does; the live map does not yet), is part of
// the key, so two publications with the same code, source and clock are still told apart. Without one the key is
// exactly as before.
const withId = (parts, id) => (id === undefined || id === null ? parts : [...parts, 'p' + id]).join('|');
export const statusKey = st => (st && st.state === 'ready' ? withId([st.model_version, st.source_fingerprint, st.published_at], st.publication_id) : null);
/** The status a successful feed reply stands for: its own when valid, else 'unavailable' (fail closed). */
export const UNAVAILABLE = Object.freeze({ state: 'unavailable', detail: 'The server did not report the Atlas map\'s status. It may be running a version without the Atlas service, for example after a rollback.' });
const isText = v => typeof v === 'string' && v !== '';
export function validStatus(st) {
  if (!st || typeof st !== 'object' || Array.isArray(st) || !isText(st.state)) return UNAVAILABLE;
  if (st.state === 'ready' && !(isText(st.model_version) && isText(st.source_fingerprint) && isText(st.published_at))) return UNAVAILABLE;
  return st;
}
export const mapKey = P => withId([P?.model?.version, P?.source?.fingerprint, P?.published_at], P?.publication?.id);

/**
 * getMap() -> payload (throws {status: 503, data} when refused);
 * show({kind: 'map', map} | {kind: 'notReady', status} | {kind: 'error', error, final}); active() -> visible Atlas tab.
 */
export function createFollower({ getMap, show, active }) {
  let last = null, seen = false, loaded = null, shownNotReady = null, busy = null, tries = 0, triedKey, requests = 0;
  let version = 0, discarded = 0;                  // version counts statuses received; it marks a superseded request

  function notReady(st) {
    loaded = null;
    const k = JSON.stringify([st?.state, st?.detail, st?.retry, st?.last_good?.published_at]);
    if (k !== shownNotReady) { shownNotReady = k; show({ kind: 'notReady', status: st }); }
  }

  async function fetchMap(want) {
    if (want !== triedKey) { triedKey = want; tries = 0; }
    if (tries >= MAX_TRIES) return;
    tries++; requests++;
    const asked = version;
    let P;
    try {
      P = await getMap();
    } catch (e) {
      if (version !== asked) { discarded++; return; }          // a newer status decides, not this answer
      if (e && e.status === 503) { last = validStatus(e.data?.atlas); seen = true; notReady(last); }
      else show({ kind: 'error', error: e, final: tries >= MAX_TRIES });
      return;
    }
    if (seen && mapKey(P) !== statusKey(last)) {                         // not the map the latest status names
      discarded++;
      if (version === asked && tries >= MAX_TRIES) show({ kind: 'error', error: new Error('the server answered with a different map than the published one'), final: true });
      return;
    }
    loaded = mapKey(P); shownNotReady = null; tries = 0;
    show({ kind: 'map', map: P });
  }

  /** Withdraw a shown map that the latest status no longer names; runs on every status, even while a request hangs. */
  function invalidate() {
    if (!seen) return;
    const key = statusKey(last);
    if (key === null) { if (loaded !== null || active()) notReady(last); }
    else if (loaded !== null && key !== loaded) notReady(last);         // superseded: a newer map is published
  }

  async function once() {
    if (!seen) return fetchMap(null);
    const key = statusKey(last);
    if (key === null) return notReady(last);
    if (key !== loaded) return fetchMap(key);
    return undefined;
  }

  function reconcile() {
    invalidate();
    if (!active()) return Promise.resolve();
    if (busy) return busy;                       // the flight in progress re-reads the latest status before it ends
    const run = (async () => {
      for (;;) {
        const v = version;
        await once();
        if (version === v || !active()) return;  // nothing newer arrived while it ran
      }
    })();
    busy = run.finally(() => { busy = null; });   // set after the run starts, cleared only when it settles
    return busy;
  }

  return {
    /** A status from a successful shared feed tick (on any tab); acted on only while the Atlas tab is visible. */
    status(st) { last = validStatus(st); seen = true; version++; return reconcile(); },
    /** Tab entered or made visible again: a fresh visit gets fresh tries. */
    enter() { triedKey = undefined; return reconcile(); },
    get loaded() { return loaded; },
    get requests() { return requests; },
    get discarded() { return discarded; },
  };
}
