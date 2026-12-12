"""Trading sessions for the rulebook, and the clock that says what may be used when.

The rulebook's day (plan section 7):
- session t closes, NSE publishes the day's files in the evening of t;
- the nightly run reads only rows dated t or earlier and freezes its outputs before 23:59 IST on t;
- orders from that run are executed at the open of the next session, t+1.
So data dated t is never used for a fill at t, and nothing dated after t is ever read for a signal of t.

Which days count:
- Past sessions come from ref.trading_day, which the loader fills from the bhavcopies NSE actually
  published. A day is a session because NSE traded on it, not because a calendar said so. That also
  covers special Saturday sessions (they have a bhavcopy, so they are sessions).
- The Muhurat session (a one-hour evening session on Diwali) is a real session but too short to be a
  normal day, so it is left out of every window (use_in_analysis = FALSE). Its price move is not lost:
  pit.py folds it into the next normal session's return.
- Future sessions (the next open, for the order sheet) come from config/market_calendar.json through
  intelligence.availability. When that year's holiday list is still provisional, the answer says so.
"""
from __future__ import annotations

from bisect import bisect_right
import json
from dataclasses import dataclass
from datetime import date

from market_pulse import market_calendar
from market_pulse.intelligence import availability
from market_pulse.intelligence.reference import has_table


@dataclass(frozen=True, slots=True)
class Session:
    day: date
    kind: str             # "regular", "special" (a full Saturday session), "muhurat" or "short"
    in_analysis: bool     # False only for sessions too short to be a normal day (Muhurat, DR test)


@dataclass(frozen=True)
class Calendar:
    """All sessions NSE traded up to a date, oldest first. `analysis` is the list windows are built on."""

    sessions: tuple
    analysis: tuple

    @classmethod
    def from_sessions(cls, sessions):
        ordered = tuple(sorted(sessions, key=lambda s: s.day))
        days = [s.day for s in ordered]
        if len(days) != len(set(days)):
            raise ValueError("A day appears twice in the trading calendar")
        return cls(ordered, tuple(s.day for s in ordered if s.in_analysis))

    def index(self, day: date) -> int:
        """Position of an analysis session; raises if `day` is not one."""
        k = bisect_right(self.analysis, day) - 1
        if k < 0 or self.analysis[k] != day:
            raise KeyError(f"{day} is not an analysis session")
        return k

    def is_analysis(self, day: date) -> bool:
        k = bisect_right(self.analysis, day) - 1
        return k >= 0 and self.analysis[k] == day

    def last_on_or_before(self, day: date):
        k = bisect_right(self.analysis, day) - 1
        return self.analysis[k] if k >= 0 else None

    def window(self, end: date, length: int):
        """The `length` analysis sessions ending at `end` (inclusive), oldest first; None if history is
        shorter. A short window is unknown, never padded."""
        if length <= 0:
            raise ValueError("Window length must be positive")
        k = self.index(end)
        return None if k + 1 < length else self.analysis[k + 1 - length: k + 1]

    def prior_window(self, end: date, length: int, gap: int = 0):
        """The `length` analysis sessions that end `gap` sessions before `end` (exclusive of `end`).
        prior_window(t, 60) is t-60..t-1; prior_window(t, 60, gap=20) is t-80..t-21."""
        if length <= 0 or gap < 0:
            raise ValueError("Bad prior window")
        k = self.index(end) - 1 - gap
        return None if k + 1 < length else self.analysis[k + 1 - length: k + 1]

    def between(self, first: date, last: date):
        """Analysis sessions with first <= day <= last."""
        return tuple(d for d in self.analysis if first <= d <= last)

    def muhurat_before(self, day: date):
        """Non-analysis sessions strictly between the previous analysis session and `day`."""
        k = self.index(day)
        start = self.analysis[k - 1] if k > 0 else date.min
        return tuple(s.day for s in self.sessions if not s.in_analysis and start < s.day < day)


def load(conn, through: date) -> Calendar:
    """Every session up to and including `through`, from ref.trading_day. Rows after `through` are
    never read."""
    if not has_table(conn, "ref", "trading_day"):
        return Calendar((), ())
    rows = conn.execute("""
        SELECT trade_date, session_type, use_in_analysis FROM ref.trading_day
        WHERE trade_date <= ? ORDER BY trade_date""", [through]).fetchall()
    sessions = []
    for day, kind, used in rows:
        kind = (kind or "regular").lower()
        if kind == "muhurat" and used:
            raise ValueError(f"{day}: a Muhurat session cannot be used as a normal day")
        if kind == "regular" and day.weekday() >= 5:
            kind = "special"
        sessions.append(Session(day, kind, bool(used)))
    return Calendar.from_sessions(sessions)


@dataclass(frozen=True, slots=True)
class NextOpen:
    day: date
    provisional: bool     # True when that year's NSE holiday list is not yet official
    note: str | None


def next_open(after: date) -> NextOpen:
    """The session whose open executes orders decided on `after` (weekday, not a listed holiday).
    Special Saturday sessions are announced late and are never assumed; if one is announced, the
    order sheet still targets the next regular open, which is the conservative choice."""
    day = availability.next_session(after)
    status = year_status(day.year)
    provisional = status != "official"
    note = (f"NSE's {day.year} holiday list is {status or 'missing'}: check the next open by hand"
            if provisional else None)
    return NextOpen(day, provisional, note)


def year_status(year: int):
    """'official', 'provisional' or None (year not in config/market_calendar.json)."""
    entry = json.loads(market_calendar.CONFIG.read_text()).get("years", {}).get(str(year))
    return entry.get("status") if entry else None


def future_sessions(after: date, count: int) -> tuple:
    """The next `count` regular sessions after `after`, from NSE's published holiday list. Used for
    forward-looking windows such as "results within the next 5 sessions" on the live evening, when
    those sessions are not in ref.trading_day yet."""
    out, day = [], after
    while len(out) < count:
        day = availability.next_session(day)
        out.append(day)
    return tuple(out)
