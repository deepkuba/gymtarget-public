from __future__ import annotations

import re
import os
from datetime import datetime
from zoneinfo import ZoneInfo


DEFAULT_ZONE = ZoneInfo(os.environ.get("GYM_TIMEZONE", "UTC"))
GENERATED_SUFFIX = re.compile(r"\s+-\s+\d{4}(?:\s+\(\d+\))?$")


def strip_generated_suffix(name: str) -> str:
    return GENERATED_SUFFIX.sub("", str(name).strip(), count=1).strip()


def resolve_workout_name(
    requested_name: str,
    existing_names: set[str] | list[str] | tuple[str, ...],
    *,
    now: datetime | None = None,
    max_length: int = 100,
) -> str:
    base = strip_generated_suffix(requested_name)
    if not base:
        raise ValueError("Workout title cannot be empty")
    existing = set(existing_names)
    available_base = base[:max_length].rstrip()
    if available_base not in existing:
        return available_base
    local_now = (now or datetime.now(DEFAULT_ZONE)).astimezone(DEFAULT_ZONE)
    date_suffix = f" - {local_now:%d%m}"
    counter = 1
    while True:
        suffix = date_suffix if counter == 1 else f"{date_suffix} ({counter})"
        candidate = f"{base[: max_length - len(suffix)].rstrip()}{suffix}"
        if candidate not in existing:
            return candidate
        counter += 1
