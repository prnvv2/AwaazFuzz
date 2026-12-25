"""Paces calls to stay under rate limits, and stops at the call cap."""

import threading
import time


class CallLimitReached(RuntimeError):
    pass


class Pace:
    """Spreads calls out evenly. Share one between runs that use the same key."""

    def __init__(self, per_minute: dict[str, int]):
        self._gap = {kind: 60 / rate for kind, rate in per_minute.items()}
        self._next = dict.fromkeys(per_minute, 0.0)
        self._lock = threading.Lock()

    def wait(self, kind: str) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next[kind])
            self._next[kind] = start + self._gap[kind]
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
