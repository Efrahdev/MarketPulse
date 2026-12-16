// The /chart page's OI placement (overlay or separate pane), the OI participation pane and its arithmetic.
// layout.js is tested alone; app.js runs against a recording stand-in for Lightweight Charts and the page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const STATIC = new URL("../src/market_pulse/web/static/chart/", import.meta.url);
const layoutSource = readFileSync(new URL("layout.js", STATIC), "utf8");
const appSource = readFileSync(new URL("app.js", STATIC), "utf8");

// Values made in the page's own realm compare by value only once copied into this one.
const plain = value => value === undefined ? undefined : JSON.parse(JSON.stringify(value));
function layoutOnly() {
  const context = {window: {}};
  vm.createContext(context);
  vm.runInContext(layoutSource, context);
  const api = context.window.PulseChartLayout;
  return Object.fromEntries(Object.entries(api).map(([name, f]) => [name, (...args) => plain(f(...args))]));
}

// ---------------------------------------------------------------- a recording stand-in for Lightweight Charts
function fakeCharts() {
  const panes = [];
  const pane = () => {
    const p = {series: [], stretch: null, getSeries: () => p.series, getHeight: () => 100,
      setStretchFactor: f => { p.stretch = f; }, paneIndex: () => panes.indexOf(p)};
    return p;
  };
  panes.push(pane());
  const chart = {
    panes: () => panes.slice(),
    applyOptions() {},
    addSeries(kind, options, index = 0) {
      while (panes.length <= index) panes.push(pane());
      const s = {kind: kind.type, options: {...options}, data: [], scale: {},
        applyOptions(o) { Object.assign(s.options, o); }, setData(d) { s.data = d; }, update() {},
        priceScale: () => ({applyOptions(o) { Object.assign(s.scale, o); }}),
        attachPrimitive() {}, detachPrimitive() {}, getPane: () => panes.find(p => p.series.includes(s)),
        moveToPane(i) { throw new Error("series are rebuilt, never moved"); }};
      panes[index].series.push(s);
      return s;
    },
    addCustomSeries(view, options, index = 0) { const s = chart.addSeries({type: "Thin"}, options, index); return s; },
    removeSeries(s) { for (const p of panes) p.series = p.series.filter(x => x !== s); },
    removePane(i) { if (panes[i].series.length) throw new Error("pane not empty"); panes.splice(i, 1); },
    timeScale: () => ({subscribeVisibleLogicalRangeChange() {}, setVisibleLogicalRange() {}, getVisibleRange: () => null,
      getVisibleLogicalRange: () => null, setVisibleRange() {}}),
    priceScale: () => ({applyOptions() {}}),
    subscribeCrosshairMove(f) { chart.cross = f; },
    setCrosshairPosition() {},
  };
  const L = {LineStyle: {Solid: 0, Dashed: 1, SparseDotted: 2, Dotted: 3}, LineType: {Simple: 0, WithSteps: 1},
    CrosshairMode: {Normal: 0}, CandlestickSeries: {type: "Candlestick"}, BarSeries: {type: "Bar"},
    LineSeries: {type: "Line"}, AreaSeries: {type: "Area"}, HistogramSeries: {type: "Histogram"},
    customSeriesDefaultOptions: {}, createChart: () => chart};
  return {L, chart};
}

function element(tag = "div") {
  const node = {tag, children: [], style: {setProperty() {}}, dataset: {}, attributes: {}, textContent: "", hidden: false,
    value: "", classList: {add() {}, remove() {}, toggle() {}},
    append(...c) { node.children.push(...c); }, replaceChildren(...c) { node.children = c; },
    setAttribute(k, v) { node.attributes[k] = v; }, addEventListener() {}, querySelector: () => null, focus() {},
    scrollIntoView() {}, add() {}, get childElementCount() { return node.children.length; }};
  return node;
}

const T0 = 1_796_000_000 - (1_796_000_000 % 180);  // a 3-minute boundary
const BARS = [0, 1, 2, 3].map(i => [T0 + 180 * i, 100, 101, 99, 100.5, 1000, 5_000_000 + i, 100.2, i < 3 ? 1 : 0,
  i ? 1000 * i : null, 800, 1.5, 1.2]);
// [time, A, R, U, N, flags]: a normal bar, a bar with no stock observed, and the forming bar. Bar 1 has no row.
const ROWS = [[T0, 3, 2, 1, 6, 1], [T0 + 360, 0, 0, 0, 0, 1], [T0 + 540, 5, 1, 0, 6, 2], [T0 + 9999, 9, 9, 9, 27, 1]];

// The charts: the NIFTY 50 and NIFTY BANK index charts carry participation (the server names it); a stock does not.
const CHARTS = {
  "NSE:NIFTY 50": {symbol: "NIFTY 50", exchange: "NSE", expiry: null, participation: "NIFTY"},
  "NSE:NIFTY BANK": {symbol: "NIFTY BANK", exchange: "NSE", expiry: null, participation: "BANKNIFTY"},
  "NSE:SBIN": {symbol: "SBIN", exchange: "NSE", expiry: null, participation: null},
};
const UNIVERSE = {NIFTY: 10, BANKNIFTY: 4};

async function page(saved, id = "NSE:NIFTY 50", partRows = {NIFTY: ROWS, BANKNIFTY: []}) {
  const {L, chart} = fakeCharts();
  const ids = new Map();
  const byId = id => {
    if (!ids.has(id)) {
      const node = element();
      if (id === "timeframes") node.children = ["3", "15", "75"].map(v => Object.assign(element("button"), {value: v}));
      ids.set(id, node);
    }
    return ids.get(id);
  };
  const store = new Map(saved ? [["marketPulse.chartStyle.v1", JSON.stringify(saved)]] : []);
  const asked = [];
  const reply = body => ({ok: true, json: async () => body, text: async () => JSON.stringify(body)});
  const fetch = async url => {
    asked.push(url);
    const q = new URLSearchParams(url.split("?")[1] || "");
    if (url.startsWith("/api/watchlist")) return reply([{symbol: CHARTS[id].symbol, instrument: id, instruments: [{id, expiry: null}]}]);
    if (url.startsWith("/api/bars")) return reply({kind: "full", bars: BARS, revision: 1, version: 1, more: false, instrument: CHARTS[id]});
    if (url.startsWith("/api/participation")) {
      // As the server: only the two index charts are answered, each with its own universe.
      const scope = CHARTS[q.get("instrument")]?.participation;
      if (!scope) return {ok: false, status: 404, json: async () => ({error: "not here"})};
      const given = Array.isArray(partRows[scope]) ? {rows: partRows[scope]} : partRows[scope];  // or a whole reply
      return reply({interval: 3, scope, universe: UNIVERSE[scope], mapped: UNIVERSE[scope] - 1, pending: false, as_of: 1, ...given});
    }
    return reply({collector: {}});
  };
  const window = {PulseWatchlist: () => ({set() {}, startQuotes() {}}), LightweightCharts: L};
  const context = {
    window, document: {getElementById: byId, createElement: element, createTextNode: t => ({children: [], textContent: t}), body: {classList: {toggle() {}}},
      documentElement: {style: {setProperty() {}}}, addEventListener() {}, hidden: false, fullscreenEnabled: false},
    location: {pathname: "/chart", search: ""}, history: {replaceState() {}}, URLSearchParams, fetch,
    localStorage: {getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v)},
    AbortController, setTimeout: () => 0, requestAnimationFrame: () => 0, performance, ResizeObserver: class { observe() {} },
    HTMLInputElement: class {}, HTMLSelectElement: class {}, Option: class {},
  };
  vm.createContext(context);
  vm.runInContext(layoutSource, context);
  window.PulseChartLayout = context.window.PulseChartLayout;
  vm.runInContext(appSource, context);
  for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r));
  const api = window.marketPulseChart;
  const find = key => api.series[key];
  const where = key => { const s = find(key); return s && {pane: s.getPane().paneIndex(), kind: s.kind, scale: s.options.priceScaleId ?? "right", margins: plain(s.scale.scaleMargins)}; };
  const values = key => plain(find(key).data.map(p => p.value ?? null));
  const settle = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); };
  return {api, chart, byId, asked, find, where, values, settle, restyle: change => { change(api.style); api.applyStyle(); }};
}

const text = node => node.children.length ? node.children.map(text).join(" ") : node.textContent;

// ---------------------------------------------------------------- layout.js alone
test("participation arithmetic: counts, shares of stocks with data, breadth and missing", () => {
  const {derive} = layoutOnly();
  const d = derive([T0, 92, 61, 18, 171, 1], "counts", 220);
  assert.equal(d.add, 92);
  assert.equal(d.cut, -61);
  assert.equal(d.missing, 49);
  assert.equal(d.breadth, 100 * (92 - 61) / 171);
  assert.ok(Math.abs(d.breadth - 18.128654970760234) < 1e-12);
  assert.ok(Math.abs(d.coverage - 77.72727272727273) < 1e-12);
  assert.ok(Math.abs(d.addPct + d.cutPct + d.restPct - 100) < 1e-12);  // rises, falls and the rest cover N
  const p = derive([T0, 92, 61, 18, 171, 1], "percent", 220);
  assert.equal(p.add, 100 * 92 / 171);
  assert.equal(p.cut, -100 * 61 / 171);
  assert.equal(p.breadth, d.breadth);  // breadth does not depend on the display mode
  // Bounds: every valid stock an unusual rise = +100, every one an unusual fall = -100, none unusual = 0.
  assert.equal(derive([T0, 5, 0, 0, 5, 1], "counts", 5).breadth, 100);
  assert.equal(derive([T0, 0, 5, 0, 5, 1], "counts", 5).breadth, -100);
  assert.equal(derive([T0, 0, 0, 5, 5, 1], "counts", 5).breadth, 0);
  // Stocks with usable data but no unusual move dilute breadth: they are in N (owner, 16 Dec 2026).
  assert.equal(derive([T0, 2, 0, 2, 4, 1], "counts", 4).breadth, 50);
});

test("no valid stock draws nothing; flags read closed and provisional", () => {
  const {derive} = layoutOnly();
  const empty = derive([T0, 0, 0, 0, 0, 1], "percent", 220);
  assert.deepEqual([empty.add, empty.cut, empty.breadth, empty.addPct, empty.missing], [null, null, null, null, 220]);
  assert.equal(derive(undefined, "counts", 220), null);
  const forming = derive([T0, 1, 0, 0, 1, 2], "counts", 1);
  assert.deepEqual([forming.closed, forming.provisional], [false, true]);
});

test("panes, pane indices and scales follow placement", () => {
  const {panes, paneIndex, scale, weights, shown} = layoutOnly();
  const style = {doi: {visible: true, placement: "pane"}, oi: {visible: true, placement: "overlay"},
    part: {visible: true, breadth: false}, ov: {visible: true}, ovAvg: {visible: true}, doiAvg: {visible: true}};
  assert.deepEqual(panes(style), ["price", "doi", "part"]);
  assert.deepEqual(["oi", "doi", "ov", "partAdd", "breadth", "volume"].map(k => paneIndex(style, k)), [0, 1, 1, 2, 2, 0]);
  assert.deepEqual(scale(style, "oi"), {id: "oi", margins: {top: 0.1, bottom: 0.22}});
  assert.deepEqual(scale(style, "doi"), {id: "right"});
  assert.equal(shown(style, "breadth"), false);
  style.doi.placement = "overlay"; style.oi.placement = "pane";
  assert.deepEqual(panes(style), ["price", "part", "oi"]);
  assert.deepEqual(scale(style, "doi"), {id: "doi", margins: {top: 0.5, bottom: 0.2}});
  assert.deepEqual(scale(style, "doiAvg"), scale(style, "doi"));  // the average is drawn on the bars' own scale
  assert.deepEqual(scale(style, "oi"), {id: "right"});
  // Overlays stay clear of volume, which holds the bottom 18% of the price pane.
  for (const key of ["doi", "ov"]) assert.ok(scale(style, key).margins.bottom >= 0.2, key);
  assert.ok(scale({...style, oi: {visible: true, placement: "overlay"}}, "oi").margins.bottom >= 0.2);
  style.doi.visible = false;
  assert.equal(shown(style, "ovAvg"), false);  // the OI change companions follow it
  assert.deepEqual(weights(["price", "doi"]), [3.4, 1]);
  assert.deepEqual(weights(["price", "doi", "part", "oi"]), [3.2, 1.15, 0.95, 0.85]);
});

// ---------------------------------------------------------------- the page
test("default layout: OI over price on its own scale, OI change pane, participation pane", async () => {
  const p = await page();
  assert.equal(p.chart.panes().length, 3);
  assert.deepEqual(p.where("oi"), {pane: 0, kind: "Line", scale: "oi", margins: {top: 0.1, bottom: 0.22}});
  assert.equal(p.find("oi").options.lineWidth, 1);
  assert.deepEqual(p.where("doi"), {pane: 1, kind: "Histogram", scale: "right", margins: undefined});
  assert.equal(p.where("doiAvg").scale, "right");
  assert.deepEqual(p.where("ovAvg"), {pane: 1, kind: "Line", scale: "ov", margins: {top: 0.24, bottom: 0.38}});
  assert.deepEqual(p.where("volume"), {pane: 0, kind: "Histogram", scale: "volume", margins: {top: 0.82, bottom: 0}});
  assert.equal(p.where("partAdd").pane, 2);
  assert.equal(p.where("partCut").pane, 2);
  assert.equal(p.find("breadth"), undefined);
  assert.deepEqual(plain(p.chart.panes().map(x => x.stretch)), [3.2, 1.15, 0.95]);
  assert.ok(p.asked.some(u => u.startsWith("/api/participation?") && u.includes("interval=3")));
});

test("participation bars: additions up, reductions down, only at the chart's own bar times", async () => {
  const p = await page();
  assert.deepEqual(plain(p.find("partAdd").data.map(x => x.time)), plain(p.find("price").data.map(x => x.time)));
  assert.deepEqual(p.values("partAdd"), [3, null, null, 5]);   // bar 1 has no row; bar 2 has no valid stock
  assert.deepEqual(p.values("partCut"), [-2, null, null, -1]);
  const legend = text(p.byId("part-legend"));
  assert.match(legend, /OI participation/);
  assert.match(legend, /▲ 5  ▼ 1 · 6 of 10 with data \(4 missing\) · forming/);  // the latest bar, not closed
});

test("percent mode and the breadth line", async () => {
  const p = await page();
  p.restyle(s => { s.part.mode = "percent"; s.part.breadth = true; });
  assert.deepEqual(p.values("partAdd"), [50, null, null, 100 * 5 / 6]);
  assert.deepEqual(p.values("partCut"), [-100 * 2 / 6, null, null, -100 * 1 / 6]);
  assert.deepEqual(p.values("breadth"), [100 * (3 - 2) / 6, null, null, 100 * (5 - 1) / 6]);
  assert.deepEqual(p.where("breadth"), {pane: 2, kind: "Line", scale: "breadth", margins: {top: 0.08, bottom: 0.08}});
  assert.deepEqual(plain(p.find("breadth").options.autoscaleInfoProvider()), {priceRange: {minValue: -100, maxValue: 100}});
  assert.match(text(p.byId("part-legend")), /▲ 83\.3%  ▼ 16\.7% · 6 of 10 with data \(4 missing\) · breadth \+66\.7/);
});

test("OI change over price keeps its average on its scale, OV on its own, both clear of volume", async () => {
  const p = await page();
  p.restyle(s => { s.doi.placement = "overlay"; });
  assert.equal(p.chart.panes().length, 2);
  for (const key of ["doi", "doiAvg"]) assert.deepEqual(p.where(key).scale, "doi", key);
  assert.deepEqual(p.where("doi"), {pane: 0, kind: "Histogram", scale: "doi", margins: {top: 0.5, bottom: 0.2}});
  assert.equal(p.where("doiAvg").pane, 0);
  assert.deepEqual(p.where("ovAvg"), {pane: 0, kind: "Line", scale: "ov", margins: {top: 0.5, bottom: 0.32}});
  assert.equal(p.where("partAdd").pane, 1);
  assert.deepEqual(plain(p.chart.panes().map(x => x.stretch)), [3.4, 1]);
  // The OI change rows join the main legend.
  assert.match(text(p.byId("legend")), /OI change/);
  assert.equal(p.byId("doi-legend").children.length, 0);
});

test("open interest in its own pane, participation hidden, and back", async () => {
  const p = await page();
  p.restyle(s => { s.oi.placement = "pane"; s.oi.type = "area"; s.part.visible = false; });
  assert.equal(p.chart.panes().length, 3);
  assert.deepEqual(p.where("oi"), {pane: 2, kind: "Area", scale: "right", margins: undefined});
  assert.equal(p.find("partAdd"), undefined);
  assert.match(text(p.byId("legend")), /OI participation hidden/);  // shown again from the main legend
  p.restyle(s => { s.part.visible = true; s.oi.visible = false; });
  assert.equal(p.chart.panes().length, 3);
  assert.equal(p.where("partAdd").pane, 2);
  assert.equal(p.find("oi"), undefined);
});

test("a style saved before placement existed opens with OI over price as a line, never an area", async () => {
  const p = await page({oi: {visible: true, type: "area", color: {color: "#f7a600", opacity: 100}, width: 2, style: "solid"}});
  assert.equal(p.api.style.oi.placement, "overlay");
  assert.deepEqual([p.where("oi").pane, p.where("oi").kind, p.where("oi").scale], [0, "Line", "oi"]);
  assert.equal(p.find("oi").options.lineWidth, 2);  // the saved width is kept
});

test("chosen placements persist in the saved style", async () => {
  const p = await page({doi: {placement: "overlay"}, oi: {placement: "pane"}, part: {mode: "percent", breadth: true}});
  assert.deepEqual([p.api.style.doi.placement, p.api.style.oi.placement, p.api.style.part.mode, p.api.style.part.breadth],
    ["overlay", "pane", "percent", true]);
  assert.equal(p.where("doi").pane, 0);
  assert.equal(p.where("oi").pane, 2);
  assert.ok(p.find("breadth"));
});

// ---------------------------------------------------------------- scope: the NIFTY 50 and NIFTY BANK charts only
const partAsks = p => p.asked.filter(u => u.startsWith("/api/participation"));

test("a stock chart has no participation pane, no legend row and asks for nothing; OI placement is unchanged", async () => {
  const p = await page(undefined, "NSE:SBIN");
  assert.equal(p.chart.panes().length, 2);
  for (const key of ["partAdd", "partCut", "breadth"]) assert.equal(p.find(key), undefined, key);
  assert.deepEqual(partAsks(p), []);
  assert.doesNotMatch(text(p.byId("legend")) + text(p.byId("part-legend")), /participation/);
  assert.deepEqual(p.where("oi"), {pane: 0, kind: "Line", scale: "oi", margins: {top: 0.1, bottom: 0.22}});
  assert.deepEqual(p.where("doi"), {pane: 1, kind: "Histogram", scale: "right", margins: undefined});
  assert.equal(p.api.style.part.visible, true);  // the saved choice is kept for the index charts
  // Restyling, even switching participation on again, still draws and asks for nothing here.
  p.restyle(s => { s.part.visible = true; s.part.breadth = true; });
  assert.equal(p.find("breadth"), undefined);
  assert.deepEqual(partAsks(p), []);
});

test("the NIFTY BANK chart counts against the banks' universe and says so", async () => {
  const p = await page(undefined, "NSE:NIFTY BANK", {NIFTY: ROWS, BANKNIFTY: [[T0, 1, 2, 0, 3, 1]]});
  assert.equal(p.where("partAdd").pane, 2);
  assert.ok(partAsks(p).every(u => new URLSearchParams(u.split("?")[1]).get("instrument") === "NSE:NIFTY BANK"));
  assert.deepEqual(p.values("partAdd"), [1, null, null, null]);
  p.api.state.hover = T0;
  p.api.applyStyle();
  assert.match(text(p.byId("part-legend")), /OI participation \(banks\).*▲ 1  ▼ 2 · 3 of 4 with data \(1 missing\)/);
});

// A candle with no stock observed (N = 0) reads Unavailable with its coverage, never 0 or 0%, in either mode, on
// either chart; one stock observed with no unusual move is 0.0% rises and 0.0% falls of 1 with data, and the page never
// shows the ordinary ("steady") share (owner, 16 Dec 2026).
for (const [id, scope] of [["NSE:NIFTY 50", "NIFTY"], ["NSE:NIFTY BANK", "BANKNIFTY"]]) {
  test(`hover over a candle with no valid stock on ${scope}: Unavailable in Percent and Counts mode`, async () => {
    const rows = [[T0, 0, 0, 0, 0, 1], [T0 + 180, 0, 0, 1, 1, 1]];
    const p = await page({part: {mode: "percent"}}, id, {NIFTY: rows, BANKNIFTY: rows});
    const universe = UNIVERSE[scope];
    p.api.state.hover = T0;
    p.api.applyStyle();
    const empty = text(p.byId("part-legend"));
    assert.match(empty, new RegExp(`Unavailable · 0 of ${universe} with data \\(${universe} missing\\)`));
    assert.doesNotMatch(empty, /%|▲|▼/);
    assert.deepEqual(p.values("partAdd").slice(0, 1), [null]);  // nothing drawn for that candle
    p.api.state.hover = T0 + 180;
    p.api.applyStyle();
    assert.match(text(p.byId("part-legend")), new RegExp(`▲ 0\\.0%  ▼ 0\\.0% · 1 of ${universe} with data \\(${universe - 1} missing\\)`));
    assert.doesNotMatch(text(p.byId("part-legend")), /=|100\.0%/);
    p.restyle(style => { style.part.mode = "counts"; });
    p.api.state.hover = T0;
    p.api.applyStyle();
    assert.match(text(p.byId("part-legend")), /Unavailable · 0 of/);
    assert.doesNotMatch(text(p.byId("part-legend")), /▲ 0/);
  });
}

// Unusual moves only (owner, 16 Dec 2026): the counts wait for every stock's chart, and the pane says how far that is;
// the row explains the yardstick and that the Home page's 15-minute counts use their own.
test("while the first counts are built the legend shows how many stock charts are loaded, then the note", async () => {
  const q = await page(undefined, "NSE:NIFTY 50", {NIFTY: {rows: [], pending: true, ready: 4, as_of: null}, BANKNIFTY: []});
  assert.match(text(q.byId("part-legend")), /being built… 4 of 9 stock charts loaded/);
  // Every chart loaded, the tally not yet published: no count of charts left to load.
  const p = await page(undefined, "NSE:NIFTY 50", {NIFTY: {rows: [], pending: true, ready: 9, as_of: null}, BANKNIFTY: []});
  assert.match(text(p.byId("part-legend")), /being built…/);
  assert.doesNotMatch(text(p.byId("part-legend")), /charts loaded/);
  const done = await page();
  const row = done.byId("part-legend").children[0];
  assert.match(row.title, /at or above that stock's own OI change average for this timeframe/);
  assert.match(row.title, /Home page's 15-minute Added \/ Reduced use their own yardstick/);
  assert.doesNotMatch(text(row), /being built/);
});

test("moving between charts adds and removes the pane, and never shows one universe's rows on another chart", async () => {
  const p = await page();
  assert.deepEqual(p.values("partAdd"), [3, null, null, 5]);
  const full = id => ({kind: "full", bars: BARS, revision: 2, version: 2, more: false, instrument: CHARTS[id]});
  p.api.state.instrument = "NSE:SBIN";
  p.api.show(full("NSE:SBIN"));
  await p.settle();
  assert.equal(p.chart.panes().length, 2);
  assert.equal(p.find("partAdd"), undefined);
  const before = partAsks(p).length;
  p.api.state.instrument = "NSE:NIFTY BANK";
  p.api.show(full("NSE:NIFTY BANK"));
  // Before the banks' reply lands, nothing from the NIFTY rows is drawn.
  assert.deepEqual(p.values("partAdd"), [null, null, null, null]);
  await p.settle();
  assert.equal(p.chart.panes().length, 3);
  assert.equal(partAsks(p).length, before + 1);  // one request for the new chart, not two
  assert.equal(p.api.participation.universe, UNIVERSE.BANKNIFTY);
  assert.deepEqual(p.values("partAdd"), [null, null, null, null]);  // the banks have no rows in this fixture
  p.api.state.instrument = "NSE:NIFTY 50";
  p.api.show(full("NSE:NIFTY 50"));
  assert.deepEqual(p.values("partAdd"), [3, null, null, 5]);  // kept from before, at once
  await p.settle();
  assert.equal(p.api.participation.universe, UNIVERSE.NIFTY);
});

test("a reply for another chart's universe, asked while the chart was changing, is dropped", async () => {
  const p = await page(undefined, "NSE:NIFTY 50", {NIFTY: ROWS, BANKNIFTY: [[T0 + 180, 7, 0, 0, 7, 1]]});
  // The page has switched to NIFTY BANK, but its bars (and so its scope) have not arrived yet.
  p.api.state.instrument = "NSE:NIFTY BANK";
  p.restyle(() => {});
  await p.settle();
  assert.deepEqual(p.values("partAdd"), [3, null, null, 5]);
  assert.equal(p.api.participation.universe, UNIVERSE.NIFTY);
  assert.equal(p.api.participation.rows["NIFTY|3"].has(T0 + 180), false);
});
