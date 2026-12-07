"use strict";

const get = id => document.getElementById(id);
const view = get("view"), day = get("day"), slot = get("slot"), status = get("selection-status");
const initial = new URLSearchParams(location.search);
const page = location.pathname;
const titles = {"/":"Market Pulse", "/scan":"Scan", "/sectors":"Sectors", "/stocks":"Stocks", "/setup":"Setup"};
const n = new Intl.NumberFormat("en-IN", {maximumFractionDigits:2});
const formatDay = new Intl.DateTimeFormat("en-IN", {day:"numeric",month:"short",year:"numeric",timeZone:"UTC"});
const state = {items:[], dates:[], date:"", symbol:initial.get("symbol") || "SBIN", slot:initial.get("slot") || "",
  sector:initial.get("sector") || "", watch:null, request:null, revision:0, text:"", mode:"Sectors",
  expanded:new Set(), uploading:false, message:""};
const value = x => x == null ? "—" : typeof x === "number" ? n.format(x) : x;
const percent = x => x == null ? "—" : value(x) + "%";
const signed = x => x == null ? "—" : (x > 0 ? "+" : "") + value(x) + "%";
const money = x => x == null ? "—" : "₹" + value(x);
const dateLabel = x => x ? formatDay.format(new Date(x + "T00:00:00Z")) : "—";
const tone = x => x > 0 ? "up" : x < 0 ? "down" : "";

function el(tag, text, cls) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (cls) item.className = cls;
  return item;
}

function put(parent, ...children) {
  parent.append(...children);
  return parent;
}

async function api(path, options) {
  const response = await fetch(path, {cache:"no-store", ...options});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

function query(fields = {}) {
  const params = new URLSearchParams({day:state.date, slot:state.slot, ...fields});
  for (const [key, value] of [...params]) if (!value) params.delete(key);
  return params.size ? "?" + params : "";
}

function link(label, path, fields, cls) {
  const a = el("a", label, cls);
  a.href = path + query(fields);
  return a;
}

function stockLink(row) {
  const name = row.symbol || row.sym;
  return link(name, "/stocks", {symbol:name});
}

function chartLink(label, item, path = "/chart") {
  const a = link(label, path, {instrument:item.instrument}, "button");
  if (path === "/chart") {
    a.target = "_blank";
    a.rel = "noopener";
  }
  return a;
}

function locationState() {
  document.querySelectorAll("nav > a").forEach(a => {
    const target = new URL(a.href).pathname;
    if (target === page) a.setAttribute("aria-current","page");
    a.href = target + query(target === "/stocks" ? {symbol:state.symbol} : {});
  });
  history.replaceState(null, "", page + query(page === "/stocks" ? {symbol:state.symbol} :
    page === "/sectors" ? {sector:state.sector} : {}));
  state.watch.set(state.items, page === "/stocks" ? state.symbol : "");
}

function panel(title, body, action) {
  const head = put(el("div", null, "panel-head"), el("h2",title));
  if (action) head.append(action);
  return put(el("section", null, "panel"), head, body);
}

function cards(rows) {
  return put(el("div",null,"kpis"), ...rows.map(([name, v, cls, note]) =>
    put(el("div",null,"kpi"),el("span",name),el("strong",v,cls),el("span",note))));
}

function table(labels, rows, {sticky=false, sort=null, empty="No readings for this selection."} = {}) {
  if (!rows.length) return el("p",empty,"empty");
  const t = el("table");
  const header = t.createTHead().insertRow();
  labels.forEach((name, i) => {
    const cell = el("th",name,sticky && i === 0 ? "sticky-name" : "");
    cell.scope = "col";
    if (sort) {
      const b = el("button",name);
      b.type = "button";
      b.addEventListener("click",() => sort(i));
      cell.replaceChildren(b);
    }
    header.append(cell);
  });
  const body = t.createTBody();
  for (const entries of rows) {
    const row = body.insertRow();
    entries.forEach((entry,i) => {
      const [v, cls] = Array.isArray(entry) ? entry : [entry,""];
      const cell = row.insertCell();
      cell.className = [sticky && i === 0 ? "sticky-name" : "",cls].filter(Boolean).join(" ");
      cell.append(v instanceof Node ? v : String(v ?? "—"));
    });
  }
  return put(el("div",null,"table-scroll"),t);
}

function timeLabel(i) {
  const m = 555 + (Number(i) + 1) * 15;
  return String(Math.floor(m / 60)).padStart(2,"0") + ":" + String(m % 60).padStart(2,"0");
}

function setSlots(data) {
  if (!data.slots) return;
  slot.replaceChildren(new Option("Latest available",""));
  for (const i of data.slots) slot.add(new Option(timeLabel(i),i));
  if (state.slot !== "" && ![...slot.options].some(o => o.value === state.slot)) slot.add(new Option(timeLabel(state.slot),state.slot));
  slot.value = state.slot;
}

function drawMarket(data) {
  const m = data.market;
  const boxes = data.stocks.filter(r => r.benchmark).map(r => [r.symbol,signed(r.change),tone(r.change),money(r.price)]);
  boxes.push(["Market breadth",m.comparable ? m.up + " ↑ / " + m.down + " ↓" : "—","",m.observed + " with prices"],
    ["Median return",signed(m.median),tone(m.median),m.comparable + " comparable stocks"],
    ["Median futures OI",signed(m.oi),tone(m.oi),m.oiCount + " valid readings"],
    ["Above prior VWAP",m.vwapCount ? m.vwapAbove + " / " + m.vwapCount : "—"]);
  const graph = el("div",null,"breadth");
  graph.setAttribute("aria-label","Advancers and decliners by 15-minute candle");
  const max = Math.max(1,...data.breadth.flatMap(b => [b.up,b.down]));
  for (const b of data.breadth) {
    const band = el("div"), up = el("i",null,"gain"), down = el("i",null,"loss");
    band.title = timeLabel(b.slot) + " · " + b.up + " up / " + b.down + " down";
    up.style.height = 47 * b.up / max + "%";
    down.style.height = 47 * b.down / max + "%";
    graph.append(put(band,up,down));
  }
  const movers = data.stocks.filter(r => !r.benchmark && r.change != null);
  const side = direction => [...movers].filter(r => direction * r.change > 0)
    .sort((a,b) => direction * (b.change - a.change)).slice(0,8);
  const rows = list => table(["Stock","Sector","Change","Futures OI"],list.map(r =>
    [stockLink(r),r.sector,[signed(r.change),tone(r.change)],signed(r.oiPct)]));
  view.replaceChildren(cards(boxes),panel("Intraday breadth",graph.childElementCount ? graph :
    el("p","Waiting for Kite candles for this session.","empty"),link("Sector breadth ↗","/sectors")),
    put(el("div",null,"split"),panel("Advancers",rows(side(1))),panel("Decliners",rows(side(-1)))));
}

function drawSectors(data) {
  const body = el("div"), detail = el("div");
  const labels = ["Group","Score","Up / down","Median change","Futures OI","RVOL","Above PD VWAP","Prices"];
  const values = (r,label) => [label,[value(r.signal),tone(r.signal)],r.comparable ? r.up + " / " + r.down : "—",
    [signed(r.median),tone(r.median)],signed(r.oi),percent(r.rvol),r.vwapCount ? r.vwapAbove + " / " + r.vwapCount : "—",
    r.observed + " / " + r.total];
  const sorted = [...data.sectors].sort((a,b) => (b.median ?? -Infinity) - (a.median ?? -Infinity));
  function paint(){
    body.replaceChildren(table(labels,sorted.map(r => {
      const button = el("button",r.name);
      button.type = "button";
      button.setAttribute("aria-expanded",String(state.sector === r.name));
      button.addEventListener("click",() => {
        state.sector = state.sector === r.name ? "" : r.name;
        locationState();
        paint();
      });
      return values(r,button);
    })));
    detail.replaceChildren();
    const selected = sorted.find(r => r.name === state.sector);
    if (!selected) return;
    detail.append(panel(selected.name + " industries",table(labels,selected.industries.map(r => values(r,r.name)))),
      panel(selected.name + " stocks",table(["Stock","Industry","Price","Change","Futures OI","RVOL"],
        data.stocks.filter(r => r.sector === selected.name).map(r =>
          [stockLink(r),r.industry,money(r.price),[signed(r.change),tone(r.change)],signed(r.oiPct),percent(r.rvol)]))));
  }
  paint();
  view.replaceChildren(panel("Sector scorecard",body),detail);
}

function drawScan(data) {
  const body = el("div"), bar = el("div",null,"filters"), search = el("input"), mode = el("select");
  const factors = ["fresh","noi","dq","dp","trend","part"];
  const headings = ["Name","Score","Fresh OI","Net OI","Dlv qty","Dlv %","Trend","Breadth"];
  const dates = [...(data.dates || [])].reverse();
  let visible = 1, sortKey = 1, order = -1;
  search.type = "search";
  search.placeholder = "Find stock, sector or industry";
  search.setAttribute("aria-label","Filter Scan");
  search.value = state.text;
  mode.setAttribute("aria-label","Group Scan by");
  for (const name of ["Sectors","Stocks"]) mode.add(new Option(name,name));
  mode.value = state.mode;
  const older = el("button","Show older sessions");
  older.type = "button";
  older.hidden = dates.length <= 1;
  bar.append(search,mode,older);
  function paint(){
    const q = state.text.trim().toLowerCase();
    const daily = dates.slice(0,visible).map(d => [d,data.dates.indexOf(d)]);
    const indices = ["OI","Dlv qty","Dlv %","Net OI","vs 20D"];
    const name = r => r.sym || r.name;
    const metric = r => sortKey === 1 ? r.score : r.fac?.[factors[sortKey-2]];
    const chosen = [...(state.mode === "Stocks" ? data.stocks || [] : data.sectors || [])]
      .filter(r => [name(r),r.company,r.sector,r.industry].some(x => x?.toLowerCase().includes(q))
        || state.mode === "Sectors" && data.stocks.some(s => s.sector === r.name &&
          [s.sym,s.company,s.industry].some(x => x?.toLowerCase().includes(q))));
    chosen.sort((a,b) => {
      if (sortKey === 0) return order * name(a).localeCompare(name(b));
      const x = metric(a), y = metric(b);
      return x == null ? y == null ? 0 : 1 : y == null ? -1 : order * (x-y);
    });
    const rows = [];
    function append(r, depth = 0) {
      const title = r.sym ? stockLink(r) : r === data.market ? r.name : el("button",r.name);
      if (title instanceof HTMLButtonElement) {
        title.type = "button";
        title.setAttribute("aria-expanded",String(state.expanded.has(r.key)));
        title.addEventListener("click",() => {
          if (state.expanded.has(r.key)) state.expanded.delete(r.key); else state.expanded.add(r.key);
          paint();
        });
      }
      if (depth && title instanceof Node) title.classList.add("depth-" + depth);
      rows.push([title,value(r.score),...factors.map(key => value(r.fac?.[key] == null ? null : r.fac[key]*100)),
        ...daily.flatMap(([,i]) => {
          const c = r.cells?.[i] || {};
          return [c.oi ? c.oi.n + "/" + c.oi.of : "—",
            ...[c.dq,c.dp,c.noi].map(v => signed(v == null ? null : 100*v)),
            c.a20 ? c.a20.join("/") : signed(c.d20 == null ? null : 100*c.d20)];
        })]);
      if (!r.sym && state.expanded.has(r.key) && depth < 2) {
        const children = depth === 0
          ? data.industries.filter(i => i.sector === r.key)
          : data.stocks.filter(s => s.sector === r.sector && s.industry === r.name);
        children.forEach(child => append(child,depth+1));
      }
    }
    if (data.market && !q) append(data.market);
    chosen.forEach(r => append(r));
    body.replaceChildren(table([...headings,...daily.flatMap(([d]) => indices.map(m => d.slice(5) + " " + m))],
      rows,{sticky:true,empty:"Waiting for this cycle's sessions.",sort(i){
        if (i >= headings.length) return;
        order = i === sortKey ? -order : i === 0 ? 1 : -1;
        sortKey = i;
        paint();
      }}));
  }
  search.addEventListener("input",() => {state.text = search.value; paint();});
  mode.addEventListener("change",() => {state.mode = mode.value; paint();});
  older.addEventListener("click",() => {visible++; older.hidden = visible >= dates.length; paint();});
  paint();
  view.replaceChildren(panel("Expiry-cycle Scan",body,bar),el("p",
    "Scores require 60% of the factor weights. Blank figures indicate missing inputs.","muted"));
}

function stockBoard(rows) {
  const bar = el("div",null,"filters"), display = el("div"), search = el("input"), sector = el("select");
  search.type = "search";
  search.placeholder = "Filter stocks";
  search.setAttribute("aria-label","Filter stocks board");
  sector.setAttribute("aria-label","Filter stocks by sector");
  sector.add(new Option("All sectors",""));
  for (const name of [...new Set(rows.map(r => r.sector))].sort()) sector.add(new Option(name,name));
  bar.append(search,sector);
  let sortKey = 0, direction = 1;
  const terms = ["symbol","sector","price","change","oiPct","rvol","pdVwap","delivery"];
  function paint() {
    const needle = search.value.trim().toLowerCase();
    const filtered = rows.filter(r => (!sector.value || r.sector === sector.value) &&
      [r.symbol,r.company,r.industry].some(s => s.toLowerCase().includes(needle)));
    filtered.sort((a,b) => {
      const x = a[terms[sortKey]], y = b[terms[sortKey]];
      if (x == null) return y == null ? 0 : 1;
      if (y == null) return -1;
      return direction * (typeof x === "string" ? x.localeCompare(y) : x - y);
    });
    display.replaceChildren(table(["Stock","Sector","Price","Change","Futures OI","RVOL","Prior VWAP","Delivery"],
      filtered.map(r => [stockLink(r),r.sector,money(r.price),[signed(r.change),tone(r.change)],signed(r.oiPct),
        percent(r.rvol),money(r.pdVwap),percent(r.delivery)]),{sort(i){
        direction = sortKey === i ? -direction : i < 2 ? 1 : -1;
        sortKey = i;
        paint();
      }}));
  }
  search.addEventListener("input",paint);
  sector.addEventListener("change",paint);
  paint();
  return panel("Stock board",display,bar);
}

function drawStock(data) {
  const r = data.stock;
  if (!r) return view.replaceChildren(el("p","Choose a stock from the watchlist.","empty"));
  const name = put(el("div"),el("h2",r.symbol),el("p",[r.company,r.sector,r.industry].filter(Boolean).join(" · "),"muted"));
  const heading = put(el("div",null,"stock-heading"),name,chartLink("↗ Open full chart",r));
  const frame = el("iframe",null,"chart-frame");
  frame.src = chartLink("",r,"/preview").href;
  frame.title = r.symbol + " intraday chart preview";
  const history = [...data.daily].reverse().map(d =>
    [dateLabel(d.day),money(d.c),money(d.vwap),value(d.v),value(d.oi),value(d.doi),value(d.dq),percent(d.dp)]);
  view.replaceChildren(cards([["Last price",money(r.price)],["Change",signed(r.change),tone(r.change)],
    ["Futures OI",value(r.oi)],["Prior VWAP",money(r.pdVwap)],["OIC price",money(data.oic?.price)],
    ["Prior 20 delivery sessions",percent(r.deliveryAvg)]]),
    put(el("section",null,"panel"),heading,frame),panel("Daily history",table(
      ["Session","Last cash candle","VWAP","Cash volume","Futures OI","OI change","Dlv qty","Dlv %"],history)),
    stockBoard(data.board || []));
}

function drawSetup(data) {
  const lines = [["WebSocket",data.collector?.stage],["History backfill",data.history?.stage],
    ["Latest completed API bar",data.latest_completed_api_bar],["Kite request windows",data.requests],
    ["Failed requests",data.failed_requests],["Missing minutes in request log",data.missing_minutes],
    ["Missing OI in request log",data.missing_oi_rows]];
  const health = put(el("dl",null,"summary"),...lines.map(([label, fact]) =>
    put(el("div"),el("dt",label),el("dd",value(typeof fact === "string" && label !== "Latest completed API bar" ?
      fact.replaceAll("_"," ") : fact)))));
  const form = el("form");
  form.id = "upload-form";
  const file = el("input");
  file.type = "file";
  file.accept = ".csv,text/csv";
  file.required = true;
  file.setAttribute("aria-label","NSE delivery CSV");
  const button = el("button","Import NSE delivery CSV");
  button.type = "submit";
  form.append(file,button);
  const message = el("p",state.message,"muted");
  message.id = "upload-message";
  message.setAttribute("role","status");
  form.addEventListener("submit",async e => {
    e.preventDefault();
    const selected = file.files[0];
    if (!selected || state.uploading) return;
    state.uploading = button.disabled = true;
    message.textContent = "Validating delivery report…";
    try {
      const out = await api("/api/setup/delivery?name=" + encodeURIComponent(selected.name),
        {method:"POST",body:selected,headers:{"Content-Type":"text/csv"}});
      state.message = out.duplicate ? "This report is already stored." :
        "Imported " + value(out.rows) + " EQ readings for " + dateLabel(out.day) + ".";
      load();
    } catch (err) {
      message.textContent = err.message;
      message.classList.add("error");
    } finally {
      state.uploading = button.disabled = false;
    }
  });
  view.replaceChildren(cards([["Watchlist",value(data.watchlist)],["Stored minute candles",value(data.storedMinutes)],
    ["Delivery through",dateLabel(data.deliveryThrough)]]),
    put(el("div",null,"split"),panel("Collector and backfill",health),panel("End-of-day delivery",put(el("div"),form,message))),
    panel("Recent delivery imports",table(["Session","Report","EQ rows"],(data.uploads || []).map(r =>
      [dateLabel(r.day),r.name,value(r.rows)]))));
}

const draw = {"/":drawMarket,"/scan":drawScan,"/sectors":drawSectors,"/stocks":drawStock,"/setup":drawSetup};

async function load(quiet = false) {
  const revision = ++state.revision;
  state.request?.abort();
  const controller = new AbortController();
  state.request = controller;
  locationState();
  if (!quiet) {
    status.className = "";
    status.textContent = page === "/setup" ? "Loading…" : "Loading " + dateLabel(state.date) + "…";
    view.replaceChildren();
  }
  try {
    const path = {"/scan":"/api/scan","/setup":"/api/setup","/stocks":"/api/stock"}[page] || "/api/market";
    const options = {signal:controller.signal};
    let data;
    if (page === "/stocks") {
      const [detail, market] = await Promise.all([api(path + query({symbol:state.symbol}),options),
        api("/api/market" + query({breadth:"0"}),options)]);
      if (detail.day !== market.day) throw new Error("Stock and market sessions differ.");
      data = {...detail,board:market.stocks.filter(r => !r.benchmark)};
    } else data = await api(path + (page === "/setup" ? "" : query()), options);
    if (revision !== state.revision) return;
    if (page !== "/setup" && data.day !== state.date) throw new Error("The service returned a different session.");
    setSlots(data);
    draw[page](data);
    status.className = "";
    const close = data.slot ?? (state.slot === "" ? null : state.slot);
    status.textContent = page === "/setup" ? "" : dateLabel(data.day) +
      (close == null ? "" : " · " + timeLabel(close) + " IST") +
      (data.market && data.market.observed === 0 ? " · Waiting for Kite candles" : "");
  } catch (error) {
    if (revision !== state.revision || error.name === "AbortError") return;
    status.textContent = error.message;
    status.className = "error";
    view.replaceChildren();
  }
}

async function connection() {
  try {
    const {collector} = await api("/api/status");
    const time = collector.last_exchange_ist?.slice(11,19);
    get("connection").textContent = "Kite · " + (collector.stage || "awaiting sign-in").replaceAll("_"," ") +
      (time ? " · " + time + " IST" : "");
  } catch {
    get("connection").textContent = "Local service unavailable";
  }
}

async function start() {
  get("page-title").textContent = titles[page];
  document.title = titles[page] + " · Zerodha";
  get("session-controls").hidden = page === "/setup";
  get("slot-control").hidden = page === "/scan" || page === "/stocks";
  state.watch = window.PulseWatchlist(get("watchlist"), item => {
    if (page !== "/stocks") return location.assign("/stocks" + query({symbol:item.symbol}));
    if (state.symbol === item.symbol) return;
    state.symbol = item.symbol;
    load();
  });
  try {
    const [items,sessions] = await Promise.all([api("/api/watchlist"),api("/api/sessions")]);
    state.items = items;
    state.dates = sessions.dates;
    state.date = /^\d{4}-\d{2}-\d{2}$/.test(initial.get("day") || "") ? initial.get("day") : state.dates[0];
    for (const d of [...new Set([state.date,...state.dates])]) day.add(new Option(dateLabel(d),d));
    day.value = state.date;
    if (!items.some(i => i.symbol === state.symbol)) state.symbol = items.find(i => !i.benchmark)?.symbol || items[0]?.symbol;
    day.addEventListener("change",() => {state.date = day.value; state.slot = ""; load();});
    slot.addEventListener("change",() => {state.slot = slot.value; load();});
    load();
  } catch (error) {
    status.textContent = error.message;
    status.className = "error";
  }
  connection();
}

start();
setInterval(connection,10000);
setInterval(() => {
  if (!state.date || page === "/stocks" || state.date !== state.dates[0]) return;
  if (page === "/setup" && (state.uploading || get("upload-form")?.querySelector("input")?.files.length)) return;
  if (page === "/scan" && state.text) return;
  load(true);
},20000);
