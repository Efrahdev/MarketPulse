# Sector OI Map — design for review (26 Nov 2026)

Your new goal (26 Nov, 14:41): skip per-stock detail and show **OI addition sector by sector**, for the whole F&O universe.
Status: design only. The core trick has not been tested yet: the TradingView test tool hit its daily limit. Run
`indicators/Formula_OI_Probe_1.00.txt` once (2 minutes) and the open questions about the trick are answered.

Labels: **[YOURS]** your rule · **[GAP]** your message does not say, my default shown · **[MINE]** my suggestion.

---

## 1. The trick: one request per sector, not per stock

TradingView accepts a **formula as a symbol** (a "spread": a symbol built from other symbols with + − × ÷).
So instead of asking for 30 bank stocks one by one (30+ requests), the script asks for ONE symbol:

```
NSE:HDFCBANK1!_OI*1950 + NSE:HDFCBANK2!_OI*1950 + NSE:ICICIBANK1!_OI*1400 + ... (every F&O bank)
```

TradingView adds it up on its own servers and returns one number per candle: **the sector's total OI in ₹**.

```
   ~200 F&O stocks ──►  ~20 sector formulas  ──►  20 requests (cap is 40)
   (each stock: near + next month OI × its fixed price)
```

Why multiply by a **fixed** price: raw OI of different stocks cannot be added (1 lakh shares of a ₹100 stock ≠
1 lakh of a ₹4,000 stock). ₹ value makes them comparable. The price is **frozen** (a reference price written in the
code), so a price move can never look like OI being added. Only real new positions move the number.

The other ~20 requests left over can buy a second formula per sector, **[MINE]** a price formula:
`NSE:HDFCBANK/1950 + NSE:ICICIBANK/1400 + …`. Its % change is the sector's equal-weight price move. With price and OI
together each sector gets your four readings: long build-up, short build-up, short covering, long unwinding.

Overall market = the sum of all sectors. It costs no extra request.

## 2. What the probe checks (each one could break the plan)

| # | Question | If the answer is bad |
|---|---|---|
| 1 | Does a formula accept `_OI` symbols, and does it equal the one-by-one sum? | No trick. Back to curated list or screener. |
| 1 | What happens when one stock has no candle (thin trading)? | If the formula goes empty, I handle it with carry-forward. |
| 2 | Do weights (× price) work inside a formula? | Use raw OI shares, weaker. |
| 3 | How many symbols can one formula hold? (test 10 / 20 / 40 / 80) | Split big sectors (banks, NBFCs) into 2–3 formulas. |
| 3 | Does each symbol inside count towards the 40 cap? | If yes, the trick gives nothing. |
| 4 | Price and volume of a formula | Price → regime tags. Volume → possible sector RVOL later. |
| 5 | Is TradingView's NSE OI in shares or contracts? | If contracts, the weight becomes price × lot size. |

## 3. Each sector panel

```
┌────────────────────────────────────────────────────────┐
│ #1  METALS            OI ₹18,420 cr   +₹1,240 cr  +7.2% │
│ last 3 candles +₹310 cr          price +1.4%            │
│ OI today ▂▂▃▄▅▅▆▇█        LONG BUILD-UP                 │
└────────────────────────────────────────────────────────┘
```

- [YOURS] OI addition sector by sector, important sectors at the top.
- [GAP] "OI added" measured from the **previous day's last OI print** (as in your OI Addition Tracker). Plus
  [MINE] "last N candles" (default 3), to show whether the adding is happening **now** or happened at 09:15.
- [MINE] Regime tag needs the price formula (Q3).
- Sparkline: text blocks in a table (fixed on screen, never drifts when you zoom).

## 4. Questions

- **Q1. Run the probe** on an NSE 15-min chart and send a screenshot of the table at 10, 20, 40 and 80 symbols
  (or the error text). This is the gate: nothing else is worth building until it passes.
- **Q2 [GAP] Which contracts.** (a) near + next month, your usual convention; or **(b) all three months [recommended]**:
  that's the stock's total futures OI, and the monthly roll no longer looks like unwinding. Only expiry day itself stays
  distorted, and it gets an "expiry" badge. It costs no extra requests, only longer formulas.
- **Q3 [MINE] Add the price formula per sector** for regime tags? Recommended yes. It uses the remaining ~20 requests.
- **Q4 [GAP] Ranking.** (a) **% OI added today [recommended]**; (b) ₹ OI added (big sectors like banks always win);
  (c) unusual vs the sector's own last 20 days (best signal, but needs 20 days of 15-min history per formula).
- **Q5 [GAP] Your TradingView plan.** On the top plan the cap is 64. That leaves room for a third formula per sector
  (turnover, for sector RVOL) if the probe shows that formula volume works.

## 5. Weak points I see [MINE]

1. **Frozen prices age.** After a big rally the weights drift and big movers count a bit more or less than their true ₹
   share. The % change is still clean, because the same frozen price is on both sides. I'd refresh the prices about
   once a quarter, and a stamp on the dashboard shows the date they were set.
2. **F&O list changes.** NSE adds and removes stocks a few times a year. The sector list lives in one block of the code,
   with its date on the dashboard.
3. **No breadth.** A sector total can't say how many stocks are adding. Five stocks adding and one giant unwinding can
   net to zero. For the stock-by-stock view, the Pine Screener on your F&O watchlist is the companion.
4. **OI on expiry day** falls by design, so it is badged, not ranked.
