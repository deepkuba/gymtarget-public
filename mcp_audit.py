from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from file_locking import ensure_private_directory, file_lock


class McpAuditLog:
    ALLOWED_OUTCOMES = {"allowed", "denied", "not_found", "invalid", "failed", "rate_limited"}

    def __init__(self, directory: str | Path, *, retention_days: int = 30, now: Callable[[], datetime] | None = None) -> None:
        self.directory = ensure_private_directory(directory)
        self.retention_days = retention_days
        self._now = now or (lambda: datetime.now(timezone.utc))

    def record(
        self, *, correlation_id: str, username: str, action: str, outcome: str,
        duration_ms: int, garmin_workout_id: str | int | None = None,
    ) -> None:
        if outcome not in self.ALLOWED_OUTCOMES:
            raise ValueError("Unsupported audit outcome")
        now = self._now().astimezone(timezone.utc)
        event = {
            "timestamp": now.isoformat(), "correlation_id": correlation_id,
            "username": username, "action": action, "outcome": outcome,
            "duration_ms": max(0, int(duration_ms)),
        }
        if garmin_workout_id is not None and action == "upload_workout_draft" and outcome == "allowed":
            event["garmin_workout_id"] = str(garmin_workout_id)
        path = self.directory / f"audit-{now:%Y-%m-%d}.jsonl"
        with file_lock(self.directory / "audit.lock"):
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, separators=(",", ":")) + "\n")
            path.chmod(0o600)
            cutoff = now.date() - timedelta(days=self.retention_days)
            for candidate in self.directory.glob("audit-????-??-??.jsonl"):
                try:
                    day = datetime.strptime(candidate.stem.removeprefix("audit-"), "%Y-%m-%d").date()
                    if day < cutoff:
                        candidate.unlink()
                except (ValueError, OSError):
                    continue
