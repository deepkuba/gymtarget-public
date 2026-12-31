from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

import pandas as pd


def _date(value: str | date | None, field: str) -> date | None:
    if value is None:
        return None
    try:
        return value if isinstance(value, date) else date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD)") from exc


def _muscle_rows(counts: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
    return [
        {
            "muscle_group": muscle,
            "primary_sets": values["primary"],
            "secondary_sets": values["secondary"],
            "total_sets": values["primary"] + values["secondary"],
        }
        for muscle, values in sorted(counts.items(), key=lambda item: item[0].casefold())
    ]


def _label_rows(counts: dict[str, int]) -> list[dict[str, Any]]:
    return [
        {"label": label, "set_count": set_count}
        for label, set_count in sorted(counts.items(), key=lambda item: item[0].casefold())
    ]


def compute_muscle_group_metrics(
    history: pd.DataFrame,
    mappings: dict[str, dict[str, object]],
    *,
    from_date: str | date | None = None,
    to_date: str | date | None = None,
) -> dict[str, Any]:
    """Aggregate recorded set counts by primary and secondary muscle involvement."""
    start = _date(from_date, "from_date")
    end = _date(to_date, "to_date")
    if start and end and start > end:
        raise ValueError("from_date cannot be after to_date")
    if history.empty:
        return {"workouts": [], "weeks": []}

    required = {"Activity_ID", "Date", "Workout_Name", "Exercise"}
    missing = required - set(history.columns)
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")

    frame = history.copy()
    if "Set_Role" in frame.columns:
        frame = frame[
            frame["Set_Role"].fillna("work").astype(str).str.lower() != "warmup"
        ]
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    frame = frame.dropna(subset=["Date"])
    if start:
        frame = frame[frame["Date"].dt.date >= start]
    if end:
        frame = frame[frame["Date"].dt.date <= end]
    exercise_column = "App_Exercise_Name" if "App_Exercise_Name" in frame.columns else "Exercise"
    count_column = "Performed_Set_Count" if "Performed_Set_Count" in frame.columns else None

    normalized_mappings = {str(name).strip().casefold(): mapping for name, mapping in mappings.items()}
    workouts: list[dict[str, Any]] = []
    week_counts: dict[date, dict[str, dict[str, int]]] = defaultdict(
        lambda: defaultdict(lambda: {"primary": 0, "secondary": 0})
    )
    week_label_counts: dict[date, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    week_unmapped: dict[date, int] = defaultdict(int)
    week_workouts: dict[date, set[str]] = defaultdict(set)

    for activity_id, group in frame.groupby(frame["Activity_ID"].astype(str), sort=False):
        first = group.sort_values("Date", kind="stable").iloc[0]
        workout_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"primary": 0, "secondary": 0})
        workout_label_counts: dict[str, int] = defaultdict(int)
        unmapped = 0
        workout_date = pd.Timestamp(first["Date"]).date()
        week_start = workout_date - timedelta(days=workout_date.weekday())
        week_workouts[week_start].add(str(activity_id))

        for _, row in group.iterrows():
            set_count = int(row.get(count_column, 1)) if count_column else 1
            mapping = normalized_mappings.get(str(row.get(exercise_column, "")).strip().casefold())
            raw_primary = mapping.get("primary") if mapping else None
            primary_muscles = (
                [raw_primary]
                if isinstance(raw_primary, str)
                else list(raw_primary) if isinstance(raw_primary, list) else []
            )
            primary_muscles = list(dict.fromkeys(
                str(value).strip() for value in primary_muscles if str(value).strip()
            ))
            if not primary_muscles:
                unmapped += set_count
                week_unmapped[week_start] += set_count
                continue
            for primary in primary_muscles:
                workout_counts[primary]["primary"] += set_count
                week_counts[week_start][primary]["primary"] += set_count
            for secondary in dict.fromkeys(str(value) for value in mapping.get("secondary", [])):
                if not secondary or secondary in primary_muscles:
                    continue
                workout_counts[secondary]["secondary"] += set_count
                week_counts[week_start][secondary]["secondary"] += set_count
            for label in dict.fromkeys(str(value).strip() for value in mapping.get("labels", [])):
                if not label:
                    continue
                workout_label_counts[label] += set_count
                week_label_counts[week_start][label] += set_count

        start_time = first.get("Workout_Start_Time", first["Date"])
        workouts.append(
            {
                "activity_id": str(activity_id),
                "date": workout_date.isoformat(),
                "start_time": pd.Timestamp(start_time).isoformat(),
                "workout_name": str(first.get("Workout_Name", "")),
                "muscle_groups": _muscle_rows(workout_counts),
                "general_labels": _label_rows(workout_label_counts),
                "unmapped_set_count": unmapped,
            }
        )

    weeks = [
        {
            "week_start": week_start.isoformat(),
            "week_end": (week_start + timedelta(days=6)).isoformat(),
            "workout_count": len(week_workouts[week_start]),
            "muscle_groups": _muscle_rows(week_counts.get(week_start, {})),
            "general_labels": _label_rows(week_label_counts.get(week_start, {})),
            "unmapped_set_count": week_unmapped[week_start],
        }
        for week_start in sorted(week_workouts)
    ]
    return {"workouts": workouts, "weeks": weeks}
