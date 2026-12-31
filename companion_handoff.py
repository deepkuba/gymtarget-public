from __future__ import annotations

import re
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable


@dataclass(frozen=True)
class WorkoutHandoff:
    token: str
    username: str
    filename: str
    payload: bytes
    created_at: datetime
    expires_at: datetime


def safe_fit_filename(value: str) -> str:
    stem = str(value).strip().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if stem.lower().endswith(".fit"):
        stem = stem[:-4]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "workout"
    return stem[:100] + ".fit"


class WorkoutHandoffStore:
    def __init__(
        self,
        *,
        ttl_seconds: int = 300,
        max_bytes: int = 1024 * 1024,
        max_items: int = 100,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.ttl = timedelta(seconds=ttl_seconds)
        self.max_bytes = max_bytes
        self.max_items = max_items
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._items: dict[str, WorkoutHandoff] = {}
        self._lock = threading.RLock()

    def create(self, username: str, filename: str, payload: bytes) -> WorkoutHandoff:
        if not payload:
            raise ValueError("Workout FIT is empty")
        if len(payload) > self.max_bytes:
            raise ValueError("Workout FIT is too large")
        now = self._now()
        token = secrets.token_urlsafe(32)
        item = WorkoutHandoff(
            token=token,
            username=username,
            filename=safe_fit_filename(filename),
            payload=bytes(payload),
            created_at=now,
            expires_at=now + self.ttl,
        )
        with self._lock:
            self._cleanup(now)
            while len(self._items) >= self.max_items:
                oldest = min(self._items.values(), key=lambda entry: entry.created_at)
                self._items.pop(oldest.token, None)
            self._items[token] = item
        return item

    def consume(self, token: str) -> WorkoutHandoff:
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,64}", token):
            raise FileNotFoundError("Workout handoff not found")
        with self._lock:
            now = self._now()
            self._cleanup(now)
            item = self._items.pop(token, None)
        if item is None:
            raise FileNotFoundError("Workout handoff not found")
        return item

    def _cleanup(self, now: datetime) -> None:
        expired = [token for token, item in self._items.items() if item.expires_at <= now]
        for token in expired:
            self._items.pop(token, None)
