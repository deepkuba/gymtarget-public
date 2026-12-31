from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Iterable

import pandas as pd
from exercise_identity import canonical_exercise_name, canonicalize_exercise_identity


DATA_DIR = Path(os.environ.get("GYM_DATA_DIR", "."))
DATA_DIR.mkdir(parents=True, exist_ok=True)

RAW_HISTORY_CSV = DATA_DIR / "garmin_strength_history.csv"
TARGET_CACHE_CSV = DATA_DIR / "suggested_progression.csv"
PROGRESSION_SETTINGS_JSON = DATA_DIR / "progression_settings.json"
DEFAULT_PROGRESS_INCREMENT_KG = 2.5
DEFAULT_COMPLETION_TARGET_SETS = 4
DEFAULT_COMPLETION_TARGET_REPS = 12

SYNONYM_GROUPS = [
    ["Bench Press", "Barbell Bench Press", "Flat Bench Press"],
    ["Squat", "Box Squat", "Barbell Back Squat"],
    ["Deadlift", "Conventional Deadlift"],
]

REQUIRED_HISTORY_COLUMNS = {
    "Date",
    "Activity_ID",
    "Workout_Name",
    "Exercise",
    "Set_Index",
    "Reps",
    "Weight_kg",
}


def _normalize_exercise_name(name: object) -> str:
    return canonical_exercise_name(name)


def _normalize_muscle_names(value: object) -> list[str]:
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    muscles: list[str] = []
    for raw_muscle in values:
        muscle = " ".join(str(raw_muscle).split()).title()[:60]
        if muscle and muscle not in muscles:
            muscles.append(muscle)
    return muscles[:12]


def _read_progression_settings_payload(path: str | Path = PROGRESSION_SETTINGS_JSON) -> dict[str, object]:
    settings_path = Path(path)
    if not settings_path.exists() or settings_path.stat().st_size == 0:
        return {}

    with settings_path.open("r", encoding="utf-8") as handle:
        raw_settings = json.load(handle)

    if not isinstance(raw_settings, dict):
        return {}
    return raw_settings


def load_progression_settings(path: str | Path = PROGRESSION_SETTINGS_JSON) -> dict[str, float]:
    raw_settings = _read_progression_settings_payload(path)

    raw_increments = raw_settings.get("increments_kg", raw_settings)
    if not isinstance(raw_increments, dict):
        return {}

    increments: dict[str, float] = {}
    for exercise_name, increment in raw_increments.items():
        try:
            increment_value = float(increment)
        except (TypeError, ValueError):
            continue
        if increment_value < 0:
            continue
        increments[_normalize_exercise_name(exercise_name)] = increment_value
    return increments


def load_completion_targets(path: str | Path = PROGRESSION_SETTINGS_JSON) -> dict[str, dict[str, int]]:
    raw_settings = _read_progression_settings_payload(path)
    raw_targets = raw_settings.get("completion_targets", raw_settings.get("targets", {}))
    if not isinstance(raw_targets, dict):
        return {}

    targets: dict[str, dict[str, int]] = {}
    for exercise_name, raw_target in raw_targets.items():
        if not isinstance(raw_target, dict):
            continue
        try:
            sets = int(raw_target.get("sets", raw_target.get("target_sets")))
            reps = int(raw_target.get("reps", raw_target.get("target_reps")))
        except (TypeError, ValueError):
            continue
        if sets < 1 or reps < 1:
            continue
        targets[_normalize_exercise_name(exercise_name)] = {"sets": sets, "reps": reps}
    return targets


def load_bilateral_exercises(path: str | Path = PROGRESSION_SETTINGS_JSON) -> set[str]:
    raw_settings = _read_progression_settings_payload(path)
    raw_exercises = raw_settings.get("bilateral_exercises", [])
    if not isinstance(raw_exercises, list):
        return set()
    return {
        _normalize_exercise_name(exercise_name)
        for exercise_name in raw_exercises
        if isinstance(exercise_name, str) and exercise_name.strip()
    }


def load_muscle_group_mappings(
    path: str | Path = PROGRESSION_SETTINGS_JSON,
) -> dict[str, dict[str, object]]:
    raw_settings = _read_progression_settings_payload(path)
    raw_mappings = raw_settings.get("muscle_groups", {})
    if not isinstance(raw_mappings, dict):
        return {}

    mappings: dict[str, dict[str, object]] = {}
    for exercise_name, raw_mapping in raw_mappings.items():
        if not isinstance(raw_mapping, dict):
            continue
        primary = _normalize_muscle_names(raw_mapping.get("primary"))
        raw_secondary = raw_mapping.get("secondary", [])
        if not primary or not isinstance(raw_secondary, list):
            continue
        secondary = [
            muscle
            for muscle in _normalize_muscle_names(raw_secondary)
            if muscle not in primary
        ]
        mappings[_normalize_exercise_name(exercise_name)] = {
            "primary": primary,
            "secondary": secondary,
            "labels": _normalize_muscle_names(raw_mapping.get("labels", [])),
        }
    return mappings


def load_garmin_exercise_mappings(
    path: str | Path = PROGRESSION_SETTINGS_JSON,
) -> dict[str, dict[str, str]]:
    raw_settings = _read_progression_settings_payload(path)
    raw_mappings = raw_settings.get("garmin_exercise_mappings", {})
    if not isinstance(raw_mappings, dict):
        return {}

    mappings: dict[str, dict[str, str]] = {}
    mapping_id = re.compile(r"[A-Z0-9_]{1,100}\Z")
    for exercise_name, raw_mapping in raw_mappings.items():
        if not isinstance(raw_mapping, dict):
            continue
        category = str(raw_mapping.get("category") or "").strip()
        garmin_name = str(
            raw_mapping.get("exerciseName") or raw_mapping.get("exercise_name") or ""
        ).strip()
        if not mapping_id.fullmatch(category) or not mapping_id.fullmatch(garmin_name):
            continue
        mappings[_normalize_exercise_name(exercise_name)] = {
            "category": category,
            "exerciseName": garmin_name,
        }
    return mappings


def save_garmin_exercise_mappings(
    mappings: dict[str, dict[str, str]],
    path: str | Path = PROGRESSION_SETTINGS_JSON,
) -> None:
    settings_path = Path(path)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    payload = _read_progression_settings_payload(settings_path)
    payload["garmin_exercise_mappings"] = {
        _normalize_exercise_name(exercise_name): {
            "category": str(mapping["category"]),
            "exerciseName": str(mapping.get("exerciseName") or mapping["exercise_name"]),
        }
        for exercise_name, mapping in sorted(mappings.items())
    }
    with settings_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def save_progression_settings(
    increments_kg: dict[str, float],
    completion_targets: dict[str, dict[str, int]] | str | Path | None = None,
    path: str | Path = PROGRESSION_SETTINGS_JSON,
    *,
    bilateral_exercises: Iterable[str] | None = None,
    muscle_group_mappings: dict[str, dict[str, object]] | None = None,
) -> None:
    if isinstance(completion_targets, (str, Path)):
        path = completion_targets
        completion_targets = None

    settings_path = Path(path)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    existing_payload = _read_progression_settings_payload(settings_path)
    payload = {
        "increments_kg": {
            _normalize_exercise_name(exercise_name): float(increment)
            for exercise_name, increment in sorted(increments_kg.items())
        }
    }
    if isinstance(existing_payload.get("garmin_exercise_mappings"), dict):
        payload["garmin_exercise_mappings"] = existing_payload["garmin_exercise_mappings"]
    mappings_to_save = (
        muscle_group_mappings
        if muscle_group_mappings is not None
        else load_muscle_group_mappings(settings_path)
    )
    normalized_mappings: dict[str, dict[str, object]] = {}
    for exercise_name, mapping in mappings_to_save.items():
        primary = _normalize_muscle_names(mapping.get("primary"))
        if not primary:
            continue
        secondary = [
            muscle
            for muscle in _normalize_muscle_names(mapping.get("secondary"))
            if muscle not in primary
        ]
        normalized_mappings[_normalize_exercise_name(exercise_name)] = {
            "primary": primary,
            "secondary": secondary,
            "labels": _normalize_muscle_names(mapping.get("labels")),
        }
    if normalized_mappings:
        payload["muscle_groups"] = normalized_mappings
    if completion_targets:
        payload["completion_targets"] = {
            _normalize_exercise_name(exercise_name): {
                "sets": int(target["sets"]),
                "reps": int(target["reps"]),
            }
            for exercise_name, target in sorted(completion_targets.items())
        }
    normalized_bilateral = sorted(
        {
            _normalize_exercise_name(exercise_name)
            for exercise_name in (bilateral_exercises or [])
            if str(exercise_name).strip()
        }
    )
    if normalized_bilateral:
        payload["bilateral_exercises"] = normalized_bilateral
    with settings_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def build_synonym_map(groups: list[list[str]] | None = None) -> dict[str, str]:
    groups = groups or SYNONYM_GROUPS
    synonym_map: dict[str, str] = {}
    for group in groups:
        primary_name = group[0].title()
        for alias in group:
            synonym_map[alias.replace("_", " ").title()] = primary_name
    return synonym_map


def _canonicalize_exercise_columns(frame: pd.DataFrame) -> pd.DataFrame:
    if "App_Exercise_Name" in frame.columns:
        app_names = frame["App_Exercise_Name"].fillna("").astype(str).str.strip()
        if "Exercise" in frame.columns:
            app_names = app_names.where(app_names.ne(""), frame["Exercise"])
    elif "Exercise" in frame.columns:
        app_names = frame["Exercise"].fillna("").astype(str).str.strip()
    else:
        return frame
    app_ids = (
        frame["App_Exercise_ID"].fillna("").astype(str).str.strip()
        if "App_Exercise_ID" in frame.columns
        else pd.Series("", index=frame.index, dtype=str)
    )
    identities = [
        canonicalize_exercise_identity(app_id, app_name)
        for app_id, app_name in zip(app_ids, app_names)
    ]
    frame["App_Exercise_ID"] = [identity[0] for identity in identities]
    frame["App_Exercise_Name"] = [identity[1] for identity in identities]
    if "Exercise" in frame.columns:
        frame["Exercise"] = frame["App_Exercise_Name"]
    return frame


def normalize_history_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED_HISTORY_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")

    normalized = df.copy()
    normalized["Date"] = pd.to_datetime(normalized["Date"], errors="coerce")
    normalized = normalized.dropna(subset=["Date"])

    if "Workout_Start_Time" in normalized.columns:
        normalized["Workout_Start_Time"] = pd.to_datetime(
            normalized["Workout_Start_Time"],
            errors="coerce",
        )
        normalized["Workout_Start_Time"] = normalized["Workout_Start_Time"].fillna(normalized["Date"])
    else:
        normalized["Workout_Start_Time"] = normalized["Date"]

    normalized["Exercise"] = (
        normalized["Exercise"]
        .astype(str)
        .str.replace("_", " ", regex=False)
        .str.title()
    )
    normalized = _canonicalize_exercise_columns(normalized)
    for column in ("Garmin_Category", "Garmin_Exercise_Name"):
        if column not in normalized.columns:
            normalized[column] = ""
        normalized[column] = normalized[column].fillna("").astype(str)
    for column in ("Routine_ID", "Routine_Revision"):
        if column not in normalized.columns:
            normalized[column] = ""
        normalized[column] = normalized[column].fillna("").astype(str)
    if "Set_Role" not in normalized.columns:
        normalized["Set_Role"] = "work"
    else:
        normalized["Set_Role"] = normalized["Set_Role"].fillna("work").astype(str).str.lower()
        normalized.loc[
            ~normalized["Set_Role"].isin({"warmup", "required", "optional", "work"}),
            "Set_Role",
        ] = "work"

    normalized["Reps"] = pd.to_numeric(normalized["Reps"], errors="coerce").fillna(0).astype(int)
    normalized["Weight_kg"] = pd.to_numeric(normalized["Weight_kg"], errors="coerce").fillna(0.0).astype(float)
    normalized["Set_Index"] = pd.to_numeric(normalized["Set_Index"], errors="coerce").fillna(0).astype(int)
    if "Exercise_Order" in normalized.columns:
        normalized["Exercise_Order"] = (
            pd.to_numeric(normalized["Exercise_Order"], errors="coerce")
            .fillna(normalized["Set_Index"])
            .astype(int)
        )
    else:
        normalized["Exercise_Order"] = normalized["Set_Index"]

    return normalized


def load_history_csv(path: str | Path) -> pd.DataFrame:
    return normalize_history_dataframe(pd.read_csv(path))


def _infer_superset_groups(session_df: pd.DataFrame) -> dict[str, str]:
    identity_column = "App_Exercise_ID" if "App_Exercise_ID" in session_df.columns else "Exercise"
    raw_sequence = (
        session_df.sort_values("Set_Index", kind="stable")[identity_column].astype(str).tolist()
    )
    exercise_sequence = [
        exercise_name
        for position, exercise_name in enumerate(raw_sequence)
        if position == 0 or exercise_name != raw_sequence[position - 1]
    ]
    groups: dict[str, str] = {}
    group_number = 1
    index = 0
    while index + 3 < len(exercise_sequence):
        first, second = exercise_sequence[index : index + 2]
        if first == second or first in groups or second in groups:
            index += 1
            continue

        end = index
        while end < len(exercise_sequence):
            expected = first if (end - index) % 2 == 0 else second
            if exercise_sequence[end] != expected:
                break
            end += 1

        if end - index >= 4:
            group_id = f"superset-{group_number}"
            groups[first] = group_id
            groups[second] = group_id
            group_number += 1
            index = end
        else:
            index += 1

    return groups


def compute_progression_targets(
    history_df: pd.DataFrame,
    existing_activity_ids: Iterable[object] | None = None,
    progression_increments_kg: dict[str, float] | None = None,
    completion_targets: dict[str, dict[str, int]] | None = None,
    bilateral_exercises: Iterable[str] | None = None,
) -> pd.DataFrame:
    normalized = normalize_history_dataframe(history_df)
    normalized = normalized[normalized["Set_Role"] != "warmup"]
    existing_ids = set(existing_activity_ids or [])
    progression_increments_kg = {
        _normalize_exercise_name(exercise_name): float(increment)
        for exercise_name, increment in (progression_increments_kg or {}).items()
    }
    normalized_completion_targets: dict[str, dict[str, int]] = {}
    for exercise_name, target in (completion_targets or {}).items():
        if not isinstance(target, dict):
            continue
        try:
            target_sets = int(target.get("sets", 0))
            target_reps = int(target.get("reps", 0))
        except (TypeError, ValueError):
            continue
        if target_sets > 0 and target_reps > 0:
            normalized_completion_targets[_normalize_exercise_name(exercise_name)] = {
                "sets": target_sets,
                "reps": target_reps,
            }
    completion_targets = normalized_completion_targets
    bilateral_exercises = {
        _normalize_exercise_name(exercise_name)
        for exercise_name in (bilateral_exercises or [])
    }

    if existing_ids:
        normalized = normalized[~normalized["Activity_ID"].isin(existing_ids)]

    if normalized.empty:
        return pd.DataFrame(
            columns=[
                "Activity_ID",
                "Date",
                "Workout_Start_Time",
                "Workout_Name",
                "Routine_ID",
                "Routine_Revision",
                "Exercise",
                "Exercise_Order",
                "Max_Weight_Achieved",
                "Suggested_Target_Weight",
                "Completion_Target_Sets",
                "Completion_Target_Reps",
                "Target_Reps",
                "Target_Sets",
                "Bilateral",
                "Superset_Group",
                "Action_Plan",
                "Performed_Sets_Log",
                "Performed_Set_Count",
                "Performed_Required_Set_Count",
                "Performed_Optional_Set_Count",
                "Performed_Unclassified_Set_Count",
            ]
        )

    processed_records: list[dict[str, object]] = []

    for activity_id, session_df in normalized.groupby("Activity_ID", sort=False):
        session_date = session_df["Date"].dt.date.iloc[0]
        session_start_time = session_df["Workout_Start_Time"].iloc[0]
        workout_name = session_df["Workout_Name"].iloc[0]
        superset_groups = _infer_superset_groups(session_df)

        ordered_session_df = session_df.sort_values(["Exercise_Order", "Set_Index"], kind="stable")
        for app_exercise_id, ex_df in ordered_session_df.groupby("App_Exercise_ID", sort=False):
            exercise_name = str(ex_df["App_Exercise_Name"].iloc[0])
            max_weight = float(ex_df["Weight_kg"].max())
            exercise_order = int(ex_df["Exercise_Order"].min())
            target = completion_targets.get(
                exercise_name,
                {
                    "sets": DEFAULT_COMPLETION_TARGET_SETS,
                    "reps": DEFAULT_COMPLETION_TARGET_REPS,
                },
            )
            target_sets = int(target["sets"])
            target_reps = int(target["reps"])
            is_bilateral = exercise_name in bilateral_exercises
            top_weight_sets = ex_df[(ex_df["Weight_kg"] == max_weight) & (ex_df["Reps"] >= target_reps)]
            sets_passed = len(top_weight_sets)
            if is_bilateral:
                ordered_sets = ex_df.sort_values("Set_Index", kind="stable")
                qualifying_sides = (
                    (ordered_sets["Weight_kg"] == max_weight)
                    & (ordered_sets["Reps"] >= target_reps)
                ).tolist()
                completed_sets = sum(
                    all(qualifying_sides[index : index + 2])
                    for index in range(0, len(qualifying_sides) - 1, 2)
                )
            else:
                completed_sets = sets_passed
            increment_kg = progression_increments_kg.get(exercise_name, DEFAULT_PROGRESS_INCREMENT_KG)

            if completed_sets >= target_sets:
                suggested_weight = round(max_weight + increment_kg, 2)
                action_status = f"Increase (+{increment_kg:g}kg) -> Target {suggested_weight:g}kg"
            else:
                suggested_weight = max_weight
                set_label = "bilateral sets" if is_bilateral else "sets"
                action_status = f"Hold weight ({completed_sets}/{target_sets} {set_label} completed at {target_reps}+ reps)"

            set_summaries = (
                ex_df.groupby("Weight_kg")["Reps"]
                .apply(lambda x: ", ".join(map(str, x)))
                .reset_index()
            )
            original_reps = int(ex_df.sort_values("Set_Index", kind="stable")["Reps"].iloc[0])
            original_sets = target_sets if is_bilateral else int(len(ex_df))
            log_string = " | ".join(
                [f"{row['Weight_kg']}kg x [{row['Reps']}]" for _, row in set_summaries.iterrows()]
            )

            processed_records.append(
                {
                    "Activity_ID": activity_id,
                    "Date": session_date,
                    "Workout_Start_Time": session_start_time,
                    "Workout_Name": workout_name,
                    "Routine_ID": str(ex_df["Routine_ID"].iloc[0]),
                    "Routine_Revision": str(ex_df["Routine_Revision"].iloc[0]),
                    "Exercise": exercise_name,
                    "App_Exercise_ID": app_exercise_id,
                    "App_Exercise_Name": exercise_name,
                    "Garmin_Category": str(ex_df["Garmin_Category"].iloc[0]),
                    "Garmin_Exercise_Name": str(ex_df["Garmin_Exercise_Name"].iloc[0]),
                    "Exercise_Order": exercise_order,
                    "Max_Weight_Achieved": max_weight,
                    "Suggested_Target_Weight": suggested_weight,
                    "Completion_Target_Sets": target_sets,
                    "Completion_Target_Reps": target_reps,
                    "Target_Reps": original_reps,
                    "Target_Sets": original_sets,
                    "Bilateral": is_bilateral,
                    "Superset_Group": superset_groups.get(str(app_exercise_id)),
                    "Action_Plan": action_status,
                    "Performed_Sets_Log": log_string,
                    "Performed_Set_Count": int(len(ex_df)),
                    "Performed_Required_Set_Count": int((ex_df["Set_Role"] == "required").sum()),
                    "Performed_Optional_Set_Count": int((ex_df["Set_Role"] == "optional").sum()),
                    "Performed_Unclassified_Set_Count": int((ex_df["Set_Role"] == "work").sum()),
                }
            )

    report_df = pd.DataFrame(processed_records)
    report_df["Date"] = pd.to_datetime(report_df["Date"], errors="coerce")
    report_df["Workout_Start_Time"] = pd.to_datetime(report_df["Workout_Start_Time"], errors="coerce")
    report_df = report_df.sort_values(
        by=["Workout_Start_Time", "Date", "Activity_ID", "Exercise_Order"],
        ascending=[False, False, False, True],
    )
    return report_df.reset_index(drop=True)


def load_progression_cache(path: str | Path) -> pd.DataFrame:
    cache_path = Path(path)
    if not cache_path.exists() or cache_path.stat().st_size == 0:
        return pd.DataFrame()
    df = pd.read_csv(cache_path)
    if "Date" in df.columns:
        df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    if "Workout_Start_Time" in df.columns:
        df["Workout_Start_Time"] = pd.to_datetime(df["Workout_Start_Time"], errors="coerce")
        if "Date" in df.columns:
            df["Workout_Start_Time"] = df["Workout_Start_Time"].fillna(df["Date"])
    return _canonicalize_exercise_columns(df)


def save_progression_cache(report_df: pd.DataFrame, path: str | Path) -> None:
    cache_path = Path(path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    report_df.to_csv(cache_path, index=False)
