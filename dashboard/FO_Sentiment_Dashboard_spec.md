# F&O Market and Sector Sentiment Dashboard — rules for review (26 Nov 2026)

Status: **not built yet.** Your message asked for nothing ambiguous, so this file writes your rules back, marks every
gap, and gives a recommended default for each. Reply with the numbers you want changed ("all defaults except Q3 and Q7")
and I build version 1.00 as `indicators/FO_Sentiment_Dashboard_1.00.txt`.

Labels used below:
- **[YOURS]** your rule, unchanged.
- **[GAP]** your message does not say; my default is shown and you choose.
- **[MINE]** my suggested improvement. Off unless you say yes.

---

## 0. The hard wall: Pine cannot read ~200 stocks in one script

Every stock the dashboard reads needs a **data request** (one `request.security` call: one symbol fetched into the script).
A Pine script may make **40 unique requests** (64 on TradingView's top plan). I could not re-check the docs from this
session (TradingView's site is blocked here and the TradingView test tool hit its daily limit), so I will confirm the exact
number with a test before building.

What one stock costs, using the same data as your OI Addition Tracker (near-month `1!` + next-month `2!` futures OI):

| Data per stock                          | Requests | Stocks at 40 | Stocks at 64 |
|-----------------------------------------|:--------:|:------------:|:------------:|
| Cash price + volume, 1! OI, 2! OI       | 3        | 13           | 21           |
| Cash price + volume, one formula `1!_OI + 2!_OI` (untested) | 2 | 20 | 32 |
| Cash price + volume, 1! OI only         | 2        | 20           | 32           |

Why not "1! OI only": near-month OI falls sharply every expiry week as traders roll to next month. The dashboard would show
"OI unwinding" across the whole market every month when nothing real happened. Near + next fixes that.

The NSE F&O list has about 200 stocks. So the full universe, with per-stock breadth, OI and RVOL, **does not fit in one
script.** Tuples (several values returned from one request) do not help: one request still reads one symbol.

### The realistic routes (you choose — this is the decision card in the thread)

**Route 1 — One dashboard, curated list. [recommended]**
You (or I, by sector and OI size) pick 13 to 32 stocks. Every feature works exactly as you asked: breadth, price, OI, RVOL,
sparklines, ranking. Weakness: a sector with 2–3 stocks gives thin breadth ("2 up, 1 down"), so I would show fewer sectors
(say 8–10) with 3–4 stocks each rather than 18 sectors with 1–2 each.

**Route 2 — Sector totals from symbol formulas (needs a test first).**
TradingView accepts a formula as a symbol, for example `NSE:TCS1!_OI*3900 + NSE:INFY1!_OI*1800 + …`. One request then
returns a whole sector's total. That could cover all ~200 stocks for **sector price and sector OI** in about 36 requests.
It **cannot** give advancers/decliners (a total cannot tell how many members rose), and volume of a formula symbol may not
exist. It is untested: I don't yet know if formulas accept `_OI` symbols, how many symbols one formula takes, or what
happens when one member has no candle.

**Route 3 — Several copies of the indicator, one per group of sectors.**
Each copy covers 13–32 stocks and draws its own panels. Covers everything, but copies cannot see each other, so there is
**no ranking across all sectors and no single overall-market section** — the two things you said matter most.

**Route 4 — Screener companion + curated dashboard (hybrid).**
Why the Pine Screener has no cap: it runs your indicator **once per stock**, as if you opened ~200 separate charts.
Each run has its own 40-request budget, and your FCOI Screener uses only 5 of them. The price is that no run can see
another, so the screener gives **one row per stock and nothing added up across rows**: no sector totals, no
advancers/decliners count, no sparklines, and columns can only be numbers. It also keeps only the last 500 candles, takes
no timeframe or symbol inputs, and (as far as I know) fills when you run a scan rather than streaming live.
The hybrid has two parts:
- (a) A per-stock screener indicator for the whole F&O watchlist. Columns: price % (from the previous close), OI % (near + next),
  RVOL, regime code (1 long build-up, 2 short build-up, 3 short covering, 4 long unwinding, 5 quiet decline), sector code.
  You sort and filter it. Filtering "price % > 0" shows the number of rows, which gives you breadth for the whole universe by hand.
- (b) The Route 1 dashboard for the aggregate view, sparklines and sector ranking, on the curated list.
Weakness: the full-universe numbers and the dashboard's numbers come from different stock sets, so they can disagree.

Route 5, outside Pine: a small Python job that pulls NSE data for all ~200 stocks and draws the dashboard as a web page.
No limit on stocks, but it leaves TradingView. Mentioned once so you know it exists.

---

## 1. Display

- [YOURS] Dashboard only. No candles, plots or chart elements. Compact, dense, easy to scan. Equal-size sector panels.
  Clear colours for positive / negative / neutral. Updates as data arrives.
- Pine cannot hide the main chart's candles itself. You hide them once in chart settings (Symbol → untick body, borders,
  wicks), or the indicator sits in its own pane that you enlarge.

**Q1 [GAP] How to draw the sparklines** (tiny trend graphs). Pine has no sparkline object.
- **A. Table with text sparklines [recommended].** The whole dashboard is a table (a grid fixed to the screen). Each
  sparkline is a row of block characters `▁▂▃▄▅▆▇█`, one per candle. Always aligned, never moves when you zoom or scroll.
  Coarser: 8 height steps. A table cannot scroll, so sectors that do not fit fall off the bottom — fine, because ranked
  sectors are at the top (your rule 5). An input lets you page to the lower sectors.
- **B. Drawn canvas.** Boxes for panels, real lines (`polyline`) for sparklines. Smooth graphs and you can scroll down, but
  panel size changes when you zoom the chart, and positions are tied to candles, so it can look untidy.

---

## 2. Section A — the whole F&O universe as one market

| Item | Your rule [YOURS] | What is missing [GAP] → my default |
|---|---|---|
| Breadth | Advancing, declining, unchanged, net (A − D), A/D ratio, breadth sparkline | Q2 baseline; "unchanged" = within ±0.00%? → default: change rounded to 0.00% |
| Price strength | % change, direction, sparkline; "aggregation chosen carefully" | Q3 method |
| OI strength | Aggregate OI, change, % change, rising/falling, sparkline | Q4 method |
| RVOL strength | RVOL, rising/falling vs normal, sparkline | Q5 definition |

**Q2 [GAP] Measure from when?**
- **A. Previous day's close [recommended]** for price and breadth (this is how NSE counts advances/declines).
  OI from the previous day's **last OI print**, as in your OI Addition Tracker.
- B. Today's open (09:15). Shows only today's intraday behaviour and ignores the gap. (Your First Candle screener used
  this for "Today's change %".)
- I can make it an input with A as default.

**Q3 [GAP] How to combine price across stocks.**
- **A. Equal-weight average % change [recommended].** Each stock gets one vote, the same as breadth. Simple to explain.
- B. Median % change. Same idea, but one stock jumping 15% cannot drag the number.
- C. Turnover-weighted (₹ traded). Big, busy stocks count more; behaves like an index.

**Q4 [GAP] How to add OI across stocks.** Raw OI numbers of different stocks cannot be added: they are different
companies with different lot sizes and prices (1 lakh shares of a ₹100 stock ≠ 1 lakh of a ₹4,000 stock).
- **A. OI value in ₹ crore at a fixed price [recommended].** Aggregate OI = Σ (OI × the stock's previous close).
  Change and % change use the **same fixed price**, so a price move alone can never look like OI being added.
- B. Equal-weight average of each stock's OI % change. Every stock one vote, but no "total OI" number.

**Q5 [GAP] RVOL (relative volume) definition.** Your earlier tools use: a candle's cash volume ÷ the average cash volume
of the candles at the **same time of day** on the last 20 days (at least 5). I keep that base and ask two things:
- Q5a. **Cumulative to now [recommended]:** volume from 09:15 to this moment ÷ average volume from 09:15 to the same
  time on the last 20 days. Steady, answers "is today busier than usual so far?". Or: **latest candle only** (as in your
  tracker): faster, but jumpy.
- Q5b. Combining stocks: **₹ turnover ratio [recommended]:** Σ today's ₹ traded ÷ Σ normal ₹ traded ("the market
  has traded 1.3 times its usual rupees"). Or: median of each stock's RVOL (one vote each).
- RVOL is **cash** volume, as in your tracker. Say if you want futures volume instead.

**Q6 [GAP] Sparkline span.** Default: today only, from 09:15, one point per closed chart candle (on a 15-min chart about
25 points; on 5-min about 75, squeezed to the last 30). Alternative: last N days, one point per day.

---

## 3. Section B — one panel per sector [YOURS]

Same structure in every panel:

```
┌──────────────────────────────────────────────┐
│ IT                         ▲ 5   ▼ 2   = 0    │
│ Price +0.84%    OI +3.1% (+₹412 cr)   RVOL 1.6×│
│ ▂▃▃▄▅▅▆▇          ▃▃▄▅▆▆▇█          ▂▂▃▅▅▆▇█   │
│ LONG BUILD-UP                                 │
└──────────────────────────────────────────────┘
```

The last line (the regime tag) is **[MINE]**: your message names the regimes in Section C, so showing which one applies
seems natural. Price, OI and RVOL inside a sector use the same methods as Q3–Q5.

**Q7 [GAP] Sector list.** Your message gives none. TradingView's own sector field uses a US-style classification that
does not match NSE. Default: I write a fixed list in the code from NSE's industry classification, kept as an editable
text box (`SYMBOL = Sector` lines) so you can change it without touching code. Which stocks go in depends on the route.

---

## 4. Section C — ranking [YOURS: important sectors at the top, more important than seeing every sector]

Your conditions, made testable. "Up / down" use thresholds so tiny wiggles count as neutral:

| Regime | Price | OI | RVOL | Source |
|---|---|---|---|---|
| Long build-up | up | up | — | [YOURS] (named "OI addition"; standard F&O reading) |
| Short build-up | down | up | — | [YOURS] (OI addition) |
| Short covering | up | down | — | [YOURS] |
| Long unwinding | down | down | — | [YOURS] ("OI unwinding") |
| Quiet OI decline | any | down | below "high" | [YOURS] "OI declining without a large RVOL increase" |
| RVOL surge | any | any | high | [YOURS] "increase in relative volume" |

**Q8 [GAP] Thresholds.** Defaults (all inputs): price neutral band ±0.25%; OI up/down beyond ±1.0%; RVOL "high"
≥ 1.5×. Please give your own numbers if you have them.

**Q9 [GAP] What "quiet OI decline" means to you.** I read it as positions being closed calmly (expiry roll-off or
traders losing interest), weaker than an active unwind. Tell me if you read it differently — it changes its colour and
rank.

**Q10 [GAP] Ranking order.**
- **A. One activity score, highest at the top [recommended].** Score = how unusual the sector's OI change is + how
  unusual its RVOL is + how unusual its price move is. The regime is shown as a tag, not used for order.
  [MINE] "Unusual" = compared with that sector's own normal move over the last 20 days (a z-score: how many "normal
  days" away today is). Without it, volatile sectors like metals would sit on top every day just for being volatile.
- B. Fixed regime order (e.g. long build-up, short build-up, short covering, long unwinding, quiet decline, rest), and by
  size inside each group.

---

## 5. Engineering rules (no choice needed)

- No lookahead: every request uses `lookahead_off`. Sparkline points are fixed when each candle closes and never change.
  The current numbers update live and are marked as live.
- A stock with no candle at this time (thin trading) keeps its last price; its OI and volume count as "no data", never
  guessed. Panels show how many stocks had usable data.
- Contract-roll morning: OI uses the contract both days share, as in your OI Addition Tracker.
- All drawing happens on the last bar only, so the script stays fast.

## 6. Weaknesses I see in the idea itself [MINE]

1. **Expiry week.** Even near + next OI falls on expiry day as positions are closed, not rolled. Every sector can look
   like "long unwinding" or "quiet decline". Suggestion: an "expiry week" badge, and optionally add far-month `3!` OI.
2. **Price + OI is a reading, not a fact.** "Price up, OI up = long build-up" is the usual rule of thumb, but every
   contract has a buyer and a seller; OI rising only says new positions opened. Treat regimes as hints to check.
3. **Small sectors** give unstable breadth and percentages (Route 1 makes this worse). Showing the stock count in each
   panel keeps it honest.
