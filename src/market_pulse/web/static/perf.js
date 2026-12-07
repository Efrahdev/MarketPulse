"use strict";
// Market Pulse: build check and light browser timings (Phase 0 of the latency plan).
// 1. Every server reply carries X-Market-Pulse-Build. If it differs from the build this page was
//    served with, the server was restarted with new code: show a bar asking to reload.
// 2. Pages call window.mpPerf.note(name, ms, extra) for things only the browser can time
//    (bars drawn on screen, dashboard data fetched and parsed). Notes go to /api/perf/client
//    in small batches every 10 s, with long main-thread tasks (over 50 ms) counted alongside.
(() => {
  const pageBuild = document.querySelector('meta[name="mp-build"]')?.content || null;
  const nativeFetch = window.fetch.bind(window);
  const queue = [];
  let warned = false, longTasks = 0, longest = 0;

  function warn(build) {
    if (warned) return;
    warned = true;
    const bar = document.createElement("div");
    bar.setAttribute("role", "status");
    bar.style.cssText = "position:fixed;left:0;right:0;top:0;z-index:2147483647;display:flex;gap:12px;align-items:center;" +
      "justify-content:center;padding:8px 12px;background:#e4002b;color:#fff;font:600 14px/1.3 system-ui,sans-serif";
    const text = document.createElement("span");
    text.textContent = `Market Pulse was restarted with new code (build ${build}). Reload this page to use it.`;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Reload";
    button.style.cssText = "font:inherit;padding:4px 12px;border:0;border-radius:4px;background:#fff;color:#e4002b;cursor:pointer";
    button.addEventListener("click", () => location.reload());
    bar.append(text, button);
    document.body.append(bar);
  }

  window.fetch = async (...args) => {
    const response = await nativeFetch(...args);
    const build = response.headers.get("X-Market-Pulse-Build");
    if (pageBuild && build && build !== pageBuild) warn(build);
    return response;
  };

  try {
    new PerformanceObserver(list => {
      for (const entry of list.getEntries()) { longTasks += 1; longest = Math.max(longest, entry.duration); }
    }).observe({type: "longtask", buffered: true});
  } catch { /* Long-task timing is not available in every browser. */ }

  function note(n, ms, extra = {}) {
    if (!Number.isFinite(ms) || queue.length >= 200) return;
    queue.push({n, ms: Math.round(ms * 100) / 100, page: location.pathname, ...extra});
  }
  function flush() {
    if (longTasks) { note("long-tasks", longest, {count: longTasks}); longTasks = 0; longest = 0; }
    if (!queue.length) return;
    const body = JSON.stringify(queue.splice(0, queue.length));
    nativeFetch("/api/perf/client", {method: "POST", headers: {"Content-Type": "application/json"}, body, keepalive: true})
      .catch(() => {});
  }
  setInterval(flush, 10000);
  addEventListener("pagehide", flush);
  window.mpPerf = {note, build: pageBuild};
})();
