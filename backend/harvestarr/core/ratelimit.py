"""Slow down password guessing."""

import math
import threading
import time
from collections.abc import Callable


class AttemptLimiter:
    """Allow a number of attempts per caller within a sliding window.

    Kept in memory: a restart forgets it, which is also the way out of a lockout.
    """

    def __init__(
        self, limit: int = 10, window: float = 900, clock: Callable[[], float] = time.monotonic
    ):
        self._limit = limit
        self._window = window
        self._clock = clock
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def attempt(self, caller: str) -> int:
        """Count an attempt. Return 0 if it may go ahead, else the seconds to wait.

        Counting happens before the password is checked, so parallel guesses can't slip by.
        """
        with self._lock:
            now = self._clock()
            recent = {
                key: kept
                for key, times in self._attempts.items()
                if (kept := [t for t in times if now - t < self._window])
            }
            self._attempts = recent
            times = recent.setdefault(caller, [])
            if len(times) >= self._limit:
                return math.ceil(self._window - (now - times[0]))
            times.append(now)
            return 0

    def forget(self, caller: str) -> None:
        with self._lock:
            self._attempts.pop(caller, None)
