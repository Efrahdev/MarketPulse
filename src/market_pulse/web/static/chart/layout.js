"use strict";
// Market Pulse chart layout and OI participation arithmetic, kept apart from app.js so tests can run them alone.
//
// Panes, top to bottom: price (always), OI change (when placed in its own pane), OI participation, open interest
// (when placed in its own pane). An item placed "overlay" draws in the price pane on a scale of its own, so its
// numbers never share an axis with price:
//   price, VWAP, previous-day VWAP  the price pane's right scale
//   volume                          scale "volume", the bottom 18% of the price pane
//   OI change and its average       one scale (the average is the threshold the bars are shaded against): the right
//                                   scale of their own pane, or scale "doi" in the price pane from 50% to 80% of its
//                                   height, clear of volume
//   OV ratio and its EMA            scale "ov" (a percentage), in the upper part of the OI change band
//   open interest                   the right scale of its own pane, or scale "oi" in the price pane above volume
//   OI participation bars           the right scale of their pane: additions up, reductions down from zero
//   OI breadth line                 scale "breadth", fixed from -100 to +100 in the participation pane
(() => {
  const IN_DOI = new Set(["doi", "doiAvg", "ovAvg", "ov"]);
  const IN_PART = new Set(["partAdd", "partCut", "breadth"]);
  const WEIGHT = {price: 3.2, doi: 1.15, part: 0.95, oi: 0.85};

  // The group an item belongs to: the pane it draws in when that pane exists.
  const group = key => IN_DOI.has(key) ? "doi" : IN_PART.has(key) ? "part" : key === "oi" ? "oi" : "price";

  // Which panes exist for a style, top to bottom.
  function panes(style) {
    const list = ["price"];
    if (style.doi.visible && style.doi.placement === "pane") list.push("doi");
    if (style.part.visible) list.push("part");
    if (style.oi.visible && style.oi.placement === "pane") list.push("oi");
    return list;
  }

  // The pane index an item draws in: its group's pane, or the price pane when that group is overlaid.
  function paneIndex(style, key) {
    const i = panes(style).indexOf(group(key));
    return i < 0 ? 0 : i;
  }

  // Whether an item is drawn at all. The OI change pane's companions follow it; the breadth line is optional.
  function shown(style, key) {
    if (IN_PART.has(key)) return style.part.visible && (key !== "breadth" || style.part.breadth);
    return style[key].visible && (!IN_DOI.has(key) || style.doi.visible);
  }

  // {id, margins} of the price scale an item uses; margins only for scales other than a pane's right scale.
  function scale(style, key) {
    const overlay = group(key) !== "price" && paneIndex(style, key) === 0;
    if (key === "volume") return {id: "volume", margins: {top: 0.82, bottom: 0}};
    if (key === "doi" || key === "doiAvg") return overlay ? {id: "doi", margins: {top: 0.5, bottom: 0.2}} : {id: "right"};
    if (key === "ov" || key === "ovAvg") return {id: "ov", margins: overlay ? {top: 0.5, bottom: 0.32} : {top: 0.24, bottom: 0.38}};
    if (key === "oi") return overlay ? {id: "oi", margins: {top: 0.1, bottom: 0.22}} : {id: "right"};
    if (key === "breadth") return {id: "breadth", margins: {top: 0.08, bottom: 0.08}};
    return {id: "right"};
  }

  // Stretch factor per pane. Price over one pane keeps its earlier 3.4 : 1.
  function weights(list) {
    return list.length === 2 ? [3.4, 1] : list.map(name => WEIGHT[name]);
  }

  // One participation row [time, A, R, U, N, flags] for display (web/participation.py): A and R the stocks with an
  // unusual OI rise or fall (at or above their own chart's average), U the rest of the stocks with usable data, N =
  // A + R + U. `mode` "counts" or "percent" (of N); `universe` the configured stocks. Missing = universe - N.
  // Breadth = 100(A-R)/N, from -100 (every valid stock had an unusual fall) to +100 (every one an unusual rise).
  // With no valid stock, nothing is drawn. The page shows A and R only; U stays in N (owner, 16 Dec 2026).
  function derive(row, mode, universe) {
    if (!row) return null;
    const [, a, r, u, n, flags] = row;
    const pct = v => n > 0 ? 100 * v / n : null;
    return {
      a, r, u, n,
      missing: universe != null ? universe - n : null,
      coverage: universe > 0 ? 100 * n / universe : null,
      add: n > 0 ? (mode === "percent" ? pct(a) : a) : null,
      cut: n > 0 ? (mode === "percent" ? -pct(r) : -r) : null,
      addPct: pct(a), cutPct: pct(r), restPct: pct(u),
      breadth: n > 0 ? 100 * (a - r) / n : null,
      closed: Boolean(flags & 1), provisional: Boolean(flags & 2),
    };
  }

  window.PulseChartLayout = {group, panes, paneIndex, shown, scale, weights, derive};
})();
