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
  const title = document.createElement("div");
  title.className = "watch-title";
  const label = document.createElement("strong");
  label.textContent = "Watchlist";
  const count = document.createElement("span");
  count.className = "watch-count";
  title.append(label, count);
  const search = document.createElement("input");
  search.className = "watch-search";
  search.type = "search";
  search.placeholder = "Search stocks";
  search.setAttribute("aria-label", "Search watchlist");
  const rows = document.createElement("div");
  rows.className = "watch-rows";
  root.classList.add("watchlist");
  root.replaceChildren(title, search, rows);
  let items = [], current = "", signature = "";
  function paint() {
    const query = search.value.trim().toLowerCase();
    const visible = items.filter(r => (r.symbol + " " + (r.company || "")).toLowerCase().includes(query));
    count.textContent = query ? visible.length + " / " + items.length : String(items.length);
    rows.replaceChildren();
    for (const item of visible) {
      const button = document.createElement("button");
      button.type = "button";
      button.title = item.company || item.symbol;
      if (item.symbol === current) button.setAttribute("aria-current", "true");
      const name = document.createElement("span");
      name.className = "watch-name";
      name.textContent = item.symbol;
      button.append(name);
      if (item.benchmark) {
        const detail = document.createElement("small");
        detail.textContent = "Index";
        button.append(detail);
      }
      button.addEventListener("click", () => choose(item));
      if (hover) button.addEventListener("mouseenter", () => hover(item));
      rows.append(button);
    }
  }
  search.addEventListener("input", paint);
  return {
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
