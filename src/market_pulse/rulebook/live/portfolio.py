"""The rulebook's portfolio engine: R1, R3-R9 applied each evening, filled at the next open.

The engine never places orders. `evening()` turns one evening's signal snapshot into an order sheet;
`open_session()` fills that sheet on paper at the next official open (R7/R8 fill rules, Zerodha charges).

Order of an evening (row t):
  1. corporate-action factors on holdings (a split or bonus changes shares and buy price, not value; applied at
     the ex-date open by open_session when an open is simulated, else here);
  2. mark equity at the official close (bank + liquid fund + holdings) and step the R9 ladder;
  3. exits: R9 8% stop (everything), disaster exit (close 12% or more below the buy price), forced exit
     (2%/5% band, trade-for-trade, ASM, GSM), then the review of the sleeve due tonight (keep if still R+, in the
     top 20, no results meeting within 5 sessions and held fewer than 20 sessions; a stock sold at the 20-session
     limit cannot be bought by any sleeve for the next 5 sessions);
  4. allowed gross exposure (R6) for the stocks held and to be bought, in two passes: first with the best
     candidates for the open slots at a provisional size, then again with the buys actually chosen; if the second
     pass is lower the buys are re-sized (and may fall below the minimum size);
  5. when caps fall below what is invested, the due sleeve's kept stocks stay in rank order only while the book
     stays within the allowed exposure; the rest are sold; a kept stock above its new R5 size is trimmed;
  6. buys for the due sleeve's open slots, down the ranked list: skip a stock already held, in its 5-session
     wait, not buyable tonight (R2, restrictions, results within 5 sessions), that would break the 25% sector or
     3-per-industry limit, that would take the book over the allowed exposure, or that is below the minimum
     size. No borrowing: a buy is cut to the cash available.
Buys are pre-open limit orders (R7; fix 1 of 12 Dec 2026): the limit is the evening close times one plus the stock's
99th-percentile favourable overnight gap, shares are sized at that limit plus slippage, so a filled buy never spends
more than its R5 amount, and an open above the limit is a no-fill logged as such (live/sizing.py).
R1 idle cash: on the week's last session the bank is reset to 5% of equity when it is more than 5% of equity
away; the rest sits in the liquid fund. Until a fund is named the fund earns nothing (decision Q7).
Sale proceeds are assumed usable for the same open's buys; R1 says to check this with Zerodha before day 1.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import costs as C, exposure as X, sizing as S

LIVE_INPUTS = ("stock.resilience_h40", "stock.lanes", "sector.concentration_caps", "entry.next_open",
               "events.results_dates", "tide.stress_regime")

SLEEVES, PER_SLEEVE = 5, 3
KEEP_TOP = 20
MAX_HOLD = 20
WAIT_AFTER_LIMIT = 5
DISASTER = 0.12
SECTOR_CAP = 0.25
PER_INDUSTRY = 3
BANK_TARGET = 0.05
FORCED_WORDS = ("price band", "trade-for-trade", "ASM", "GSM")


@dataclass
class Position:
    security_id: str
    symbol: str
    sleeve: int
    shares: int
    buy_price: float          # fill price per share, restated for later splits and bonuses
    buy_row: int
    cost: float               # cash paid including charges
    lane: str
    fresh: str | None


@dataclass
class Snapshot:
    """Everything one evening's decisions read, all known at that evening's close."""
    row: int
    day: object
    ranked: list                       # lanes.Candidate, rank order
    r_positive: set
    buyable: dict                      # id -> bool (R2 buyable and restrictions clear, results check included)
    restricted: dict                   # id -> reasons (for forced exits)
    results_soon: set
    close: dict
    factor: dict                       # id -> corporate-action factor taking effect tonight (1 = none)
    beta: dict
    vol: dict
    gaps: dict                         # id -> overnight gaps of the last 500 sessions
    mtv: dict
    sector: dict
    industry: dict
    stress_state: str
    symbol: dict = field(default_factory=dict)
    week_end: bool = False
    review_written: bool = False
    data_ok: bool = True               # checklist: day's data loaded and qualified; if not, exits only


@dataclass(frozen=True)
class Order:
    side: str
    security_id: str
    symbol: str
    shares: int
    reason: str
    sleeve: int
    lane: str | None = None
    fresh: str | None = None
    rank: int | None = None
    limit: float | None = None         # buys: pre-open limit price (sizing.entry_limit); sells: none


@dataclass
class Sheet:
    row: int
    day: object
    due_sleeve: int
    equity: float
    drawdown: float
    allowed: X.Allowed
    orders: list
    skipped: list                      # (id, reason)
    notes: list


@dataclass
class Fill:
    row: int
    day: object
    side: str
    security_id: str
    shares: int
    price: float
    value: float
    charges: float
    reason: str
    proxy: bool = False          # the open was checked against the band by the one-price-all-day proxy (no band known)
    open_check: str = ""         # "band" (known band), "proxy" (no band: uncertain), "no trade" (review 3, point 7)


class Engine:
    def __init__(self, start_capital: float, start_row: int = 0):
        self.start_capital = float(start_capital)
        self.bank = self.start_capital * BANK_TARGET
        self.fund = self.start_capital - self.bank
        self.positions: dict[str, Position] = {}
        self.wait_until: dict[str, int] = {}
        self.ladder = X.Ladder()
        self.start_row = start_row
        self.realised: list = []
        self.fills: list = []
        self.log: list = []
        self.pending: Sheet | None = None
        self.retry: list = []
        self._factored_row = None

    def _apply_factors(self, factors, row):
        """A split or bonus taking effect at `row` changes shares and buy price, not value. Applied at that
        session's open, before any fill, so a sell planned the evening before sells the post-split count at the
        post-split price, and a stock bought at the ex-date open is not adjusted twice."""
        self._factored_row = row
        for i, p in self.positions.items():
            f = (factors or {}).get(i, 1.0)
            if f and math.isfinite(f) and abs(f - 1.0) > 1e-9:
                p.shares = int(round(p.shares / f))
                p.buy_price *= f
                if self.pending is not None:
                    self.pending.orders = [Order(o.side, o.security_id, o.symbol, int(round(o.shares / f)),
                                                 o.reason, o.sleeve, o.lane, o.fresh, o.rank)
                                           if o.security_id == i and o.side == "sell" else o
                                           for o in self.pending.orders]
        if self.pending is not None:                          # a buy planned before an ex-date: same rupees, new basis
            out = []
            for o in self.pending.orders:
                f = (factors or {}).get(o.security_id, 1.0)
                if o.side == "buy" and f and math.isfinite(f) and abs(f - 1.0) > 1e-9:
                    o = Order(o.side, o.security_id, o.symbol, int(math.floor(o.shares / f + 1e-9)), o.reason,
                              o.sleeve, o.lane, o.fresh, o.rank, None if o.limit is None else o.limit * f)
                out.append(o)
            self.pending.orders = out

    # ---- helpers
    @property
    def cash(self):
        return self.bank + self.fund

    def _spend(self, amount):
        take = min(self.bank, amount)
        self.bank -= take
        self.fund -= amount - take

    def due_sleeve(self, row):
        return (row - self.start_row) % SLEEVES

    def value(self, close):
        return sum(p.shares * close.get(i, p.buy_price) for i, p in self.positions.items())

    # ---- evening
    def evening(self, snap: Snapshot) -> Sheet:
        t = snap.row
        if self._factored_row != t:        # no open was simulated for this row: apply tonight's factors here
            self._apply_factors(snap.factor, t)
        missing = [i for i in self.positions if not math.isfinite(snap.close.get(i, float("nan")))]
        close = dict(snap.close)
        notes = []
        for i in missing:           # no close tonight: hold at the last fill value, logged
            close[i] = self.positions[i].buy_price
            notes.append(f"{i}: no close tonight, valued at its buy price")
        equity = self.cash + self.value(close)
        dd = self.ladder.step(t, equity, snap.review_written)
        due = self.due_sleeve(t)
        rank = {c.security_id: c for c in snap.ranked}
        sells, skipped = {}, []

        def sell(i, why):
            sells.setdefault(i, why)

        for o in self.take_retries():
            if o.security_id in self.positions:
                sell(o.security_id, o.reason + " (retried after a locked open)")
        if self.ladder.level == 3:
            for i in self.positions:
                sell(i, "R9: 8% drawdown stop")
        for i, p in self.positions.items():
            if close[i] <= (1 - DISASTER) * p.buy_price:
                sell(i, "R8: disaster exit, 12% below buy price")
            reasons = snap.restricted.get(i, ())
            hit = [r for r in reasons if any(w in r for w in FORCED_WORDS)]
            if hit:
                sell(i, "R8: forced exit, " + hit[0])
        review = [i for i, p in self.positions.items() if p.sleeve == due and i not in sells]
        kept = []
        for i in review:
            p = self.positions[i]
            held = t - p.buy_row + 1
            c = rank.get(i)
            if held >= MAX_HOLD:
                sell(i, "R8: 20-session limit")
                self.wait_until[i] = t + WAIT_AFTER_LIMIT - 1
            elif i not in snap.r_positive:
                sell(i, "R8: no longer R+")
            elif c is None or c.rank > KEEP_TOP:
                sell(i, "R8: outside the top 20")
            elif i in snap.results_soon:
                sell(i, "R8: results meeting within 5 sessions")
            else:
                kept.append(i)
        kept.sort(key=lambda i: rank[i].rank)

        held_after = [i for i in self.positions if i not in sells]
        slots = PER_SLEEVE - sum(1 for i in held_after if self.positions[i].sleeve == due)
        candidates = [c for c in snap.ranked if self._eligible_buy(c, snap, t, held_after)]

        def book(ids_values):
            ids = [i for i, _ in ids_values]
            return dict(values=[v for _, v in ids_values], betas=[snap.beta.get(i, float("nan")) for i in ids],
                        vols=[snap.vol.get(i, float("nan")) for i in ids])

        held_values = [(i, self.positions[i].shares * close[i]) for i in held_after]
        provisional = min(X.CRASH_MAX, self.ladder.cap(), 1.0 if snap.stress_state == "calm" else 0.30)
        trial = held_values + [(c.security_id, equity * provisional / (SLEEVES * PER_SLEEVE))
                               for c in candidates[:max(slots, 0)]]
        allowed = X.allowed(drawdown=dd, stress_state=snap.stress_state, ladder=self.ladder, **book(trial))

        # caps fell. Rulebook R8, verbatim: "When caps fall: if allowed exposure (R6) is below what is invested,
        # holdings under review are kept in rank order only while the book stays within the allowed exposure; the
        # rest are sold. Every holding is reviewed within 5 sessions, so the book comes down as fast as in v1.0."
        # Review 3, point 8: "only while ... the rest are sold" stops at the first holding that does not fit; every
        # lower-ranked holding under review is sold too, even a smaller one that would fit (before review 3 the
        # code skipped over the one that did not fit and kept looking). Holdings not under review run off with
        # their sleeves, as R6 says: "It applies to new buys; existing positions run off as their sleeves roll."
        invested = sum(v for _, v in held_values)
        if invested > allowed.exposure * equity + 1e-6:
            others = invested - sum(self.positions[i].shares * close[i] for i in kept)
            room = allowed.exposure * equity - others
            full = False
            for i in kept[:]:
                v = self.positions[i].shares * close[i]
                if not full and v <= room + 1e-6:
                    room -= v
                else:
                    full = True
                    sell(i, "R8: caps fell, kept in rank order within allowed exposure")
                    kept.remove(i)
        orders = [Order("sell", i, self.positions[i].symbol, self.positions[i].shares, why, self.positions[i].sleeve)
                  for i, why in sells.items()]
        for i in kept:                                       # trim above the new R5 size
            s = S.size(equity=equity, exposure=allowed.exposure, start_capital=self.start_capital,
                       price=close[i], gaps_window=snap.gaps.get(i, ()), median_traded_value=snap.mtv.get(i, float("nan")))
            excess = self.positions[i].shares - s.shares
            if s.skipped is None and excess > 0:
                orders.append(Order("sell", i, self.positions[i].symbol, excess, "R8: trim to the new R5 size", due))

        buys = self._choose(snap, candidates, slots, allowed, equity, close, held_after, orders, skipped, due)
        second = X.allowed(drawdown=dd, stress_state=snap.stress_state, ladder=self.ladder,
                           **book([(i, v) for i, v in held_values if i not in sells]
                                  + [(o.security_id, o.shares * close[o.security_id]) for o in buys]))
        if second.exposure < allowed.exposure - 1e-12:
            notes.append(f"allowed exposure fell from {allowed.exposure:.1%} to {second.exposure:.1%} "
                         "with the chosen buys; buys re-sized")
            allowed = second
            buys = self._choose(snap, candidates, slots, allowed, equity, close, held_after, orders, skipped, due)
        orders.extend(buys)
        sheet = Sheet(t, snap.day, due, equity, dd, allowed, orders, skipped, notes)
        if snap.week_end:
            target = BANK_TARGET * equity
            if abs(self.bank - target) > BANK_TARGET * equity:
                notes.append(f"R1: bank reset from Rs {self.bank:,.0f} to Rs {target:,.0f}")
                total = self.cash
                self.bank = min(target, total)
                self.fund = total - self.bank
        self.log.append(dict(row=t, day=snap.day, equity=equity, cash=self.cash, invested=self.value(close),
                             drawdown=dd, ladder=self.ladder.level, exposure=allowed.exposure,
                             binding=allowed.binding, holdings=len(self.positions)))
        self.pending = sheet
        return sheet

    def _eligible_buy(self, c, snap, t, held_after):
        i = c.security_id
        return (i not in self.positions and snap.buyable.get(i, False) and self.wait_until.get(i, -1) < t
                and i not in snap.results_soon)

    def _choose(self, snap, candidates, slots, allowed, equity, close, held_after, sells_orders, skipped, due):
        if self.ladder.level == 3 or slots <= 0:
            return []
        if not snap.data_ok:
            note = ("*", "data missing: no new buys tonight, exits still run")
            if note not in skipped:
                skipped.append(note)
            return []
        sold = {o.security_id: o.shares for o in sells_orders}
        held = {i: self.positions[i].shares - sold.get(i, 0) for i in held_after}
        sector_value, industry_count = {}, {}
        for i, sh in held.items():
            if sh <= 0:
                continue
            sector_value[snap.sector.get(i)] = sector_value.get(snap.sector.get(i), 0.0) + sh * close[i]
            industry_count[snap.industry.get(i)] = industry_count.get(snap.industry.get(i), 0) + 1
        invested = sum(sh * close[i] for i, sh in held.items() if sh > 0)
        cash = self.cash + sum(sold.get(i, 0) * close[i] for i in sold) * (1 - C.SLIPPAGE)
        out = []
        for c in candidates:
            if len(out) >= slots:
                break
            i = c.security_id
            sec, ind = snap.sector.get(i), snap.industry.get(i)
            if sec is None or ind is None:
                skipped.append((i, "no sector or industry in the dated map"))
                continue
            if industry_count.get(ind, 0) >= PER_INDUSTRY:
                skipped.append((i, "R4: already 3 stocks from this industry"))
                continue
            limit, _, how = S.entry_limit(close.get(i, float("nan")), snap.gaps.get(i, ()))
            if not math.isfinite(limit):
                skipped.append((i, "R5: " + how))
                continue
            price = limit * (1 + C.SLIPPAGE)       # the most a filled share can cost (R7 limit order, fix 1)
            s = S.size(equity=equity, exposure=allowed.exposure, start_capital=self.start_capital, price=price,
                       gaps_window=snap.gaps.get(i, ()), median_traded_value=snap.mtv.get(i, float("nan")))
            if s.skipped:
                skipped.append((i, "R5: " + s.skipped))
                continue
            shares = s.shares
            room = SECTOR_CAP * equity - sector_value.get(sec, 0.0)
            shares = min(shares, int(max(room, 0) // price))
            room = allowed.exposure * equity - invested
            shares = min(shares, int(max(room, 0) // price))
            budget = cash / (1 + C.STT + C.STAMP_BUY + 0.0001)
            shares = min(shares, int(max(budget, 0) // price))
            minimum = min(S.MIN_AMOUNT, S.MIN_SHARE_OF_START * self.start_capital)
            if shares * price < minimum:
                why = ("R4: 25% sector limit" if SECTOR_CAP * equity - sector_value.get(sec, 0.0) < minimum
                       else "R6: allowed exposure used" if allowed.exposure * equity - invested < minimum
                       else "R1: not enough cash")
                skipped.append((i, why))
                continue
            out.append(Order("buy", i, c.symbol, shares, f"R3: rank {c.rank}, lane {c.lane}", due, c.lane, c.fresh,
                             c.rank, limit))
            sector_value[sec] = sector_value.get(sec, 0.0) + shares * price
            industry_count[ind] = industry_count.get(ind, 0) + 1
            invested += shares * price
            cash -= shares * price * (1 + C.STT + C.STAMP_BUY + 0.0001)
        return out

    # ---- next open
    def open_session(self, row, day, prices: dict, bands: dict | None = None, factors: dict | None = None) -> list:
        """Fill the pending sheet at the open of `row`. prices: id -> (open, high, low, prev_close).
        factors: id -> corporate-action factor taking effect at `row` (applied before any fill)."""
        self._apply_factors(factors, row)
        sheet, self.pending = self.pending, None
        if sheet is None:
            return []
        bands = bands or {}
        out, sold_today = [], set()
        for o in [o for o in sheet.orders if o.side == "sell"] + [o for o in sheet.orders if o.side == "buy"]:
            op, hi, lo, pc = prices.get(o.security_id, (float("nan"),) * 4)
            locked, proxy = C.locked(o.side, op, hi, lo, pc, bands.get(o.security_id))
            check = "band" if o.security_id in bands else ("proxy" if proxy else "no trade")
            if locked:
                self.fills.append(Fill(row, day, o.side, o.security_id, 0, float("nan"), 0.0, 0.0,
                                       "no fill: locked at the band or no trade" + (" (proxy)" if proxy else ""),
                                       proxy, check))
                if o.side == "sell" and o.security_id in self.positions:
                    self._carry(o)
                continue
            if o.side == "buy" and o.limit is not None and op > o.limit:
                self.fills.append(Fill(row, day, "buy", o.security_id, 0, float("nan"), 0.0, 0.0,
                                       f"no fill: opened above the limit {o.limit:.2f}", proxy, check))
                continue
            px = C.fill_price(o.side, op)
            if o.side == "buy" and o.limit is not None:
                px = min(px, o.limit)              # a limit order never fills above its limit (review P1.5)
            if o.side == "sell":
                p = self.positions.get(o.security_id)
                if p is None:
                    continue
                n = min(o.shares, p.shares)
                value = n * px
                ch = C.charges("sell", value, day, o.security_id in sold_today).total
                sold_today.add(o.security_id)
                self.bank += value - ch
                basis = p.cost * n / p.shares
                self.realised.append((day, value - ch - basis))
                p.cost -= basis
                p.shares -= n
                if p.shares == 0:
                    del self.positions[o.security_id]
                f = Fill(row, day, "sell", o.security_id, n, px, value, ch, o.reason, proxy, check)
            else:
                value = o.shares * px
                ch = C.charges("buy", value, day).total
                n = o.shares
                if value + ch > self.cash:
                    n = int((self.cash / (1 + C.STT + C.STAMP_BUY + 0.0001)) // px)
                    value = n * px
                    ch = C.charges("buy", value, day).total if n else 0.0
                if n <= 0:
                    self.fills.append(Fill(row, day, "buy", o.security_id, 0, px, 0.0, 0.0, "R1: no cash"))
                    continue
                self._spend(value + ch)
                self.positions[o.security_id] = Position(o.security_id, o.symbol, o.sleeve, n, px, row,
                                                         value + ch, o.lane, o.fresh)
                f = Fill(row, day, "buy", o.security_id, n, px, value, ch, o.reason, proxy, check)
            self.fills.append(f)
            out.append(f)
        return out

    def _carry(self, order):
        """A sell that could not fill is ordered again the next evening."""
        self.retry.append(order)

    def take_retries(self):
        r, self.retry = self.retry, []
        return r
