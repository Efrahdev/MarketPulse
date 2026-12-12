"""Every lens the build plan names, with its role. Section 4 of the build plan, as code.

Sources: rulebook v3.0, the positioning-lenses framework, and Arhaan's MarketPulse review (whose corrections
win). Each lens has exactly one role:

    LIVE            decides the order sheet (only these may reach rulebook/live/)
    CHALLENGER      ranks or filters a paper challenger book; never a live trade
    LOGGED          computed and stored nightly, with no decision power
    DEFERRED        waits for data that does not exist yet (the note says which)
    NOT_MEASURABLE  not built: the data cannot identify what the lens claims (the note says why)

`step` is the build-plan step that builds it (None when nothing is built). Changing a role is a rulebook
change: it needs Arhaan's yes and a new model version, never a quiet edit here.
"""
from collections import Counter
from dataclasses import dataclass
from enum import Enum


class Role(str, Enum):
    LIVE = "live"
    CHALLENGER = "challenger"
    LOGGED = "logged"
    DEFERRED = "deferred"
    NOT_MEASURABLE = "not_measurable"


@dataclass(frozen=True, slots=True)
class Lens:
    id: str
    family: str
    name: str
    role: Role
    step: int | None = None
    books: tuple[str, ...] = ()   # challenger books the lens feeds (C1 to C10)
    note: str = ""


L, C, G, D, N = Role.LIVE, Role.CHALLENGER, Role.LOGGED, Role.DEFERRED, Role.NOT_MEASURABLE

LENSES = (
    # ---- Tide
    Lens("tide.stress_regime", "tide", "Nifty 500 below 200-day average with 20-day vol above its 2-year 80th percentile", L, 9,
         note="R6 stress-regime cap"),
    Lens("tide.breadth_50dma", "tide", "Share of universe above its 50-day average", G, 9),
    Lens("tide.fno_breadth", "tide", "Share of F&O stocks above 50- and 200-day averages", G, 9),
    Lens("tide.new_highs_lows", "tide", "New 250-day highs minus new lows", G, 9),
    Lens("tide.india_vix", "tide", "India VIX level and its own percentile", G, 9),
    Lens("tide.fii_index_futures", "tide", "FII index-futures long ratio", G, 9,
         note="longs over longs plus shorts: unit-free, so lot changes do not bias it"),
    # ---- Sector
    Lens("sector.quadrant", "sector", "Quadrant from H20 and H60 relative log wealth", C, 10, ("C7",),
         note="describes past flow, not a forecast"),
    Lens("sector.breadth", "sector", "Sector breadth", C, 10, ("C7",)),
    Lens("sector.concentration_caps", "sector", "25% sector cap and 3 stocks per industry", L, 14, note="R4"),
    Lens("sector.industry_clusters", "sector", "Same footprint across one industry", G, 22,
         note="counted as one industry fact, not many votes"),
    # ---- Stock state
    Lens("stock.leadership_h20", "stock", "H20 peer-relative leadership (L+)", L, 6, note="lane definition"),
    Lens("stock.leadership_h60", "stock", "H60 leadership", G, 6, note="tells new leaders from established ones"),
    Lens("stock.resilience_h40", "stock", "H40 supported conditional resilience (R+)", L, 7,
         note="the edge with past evidence"),
    Lens("stock.lanes", "stock", "Lanes A, B, C, never-bought states, fresh or persistent", L, 8, note="R3"),
    Lens("stock.red_day_count", "stock", "Red-day count (Nifty 500 down more than 1%)", G, 18,
         note="comparator only; H40 asks the deeper question"),
    Lens("stock.rs_line_new_high", "stock", "RS line new high before price", G, 18),
    Lens("stock.decoupling", "stock", "Correlation with sector falling while RS rises", G, 18),
    Lens("stock.news_reaction", "stock", "Reaction to news", D, 18,
         note="needs results dates; general news is not available"),
    # ---- Delivery
    Lens("delivery.ed20", "delivery", "ED20: excess delivery over free float", C, 17, ("C8",),
         note="turnover, can pass 100%; not shares accumulated; unknown until free float exists"),
    Lens("delivery.vs_own_normal", "delivery", "Delivered quantity against its own normal", G, 17,
         note="input to expected delivery"),
    Lens("delivery.pct", "delivery", "Delivery % on its own", G, 17, note="never ranked: misleading on quiet days"),
    Lens("delivery.red_green_close", "delivery", "Heavy delivery on red days closing off the low, or green days closing weak", G, 19,
         note="part of the absorption proxy"),
    Lens("delivery.price_map", "delivery", "Delivery price map (owners' cost)", N,
         note="daily delivery does not show execution prices or what buyers still hold"),
    Lens("delivery.arbitrage_shadow", "delivery", "Delivery and OI up, price flat, rich carry-adjusted basis", G, 21,
         note="a flag, not a claim about who traded"),
    Lens("delivery.contamination", "delivery", "Block and bulk deal contamination, index rebalance days", G, 17,
         note="data-hygiene flag on delivery"),
    # ---- Structure
    Lens("structure.compression_ratio", "structure", "Compression ratio (CR)", C, 18, ("C8",),
         note="has no direction on its own"),
    Lens("structure.atr_rank_inside_weeks", "structure", "ATR % rank, inside weeks", G, 18),
    Lens("structure.pullbacks_levels", "structure", "Shallower pullbacks; same level tested again and again", D,
         note="no swing or level definition yet that avoids an arbitrary tolerance"),
    Lens("structure.dry_up", "structure", "Down days on low volume and low delivery", G, 18),
    Lens("structure.absorption_proxy", "structure", "Effort against result: absorption proxy", G, 19,
         note="review priority 1, with resilience and compression; never divides by the price change"),
    Lens("structure.shakeout", "structure", "Break of the 20-day low on low delivery, reclaimed within 3 sessions", G, 18,
         note="stamped on the reclaim day, so no look-ahead"),
    Lens("structure.anchored_vwap", "structure", "Anchored VWAP from the 60-session low", G, 18,
         note="average traded price since the anchor, not holders' cost"),
    Lens("structure.three_cost_bases", "structure", "Three cost bases", N, note="two of the three are unidentifiable"),
    Lens("structure.change_of_character", "structure", "Change of character (firsts)", G, 18,
         note="provisional parameters, stated"),
    # ---- Entry
    Lens("entry.next_open", "entry", "Next-open entry", L, 14, note="R7"),
    Lens("entry.breakout", "entry", "Breakout entry", C, 23, ("C10",)),
    # ---- Open interest (all in shares, all expiries)
    Lens("oi.buildup_class", "oi", "Daily price and OI state (neutral names: price up OI up, ...)", G, 20,
         note="input only; observed states, not who traded"),
    Lens("oi.positioning_count_20", "oi", "20-session positioning count", C, 20, ("C9",)),
    Lens("oi.series_matched_change", "oi", "Series-matched OI change", C, 20, ("C9",),
         note="removes expiry-roll effects"),
    Lens("oi.quality_of_move", "oi", "Price change on OI-rising against OI-falling days", G, 20, note="two sums, no ratio"),
    Lens("oi.rollover", "oi", "Rollover against its own normal, and its cost", G, 21, note="review priority 3"),
    Lens("oi.carry_adjusted_basis", "oi", "Carry-adjusted basis (financing, dividends, expiry)", G, 21, note="review priority 3"),
    Lens("oi.next_month_share", "oi", "Next-month OI share, series-matched", G, 20),
    Lens("oi.crowding", "oi", "OI percentile, MWPL used, ban", G, 20),
    Lens("oi.holding_intensity_10", "oi", "OI change over futures volume, 10 sessions", G, 20),
    Lens("oi.expansion_price_reference", "oi", "OI-expansion price reference (renamed from OI cost basis)", G, 20,
         note="prices where net OI grew; not survivors' cost"),
    Lens("oi.trapped_positions", "oi", "Trapped positions and days to cover", N,
         note="every contract has a long and a short; aggregate OI cannot show who still holds"),
    Lens("oi.weighted_participation", "oi", "Weighted participation 50:50, delivery-only, OI-only", G, 22, ("C5", "C6"),
         note="existing frozen Phase 4D scores, unchanged; feeds C5 and C6"),
    # ---- Options
    Lens("options.walls_walking", "options", "Walls that walk", D, note="strike OI does not separate writers from buyers"),
    Lens("options.sleeping_iv", "options", "Sleeping implied volatility", D, note="IV not computed; stock options are thin"),
    Lens("options.skew_otm_calls", "options", "Skew and OTM call OI", D, note="IV not computed; stock options are thin"),
    # ---- Intraday
    Lens("intraday.late_oi_carried", "intraday", "OI added late and held overnight", D, 28,
         note="needs about 60 sessions of minute OI; review priority 4"),
    Lens("intraday.unusual_oi_additions", "intraday", "Unusual OI additions per week, and their timing", D, 28,
         note="needs about 60 sessions of minute OI"),
    Lens("intraday.morning_afternoon", "intraday", "Morning against afternoon behaviour", D, 28,
         note="needs about 60 sessions of minute data"),
    Lens("intraday.closing_behaviour", "intraday", "Closes in the top quarter of the range with rising delivery", G, 18,
         note="from daily data"),
    Lens("intraday.unfilled_gaps", "intraday", "Unfilled gaps", G, 18, note="from daily data"),
    # ---- Who and why
    Lens("events.deals_short_selling", "events", "Bulk and block deals, short selling", G, 17, note="event flags"),
    Lens("events.insiders_pledges_holdings", "events", "Insider trades, pledges, shareholding shifts, forced sellers", D,
         note="no data adapter yet"),
    Lens("events.results_dates", "events", "Results dates", L, 4,
         note="R7 and R8 veto; an unknown results date means no entry"),
    Lens("events.index_fno_lockin_buyback", "events", "Index or F&O inclusion, lock-in expiry, buybacks", D,
         note="no calendar source"),
    # ---- Data quality
    Lens("quality.volume_without_delivery", "quality", "Abnormal volume without abnormal delivery; rise on falling delivery in a thin stock", G, 17,
         note="measured without intent labels"),
    Lens("quality.manipulation_intent", "quality", "Painting the close, bear raids, stop hunts, pinning, manipulation", N,
         note="intent cannot be shown from prices and volumes"),
    # ---- Method
    Lens("method.ingredient_vote", "method", "Five ingredients, phases, three lenses agree", N,
         note="rejected: correlated measures would be counted as separate votes"),
    Lens("method.random_day_event_study", "method", "Event study against random days", N, 24,
         note="replaced by matched comparisons (step 24)"),
)

BY_ID = {lens.id: lens for lens in LENSES}


def ids(role):
    """The ids of every lens with `role`, in register order."""
    return tuple(lens.id for lens in LENSES if lens.role is Role(role))


def counts():
    """How many lenses have each role (a Counter keyed by Role)."""
    return Counter(lens.role for lens in LENSES)


class FenceError(Exception):
    """A lens that is not LIVE was wired into the live path."""


def assert_live_inputs(lens_ids, where="live path"):
    """Raise FenceError unless every id is a registered LIVE lens."""
    bad = []
    for lens_id in lens_ids:
        lens = BY_ID.get(lens_id)
        if lens is None:
            bad.append(f"{lens_id} (not in the register)")
        elif lens.role is not Role.LIVE:
            bad.append(f"{lens_id} (role {lens.role.value})")
    if bad:
        raise FenceError(f"{where} uses lenses that may not decide trades: " + ", ".join(bad))


def problems():
    """Every inconsistency in the register (an empty list means it is sound)."""
    found = []
    seen = Counter(lens.id for lens in LENSES)
    found += [f"duplicate id {i}" for i, n in seen.items() if n > 1]
    for lens in LENSES:
        if lens.id.split(".", 1)[0] != lens.family:
            found.append(f"{lens.id}: id prefix differs from family {lens.family}")
        if lens.role in (Role.DEFERRED, Role.NOT_MEASURABLE) and not lens.note:
            found.append(f"{lens.id}: a {lens.role.value} lens must say why")
        if lens.role is Role.CHALLENGER and not lens.books:
            found.append(f"{lens.id}: a challenger lens must name its books")
        if lens.role is Role.LIVE and lens.books:
            found.append(f"{lens.id}: a live lens does not feed challenger books through the register")
        if lens.role in (Role.LIVE, Role.CHALLENGER, Role.LOGGED) and lens.step is None:
            found.append(f"{lens.id}: a built lens needs its build step")
        bad_books = [b for b in lens.books if b not in {f"C{k}" for k in range(1, 11)}]
        if bad_books:
            found.append(f"{lens.id}: unknown books {bad_books}")
    return found
