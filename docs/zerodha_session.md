# Zerodha session and backfill

Run [start_session.cmd](../scripts/start_session.cmd) before market open on Friday 4 December, with the original collector window closed if it already owns the operating DuckDB. Enter the Kite API credentials in the local console and approve the Kite sign-in in the browser. The launcher then starts the original WebSocket collector, the background REST backfill, and the five-page local dashboard using the same session. Collection defaults to 16:00 IST. The chart stays open after the final backfill. The original standalone collector launcher can also run the collector by itself.

On **Stocks**, use **Open full chart** on the intraday preview to open the chart in a separate tab. The opened tab has a **Full screen** control, pan, zoom, crosshair, price candles, OI columns, prior-session VWAP and an indicator data window. Select a stock's cash symbol to see the two-leg screeners. A dated futures chart shows its own prices, VWAP and OI. Missing values display as dashes. The live candle moves with the latest price every 2 seconds. Every 15 seconds the chart asks only for the candles from the last few minutes, with their indicators, and updates those candles in place. A new candle also triggers that update. The data window downloads only the data set it shows, and switching data sets fetches the new one. Forming and WebSocket candles are marked provisional. **Gaps** shades each price gap with a light band, on every timeframe: green when a candle's low is above the previous high, red when its high is below the previous low. When later candles trade into a gap, the traded part ends and only the untraded part carries on to the right. The band ends when price has traded across it. Untick **Gaps** to hide the bands; the link remembers the choice.

**MAIN** is the default OI view on the 3-minute cash chart and is also available at 15 and 75 minutes. Both dated futures legs use the 09:15 IST cash clock, including the cash close. A futures slot contributes only if a cash slot starts at the same time. The larger candles sum those exact 3-minute slots. The data window shows how many slots had OI from both legs. Like the Pine script, MAIN can use one leg if the other has no OI print. Kite minute history supplies the first observed OI in the opening slot and its last observed OI. The exact opening OI print requires higher-resolution data.

The chart includes the current expiry cycle from its first session after the previous monthly expiry. The signed-in history job requests that cycle and at least one earlier cycle for cash history. MAIN uses the available dated near and next contracts as the backfill arrives. Expired legs that Kite cannot supply remain missing.

MAIN freezes the OI addition, OI reduction and OV ratio averages at the previous session's closing values. It feeds every valid positive 3-minute OI change into the addition EMA and every valid negative change into a separate EMA using its magnitude. Each EMA starts with 750 eligible samples. The status line labels a mean still seeding, and steady and unusual tests start when the addition EMA is ready. Steady and unusual slots meet 100% and 150% of the OI EMA respectively. The default minimum is one qualifying slot on 3 and 15 minutes, and three on 75 minutes, scaled for a short final candle. Each net-adding candle counts once per qualifying category. An outline can also appear on a net-reducing candle when enough of its slots passed. The chart shows the EMA line at 3 minutes and the value in the status line at every MAIN interval. Turn on **Reduction EMA** to show the reduction line and value.

The white dot marks the price of the largest trade reported by the live Kite feed. The collector saves each minute's winning price, trade quantity and exchange trade time. Each chart interval picks the largest of those minute winners, with the earlier trade winning ties. Kite's historical candle backfill does not create dots, and index charts have no traded price of their own. The WebSocket is a stream of exchange snapshots, so the mark is the largest trade received. [Kite WebSocket fields](https://kite.trade/docs/connect/v3/websocket/) · [Zerodha's explanation of snapshot data](https://kite.trade/forum/discussion/15357/discrepancy-in-tick-data-aggregates)


## Market Pulse pages

The dashboard and chart read the same Zerodha watchlist. Each underlying appears once. The chart exposes its cash instrument and dated futures in the instrument selector. Before sign-in the configured roster is visible. After instrument resolution the watchlist uses the subscribed roster.

| Page | What it shows |
|---|---|
| Market Pulse | Benchmarks, market breadth, prior VWAP, movers and futures OI at the selected close |
| Scan | Expiry-cycle rankings, legacy factor weights, sector and industry drill-down, session columns and readable-factor coverage |
| Sectors | Sector and industry breadth, scores and stock drill-down |
| Stocks | Stock board, daily candle history, OIC and a preview that pops out into the shared-watchlist chart |
| Setup | Legacy daily-run layout, NSE delivery coverage, scans, display settings and glossary |

Date selection ignores obsolete responses. A session with official NSE reports and no Zerodha candles is labelled **NSE close**. Market Pulse, Scan, Sectors and Stocks can be reviewed using those daily readings. Intraday plots and candle-based OI evidence populate as Kite minutes arrive.

In **Setup**, **Fetch EOD data and run strategy** validates archived files, fetches missing official NSE reports, loads them into the operating DuckDB, and rebuilds the daily strategy and weekly stock cards. **Run strategy only** rebuilds from imported reports. The file grid and run log work before Kite sign-in. Put manually supplied NSE reports in the project’s **data/nse/inbox** for the next full run. The project’s verified local raw NSE files live under **data/nse/daily**.

Scan and OIC consume the available dated futures and one-minute cash data. Cash history starts at least 100 calendar days before the session when Kite can provide it. Inputs with missing official expiry-day OI and roll corrections stay blank where the legacy calculation requires them. Daily prices on Stocks are derived from the final regular cash candle. Official settlements and verified TradingView parity remain separate checks.

## Acquisition and continuity

- The dated NFO master selects all unexpired monthly futures for the stock underlyings and for NIFTY and BANKNIFTY. Cash minutes from Kite supply the dependencies of the stock Pine scripts. The documented monthly trading cycle determines the nominal audit start. Requests start 115 days before expiry to include any earlier published minutes. The API's first returned candle is observable. The instrument master does not provide a listing timestamp.
- History requests use 45-day maximum windows, Kite's minute endpoint, no continuous-contract stitching and futures OI. The most recent two minutes are left to the WebSocket to give the REST endpoint time to publish. A stored request ledger resumes unfinished ranges. Each detected gap span receives a second request. Remaining gaps, missing OI, empty windows and failures are visible in market.history_gaps and market.history_requests. An empty minute can represent a minute without a trade. Counts in the ledger describe requests and can include overlap.
- The market.candles_1m view prefers the historical source where both sources cover a minute. WebSocket observations stay in the source table, including when the official bars supersede them in the chart. The local endpoint /api/continuity?day=2026-12-04 exposes per-instrument overlap and differences in prices, volume and OI. Compare the feed coverage along with the per-instrument API gap ledger after the last pass.
- Pine screeners use the stock cash session and dated-contract alignment. The calendar in config/market_calendar.json holds the 2026 holiday list, a provisional 2027 list and the closing-time eras, including the December 7 change. Add the 2027 NSE circular there when it is published; the session warns until that year is marked official. The WebSocket collector saves its raw quotes as sampled candles. If the session is interrupted, restart the session launcher after sign-in to resume history and rejoin the live stream.
- Use start_session.cmd --history-only for a single broker backfill after hours, --offline to view stored data, or --symbols NIFTY BANKNIFTY SBIN for a limited pilot. Let the existing database owner exit before opening a second service against the same file.

Official references [Kite historical data](https://kite.trade/docs/connect/v3/historical/), [Kite API limits](https://kite.trade/docs/connect/v3/exceptions/#api-rate-limit), [NSE stock futures](https://betanseapi.nseindia.com/static/products-services/equity-derivatives-individual-securities), [Zerodha session timings](https://zerodha.com/z-connect/general/changes-to-closing-auction-session-cas).

## TradingView comparison

Run the read-only comparator against an export for the same symbol, interval and timestamp after Kite bars have arrived. It reads the reference CSV in place and prints field differences. The comparator uses the CSV only as a reference.

    python -I scripts/compare_tradingview.py "path-to-export.csv" NSE:SBIN --interval 5

Add --dataset first, tracker, footprint, footprintTest or export to compare the other data windows against a timestamped TradingView chart export. Use a fresh export and compare closed historical rows. Footprint buy/sell volume, net delta, point of control and value-area levels require TradingView's footprint feed. The independent collector has sampled tick updates and Kite minute OHLCV/OI. Seconds-based child candles and unavailable expired-leg inputs also remain blank. The implementation uses actual expiries for roll alignment. A vendor comparison is still required for timestamp and OI units, price and volume, formula differences, and live continuity.

## Delivery percentage

Setup can import the original NSE security-wise delivery CSV directly. The application stores report revisions and the nightly run loads the archived NSE files. The Stocks tab shows the latest 20 delivery sessions and the corresponding daily price and futures OI. Historical TradingView candles are excluded from the preview.
