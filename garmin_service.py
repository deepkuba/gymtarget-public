from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from analysis_core import RAW_HISTORY_CSV
from exercise_identity import (
    canonical_exercise_id,
    metadata_from_mapping,
    resolve_exercise_identity,
    routine_garmin_identity_compatible,
)


APP_STATE_DIR = Path(os.environ.get("GYM_APP_STATE_DIR", str(Path.home() / ".gym_progress_analyzer")))
TOKEN_DIR = APP_STATE_DIR / "garminconnect_tokens"


class GarminLoginError(RuntimeError):
    pass


class GarminMfaRequired(RuntimeError):
    pass


RoutineLookup = Callable[[str, int], dict[str, Any] | None]


def _normalized_workout_name(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _set_step_index(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _inferred_set_role(metadata: dict[str, str]) -> str:
    explicit = str(metadata.get("set_role") or "").strip().lower()
    if explicit in {"warmup", "required", "optional", "work"}:
        return explicit
    identity = " ".join(
        [
            str(metadata.get("app_exercise_id") or ""),
            str(metadata.get("app_exercise_name") or ""),
        ]
    ).replace("-", " ").replace("_", " ").lower()
    return "warmup" if re.search(r"\bwarm\s*up\b", identity) else "work"


def _planned_step_metadata(workout: dict[str, Any]) -> dict[int, dict[str, str]]:
    """Map Garmin's zero-based activity step index to authored step metadata."""
    result: dict[int, dict[str, str]] = {}
    for segment in workout.get("workoutSegments", []):
        if not isinstance(segment, dict):
            continue
        for top_step in segment.get("workoutSteps", []):
            if not isinstance(top_step, dict):
                continue
            step_order = _set_step_index(top_step.get("stepOrder"))
            if step_order is None or step_order < 1:
                continue
            nested = top_step.get("workoutSteps")
            candidates = nested if isinstance(nested, list) else [top_step]
            work_steps = [
                step
                for step in candidates
                if isinstance(step, dict)
                and (step.get("exerciseName") or step.get("category"))
                and (step.get("stepType") or {}).get("stepTypeKey") != "rest"
            ]
            if not work_steps:
                continue
            parsed = [metadata_from_mapping(step) for step in work_steps]
            roles = {_inferred_set_role(item) for item in parsed}
            entry: dict[str, str] = {
                "set_role": next(iter(roles)) if len(roles) == 1 else "work",
            }
            # A top-level index cannot identify one member of a superset. Only
            # carry identity metadata when the mapping is unambiguous.
            if len(parsed) == 1:
                entry.update(parsed[0])
                entry["set_role"] = _inferred_set_role(parsed[0])
            result[step_order - 1] = entry
    return result


def _refine_planned_roles_from_routine(
    step_metadata: dict[int, dict[str, str]],
    routine_lookup: RoutineLookup | None,
    routine_reference: tuple[str, int] | None = None,
) -> dict[int, dict[str, str]]:
    if not step_metadata or routine_lookup is None:
        return step_metadata
    references = {
        (str(item.get("routine_id") or ""), revision)
        for item in step_metadata.values()
        if item.get("routine_id")
        and (revision := _whole_positive_number(item.get("routine_revision"))) is not None
    }
    if not references and routine_reference is not None:
        references.add(routine_reference)
    if len(references) != 1:
        return step_metadata
    routine_id, routine_revision = next(iter(references))
    try:
        routine = routine_lookup(routine_id, routine_revision)
    except (KeyError, TypeError, ValueError):
        return step_metadata
    if not routine:
        return step_metadata
    roles_by_id: dict[str, list[str]] = {}
    for exercise in routine.get("exercises", []):
        exercise_id = str(exercise.get("app_exercise_id") or "")
        roles_by_id.setdefault(exercise_id, []).append(
            "optional" if exercise.get("optional") else "required"
        )
    for step_index in sorted(step_metadata):
        item = step_metadata[step_index]
        if item.get("set_role") == "warmup":
            continue
        roles = roles_by_id.get(str(item.get("app_exercise_id") or ""), [])
        inferred = roles.pop(0) if roles else None
        if inferred and item.get("set_role") == "work":
            item["set_role"] = inferred
    return step_metadata


def _whole_positive_number(value: Any) -> int | None:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if not number.is_integer() or number < 1:
        return None
    return int(number)


def _routine_reference(frame: pd.DataFrame) -> tuple[str, int] | None:
    if frame.empty or not {"Routine_ID", "Routine_Revision"}.issubset(frame.columns):
        return None
    routine_ids = set(frame["Routine_ID"].fillna("").astype(str)) - {"", "nan"}
    revisions = {
        revision
        for value in frame["Routine_Revision"].fillna("")
        if (revision := _whole_positive_number(value)) is not None
    }
    if len(routine_ids) != 1 or len(revisions) != 1:
        return None
    return next(iter(routine_ids)), next(iter(revisions))


def _garmin_mapping_matches(
    expected_exercise_id: str,
    observed_exercise_id: str,
    observed_pairs: set[tuple[str, str]],
    user_mappings: dict[str, dict[str, str]],
) -> bool:
    if routine_garmin_identity_compatible(expected_exercise_id, observed_exercise_id):
        return True
    for display_name, mapping in user_mappings.items():
        if canonical_exercise_id(display_name) != expected_exercise_id:
            continue
        pair = (
            str(mapping.get("category") or "").strip().upper(),
            str(mapping.get("exerciseName") or mapping.get("exercise_name") or "").strip().upper(),
        )
        if pair in observed_pairs:
            return True
    return False


def refine_routine_exercise_identities(
    history_df: pd.DataFrame,
    *,
    routine_lookup: RoutineLookup | None,
    user_mappings: dict[str, dict[str, str]] | None = None,
) -> pd.DataFrame:
    """Refine generic Garmin identities only within an exact, compatible routine revision."""
    required = {"Activity_ID", "Routine_ID", "Routine_Revision", "Exercise_Order"}
    if history_df.empty or routine_lookup is None or not required.issubset(history_df.columns):
        return history_df.copy()

    refined = history_df.copy()
    for column in ("App_Exercise_ID", "App_Exercise_Name", "Exercise"):
        if column not in refined.columns:
            refined[column] = ""
    mappings = user_mappings or {}
    routine_cache: dict[tuple[str, int], dict[str, Any] | None] = {}

    for _, activity_rows in refined.groupby("Activity_ID", sort=False):
        reference = _routine_reference(activity_rows)
        if reference is None:
            continue
        routine_id, routine_revision = reference
        if reference not in routine_cache:
            try:
                routine_cache[reference] = routine_lookup(routine_id, routine_revision)
            except (KeyError, TypeError, ValueError):
                routine_cache[reference] = None
        routine = routine_cache[reference]
        if not routine:
            continue
        if str(routine.get("routine_id") or "") != routine_id:
            continue
        if _whole_positive_number(routine.get("revision")) != routine_revision:
            continue
        expected = list(routine.get("exercises") or [])
        if not expected:
            continue
        expected_units: list[dict[str, Any]] = []
        for position, exercise in enumerate(expected):
            exercise_id = str(exercise.get("app_exercise_id") or "")
            if expected_units and expected_units[-1]["app_exercise_id"] == exercise_id:
                expected_units[-1]["positions"].append(position)
                expected_units[-1]["required"] = (
                    expected_units[-1]["required"]
                    or not bool(exercise.get("optional", False))
                )
                continue
            expected_units.append({
                "app_exercise_id": exercise_id,
                "exercise": exercise,
                "positions": [position],
                "required": not bool(exercise.get("optional", False)),
            })

        grouped_rows = activity_rows.copy()
        grouped_rows["_Observed_Order"] = pd.to_numeric(
            grouped_rows["Exercise_Order"], errors="coerce"
        )
        grouped_rows["_Observed_ID"] = grouped_rows["App_Exercise_ID"].fillna("").astype(str)
        grouped_rows = grouped_rows.dropna(subset=["_Observed_Order"])
        observed_groups = list(
            grouped_rows.groupby(["_Observed_Order", "_Observed_ID"], sort=False, dropna=False)
        )
        observed_groups.sort(
            key=lambda item: pd.to_numeric(
                item[1].get("Set_Index", pd.Series(item[1].index, index=item[1].index)),
                errors="coerce",
            ).min()
        )
        observed: list[dict[str, Any]] = []
        for (_, grouped_id), observed_group in observed_groups:
            if observed_group.empty:
                continue
            observed_id = str(grouped_id or "").strip()
            if not observed_id:
                fallback_identity = (
                    observed_group.get("Garmin_Exercise_Name", pd.Series("", index=observed_group.index))
                    .fillna("")
                    .astype(str)
                    .iloc[0]
                    or observed_group["Exercise"].fillna("").astype(str).iloc[0]
                )
                observed_id = canonical_exercise_id(fallback_identity)
            observed_pairs = {
                (
                    str(row.get("Garmin_Category") or "").strip().upper(),
                    str(row.get("Garmin_Exercise_Name") or "").strip().upper(),
                )
                for _, row in observed_group.iterrows()
            }
            observed.append({
                "rows": observed_group.index,
                "app_exercise_id": observed_id,
                "garmin_pairs": observed_pairs,
                "explicit_metadata": (
                    "Identity_Source" in observed_group.columns
                    and observed_group["Identity_Source"].fillna("").astype(str).eq("metadata").any()
                ),
            })

        # Align the full sequence instead of relabeling isolated compatible rows.
        # This prevents an older, differently structured workout from being forced
        # into the current routine merely because one Garmin type happens to match.
        dp: list[list[tuple[int, int, list[tuple[int, int]]]]] = [
            [(0, 0, []) for _ in range(len(expected_units) + 1)]
            for _ in range(len(observed) + 1)
        ]
        for observed_index in range(1, len(observed) + 1):
            for expected_index in range(1, len(expected_units) + 1):
                current_observed = observed[observed_index - 1]
                current_expected = expected_units[expected_index - 1]
                expected_id = str(current_expected["app_exercise_id"])
                observed_id = str(current_observed["app_exercise_id"])
                exact = expected_id == observed_id
                compatible = exact or (
                    not current_observed["explicit_metadata"]
                    and _garmin_mapping_matches(
                        expected_id,
                        observed_id,
                        current_observed["garmin_pairs"],
                        mappings,
                    )
                )
                choices = [dp[observed_index - 1][expected_index], dp[observed_index][expected_index - 1]]
                if compatible:
                    previous = dp[observed_index - 1][expected_index - 1]
                    choices.append((
                        previous[0] + 1,
                        previous[1] + int(exact),
                        previous[2] + [(observed_index - 1, expected_index - 1)],
                    ))
                dp[observed_index][expected_index] = max(
                    choices,
                    key=lambda result: (result[0], result[1]),
                )

        matches = dp[-1][-1][2]
        matched_expected_units = {expected_index for _, expected_index in matches}
        required_units = {
            unit_index
            for unit_index, unit in enumerate(expected_units)
            if unit["required"]
        }
        if not required_units.issubset(matched_expected_units):
            continue

        for observed_index, selected_unit_index in matches:
            selected_unit = expected_units[selected_unit_index]
            selected = selected_unit["exercise"]
            selected_position = selected_unit["positions"][0]
            selected_id = str(selected.get("app_exercise_id") or "")
            selected_name = str(selected.get("name") or selected_id)
            row_indexes = observed[observed_index]["rows"]
            refined.loc[row_indexes, "Exercise"] = selected_name
            refined.loc[row_indexes, "App_Exercise_ID"] = selected_id
            refined.loc[row_indexes, "App_Exercise_Name"] = selected_name
            refined.loc[row_indexes, "Exercise_Order"] = selected_position

    return refined


def ensure_state_directories(token_dir: str | Path | None = None) -> Path:
    resolved_token_dir = Path(token_dir) if token_dir is not None else TOKEN_DIR
    resolved_token_dir.parent.mkdir(parents=True, exist_ok=True)
    resolved_token_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(resolved_token_dir.parent, 0o700)
        os.chmod(resolved_token_dir, 0o700)
    except OSError:
        pass
    return resolved_token_dir


def has_cached_tokens(token_dir: str | Path | None = None) -> bool:
    resolved_token_dir = ensure_state_directories(token_dir)
    try:
        return any(resolved_token_dir.iterdir())
    except FileNotFoundError:
        return False


def _import_garmin() -> Any:
    try:
        from garminconnect import Garmin
    except Exception as exc:  # pragma: no cover - import depends on environment
        raise GarminLoginError(
            "garminconnect is not installed. Install it before using Garmin sync."
        ) from exc
    return Garmin


def connect_garmin(
    email: str | None = None,
    password: str | None = None,
    *,
    mfa_code: str | None = None,
    use_cached_tokens: bool = False,
    token_dir: str | Path | None = None,
):
    resolved_token_dir = ensure_state_directories(token_dir)
    Garmin = _import_garmin()
    token_dir_value = str(resolved_token_dir)

    if use_cached_tokens and not email and not password:
        client = Garmin()
        try:
            client.login(token_dir_value)
            return client
        except Exception as exc:
            raise GarminLoginError(f"Cached Garmin tokens could not be used: {exc}") from exc

    if not email or not password:
        raise GarminLoginError("Garmin email and password are required for a fresh sign-in.")

    code = (mfa_code or "").strip() or None

    def prompt_mfa() -> str:
        if not code:
            raise GarminMfaRequired("Garmin MFA code required.")
        return code

    client = Garmin(email, password, prompt_mfa=prompt_mfa)
    try:
        client.login(token_dir_value)
        return client
    except GarminMfaRequired:
        raise
    except Exception as exc:
        message = str(exc).lower()
        if "mfa" in message or "verification" in message or "two-factor" in message:
            raise GarminMfaRequired("Garmin MFA code required.") from exc
        raise GarminLoginError(f"Garmin login failed: {exc}") from exc


def list_garmin_workouts(
    client: Any,
    *,
    batch_limit: int = 100,
    maximum: int = 1000,
) -> list[dict[str, Any]]:
    if batch_limit < 1 or maximum < 1:
        raise ValueError("Workout pagination limits must be positive.")
    if not hasattr(client, "get_workouts"):
        raise GarminLoginError("Connected Garmin client does not support listing workouts.")

    workouts: list[dict[str, Any]] = []
    start = 0
    while len(workouts) < maximum:
        requested = min(batch_limit, maximum - len(workouts))
        batch = client.get_workouts(start, requested)
        if not isinstance(batch, list):
            raise GarminLoginError("Garmin returned an unexpected workout list response.")
        workouts.extend(workout for workout in batch if isinstance(workout, dict))
        if len(batch) < requested:
            break
        start += len(batch)
    return workouts


def delete_garmin_workout(client: Any, workout_id: int | str) -> Any:
    normalized_id = _positive_workout_id(workout_id)
    if not hasattr(client, "delete_workout"):
        raise GarminLoginError("Connected Garmin client does not support deleting workouts.")
    return client.delete_workout(normalized_id)


def get_garmin_workout(client: Any, workout_id: int | str) -> dict[str, Any]:
    normalized_id = _positive_workout_id(workout_id)
    if not hasattr(client, "get_workout_by_id"):
        raise GarminLoginError("Connected Garmin client does not support workout details.")
    workout = client.get_workout_by_id(normalized_id)
    if not isinstance(workout, dict):
        raise GarminLoginError("Garmin returned an unexpected workout detail response.")
    return workout


def _positive_workout_id(workout_id: int | str) -> int:
    try:
        normalized_id = int(str(workout_id).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Garmin workout ID must be a positive integer.") from exc
    if normalized_id < 1:
        raise ValueError("Garmin workout ID must be a positive integer.")
    return normalized_id


def update_garmin_workout(
    client: Any,
    workout_id: int | str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    normalized_id = _positive_workout_id(workout_id)
    if not isinstance(payload, dict):
        raise ValueError("Garmin workout update payload must be an object.")
    http_client = getattr(client, "client", None)
    if http_client is None or not hasattr(http_client, "put"):
        raise GarminLoginError("Connected Garmin client does not support workout updates.")
    base_url = str(getattr(client, "garmin_workouts", "/workout-service"))
    response = http_client.put(
        "connectapi",
        f"{base_url}/workout/{normalized_id}",
        json=payload,
        api=True,
    )
    try:
        result = response.json() if hasattr(response, "json") else response
    except (TypeError, ValueError):
        result = payload
    if result is None:
        result = payload
    if not isinstance(result, dict):
        raise GarminLoginError("Garmin returned an unexpected workout update response.")
    return result


def sync_strength_history_from_client(
    client,
    history_path: str | Path = RAW_HISTORY_CSV,
    *,
    force_refresh: bool = False,
    user_mappings: dict[str, dict[str, str]] | None = None,
    routine_lookup: RoutineLookup | None = None,
) -> pd.DataFrame:
    history_file = Path(history_path)
    existing_activity_ids: set[Any] = set()
    existing_routine_references: dict[str, tuple[str, int]] = {}
    all_strength_sets: list[dict[str, Any]] = []

    if history_file.exists() and history_file.stat().st_size > 0:
        df_existing = pd.read_csv(history_file)
        if not df_existing.empty:
            if "Activity_ID" in df_existing.columns:
                existing_activity_ids = {
                    str(activity_id) for activity_id in df_existing["Activity_ID"].unique()
                }
                for existing_activity_id, activity_rows in df_existing.groupby("Activity_ID", sort=False):
                    reference = _routine_reference(activity_rows)
                    if reference is not None:
                        existing_routine_references[str(existing_activity_id)] = reference
            all_strength_sets = df_existing.to_dict("records")

    start_index = 0
    batch_limit = 50
    keep_fetching = True
    new_records_added = 0
    empty_batch_streak = 0
    workout_summaries: list[dict[str, Any]] | None = None
    workout_step_cache: dict[int, dict[int, dict[str, str]]] = {}

    def source_step_metadata(
        workout_name: str,
        routine_reference: tuple[str, int] | None,
    ) -> dict[int, dict[str, str]]:
        nonlocal workout_summaries
        if not hasattr(client, "get_workouts") or not hasattr(client, "get_workout_by_id"):
            return {}
        if workout_summaries is None:
            try:
                workout_summaries = list_garmin_workouts(client)
            except Exception:
                workout_summaries = []
        activity_name = _normalized_workout_name(workout_name)
        candidates = []
        for summary in workout_summaries:
            planned_name = _normalized_workout_name(summary.get("workoutName"))
            if planned_name and (
                planned_name == activity_name
                or (len(activity_name) >= 12 and planned_name.startswith(activity_name))
                or (len(planned_name) >= 12 and activity_name.startswith(planned_name))
            ):
                candidates.append(summary)
        candidate_ids = {
            _set_step_index(item.get("workoutId") or item.get("workoutID") or item.get("id"))
            for item in candidates
        } - {None}
        if len(candidate_ids) != 1:
            return {}
        workout_id = next(iter(candidate_ids))
        if workout_id not in workout_step_cache:
            try:
                workout_step_cache[workout_id] = _planned_step_metadata(
                    get_garmin_workout(client, workout_id)
                )
            except Exception:
                workout_step_cache[workout_id] = {}
        return _refine_planned_roles_from_routine(
            {
                step_index: dict(metadata)
                for step_index, metadata in workout_step_cache[workout_id].items()
            },
            routine_lookup,
            routine_reference,
        )

    while keep_fetching:
        activities = client.get_activities(start_index, batch_limit)
        if not activities:
            break

        strength_batch = [
            activity
            for activity in activities
            if activity.get("activityType", {}).get("typeKey", "") == "strength_training"
        ]

        if not strength_batch:
            empty_batch_streak += 1
            if not force_refresh and empty_batch_streak > 3:
                break
            start_index += batch_limit
            continue

        empty_batch_streak = 0

        for workout in strength_batch:
            activity_id = workout["activityId"]
            activity_key = str(activity_id)

            if not force_refresh and activity_key in existing_activity_ids:
                keep_fetching = False
                continue

            workout_name = workout.get("activityName", "Strength Training")
            workout_start_time = workout["startTimeLocal"]
            workout_date = workout_start_time.split(" ")[0]

            try:
                exercise_data = client.get_activity_exercise_sets(activity_id)
                sets_list = exercise_data.get("exerciseSets", [])
                refreshed_sets: list[dict[str, Any]] = []

                planned_metadata = (
                    source_step_metadata(
                        workout_name,
                        existing_routine_references.get(activity_key),
                    )
                    if any(_set_step_index(item.get("wktStepIndex")) is not None for item in sets_list)
                    else {}
                )

                metadata_by_index: dict[int, dict[str, str]] = {}
                for idx, strength_set in enumerate(sets_list):
                    returned_metadata = metadata_from_mapping(strength_set)
                    planned = planned_metadata.get(
                        _set_step_index(strength_set.get("wktStepIndex")), {}
                    )
                    metadata_by_index[idx] = {
                        key: returned_metadata.get(key) or (
                            ""
                            if planned.get("set_role") == "warmup"
                            and key in {"app_exercise_id", "app_exercise_name"}
                            else planned.get(key, "")
                        )
                        for key in {
                            "app_exercise_id",
                            "app_exercise_name",
                            "routine_id",
                            "routine_revision",
                            "set_role",
                        }
                    }
                returned_routine_references = {
                    (str(metadata.get("routine_id") or ""), revision)
                    for metadata in metadata_by_index.values()
                    if metadata.get("routine_id")
                    and (revision := _whole_positive_number(metadata.get("routine_revision"))) is not None
                }
                activity_routine_reference = (
                    next(iter(returned_routine_references))
                    if len(returned_routine_references) == 1
                    else existing_routine_references.get(activity_key)
                )

                exercise_order_by_name: dict[str, int] = {}
                next_exercise_order = 0

                for idx, strength_set in enumerate(sets_list):
                    if strength_set.get("setType") != "ACTIVE":
                        continue

                    nested_exercises = strength_set.get("exercises", [])
                    exercise_name = "Unclassified Lift"
                    garmin_category = "UNKNOWN"
                    garmin_exercise_name = "UNKNOWN"
                    if nested_exercises:
                        raw_exercise = nested_exercises[0]
                        garmin_category = str(raw_exercise.get("category") or "UNKNOWN")
                        garmin_exercise_name = str(
                            raw_exercise.get("exerciseName")
                            or raw_exercise.get("name")
                            or raw_exercise.get("category")
                            or "UNKNOWN"
                        )
                        exercise_name = (
                            raw_exercise.get("name")
                            or raw_exercise.get("exerciseName")
                            or raw_exercise.get("category")
                            or "Unclassified Lift"
                        )

                    clean_name = exercise_name.replace("_", " ").title()
                    metadata = metadata_by_index[idx]
                    set_role = _inferred_set_role(metadata)
                    app_id, app_name = resolve_exercise_identity(
                        metadata=metadata,
                        garmin_category=garmin_category,
                        garmin_exercise_name=garmin_exercise_name,
                        user_mappings=user_mappings,
                    )
                    if app_id not in exercise_order_by_name:
                        exercise_order_by_name[app_id] = next_exercise_order
                        next_exercise_order += 1

                    raw_weight = strength_set.get("weight")
                    weight_kg = 0.0
                    if raw_weight and raw_weight > 0:
                        weight_kg = round(raw_weight / 1000, 1)

                    # Garmin can return null for an active set that was saved
                    # without a repetition count. Treat it like an explicit
                    # zero instead of rejecting the entire activity.
                    reps = strength_set.get("repetitionCount") or 0
                    if reps > 30 and weight_kg == 0:
                        continue

                    refreshed_sets.append(
                        {
                            "Date": workout_date,
                            "Workout_Start_Time": workout_start_time,
                            "Activity_ID": activity_id,
                            "Workout_Name": workout_name,
                            "Exercise": app_name or clean_name,
                            "App_Exercise_ID": app_id,
                            "App_Exercise_Name": app_name or clean_name,
                            "Identity_Source": (
                                "metadata"
                                if metadata.get("app_exercise_id") or metadata.get("app_exercise_name")
                                else "garmin"
                            ),
                            "Garmin_Category": garmin_category,
                            "Garmin_Exercise_Name": garmin_exercise_name,
                            "Routine_ID": (
                                activity_routine_reference[0]
                                if activity_routine_reference else ""
                            ),
                            "Routine_Revision": (
                                str(activity_routine_reference[1])
                                if activity_routine_reference else ""
                            ),
                            "Exercise_Order": exercise_order_by_name[app_id],
                            "Set_Index": idx,
                            "Workout_Step_Index": (
                                _set_step_index(strength_set.get("wktStepIndex"))
                                if _set_step_index(strength_set.get("wktStepIndex")) is not None
                                else ""
                            ),
                            "Set_Role": set_role,
                            "Reps": reps,
                            "Weight_kg": weight_kg,
                        }
                    )
                    new_records_added += 1

                if force_refresh:
                    all_strength_sets = [
                        row
                        for row in all_strength_sets
                        if str(row.get("Activity_ID")) != activity_key
                    ]
                all_strength_sets.extend(refreshed_sets)
            except Exception:
                pass

            time.sleep(0.2)

        start_index += batch_limit

    if not all_strength_sets:
        empty_history = pd.DataFrame(
            columns=[
                "Date",
                "Workout_Start_Time",
                "Activity_ID",
                "Workout_Name",
                "Exercise",
                "App_Exercise_ID",
                "App_Exercise_Name",
                "Identity_Source",
                "Garmin_Category",
                "Garmin_Exercise_Name",
                "Routine_ID",
                "Routine_Revision",
                "Exercise_Order",
                "Set_Index",
                "Workout_Step_Index",
                "Set_Role",
                "Reps",
                "Weight_kg",
            ]
        )
        if force_refresh:
            empty_history.to_csv(history_file, index=False)
        return empty_history

    df_history = pd.DataFrame(all_strength_sets)
    if "Set_Role" not in df_history.columns:
        df_history["Set_Role"] = "work"
    else:
        df_history["Set_Role"] = (
            df_history["Set_Role"].fillna("").astype(str).str.strip().str.lower()
        )
        df_history.loc[
            ~df_history["Set_Role"].isin({"warmup", "required", "optional", "work"}),
            "Set_Role",
        ] = "work"
    if "Workout_Step_Index" not in df_history.columns:
        df_history["Workout_Step_Index"] = ""
    if "Workout_Start_Time" not in df_history.columns:
        df_history["Workout_Start_Time"] = df_history["Date"]
    if "Exercise_Order" not in df_history.columns:
        df_history["Exercise_Order"] = df_history["Set_Index"]
    df_history = refine_routine_exercise_identities(
        df_history,
        routine_lookup=routine_lookup,
        user_mappings=user_mappings,
    )
    identity_column = "App_Exercise_ID" if "App_Exercise_ID" in df_history.columns else "Exercise"
    df_history = df_history.drop_duplicates(subset=["Activity_ID", identity_column, "Set_Index"], keep="last")
    df_history = df_history.sort_values(by=["Date", "Activity_ID", "Set_Index"], ascending=[False, False, True])
    df_history.to_csv(history_file, index=False)
    return df_history
