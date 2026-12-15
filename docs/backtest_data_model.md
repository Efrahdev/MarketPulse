# Backtest data model

Tracker item 25. This is the shape vendor data must have before any backtest runs, and the point-in-time facts a backtest needs. No backtest runs yet: that waits for the owner's choice of data vendor. Code: `src/market_pulse/backtest/data_model.py`; tests: `tests/test_backtest_data_model.py`.

## Vendor files

Prices are as traded (unadjusted). Splits and bonuses are applied from the corporate-action register, never by the vendor. `validate(kind, frame)` lists every problem and fixes nothing.

| Dataset | Key | Required columns | Optional |
|---|---|---|---|
| `equity_daily` | date, symbol | date, symbol, open, high, low, close, prev_close, volume | delivery_qty, series |
| `futures_daily` | date, symbol, expiry | date, symbol, expiry, open, high, low, close, volume_contracts, lot_size, oi_contracts | settle, oi_change_contracts |
| `minute` | timestamp, instrument | timestamp (IST, bar start), symbol, instrument, open, high, low, close, volume | expiry, oi |
| `fno_membership` | symbol, from | symbol, from, source | to (empty = still a member) |

Checks: required columns present and filled, numbers numeric and not negative, dates parse, no duplicate keys, high and low contain open and close, prices above zero, membership intervals that do not end before they start or overlap.

## Expiry calendar

NSE monthly stock futures expire on the **last Thursday** of the month up to August 2025 and on the **last Tuesday** from 1 September 2025 (SEBI approval of 17 June 2025). If that day is a holiday, expiry moves to the previous trading session. `monthly_expiry(year, month, sessions)` takes the trading sessions from the vendor's own data, because the app's holiday file (`config/market_calendar.json`) starts in 2026. `check_expiries` flags futures rows whose expiry is not the monthly expiry (weekly contracts or vendor errors).

## Point-in-time F&O list

A backtest must use the F&O list as it was on each day. Today's list applied to the past leaves out stocks that were removed, which is survivorship bias. `Membership.from_frame` reads dated intervals (for example, from NSE circulars). `Membership.from_futures` infers membership from the days a stock had a listed future. `members(day)` answers "who was in F&O at that close".

## Corporate actions

There is one register: `config/quant_corporate_actions_2026_research.json`. The live adjustment (`nse/adjust.py`) and Atlas both read it. Event kinds:

- `share_count`: a split or bonus, with numerator and denominator.
- `complex`: a demerger; earlier rows are dropped.
- `verified_extreme`: a real price jump; nothing to adjust.

Every event carries evidence. `check_register` reports malformed events. Vendor-supplied actions are added to this register, never to a second list.

## Costs

Costs and taxes come from `backtest/costs.py` (tracker item 21), never from the app.
