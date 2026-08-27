"""Process-global, jittered backoff coordination."""

from __future__ import annotations

import random
import threading
import time
from typing import Callable


class CoordinatedBackoff:
    _blocked: dict[str, float] = {}
    _attempts: dict[str, int] = {}
    _lock = threading.RLock()

    def __init__(self, *, base_delay: float = 1.0, max_delay: float = 300.0,
                 clock: Callable[[], float] = time.monotonic,
                 random_value: Callable[[], float] = random.random) -> None:
        if base_delay <= 0 or max_delay < base_delay:
            raise ValueError("invalid backoff bounds")
        self.base_delay = float(base_delay)
        self.max_delay = float(max_delay)
        self.clock = clock
        self.random_value = random_value

    def next_delay(self, key: str, attempt: int) -> float:
        if attempt < 0:
            raise ValueError("attempt must be non-negative")
        base = min(self.max_delay, self.base_delay * (2 ** attempt))
        return min(self.max_delay, base * (0.5 + max(0.0, min(1.0, self.random_value()))))

    def record_429(self, key: str) -> None:
        with self._lock:
            attempt = self._attempts.get(key, 0)
            self._attempts[key] = attempt + 1
            self._blocked[key] = self.clock() + self.next_delay(key, attempt)

    record_403 = record_429

    def record_success(self, key: str) -> None:
        with self._lock:
            self._blocked.pop(key, None)
            self._attempts.pop(key, None)

    def blocked_until(self, key: str) -> float | None:
        with self._lock:
            deadline = self._blocked.get(key)
            if deadline is not None and deadline <= self.clock():
                self._blocked.pop(key, None)
                return None
            return deadline

    @classmethod
    def clear_all(cls) -> None:
        with cls._lock:
            cls._blocked.clear()
            cls._attempts.clear()
