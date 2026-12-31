from __future__ import annotations

import math
import re
from datetime import date
from typing import Any


class McpGarminActivitiesService:
    """Fetch minimized non-strength Garmin activity summaries for planning context."""

    MAX_RANGE_DAYS = 90
    STRENGTH_ACTIVITY_TYPES = frozenset({"strength", "strength_training"})

    def list(self, client: Any, from_date: str, to_date: str) -> dict[str, Any]:
        start = self._date(from_date, "from_date")
        end = self._date(to_date, "to_date")
        if start > end:
            raise ValueError("from_date must not be after to_date")
        if (end - start).days + 1 > self.MAX_RANGE_DAYS:
            raise ValueError(f"Activity range must not exceed {self.MAX_RANGE_DAYS} days")
        if not hasattr(client, "get_activities_by_date"):
            raise RuntimeError("Connected Garmin client does not support activities by date")

        payload = client.get_activities_by_date(start.isoformat(), end.isoformat())
        if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
            raise RuntimeError("Garmin returned an unexpected activities response")

        activities = [
            self._activity(item)
            for item in payload
            if not self._is_strength_activity(item)
        ]
        activities.sort(
            key=lambda item: (item["started_at"] or "", item["activity_id"]),
            reverse=True,
        )
        return {
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "count": len(activities),
            "activities": activities,
        }

    @classmethod
    def _is_strength_activity(cls, item: dict[str, Any]) -> bool:
        activity_type = item.get("activityType")
        if isinstance(activity_type, dict):
            type_key = activity_type.get("typeKey")
        else:
            type_key = activity_type
        normalized = str(type_key or "").strip().casefold()
        return normalized in cls.STRENGTH_ACTIVITY_TYPES or normalized.startswith("strength_")

    @classmethod
    def _activity(cls, item: dict[str, Any]) -> dict[str, Any]:
        activity_type = item.get("activityType")
        if isinstance(activity_type, dict):
            activity_type = activity_type.get("typeKey")
        return {
            "activity_id": str(item.get("activityId") or ""),
            "name": cls._text(item.get("activityName")) or "Garmin activity",
            "activity_type": cls._text(activity_type) or "other",
            "started_at": cls._text(item.get("startTimeLocal")),
            "duration_minutes": cls._scaled(item.get("duration"), 60, 1),
            "distance_km": cls._scaled(item.get("distance"), 1000, 2),
            "calories": cls._number(item.get("calories")),
            "average_heart_rate_bpm": cls._number(item.get("averageHR")),
            "max_heart_rate_bpm": cls._number(item.get("maxHR")),
            "aerobic_training_effect": cls._number(item.get("aerobicTrainingEffect")),
            "anaerobic_training_effect": cls._number(item.get("anaerobicTrainingEffect")),
            "training_load": cls._number(item.get("activityTrainingLoad")),
        }

    @staticmethod
    def _date(value: str, field: str) -> date:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError(f"{field} must be an ISO date in YYYY-MM-DD format")
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{field} must be an ISO date in YYYY-MM-DD format") from exc

    @staticmethod
    def _text(value: Any) -> str | None:
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _number(value: Any) -> float | None:
        if type(value) not in (int, float):
            return None
        number = float(value)
        return number if math.isfinite(number) else None

    @classmethod
    def _scaled(cls, value: Any, divisor: float, digits: int) -> float | None:
        number = cls._number(value)
        return round(number / divisor, digits) if number is not None else None
