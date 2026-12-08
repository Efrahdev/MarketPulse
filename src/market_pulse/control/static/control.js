"use strict";
// Market Pulse Control Centre page. Polls /api/state every 2 s (1 s while a start or stop runs) and shows,
// for every part, process health and data health separately. All text is set with textContent.

const CARDS = [
  { id: "auth", title: "Zerodha Authentication", sub: "Connect your trading account",
    buttons: [{ key: "authenticate", label: "Authenticate", kind: "primary", run: () => openAuth() }] },
  { id: "collector", title: "Live WebSocket Collector", sub: "Receive live prices, volume and OI",
    buttons: [{ key: "start", label: "Start", kind: "primary", action: "collector_start" },
              { key: "stop", label: "Stop", action: "collector_stop",
                confirm: ["Stop the live collector?", "It saves every minute it holds first. Kite history refills anything missed later."] }] },
  { id: "history", title: "Historical Data API", sub: "Detect and download missing candles",
    buttons: [{ key: "sync", label: "Sync", kind: "primary", action: "history_sync" },
              { key: "stop", label: "Stop", action: "history_stop" }] },
  { id: "nse", title: "NSE Data Pipeline", sub: "Update delivery, OI and exchange reports",
    buttons: [{ key: "update", label: "Update", kind: "primary", action: "nse_update" }] },
  { id: "engine", title: "Market Intelligence Engine", sub: "Calculate momentum and analytics",
    buttons: [{ key: "run", label: "Run now", kind: "primary", action: "engine_run" }] },
  { id: "server", title: "Dashboard Server", sub: "Serve charts and dashboards",
    buttons: [{ key: "start", label: "Start", kind: "primary", action: "server_start" },
              { key: "open", label: "Open", link: "http://127.0.0.1:8766/" }] },
];
const PROCESS_WORDS = { running: "Running", starting: "Starting", waiting: "Waiting", idle: "Idle", stopped: "Stopped",
  error: "Error", not_installed: "Not installed", unknown: "Unknown" };
const DATA_WORDS = { ok: "Healthy", warn: "Attention", error: "Problem", na: "Not expected now", unknown: "Not checked" };
const PHASES = { open: "Market open", closed: "Market closed", pre_open: "Pre-open", before_open: "Before open",
  weekend: "Weekend", holiday: "NSE holiday" };

let state = null;
let nodes = {};
let polling = null;
let autoAuthShown = false;
let integrityTimer = null;

// ---- helpers -------------------------------------------------------------------------------------
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}
function $(id) { return document.getElementById(id); }
function serverNow() { return state ? new Date(state.now_ist) : new Date(); }
function ago(iso) {
  if (!iso) return "never";
  const seconds = Math.max(0, (serverNow() - new Date(iso)) / 1000);
  if (seconds < 60) return `${Math.round(seconds)} s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ${Math.floor(seconds % 3600 / 60)} min ago`;
  return `${Math.floor(seconds / 86400)} d ago`;
}
function secondsText(s) {
  if (s === null || s === undefined) return "—";
  s = Math.round(s);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min`;
}
function clockText(iso, withDay) {
  if (!iso) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(iso);
  if (!match) return iso;
  const time = `${match[4]}:${match[5]}${match[6] ? ":" + match[6] : ""}`;
  if (!withDay) return time;
  const day = new Date(`${match[1]}-${match[2]}-${match[3]}T12:00:00`);
  return day.toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short" }) + " " + time;
}
function sameDay(iso) { return iso && state && iso.slice(0, 10) === state.now_ist.slice(0, 10); }
function stamp(iso) { return iso ? `${clockText(iso, !sameDay(iso))} (${ago(iso)})` : "—"; }
function toast(text, isError) {
  const node = el("div", "toast" + (isError ? " error" : ""), text);
  document.body.appendChild(node);
  setTimeout(() => node.remove(), isError ? 9000 : 5000);
}
async function post(action, body) {
  const response = await fetch(`/api/action/${action}`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}) });
  let payload = {};
  try { payload = await response.json(); } catch (_) { /* empty reply */ }
  if (!response.ok) throw new Error(payload.error || `Request failed (HTTP ${response.status})`);
  return payload;
}
function confirmBox(title, text, yes) {
  return new Promise(resolve => {
    const dialog = $("confirm-dialog");
    $("confirm-title").textContent = title;
    $("confirm-text").textContent = text;
    $("confirm-yes").textContent = yes || "Confirm";
    dialog.onclose = () => resolve(dialog.returnValue === "yes");
    dialog.showModal();
  });
}

// ---- cards ---------------------------------------------------------------------------------------
function buildCards() {
  const grid = $("cards");
  for (const spec of CARDS) {
    const card = el("article", "card idle");
    const head = el("div", "card-head");
    const titles = el("div");
    titles.append(el("div", "card-title", spec.title), el("div", "card-sub", spec.sub));
    const actions = el("div", "card-actions");
    const buttons = {};
    for (const b of spec.buttons) {
      let node;
      if (b.link) {
        node = el("a", "btn btn-small btn-secondary", b.label);
        node.href = b.link; node.target = "_blank"; node.rel = "noopener";
      } else {
        node = el("button", "btn btn-small" + (b.kind === "primary" ? " btn-primary" : ""), b.label);
        node.type = "button";
        node.addEventListener("click", () => cardAction(spec, b, node));
      }
      buttons[b.key] = node;
      actions.append(node);
    }
    head.append(titles, actions);

    const healthBox = el("div", "health");
    const proc = el("div", "hbox"), data = el("div", "hbox");
    const pk = el("div", "k"), pdot = el("span", "sdot"), pv = el("div", "v");
    pk.append(pdot, el("span", null, "Process"));
    proc.append(pk, pv);
    const dk = el("div", "k"), ddot = el("span", "sdot"), dv = el("div", "v");
    dk.append(ddot, el("span", null, "Data"));
    data.append(dk, dv);
    healthBox.append(proc, data);

    const notice = el("div", "notice hidden");
    const rows = el("dl", "rows");
    const facts = el("details", "facts");
    facts.append(el("summary", null, "Details"));
    const table = el("table");
    facts.append(table);
    const foot = el("div", "card-foot");
    const footLeft = el("span"), footRight = el("span");
    foot.append(footLeft, footRight);
    card.append(head, healthBox, notice, rows, facts, foot);
    grid.append(card);
    nodes[spec.id] = { card, buttons, pdot, pv, ddot, dv, rows, facts, table, notice, footLeft, footRight };
  }
}

async function cardAction(spec, button, node) {
  if (button.run) { button.run(); return; }
  if (button.confirm && !(await confirmBox(button.confirm[0], button.confirm[1], button.label))) return;
  node.disabled = true;
  try {
    const reply = await post(button.action);
    toast(reply.message || (reply.job ? reply.job.title : "Done"));
    poll(true);
  } catch (error) {
    toast(error.message, true);
  } finally {
    setTimeout(() => { node.disabled = false; render(); }, 600);
  }
}

function row(rows, label, value, cls) {
  if (value === null || value === undefined || value === "") return;
  const dt = el("dt", null, label), dd = el("dd", cls || null, value);
  rows.append(dt, dd);
}

function renderCard(spec, c) {
  const n = nodes[spec.id];
  n.card.className = "card " + (c.overall || "idle");
  n.pdot.className = "sdot s-" + c.process.state;
  n.pv.textContent = c.process.label || PROCESS_WORDS[c.process.state] || c.process.state;
  n.pv.title = PROCESS_WORDS[c.process.state] || "";
  n.ddot.className = "sdot s-" + c.data.state;
  n.dv.textContent = c.data.label || DATA_WORDS[c.data.state] || c.data.state;
  n.dv.title = DATA_WORDS[c.data.state] || "";

  n.rows.replaceChildren();
  if (c.last_success) row(n.rows, "Last success", `${stamp(c.last_success)}${c.last_success_what ? " · " + c.last_success_what : ""}`);
  else row(n.rows, "Last success", "—");
  if (c.freshness_s !== null && c.freshness_s !== undefined) row(n.rows, "Freshness", `${secondsText(c.freshness_s)} (${c.freshness_of || "age"})`);
  if (c.last_error) row(n.rows, "Last error", `${c.last_error.message}${c.last_error.at ? " · " + clockText(c.last_error.at, !sameDay(c.last_error.at)) : ""}`, "err");
  if (c.recovery) row(n.rows, "Recovery", c.recovery, "rec");

  n.table.replaceChildren();
  const facts = (c.facts || []).slice();
  if (c.quiet && c.quiet.length) facts.push(["Quiet instruments", c.quiet.map(q => `${q[0]} (${secondsText(q[1])})`).join(", ")]);
  for (const [k, v] of facts) {
    const tr = el("tr");
    tr.append(el("td", null, k), el("td", null, v));
    n.table.append(tr);
  }
  n.facts.classList.toggle("hidden", facts.length === 0);

  n.notice.classList.add("hidden");
  n.notice.replaceChildren();
  if (spec.id === "auth" && c.login_url) {
    n.notice.append(document.createTextNode("Waiting for your approval in the Kite tab. "));
    const link = el("a", null, "Open the Kite login again");
    link.href = c.login_url; link.target = "_blank"; link.rel = "noopener noreferrer";
    n.notice.append(link);
    n.notice.classList.remove("hidden");
  } else if (c.note) {
    n.notice.textContent = c.note === "login_url" ? "" : c.note;
    n.notice.classList.toggle("hidden", !n.notice.textContent);
  }

  const actions = c.actions || {};
  const busy = state.job && !state.job.finished;
  for (const b of spec.buttons) {
    const node = n.buttons[b.key];
    const enabled = actions[b.key] === true && !(busy && (b.key === "start" && spec.id === "server"));
    if (b.link) node.classList.toggle("disabled", !enabled);
    else node.disabled = !enabled;
  }
  if (spec.id === "history" && c.rerun_pending) n.buttons.sync.textContent = "Sync (queued)";
  else if (spec.id === "history") n.buttons.sync.textContent = "Sync";

  n.footLeft.replaceChildren();
  if (c.last_known) n.footLeft.append(el("span", "tag", "last known"), document.createTextNode(" from the files it left"));
  else n.footLeft.textContent = state.live ? "Live from the session" : "";
  n.footRight.textContent = "Last update: " + clockText(state.now_ist);
}

// ---- page ----------------------------------------------------------------------------------------
function render() {
  if (!state) return;
  const comps = state.components || {};
  for (const spec of CARDS) if (comps[spec.id]) renderCard(spec, comps[spec.id]);

  const clock = state.clock || {};
  $("clock").textContent = `${PHASES[clock.phase] || "Market"} · ${clockText(state.now_ist, true).slice(0, -3)} IST`;

  const session = state.session || {};
  const counts = { error: 0, warn: 0 };
  for (const spec of CARDS) { const o = (comps[spec.id] || {}).overall; if (o in counts) counts[o] += 1; }
  const summary = $("summary");
  summary.replaceChildren();
  const dot = el("span", "dot");
  let text;
  if (!state.live && session.state !== "running") {
    dot.style.background = "var(--idle)";
    text = { stopped: "Market Pulse is not running", starting: "Starting…", stopping: "Stopping…",
      unresponsive: "Not answering", running_legacy: "Older copy running", port_busy: "Port 8766 busy" }[session.state] || "Not running";
  } else if (counts.error) { dot.style.background = "var(--error)"; text = `${counts.error} need${counts.error === 1 ? "s" : ""} action`; }
  else if (counts.warn) { dot.style.background = "var(--warn)"; text = `${counts.warn} need${counts.warn === 1 ? "s" : ""} attention`; }
  else { dot.style.background = "var(--ok)"; text = "All running systems healthy"; }
  summary.append(dot, document.createTextNode(text));

  const busy = state.job && !state.job.finished;
  $("start-all").disabled = busy || session.state === "stopping";
  $("stop-all").disabled = busy || session.state === "stopped";
  $("open-dashboard").classList.toggle("disabled", !(session.state === "running" || session.state === "running_legacy"));
  renderJob();

  const integ = state.integrity || {};
  const dot2 = $("integrity-dot");
  dot2.className = "tool-dot " + ({ ok: "ok", warn: "warn", error: "error" }[integ.state] || "");
  $("integrity-sub").textContent = integ.running ? "Checking now…" :
    integ.ran_at ? `Last checked ${clockText(integ.ran_at)} (${ago(integ.ran_at)})` :
    state.live ? "Not checked yet" : "Needs the dashboard server";
  const acts = state.activity || [];
  $("activity-sub").textContent = acts.length ? acts[acts.length - 1].text : "Nothing yet in this session";
  if (!$("activity-panel").classList.contains("hidden")) renderActivity();
  const remote = state.remote_session || {};
  $("footer-right").textContent = session.pid
    ? `Session process ${session.pid}${session.mode ? " (" + session.mode + ")" : ""} · build ${session.build || "?"}`
    : "Session not running";

  const auth = comps.auth || {};
  const job = state.job || {};
  if (job.needs_sign_in && !job.finished_seen && auth.process && auth.process.state === "idle" && !autoAuthShown && state.live) {
    autoAuthShown = true;
    openAuth();
  }
  if (remote.pending_start_all) $("hero-note").textContent = "Start All is waiting for the Kite sign-in; everything else starts by itself afterwards.";
  else $("hero-note").textContent = "Starting twice is safe: anything already running is left as it is, never duplicated.";
}

function renderJob() {
  const box = $("job");
  const job = state.job;
  if (!job) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  box.replaceChildren();
  const title = el("div", "job-title");
  const finished = job.finished ? (job.ok ? "finished" : "stopped") : "in progress";
  title.append(el("span", null, `${job.title} · ${finished}`), el("span", "muted small", `started ${clockText(job.started)}`));
  box.append(title);
  const list = el("ol", "steps");
  for (const step of job.steps) {
    const li = el("li");
    const icon = el("span", "icon " + step.state, { done: "✓", failed: "!", waiting: "…", running: "" }[step.state] || "");
    li.append(icon, el("span", null, step.text), el("span", "when", clockText(step.at)));
    if (step.detail && step.state === "running") li.append(el("span", "detail", step.detail));
    list.append(li);
  }
  box.append(list);
  const session = state.session || {};
  if ((job.name === "stop_all" && job.finished && !job.ok && session.lock_held) || session.state === "unresponsive") {
    const force = el("button", "btn btn-small btn-danger", "Force stop");
    force.type = "button";
    force.addEventListener("click", async () => {
      if (!(await confirmBox("Force stop?", "This ends the process at once, without saving. Minutes not yet saved are refilled by Kite history later. Use it only when Market Pulse is stuck.", "Force stop"))) return;
      try { toast((await post("force_stop")).message); } catch (error) { toast(error.message, true); }
    });
    box.append(el("div", "muted small", " "), force);
  }
}

function renderActivity() {
  const list = $("activity-body");
  list.replaceChildren();
  const items = (state.activity || []).slice().reverse();
  if (!items.length) list.append(el("li", "muted", "Nothing yet in this session."));
  for (const item of items) {
    const li = el("li");
    li.append(el("time", null, clockText(item.at)), el("span", null, item.text));
    list.append(li);
  }
}

async function poll(soon) {
  clearTimeout(polling);
  if (soon) { polling = setTimeout(poll, 250); return; }
  try {
    const response = await fetch("/api/state", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state = await response.json();
    render();
  } catch (error) {
    $("summary").textContent = "Control Centre not answering. Double-click 03 - CONTROL CENTRE.";
  }
  const busy = state && state.job && !state.job.finished;
  polling = setTimeout(poll, busy ? 1000 : 2000);
}

// ---- sign-in ------------------------------------------------------------------------------------
function openAuth() {
  $("auth-error").classList.add("hidden");
  $("auth-link").textContent = "";
  $("auth-submit").disabled = false;
  $("auth-dialog").showModal();
  setTimeout(() => $("api-key").focus(), 50);
}

async function submitAuth(event) {
  event.preventDefault();
  const key = $("api-key").value.trim(), secret = $("api-secret").value.trim();
  if (!key || !secret) return;
  // Open the tab now, inside the click, so the browser does not block it; point it at Kite once the
  // session has prepared the login address.
  const tab = window.open("about:blank", "_blank");
  $("auth-submit").disabled = true;
  try {
    const reply = await post("auth", { api_key: key, api_secret: secret });
    $("api-secret").value = "";
    if (tab) { tab.opener = null; tab.location.href = reply.login_url; }
    $("auth-dialog").close();
    toast(tab ? "Approve the login in the Kite tab." : "Your browser blocked the Kite tab: use the link on the card.");
    poll(true);
  } catch (error) {
    if (tab) tab.close();
    $("auth-error").textContent = error.message;
    $("auth-error").classList.remove("hidden");
    $("auth-submit").disabled = false;
  }
}

// ---- integrity and diagnostics ------------------------------------------------------------------
async function loadIntegrity() {
  clearTimeout(integrityTimer);
  const body = $("integrity-body");
  try {
    const response = await fetch("/api/integrity", { cache: "no-store" });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Not available");
    const result = payload.result;
    $("integrity-when").textContent = payload.running ? "Checking now…" :
      result ? `Checked ${clockText(result.ran_at)} in ${result.seconds} s` : "";
    body.replaceChildren();
    if (payload.error) body.append(el("div", "form-error", payload.error));
    if (!result) body.append(el("p", "muted", payload.running ? "The first check is running…" : "No check yet. Press Run check now."));
    for (const check of (result && result.checks) || []) {
      const node = el("div", "check");
      const text = el("div");
      text.append(el("div", "check-title", check.title), el("div", "check-sum", check.summary));
      if (check.details && check.details.length) {
        const ul = el("ul");
        for (const line of check.details) ul.append(el("li", null, line));
        text.append(ul);
      }
      node.append(el("span", "sdot s-" + check.state), text);
      body.append(node);
    }
    lastInstruments = (result && result.instruments) || null;
    lastChecked = result ? result.session_checked : null;
    renderInstruments();
    if (payload.running) integrityTimer = setTimeout(loadIntegrity, 2000);
  } catch (error) {
    body.replaceChildren(el("p", "muted", error.message));
  }
}

let lastInstruments = null, lastChecked = null;
function renderInstruments() {
  const box = $("instruments");
  if (!lastInstruments) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  const only = $("only-incomplete").checked;
  const query = $("instrument-filter").value.trim().toUpperCase();
  const rows = lastInstruments.filter(r => (!only || !r.complete) && (!query || r.instrument.toUpperCase().includes(query)));
  const incomplete = lastInstruments.filter(r => !r.complete).length;
  $("instruments-title").textContent = `Instrument by instrument: ${lastInstruments.length - incomplete} of ${lastInstruments.length} complete`;
  const hasToday = lastInstruments.some(r => r.today !== undefined);
  const t = $("instrument-table");
  t.replaceChildren();
  const head = el("tr");
  for (const h of ["Instrument", "Type", `Minutes ${lastChecked || ""}`, ...(hasToday ? ["Minutes today"] : []), "Kite history through", "Last error"]) head.append(el("th", null, h));
  t.append(head);
  for (const r of rows.slice(0, 600)) {
    const tr = el("tr");
    const short = (n, e) => n >= e - 1 ? "num good" : n === 0 ? "num bad" : "num short";
    tr.append(el("td", null, r.instrument), el("td", "muted", r.kind),
      el("td", short(r.last_session, r.last_expected), `${r.last_session} / ${r.last_expected}`));
    if (hasToday) tr.append(r.today !== undefined ? el("td", short(r.today, r.today_expected), `${r.today} / ${r.today_expected}`) : el("td", "muted", "—"));
    tr.append(el("td", r.history_ok ? "good" : "short", r.history_through ? clockText(r.history_through, true) : "never"),
      el("td", r.error ? "bad" : "muted", r.error || "—"));
    t.append(tr);
  }
  if (!rows.length) { const tr = el("tr"); const td = el("td", "muted", only ? "Every instrument is complete." : "No match."); td.colSpan = 6; tr.append(td); t.append(tr); }
}

function table(title, pairs) {
  const section = el("section");
  section.append(el("h4", null, title));
  const t = el("table");
  for (const [k, v] of pairs) {
    const tr = el("tr");
    tr.append(el("td", null, k), el("td", null, v === null || v === undefined ? "—" : String(v)));
    t.append(tr);
  }
  section.append(t);
  return section;
}

let lastDiagnostics = null;
async function loadDiagnostics() {
  const body = $("diagnostics-body");
  body.replaceChildren(el("p", "muted", "Collecting…"));
  try {
    const d = await (await fetch("/api/diagnostics", { cache: "no-store" })).json();
    lastDiagnostics = d;
    const s = d.session || {}, r = d.remote || {};
    const grid = el("div", "kv");
    grid.append(table("Session process", [["State", s.state], ["Process", s.pid], ["Mode", s.mode], ["Since", s.since],
      ["Build running", s.build], ["Build on disk", s.build_on_disk], ["Started by Control Centre", s.started_by_control_centre ? "yes" : "no"],
      ["Last exit", s.exit ? `${s.exit.at} (${s.exit.clean ? "clean" : "error: " + (s.exit.error || "?")})` : null]]));
    grid.append(table("Ports (127.0.0.1)", Object.entries(d.ports || {}).map(([p, open]) =>
      [p + ({ "8765": " Kite sign-in", "8766": " dashboard", "8767": " Control Centre" }[p] || ""), open ? "in use" : "free"])));
    grid.append(table("Disk and database", [["Free disk", `${d.disk.free_gb} GB of ${d.disk.total_gb} GB`],
      ["Database", d.database.gb !== null ? `${d.database.gb} GB` : "missing"], ["Write-ahead log", `${d.database.wal_mb} MB`],
      ["Backups", (d.backups || []).map(b => `${b.name} (${b.gb} GB)`).join(", ") || "none"], ["Stop flag", d.stop_flag ? "present" : "absent"]]));
    grid.append(table("Status files (last written)", Object.entries(d.status_files || {})));
    grid.append(table("Control Centre", [["Process", d.control_centre.pid], ["Started", d.control_centre.started],
      ["Python", d.control_centre.python], ["Project .venv", d.project.venv_python ? "present" : "missing"], ["Root", d.project.root]]));
    if (r.packages) grid.append(table("Packages (session)", Object.entries(r.packages)));
    if (r.identity) grid.append(table("Session runtime", [["Python", r.identity.python], ["GIL", r.identity.gil_enabled ? "on" : "off"],
      ["Threads", (r.threads || []).length], ["Admission waits (s)", JSON.stringify((r.admission || {}).waited_s || {})],
      ["Live minutes", JSON.stringify(r.live_minutes || {})]]));
    if (r.performance && r.performance.length) {
      const rows = r.performance.filter(p => p.kind === "request").sort((a, b) => b.p95 - a.p95).slice(0, 8)
        .map(p => [p.name, `${p.count} × · p50 ${Math.round(p.p50)} ms · p95 ${Math.round(p.p95)} ms`]);
      const lag = r.performance.find(p => p.kind === "process");
      if (lag) rows.push(["Process samples", `${lag.count} in 5 min`]);
      grid.append(table("Slowest replies (last 5 min)", rows));
    }
    if (d.calendar_warnings && d.calendar_warnings.length) grid.append(table("Calendar", d.calendar_warnings.map(w => ["Warning", w])));
    body.replaceChildren(grid);
    body.append(el("h4", "muted", `Session log: ${d.session_log.path}`));
    body.append(el("pre", "log", (d.session_log.tail || []).join("\n") || "(empty)"));
  } catch (error) {
    body.replaceChildren(el("p", "muted", "Diagnostics not available: " + error.message));
  }
}

function showPanel(id) {
  const panel = $(id);
  panel.classList.remove("hidden");
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---- wiring --------------------------------------------------------------------------------------
document.addEventListener("DOMContentLoaded", () => {
  buildCards();
  $("start-all").addEventListener("click", async () => {
    autoAuthShown = false;
    try { const reply = await post("start_all"); state && (state.job = reply.job); render(); poll(true); }
    catch (error) { toast(error.message, true); }
  });
  $("stop-all").addEventListener("click", async () => {
    if (!(await confirmBox("Stop all systems?", "Market Pulse saves the live minutes it holds, stops history between requests, closes the database cleanly and takes the day's backup if needed. This can take a minute.", "Stop all"))) return;
    try { const reply = await post("stop_all"); state && (state.job = reply.job); render(); poll(true); }
    catch (error) { toast(error.message, true); }
  });
  $("open-integrity").addEventListener("click", () => { showPanel("integrity-panel"); loadIntegrity(); });
  $("integrity-run").addEventListener("click", async () => {
    try { toast((await post("integrity_run")).message || "Check started"); setTimeout(loadIntegrity, 400); }
    catch (error) { toast(error.message, true); }
  });
  $("open-diagnostics").addEventListener("click", () => { showPanel("diagnostics-panel"); loadDiagnostics(); });
  $("diagnostics-refresh").addEventListener("click", loadDiagnostics);
  $("diagnostics-copy").addEventListener("click", async () => {
    if (!lastDiagnostics) return;
    try { await navigator.clipboard.writeText(JSON.stringify(lastDiagnostics, null, 2)); toast("Diagnostics copied."); }
    catch (_) { toast("The browser did not allow copying.", true); }
  });
  $("open-activity").addEventListener("click", () => { showPanel("activity-panel"); renderActivity(); });
  for (const button of document.querySelectorAll("[data-close]")) {
    button.addEventListener("click", () => $(button.dataset.close).classList.add("hidden"));
  }
  $("instrument-filter").addEventListener("input", renderInstruments);
  $("only-incomplete").addEventListener("change", renderInstruments);
  $("auth-form").addEventListener("submit", submitAuth);
  $("auth-cancel").addEventListener("click", () => $("auth-dialog").close());
  poll();
});

// ---------------------------------------------------------------------------------------------
// Info icons (8 Dec 2026, Arhaan: "I don't need to see proactively any text"). Pages show only data,
// labels and headings. Explanatory text (rationale, definitions, captions, notes) is hidden and
// reached through a very small (i) next to the heading it belongs to; a click opens a popover.
// mpInfo.start(rules) watches the page. A rule is a CSS selector, or {sel, to, inline, inner, text}:
//   sel     the explanatory elements; they get class ix-hid (display: none)
//   to      where the icon goes: a selector (nearest match before the element) or a function(el);
//           default: the nearest heading before it (h1-h6, legend, .eyebrow)
//   inline  put the icon where the text was (table cells, rows without a heading)
//   inner   hide only the element's own text (wrapped in span.ix-src), keep its buttons and links
//   text    a RegExp the text must match; checked again on every change, so a caption that turns
//           into a status message (e.g. "Loading…") shows again
// The popover copies the hidden text when it opens, so it always shows the latest words. Hover
// titles are not touched (they never show without the pointer). Styles: .ix and .ix-pop in each
// page's CSS (legacy/app.css, chart/app.css, control.css). Shared by the dashboard and the chart
// (this file, /perf.js) and copied into control.js for the Control Centre.
// ---------------------------------------------------------------------------------------------
(() => {
  if (window.mpInfo) return;
  const HEADS = 'h1,h2,h3,h4,h5,h6,legend,.eyebrow';
  const ACTIVE = 'button,a,summary,label,select';
  const owner = new WeakMap(); // matched element -> {btn, hid}
  const tracked = new Set();
  let pop = null, popFor = null, rules = [], queued = false;

  const svg = () => {
    const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg');
    s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('aria-hidden', 'true');
    const p = document.createElementNS(ns, 'path');
    p.setAttribute('d', 'M8 7.2v3.9M8 4.9v.1M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0Z');
    s.append(p); return s;
  };
  function close() {
    if (!pop) return;
    pop.remove(); pop = null;
    if (popFor) { popFor.setAttribute('aria-expanded', 'false'); popFor.classList.remove('on'); }
    popFor = null;
  }
  function place(btn) {
    const r = btn.getBoundingClientRect(), w = pop.offsetWidth, hgt = pop.offsetHeight, m = 8;
    let x = r.left - 10, y = r.bottom + 6;
    x = Math.max(m, Math.min(x, innerWidth - w - m));
    if (y + hgt > innerHeight - m && r.top - hgt - 6 > m) y = r.top - hgt - 6;
    pop.style.left = x + 'px'; pop.style.top = Math.max(m, y) + 'px';
  }
  function open(btn) {
    if (popFor === btn) { close(); return; }
    close();
    const parts = (btn._ix || []).filter((el) => el.isConnected);
    if (!parts.length) return;
    pop = document.createElement('div');
    pop.className = 'ix-pop'; pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', btn.getAttribute('aria-label') || 'Information');
    for (const el of parts) {
      const c = el.cloneNode(true);
      c.classList.remove('ix-hid'); c.removeAttribute('hidden'); c.removeAttribute('id');
      c.querySelectorAll('[id]').forEach((n) => n.removeAttribute('id'));
      c.querySelectorAll('.ix-hid').forEach((n) => n.classList.remove('ix-hid'));
      c.querySelectorAll('.ix').forEach((n) => n.remove());
      c.classList.add('ix-part');
      pop.append(c);
    }
    document.body.append(pop);
    popFor = btn; btn.setAttribute('aria-expanded', 'true'); btn.classList.add('on');
    place(btn);
  }
  /** A tiny (i). Inside a button, link or summary it is a span with the button role (no nested buttons). */
  function icon(label, host) {
    const nested = host && host.closest(ACTIVE);
    const b = document.createElement(nested ? 'span' : 'button');
    if (nested) { b.setAttribute('role', 'button'); b.tabIndex = 0; } else b.type = 'button';
    b.className = 'ix';
    b.setAttribute('aria-label', label ? `About ${label}` : 'More information');
    b.setAttribute('aria-expanded', 'false');
    b.append(svg());
    b._ix = [];
    return b;
  }
  const before = (x, el) => !x.contains(el) && !!(x.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
  function headOf(el, to) {
    const want = to || HEADS;
    for (let s = el.previousElementSibling; s; s = s.previousElementSibling) {
      if (s.matches(want)) return s;
      const inner = [...s.querySelectorAll(want)].pop();
      if (inner) return inner;
    }
    for (let p = el.parentElement, depth = 0; p && depth < 5 && p !== document.body; p = p.parentElement, depth++) {
      if (to && p.matches(to)) return p;
      const hit = [...p.querySelectorAll(want)].filter((x) => before(x, el)).pop();
      if (hit) return hit;
    }
    return null;
  }
  function wrapText(el) {
    const keep = (n) => n.nodeType === 1 && (n.matches(ACTIVE + ',input,.ix') || n.querySelector(ACTIVE + ',input'));
    const nodes = [...el.childNodes].filter((n) => !keep(n) && !(n.nodeType === 1 && n.classList.contains('ix-src')));
    const old = el.querySelector(':scope > .ix-src');
    if (!nodes.some((n) => (n.textContent || '').trim())) return old;
    const span = old || document.createElement('span');
    span.className = 'ix-src';
    if (!span.isConnected) nodes[0].before(span);
    span.append(...nodes);
    return span;
  }
  function release(el, rec) {
    rec.hid.classList.remove('ix-hid');
    const b = rec.btn; b._ix = b._ix.filter((x) => x !== rec.hid);
    if (!b._ix.length) { if (popFor === b) close(); b.remove(); }
    owner.delete(el); tracked.delete(el);
  }
  function attach(el, rule) {
    const rec = owner.get(el);
    const txt = (el.textContent || '').trim();
    if (rec) {
      if (rule.text && !rule.text.test(txt)) { release(el, rec); return; }
      if (rec.btn.isConnected && rec.hid.isConnected && rec.hid.classList.contains('ix-hid')
        && (!rule.inner || ![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()))) return;
    }
    if (!txt || (rule.text && !rule.text.test(txt))) return;
    const hid = rule.inner ? wrapText(el) : el;
    if (!hid) return;
    hid.classList.add('ix-hid');
    let btn = rec && rec.btn.isConnected ? rec.btn : null;
    if (!btn) {
      const anchor = rule.inline ? null : (typeof rule.to === 'function' ? rule.to(el) : headOf(el, rule.to));
      if (anchor) {
        btn = [...anchor.children].find((c) => c.classList && c.classList.contains('ix'));
        if (!btn) { btn = icon(anchor.textContent.trim().slice(0, 60), anchor); anchor.append(btn); }
      } else {
        btn = icon('', hid); btn.classList.add('ix-inl');
        hid.before(btn);
      }
    }
    if (!btn._ix.includes(hid)) btn._ix.push(hid);
    owner.set(el, { btn, hid }); tracked.add(el);
  }
  function sweep() {
    queued = false;
    for (const el of tracked) if (!el.isConnected) tracked.delete(el);
    for (const rule of rules) {
      for (const el of document.querySelectorAll(rule.sel)) {
        if (!el.closest('.ix-pop')) attach(el, rule);
      }
    }
  }
  // Swept straight from the observer (a microtask, before the next paint), so a caption never flashes
  // on screen and hidden tabs stay right too. The sweep's own changes cause one more, empty, pass.
  function queue() { if (!queued) { queued = true; queueMicrotask(sweep); } }
  function start(list) {
    rules = rules.concat(list.map((r) => (typeof r === 'string' ? { sel: r } : r)));
    if (!start.on) {
      start.on = true;
      document.addEventListener('click', (e) => {
        const b = e.target.closest && e.target.closest('.ix');
        if (b) { e.preventDefault(); e.stopPropagation(); open(b); return; }
        if (pop && !pop.contains(e.target)) close();
      }, true);
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && pop) { const b = popFor; close(); if (b) b.focus(); return; }
        const b = e.target.closest && e.target.closest('span.ix');
        if (b && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); e.stopPropagation(); open(b); }
      }, true);
      addEventListener('resize', close);
      document.addEventListener('scroll', (e) => { if (pop && !pop.contains(e.target)) close(); }, true);
      new MutationObserver(queue).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
    }
    queue();
  }
  window.mpInfo = { start, close, sweep: queue };
})();

// Control Centre: card subtitles, the Start All captions, tool captions, recovery advice, panel and dialog notes.
mpInfo.start([
  { sel: '.card-sub', to: (el) => el.previousElementSibling },
  { sel: '.btn-hero small', to: (el) => el.parentElement.querySelector('strong') },
  { sel: '#hero-note', text: /^Starting twice/, to: () => document.querySelector('.btn-hero strong') },
  { sel: '#open-diagnostics small', to: (el) => el.parentElement.querySelector('strong') },
  { sel: '#integrity-sub', text: /^Completeness/, to: (el) => el.parentElement.querySelector('strong') },
  { sel: '#activity-sub', text: /^What the Control/, to: (el) => el.parentElement.querySelector('strong') },
  { sel: '.rows dd.rec', inline: true },
  '#instruments > p.muted.small', '#auth-form > p.muted:not(#auth-link)',
]);
