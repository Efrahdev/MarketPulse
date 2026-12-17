"""Keep Windows from sleeping while the market is open (17 Dec 2026).

The laptop's Modern Standby suspended the whole process in market hours (Kernel-Power 506/507: 16 Dec
09:19-09:26, 17 Dec 11:14-12:48), so no tick, minute or page reply was served. SetThreadExecutionState asks
Windows to stay awake; the request belongs to the thread that made it, so one daemon thread lives as long as the
session, makes it on a trading day between keep_awake_from and keep_awake_until (config/market_calendar.json
busy_hours, 09:00-16:30 IST: past the 16:00 stop, the forward-log freeze and the backup), and clears it outside
those hours and on stop. ES_SYSTEM_REQUIRED only: the screen may still turn off. No Windows power setting is changed. Elsewhere than Windows it does nothing.
"""
from datetime import datetime
import sys
from threading import Event, Thread

from market_pulse import market_calendar
from market_pulse.connectors.kite.history import IST

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
CHECK_SECONDS = 60


def windows_kernel():
    """kernel32.SetThreadExecutionState, or None off Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    call = ctypes.WinDLL("kernel32", use_last_error=True).SetThreadExecutionState
    call.argtypes, call.restype = [ctypes.c_uint], ctypes.c_uint
    return call


class KeepAwake:
    """One thread: every `interval` seconds asks to stay awake in keep-awake hours, otherwise lets go."""

    def __init__(self, enabled=True, kernel=None, clock=lambda: datetime.now(IST), interval=CHECK_SECONDS,
                 record=None):
        self.kernel = None if not enabled else kernel if kernel is not None else windows_kernel()
        self.clock, self.interval, self.record = clock, interval, record
        self.requested = False
        self.failed = False
        self.stopping = Event()
        self.thread = None

    def start(self):
        if self.kernel is None:
            return self
        self.thread = Thread(target=self._run, name="keep-awake", daemon=True)
        self.thread.start()
        return self

    def check(self):
        """One check: the call for now. Runs on the keep-awake thread only (the state belongs to the caller)."""
        want = market_calendar.keep_awake_hours(self.clock())
        self._set(ES_CONTINUOUS | ES_SYSTEM_REQUIRED if want else ES_CONTINUOUS)
        self.requested = want and not self.failed

    def _set(self, flags):
        ok = self.kernel(flags) != 0
        if not ok and not self.failed and self.record:
            self.record("keep_awake", "refused", 0.0, flags=flags)
        self.failed = not ok

    def _run(self):
        try:
            while True:
                self.check()
                if self.stopping.wait(self.interval):
                    break
        finally:
            self._set(ES_CONTINUOUS)  # on stop: let Windows sleep again
            self.requested = False

    def stop(self, timeout=5):
        self.stopping.set()
        if self.thread is not None:
            self.thread.join(timeout)

    def __enter__(self):
        return self.start()

    def __exit__(self, *_exc):
        self.stop()
