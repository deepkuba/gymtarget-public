from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from typing import Any


class McpGarminWeightService:
    """Fetch and minimize Garmin body-composition measurements for MCP clients."""

    MAX_RANGE_DAYS = 366

    def get(self, client: Any, from_date: str, to_date: str) -> dict[str, Any]:
        start = self._date(from_date, "from_date")
        end = self._date(to_date, "to_date")
        if start > end:
            raise ValueError("from_date must not be after to_date")
        if (end - start).days + 1 > self.MAX_RANGE_DAYS:
            raise ValueError(f"Weight history range must not exceed {self.MAX_RANGE_DAYS} days")
        if not hasattr(client, "get_body_composition"):
            raise RuntimeError("Connected Garmin client does not support weight history")

        payload = client.get_body_composition(start.isoformat(), end.isoformat())
        if not isinstance(payload, dict):
            raise RuntimeError("Garmin returned an unexpected weight response")
        raw_items = payload.get("dateWeightList", [])
        if not isinstance(raw_items, list) or any(not isinstance(item, dict) for item in raw_items):
            raise RuntimeError("Garmin returned an unexpected weight response")

        measurements = [self._measurement(item) for item in raw_items]
        measurements.sort(key=lambda item: (item["date"] or "", item["measured_at"] or ""), reverse=True)
        averages = payload.get("totalAverage")
        return {
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "count": len(measurements),
            "measurements": measurements,
            "averages": self._composition(averages) if isinstance(averages, dict) else None,
        }

    @staticmethod
    def _date(value: str, field: str) -> date:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError(f"{field} must be an ISO date in YYYY-MM-DD format")
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} must be an ISO date in YYYY-MM-DD format") from exc

    @classmethod
    def _measurement(cls, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "date": cls._text(item.get("calendarDate")),
            "measured_at": cls._timestamp(item.get("timestampGMT")),
            **cls._composition(item),
            "weight_change_kg": cls._grams(item.get("weightDelta")),
            "source_type": cls._text(item.get("sourceType")),
        }

    @classmethod
    def _composition(cls, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "weight_kg": cls._grams(item.get("weight")),
            "bmi": cls._number(item.get("bmi")),
            "body_fat_percent": cls._number(item.get("bodyFat")),
            "body_water_percent": cls._number(item.get("bodyWater")),
            "bone_mass_kg": cls._grams(item.get("boneMass")),
            "muscle_mass_kg": cls._grams(item.get("muscleMass")),
            "visceral_fat_rating": cls._number(item.get("visceralFat")),
            "metabolic_age": cls._number(item.get("metabolicAge")),
            "physique_rating": cls._number(item.get("physiqueRating")),
        }

    @classmethod
    def _grams(cls, value: Any) -> float | None:
        number = cls._number(value)
        return round(number / 1000, 3) if number is not None else None

    @staticmethod
    def _number(value: Any) -> float | None:
        if value is None or type(value) not in (int, float):
            return None
        number = float(value)
        return number if math.isfinite(number) else None

    @staticmethod
    def _text(value: Any) -> str | None:
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _timestamp(value: Any) -> str | None:
        if isinstance(value, str) and value:
            return value
        if type(value) not in (int, float) or not math.isfinite(float(value)):
            return None
        try:
            moment = datetime.fromtimestamp(float(value) / 1000, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
        return moment.isoformat(timespec="seconds").replace("+00:00", "Z")
