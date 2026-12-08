"use strict";

(() => {
  const panel = document.getElementById("market-startup");
  if (!panel || new URLSearchParams(location.hash.split("?")[1]).has("day")) return;

  const today = new Intl.DateTimeFormat("sv-SE", {timeZone: "Asia/Kolkata"}).format(new Date());
  const path = `/api/day?dataset=live&date=${today}&overview=1`;
  const request = async url => {
    const response = await fetch(url, {cache: "no-store", signal: AbortSignal.timeout(60000)});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  };
  const element = (tag, text) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    return node;
  };
  const legCell = leg => {
    const cell = element("td");
    if (leg) {
      const link = element("a", leg.symbol);
      link.href = "/chart?" + new URLSearchParams({instrument: leg.id, interval: "1"});
      link.target = "_blank";
      link.rel = "noopener";
      cell.append(link);
    } else cell.textContent = roster ? "Unavailable" : "Loading…";
    return cell;
  };
  let roster = null, board = null;
  const draw = () => {
    if (!panel.isConnected || (!roster?.length && !board?.stocks?.length)) return;
    const label = element("p", board?.scans.length ? `Today’s latest scan ends ${board.scans.at(-1).time} IST${board.scans.at(-1).forming ? " · Forming" : ""}.` : "Loading today’s prices…");
    label.setAttribute("role", "status");
    const stockData = new Map((board?.stocks || []).map(row => [row.sym, row]));
    const listed = (roster || []).filter(row => !row.benchmark && row.resolved);
    const months = [...new Set(listed.flatMap(row => row.instruments.map(leg => leg.expiry?.slice(0, 7))).filter(Boolean))].sort();
    const names = listed.length ? listed : (board?.stocks || []).map(row => ({symbol: row.sym, sector: row.sector, industry: row.industry, instruments: []}));
    const table = element("table");
    table.className = "mq-table";
    const head = element("tr");
    for (const title of ["Stock", "Price ₹", "NSE sector", "NSE industry", "Cash", "Near", "Next"]) {
      const th = element("th", title);
      th.scope = "col";
      head.append(th);
    }
    table.append(element("thead"), element("tbody"));
    table.tHead.append(head);
    const currency = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 2});
    for (const item of names) {
      const price = stockData.get(item.symbol)?.m?.close?.at(-1);
      const row = element("tr");
      row.append(element("th", item.symbol), element("td", price == null ? "—" : currency.format(price)),
        element("td", item.sector), element("td", item.industry),
        legCell(item.instruments.find(leg => leg.id === item.cash)),
        legCell(item.instruments.find(leg => months[0] && leg.expiry?.startsWith(months[0]))),
        legCell(item.instruments.find(leg => months[1] && leg.expiry?.startsWith(months[1]))));
      table.tBodies[0].append(row);
    }
    const tableRegion = element("div");
    tableRegion.className = "startup-stock-table";
    tableRegion.append(table);
    panel.replaceChildren(element("h2", `Market data · ${names.length} stocks`), label, tableRegion);
  };

  const opening = {path, promise: request(path)};
  window.marketPulseInitialDay = opening;
  opening.promise.then(data => {
    board = data;
    draw();
  }).catch(() => {
    const status = panel.querySelector('[role="status"]');
    if (status) status.textContent = "Market prices could not be loaded.";
  });
  request("/api/watchlist").then(data => { roster = data; draw(); }).catch(() => {});
})();

window.PulseWatchlist = function PulseWatchlist(root, choose, hover) {
  const node = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const key = "marketPulse.chartWatchlists.v1";
  const defaults = () => [{id: "1", name: "Watchlist 1", symbols: []}, {id: "2", name: "Watchlist 2", symbols: []}];
  let groups = defaults();
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    if (Array.isArray(saved) && saved.length >= 2 && saved[0]?.id === "1" && saved[1]?.id === "2" &&
        saved.every(g => typeof g.id === "string" && typeof g.name === "string" &&
          Array.isArray(g.symbols) && g.symbols.every(s => typeof s === "string")) &&
        new Set(saved.map(g => g.id)).size === saved.length) groups = saved;
  } catch {}
  const save = () => { try { localStorage.setItem(key, JSON.stringify(groups)); } catch {} };
  let active = "all", items = [], current = "", signature = "";
  let quotes = {};
  const cells = new Map();
  const money = new Intl.NumberFormat("en-IN", {minimumFractionDigits: 1, maximumFractionDigits: 1});
  const title = node("div", "watch-title");
  const count = node("span", "watch-count");
  title.append(node("strong", "", "Watchlist"), count);
  const tools = node("div", "watch-tools");
  const quick = ["all", "1", "2"].map((id, i) => {
    const b = node("button", "", i ? String(i) : "ALL");
    b.type = "button";
    b.addEventListener("click", () => select(id));
    return b;
  });
  const more = node("select");
  more.setAttribute("aria-label", "More watchlists and manage lists");
  const activeLabel = node("span", "watch-active");
  tools.append(...quick, more, activeLabel);
  const search = node("input", "watch-search");
  search.type = "search";
  search.placeholder = "Search stocks";
  search.setAttribute("aria-label", "Search watchlist");
  const rows = node("div", "watch-rows");
  const picker = node("dialog", "watch-picker");
  picker.setAttribute("aria-label", "Pin stock to watchlists");
  root.classList.add("watchlist");
  root.replaceChildren(title, tools, search, rows, picker);
  root.addEventListener("keydown", event => {
    if (picker.open || event.target instanceof HTMLButtonElement || event.target instanceof HTMLSelectElement)
      event.stopPropagation();
  });
  function select(id) {
    active = id;
    search.value = "";
    controls();
    paint();
    rows.scrollTop = 0;
  }
  function controls() {
    const selected = groups.find(g => g.id === active);
    quick.forEach((b, i) => {
      const id = i ? String(i) : "all";
      b.title = i ? groups[i - 1].name : "All stocks";
      b.setAttribute("aria-label", b.title);
      b.setAttribute("aria-pressed", String(id === active));
    });
    more.replaceChildren(new Option("More ▾", ""));
    const overflow = groups.slice(2);
    for (const g of overflow) more.append(new Option(g.name, g.id));
    more.append(new Option("+ New list", "new"));
    if (selected) {
      more.append(new Option("Rename list", "rename"));
      if (overflow.includes(selected)) more.append(new Option("Delete list", "delete"));
    }
    more.value = overflow.some(g => g.id === active) ? active : "";
    more.dataset.active = String(!!more.value);
    activeLabel.textContent = selected?.name || "All stocks";
    activeLabel.title = activeLabel.textContent;
  }
  function createList() {
    const name = window.prompt("New watchlist name", "Watchlist " + (groups.length + 1))?.trim();
    if (!name) return null;
    const group = {id: "list-" + Date.now() + "-" + Math.random().toString(36).slice(2), name: name.slice(0, 60), symbols: []};
    groups.push(group);
    save();
    return group;
  }
  more.addEventListener("change", () => {
    const action = more.value;
    const group = groups.find(g => g.id === active);
    if (action === "new") {
      const created = createList();
      if (created) return select(created.id);
    } else if (action === "rename" && group) {
      const name = window.prompt("Rename watchlist", group.name)?.trim();
      if (name) { group.name = name.slice(0, 60); save(); }
    } else if (action === "delete" && group && groups.indexOf(group) >= 2) {
      if (window.confirm("Delete " + group.name + "?")) {
        groups = groups.filter(g => g !== group); save(); return select("all");
      }
    } else if (groups.some(g => g.id === action)) return select(action);
    controls();
  });
  function openPin(item) {
    picker.replaceChildren(node("h3", "", item.symbol + " · Pin to"));
    for (const g of groups) {
      const label = node("label");
      const input = node("input");
      input.type = "checkbox";
      input.checked = g.symbols.includes(item.symbol);
      input.addEventListener("change", () => {
        g.symbols = input.checked ? [...new Set([...g.symbols, item.symbol])] : g.symbols.filter(s => s !== item.symbol);
        save();
      });
      label.append(input, document.createTextNode(g.name));
      picker.append(label);
    }
    const add = node("button", "", "+ New list");
    add.type = "button";
    add.addEventListener("click", () => {
      const created = createList();
      if (created) { created.symbols.push(item.symbol); save(); picker.close(); }
    });
    const done = node("button", "", "Done");
    done.type = "button";
    done.addEventListener("click", () => picker.close());
    picker.append(add, done);
    picker.showModal();
  }
  picker.addEventListener("close", () => { controls(); paint(); });
  function drawQuote(cell, quote) {
    const price = quote?.price;
    const previous = quote?.previous_close;
    cell.textContent = Number.isFinite(price) ? money.format(price) : "—";
    cell.classList.toggle("up", Number.isFinite(price) && Number.isFinite(previous) && previous > 0 && price > previous);
    cell.classList.toggle("down", Number.isFinite(price) && Number.isFinite(previous) && previous > 0 && price < previous);
    cell.title = Number.isFinite(price) ? "Latest cash/index price · " +
      new Date(quote.as_of * 1000).toLocaleString("en-IN", {timeZone:"Asia/Kolkata"}) + " IST" : "Cash price unavailable";
  }
  function paint() {
    const query = search.value.trim().toLowerCase();
    const group = groups.find(g => g.id === active);
    const members = group ? items.filter(r => group.symbols.includes(r.symbol)) : items;
    const visible = members.filter(r => (r.symbol + " " + (r.company || "")).toLowerCase().includes(query));
    count.textContent = query ? visible.length + " / " + members.length : String(members.length);
    rows.replaceChildren();
    cells.clear();
    for (const item of visible) {
      const row = node("div", "watch-row");
      const button = node("button", "watch-stock");
      button.type = "button";
      button.title = item.company || item.symbol;
      if (item.symbol === current) button.setAttribute("aria-current", "true");
      const price = node("span", "watch-price");
      button.append(node("span", "watch-name", item.symbol), price);
      if (item.cash) cells.set(item.cash, price);
      drawQuote(price, quotes[item.cash]);
      button.addEventListener("click", () => choose(item));
      if (hover) button.addEventListener("mouseenter", () => hover(item));
      const pin = node("button", "watch-pin");
      pin.type = "button";
      pin.dataset.pinned = String(groups.some(g => g.symbols.includes(item.symbol)));
      pin.title = "Pin " + item.symbol;
      pin.setAttribute("aria-label", pin.title);
      pin.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="m11 3 6 6-3 1-3 3-1 3-6-6 3-1 3-3zM7 13l-4 4"/></svg>';
      pin.addEventListener("click", () => openPin(item));
      row.append(button, pin);
      rows.append(row);
    }
    if (!visible.length) rows.append(node("div", "watch-empty", group && !members.length ? "Pin stocks from ALL to build this list." : "No matching stocks."));
  }
  search.addEventListener("input", paint);
  controls();
  let polling = false;
  async function refreshQuotes() {
    if (!document.hidden && root.isConnected) {
      try {
        const response = await fetch("/api/chart-quotes", {cache:"no-store", signal:AbortSignal.timeout(3000)});
        if (response.ok) {
          const fresh = await response.json();
          for (const [id, q] of Object.entries(fresh)) {
            if (!quotes[id] || q.as_of >= quotes[id].as_of) quotes[id] = q;
          }
          for (const [id, cell] of cells) drawQuote(cell, quotes[id]);
        }
      } catch {}
    }
    setTimeout(refreshQuotes, 2000);
  }
  return {
    startQuotes() {
      if (!polling) { polling = true; refreshQuotes(); }
    },
    set(list, symbol) {
      const next = list.map(i => i.symbol + ":" + i.instrument).join("|");
      if (next === signature && current === symbol) return;
      current = symbol;
      signature = next;
      items = list;
      paint();
    }
  };
};
