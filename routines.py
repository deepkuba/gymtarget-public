from __future__ import annotations

import copy
import json
import secrets
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from exercise_identity import APP_EXERCISE_ID_PATTERN, canonicalize_exercise_identity
from file_locking import atomic_write_json, file_lock


SCHEMA_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_exercises(exercises: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return stored routine rows with canonical English display names."""
    result = copy.deepcopy(exercises)
    for exercise in result:
        exercise_id, exercise_name = canonicalize_exercise_identity(
            exercise.get("app_exercise_id"),
            exercise.get("name"),
        )
        exercise["app_exercise_id"] = exercise_id
        exercise["name"] = exercise_name
    return result


def _normalize_exercises(exercises: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(exercises, list) or not exercises or len(exercises) > 50:
        raise ValueError("routine.exercises must be a non-empty bounded list")
    normalized = []
    for index, exercise in enumerate(exercises):
        if not isinstance(exercise, dict):
            raise ValueError(f"routine.exercises[{index}] must be an object")
        unknown = set(exercise) - {"name", "app_exercise_id", "sets", "superset_group", "optional"}
        if unknown:
            raise ValueError(f"routine.exercises[{index}] contains unknown fields: {', '.join(sorted(unknown))}")
        name = " ".join(str(exercise.get("name") or "").split())
        raw_exercise_id = str(exercise.get("app_exercise_id") or "").strip()
        if not raw_exercise_id:
            raise ValueError(f"routine.exercises[{index}].app_exercise_id is invalid")
        app_exercise_id, canonical_name = canonicalize_exercise_identity(
            raw_exercise_id,
            exercise.get("name"),
        )
        sets = exercise.get("sets")
        group = " ".join(str(exercise.get("superset_group") or "").split()) or None
        if not name or len(name) > 120:
            raise ValueError(f"routine.exercises[{index}].name is required")
        if not APP_EXERCISE_ID_PATTERN.fullmatch(app_exercise_id):
            raise ValueError(f"routine.exercises[{index}].app_exercise_id is invalid")
        if type(sets) is not int or not 1 <= sets <= 50:
            raise ValueError(f"routine.exercises[{index}].sets is out of range")
        if group and len(group) > 30:
            raise ValueError(f"routine.exercises[{index}].superset_group is too long")
        normalized.append({
            "name": canonical_name,
            "app_exercise_id": app_exercise_id,
            "sets": sets,
            "superset_group": group,
            "optional": bool(exercise.get("optional", False)),
        })
    return normalized


class RoutineStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_suffix(".lock")

    def list(self) -> list[dict[str, Any]]:
        payload = self._read()
        return [self._current(item) for item in payload["routines"]]

    def get(self, routine_id: str, *, revision: int | None = None) -> dict[str, Any]:
        routine = self._find(self._read(), routine_id)
        selected_revision = int(revision or routine["current_revision"])
        snapshot = next(
            (item for item in routine["revisions"] if item["revision"] == selected_revision),
            None,
        )
        if snapshot is None:
            raise ValueError("Routine revision not found")
        return {
            "routine_id": routine["routine_id"],
            "name": snapshot["name"],
            "revision": snapshot["revision"],
            "created_at": snapshot["created_at"],
            "exercises": _canonical_exercises(snapshot["exercises"]),
        }

    def create(self, name: str, exercises: list[dict[str, Any]]) -> dict[str, Any]:
        normalized_name = self._name(name)
        normalized_exercises = _normalize_exercises(exercises)
        with file_lock(self.lock_path):
            payload = self._read()
            if any(item["revisions"][-1]["name"].casefold() == normalized_name.casefold() for item in payload["routines"]):
                raise ValueError("Routine name already exists")
            routine_id = "routine_" + secrets.token_urlsafe(12).replace("-", "_")
            snapshot = {"revision": 1, "name": normalized_name, "created_at": _now(), "exercises": normalized_exercises}
            payload["routines"].append({"routine_id": routine_id, "current_revision": 1, "revisions": [snapshot]})
            self._write(payload)
        return self.get(routine_id)

    def update(self, routine_id: str, name: str, exercises: list[dict[str, Any]]) -> dict[str, Any]:
        normalized_name = self._name(name)
        normalized_exercises = _normalize_exercises(exercises)
        with file_lock(self.lock_path):
            payload = self._read()
            routine = self._find(payload, routine_id)
            if any(
                item["routine_id"] != routine_id
                and item["revisions"][-1]["name"].casefold() == normalized_name.casefold()
                for item in payload["routines"]
            ):
                raise ValueError("Routine name already exists")
            revision = int(routine["current_revision"]) + 1
            routine["revisions"].append({
                "revision": revision,
                "name": normalized_name,
                "created_at": _now(),
                "exercises": normalized_exercises,
            })
            routine["current_revision"] = revision
            self._write(payload)
        return self.get(routine_id)

    def record_plan(
        self,
        *,
        workout_id: str | int | None,
        workout_name: str,
        routine_id: str,
        routine_revision: int,
        exercises: list[dict[str, Any]],
    ) -> dict[str, Any]:
        self.get(routine_id, revision=routine_revision)
        plan = {
            "workout_id": None if workout_id is None else str(workout_id),
            "workout_name": str(workout_name),
            "routine_id": routine_id,
            "routine_revision": int(routine_revision),
            "created_at": _now(),
            "exercises": copy.deepcopy(exercises),
        }
        with file_lock(self.lock_path):
            payload = self._read()
            payload["planned_workouts"] = [
                item for item in payload["planned_workouts"]
                if not (
                    plan["workout_id"] and item.get("workout_id") == plan["workout_id"]
                )
            ]
            payload["planned_workouts"].append(plan)
            self._write(payload)
        return copy.deepcopy(plan)

    def find_plan(
        self,
        *,
        workout_id: str | int | None = None,
        workout_name: str | None = None,
    ) -> dict[str, Any] | None:
        plans = self._read()["planned_workouts"]
        if workout_id is not None:
            match = next((item for item in reversed(plans) if item.get("workout_id") == str(workout_id)), None)
        elif workout_name is not None:
            match = next((item for item in reversed(plans) if item.get("workout_name") == workout_name), None)
        else:
            match = None
        return copy.deepcopy(match)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": SCHEMA_VERSION, "routines": [], "planned_workouts": []}
        if self.path.is_symlink() or self.path.stat().st_size > 10_000_000:
            raise ValueError("Unsafe routine store")
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Unsupported routine store version")
        payload.setdefault("routines", [])
        payload.setdefault("planned_workouts", [])
        return payload

    def _write(self, payload: dict[str, Any]) -> None:
        atomic_write_json(self.path, payload)

    @staticmethod
    def _find(payload: dict[str, Any], routine_id: str) -> dict[str, Any]:
        match = next((item for item in payload["routines"] if item["routine_id"] == routine_id), None)
        if match is None:
            raise ValueError("Routine not found")
        return match

    @staticmethod
    def _current(routine: dict[str, Any]) -> dict[str, Any]:
        snapshot = routine["revisions"][-1]
        return {
            "routine_id": routine["routine_id"],
            "name": snapshot["name"],
            "revision": snapshot["revision"],
            "created_at": snapshot["created_at"],
            "exercises": _canonical_exercises(snapshot["exercises"]),
        }

    @staticmethod
    def _name(name: str) -> str:
        normalized = " ".join(str(name).split())
        if not normalized or len(normalized) > 80:
            raise ValueError("Routine name is required and must be at most 80 characters")
        return normalized


def _aggregate(exercises: list[dict[str, Any]], *, routine: bool = False) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "name": "", "required": 0, "optional": 0, "sets": 0,
            "role_aware": False,
        }
    )
    for exercise in exercises or []:
        set_role = str(exercise.get("set_role") or exercise.get("Set_Role") or "").lower()
        if set_role == "warmup":
            continue
        exercise_id = str(exercise.get("app_exercise_id") or "").strip()
        if not exercise_id:
            continue
        sets = int(exercise.get("sets", exercise.get("sets_count", 0)) or 0)
        result[exercise_id]["name"] = str(exercise.get("name") or exercise.get("exercise") or exercise_id)
        if routine:
            key = "optional" if exercise.get("optional") else "required"
            result[exercise_id][key] += sets
        else:
            result[exercise_id]["sets"] += sets
            if set_role in {"required", "optional"} or "optional" in exercise:
                result[exercise_id]["role_aware"] = True
                key = "optional" if set_role == "optional" or exercise.get("optional") else "required"
                result[exercise_id][key] += sets
    return result


def _sets_match(expected: dict[str, Any], observed: dict[str, Any]) -> bool:
    required = int(expected.get("required", 0))
    optional = int(expected.get("optional", 0))
    if observed.get("role_aware"):
        return (
            int(observed.get("required", 0)) == required
            and 0 <= int(observed.get("optional", 0)) <= optional
        )
    sets = int(observed.get("sets", 0))
    return required <= sets <= required + optional


def compare_routine_workouts(
    routine: list[dict[str, Any]],
    *,
    planned: list[dict[str, Any]] | None = None,
    realized: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    expected = _aggregate(routine, routine=True)
    plan = _aggregate(planned or [])
    actual = _aggregate(realized or [])
    rows = []
    matches = True
    for exercise_id in sorted(set(expected) | set(plan) | set(actual)):
        expected_row = expected.get(exercise_id, {})
        required = int(expected_row.get("required", 0))
        optional = int(expected_row.get("optional", 0))
        planned_sets = int(plan.get(exercise_id, {}).get("sets", 0))
        realized_sets = int(actual.get(exercise_id, {}).get("sets", 0))
        if planned is not None and not _sets_match(expected_row, plan.get(exercise_id, {})):
            matches = False
        if realized is not None and not _sets_match(expected_row, actual.get(exercise_id, {})):
            matches = False
        rows.append({
            "app_exercise_id": exercise_id,
            "name": expected_row.get("name") or plan.get(exercise_id, {}).get("name") or actual.get(exercise_id, {}).get("name") or exercise_id,
            "routine_required_sets": required,
            "routine_optional_sets": optional,
            "routine_sets": required + optional,
            "planned_sets": planned_sets if planned is not None else None,
            "realized_sets": realized_sets if realized is not None else None,
            "planned_required_sets": int(plan.get(exercise_id, {}).get("required", 0)) if planned is not None and plan.get(exercise_id, {}).get("role_aware") else None,
            "planned_optional_sets": int(plan.get(exercise_id, {}).get("optional", 0)) if planned is not None and plan.get(exercise_id, {}).get("role_aware") else None,
            "realized_required_sets": int(actual.get(exercise_id, {}).get("required", 0)) if realized is not None and actual.get(exercise_id, {}).get("role_aware") else None,
            "realized_optional_sets": int(actual.get(exercise_id, {}).get("optional", 0)) if realized is not None and actual.get(exercise_id, {}).get("role_aware") else None,
        })
    return {"matches_routine": matches, "exercises": rows}
