from __future__ import annotations

import threading
import time
from collections import deque


class RateLimitExceeded(RuntimeError):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Rate limit exceeded")
        self.retry_after_seconds = max(1, retry_after_seconds)


class RateLimiter:
    def __init__(self) -> None:
        self._events: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, generation_id: str, bucket: str, *, limit: int, window_seconds: int) -> None:
        now = time.monotonic()
        key = (generation_id, bucket)
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and events[0] <= now - window_seconds:
                events.popleft()
            if len(events) >= limit:
                raise RateLimitExceeded(int(events[0] + window_seconds - now) + 1)
            events.append(now)
