"""Stops visitors from using up a shared Sarvam key.

Counts live in memory, so each running copy of the server keeps its own. That slows
misuse down but is not a hard ceiling. Also set a spending limit in Sarvam's dashboard.
"""

import threading
import time
from collections import deque


class TooMany(RuntimeError):
    pass


class Allowance:
    def __init__(self, per_hour: int, per_day: int):
        self._per_hour, self._per_day = per_hour, per_day
        self._visits: dict[str, deque[tuple[float, float]]] = {}
        self._day: deque[tuple[float, float]] = deque()
        self._lock = threading.Lock()

    def take(self, visitor: str, cost: float = 1) -> None:
        now = time.monotonic()
        with self._lock:
            self._drop_old(self._day, now - 86400)
            for name in list(self._visits):
                self._drop_old(self._visits[name], now - 3600)
                if not self._visits[name]:
                    del self._visits[name]
            mine = self._visits.get(visitor, deque())
            if sum(c for _, c in mine) + cost > self._per_hour:
                raise TooMany(
                    "You have used this hour's free tests. Add your own Sarvam key to go on."
                )
            if sum(c for _, c in self._day) + cost > self._per_day:
                raise TooMany("Today's free tests are used up. Add your own Sarvam key to go on.")
            self._visits[visitor] = mine
            mine.append((now, cost))
            self._day.append((now, cost))

    @staticmethod
    def _drop_old(visits: deque[tuple[float, float]], since: float) -> None:
        while visits and visits[0][0] < since:
            visits.popleft()
