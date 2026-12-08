"""The live collector's minutes that are not on disk yet, for the chart (latency plan Phase 5).

The collector builds one-minute candles from ticks in memory and saves them every 2 s on its writer
thread. The chart used to see a tick only after that save. The collector and the web server share one
process, so the chart now also reads the minutes still in memory: the forming minute, and minutes that
changed or closed since the last save.

These rows go through the same SQL and the same source rule as stored rows (bar_store.BARS_SQL): they
count as WebSocket minutes, Kite history still wins over them, and they win over the saved copy of the
same minute because they are never older than it. Once the writer saves them, the stored rows say the
same thing, so the chart does not change when a minute moves from memory to disk.

Nothing is invented: a minute exists in memory only if a tick arrived for it.
"""
from threading import Lock


class LiveMinutes:
    def __init__(self):
        self.lock = Lock()
        self.builder = None
        self.tokens = {}  # instrument id -> Kite token

    def attach(self, builder):
        """The collector registers its MinuteBuilder when it starts collecting."""
        tokens = {row["exchange"] + ":" + row["tradingsymbol"]: token for token, row in builder.selected.items()}
        with self.lock:
            self.builder, self.tokens = builder, tokens

    def detach(self, builder=None):
        with self.lock:
            if builder is None or self.builder is builder:
                self.builder, self.tokens = None, {}

    def _target(self, instruments):
        with self.lock:
            builder = self.builder
            tokens = {self.tokens[key]: key for key in instruments if key in self.tokens}
        return builder, tokens

    def cash_quotes(self):
        """Only NSE cash and index quotes, never dated futures."""
        with self.lock:
            builder = self.builder
            tokens = {token: identity for identity, token in self.tokens.items()
                      if identity.startswith("NSE:")}
        return builder.cash_quotes(tokens) if builder is not None else {}

    def stamp(self, instruments):
        """Changes whenever an unsaved minute of these instruments changes (cheap; no rows copied)."""
        builder, tokens = self._target(instruments)
        if builder is None or not tokens:
            return 0
        return builder.touch_count(tokens)

    def rows(self, instruments, start, end):
        """Unsaved minutes of these instruments with bar_start in [start, end) (Unix seconds), as columns
        for BARS_SQL: ids, minute, open, high, low, close, volume, oi, closed, last observed (Unix s)."""
        builder, tokens = self._target(instruments)
        columns = [[] for _ in range(10)]
        if builder is None or not tokens:
            return columns
        for token, minute, bar, closed in builder.unsaved(tokens):
            if not start <= minute < end:
                continue
            for column, value in zip(columns, (tokens[token], minute, bar["open"], bar["high"], bar["low"],
                                               bar["close"], bar["volume"], bar["oi"], closed,
                                               bar["last_exchange"])):
                column.append(value)
        return columns

    def trades(self, instruments, start, end):
        """Unsaved heaviest trades: (minute, trade time, price, quantity, session volume) per minute."""
        builder, tokens = self._target(instruments)
        if builder is None or not tokens:
            return []
        return [row for token, row in builder.unsaved_trades(tokens) if start <= row[0] < end]

    def state(self):
        with self.lock:
            return {"attached": self.builder is not None, "instruments": len(self.tokens)}


LIVE = LiveMinutes()
