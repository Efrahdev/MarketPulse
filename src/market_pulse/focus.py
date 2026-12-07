"""Which instruments the user is looking at now, so Kite history repairs those first (latency plan Phase 5).

The chart reports each instrument it serves to a person (not the background warm-up). Kite history reads
this between requests and moves those instruments to the front of its queue, after known gaps.
"""
from threading import Lock
from time import monotonic

RECENT_SECONDS = 120


class Focus:
    def __init__(self):
        self.lock = Lock()
        self.seen_at = {}

    def seen(self, instruments):
        now = monotonic()
        with self.lock:
            for key in instruments:
                self.seen_at[key] = now

    def recent(self, seconds=RECENT_SECONDS):
        """Instruments seen in the last `seconds`, most recent first."""
        limit = monotonic() - seconds
        with self.lock:
            for key in [k for k, at in self.seen_at.items() if at < limit]:
                del self.seen_at[key]
            return sorted(self.seen_at, key=self.seen_at.get, reverse=True)

    def reset(self):
        with self.lock:
            self.seen_at.clear()


FOCUS = Focus()
