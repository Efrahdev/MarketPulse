/**
 * Forward Atlas: keeps an open, visible Atlas tab in step with the published map (pure; no DOM, no fetch of its own).
 *
 * It asks only for the small status (memory read on the server), and only while the tab is visible:
 *   not ready (waiting, pending, stale, failed, disabled): the old map is dropped and the reason shown; checks again
 *     after 5, 10, 20, 40, then every 60 s
 *   ready with a map not yet loaded (first map, or a replacement): fetches the map once
 *   ready and loaded: checks every 60 s for a replacement
 * A network error keeps whatever is shown, labelled by the caller, and backs off the same way.
 */
export const BACKOFF = [5, 10, 20, 40, 60];
export const READY_EVERY = 60;

export const statusKey = st => (st && st.state === 'ready' ? [st.model_version, st.source_fingerprint, st.published_at].join('|') : null);
export const mapKey = P => [P?.model?.version, P?.source?.fingerprint, P?.published_at].join('|');

/**
 * getStatus() -> status object; getMap() -> payload (throws {status: 503, data} when refused);
 * show({kind: 'map', map} | {kind: 'notReady', status} | {kind: 'error', error}); active() -> visible Atlas tab;
 * setTimer(fn, ms) / clearTimer(id).
 */
export function createPoller({ getStatus, getMap, show, active, setTimer, clearTimer }) {
  let timer = null, fails = 0, loaded = null, busy = false, again = false;
  const backoff = () => BACKOFF[Math.min(fails++, BACKOFF.length - 1)];
  const notReady = st => { loaded = null; show({ kind: 'notReady', status: st }); return backoff(); };

  async function check() {
    timer = null;
    if (!active()) return;
    if (busy) { again = true; return; }
    busy = true;
    let delay;
    try {
      const st = await getStatus();
      const key = statusKey(st);
      if (key === null) delay = notReady(st);
      else if (key === loaded) { fails = 0; delay = READY_EVERY; }
      else {
        try {
          const P = await getMap(), mk = mapKey(P);
          loaded = mk; fails = 0;
          show({ kind: 'map', map: P });
          delay = mk === key ? READY_EVERY : BACKOFF[0];      // replaced between the two reads: look again soon
        } catch (e) {
          if (e && e.status === 503) delay = notReady(e.data?.atlas);
          else { show({ kind: 'error', error: e }); delay = backoff(); }
        }
      }
    } catch (e) {
      show({ kind: 'error', error: e }); delay = backoff();
    } finally { busy = false; }
    if (again) { again = false; delay = 0; }
    if (active()) timer = setTimer(check, delay * 1000);
  }

  return {
    /** Check now (tab shown or made visible); one timer at a time. */
    start() { if (timer !== null) { clearTimer(timer); timer = null; } return check(); },
    stop() { if (timer !== null) { clearTimer(timer); timer = null; } },
    get loaded() { return loaded; },
    get pending() { return timer !== null; },
  };
}
