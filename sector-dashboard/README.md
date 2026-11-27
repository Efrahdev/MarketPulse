# Sector Pulse

A local intraday dashboard for TradingView Pine Screener scans of NSE F&O stocks. It runs on your own computer with plain Python. There is nothing to install, it needs no internet, and no data leaves the machine. Every number comes from fixed rules, so the same scans always give the same picture.

## Run it

1. Install Python 3.9 or newer from python.org (on Windows, tick "Add Python to PATH").
2. Unzip `sector-dashboard.zip`, open a terminal in that folder, and run:

   ```
   python app.py          (Windows)
   python3 app.py         (Mac or Linux)
   ```

3. Your browser opens at http://127.0.0.1:8765. On the first run a **demo day** is loaded, so every view has something to show. It has 25 scans from 09:30 to 15:30. The 12:15 scan holds the real values of your 26 Nov paste, except the OI added % and OI reduced % columns, because that paste used the old Screener 2 format. The other scans, and the OI added % / OI reduced % readings and OI bar counts in every scan, are synthetic (made up by a fixed formula). The demo files use the Screener 2 version 2.05 layout. Remove the demo from the **Data** tab whenever you like.

Stop the app with Ctrl+C. All data lives in `data/sector_pulse.db`, one SQLite file (a small database in a single file). To back it up, copy that file.

## Adding a scan

Click **Add scan** (or drop a CSV file anywhere on the page). The panel asks for four things, and the **Add scan** button stays off until all four are set:

| Field | What happens |
|---|---|
| **CSV file** | The Pine Screener export. Only CSV is accepted. The panel shows how many rows and columns it found, and whether the OI bar counts (Screener 2.05) or the older OV % columns are there. |
| **Date** | Starts as today's date in IST. |
| **Candle timeframe** | Four tags: 5, 15, 30 and 75 minutes. The app remembers your last choice. |
| **Capture time (IST)** | Required. A dropdown from the first candle close to 15:30, in 15-minute steps (5-minute steps when the timeframe is 5). The app fills in a suggestion: the latest candle close by the clock if you are adding today's scan live, otherwise the next candle after your last scan. With no scan yet and the market not open, it stays empty so you must choose. Times marked "has a scan" will replace that scan; times marked "mid-candle" are not a candle close. |

Under the time, the panel shows how many completed candles that time means (for example "12 completed 15-min candles since 09:15").

Rows for **ES1!** and **USDINR1!** are dropped on upload (the list is `ignore_symbols` in `reference/config.json`). **NIFTY** and **BANKNIFTY** are kept and shown as the index return.

Other ways in:

- **Inbox folder:** save CSV exports into `inbox/` with a name like `2026-11-27_1215_15m.csv` (date, capture time HHMM in IST, timeframe). They are added within a few seconds and moved to `inbox/done/`. A file with no time in its name is moved to `inbox/failed/` with a note, because the capture time is required.
- **Command line:** `python app.py ingest path/to/file.csv --time 12:15 --tf 15`

Capture each scan within a minute of a candle close, so every scan describes the same completed candles.

## Moving through the day

The bar at the top holds the day, a **timeline** of the session (09:15 to 15:30) with one dot per scan, and the time you are viewing. Click or drag the timeline, use the arrow buttons, or press ← and →. **Live** keeps the page on the newest scan; the page checks for new scans every 5 seconds. Nothing after the scan you are viewing is ever used, and charts shade the rest of the session.

**All stocks / F&O map** sets the universe: every stock in the scan (unmapped names get their own "Unmapped" row), or only the names in your sector map. Index and futures rows never enter breadth.

## The views

| Tab | Question it answers | What is on it |
|---|---|---|
| **Pulse** | Is the move spreading, and is it still spreading in the last candle? | A one-line read of the session, the index cards, vital signs, **The session** (breadth through the day), **Since [time]** (what changed in the latest interval, with the stocks that had an unusual OI addition or reduction in the latest candle), **OI by sector** (unusual events per candle), **Where the breadth is**, and **Beneath the surface**. |
| **OI build-up** | Where is open interest being added hardest and most consistently? | **Shocks and tremors** first: your four readings of the OI columns, one panel each (one big shock, steady build-up, building with conviction, unwinding), every stock with its strip. Then the three criteria (net OI %, consistency, change since the previous scan), the **OI heat map** (one tile per stock, grouped by sector; click a tile to drill into its industry) and the ranked **Leaders** table with the unusual-addition strip for every name. |
| **Sectors** | Which groups move together, which are turning, and is OI building there? | **Drill down** (pick a sector, then its industries and stocks, with every OI column), **Rotation through the day** (heat grid per candle with a measure picker), the **Scorecard** at the scan you are viewing, and **Sector cards** (median Price % and median net OI % through the day). |
| **Stocks** | Which names have direction, location and activity agreeing? | The **Conviction map**, the stock detail panel and the **Bullish**, **Bearish** and **All stocks** tables, with a sector filter and search. |
| **Flows** | Where is volume unusual, and is OI building beside it? | **Sector participation** (RVOL and OI side by side), **Highest RVOL now**, **Volume picking up** and **Volume through the day**. |
| **Data** | Can I trust this scan? | Start with live data, display settings, scans of the day (with delete and CSV export), the data-quality report, datasets and the metric registry. |

**Stock detail** (the side panel): Price %, OI %, RVOL, location, this candle's OI added % and OI reduced %, unusual additions and cuts as k of today's candles (with the largest one), both OV % values when the scan has them, the sector and industry scores, the bullish/bearish status, the **OI recurrence** strips, and Price %, OI % and RVOL through the day.

## Rules (all deterministic)

- **Day breadth:** up = Price % > 0, down = Price % < 0, unchanged = 0. A/D ratio = up ÷ down. Every count out of a total shows its % beside it.
- **Last-candle breadth:** the change in Price % between two scans, only for names present in both ("matched names"). It is in points of the previous close, not a true candle return. If a scan was missed, the interval spans more than one candle and is labelled a gap.
- **Candles so far (N):** completed candles from 09:15 to the capture time at the chosen timeframe. A forming candle never counts.
- **Location ladder** from the PD flags (PD = previous day): at or below PD low, above PD low, above PD VWAP, above PD high. Impossible flag combinations are left blank and listed in the quality report.
- **Bullish:** Price % > 0, above PD VWAP and RVOL > 100. "Strong" if also above PD high. **Bearish:** Price % < 0, at or below PD VWAP and RVOL > 100. "Strong" if also at or below PD low. OI never decides these labels.
- **Sector and Industry score** (how the stock's own group is doing):
  - Direction is **up** when the group's median Price % is above 0 and at least 60% of its names are up; **down** when the median is below 0 and at least 60% are down; otherwise **mixed**.
  - **OI building** means the group's median net OI % is at least +1.5%, or it rose by at least 0.25 points since the previous scan.
  - Score = direction, doubled when OI is building: **▲▲ Strong up** (+2), **▲ Up** (+1), **◆ Mixed** (0), **▼ Down** (−1), **▼▼ Strong down** (−2). Hover a score for the reasons behind it. Groups with fewer than 3 names show a dashed, faded pill. The thresholds are `score_breadth_share`, `score_oi_high_pct` and `score_oi_rise_pp` in `reference/config.json`.
- **OI up / down:** names whose net OI % (near + next futures, against the previous session) is above or below zero.
- **OI rising / falling** and **RVOL rising / falling:** names whose net OI % or RVOL went up or down since the previous scan (matched names only).
- **The OI columns** (Screener 2 version 2.05; checked line by line against its source):
  - **OI %** = how far net OI (near + next futures) has moved against the previous session.
  - **Δ OI %** = how that OI % reading changed between two uploaded scans, in points.
  - **OI added %** = 100 × this candle's OI addition ÷ the average addition candle of the same timeframe over roughly the prior 20 sessions. So 100 = an average addition, 240.30 = 2.4 times the average. **OI reduced %** is the mirror for reduction candles, with its own separate average. 0 = the candle did not add (or cut) OI. Blank = no valid ΔOI or no average yet, shown as n/a, never as zero.
  - **OI added bars** (column 9) = how many of today's candles so far, 09:15 up to and including the selected one, had a valid addition strictly above the same average as OI added %. **OI reduced bars** (column 10) is the mirror. A candle whose ΔOI is not valid counts in today's candles but can never be above average.
  - The averages come from every earlier day the screener has loaded (500 candles: about 19 days on 15 min, about 6 on 5 min), never from today, any time of day, roll mornings left out.
- **Unusual OI event:** a candle whose OI added % (or OI reduced %) is **above 100**, that is above its own average (`oi_event_above` in `reference/config.json`). Each scan reads the candle that closed at its capture time, so every event belongs to one candle and is counted once, even if two scans read the same candle.
- **OI recurrence (the seismograph):** one bar per candle. Height = the size against average, capped at 3 times; a notch on top means it was bigger than the cap. The dashed line is the average (100). Coloured bars are unusual, grey bars are ordinary, a dashed empty slot is a candle no uploaded scan read. One large shock and eight small tremors both show: the shock as one tall bar, the tremors as many short coloured bars just over the line.
- **k / N** beside the strip = unusual candles ÷ candles. With Screener 2.05, k is its own bar count and N is today's candles so far, so the count stays complete even when scans were missed. A missed candle's size stays unknown: its slot is dashed, and tinted when Screener 2's count says an unusual candle happened somewhere in that run. With older exports, k and N are rebuilt from the candles the scans read. To fill a missed candle, run Screener 2 with its Candle setting on that candle and upload it with that capture time.
- **Cross-check on every scan:** the bar count and the reading must agree. Across two neighbouring candles the count rises by exactly 1 when the newer candle's OI added % is above 100 and by 0 otherwise. The count never falls during the day, never exceeds the candles so far, and is never below the unusual readings already seen. Any break is listed in Data quality and in the scan notice.
- **Shocks and tremors** (OI build-up tab), from `oi_patterns` in `reference/config.json`:
  - **One big shock:** the largest OI added % read today is at least 200 (twice the average) and OI added bars is 2 or less. The dashboard keeps every scan's column 4, so a morning shock stays visible after its candle has passed.
  - **Steady build-up:** OI added bars is at least 3 and at least 30% of today's candles, however modest each one.
  - **Building with conviction:** over the last 4 candles, OI % rose and OI added bars rose by at least 2. (Over a single candle this would just repeat column 4, so it is measured over a window.)
  - **Unwinding:** over the last 4 candles, OI % fell and OI reduced bars rose by at least 2.
- **Both sides above zero:** a single candle either adds or cuts OI. If a row shows both readings above zero, that candle is left out of the counts and listed in the data-quality report.
- **Old exports:** files from Screener 2 before v2.03 sent these columns as a share of the day's candles. The app recognises them on upload and warns you to re-export.
- **Total OI added / reduced** (for a sector or industry): the sum of unusual events over its names, so it counts candles with an unusual OI addition (or reduction) so far today. "+3" beside it means three new events in the latest candle.
- **RVOL bands** (Activity lane): at or below 50, above 50 to 100, above 100 to 200, above 200. The two upper bands together are the "RVOL above 100" count.
- **OV % futures** (Screener 2 before 2.05 only; their columns are hidden when a scan does not have them) = 100 × today's OI change ÷ near + next futures volume from 09:15 to the scan's candle. On a roll day it uses the shared contract's OI change and that contract's volume only. **OV % cash** = 100 × the same OI change ÷ the stock's cash volume from 09:15. Both are read as today so far, as the screener sends them. Sector views show their median.
- **Blank is not zero:** a blank cell is stored as missing, with its raw text, and every count states its own denominator.
- **Colour means one thing each:** green/red = price direction, blue/orange = OI added/reduced, violet = RVOL. Everything else is neutral grey. The colour pairs were checked for colour-blind safety in both themes.

## Data model (flexible by design)

`data/sector_pulse.db` stores data in "long" format (one value per row), so a new screener column needs no code change:

| Table | One row per | Holds |
|---|---|---|
| `snapshot` | scan | dataset, date, capture time, timeframe, candles so far, the raw file, warnings |
| `snapshot_row` | scan × symbol | description, row order |
| `observation` | scan × symbol × metric | value (NULL when blank) and the raw cell text |
| `metric` | column | label, kind (pct, rvol, avg, count, flag, number, text), header aliases, meaning |
| `instrument` | symbol | sector, industry and class (stock, unmapped, index, future) |

The views `v_core_wide` (the standard columns, including the two OI bar counts and the older OV % columns, side by side) and `v_observation` (every value with its sector) are ready for any SQLite tool or Excel.

**When TradingView adds a column**, it is registered automatically on first sight and stored. To give it a proper name, kind or extra header aliases, edit `reference/metrics.json`, then run `python app.py reprocess`. Every stored scan is re-read from its raw text, so nothing needs to be uploaded again.

**Sector map:** `reference/sector_map.md` is a copy of `FO_TradingView_Sector_Map_2026-11-26.md`. To assign an unmapped name or correct a sector, add a line to `reference/instrument_overrides.csv` and click **Reload sector map and overrides** on the Data tab.

## Settings

`reference/config.json` holds every threshold. Edit it and restart the app. The main ones:

| Key | Default | Meaning |
|---|---|---|
| `rvol_active` | 100 | RVOL above this counts as active |
| `thin_group_n` | 3 | groups with fewer names are faded |
| `ignore_symbols` | ES1!, USDINR1! | rows dropped on upload |
| `index_symbols` | NIFTY, BANKNIFTY | rows shown as the index return |
| `timeframes` | 5, 15, 30, 75 | the timeframe tags in the upload panel |
| `score_breadth_share`, `score_oi_high_pct`, `score_oi_rise_pp` | 0.6, 1.5, 0.25 | the score rule above |
| `heat_clamp_price_pct`, `heat_clamp_interval_pp`, `heat_clamp_oi_pct`, `heat_rvol_max` | 2.0, 0.5, 3.0, 250 | where heatmap colours reach full strength |
| `oi_event_above` | 100 | OI added % or OI reduced % above this counts as an unusual OI event |
| `oi_patterns` | 200, 2, 3, 0.3, 4, 2 | the four readings in Shocks and tremors (shock size, most bars for a shock, fewest bars and share for steady, window candles, bars needed in the window) |

## Commands

```
python app.py                    start the dashboard
python app.py serve --port 8800 --no-browser
python app.py ingest FILE.csv --time 12:15 [--date 2026-11-27] [--tf 15] [--dataset live]
python app.py demo               reload the demo day
python app.py reprocess          re-read every stored scan with the current metrics.json
python app.py reload-map         re-read the sector map and overrides
python app.py days               list stored days
python -m unittest discover -s tests     run the checks
```

## Files

```
app.py                     entry point and command line
sdash/db.py                schema, metric registry, sector map loader
sdash/ingest.py            file reader, checks, storage
sdash/analytics.py         every statistic, the scores, the change log, data quality
sdash/server.py            local web server (127.0.0.1 only) and the inbox folder
sdash/demo.py              demo-day generator and loader
static/                    the dashboard page (HTML, CSS, JavaScript; no external libraries, works offline)
reference/                 config.json, metrics.json, sector_map.md, instrument_overrides.csv
sample/                    your 26 Nov 12:15 paste as TSV (old Screener 2 format, the demo's source), the demo's 12:15 scan as CSV
                           (current format, good for a test upload) and the 25 demo scans
tests/                     unit tests against your real paste (92 up / 71 down, 86 / 39 / 28 / 58)
```
