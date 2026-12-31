from __future__ import annotations

from functools import lru_cache
import re
from typing import Any

import pandas as pd
import requests
from exercise_identity import canonical_exercise_id, canonicalize_exercise_identity, exercise_metadata, parse_exercise_metadata
from workout_naming import resolve_workout_name


GARMIN_CONNECT_BASE_URL = "https://connect.garmin.com"
DEFAULT_WORKOUT_SETS = 4
DEFAULT_WORKOUT_REPS = 8
DEFAULT_REST_SECONDS = 120

SPORT_STRENGTH = {"sportTypeId": 5, "sportTypeKey": "strength_training", "displayOrder": 5}
NO_TARGET = {"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target", "displayOrder": 1}
UNIT_KG = {"unitId": 8, "unitKey": "kilogram", "factor": 1000.0}


class GarminWorkoutExportError(RuntimeError):
    pass


def _set_role(row: Any, app_exercise_id: str, app_exercise_name: str) -> str:
    explicit = str(row.get("set_role", row.get("Set_Role", "")) or "").strip().lower()
    if explicit in {"warmup", "required", "optional", "work"}:
        return explicit
    identity = f"{app_exercise_id} {app_exercise_name}".replace("-", " ").replace("_", " ").lower()
    if re.search(r"\bwarm\s*up\b", identity):
        return "warmup"
    return "optional" if _row_bool(row, ["optional", "Optional"]) else "required"


def _normalize_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.strip().lower())


def workout_export_name(value: str) -> str:
    cleaned = re.sub(r"^(?:target\b\s*:?\s*)+", "", value.strip(), flags=re.IGNORECASE)
    return cleaned or value.strip()


@lru_cache(maxsize=1)
def fetch_garmin_exercise_lookup() -> dict[str, dict[str, str]]:
    try:
        catalog = requests.get(
            f"{GARMIN_CONNECT_BASE_URL}/web-data/exercises/Exercises.json",
            timeout=20,
        ).json()["categories"]

        labels: dict[str, str] = {}
        text_data = requests.get(
            f"{GARMIN_CONNECT_BASE_URL}/web-translations/exercise_types/exercise_types.properties",
            timeout=20,
        ).text
        for line in text_data.splitlines():
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            labels[key.strip()] = value.strip()
    except Exception as exc:
        raise GarminWorkoutExportError(f"Unable to load Garmin exercise catalog: {exc}") from exc

    garmin_lookup: dict[str, dict[str, str]] = {}
    for cat_key, cat_data in catalog.items():
        for ex_name in cat_data.get("exercises", []):
            full_key = f"{cat_key}_{ex_name}"
            display_label = labels.get(full_key, ex_name).lower()
            garmin_lookup[display_label] = {"category": cat_key, "exerciseName": ex_name}
    return garmin_lookup


def resolve_garmin_identifiers(
    exercise_name: str,
    lookup: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    name_clean = _normalize_name(exercise_name)
    garmin_lookup = fetch_garmin_exercise_lookup() if lookup is None else lookup

    normalized_entries = [
        (_normalize_name(label), id_dict)
        for label, id_dict in garmin_lookup.items()
    ]
    for label, id_dict in normalized_entries:
        if name_clean == label:
            return id_dict

    partial_matches = [
        (abs(len(label) - len(name_clean)), -len(label), id_dict)
        for label, id_dict in normalized_entries
        if name_clean in label or label in name_clean
    ]
    if partial_matches:
        return min(partial_matches, key=lambda match: (match[0], match[1]))[2]

    return {
        "category": "UNKNOWN",
        "exerciseName": exercise_name.upper().replace(" ", "_"),
    }


def _row_int(row: Any, candidates: list[str], default: int) -> int:
    for column in candidates:
        value = row.get(column)
        if value is None or pd.isna(value):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return default


def _row_bool(row: Any, candidates: list[str], default: bool = False) -> bool:
    for column in candidates:
        value = row.get(column)
        if value is None or pd.isna(value):
            continue
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)
    return default


def _reps_from_performed_sets_log(value: Any) -> list[int]:
    if value is None or pd.isna(value):
        return []

    reps: list[int] = []
    for bracketed_values in re.findall(r"\[([^\]]+)\]", str(value)):
        for raw_rep in bracketed_values.split(","):
            try:
                reps.append(int(float(raw_rep.strip())))
            except (TypeError, ValueError):
                continue
    return reps


def _garmin_step_is_rest(step: dict[str, Any]) -> bool:
    step_type = step.get("stepType", {})
    return isinstance(step_type, dict) and step_type.get("stepTypeKey") == "rest"


def _garmin_step_label(step: dict[str, Any]) -> str:
    description = str(step.get("description") or "").strip()
    if description:
        label = re.split(r"\nGT_(?:ID|NAME)=", description, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        label = re.split(r"\s+-\s+\d+x", label, maxsplit=1)[0].strip()
        label = re.sub(r"\s+\((?:left|right)\)$", "", label, flags=re.IGNORECASE)
        if label:
            return label
    return str(step.get("exerciseName") or "Exercise").replace("_", " ").title()


def garmin_strength_workout_rows(workout: dict[str, Any]) -> list[dict[str, Any]]:
    sport_type = workout.get("sportType", {})
    sport_key = sport_type.get("sportTypeKey") if isinstance(sport_type, dict) else None
    sport_id = sport_type.get("sportTypeId") if isinstance(sport_type, dict) else None
    if sport_key != "strength_training" and sport_id != 5:
        raise GarminWorkoutExportError("Only Garmin strength workouts can be edited.")

    rows: list[dict[str, Any]] = []
    group_number = 0
    for segment in workout.get("workoutSegments", []):
        if not isinstance(segment, dict):
            continue
        for top_step in segment.get("workoutSteps", []):
            if not isinstance(top_step, dict):
                continue
            nested_steps = top_step.get("workoutSteps")
            if isinstance(nested_steps, list):
                sets_count = max(_row_int(top_step, ["numberOfIterations", "endConditionValue"], 1), 1)
                candidate_steps = [step for step in nested_steps if isinstance(step, dict)]
            else:
                sets_count = 1
                candidate_steps = [top_step]

            rest_seconds = next(
                (
                    max(_row_int(step, ["endConditionValue"], DEFAULT_REST_SECONDS), 1)
                    for step in candidate_steps
                    if _garmin_step_is_rest(step)
                ),
                DEFAULT_REST_SECONDS,
            )
            work_steps = [
                step
                for step in candidate_steps
                if not _garmin_step_is_rest(step) and (step.get("exerciseName") or step.get("category"))
            ]
            if not work_steps:
                continue

            group_number += 1
            group_id = f"garmin-group-{group_number}" if len(work_steps) > 1 else None
            for step in work_steps:
                identity = parse_exercise_metadata(step.get("description"))
                app_id, app_name = canonicalize_exercise_identity(
                    identity["app_exercise_id"],
                    identity["app_exercise_name"] or _garmin_step_label(step),
                )
                rows.append(
                    {
                        "exercise": app_name,
                        "app_exercise_id": app_id,
                        "app_exercise_name": app_name,
                        "target_weight": float(step.get("weightValue") or 0.0),
                        "reps": max(_row_int(step, ["endConditionValue"], DEFAULT_WORKOUT_REPS), 1),
                        "sets_count": sets_count,
                        "rest_seconds": rest_seconds,
                        "category": str(step.get("category") or "UNKNOWN"),
                        "exercise_name": str(step.get("exerciseName") or "UNKNOWN"),
                        "bilateral": False,
                        "superset_group": group_id,
                        "set_role": identity.get("set_role") or "work",
                        "optional": identity.get("set_role") == "optional",
                    }
                )
    if not rows:
        raise GarminWorkoutExportError("No editable strength exercise steps were found in this workout.")
    return rows


def make_exercise_step(
    order: int,
    description: str,
    category: str,
    exercise_name: str,
    target_weight: float,
    reps: int = 8,
) -> dict[str, Any]:
    return {
        "type": "ExecutableStepDTO",
        "stepOrder": order,
        "stepType": {"stepTypeId": 3, "stepTypeKey": "interval", "displayOrder": 3},
        "description": description,
        "endCondition": {
            "conditionTypeId": 10,
            "conditionTypeKey": "reps",
            "displayOrder": 10,
            "displayable": True,
        },
        "endConditionValue": float(reps),
        "targetType": NO_TARGET,
        "category": category,
        "exerciseName": exercise_name,
        "weightValue": float(target_weight),
        "weightUnit": UNIT_KG,
    }


def make_rest_step(order: int, duration_seconds: int = DEFAULT_REST_SECONDS) -> dict[str, Any]:
    return {
        "type": "ExecutableStepDTO",
        "stepOrder": order,
        "stepType": {"stepTypeId": 5, "stepTypeKey": "rest", "displayOrder": 5},
        "description": f"Rest {duration_seconds // 60}:{duration_seconds % 60:02d}",
        "endCondition": {
            "conditionTypeId": 2,
            "conditionTypeKey": "time",
            "displayOrder": 2,
            "displayable": True,
        },
        "endConditionValue": float(duration_seconds),
        "targetType": NO_TARGET,
    }


def make_repeat_group(
    order: int,
    work_step: dict[str, Any],
    sets_count: int = DEFAULT_WORKOUT_SETS,
    *,
    rest_seconds: int = DEFAULT_REST_SECONDS,
    additional_work_steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    workout_steps = [work_step]
    workout_steps.extend(additional_work_steps or [])
    workout_steps.append(make_rest_step(len(workout_steps) + 1, rest_seconds))
    return {
        "type": "RepeatGroupDTO",
        "stepOrder": order,
        "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
        "numberOfIterations": int(sets_count),
        "endCondition": {
            "conditionTypeId": 7,
            "conditionTypeKey": "iterations",
            "displayOrder": 7,
            "displayable": False,
        },
        "endConditionValue": float(sets_count),
        "smartRepeat": False,
        "workoutSteps": workout_steps,
    }


def build_workout_draft_rows(
    session_df: pd.DataFrame,
    *,
    lookup: dict[str, dict[str, str]] | None = None,
    mapping_overrides: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    if session_df.empty:
        return []

    lookup = fetch_garmin_exercise_lookup() if lookup is None else lookup
    normalized_overrides = {
        _normalize_name(exercise_name): mapping
        for exercise_name, mapping in (mapping_overrides or {}).items()
    }
    draft_rows: list[dict[str, Any]] = []

    for _, row in session_df.iterrows():
        exercise_name = str(row["Exercise"])
        target_weight = float(row.get("Suggested_Target_Weight", row.get("Max_Weight_Achieved", 0.0)))
        performed_reps = _reps_from_performed_sets_log(row.get("Performed_Sets_Log"))
        reps = _row_int(row, ["Target_Reps", "Reps"], performed_reps[0] if performed_reps else DEFAULT_WORKOUT_REPS)
        sets_count = _row_int(row, ["Target_Sets", "Sets", "Set_Count"], len(performed_reps) or DEFAULT_WORKOUT_SETS)
        rest_seconds = _row_int(row, ["Rest_Seconds"], DEFAULT_REST_SECONDS)
        g_meta = normalized_overrides.get(_normalize_name(exercise_name))
        if g_meta is None:
            g_meta = resolve_garmin_identifiers(exercise_name, lookup)

        draft_rows.append(
            {
                "exercise": exercise_name,
                "app_exercise_id": str(row.get("App_Exercise_ID") or canonical_exercise_id(exercise_name)),
                "app_exercise_name": str(row.get("App_Exercise_Name") or exercise_name),
                "target_weight": target_weight,
                "reps": reps,
                "sets_count": sets_count,
                "rest_seconds": rest_seconds,
                "category": g_meta["category"],
                "exercise_name": g_meta["exerciseName"],
                "bilateral": _row_bool(row, ["Bilateral", "bilateral"]),
                "superset_group": None
                if pd.isna(row.get("Superset_Group"))
                else str(row.get("Superset_Group")),
            }
        )

    return draft_rows


def build_strength_workout_payload_from_rows(
    workout_name: str,
    workout_rows: list[dict[str, Any]],
    *,
    lookup: dict[str, dict[str, str]] | None = None,
    routine_id: str | None = None,
    routine_revision: int | None = None,
) -> dict[str, Any]:
    if not workout_rows:
        raise GarminWorkoutExportError("No workout rows available for export.")

    lookup = fetch_garmin_exercise_lookup() if lookup is None else lookup
    workout_name_label = workout_export_name(workout_name)
    workout_steps: list[dict[str, Any]] = []
    description_lines: list[str] = []

    row_groups: list[list[dict[str, Any]]] = []
    grouped_rows: dict[str, list[dict[str, Any]]] = {}
    for row in workout_rows:
        raw_group = row.get("superset_group", row.get("Superset_Group"))
        group_id = "" if raw_group is None or pd.isna(raw_group) else str(raw_group).strip()
        if not group_id:
            row_groups.append([row])
        elif group_id in grouped_rows:
            grouped_rows[group_id].append(row)
        else:
            grouped_rows[group_id] = [row]
            row_groups.append(grouped_rows[group_id])

    step_idx = 1
    for row_group in row_groups:
        group_work_steps: list[dict[str, Any]] = []
        sets_count = max(int(row.get("sets_count", DEFAULT_WORKOUT_SETS)) for row in row_group)
        rest_seconds = max(int(row.get("rest_seconds", DEFAULT_REST_SECONDS)) for row in row_group)
        for row in row_group:
            raw_exercise_name = str(row.get("exercise", "")).strip()
            if not raw_exercise_name:
                continue
            app_id, app_name = canonicalize_exercise_identity(
                row.get("app_exercise_id"),
                row.get("app_exercise_name") or raw_exercise_name,
            )
            ex_name = app_name
            set_role = _set_role(row, app_id, app_name)

            target_w = float(row.get("target_weight", 0.0))
            reps = int(row.get("reps", DEFAULT_WORKOUT_REPS))
            bilateral = _row_bool(row, ["bilateral", "Bilateral"])
            mapped_category = str(row.get("category") or "").strip()
            mapped_exercise_name = str(row.get("exercise_name") or row.get("exerciseName") or "").strip()
            g_meta = (
                {"category": mapped_category, "exerciseName": mapped_exercise_name}
                if mapped_category and mapped_exercise_name
                else resolve_garmin_identifiers(ex_name, lookup)
            )
            desc = f"{ex_name} - {sets_count}x{reps} at {target_w:g}kg"
            description_lines.append(desc)

            side_labels = ["left", "right"] if bilateral else [None]
            for side_label in side_labels:
                work_description = desc if side_label is None else f"{ex_name} ({side_label}) - {sets_count}x{reps} at {target_w:g}kg"
                work_description += "\n" + exercise_metadata(app_id, app_name)
                work_description += f"\nGT_SET_ROLE={set_role.upper()}"
                if routine_id and routine_revision:
                    work_description += f"\nGT_ROUTINE_ID={routine_id}\nGT_ROUTINE_REVISION={routine_revision}"
                group_work_steps.append(
                    make_exercise_step(
                        len(group_work_steps) + 1,
                        work_description,
                        g_meta["category"],
                        g_meta["exerciseName"],
                        target_w,
                        reps=reps,
                    )
                )

        if not group_work_steps:
            continue
        repeat_group = make_repeat_group(
            step_idx,
            group_work_steps[0],
            sets_count=sets_count,
            rest_seconds=rest_seconds,
            additional_work_steps=group_work_steps[1:],
        )
        workout_steps.append(repeat_group)
        step_idx += 1

    if not workout_steps:
        raise GarminWorkoutExportError("No valid workout rows were provided.")

    routine_metadata = (
        f"\nGT_ROUTINE_ID={routine_id}\nGT_ROUTINE_REVISION={routine_revision}"
        if routine_id and routine_revision else ""
    )
    return {
        "workoutName": workout_name_label,
        "description": " | ".join(description_lines) + " (Generated from web app targets)" + routine_metadata,
        "sportType": SPORT_STRENGTH,
        "workoutSegments": [
            {
                "segmentOrder": 1,
                "sportType": SPORT_STRENGTH,
                "workoutSteps": workout_steps,
            }
        ],
    }


def build_strength_workout_payload(
    session_df: pd.DataFrame,
    workout_name: str,
    *,
    lookup: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    if session_df.empty:
        raise GarminWorkoutExportError("No workout rows available for export.")

    workout_rows = build_workout_draft_rows(session_df, lookup=lookup)
    return build_strength_workout_payload_from_rows(workout_name, workout_rows, lookup=lookup)


def upload_strength_workout(
    client: Any,
    report_df: pd.DataFrame,
    workout_name: str,
    *,
    lookup: dict[str, dict[str, str]] | None = None,
    mapping_overrides: dict[str, dict[str, str]] | None = None,
    routine_id: str | None = None,
    routine_revision: int | None = None,
) -> dict[str, Any]:
    df_w = report_df[report_df["Workout_Name"] == workout_name]
    if df_w.empty:
        raise GarminWorkoutExportError(f"No rows found for workout '{workout_name}'.")

    latest_date = df_w["Date"].max()
    df_session = df_w[df_w["Date"] == latest_date]
    workout_rows = build_workout_draft_rows(
        df_session,
        lookup=lookup,
        mapping_overrides=mapping_overrides,
    )
    payload = build_strength_workout_payload_from_rows(
        workout_name, workout_rows, lookup=lookup,
        routine_id=routine_id, routine_revision=routine_revision,
    )

    from garmin_service import list_garmin_workouts
    existing_workouts = list_garmin_workouts(client)
    payload["workoutName"] = resolve_workout_name(
        payload["workoutName"],
        {str(workout.get("workoutName", "")) for workout in existing_workouts},
    )

    if not hasattr(client, "upload_workout"):
        raise GarminWorkoutExportError("Connected Garmin client does not support workout uploads.")

    created = client.upload_workout(payload)
    if not isinstance(created, dict):
        raise GarminWorkoutExportError("Garmin workout upload returned an unexpected response.")

    return {
        "workoutId": created.get("workoutId"),
        "workoutName": payload["workoutName"],
        "status": "uploaded",
        "payload": payload,
    }


def upload_strength_workout_from_rows(
    client: Any,
    workout_name: str,
    workout_rows: list[dict[str, Any]],
    *,
    lookup: dict[str, dict[str, str]] | None = None,
    routine_id: str | None = None,
    routine_revision: int | None = None,
) -> dict[str, Any]:
    payload = build_strength_workout_payload_from_rows(
        workout_name, workout_rows, lookup=lookup,
        routine_id=routine_id, routine_revision=routine_revision,
    )

    from garmin_service import list_garmin_workouts
    existing_workouts = list_garmin_workouts(client)
    payload["workoutName"] = resolve_workout_name(
        payload["workoutName"],
        {str(workout.get("workoutName", "")) for workout in existing_workouts},
    )

    if not hasattr(client, "upload_workout"):
        raise GarminWorkoutExportError("Connected Garmin client does not support workout uploads.")

    created = client.upload_workout(payload)
    if not isinstance(created, dict):
        raise GarminWorkoutExportError("Garmin workout upload returned an unexpected response.")

    return {
        "workoutId": created.get("workoutId"),
        "workoutName": payload["workoutName"],
        "status": "uploaded",
        "payload": payload,
    }
