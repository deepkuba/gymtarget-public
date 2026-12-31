from __future__ import annotations

from typing import Any

from garmin_service import delete_garmin_workout, get_garmin_workout, list_garmin_workouts, update_garmin_workout
from garmin_workout_export import garmin_strength_workout_rows
from workout_drafts import WorkoutDraftStore


class McpGarminWorkoutService:
    def __init__(self, drafts: WorkoutDraftStore, *, max_page_size: int = 100) -> None:
        self.drafts = drafts
        self.max_page_size = max_page_size

    def list(self, client: Any, *, cursor: str | None = None, page_size: int = 25) -> dict[str, Any]:
        if type(page_size) is not int or not 1 <= page_size <= self.max_page_size:
            raise ValueError("page_size is out of range")
        try: offset = int(cursor or "0")
        except (TypeError, ValueError) as exc: raise ValueError("Invalid cursor") from exc
        if offset < 0: raise ValueError("Invalid cursor")
        workouts = list_garmin_workouts(client)
        page = workouts[offset:offset + page_size]
        next_offset = offset + len(page)
        return {
            "workouts": [self._summary(item) for item in page],
            "next_cursor": str(next_offset) if next_offset < len(workouts) else None,
            "total": len(workouts),
        }

    def get(self, client: Any, workout_id: int | str) -> dict[str, Any]:
        summary = self._existing(client, workout_id)
        detail = get_garmin_workout(client, workout_id)
        if not detail.get("sportType"): detail["sportType"] = summary.get("sportType")
        rows = garmin_strength_workout_rows(detail)
        return {
            **self._summary({**summary, **detail}),
            "exercises": [{
                "name": row["exercise"], "category": row["category"],
                "app_exercise_id": row["app_exercise_id"],
                "app_exercise_name": row["app_exercise_name"],
                "exercise_name": row["exercise_name"], "sets": row["sets_count"],
                "reps": row["reps"], "weight_kg": row["target_weight"],
                "rest_seconds": row["rest_seconds"], "bilateral": row["bilateral"],
                "superset_group": row["superset_group"],
            } for row in rows],
        }

    def update(self, client: Any, workout_id: int | str, authored: dict[str, Any], *,
               allowed_mappings: set[tuple[str, str]], confirm: bool) -> dict[str, Any]:
        if confirm is not True: raise ValueError("confirm_update must be true")
        summary = self._existing(client, workout_id)
        detail = get_garmin_workout(client, workout_id)
        if not detail.get("sportType"): detail["sportType"] = summary.get("sportType")
        garmin_strength_workout_rows(detail)
        rebuilt = self.drafts.build_payload(authored, allowed_mappings=allowed_mappings)
        normalized_id = int(str(workout_id).strip())
        updated = update_garmin_workout(client, normalized_id, {**detail, **rebuilt, "workoutId": normalized_id})
        return {"status": "updated", "workout_id": normalized_id,
                "workout_name": str(updated.get("workoutName") or rebuilt["workoutName"])}

    def delete(self, client: Any, workout_id: int | str, *, confirm: bool) -> dict[str, Any]:
        if confirm is not True: raise ValueError("confirm_delete must be true")
        summary = self._existing(client, workout_id)
        normalized_id = int(str(workout_id).strip())
        delete_garmin_workout(client, normalized_id)
        return {"status": "deleted", "workout_id": normalized_id,
                "workout_name": str(summary.get("workoutName") or f"Workout {normalized_id}")}

    @staticmethod
    def _existing(client: Any, workout_id: int | str) -> dict[str, Any]:
        try: normalized_id = int(str(workout_id).strip())
        except (TypeError, ValueError) as exc: raise ValueError("Garmin workout ID must be a positive integer.") from exc
        if normalized_id < 1: raise ValueError("Garmin workout ID must be a positive integer.")
        match = next((item for item in list_garmin_workouts(client) if str(item.get("workoutId")) == str(normalized_id)), None)
        if match is None: raise ValueError("Planned Garmin workout not found.")
        return match

    @staticmethod
    def _summary(workout: dict[str, Any]) -> dict[str, Any]:
        sport = workout.get("sportType", {})
        sport_key = sport.get("sportTypeKey") if isinstance(sport, dict) else sport
        return {"workout_id": workout.get("workoutId"), "name": str(workout.get("workoutName") or "Untitled"),
                "description": str(workout.get("description") or ""), "sport_type": str(sport_key or "unknown")}
