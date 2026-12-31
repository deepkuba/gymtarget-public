from __future__ import annotations

import os

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd


DEFAULT_TIMEZONE = os.environ.get("GYM_TIMEZONE", "UTC")
PRIMARY_RECOVERY_HOURS = 48
SECONDARY_RECOVERY_HOURS = 24


def compute_muscle_rest_timers(
    history: pd.DataFrame,
    mappings: dict[str, dict[str, object]],
    *,
    as_of: datetime | None = None,
    timezone_name: str = DEFAULT_TIMEZONE,
    primary_recovery_hours: int = PRIMARY_RECOVERY_HOURS,
    secondary_recovery_hours: int = SECONDARY_RECOVERY_HOURS,
) -> dict[str, Any]:
    """Derive linear rest timers from completed non-warm-up lifting sets."""
    if primary_recovery_hours < 1 or secondary_recovery_hours < 1:
        raise ValueError("Recovery windows must be positive hours")
    timezone = ZoneInfo(timezone_name)
    now = _localized(as_of or datetime.now(timezone), timezone)
    normalized_mappings = {
        str(exercise).strip().casefold(): mapping
        for exercise, mapping in mappings.items()
    }
    all_muscles = {
        muscle
        for mapping in normalized_mappings.values()
        for muscle in [
            *_muscles(mapping.get("primary")),
            *_muscles(mapping.get("secondary")),
        ]
    }
    exposures: dict[str, list[dict[str, Any]]] = defaultdict(list)

    if not history.empty:
        exercise_column = "App_Exercise_Name" if "App_Exercise_Name" in history.columns else "Exercise"
        time_column = "Workout_Start_Time" if "Workout_Start_Time" in history.columns else "Date"
        if exercise_column in history.columns and time_column in history.columns:
            for _, row in history.iterrows():
                if str(row.get("Set_Role") or "work").strip().casefold() == "warmup":
                    continue
                exercise = str(row.get(exercise_column) or "").strip()
                mapping = normalized_mappings.get(exercise.casefold())
                if not mapping:
                    continue
                occurred_at = _timestamp(row.get(time_column), timezone)
                if occurred_at is None or occurred_at > now:
                    continue
                primary = _muscles(mapping.get("primary"))
                secondary = [muscle for muscle in _muscles(mapping.get("secondary")) if muscle not in primary]
                for muscle, exposure, target_hours in [
                    *((muscle, "primary", primary_recovery_hours) for muscle in primary),
                    *((muscle, "secondary", secondary_recovery_hours) for muscle in secondary),
                ]:
                    ready_at = occurred_at + timedelta(hours=target_hours)
                    elapsed_hours = max(0.0, (now - occurred_at).total_seconds() / 3600)
                    score = min(100, max(0, round((elapsed_hours / target_hours) * 100)))
                    exposures[muscle].append({
                        "score": score,
                        "occurred_at": occurred_at,
                        "ready_at": ready_at,
                        "hours_remaining": round(max(0.0, (ready_at - now).total_seconds() / 3600), 1),
                        "exposure": exposure,
                        "target_hours": target_hours,
                        "source_exercise": exercise,
                        "activity_id": str(row.get("Activity_ID") or ""),
                    })

    items = []
    for muscle in sorted(all_muscles, key=str.casefold):
        muscle_exposures = exposures.get(muscle, [])
        if not muscle_exposures:
            items.append({
                "muscle_group": muscle,
                "score": 100,
                "last_exposure_at": None,
                "latest_exposure_at": None,
                "ready_at": None,
                "hours_remaining": 0.0,
                "exposure": None,
                "target_hours": None,
                "source_exercise": None,
                "activity_id": None,
            })
            continue
        limiting = min(
            muscle_exposures,
            key=lambda item: (item["score"], -item["ready_at"].timestamp()),
        )
        latest = max(item["occurred_at"] for item in muscle_exposures)
        items.append({
            "muscle_group": muscle,
            "score": limiting["score"],
            "last_exposure_at": limiting["occurred_at"].isoformat(),
            "latest_exposure_at": latest.isoformat(),
            "ready_at": limiting["ready_at"].isoformat(),
            "hours_remaining": limiting["hours_remaining"],
            "exposure": limiting["exposure"],
            "target_hours": limiting["target_hours"],
            "source_exercise": limiting["source_exercise"],
            "activity_id": limiting["activity_id"],
        })
    items.sort(key=lambda item: (item["score"], str(item["muscle_group"]).casefold()))
    return {
        "as_of": now.isoformat(),
        "primary_recovery_hours": primary_recovery_hours,
        "secondary_recovery_hours": secondary_recovery_hours,
        "items": items,
    }


def _muscles(value: object) -> list[str]:
    raw = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return list(dict.fromkeys(str(item).strip() for item in raw if str(item).strip()))


def _localized(value: datetime, timezone: ZoneInfo) -> datetime:
    return value.replace(tzinfo=timezone) if value.tzinfo is None else value.astimezone(timezone)


def _timestamp(value: object, timezone: ZoneInfo) -> datetime | None:
    try:
        timestamp = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(timestamp):
        return None
    return _localized(timestamp.to_pydatetime(), timezone)
