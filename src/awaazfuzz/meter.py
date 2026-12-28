"""Paces calls to stay under rate limits, and stops at the call cap."""

import threading
import time
from collections import deque

MINUTE = 60.0  # seconds


class CallLimitReached(RuntimeError):
    pass


class Pace:
    """Never lets more calls start in any one minute than allowed, and otherwise makes none wait.

    Share one between runs that use the same key.
    """

    def __init__(self, per_minute: dict[str, int]):
        self._starts = {kind: deque(maxlen=rate) for kind, rate in per_minute.items()}
        self._lock = threading.Lock()

    def wait(self, kind: str) -> None:
        with self._lock:
            now, starts = time.monotonic(), self._starts[kind]
            full = len(starts) == starts.maxlen
            start = max(now, starts[0] + MINUTE) if full else now
            starts.append(start)  # drops the oldest one when full
        time.sleep(start - now)


class Meter:
    def __init__(self, per_minute: dict[str, int], max_calls: int, pace: Pace | None = None):
        self._pace = pace or Pace(per_minute)
        self._max = max_calls
        self._lock = threading.Lock()
        self.used = dict.fromkeys(per_minute, 0)

    def wait(self, kind: str) -> None:
        """Call this right before each API call."""
        with self._lock:
            if sum(self.used.values()) >= self._max:
                raise CallLimitReached(f"Stopped at the limit of {self._max} calls.")
            self.used[kind] += 1
        self._pace.wait(kind)
