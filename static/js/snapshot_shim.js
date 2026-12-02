// Market Pulse, read-only snapshot (GitHub Pages). 2 Dec 2026.
// The local app asks its Python server (/api/...). This copy has no server: snapshot_export.py saved the server's
// own answers as files under snap/, and this shim answers core.js's api() calls from those files. Every number is
// the local server's answer byte for byte; nothing is computed here. Anything that writes (add a scan, take a trade,
// run the pipeline) is refused with a plain message.
(function () {
  'use strict';
  const BASE = new URL('snap/', document.baseURI).href;
  const VERSION_EVERY_MS = 30000;          // the app polls every 5 s; the snapshot only changes every few minutes
  let idx = null, idxAt = 0, idxP = null;  // snap/version.json: build id, time, file list, stock shards
  const memo = new Map();                  // url -> Promise(parsed JSON), per build

  async function getIndex(force) {
    if (idx && !force && Date.now() - idxAt < VERSION_EVERY_MS) return idx;
    if (!idxP) {
      idxP = fetch(BASE + 'version.json?t=' + Date.now(), { cache: 'no-store' })
        .then((r) => { if (!r.ok) throw new Error(`snapshot index ${r.status}`); return r.json(); })
        .then((j) => { if (!idx || idx.build !== j.build) memo.clear(); idx = j; idxAt = Date.now(); badge(); return j; })
        .finally(() => { idxP = null; });
    }
    try { return await idxP; } catch (e) { if (idx) return idx; throw e; }
  }

  async function gz(name) {
    const ix = await getIndex(false);
    const url = BASE + name + '?b=' + ix.build;     // the build id makes the CDN serve the newest copy
    if (!memo.has(url)) {
      memo.set(url, (async () => {
        const r = await fetch(url);
        if (r.status === 404) throw notIn();
        if (!r.ok) throw new Error(`snapshot file ${name}: ${r.status}`);
        const text = await new Response(r.body.pipeThrough(new DecompressionStream('gzip'))).text();
        return JSON.parse(text);
      })().catch((e) => { memo.delete(url); throw e; }));
    }
    return memo.get(url);
  }

  const notIn = () => new Error('Not in this snapshot. The web copy holds the newest trading day in full; open the local app for older days.');
  const readOnly = () => new Error('Read-only web copy: this needs the local app on the laptop.');
  const safe = (s) => String(s || '').replace(/[^A-Za-z0-9_.&-]/g, '_');

  async function stock(sym, date, part) {
    const ix = await getIndex(false), S = String(sym || '').toUpperCase();
    if (date && date !== ix.stock_date) throw notIn();
    const shard = ix.stock_shard[S];
    if (shard === undefined) throw notIn();
    const all = await gz(`stocks_${shard}.json.gz`);
    const x = all[S] && all[S][part];
    if (x === undefined) throw notIn();
    if (x && x.__error) { const e = new Error(x.__error); e.status = x.__status; throw e; }
    return x;
  }

  async function api(path, body) {
    if (body) throw readOnly();
    const u = new URL(path, 'http://x'), q = Object.fromEntries(u.searchParams), p = u.pathname;
    switch (p) {
      case '/api/version': { const ix = await getIndex(false); return { version: ix.version }; }
      case '/api/meta': return gz('meta.json.gz');
      case '/api/day': return gz(`day_${safe(q.dataset || 'live')}_${safe(q.date)}.json.gz`);
      case '/api/momentum': return q.sym ? stock(q.sym, q.date, 'momentum') : gz(`momentum_${safe(q.date)}.json.gz`);
      case '/api/scan': return gz(`scan_${safe(q.date)}.json.gz`);
      case '/api/symbols': return gz('symbols.json.gz');
      case '/api/last90': if (q.date) throw notIn(); return gz('last90.json.gz');
      case '/api/strategy': return gz('strategy.json.gz');
      case '/api/setup': return gz('setup.json.gz');
      case '/api/pipeline/status': return gz('pipeline_status.json.gz');
      case '/api/card': return stock(q.sym, '', 'card');
      case '/api/daily': return stock(q.sym, q.date, 'daily');
      case '/api/oic': return stock(q.sym, q.date, 'oic');
      case '/api/oic_daily': return stock(q.sym, q.date, 'oic_daily');
      default: throw notIn();
    }
  }

  // ---- the "last updated" badge, bottom right, always on screen
  function badge() {
    if (!idx || !document.body) return;
    let el = document.getElementById('mpSnapBadge');
    if (!el) {
      el = document.createElement('div');
      el.id = 'mpSnapBadge';
      el.setAttribute('role', 'status');
      el.style.cssText = 'position:fixed;right:10px;bottom:10px;z-index:9999;padding:5px 10px;border-radius:8px;' +
        'font:600 12px/1.3 Inter,system-ui,sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.35);pointer-events:none';
      document.body.appendChild(el);
    }
    const ageMin = Math.max(0, Math.round((Date.now() - Date.parse(idx.built_at_utc)) / 60000));
    const old = ageMin > 20;
    el.style.background = old ? '#7a2e00' : '#12324a';
    el.style.color = '#fff';
    el.textContent = `Read-only web copy · updated ${idx.built_at_ist} IST (${ageMin} min ago) · newest scan ${idx.newest_scan || '–'}`;
  }
  setInterval(badge, 30000);
  document.addEventListener('DOMContentLoaded', badge);

  window.MP_SNAPSHOT = { api };
})();
