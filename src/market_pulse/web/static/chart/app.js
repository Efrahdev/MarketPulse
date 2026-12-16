"use strict";
// Market Pulse chart: 3-, 15- and 75-minute bars from the local service, drawn with Lightweight Charts.
// The service keeps the bars pre-built (web/bar_store.py). This page loads one page of bars once,
// then receives only the bars that changed and updates those points in place: pushed by the service
// (/api/stream, Server-Sent Events) on the full chart page, or asked for about once a second (polling,
// also the fallback whenever no stream is open).

(() => {
const $ = id => document.getElementById(id);
const L = window.LightweightCharts;
const Layout = window.PulseChartLayout;
const params = new URLSearchParams(location.search);
const full = location.pathname !== "/preview";
const istDate = new Intl.DateTimeFormat("sv-SE", {timeZone: "Asia/Kolkata"});
const selectedDay = params.get("day");
const selectedSlot = params.get("slot");
const historical = selectedSlot != null || Boolean(selectedDay && selectedDay !== istDate.format(new Date()));
const POLL_MS = 1000;
const IST = 19800;
document.body.classList.toggle("preview", !full);

// ------------------------------------------------------------------ formatting
const price1 = new Intl.NumberFormat("en-IN", {minimumFractionDigits: 1, maximumFractionDigits: 1});
const compact = new Intl.NumberFormat("en-IN", {notation: "compact", maximumFractionDigits: 1});
const whole = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 0});
const clock = new Intl.DateTimeFormat("en-IN", {timeZone: "UTC", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
const dayMonth = new Intl.DateTimeFormat("en-IN", {timeZone: "UTC", day: "numeric", month: "short"});
const monthYear = new Intl.DateTimeFormat("en-IN", {timeZone: "UTC", month: "short", year: "numeric"});
const fullTime = new Intl.DateTimeFormat("en-IN", {timeZone: "UTC", weekday: "short", day: "2-digit",
  month: "short", year: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
const fmtPrice = v => v == null ? "—" : price1.format(v);
const PRICE_FORMAT = {type: "custom", minMove: 0.01, formatter: p => price1.format(p)};
const fmtBig = v => v == null ? "—" : Math.abs(v) >= 1e5 ? compact.format(v) : whole.format(v);
const BIG_FORMAT = {type: "custom", minMove: 1, formatter: v => fmtBig(Math.round(v))};
const fmtPct = v => v == null ? "—" : v.toFixed(1) + "%";
const OV_FORMAT = {type: "custom", minMove: 0.001, formatter: fmtPct};
const COUNT_FORMAT = {type: "custom", minMove: 1, formatter: v => whole.format(Math.abs(Math.round(v)))};
const SHARE_FORMAT = {type: "custom", minMove: 0.1, formatter: v => Math.abs(v).toFixed(0) + "%"};
const BREADTH_FORMAT = {type: "custom", minMove: 0.1, formatter: v => (v > 0 ? "+" : "") + v.toFixed(0)};
const dayOf = t => Math.floor((t + IST) / 86400);
// The library places ticks and day breaks in UTC, so the chart's clock is IST written as UTC.
const toChart = t => t + IST, fromChart = t => t - IST;

// ------------------------------------------------------------------ style (saved in this browser)
const STYLE_KEY = "marketPulse.chartStyle.v1";
const LINE_STYLES = {solid: L.LineStyle.Solid, dashed: L.LineStyle.Dashed, dotted: L.LineStyle.SparseDotted};
const DEFAULTS = {
  canvas: {background: {color: "#131722", opacity: 100}, text: {color: "#b2b5be", opacity: 100},
    grid: {color: "#2a2e39", opacity: 55, style: "solid", visible: true},
    crosshair: {color: "#9598a1", opacity: 100, style: "dashed"}},
  price: {visible: true, type: "candles", up: {color: "#26a69a", opacity: 100}, down: {color: "#ef5350", opacity: 100},
    wickUp: {color: "#26a69a", opacity: 100}, wickDown: {color: "#ef5350", opacity: 100},
    borderUp: {color: "#26a69a", opacity: 100}, borderDown: {color: "#ef5350", opacity: 100},
    line: {color: "#2962ff", opacity: 100}, width: 2, style: "solid", priceLine: true},
  vwap: {visible: true, type: "line", color: {color: "#c77dff", opacity: 100}, width: 2, style: "solid"},
  pdVwap: {visible: true, type: "line", color: {color: "#ffce7a", opacity: 85}, width: 1, style: "dashed"},
  volume: {visible: true, type: "columns", up: {color: "#26a69a", opacity: 35}, down: {color: "#ef5350", opacity: 35},
    width: 2, style: "solid"},
  // OI change: bars below the average fade to `weak` % opacity; above it they strengthen up to full colour at `full` x.
  // placement: "pane" (its own pane under price) or "overlay" (in the price pane on a scale of its own; layout.js).
  doi: {visible: true, placement: "pane", type: "columns", add: {color: "#2f8cff", opacity: 100}, cut: {color: "#ef5350", opacity: 100},
    reductions: false, width: 3, style: "solid", shade: true, weak: 20, full: 2.5},
  doiAvg: {visible: true, type: "step", color: {color: "#e0e3eb", opacity: 80}, width: 1, style: "dashed"},
  ovAvg: {visible: true, type: "step", color: {color: "#d39bff", opacity: 100}, width: 2, style: "solid"},
  ov: {visible: false, type: "line", color: {color: "#d39bff", opacity: 45}, width: 1, style: "solid"},
  // Open interest: by default a thin muted line over price, on its own scale (never min-max normalised onto price).
  oi: {visible: true, placement: "overlay", type: "line", color: {color: "#f7a600", opacity: 70}, width: 1, style: "solid"},
  // OI participation (web/participation.py): F&O stocks with an unusual OI rise (up) or fall (down) per bar: a change at
  // or above the stock's own OI change average for this timeframe, as its own chart shades it.
  // mode "counts" or "percent" (of stocks with usable data); breadth adds 100 x (A - R) / N on a fixed scale.
  part: {visible: true, type: "columns", mode: "counts", breadth: false, add: {color: "#26a69a", opacity: 80},
    cut: {color: "#ef5350", opacity: 80}, line: {color: "#e0e3eb", opacity: 90}, width: 3},
  gaps: {visible: true, up: {color: "#26a69a", opacity: 14}, down: {color: "#ef5350", opacity: 14}},
};
const PLACEMENTS = [["overlay", "Overlay on price"], ["pane", "Separate pane"]];
const lineTypes = [["line", "Line"], ["step", "Step line"], ["area", "Area"], ["columns", "Columns"], ["histogram", "Histogram"]];
// What the style panel offers for each item, in the order it is shown.
const ITEMS = [
  {key: "price", label: "Price", types: [["candles", "Candles"], ["hollow", "Hollow candles"], ["bars", "OHLC bars"], ["line", "Line"], ["area", "Area"]],
    colours: [["up", "Up"], ["down", "Down"], ["wickUp", "Up wick"], ["wickDown", "Down wick"], ["borderUp", "Up border"],
      ["borderDown", "Down border"], ["line", "Line"]], extra: [["priceLine", "Last-price line"]]},
  {key: "vwap", label: "VWAP", types: lineTypes, colours: [["color", "Colour"]], width: true, style: true},
  {key: "pdVwap", label: "Previous-day VWAP", types: lineTypes, colours: [["color", "Colour"]], width: true, style: true},
  {key: "volume", label: "Volume", types: [["columns", "Columns"], ["histogram", "Histogram"], ["line", "Line"], ["area", "Area"]],
    colours: [["up", "Up bar"], ["down", "Down bar"]], width: true, style: true},
  {key: "doi", label: "OI change (addition)", types: [["columns", "Columns"], ["histogram", "Histogram"], ["line", "Line"], ["step", "Step line"], ["area", "Area"]],
    selects: [["placement", "Placement", PLACEMENTS]],
    colours: [["add", "Addition"], ["cut", "Reduction"]], width: true, style: true, extra: [["reductions", "Show reductions"]], shade: true},
  {key: "doiAvg", label: "OI change average (step)", types: lineTypes.slice(0, 2), colours: [["color", "Colour"]], width: true, style: true},
  {key: "ovAvg", label: "OV ratio EMA (with OI change)", types: lineTypes.slice(0, 2), colours: [["color", "Colour"]], width: true, style: true},
  {key: "ov", label: "OV ratio per bar (with OI change)", types: lineTypes.slice(0, 2), colours: [["color", "Colour"]], width: true, style: true},
  {key: "oi", label: "Open interest", types: lineTypes, selects: [["placement", "Placement", PLACEMENTS]],
    colours: [["color", "Colour"]], width: true, style: true},
  {key: "part", label: "OI participation (NIFTY 50: F&O stocks, NIFTY BANK: banks; unusual OI rises vs falls, at or above each stock's own average)", types: [["columns", "Columns"], ["histogram", "Histogram"]],
    selects: [["mode", "Show", [["counts", "Stock counts"], ["percent", "% of stocks with data"]]]],
    colours: [["add", "Unusual OI rise"], ["cut", "Unusual OI fall"], ["line", "Breadth line"]], width: true,
    extra: [["breadth", "Breadth line: 100 × (rises − falls) ÷ stocks with data"]]},
  {key: "gaps", label: "Gap zones", colours: [["up", "Up gap"], ["down", "Down gap"]]},
  {key: "canvas", label: "Canvas", colours: [["background", "Background"], ["text", "Scale text"], ["grid", "Grid lines"], ["crosshair", "Crosshair"]]},
];
const clone = value => JSON.parse(JSON.stringify(value));
function merge(base, saved) {
  if (!saved || typeof saved !== "object" || Array.isArray(saved)) return base;
  for (const key of Object.keys(base)) {
    if (!(key in saved)) continue;
    if (base[key] && typeof base[key] === "object") merge(base[key], saved[key]);
    else if (typeof saved[key] === typeof base[key]) base[key] = saved[key];
  }
  return base;
}
let style = merge(clone(DEFAULTS), (() => { try { return JSON.parse(localStorage.getItem(STYLE_KEY)); } catch { return null; } })());
function saveStyle() { try { localStorage.setItem(STYLE_KEY, JSON.stringify(style)); } catch { /* storage blocked */ } }
function rgba({color, opacity}) {
  const n = parseInt(color.slice(1), 16);
  return `rgba(${n >> 16 & 255},${n >> 8 & 255},${n & 255},${Math.max(0, Math.min(100, opacity)) / 100})`;
}
const solid = tone => rgba({...tone, opacity: 100});

// ------------------------------------------------------------------ thin histogram series
// Lightweight Charts draws histogram series as full-width columns; a thin histogram is a
// narrow bar per point from zero, drawn here as a custom series.
class ThinHistogram {
  constructor() { this.data = null; this.options = null; }
  renderer() { return this; }
  update(data, options) { this.data = data; this.options = options; }
  priceValueBuilder(row) { return [0, row.value]; }
  isWhitespace(row) { return row.value == null; }
  defaultOptions() { return {...L.customSeriesDefaultOptions, color: "#2962ff", lineWidth: 2}; }
  draw(target, toY) {
    const data = this.data, options = this.options;
    if (!data?.visibleRange) return;
    target.useBitmapCoordinateSpace(({context, horizontalPixelRatio: hr, verticalPixelRatio: vr}) => {
      const base = toY(0);
      if (base == null) return;
      const width = Math.max(1, Math.round(options.lineWidth * hr));
      for (let i = data.visibleRange.from; i < data.visibleRange.to; i++) {
        const bar = data.bars[i], y = toY(bar.originalData.value);
        if (y == null) continue;
        const top = Math.round(Math.min(y, base) * vr), bottom = Math.round(Math.max(y, base) * vr);
        context.fillStyle = bar.originalData.color || options.color;
        context.fillRect(Math.round(bar.x * hr) - (width >> 1), top, width, Math.max(1, bottom - top));
      }
    });
  }
}

// ------------------------------------------------------------------ gap zones
// An up gap is a bar whose low is above the previous high; a down gap is a bar whose high is below
// the previous low. A later bar that trades into the band fills that part; only the untraded part
// carries on to the right, until price has traded across all of it.
function findGaps(bars) {
  const zones = [], open = [];
  for (let i = 1; i < bars.length; i++) {
    const prev = bars[i - 1], bar = bars[i], high = bar[2], low = bar[3];
    if (low == null || high == null) continue;
    for (let j = open.length - 1; j >= 0; j--) {
      const zone = open[j];
      const top = zone.up ? Math.min(zone.top, low) : zone.top;
      const bottom = zone.up ? zone.bottom : Math.max(zone.bottom, high);
      if (top === zone.top && bottom === zone.bottom) continue;
      zone.end = i;
      if (top <= bottom) { open.splice(j, 1); continue; }
      open[j] = {from: i, top, bottom, up: zone.up, end: null};
      zones.push(open[j]);
    }
    if (prev[2] == null || prev[3] == null) continue;
    let zone = null;
    if (low > prev[2]) zone = {from: i - 1, top: low, bottom: prev[2], up: true, end: null};
    else if (high < prev[3]) zone = {from: i - 1, top: prev[3], bottom: high, up: false, end: null};
    if (zone) { zones.push(zone); open.push(zone); }
  }
  return zones;
}
class GapZones {
  constructor() { this.zones = []; this.views = [{zOrder: () => "bottom", renderer: () => this.renderer()}]; }
  attached({chart, series, requestUpdate}) { this.chart = chart; this.series = series; this.requestUpdate = requestUpdate; }
  detached() { this.requestUpdate = null; this.series = null; }
  paneViews() { return this.views; }
  set(bars) { this.zones = style.gaps.visible ? findGaps(bars) : []; this.requestUpdate?.(); }
  renderer() {
    if (!this.zones.length || !this.chart || !this.series) return null;
    return {draw: target => target.useMediaCoordinateSpace(({context, mediaSize}) => {
      const time = this.chart.timeScale(), range = time.getVisibleLogicalRange();
      if (!range) return;
      const up = rgba(style.gaps.up), down = rgba(style.gaps.down);
      for (const zone of this.zones) {
        if ((zone.end != null && zone.end < range.from) || zone.from > range.to) continue;
        const x1 = time.logicalToCoordinate(zone.from);
        const x2 = zone.end == null ? mediaSize.width : time.logicalToCoordinate(zone.end);
        const y1 = this.series.priceToCoordinate(zone.top), y2 = this.series.priceToCoordinate(zone.bottom);
        if (x1 == null || x2 == null || y1 == null || y2 == null) continue;
        context.fillStyle = zone.up ? up : down;
        context.fillRect(x1, Math.min(y1, y2), Math.max(1, x2 - x1), Math.max(1, Math.abs(y2 - y1)));
      }
    })};
  }
}

// ------------------------------------------------------------------ chart
const plot = $("plot");
const chart = L.createChart(plot, {
  autoSize: true,
  layout: {attributionLogo: false, fontSize: 11,
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Trebuchet MS', Roboto, Ubuntu, sans-serif",
    panes: {enableResize: true, separatorColor: "#2a2e39", separatorHoverColor: "rgba(41,98,255,.35)"}},
  rightPriceScale: {borderVisible: false, scaleMargins: {top: 0.1, bottom: 0.08}, minimumWidth: 72},
  timeScale: {borderVisible: false, timeVisible: true, secondsVisible: false, rightOffset: 8, barSpacing: 7,
    minBarSpacing: 0.5, enableConflation: true,
    tickMarkFormatter: (t, type) => {
      const d = new Date(t * 1000);
      return type === 0 ? String(d.getUTCFullYear()) : type === 1 ? monthYear.format(d) : type === 2 ? dayMonth.format(d) : clock.format(d);
    }},
  localization: {locale: "en-IN", timeFormatter: t => fullTime.format(new Date(t * 1000))},
  crosshair: {mode: L.CrosshairMode.Normal},
  handleScale: {axisPressedMouseMove: {time: true, price: true}, mouseWheel: true, pinch: true},
});
const gaps = new GapZones();
const series = {}, built = {};
const state = {bars: [], index: new Map(), instrument: null, interval: "3", revision: null, version: null, more: false,
  loadingOlder: false, group: null, items: [], generation: 0, hover: null, meta: null};
const cache = new Map();  // "id|interval" -> last reply, for an instant switch back
// OI participation exists for the NIFTY 50 chart (every configured F&O stock) and the NIFTY BANK chart (the configured
// banks) only. The server names it in the bars reply (instrument.participation: "NIFTY", "BANKNIFTY" or null); on every
// other chart the pane is not drawn, no legend row is shown and nothing is asked.
const partScope = () => state.meta?.participation || null;
// The style the chart is drawn with: the saved style, with the participation pane off where the chart has none. The
// saved choice is kept, so the pane comes back on the next NIFTY 50 or NIFTY BANK chart.
const view = () => partScope() || !style.part.visible ? style : {...style, part: {...style.part, visible: false}};
const partOn = () => view().part.visible;
// Rows per scope and interval: "NIFTY|3" -> Map(bar time -> [t, A, R, U, N, flags]); the denominator per scope.
const participation = {rows: {}, scopes: {}, scope: null, universe: null, mapped: null, ready: null, asOf: null, pending: false};
const partRows = (interval = state.interval, scope = partScope()) => {
  const key = scope + "|" + interval;
  return participation.rows[key] || (participation.rows[key] = new Map());
};
const participationAt = t => Layout.derive(partRows().get(t), style.part.mode, participation.universe);
// The legend's denominator follows the chart on screen.
function partFocus() {
  const scope = partScope(), info = participation.scopes[scope] || {universe: null, mapped: null, ready: null, asOf: null, pending: false};
  Object.assign(participation, {scope}, info);
}

function applyCanvas() {
  const c = style.canvas;
  const grid = {color: rgba(c.grid), style: LINE_STYLES[c.grid.style], visible: c.grid.visible};
  const cross = {color: rgba(c.crosshair), style: LINE_STYLES[c.crosshair.style], labelBackgroundColor: "#2a2e39"};
  chart.applyOptions({layout: {background: {type: "solid", color: rgba(c.background)}, textColor: rgba(c.text)},
    grid: {vertLines: grid, horzLines: grid}, crosshair: {vertLine: cross, horzLine: cross}});
  document.documentElement.style.setProperty("--chart-bg", rgba(c.background));
}
function lineOptions(s, color) {
  return {color, lineWidth: s.width, lineStyle: LINE_STYLES[s.style], crosshairMarkerRadius: 3,
    lineType: s.type === "step" ? L.LineType.WithSteps : L.LineType.Simple};
}
// [series kind, options] for an item in its current style.
function definition(key) {
  if (key === "partAdd" || key === "partCut") {
    const p = style.part, colour = rgba(key === "partAdd" ? p.add : p.cut);
    const base = {priceFormat: p.mode === "percent" ? SHARE_FORMAT : COUNT_FORMAT, lastValueVisible: false, priceLineVisible: false};
    return p.type === "histogram" ? ["thin", {...base, color: colour, lineWidth: p.width}] : [L.HistogramSeries, {...base, color: colour}];
  }
  if (key === "breadth") {
    // Fixed from -100 to +100, so a reading of +40 looks the same on every day and timeframe.
    return [L.LineSeries, {priceScaleId: "breadth", priceFormat: BREADTH_FORMAT, lastValueVisible: false, priceLineVisible: false,
      crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({priceRange: {minValue: -100, maxValue: 100}}),
      ...lineOptions({width: 1, style: "solid", type: "line"}, rgba(style.part.line))}];
  }
  const s = style[key], scaleId = Layout.scale(view(), key).id;
  if (key === "price") {
    const common = {priceLineVisible: s.priceLine, priceLineStyle: L.LineStyle.Dotted, priceLineWidth: 1, lastValueVisible: true,
      priceFormat: PRICE_FORMAT};
    if (s.type === "candles" || s.type === "hollow") {
      return [L.CandlestickSeries, {...common, upColor: s.type === "hollow" ? "rgba(0,0,0,0)" : rgba(s.up), downColor: rgba(s.down),
        wickUpColor: rgba(s.wickUp), wickDownColor: rgba(s.wickDown), borderVisible: true,
        borderUpColor: rgba(s.borderUp), borderDownColor: rgba(s.borderDown)}];
    }
    if (s.type === "bars") return [L.BarSeries, {...common, upColor: rgba(s.up), downColor: rgba(s.down), thinBars: false}];
    const line = {...s, width: s.width, style: s.style, type: "line"};
    if (s.type === "area") {
      return [L.AreaSeries, {...common, lineColor: rgba(s.line), lineWidth: s.width, lineStyle: LINE_STYLES[s.style],
        topColor: rgba({...s.line, opacity: s.line.opacity * 0.3}), bottomColor: rgba({...s.line, opacity: 0})}];
    }
    return [L.LineSeries, {...common, ...lineOptions(line, rgba(s.line))}];
  }
  if (key === "doiAvg") {
    return [L.LineSeries, {priceScaleId: scaleId, priceFormat: BIG_FORMAT, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
      ...lineOptions(s, rgba(s.color))}];
  }
  if (key === "ovAvg" || key === "ov") {
    // Its own scale inside the OI change pane, in the top part, so it never hides the bars.
    return [L.LineSeries, {priceScaleId: "ov", priceFormat: OV_FORMAT, lastValueVisible: false, priceLineVisible: false,
      crosshairMarkerVisible: false, ...lineOptions(s, rgba(s.color))}];
  }
  const tone = key === "volume" ? s.up : key === "doi" ? s.add : s.color, colour = rgba(tone);
  const base = key === "volume" ? {priceScaleId: "volume", priceFormat: BIG_FORMAT, lastValueVisible: false, priceLineVisible: false}
    : key === "oi" || key === "doi" ? {priceScaleId: scaleId, priceFormat: BIG_FORMAT, lastValueVisible: scaleId === "right", priceLineVisible: false}
    : {priceLineVisible: false, lastValueVisible: false, priceFormat: PRICE_FORMAT};
  // Open interest over price is a line: an area or columns would cover the candles.
  if (key === "oi" && scaleId !== "right" && s.type !== "step") return [L.LineSeries, {...base, ...lineOptions({...s, type: "line"}, colour)}];
  if (s.type === "columns") return [L.HistogramSeries, {...base, color: colour}];
  if (s.type === "histogram") return ["thin", {...base, color: colour, lineWidth: s.width}];
  if (s.type === "area") {
    return [L.AreaSeries, {...base, lineColor: colour, lineWidth: s.width, lineStyle: LINE_STYLES[s.style], crosshairMarkerRadius: 3,
      topColor: rgba({...tone, opacity: tone.opacity * 0.3}), bottomColor: rgba({...tone, opacity: 0})}];
  }
  return [L.LineSeries, {...base, ...lineOptions(s, colour)}];
}
const ORDER = ["volume", "price", "pdVwap", "vwap", "doi", "doiAvg", "ovAvg", "ov", "partAdd", "partCut", "breadth", "oi"];
// Panes and scales: layout.js. Price first, then the OI change pane, OI participation and open interest, each only
// while shown in a pane of its own.
const paneOf = key => Layout.paneIndex(view(), key);
const shown = key => Layout.shown(view(), key);
let layoutKey = null;
function dropSeries(key) {
  if (key === "price") series.price.detachPrimitive(gaps);
  chart.removeSeries(series[key]);
  delete series[key]; delete built[key];
}
// Series are re-created when their type or scale changes and re-styled in place otherwise.
function ensureSeries(key) {
  const old = series[key];
  if (!shown(key)) { if (old) dropSeries(key); return; }
  const [kind, options] = definition(key);
  const pane = paneOf(key), {id, margins} = Layout.scale(view(), key);
  if (old && built[key]?.kind === kind && built[key].scale === id) old.applyOptions(options);
  else {
    if (old) dropSeries(key);
    series[key] = kind === "thin" ? chart.addCustomSeries(new ThinHistogram(), options, pane) : chart.addSeries(kind, options, pane);
    built[key] = {kind, scale: id};
    if (key === "price") series.price.attachPrimitive(gaps);
  }
  if (margins) series[key].priceScale().applyOptions({scaleMargins: margins});
}
function applyStyle() {
  applyCanvas();
  // A change of panes (placement, or a pane shown or hidden) rebuilds every series in pane order, so no series is
  // ever moved into a pane that another group still holds.
  const panes = Layout.panes(view()), key = panes.join("|");
  if (key !== layoutKey) {
    for (const name of Object.keys(series)) dropSeries(name);
    for (let i = chart.panes().length - 1; i > 0; i--) chart.removePane(i);
    layoutKey = key;
  }
  for (const name of ORDER) ensureSeries(name);
  const live = chart.panes(), factors = Layout.weights(panes);
  live.forEach((pane, i) => pane.setStretchFactor(factors[i] ?? 1));
  drawAll();
  if (partOn()) loadParticipation();
}

// ------------------------------------------------------------------ bars -> points
// A bar is [time, open, high, low, close, volume, oi, vwap, flags, doi, doiAvg, ov, ovAvg]; flags: 1 closed,
// 2 provisional; doi is the bar's open-interest change, doiAvg its average (MAIN EMA, fixed for the session),
// ov the bar's OV ratio % (change / futures volume) and ovAvg its EMA (fixed for the session).
let prevVwap = new Map();  // session day -> previous session's last VWAP
function indexPrevVwap(bars) {
  prevVwap = new Map();
  let lastDay = null, last = null;
  for (const b of bars) {
    const d = dayOf(b[0]);
    if (d !== lastDay) { if (lastDay != null) prevVwap.set(d, last); lastDay = d; last = null; }
    if (b[7] != null) last = b[7];
  }
}
function point(key, b) {
  const t = toChart(b[0]);
  switch (key) {
    case "price":
      if (b[1] == null) return {time: t};
      return style.price.type === "line" || style.price.type === "area" ? {time: t, value: b[4]}
        : {time: t, open: b[1], high: b[2], low: b[3], close: b[4]};
    case "volume": {
      if (b[5] == null) return {time: t};
      const p = {time: t, value: b[5]};
      if (style.volume.type === "columns" || style.volume.type === "histogram") p.color = rgba(b[4] >= b[1] ? style.volume.up : style.volume.down);
      return p;
    }
    case "oi": return b[6] == null ? {time: t} : {time: t, value: b[6]};
    case "doi": {
      const v = b[9], bars = style.doi.type === "columns" || style.doi.type === "histogram";
      if (v == null) return {time: t};
      if (v < 0 && !style.doi.reductions) return bars ? {time: t} : {time: t, value: 0};
      return bars ? {time: t, value: v, color: rgba(strength(v, b[10]))} : {time: t, value: v};
    }
    case "doiAvg": return b[10] == null ? {time: t} : {time: t, value: b[10]};
    case "ov": return b[11] == null ? {time: t} : {time: t, value: b[11]};
    case "ovAvg": return b[12] == null ? {time: t} : {time: t, value: b[12]};
    case "vwap": return b[7] == null ? {time: t} : {time: t, value: b[7]};
    case "pdVwap": { const v = prevVwap.get(dayOf(b[0])); return v == null ? {time: t} : {time: t, value: v}; }
    case "partAdd": case "partCut": case "breadth": {
      // Drawn only at this chart's own bar times, so the participation pane never adds a time to the axis.
      const d = participationAt(b[0]), v = d && (key === "partAdd" ? d.add : key === "partCut" ? d.cut : d.breadth);
      return v == null ? {time: t} : {time: t, value: v};
    }
  }
  return {time: t};
}
// The colour of one OI change bar. Shaded by strength: |change| / average. Below the average the bar fades to
// the `weak` opacity; from the average up to `full` x it runs from 45% to the colour's own opacity.
function strength(v, avg) {
  const d = style.doi, tone = v >= 0 ? d.add : d.cut;
  if (!d.shade || !(avg > 0)) return tone;
  const r = Math.abs(v) / avg;
  if (r < 1) return {...tone, opacity: Math.min(tone.opacity, d.weak)};
  const k = d.full > 1 ? Math.min(1, (r - 1) / (d.full - 1)) : 1;
  return {...tone, opacity: tone.opacity * (0.45 + 0.55 * k)};
}
function drawAll() {
  indexPrevVwap(state.bars);
  for (const key of Object.keys(series)) series[key].setData(state.bars.map(b => point(key, b)));
  gaps.set(state.bars);
  paintLegend();
}
function reindex() { state.index = new Map(state.bars.map((b, i) => [b[0], i])); }
// Live changes touch one or two bars: update those points in place, nothing else is redrawn.
function applyChanges(changed) {
  if (!changed.length) return;
  changed.sort((a, b) => a[0] - b[0]);
  const lastBefore = state.bars.at(-1)?.[0];
  for (const bar of changed) {
    const i = state.index.get(bar[0]);
    if (i != null) state.bars[i] = bar;
    else if (lastBefore == null || bar[0] > state.bars.at(-1)[0]) { state.index.set(bar[0], state.bars.length); state.bars.push(bar); }
    else { state.bars.push(bar); state.bars.sort((a, b) => a[0] - b[0]); reindex(); drawAll(); return; }
  }
  if (lastBefore != null && dayOf(state.bars.at(-1)[0]) !== dayOf(lastBefore)) { drawAll(); return; }
  const last = state.bars.at(-1)[0];
  try {
    for (const bar of changed) for (const key of Object.keys(series)) series[key].update(point(key, bar), bar[0] < last);
  } catch { drawAll(); return; }
  gaps.set(state.bars);
  if (state.hover == null) paintLegend();
}

// ------------------------------------------------------------------ network
async function getBars(query, signal) {
  const started = performance.now();
  const response = await fetch("/api/bars?" + query, {cache: "no-store", signal});
  const text = await response.text();
  const ms = performance.now() - started;
  const parsing = performance.now();
  const data = JSON.parse(text);
  // Kept off the cached copy's JSON: timing facts for this one reply.
  Object.defineProperty(data, "timing", {value: {net: ms, parse: performance.now() - parsing, bytes: text.length}, enumerable: false});
  if (!response.ok) throw new Error(data.error || "The chart could not be loaded.");
  $("speed").textContent = `${ms < 10 ? ms.toFixed(1) : Math.round(ms)} ms · ${text.length < 1024 ? text.length + " B" : (text.length / 1024).toFixed(1) + " KB"}`;
  return data;
}
function baseQuery(id = state.instrument, interval = state.interval) {
  const q = new URLSearchParams({instrument: id, interval});
  if (selectedDay) q.set("day", selectedDay);
  if (selectedSlot != null) q.set("slot", selectedSlot);
  return q;
}
function remember(key, data) {
  cache.delete(key);
  cache.set(key, data);
  if (cache.size > 30) cache.delete(cache.keys().next().value);
}
let controller = null;
async function load() {
  const id = state.instrument, interval = state.interval, generation = ++state.generation;
  closeStream();
  if (!id) return;
  controller?.abort();
  controller = new AbortController();
  const key = id + "|" + interval, cached = cache.get(key);
  const opened = performance.now();
  if (cached) { show(cached, false); drawn("chart-cached", opened, {iv: interval}); }
  else { $("empty").hidden = false; $("empty").textContent = "Loading bars…"; }
  try {
    const q = baseQuery();
    // A cached copy only needs the bars that changed since it was stored.
    if (cached && !historical) { q.set("version", cached.version); q.set("revision", cached.revision); }
    const data = await getBars(q, controller.signal);
    if (generation !== state.generation) return;
    if (data.kind === "changes") { state.version = data.version; applyChanges(data.bars); store(); }
    else {
      remember(key, data);
      const drawing = performance.now();
      show(data, Boolean(cached));
      drawn("chart-open", opened, {iv: interval, cached: Boolean(cached), net: data.timing?.net, parse: data.timing?.parse,
                                   draw: performance.now() - drawing, bytes: data.timing?.bytes});
    }
    openStream();
    prefetch(id, interval === "3" ? "15" : "3");
  } catch (error) {
    if (error.name === "AbortError" || generation !== state.generation) return;
    if (!state.bars.length) { $("empty").hidden = false; $("empty").textContent = error.message; }
    setTimeout(() => generation === state.generation && load(), 3000);
  }
}
// Time from the user's switch to the frame that shows the bars (measured after the next paint).
function drawn(name, from, extra) {
  requestAnimationFrame(() => setTimeout(() => window.mpPerf?.note(name, performance.now() - from, extra), 0));
}
// A bar that just closed: how long after its end did it reach the screen (local clock)?
function closedLate(changed) {
  const minutes = Number(state.interval);
  for (const bar of changed) {
    const before = state.bars[state.index.get(bar[0])];
    if (!(bar[8] & 1) || !before || before[8] & 1) continue;
    const late = Date.now() / 1000 - (bar[0] + minutes * 60);
    if (late >= 0 && late < 120) window.mpPerf?.note("close-to-screen", late * 1000, {iv: state.interval});
  }
}
// Keep the cached copy in step with what is on screen.
function store() {
  const cached = cache.get(state.instrument + "|" + state.interval);
  if (cached) Object.assign(cached, {bars: state.bars, version: state.version, revision: state.revision, more: state.more});
}
function show(data, keepView) {
  const range = keepView && state.bars.length ? chart.timeScale().getVisibleRange() : null;
  state.bars = data.bars.slice(); reindex();
  state.revision = data.revision; state.version = data.version; state.more = data.more;
  const scope = partScope();
  state.meta = data.instrument;
  partFocus();
  // Moving to or from a chart with participation adds or removes its pane (and applyStyle asks for its rows).
  const moved = partScope() !== scope && style.part.visible;
  if (moved) applyStyle();
  $("empty").hidden = state.bars.length > 0;
  if (!state.bars.length) $("empty").textContent = historical ? `No bars for ${selectedDay || "this day"}.` : "Waiting for Kite one-minute candles.";
  describe();
  drawAll();
  if (range) chart.timeScale().setVisibleRange(range); else resetView();
  if (!moved) loadParticipation();
}
const prefetching = new Set();
function prefetch(id, interval) {
  const key = id + "|" + interval;
  if (!id || cache.has(key) || prefetching.has(key) || historical) return;
  prefetching.add(key);
  fetch("/api/bars?" + baseQuery(id, interval), {cache: "no-store"})
    .then(r => r.ok ? r.json() : null).then(d => { if (d && !cache.has(key)) remember(key, d); })
    .catch(() => {}).finally(() => prefetching.delete(key));
}
// One update, from a poll or a push: a full reply (older sessions were rebuilt) or the changed bars.
function receive(data) {
  if (data.kind === "full") { remember(state.instrument + "|" + state.interval, data); show(data, true); }
  else if (data.version !== state.version || data.bars.length) {
    state.version = data.version;
    $("empty").hidden = true;
    closedLate(data.bars);
    applyChanges(data.bars);
    store();
  }
}
// ------------------------------------------------------------------ OI participation (web/participation.py)
// The same rows for every chart of an interval. Loaded for the sessions on screen, then today's again every 15 s.
const PART_POLL_MS = 15000;
let partTries = 0;
function partQuery(start, end, interval) {
  const q = new URLSearchParams({interval, start, end});
  if (selectedDay) q.set("day", selectedDay);
  if (selectedSlot != null) q.set("slot", selectedSlot);
  if (state.instrument) q.set("instrument", state.instrument);  // a replay is cut exactly as this chart's bars are
  return q;
}
async function loadParticipation(start, end) {
  if (!partOn() || !state.bars.length) return;
  const scope = partScope();
  start = start ?? state.bars[0][0];
  end = end ?? state.bars.at(-1)[0] + 86400;
  try {
    const response = await fetch("/api/participation?" + partQuery(start, end, state.interval), {cache: "no-store"});
    if (!response.ok) return;
    const data = await response.json(), interval = String(data.interval);
    if (data.scope !== scope) return;  // a reply for another chart's universe is never drawn here
    const rows = partRows(interval, scope);
    for (const row of data.rows) rows.set(row[0], row);
    participation.scopes[scope] = {universe: data.universe, mapped: data.mapped, ready: data.ready ?? null, asOf: data.as_of, pending: data.pending};
    if (scope !== partScope()) return;  // the chart changed while this was loading
    partFocus();
    if (interval === state.interval) drawParticipation();
    // Still being built (just after start-up, or older sessions being read): ask again shortly. The first counts wait
    // for every stock's chart (cold, minutes for the 220 on the Windows archive), so it keeps asking, less often.
    if (!data.pending) partTries = 0;
    else if (partTries++ < 200) setTimeout(() => loadParticipation(start, end), partTries <= 40 ? 3000 : 15000);
  } catch { /* The next poll retries. */ }
}
function drawParticipation() {
  for (const key of ["partAdd", "partCut", "breadth"]) if (series[key]) series[key].setData(state.bars.map(b => point(key, b)));
  paintLegend();
}
function pollParticipation() {
  if (!historical && partOn() && state.bars.length && !document.hidden) {
    const last = state.bars.at(-1)[0];
    loadParticipation(dayOf(last) * 86400 - IST, last + 86400);
  }
  setTimeout(pollParticipation, PART_POLL_MS);
}

// Pushed updates. The server sends a ping every 10 s, so a stream quiet for 15 s counts as lost and
// polling takes over until a new stream works. A failed stream is retried after 2, 4 ... 30 s.
let stream = null, streamKey = null, streamSeen = 0, streamFailures = 0;
const STREAM_QUIET_MS = 15000;
function closeStream() {
  if (stream) stream.close();
  stream = null; streamKey = null;
}
function openStream() {
  if (!full || historical || !window.EventSource || document.hidden || !state.instrument || state.version == null) return;
  const key = state.instrument + "|" + state.interval;
  if (stream && streamKey === key) return;
  closeStream();
  const q = baseQuery();
  q.set("version", state.version); q.set("revision", state.revision);
  const generation = state.generation, source = new EventSource("/api/stream?" + q);
  stream = source; streamKey = key; streamSeen = Date.now();
  const alive = () => { streamSeen = Date.now(); streamFailures = 0; };
  source.onmessage = event => {
    alive();
    if (stream === source && generation === state.generation) receive(JSON.parse(event.data));
  };
  source.addEventListener("ping", alive);
  source.onerror = () => {
    if (stream !== source) return;
    closeStream();
    streamFailures += 1;
    setTimeout(openStream, Math.min(30000, 1000 * 2 ** streamFailures));
  };
}
document.addEventListener("visibilitychange", () => (document.hidden ? closeStream() : openStream()));
async function poll() {
  const generation = state.generation;
  const pushed = stream && Date.now() - streamSeen < STREAM_QUIET_MS;
  if (!pushed && !historical && state.instrument && state.version != null && !document.hidden) {
    try {
      const q = baseQuery();
      q.set("version", state.version); q.set("revision", state.revision);
      const data = await getBars(q);
      if (generation === state.generation) receive(data);
    } catch { /* The next poll retries. */ }
  }
  setTimeout(poll, POLL_MS);
}
// Scrolling near the left edge loads the previous page of sessions.
chart.timeScale().subscribeVisibleLogicalRangeChange(range => {
  if (range && range.from < 40 && state.more && !state.loadingOlder && state.bars.length) loadOlder();
});
async function loadOlder() {
  state.loadingOlder = true;
  $("loading-older").hidden = false;
  const generation = state.generation;
  try {
    const q = baseQuery();
    q.set("before", state.bars[0][0]);
    const data = await getBars(q);
    if (generation !== state.generation) return;
    const older = data.bars.filter(b => b[0] < state.bars[0][0]);
    state.more = data.more && older.length > 0;
    if (older.length) {
      const range = chart.timeScale().getVisibleLogicalRange(), first = state.bars[0][0];
      state.bars = older.concat(state.bars); reindex();
      drawAll();
      loadParticipation(older[0][0], first);
      if (range) chart.timeScale().setVisibleLogicalRange({from: range.from + older.length, to: range.to + older.length});
    }
    store();
  } catch { /* Scrolling again retries. */ } finally {
    state.loadingOlder = false;
    $("loading-older").hidden = true;
  }
}

// ------------------------------------------------------------------ legend
const legend = $("legend"), doiLegend = $("doi-legend"), oiLegend = $("oi-legend"), partLegend = $("part-legend");
const signedBig = v => v == null ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmtBig(Math.abs(v));
const fmtStrength = bar => v => v == null ? "—" : signedBig(v) + (bar?.[10] > 0 ? ` · ${(Math.abs(v) / bar[10]).toFixed(1)}× avg` : "");
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
function iconButton(title, glyph, onclick) {
  const b = el("button", "legend-btn", glyph);
  b.type = "button"; b.title = title; b.setAttribute("aria-label", title);
  b.addEventListener("click", event => { event.stopPropagation(); onclick(); });
  return b;
}
function colourOf(key) {
  const s = style[key];
  return key === "volume" || key === "price" ? solid(s.up) : key === "doi" || key === "part" ? solid(s.add) : solid(s.color);
}
function legendRow(key, label, value, fmt) {
  const visible = shown(key);
  const row = el("div", "legend-row" + (visible ? "" : " is-off"));
  const name = el("span", "legend-name", label);
  name.style.setProperty("--swatch", colourOf(key));
  const val = el("span", "legend-value", visible ? fmt(value) : "hidden");
  // Participation keeps the plain text colour: more stocks adding OI is not by itself a bullish reading.
  if (visible && key !== "part") val.style.color = key === "doi" && value < 0 ? solid(style.doi.cut) : colourOf(key);
  row.append(name, val,
    iconButton(visible ? `Hide ${label}` : `Show ${label}`, visible ? "👁" : "◌", () => { style[key].visible = !style[key].visible; saveStyle(); applyStyle(); }),
    iconButton(`${label} style`, "⚙", () => openSettings(key)));
  return row;
}
function hovered() { return (state.hover != null && state.bars[state.index.get(state.hover)]) || state.bars.at(-1); }
// The forming bar may not have every value yet: without a hover the legend shows the latest known one.
function recent(bar, field) {
  if (!bar || bar[field] != null || state.hover != null) return bar?.[field];
  for (let i = state.bars.length - 1, n = 0; i >= 0 && n < 6; i--, n++) if (state.bars[i][field] != null) return state.bars[i][field];
  return null;
}
function paintLegend() {
  const bar = hovered(), meta = state.meta;
  const head = el("div", "legend-head");
  head.append(el("span", "legend-title", meta ? `${meta.symbol} · ${state.interval}m · ${meta.exchange}` : "—"));
  if (bar && bar[1] != null) {
    const prev = state.bars[state.index.get(bar[0]) - 1];
    const tone = bar[4] >= bar[1] ? "up" : "down";
    const ohlc = el("span", "ohlc " + tone);
    for (const [label, value] of [["O", bar[1]], ["H", bar[2]], ["L", bar[3]], ["C", bar[4]]]) {
      const cell = el("span", null);
      cell.append(el("b", null, label), document.createTextNode(fmtPrice(value)));
      ohlc.append(cell);
    }
    if (prev?.[4] != null) {
      const change = bar[4] - prev[4], sign = change >= 0 ? "+" : "";
      ohlc.append(el("span", change >= 0 ? "up" : "down", `${sign}${fmtPrice(change)} (${sign}${(change / prev[4] * 100).toFixed(1)}%)`));
    }
    head.append(ohlc);
  }
  head.append(iconButton("Price style", "⚙", () => openSettings("price")));
  legend.replaceChildren(head,
    legendRow("vwap", "VWAP", recent(bar, 7), fmtPrice),
    legendRow("pdVwap", "Prev-day VWAP", bar && prevVwap.get(dayOf(bar[0])), fmtPrice),
    legendRow("volume", "Vol", bar?.[5], fmtBig));
  // The forming bar's change is shown against the average of its own session.
  const change = recent(bar, 9), changeBar = bar?.[9] != null || state.hover != null ? bar : state.bars.findLast(b => b[9] != null);
  const doiRows = [legendRow("doi", "OI change", change, fmtStrength(changeBar)),
    legendRow("doiAvg", "Average", bar?.[10], fmtBig), legendRow("ovAvg", "OV EMA", bar?.[12], fmtPct),
    legendRow("ov", "OV ratio", recent(bar, 11), fmtPct)];
  // A hidden pane's row joins the main legend, so it can be shown again from there.
  // An overlaid item's rows join the main legend too.
  if (!style.doi.visible) { doiLegend.replaceChildren(); legend.append(doiRows[0]); }
  else if (style.doi.placement === "pane") doiLegend.replaceChildren(...doiRows);
  else { doiLegend.replaceChildren(); legend.append(...doiRows); }
  const oiRow = legendRow("oi", "Open interest", recent(bar, 6), fmtBig);
  if (style.oi.visible && style.oi.placement === "pane") oiLegend.replaceChildren(oiRow); else { oiLegend.replaceChildren(); legend.append(oiRow); }
  // A chart without participation shows no row for it at all.
  const partRow = partScope() && legendRow("part", partScope() === "BANKNIFTY" ? "OI participation (banks)" : "OI participation",
    bar && participationAt(bar[0]), fmtParticipation);
  if (partRow) partRow.title = PART_NOTE;
  if (partRow && style.part.visible) partLegend.replaceChildren(partRow);
  else { partLegend.replaceChildren(); if (partRow) legend.append(partRow); }
  placePaneLegend();
  const state_ = !bar ? "" : !(bar[8] & 1) ? "Forming bar" : bar[8] & 2 ? "Live feed, Kite history pending" : "Kite history";
  $("bar-state").textContent = bar ? `${fullTime.format(new Date(toChart(bar[0]) * 1000))} IST · ${state_}` : "";
}
// One participation reading: stocks with an unusual OI rise (▲) or fall (▼) in this bar, a change at or above the
// stock's own OI change average for this timeframe (its chart draws that bar at full strength, "1.0× avg" or more), as
// counts or as a share of the stocks with usable data (N, unusual or not); how many of the universe that is; breadth
// when shown. Ordinary moves are not shown. A bar with no stock observed is unavailable in either mode, never 0 or 0%.
// The Home page's 15-minute Added / Reduced use their own yardstick, so at 15 minutes the two need not match exactly.
const PART_NOTE = "Counts stocks whose OI change in the bar is at or above that stock's own OI change average for this " +
  "timeframe (the dashed line on its chart). Percent and breadth divide by every stock with usable data. The Home " +
  "page's 15-minute Added / Reduced use their own yardstick, so they need not match exactly.";
function fmtParticipation(d) {
  if (!d) {
    if (!participation.pending) return "no data";
    const ready = participation.ready, of = participation.mapped;
    return ready != null && of > 0 && ready < of ? `being built… ${ready} of ${of} stock charts loaded` : "being built…";
  }
  if (!(d.n > 0)) return `Unavailable · 0 of ${participation.universe} with data (${participation.universe} missing)${d.closed ? "" : " · forming"}`;
  const pct = v => v.toFixed(1) + "%";
  const parts = style.part.mode === "percent" ? [`▲ ${pct(d.addPct)}`, `▼ ${pct(d.cutPct)}`] : [`▲ ${d.a}`, `▼ ${d.r}`];
  let text = `${parts.join("  ")} · ${d.n} of ${participation.universe} with data`;
  if (d.missing > 0) text += ` (${d.missing} missing)`;
  if (style.part.breadth && d.breadth != null) text += ` · breadth ${d.breadth > 0 ? "+" : ""}${d.breadth.toFixed(1)}`;
  if (!d.closed) text += " · forming";
  return text;
}
// Each pane legend sits at the top of its pane.
function placePaneLegend() {
  const heights = chart.panes().map(p => p.getHeight());
  const top = i => heights.slice(0, i).reduce((a, h) => a + h + 1, 0) + 6 + "px";
  doiLegend.style.top = top(paneOf("doi"));
  oiLegend.style.top = top(paneOf("oi"));
  partLegend.style.top = top(paneOf("partAdd"));
}
chart.subscribeCrosshairMove(event => {
  const next = event.time == null ? null : fromChart(event.time);
  if (next === state.hover) return;
  state.hover = next;
  paintLegend();
});
new ResizeObserver(placePaneLegend).observe(plot);

// ------------------------------------------------------------------ style panel
const settings = $("settings"), settingsBody = $("settings-body");
function openSettings(key = null) {
  renderSettings();
  settings.hidden = false;
  const target = key && settingsBody.querySelector(`[data-key="${key}"]`);
  if (target) {
    target.scrollIntoView({block: "start"});
    target.classList.add("flash");
    setTimeout(() => target.classList.remove("flash"), 1000);
  }
  (target?.querySelector("select, input") || $("settings-close")).focus();
}
function closeSettings() { settings.hidden = true; plot.focus(); }
function changed() { saveStyle(); applyStyle(); }
function colourControl(item, colourKey, label, holder) {
  const value = holder[colourKey];
  const wrap = el("div", "colour-control");
  const picker = el("input");
  picker.type = "color"; picker.value = value.color; picker.setAttribute("aria-label", `${item.label}: ${label} colour`);
  const swatch = el("span", "swatch");
  const paint = () => { swatch.style.background = rgba(value); };
  const range = el("input");
  range.type = "range"; range.min = 0; range.max = 100; range.value = value.opacity;
  range.setAttribute("aria-label", `${item.label}: ${label} opacity`);
  const pct = el("output", null, value.opacity + "%");
  picker.addEventListener("input", () => { value.color = picker.value; paint(); changed(); });
  range.addEventListener("input", () => { value.opacity = Number(range.value); pct.textContent = range.value + "%"; paint(); changed(); });
  const pick = el("label", "swatch-pick"); pick.append(swatch, picker);
  paint();
  wrap.append(el("span", "control-name", label), pick, range, pct);
  return wrap;
}
function opacityControl(label, holder, field) {
  const wrap = el("div", "colour-control");
  const range = el("input");
  range.type = "range"; range.min = 0; range.max = 100; range.value = holder[field];
  range.setAttribute("aria-label", `${label} opacity`);
  const pct = el("output", null, holder[field] + "%");
  range.addEventListener("input", () => { holder[field] = Number(range.value); pct.textContent = range.value + "%"; changed(); });
  wrap.append(el("span", "control-name", label), el("span", "swatch-pick"), range, pct);
  return wrap;
}
function selectControl(label, options, value, onchange) {
  const wrap = el("label", "field");
  const select = el("select");
  for (const [v, text] of options) select.add(new Option(text, v, false, String(v) === String(value)));
  select.addEventListener("change", () => onchange(select.value));
  wrap.append(el("span", "control-name", label), select);
  return wrap;
}
function toggleControl(label, value, onchange) {
  const wrap = el("label", "toggle");
  const input = el("input");
  input.type = "checkbox"; input.checked = value;
  input.addEventListener("change", () => onchange(input.checked));
  wrap.append(input, el("span", "track"), el("span", "control-name", label));
  return wrap;
}
const STYLE_OPTIONS = [["solid", "Solid  ────"], ["dashed", "Dashed  ─ ─ ─"], ["dotted", "Dotted  · · · ·"]];
function renderSettings() {
  settingsBody.replaceChildren();
  for (const item of ITEMS) {
    const s = style[item.key];
    const section = el("section", "setting");
    section.dataset.key = item.key;
    const head = el("div", "setting-head");
    head.append(el("h3", null, item.label));
    if (item.key !== "canvas") head.append(toggleControl("Visible", s.visible, v => { s.visible = v; changed(); renderSettings(); }));
    section.append(head);
    const row = el("div", "setting-row");
    for (const [field, label, options] of item.selects || []) {
      row.append(selectControl(label, options, s[field], v => { s[field] = v; changed(); renderSettings(); }));
    }
    // Over price, open interest is a line or a step line (layout.js: an area or columns would cover the candles).
    const types = item.key === "oi" && s.placement === "overlay" ? lineTypes.slice(0, 2) : item.types;
    if (types) row.append(selectControl("Type", types, s.type, v => { s.type = v; changed(); renderSettings(); }));
    const lineLike = item.key !== "price" || s.type === "line" || s.type === "area";
    if (item.style && lineLike && !["columns"].includes(s.type)) row.append(selectControl("Line style", STYLE_OPTIONS, s.style, v => { s.style = v; changed(); }));
    if (item.key === "price" && lineLike) row.append(selectControl("Line style", STYLE_OPTIONS, s.style, v => { s.style = v; changed(); }));
    if ((item.width && s.type !== "columns") || (item.key === "price" && lineLike)) {
      row.append(selectControl("Width", [[1, "1 px"], [2, "2 px"], [3, "3 px"], [4, "4 px"]], s.width, v => { s.width = Number(v); changed(); }));
    }
    if (item.key === "canvas") {
      row.append(selectControl("Grid style", STYLE_OPTIONS, s.grid.style, v => { s.grid.style = v; changed(); }),
        selectControl("Crosshair", STYLE_OPTIONS, s.crosshair.style, v => { s.crosshair.style = v; changed(); }),
        toggleControl("Grid lines", s.grid.visible, v => { s.grid.visible = v; changed(); }));
    }
    for (const [flag, label] of item.extra || []) row.append(toggleControl(label, s[flag], v => { s[flag] = v; changed(); }));
    if (item.shade) {
      row.append(toggleControl("Shade by strength", s.shade, v => { s.shade = v; changed(); renderSettings(); }));
      if (s.shade) {
        row.append(selectControl("Full colour at", [[1.5, "1.5× average"], [2, "2× average"], [2.5, "2.5× average"], [3, "3× average"], [4, "4× average"]],
          s.full, v => { s.full = Number(v); changed(); }));
      }
    }
    if (row.childElementCount) section.append(row);
    let colours = item.colours;
    if (item.key === "price") {
      colours = colours.filter(([k]) => lineLike ? k === "line" : s.type === "bars" ? k === "up" || k === "down" : k !== "line");
    }
    if (item.key === "volume" && !(s.type === "columns" || s.type === "histogram")) colours = [["up", "Colour"]];
    for (const [k, label] of colours) section.append(colourControl(item, k, label, s));
    if (item.shade && s.shade) section.append(opacityControl("Below average", s, "weak"));
    settingsBody.append(section);
  }
}
$("settings-button").addEventListener("click", () => openSettings());
$("settings-close").addEventListener("click", closeSettings);
settings.addEventListener("click", event => { if (event.target === settings) closeSettings(); });
$("settings-reset").addEventListener("click", () => { style = clone(DEFAULTS); saveStyle(); applyStyle(); renderSettings(); syncGapButton(); });

// ------------------------------------------------------------------ symbols, contracts, timeframes
const watch = window.PulseWatchlist($("chart-watchlist"), item => chooseGroup(item),
  item => prefetch(item.instrument, state.interval));  // hovering a row prepares its bars
if (full) watch.startQuotes();
function chooseGroup(item, instrument = item.instrument) {
  state.group = item;
  watch.set(state.items, item.symbol);
  setInstrument(instrument);
}
function contractLabel(r) {
  if (!r.expiry) return state.group?.benchmark ? "Index" : "Cash";
  return new Date(r.expiry + "T00:00:00Z").toLocaleString("en-IN", {month: "short", timeZone: "UTC"}) + " FUT";
}
function paintContracts() {
  const box = $("contracts");
  box.replaceChildren();
  for (const r of state.group?.instruments || []) {
    const b = el("button", null, contractLabel(r));
    b.type = "button";
    b.title = r.symbol + (r.expiry ? " · expires " + r.expiry : "");
    b.setAttribute("aria-pressed", String(r.id === state.instrument));
    b.addEventListener("click", () => setInstrument(r.id));
    b.addEventListener("mouseenter", () => prefetch(r.id, state.interval));
    box.append(b);
  }
}
function setInstrument(id) {
  if (!id) return;
  const same = id === state.instrument;
  state.instrument = id;
  $("symbol-name").textContent = state.group?.symbol || id.split(":")[1];
  paintContracts();
  updateLink();
  if (!same) { state.hover = null; load(); }
}
function setTimeframe(value) {
  if (value === state.interval) return;
  state.interval = value;
  for (const b of $("timeframes").children) b.setAttribute("aria-pressed", String(b.value === value));
  updateLink();
  load();
}
for (const b of $("timeframes").children) {
  b.addEventListener("click", () => setTimeframe(b.value));
  b.addEventListener("mouseenter", () => prefetch(state.instrument, b.value));
}
function describe() {
  const meta = state.meta;
  if (!meta) return;
  const when = historical ? ` · ${selectedDay || "today"}${selectedSlot != null ? `, up to scan ${Number(selectedSlot) + 1}` : ""}` : "";
  $("contract-context").textContent = (meta.expiry ? `${meta.symbol} · futures, expires ${meta.expiry}`
    : `${meta.symbol} · ${state.group?.benchmark ? "index" : "cash"} · open interest = near + next month futures`) + when;
  document.title = `${meta.symbol} · ${state.interval}m · Market Pulse`;
}
function updateLink() {
  const q = new URLSearchParams({instrument: state.instrument || "", interval: state.interval});
  if (!style.gaps.visible) q.set("gaps", "0");
  $("go-live").href = "/chart?" + q;
  if (selectedDay) q.set("day", selectedDay);
  if (selectedSlot != null) q.set("slot", selectedSlot);
  $("pop").href = "/chart?" + q;
  history.replaceState(null, "", location.pathname + "?" + q);
}
async function loadInstruments() {
  try { state.items = await (await fetch("/api/watchlist", {cache: "no-store"})).json(); } catch { state.items = []; }
  if (!state.items.length) {
    $("empty").textContent = "Kite instruments will appear after sign-in.";
    setTimeout(loadInstruments, 3000);
    return;
  }
  const wanted = state.instrument || params.get("instrument");
  const item = state.items.find(g => g.instruments.some(r => r.id === wanted))
    || state.items.find(g => g.symbol === "SBIN") || state.items[0];
  chooseGroup(item, item.instruments.some(r => r.id === wanted) ? wanted : item.instrument);
}

// ------------------------------------------------------------------ symbol search: start typing anywhere
const search = $("search"), searchInput = $("search-input"), results = $("search-results");
let matches = [], active = 0;
function openSearch(prefill = "") {
  search.hidden = false;
  searchInput.value = prefill;
  renderMatches();
  searchInput.focus();
}
function closeSearch() { search.hidden = true; plot.focus(); }
function pick(item) { closeSearch(); chooseGroup(item); }
function renderMatches() {
  const q = searchInput.value.trim().toUpperCase();
  matches = state.items.map(item => {
    const sym = item.symbol.toUpperCase(), company = (item.company || "").toUpperCase();
    const score = !q ? 1 : sym === q ? 100 : sym.startsWith(q) ? 60 - sym.length / 100 : sym.includes(q) ? 20 : company.includes(q) ? 10 : 0;
    return [score, item];
  }).filter(([score]) => score > 0).sort((a, b) => b[0] - a[0] || a[1].symbol.localeCompare(b[1].symbol)).slice(0, 50).map(([, item]) => item);
  active = 0;
  results.replaceChildren(...matches.map((item, i) => {
    const row = el("button", "search-row");
    row.type = "button"; row.setAttribute("role", "option"); row.setAttribute("aria-selected", String(i === active));
    row.append(el("strong", null, item.symbol), el("span", null, item.company || ""), el("small", null, item.benchmark ? "INDEX" : "NSE"));
    row.addEventListener("click", () => pick(item));
    row.addEventListener("mouseenter", () => prefetch(item.instrument, state.interval));
    return row;
  }));
  if (matches[0]) prefetch(matches[0].instrument, state.interval);
}
function moveActive(step) {
  if (!matches.length) return;
  active = (active + step + matches.length) % matches.length;
  [...results.children].forEach((row, i) => row.setAttribute("aria-selected", String(i === active)));
  results.children[active].scrollIntoView({block: "nearest"});
  prefetch(matches[active].instrument, state.interval);
}
searchInput.addEventListener("input", renderMatches);
searchInput.addEventListener("keydown", event => {
  if (event.key === "ArrowDown") { event.preventDefault(); moveActive(1); }
  else if (event.key === "ArrowUp") { event.preventDefault(); moveActive(-1); }
  else if (event.key === "Enter" && matches[active]) pick(matches[active]);
  else if (event.key === "Escape") closeSearch();
});
search.addEventListener("click", event => { if (event.target === search) closeSearch(); });
$("symbol-button").addEventListener("click", () => openSearch());

// ------------------------------------------------------------------ keyboard and toolbar
function resetView() {
  const n = state.bars.length;
  if (!n) return;
  const span = state.interval === "3" ? (full ? 180 : 110) : state.interval === "75" ? (full ? 100 : 60) : (full ? 120 : 80);
  chart.timeScale().setVisibleLogicalRange({from: Math.max(-2, n - span), to: n + 6});
  chart.priceScale("right").applyOptions({autoScale: true});
}
function syncGapButton() { $("gap-toggle").setAttribute("aria-pressed", String(style.gaps.visible)); }
$("gap-toggle").addEventListener("click", () => { style.gaps.visible = !style.gaps.visible; syncGapButton(); changed(); updateLink(); });
$("reset").addEventListener("click", resetView);
$("fullscreen").hidden = !document.fullscreenEnabled;
$("fullscreen").addEventListener("click", () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen());
document.addEventListener("keydown", event => {
  if (!search.hidden || !settings.hidden) {
    if (event.key === "Escape") { if (!search.hidden) closeSearch(); else closeSettings(); }
    return;
  }
  const target = event.target;
  if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement || event.ctrlKey || event.metaKey || event.altKey) return;
  const key = event.key;
  if (key === "+" || key === "=" || key === "-") {
    const range = chart.timeScale().getVisibleLogicalRange();
    if (!range) return;
    event.preventDefault();
    const span = range.to - range.from, scale = key === "-" ? 1.25 : 0.8;
    chart.timeScale().setVisibleLogicalRange({from: range.to - span * scale, to: range.to});
  } else if (key === "ArrowLeft" || key === "ArrowRight") {
    if (document.activeElement !== plot || !state.bars.length) return;
    event.preventDefault();
    const i = state.hover == null ? state.bars.length - 1 : state.index.get(state.hover);
    const b = state.bars[Math.max(0, Math.min(state.bars.length - 1, i + (key === "ArrowLeft" ? -1 : 1)))];
    if (b && series.price) { state.hover = b[0]; chart.setCrosshairPosition(b[4], toChart(b[0]), series.price); paintLegend(); }
  } else if (key === "End") { event.preventDefault(); resetView(); }
  else if (key === "3") setTimeframe("3");
  else if (key === "1") setTimeframe("15");
  else if (key === "7") setTimeframe("75");
  else if (key === "g" || key === "G") $("gap-toggle").click();
  else if (key === "s" || key === "S") { event.preventDefault(); openSettings(); }
  else if (key === "f" || key === "F") $("fullscreen").click();
  else if (/^[a-zA-Z]$/.test(key) || key === "/") { event.preventDefault(); openSearch(key === "/" ? "" : key.toUpperCase()); }
});

// ------------------------------------------------------------------ feed status
async function feed() {
  try {
    const c = (await (await fetch("/api/status?feed=1", {cache: "no-store"})).json()).collector || {};
    const live = c.stage === "collecting";
    $("feed").dataset.state = live ? "live" : "idle";
    $("feed-text").textContent = live ? `Live · ${c.last_exchange_ist?.slice(11, 19) || ""} IST` : (c.stage || "Collector idle").replaceAll("_", " ");
  } catch {
    $("feed").dataset.state = "down";
    $("feed-text").textContent = "Local service unavailable";
  }
  setTimeout(feed, 10000);
}

// ------------------------------------------------------------------ start
// Preserve direct 75-minute links; legacy 1/5 open 3m and 30 opens 15m.
const asked = Number(params.get("interval"));
state.interval = asked === 75 ? "75" : asked >= 15 ? "15" : "3";
for (const b of $("timeframes").children) b.setAttribute("aria-pressed", String(b.value === state.interval));
if (params.get("gaps") === "0") style.gaps.visible = false;
syncGapButton();
$("pop").hidden = full;
$("go-live").hidden = !historical;
if (!full) { $("go-live").target = "_blank"; $("go-live").rel = "noopener"; }
applyStyle();
loadInstruments();
poll();
pollParticipation();
feed();
// For checks from the browser console (and tests/chart_layout.test.mjs).
window.marketPulseChart = {chart, state, series, participation, applyStyle, show, get style() { return style; }};
})();
