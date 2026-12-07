"use strict";



const get = id => document.getElementById(id);

const instrument = get("instrument");

const interval = get("interval");

const mode = get("oi-mode");

const dataset = get("dataset");

const reductionToggle = get("reduction-average");

const gapToggle = get("gap-zones");

const canvas = get("plot");



const params = new URLSearchParams(location.search);

const full = location.pathname === "/chart";

const preview = location.pathname === "/preview";

const selectedDay = params.get("day");

const selectedSlot = params.get("slot");

const compact = new Intl.NumberFormat("en-IN", {notation: "compact", maximumFractionDigits: 2});

const standard = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 6});

const clock = new Intl.DateTimeFormat("en-IN", {timeZone: "Asia/Kolkata", hour: "2-digit",

  minute: "2-digit", hourCycle: "h23"});

const dateTime = new Intl.DateTimeFormat("en-IN", {timeZone: "Asia/Kolkata", day: "2-digit",

  month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});

const tradeClock = new Intl.DateTimeFormat("en-IN", {timeZone: "Asia/Kolkata", hour: "2-digit",

  minute: "2-digit", second: "2-digit", hourCycle: "h23"});

const colours = {up: "#26a69a", down: "#ef5350", axis: "#a3b3c6", grid: "#26374a",

  vwap: "#c1a1ff", pd: "#ffce7a", oi: "#75d3ee", avg: "#ebad66", mainAdd: "#5b9cf6",

  mainAvg: "rgba(224,227,235,.75)", mainVwap: "rgba(141,136,90,.75)", reductionAvg: "#ef857e",

  outlineUp: "#39ff88", outlineDown: "#ff4fd8", glow: "rgba(255,214,0,.03)",
  gapUp: "rgba(38,166,154,.1)", gapDown: "rgba(239,83,80,.1)"};

const state = {items: [], symbol: null, bars: [], request: 0, loading: false};

document.body.classList.toggle("popout", full);

document.body.classList.toggle("preview", preview);

get("pop").hidden = full;

get("fullscreen").hidden = !full || !document.fullscreenEnabled;

const liveLink = get("go-live");
const liveQuery = new URLSearchParams(params);
liveQuery.delete("day");
liveQuery.delete("slot");
liveLink.href = "/chart?" + liveQuery;
liveLink.hidden = !selectedDay && selectedSlot == null;
if (preview) {
  liveLink.target = "_blank";
  liveLink.rel = "noopener";
}

if (params.has("interval")) interval.value = params.get("interval");

if (!interval.value) interval.value = "3";

let preferredMode = ["main", "oi", "doi", "fpDoi"].includes(params.get("oi")) ? params.get("oi") : "main";

let preferredDataset = "main";

reductionToggle.checked = params.get("reductions") === "1";

gapToggle.checked = params.get("gaps") !== "0";



const display = value => value == null ? "—" : typeof value === "number" ? standard.format(value) : value;

const finite = value => typeof value === "number" && Number.isFinite(value);

const formatTime = value => dateTime.format(new Date(value * 1000));



async function api(path, signal = AbortSignal.timeout(45000)) {

  const response = await fetch(path, {cache: "no-store", signal});

  const result = await response.json();

  if (!response.ok) throw new Error(result.error);

  return result;

}



function updateLink() {

  const query = new URLSearchParams({instrument: instrument.value, interval: interval.value, oi: preferredMode});

  if (reductionToggle.checked) query.set("reductions", "1");

  if (!gapToggle.checked) query.set("gaps", "0");

  liveLink.href = "/chart?" + query;

  if (selectedDay) query.set("day", selectedDay);

  if (selectedSlot != null) query.set("slot", selectedSlot);

  get("pop").href = "/chart?" + query;

  history.replaceState(null, "", location.pathname + "?" + query);

}



const watch = window.PulseWatchlist(get("chart-watchlist"), item => {

  if (state.symbol === item.symbol) return;

  selectSymbol(item);

  reloadSelection();

});



function selectSymbol(item, active = item.instrument) {

  state.symbol = item.symbol;

  instrument.replaceChildren();

  for (const r of item.instruments) {

    instrument.add(new Option(r.expiry ? r.symbol + " · Futures" : r.symbol + " · Cash", r.id));

  }

  instrument.value = active;
  updateSymbolLabel();

  watch.set(state.items, state.symbol);

}



async function loadInstruments() {

  state.items = await api("/api/watchlist");

  const active = instrument.value || params.get("instrument");

  const item = state.items.find(group => group.instruments.some(r => r.id === active)) ||

    state.items.find(group => group.symbol === "SBIN") || state.items[0];

  if (!item) {

    instrument.add(new Option("Waiting for Kite instruments", ""));

    get("empty").textContent = "Kite instruments will appear after sign-in.";

    return false;

  }

  const selected = item.instruments.some(r => r.id === active) ? active : item.instrument;

  selectSymbol(item, selected);

  updateLink();

  return true;

}



let chartController, priceReadAt = 0, fullReadAt = 0, latestPrices = [], chartComplete = false;
function followsMarket() {
  return selectedSlot == null && (!selectedDay || selectedDay === new Intl.DateTimeFormat(
    'sv-SE', {timeZone:'Asia/Kolkata'}).format(new Date()));
}
function mergePrices(history, prices) {
  const rows = new Map(history.map(b => [b.time, b]));
  const changed = [];
  for (const p of prices) {
    const old = rows.get(p.time);
    // Cash OI comes from the indicator response's dated futures legs.
    const fields = {...p};
    if (!instrument.value.startsWith("NFO:") && old) delete fields.oi;
    if (old && Object.keys(fields).every(k => old[k] === fields[k])) continue;
    const bar = {...old, ...fields};
    rows.set(p.time, bar);
    changed.push(bar);
  }
  if (!changed.length) return {bars: history, changed};
  return {bars: [...rows.values()].sort((a,b) => a.time - b.time), changed};
}
async function pollPrices() {
  const id = instrument.value, tf = interval.value, selection = selectionGeneration;
  if (id && followsMarket() && !document.hidden) {
    try {
      const price = await api('/api/prices?' + new URLSearchParams({instrument:id, interval:tf}));
      if (selection === selectionGeneration && price.bars.length && price.readAt >= fullReadAt) {
        priceReadAt = price.readAt;
        latestPrices = price.bars;
        const lastTime = state.bars.at(-1)?.time;
        const {bars, changed} = mergePrices(state.bars, latestPrices);
        if (changed.length) {
          state.bars = bars;
          get('empty').hidden = true;
          applyBars(changed);
          // A new candle means the previous one has closed: fetch its indicators straight away.
          if (lastTime != null && bars.at(-1).time > lastTime) refreshIndicators();
        }
      }
    } catch { /* The full request also reports availability. */ }
  }
  setTimeout(pollPrices, 2000);
}
let selectionGeneration = 0, mainUnavailable = false, indicatorsBusy = false;
function requestedDataset() {
  // Only the pop-out chart shows the data window; the preview needs no data-window set.
  if (!full) return "main";
  return preferredDataset === "main" && mainUnavailable ? "screener" : preferredDataset;
}
function chartQuery(extra = {}) {
  const query = new URLSearchParams({instrument: instrument.value, interval: interval.value,
    dataset: requestedDataset(), ...extra});
  if (selectedDay) query.set("day", selectedDay);
  if (selectedSlot != null) query.set("slot", selectedSlot);
  return query;
}
async function refreshIndicators() {
  if (indicatorsBusy || !chartComplete || !state.bars.length) return;
  indicatorsBusy = true;
  const selection = selectionGeneration, request = state.request;
  // Re-read the last few minutes: Kite history replaces live candles about two minutes after they close.
  const since = state.bars.at(-1).time - Math.max(6 * 60, 2 * 60 * Number(interval.value));
  try {
    const data = await api("/api/chart?" + chartQuery({since}));
    if (selection !== selectionGeneration || request !== state.request) return;
    fullReadAt = Math.max(fullReadAt, data.readAt);
    let fresh = data.bars;
    if (fresh.length && priceReadAt > data.readAt) {
      fresh = mergePrices(fresh, latestPrices.filter(p => p.time >= fresh[0].time)).bars;
    }
    if (data.since == null) {
      // A server without incremental replies sends every candle.
      state.bars = fresh;
      draw();
      return;
    }
    const rows = new Map(state.bars.map(b => [b.time, b]));
    for (const bar of fresh) rows.set(bar.time, bar);
    state.bars = [...rows.values()].sort((a, b) => a.time - b.time);
    applyBars(fresh);
  } catch { /* The next refresh retries. */ } finally {
    indicatorsBusy = false;
  }
}
async function loadChart() {

  if (!instrument.value) return;

  const request = ++state.request;
  chartController?.abort();
  chartController = new AbortController();
  const signal = AbortSignal.any([chartController.signal, AbortSignal.timeout(60000)]);
  state.loading = true;

  const query = chartQuery();
  const requested = query.get("dataset");

  try {

    if (!state.bars.length) {
      try {
        const price = await api("/api/prices?" + query, signal);
        if (state.request !== request) return;
        if (price.bars.length) {
          state.bars = price.bars;
          get("empty").hidden = true;
          get("contract-context").textContent = price.instrument.symbol;
          get("chart-update").textContent = "Loading indicators and earlier candles…";
          draw();
        }
      } catch (error) {
        if (signal.aborted) throw error;
      }
    }
    if (state.request !== request) return;
    const data = await api("/api/chart?" + query, signal);

    if (state.request !== request) return;

    fullReadAt = data.readAt;
    state.bars = priceReadAt > fullReadAt ? mergePrices(data.bars, latestPrices).bars : data.bars;
    chartComplete = true;
    get("chart-update").textContent = "";

    mode.querySelector('[value="main"]').disabled = !data.mainAvailable;

    dataset.querySelector('[value="main"]').disabled = !data.mainAvailable;

    mode.value = data.mainAvailable || preferredMode !== "main" ? preferredMode : "oi";

    dataset.value = data.mainAvailable || preferredDataset !== "main" ? preferredDataset : "screener";
    mainUnavailable = !data.mainAvailable;
    if (full && data.since !== undefined && dataset.value !== requested) setTimeout(loadChart);

    get("empty").hidden = state.bars.length > 0;

    get("empty").textContent = selectedDay ? "No Kite candles available for " + selectedDay + "." : "Waiting for Kite one-minute candles.";

    const spec = data.instrument;

    const session = (selectedDay ? " · " + selectedDay : "") + (selectedSlot != null ? " · Selected scan" : "");

    const cycle = data.expiryCycleStart ? ` · Expiry cycle from ${data.expiryCycleStart}` : "";

    get("contract-context").textContent = spec.expiry

      ? spec.symbol + " · Expiry " + spec.expiry + session : spec.symbol + " · Cash price with dated futures OI" + cycle + session;

    const delivery = data.delivery;

    get("delivery").textContent = delivery?.average != null

      ? "20-session delivery average " + display(delivery.average) + "% · through " + delivery.through

      : "20-session delivery average —";

    draw();

  } catch (error) {

    if (state.request !== request) return;

    if (state.bars.length) {
      get("chart-update").textContent = "Showing last loaded candles. Retrying…";
    } else {
      get("empty").hidden = false;
      get("empty").textContent = error.name === "TimeoutError" ? "The chart request timed out. Retrying…" : error.message;
    }
  } finally {
    if (state.request === request) state.loading = false;
  }

}



async function loadStatus() {

  try {

    const status = await api("/api/status?feed=1");

    const collector = status.collector || {};

    const stage = collector.stage?.replaceAll("_", " ") || "idle";

    const time = collector.last_exchange_ist?.slice(11, 19);

    const count = collector.subscribed ? " · " + (collector.instruments_seen || 0) + "/" + collector.subscribed : "";

    get("feed").textContent = "Collector " + stage + (time ? " · " + time + " IST" : "") + count;

  } catch {

    get("feed").textContent = "Local service unavailable";

  }

}



const L = window.LightweightCharts;
const chart = L.createChart(canvas, {
  autoSize: true,
  layout: {background: {type: 'solid', color: '#131722'}, textColor: '#b2b5be',
    panes: {separatorColor: '#363a45', enableResize: true}},
  grid: {vertLines: {color: '#202431'}, horzLines: {color: '#202431'}},
  rightPriceScale: {borderColor: '#363a45'},
  timeScale: {timeVisible: true, secondsVisible: false, rightOffset: 4, borderColor: '#363a45',
    tickMarkFormatter: (stamp, type) => type <= 2 ? dateTime.format(new Date(stamp * 1000)).split(',')[0] : clock.format(new Date(stamp * 1000))},
  localization: {locale: 'en-IN', timeFormatter: formatTime},
  crosshair: {mode: L.CrosshairMode.Normal}
});
const priceSeries = chart.addSeries(L.CandlestickSeries, {upColor: colours.up, downColor: colours.down,
  wickUpColor: colours.up, wickDownColor: colours.down, borderVisible: true,
  borderUpColor: colours.up, borderDownColor: colours.down});
const oiSeries = chart.addSeries(L.HistogramSeries, {priceFormat: {type: 'volume'}, priceLineVisible: false}, 1);
chart.panes()[0].setStretchFactor(3);
function overlay(color, pane = 0, options = {}) {
  return chart.addSeries(L.LineSeries, {color, lineWidth: 1, priceLineVisible: false,
    lastValueVisible: false, ...options}, pane);
}
const vwapSeries = overlay(colours.vwap);
const priorSeries = overlay(colours.pd, 0, {lineStyle: L.LineStyle.Dashed});
const oicSeries = overlay('#8eb5ff', 0, {lineStyle: L.LineStyle.Dashed});
const tradeDots = overlay('#fff', 0, {lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2});
const avgSeries = overlay(colours.mainAvg, 1);
const reductionSeries = overlay(colours.reductionAvg, 1);
let byTime = new Map(), hoverTime = null, displayedBar, displayedDataset, displayedMode, displayedReduction;
let lastDrawnTime = null;

// Price gaps (same rule as TradingView's Gaps indicator): an up gap is a candle whose low is above
// the previous high; a down gap is a candle whose high is below the previous low. The empty band is
// shaded from the previous candle. A later candle that trades into it fills that part, and only the
// part that is still untraded carries on to the right, until price has traded across all of it.
function findGaps(bars) {
  const zones = [], open = [];
  for (let i = 1; i < bars.length; i++) {
    const prev = bars[i - 1], bar = bars[i];
    if (!finite(bar.low) || !finite(bar.high)) continue;
    for (let j = open.length - 1; j >= 0; j--) {
      const zone = open[j];
      const top = zone.up ? Math.min(zone.top, bar.low) : zone.top;
      const bottom = zone.up ? zone.bottom : Math.max(zone.bottom, bar.high);
      if (top === zone.top && bottom === zone.bottom) continue;
      zone.end = i;
      if (top <= bottom) { open.splice(j, 1); continue; }
      open[j] = {from: i, top, bottom, up: zone.up, end: null};
      zones.push(open[j]);
    }
    if (!finite(prev.low) || !finite(prev.high)) continue;
    let zone = null;
    if (bar.low > prev.high) zone = {from: i - 1, top: bar.low, bottom: prev.high, up: true, end: null};
    else if (bar.high < prev.low) zone = {from: i - 1, top: prev.low, bottom: bar.high, up: false, end: null};
    if (zone) { zones.push(zone); open.push(zone); }
  }
  return zones;
}
class GapZones {
  constructor() {
    this.zones = [];
    this.visible = true;
    this.views = [{zOrder: () => "bottom", renderer: () => this.renderer()}];
  }
  attached({chart, series, requestUpdate}) { this.chart = chart; this.series = series; this.requestUpdate = requestUpdate; }
  detached() { this.requestUpdate = null; }
  paneViews() { return this.views; }
  set(bars) { this.zones = findGaps(bars); this.requestUpdate?.(); }
  show(visible) { this.visible = visible; this.requestUpdate?.(); }
  renderer() {
    if (!this.visible || !this.zones.length || !this.chart) return null;
    return {draw: target => target.useMediaCoordinateSpace(({context, mediaSize}) => {
      const time = this.chart.timeScale(), range = time.getVisibleLogicalRange();
      if (!range) return;
      for (const zone of this.zones) {
        if ((zone.end != null && zone.end < range.from) || zone.from > range.to) continue;
        const x1 = time.logicalToCoordinate(zone.from);
        const x2 = zone.end == null ? mediaSize.width : time.logicalToCoordinate(zone.end);
        const y1 = this.series.priceToCoordinate(zone.top), y2 = this.series.priceToCoordinate(zone.bottom);
        if (x1 == null || x2 == null || y1 == null || y2 == null) continue;
        context.fillStyle = zone.up ? colours.gapUp : colours.gapDown;
        context.fillRect(x1, Math.min(y1, y2), Math.max(1, x2 - x1), Math.max(1, Math.abs(y2 - y1)));
      }
    })};
  }
}
const gaps = new GapZones();
gaps.visible = gapToggle.checked;
priceSeries.attachPrimitive(gaps);
function inspect(bar) {
  if (displayedBar === bar && displayedDataset === dataset.value && displayedMode === mode.value &&
      displayedReduction === reductionToggle.checked) return;
  displayedBar = bar; displayedDataset = dataset.value; displayedMode = mode.value;
  displayedReduction = reductionToggle.checked;
  showMetrics(bar);
  get('chart-ohlc').textContent = bar ? ['open','high','low','close'].map(
    k => k[0].toUpperCase() + ' ' + display(bar[k])).join('   ') : '';
}
chart.subscribeCrosshairMove(event => {
  hoverTime = event.time;
  inspect(byTime.get(hoverTime) || state.bars.at(-1));
});
function seriesSpecs() {
  const main = mode.value === 'main';
  const average = main ? interval.value === '3' : mode.value === 'fpDoi';
  const value = (read, color) => b => {
    const v = read(b);
    return finite(v) ? {time: b.time, value: v, ...(color ? {color: color(b, v)} : {})} : {time: b.time};
  };
  return [
    [priceSeries, b => {
      const up = b.close >= b.open, color = up ? colours.up : colours.down;
      return {time:b.time, open:b.open, high:b.high, low:b.low, close:b.close,
        color: (b.provisional || !b.closed) ? color + 'aa' : color,
        wickColor: main && b.main?.glow ? "#ffd600" : color,
        borderColor: main && b.main?.outline ? (up ? colours.outlineUp : colours.outlineDown) : color};
    }],
    [oiSeries, value(b => main ? b.main?.addition : b[mode.value], (b,v) =>
      main ? (b.main?.unusual ? colours.mainAdd : b.main?.steady ? '#477cb8' : '#354969') :
        mode.value === 'oi' ? colours.oi : v < 0 ? colours.down : colours.up)],
    [vwapSeries, value(b => main ? null : b.vwap)],
    [priorSeries, value(b => main ? b.main?.previousVwap : b.pdVwap)],
    [oicSeries, value(b => b.oic)],
    [tradeDots, value(b => b.heaviestTrade?.price)],
    [avgSeries, value(b => average ? (main ? b.main?.oiAverage ?? b.main?.oiSeedMean : b.avgAddition) : null)],
    [reductionSeries, value(b => average && main && reductionToggle.checked ? b.main?.reductionAverage ?? b.main?.reductionSeedMean : null)],
  ];
}
function draw() {
  const bars = state.bars, main = mode.value === 'main';
  const average = main ? interval.value === '3' : mode.value === 'fpDoi';
  const range = chart.timeScale().getVisibleRange();
  const historyPosition = range && lastDrawnTime != null && range.to < lastDrawnTime;
  const firstPaint = lastDrawnTime == null && bars.length;
  byTime = new Map(bars.map(bar => [bar.time, bar]));
  for (const [series, point] of seriesSpecs()) series.setData(bars.map(point));
  lastDrawnTime = bars.length ? bars.at(-1).time : null;
  gaps.set(bars);
  get('reduction-setting').hidden = !main;
  document.body.classList.toggle('main-chart', main);
  document.body.classList.toggle('hide-average', !average);
  if (firstPaint) {
    chart.timeScale().setVisibleLogicalRange({from: Math.max(-1, bars.length - (full ? 120 : 75)), to: bars.length + 3});
  } else if (historyPosition && bars.length) chart.timeScale().setVisibleRange(range);
  inspect(byTime.get(hoverTime) || bars.at(-1));
}
// Live changes touch one or two candles: update those points instead of re-sending every series.
function applyBars(changed) {
  if (!changed.length) return;
  if (lastDrawnTime == null || changed.length > 60 ||
      changed.some(b => b.time < lastDrawnTime && !byTime.has(b.time))) {
    draw();
    return;
  }
  const specs = seriesSpecs();
  try {
    for (const b of [...changed].sort((x, y) => x.time - y.time)) {
      const older = b.time < lastDrawnTime;
      for (const [series, point] of specs) series.update(point(b), older);
      byTime.set(b.time, b);
      if (!older) lastDrawnTime = b.time;
    }
  } catch {
    draw();
    return;
  }
  gaps.set(state.bars);
  inspect(byTime.get(hoverTime) || state.bars.at(-1));
}

function showMetrics(bar) {

  const list = get("metrics");

  const summary = get("bar-summary");

  const main = bar?.main;

  const mainSelected = mode.value === "main" && main;

  const status = get("main-status");

  status.replaceChildren();

  status.hidden = !mainSelected;

  list.replaceChildren();

  if (!bar) {

    summary.textContent = "—";

    return;

  }

  const quality = !bar.closed ? "Forming" : bar.provisional ? "Provisional · WebSocket" : "Kite history";

  summary.textContent = formatTime(bar.time) + " · " + quality + " · " + bar.minutes + "/" + bar.expected + " minutes";

  if (mainSelected) {

    const values = [

      ["Bar vol", main.statusVolume, "#00acc1"], ["EMA ΔOI", main.oiAverage, "#61ddf0"],

      ["ΔOI", main.statusDelta, "#f1f51a"], ["EMA OV", main.ovAverage, "#9c6ea4", true],

      ["OV ratio", main.statusOv, "#eef569", true],

    ];

    if (main.oiAverage == null && main.oiSeedMean != null) {

      values[1] = ["ΔOI seed mean", main.oiSeedMean, "#61ddf0"];

    }

    if (reductionToggle.checked) {

      values.push([main.reductionAverage == null ? "Reduction seed mean" : "Reduction EMA",

        main.reductionAverage ?? main.reductionSeedMean, colours.reductionAvg]);

    }

    for (const [label, value, colour, percent] of values) {

      const cell = document.createElement("span");

      cell.style.color = colour;

      const formatted = finite(value) ? percent ? `${Math.round(value)}%` : compact.format(value) : "—";

      cell.textContent = `${label} ${formatted}`;

      status.append(cell);

    }

    summary.textContent += main.oiAverage == null ? ` · EMA seeding ${main.samples}/${main.requiredSamples}`

      : ` · Steady ${main.steadyCount} · Unusual ${main.unusualCount}`;

  }

  if (!full) return;

  get("metrics").setAttribute("aria-label", dataset.value === "footprint" ? "Footprint trade-side values are unavailable from Kite" : "Selected candle values");

  const fields = {"Open": bar.open, "High": bar.high, "Low": bar.low, "Close": bar.close,

    "Open interest": bar.oi, "Previous-day VWAP": dataset.value === "main" ? main?.previousVwap : bar.pdVwap};

  if (dataset.value === "main" && main) {

    Object.assign(fields, {"ΔOI": main.delta, "Futures volume": main.futuresVolume, "OV ratio %": main.ov,

      "3-min EMA ΔOI": main.oiAverage, "3-min EMA OV %": main.ovAverage, "EMA through": main.baselineThrough,

      "Usable 3-min slots": `${main.observedSlots}/${main.slots}`, "Slots with both legs": `${main.matchedSlots}/${main.slots}`,

      "Slots needed": main.requiredSlots, "Steady slots": main.steadyHits, "Unusual slots": main.unusualHits,

      "Glow slots": main.glowHits, "Steady candles today": main.oiAverage == null ? null : main.steadyCount,

      "Unusual candles today": main.oiAverage == null ? null : main.unusualCount,

      "Candles counted today": main.countedCandles, "OI data": main.provisional ? "Partial or provisional" : "Kite history"});

    if (reductionToggle.checked) {

      Object.assign(fields, {"3-min reduction EMA": main.reductionAverage, "Reduction seed mean": main.reductionSeedMean,

        "Reduction samples": main.reductionSamples});

    }

  } else {

    Object.assign(fields, bar[dataset.value]);

  }

  if (bar.heaviestTrade) {

    Object.assign(fields, {"Heaviest live trade price": bar.heaviestTrade.price,

      "Reported trade quantity": bar.heaviestTrade.quantity,

      "Trade time (IST)": tradeClock.format(new Date(bar.heaviestTrade.time * 1000))});

  }

  for (const [key, value] of Object.entries(fields)) {

    const name = document.createElement("dt"), cell = document.createElement("dd");

    name.textContent = key;

    cell.textContent = display(value);

    list.append(name, cell);

  }

}



function resetView() {
  const n = state.bars.length;
  if (n) chart.timeScale().setVisibleLogicalRange({from: n - (full ? 120 : 75), to: n + 4});
  else draw();
}

function updateSymbolLabel() {
  const label = instrument.selectedOptions[0]?.textContent || '';
  get('chart-symbol').textContent = label.split(' · ')[0] + ' · ' + interval.value + 'm · ' +
    (instrument.value.startsWith('NFO:') ? 'NFO' : 'NSE');
}
function syncIntervals() {
  for (const button of get('timeframes').children) {
    button.setAttribute('aria-pressed', String(button.value === interval.value));
  }
}
for (const option of interval.options) {
  const button = document.createElement('button');
  button.type = 'button';
  button.value = option.value;
  button.textContent = option.value + 'm';
  button.onclick = () => {
    if (interval.value === button.value) return;
    interval.value = button.value;
    reloadSelection();
  };
  get('timeframes').append(button);
}
syncIntervals();

function reloadSelection() {
  syncIntervals();
  updateSymbolLabel();
  selectionGeneration++; priceReadAt = fullReadAt = 0; latestPrices = []; chartComplete = false; hoverTime = null;
  mainUnavailable = false;

  state.bars = [];
  get("chart-update").textContent = "";
  get("empty").hidden = false;
  get("empty").textContent = "Loading candles…";

  resetView();

  updateLink();

  loadChart();

}



get('side-toggle').hidden = !full;
get('side-toggle').onclick = () => {
  const active = document.body.classList.toggle('data-open');
  get('side-toggle').setAttribute('aria-pressed', String(active));
};
instrument.addEventListener("change", reloadSelection);

interval.addEventListener("change", reloadSelection);

mode.addEventListener("change", () => { preferredMode = mode.value; updateLink(); draw(); });

dataset.addEventListener("change", () => {
  preferredDataset = dataset.value;
  // Each reply carries one data-window set, so a different set is fetched.
  if (full && chartComplete) loadChart(); else draw();
});
gapToggle.addEventListener("change", () => { gaps.show(gapToggle.checked); updateLink(); });

reductionToggle.addEventListener("change", () => { updateLink(); draw(); });

get("reset").addEventListener("click", resetView);

get("fullscreen").addEventListener("click", async () => {

  if (document.fullscreenElement) await document.exitFullscreen();

  else await document.documentElement.requestFullscreen();

});

canvas.addEventListener('keydown', event => {
  const range = chart.timeScale().getVisibleLogicalRange();
  if (!range || !['+', '-', 'ArrowLeft', 'ArrowRight'].includes(event.key)) return;
  event.preventDefault();
  const span = range.to - range.from;
  if (event.key === '+' || event.key === '-') {
    chart.timeScale().setVisibleLogicalRange({from: range.to - span * (event.key === '+' ? 0.8 : 1.25), to: range.to});
  } else {
    const index = (hoverTime == null ? state.bars.length - 1 : state.bars.findIndex(b => b.time === hoverTime));
    const b = state.bars[Math.max(0, Math.min(state.bars.length - 1, index + (event.key === 'ArrowLeft' ? -1 : 1)))];
    if (b) { hoverTime = b.time; chart.setCrosshairPosition(b.close, b.time, priceSeries); inspect(b); }
  }
});
async function refreshChart() {

  try {

    if (!instrument.value || !state.items.some(item => item.resolved)) await loadInstruments();
    if (!document.hidden && !state.loading) {
      if (!chartComplete) await loadChart();
      else if (followsMarket()) await refreshIndicators();
    }

  } catch (error) {

    get("empty").textContent = error.name === "TimeoutError" ? "The chart request timed out. Retrying…" : error.message;

  }

  setTimeout(refreshChart, chartComplete ? 15000 : 3000);

}

async function refreshCoverage() {
  try {
    const status = await api("/api/status");
    get("coverage").textContent = status.requests

      ? "Kite history " + display(status.requests) + " request windows · " + display(status.failed_requests) + " failed"

      : "Waiting for Kite minute history";

  } catch {
    get("coverage").textContent = "History coverage unavailable";
  }
  setTimeout(refreshCoverage, 60000);
}

async function refreshStatus() {
  await loadStatus();
  setTimeout(refreshStatus, 10000);
}

refreshChart();
pollPrices();
refreshStatus();
refreshCoverage();

