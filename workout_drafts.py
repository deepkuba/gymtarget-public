from __future__ import annotations

import copy
import math
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from garmin_service import list_garmin_workouts
from garmin_workout_export import build_strength_workout_payload_from_rows
from exercise_identity import APP_EXERCISE_ID_PATTERN, canonicalize_mapped_exercise_identity
from workout_naming import resolve_workout_name
from routines import compare_routine_workouts


@dataclass
class Draft:
    draft_id: str
    username: str
    generation_id: str
    payload: dict[str, Any]
    previewed_name: str
    created_at: datetime
    expires_at: datetime
    routine_id: str | None = None
    routine_revision: int | None = None
    routine_exercises: list[dict[str, Any]] | None = None
    planned_exercises: list[dict[str, Any]] | None = None
    state: str = "ready"


class WorkoutDraftStore:
    TOP_FIELDS = {
        "title", "name", "description", "sport_type", "exercises",
        "routine_id", "routine_revision", "routine_exercises",
    }
    EXERCISE_FIELDS = {
        "name", "app_exercise_id", "app_exercise_name", "category", "exercise_name", "sets", "reps", "weight_kg",
        "rest_seconds", "bilateral", "superset_group"
    }

    def __init__(
        self,
        *,
        ttl_seconds: int = 1800,
        max_title: int = 100,
        max_description: int = 500,
        max_exercises: int = 50,
        max_steps: int = 200,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.ttl = timedelta(seconds=ttl_seconds)
        self.max_title = max_title
        self.max_description = max_description
        self.max_exercises = max_exercises
        self.max_steps = max_steps
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._drafts: dict[str, Draft] = {}
        self._lock = threading.RLock()

    def create(
        self,
        username: str,
        generation_id: str,
        authored: dict[str, Any],
        *,
        allowed_mappings: set[tuple[str, str]],
        existing_names: set[str],
    ) -> dict[str, Any]:
        normalized = self._validate(authored, allowed_mappings)
        title = resolve_workout_name(normalized["title"], existing_names, max_length=self.max_title)
        payload = self._payload(normalized, title)
        now = self._now()
        draft = Draft(
            secrets.token_urlsafe(24), username, generation_id, payload, title, now, now + self.ttl,
            normalized.get("routine_id"), normalized.get("routine_revision"),
            normalized.get("routine_exercises"), normalized.get("exercises"),
        )
        with self._lock:
            self._cleanup(now)
            self._drafts[draft.draft_id] = draft
        return self._preview(draft)

    def build_payload(self, authored: dict[str, Any], *, allowed_mappings: set[tuple[str, str]]) -> dict[str, Any]:
        normalized = self._validate(authored, allowed_mappings)
        return self._payload(normalized, normalized["title"])

    @staticmethod
    def _payload(normalized: dict[str, Any], title: str) -> dict[str, Any]:
        rows = []
        for exercise in normalized["exercises"]:
            rows.append({
                "exercise": exercise["name"],
                "app_exercise_id": exercise["app_exercise_id"],
                "app_exercise_name": exercise["app_exercise_name"],
                "target_weight": exercise["weight_kg"],
                "reps": exercise["reps"],
                "sets_count": exercise["sets"],
                "rest_seconds": exercise["rest_seconds"],
                "category": exercise["category"],
                "exercise_name": exercise["exercise_name"],
                "bilateral": exercise["bilateral"],
                "superset_group": exercise["superset_group"],
                "optional": exercise.get("optional", False),
            })
        payload = build_strength_workout_payload_from_rows(title, rows)
        payload["description"] = normalized["description"]
        routine_id = normalized.get("routine_id")
        routine_revision = normalized.get("routine_revision")
        if routine_id and routine_revision:
            metadata = f"GT_ROUTINE_ID={routine_id}\nGT_ROUTINE_REVISION={routine_revision}"
            payload["description"] = (payload["description"] + "\n" + metadata).strip()
            for segment in payload.get("workoutSegments", []):
                for repeat in segment.get("workoutSteps", []):
                    for step in repeat.get("workoutSteps", []):
                        if step.get("type") != "ExecutableStepDTO" or step.get("stepType", {}).get("stepTypeKey") == "rest":
                            continue
                        step["description"] = str(step.get("description") or "") + "\n" + metadata
        return payload

    def upload(
        self,
        draft_id: str,
        *,
        username: str,
        generation_id: str,
        allow_upload: bool,
        confirm_upload: bool,
        client: Any,
    ) -> dict[str, Any]:
        if confirm_upload is not True:
            raise ValueError("confirm_upload must be true")
        if not allow_upload:
            raise PermissionError("Garmin upload is disabled for this MCP token.")
        with self._lock:
            now = self._now()
            self._cleanup(now)
            draft = self._drafts.get(draft_id)
            if draft is None or draft.username != username or draft.generation_id != generation_id:
                raise FileNotFoundError("Workout draft not found.")
            if draft.state != "ready":
                raise ValueError(f"Workout draft is {draft.state}.")
            draft.state = "uploading"
        attempted_name = draft.previewed_name
        try:
            existing = list_garmin_workouts(client)
            attempted_name = resolve_workout_name(
                draft.previewed_name,
                {str(item.get("workoutName", "")) for item in existing},
                max_length=self.max_title,
            )
            payload = copy.deepcopy(draft.payload)
            payload["workoutName"] = attempted_name
            created = client.upload_workout(payload)
            if not isinstance(created, dict):
                raise RuntimeError("Unexpected Garmin upload response")
        except Exception:
            try:
                matching = next(
                    (item for item in list_garmin_workouts(client) if item.get("workoutName") == attempted_name),
                    None,
                )
            except Exception:
                matching = None
            with self._lock:
                draft.state = "consumed" if matching else "upload_status_unknown"
            if not matching:
                raise RuntimeError("Garmin upload status is unknown; the draft cannot be retried.") from None
            created = matching
        with self._lock:
            draft.state = "consumed"
        return {
            "status": "uploaded",
            "workout_id": created.get("workoutId"),
            "previewed_name": draft.previewed_name,
            "uploaded_name": attempted_name,
            "name_adjusted": attempted_name != draft.previewed_name,
            "routine_id": draft.routine_id,
            "routine_revision": draft.routine_revision,
            "planned_exercises": copy.deepcopy(draft.planned_exercises or []),
        }

    def _validate(self, value: dict[str, Any], allowed: set[tuple[str, str]]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("workout must be an object")
        unknown = sorted(set(value) - self.TOP_FIELDS)
        if unknown:
            raise ValueError(f"workout contains unknown fields: {', '.join(unknown)}")
        if "name" in value and "title" in value:
            raise ValueError("workout must contain either name or title, not both")
        title = value.get("name", value.get("title"))
        description = value.get("description", "")
        sport_type = value.get("sport_type", "strength_training")
        exercises = value.get("exercises")
        routine_id = value.get("routine_id")
        routine_revision = value.get("routine_revision")
        routine_exercises = value.get("routine_exercises")
        if routine_id is not None:
            if not isinstance(routine_id, str) or not routine_id.strip() or len(routine_id) > 100:
                raise ValueError("workout.routine_id is invalid")
            if type(routine_revision) is not int or routine_revision < 1:
                raise ValueError("workout.routine_revision is required")
            routine_exercises = _copy_routine_exercises(routine_exercises)
        if not isinstance(title, str) or not title.strip() or len(title) > self.max_title:
            raise ValueError("workout.name is required and must not exceed the configured limit")
        if not isinstance(description, str) or len(description) > self.max_description:
            raise ValueError("workout.description exceeds the configured limit")
        if sport_type != "strength_training":
            raise ValueError("workout.sport_type must be strength_training")
        if not isinstance(exercises, list) or not exercises or len(exercises) > self.max_exercises:
            raise ValueError("workout.exercises must be a non-empty bounded list")
        total_steps = 0
        normalized = []
        for index, item in enumerate(exercises):
            path = f"workout.exercises[{index}]"
            if not isinstance(item, dict):
                raise ValueError(f"{path} must be an object")
            unknown = sorted(set(item) - self.EXERCISE_FIELDS)
            if unknown:
                raise ValueError(f"{path} contains unknown fields: {', '.join(unknown)}")
            required = {"name", "category", "exercise_name", "sets", "reps", "weight_kg"}
            missing = sorted(required - set(item))
            if missing:
                raise ValueError(f"{path} is missing required fields: {', '.join(missing)}")
            category, exercise_name = str(item["category"]), str(item["exercise_name"])
            if (category, exercise_name) not in allowed:
                raise ValueError(f"{path}.category/exercise_name is not in the current Garmin catalog")
            sets, reps = item["sets"], item["reps"]
            weight, rest = item["weight_kg"], item.get("rest_seconds", 90)
            if type(sets) is not int or not 1 <= sets <= self.max_steps:
                raise ValueError(f"{path}.sets is out of range")
            if type(reps) is not int or not 1 <= reps <= 1000:
                raise ValueError(f"{path}.reps is out of range")
            if not self._finite_number(weight) or not 0 <= float(weight) <= 10000:
                raise ValueError(f"{path}.weight_kg must be finite and in range")
            if type(rest) is not int or not 0 <= rest <= 86400:
                raise ValueError(f"{path}.rest_seconds is out of range")
            total_steps += sets
            app_name = str(item.get("app_exercise_name") or item["name"]).strip()
            app_id, app_name = canonicalize_mapped_exercise_identity(
                item.get("app_exercise_id"),
                app_name,
                exercise_name,
            )
            if not APP_EXERCISE_ID_PATTERN.fullmatch(app_id):
                raise ValueError(f"{path}.app_exercise_id must be a lowercase snake_case identifier")
            if not app_name or "\n" in app_name or "\r" in app_name:
                raise ValueError(f"{path}.app_exercise_name must be a single-line non-empty name")
            normalized.append({
                "name": app_name, "category": category,
                "app_exercise_id": app_id, "app_exercise_name": app_name,
                "exercise_name": exercise_name, "sets": sets, "reps": reps,
                "weight_kg": float(weight), "rest_seconds": rest,
                "bilateral": bool(item.get("bilateral", False)),
                "superset_group": item.get("superset_group") or None,
            })
        if total_steps > self.max_steps:
            raise ValueError("workout.exercises exceeds the configured total step limit")
        if routine_exercises:
            roles_by_id: dict[str, list[bool]] = {}
            for routine_exercise in routine_exercises:
                exercise_id = str(routine_exercise.get("app_exercise_id") or "")
                roles_by_id.setdefault(exercise_id, []).append(
                    bool(routine_exercise.get("optional", False))
                )
            for exercise in normalized:
                roles = roles_by_id.get(exercise["app_exercise_id"], [])
                exercise["optional"] = roles.pop(0) if roles else False
        return {
            "title": title.strip(), "description": description, "exercises": normalized,
            "routine_id": routine_id.strip() if isinstance(routine_id, str) else None,
            "routine_revision": routine_revision,
            "routine_exercises": routine_exercises,
        }

    @staticmethod
    def _finite_number(value: Any) -> bool:
        return type(value) in (int, float) and math.isfinite(float(value))

    def _cleanup(self, now: datetime) -> None:
        for draft in self._drafts.values():
            if draft.state == "ready" and draft.expires_at <= now:
                draft.state = "expired"

    @staticmethod
    def _preview(draft: Draft) -> dict[str, Any]:
        result = {
            "draft_id": draft.draft_id,
            "state": draft.state,
            "expires_at": draft.expires_at.isoformat(),
            "previewed_name": draft.previewed_name,
            "workout": copy.deepcopy(draft.payload),
        }
        if draft.routine_id and draft.routine_revision:
            result["routine"] = {"routine_id": draft.routine_id, "revision": draft.routine_revision}
            result["routine_difference"] = compare_routine_workouts(
                draft.routine_exercises or [], planned=draft.planned_exercises or [],
            )
        return result


def _copy_routine_exercises(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("workout routine reference is invalid")
    return copy.deepcopy(value)
