from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from garmin_service import (
    _planned_step_metadata,
    _refine_planned_roles_from_routine,
    has_cached_tokens,
    delete_garmin_workout,
    list_garmin_workouts,
    get_garmin_workout,
    refine_routine_exercise_identities,
    sync_strength_history_from_client,
    update_garmin_workout,
)


class FakeClient:
    def __init__(self):
        self.calls = 0

    def get_activities(self, start_index, batch_limit):
        self.calls += 1
        if start_index > 0:
            return []
        return [
            {
                "activityId": 101,
                "activityName": "Push Day",
                "startTimeLocal": "2026-07-22 07:30:00",
                "activityType": {"typeKey": "strength_training"},
            },
            {
                "activityId": 202,
                "activityName": "Cardio",
                "startTimeLocal": "2026-07-22 08:30:00",
                "activityType": {"typeKey": "running"},
            },
        ]

    def get_activity_exercise_sets(self, activity_id):
        if activity_id != 101:
            return {"exerciseSets": []}
        return {
            "exerciseSets": [
                {
                    "setType": "ACTIVE",
                    "weight": 100000,
                    "repetitionCount": 12,
                    "exercises": [{"name": "Bench Press"}],
                },
                {
                    "setType": "ACTIVE",
                    "weight": 60000,
                    "repetitionCount": 10,
                    "exercises": [{"name": "Shoulder Press"}],
                },
                {
                    "setType": "ACTIVE",
                    "weight": 90000,
                    "repetitionCount": 10,
                    "exercises": [{"name": "Bench Press"}],
                },
            ]
        }


class GarminServiceTests(unittest.TestCase):
    def test_legacy_planned_steps_infer_required_and_optional_from_routine_occurrences(self):
        def group(order):
            return {
                "stepOrder": order,
                "workoutSteps": [{
                    "stepType": {"stepTypeKey": "interval"},
                    "category": "BENCH_PRESS",
                    "exerciseName": "BARBELL_BENCH_PRESS",
                    "description": (
                        "Bench\nGT_ID=barbell_bench_press\nGT_NAME=Barbell Bench Press"
                        "\nGT_ROUTINE_ID=routine_a\nGT_ROUTINE_REVISION=1"
                    ),
                }],
            }
        step_metadata = _planned_step_metadata({
            "workoutSegments": [{"workoutSteps": [group(1), group(4)]}]
        })
        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [
                {"app_exercise_id": "barbell_bench_press", "sets": 2},
                {"app_exercise_id": "barbell_bench_press", "sets": 2, "optional": True},
            ],
        }

        refined = _refine_planned_roles_from_routine(
            step_metadata, lambda routine_id, revision: routine
        )

        self.assertEqual([refined[0]["set_role"], refined[3]["set_role"]], ["required", "optional"])

    def test_assigned_routine_refines_legacy_steps_without_embedded_routine_metadata(self):
        workout = {"workoutSegments": [{"workoutSteps": [{
            "stepOrder": 1,
            "workoutSteps": [{
                "stepType": {"stepTypeKey": "interval"},
                "category": "BENCH_PRESS",
                "exerciseName": "BARBELL_BENCH_PRESS",
                "description": "Bench\nGT_ID=barbell_bench_press\nGT_NAME=Barbell Bench Press",
            }],
        }]}]}
        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [{"app_exercise_id": "barbell_bench_press", "sets": 4}],
        }

        refined = _refine_planned_roles_from_routine(
            _planned_step_metadata(workout),
            lambda routine_id, revision: routine,
            ("routine_a", 1),
        )

        self.assertEqual(refined[0]["set_role"], "required")

    def test_routine_context_refines_generic_garmin_identity_by_mapping_and_order(self):
        history = pd.DataFrame(
            [
                {
                    "Activity_ID": 101,
                    "Routine_ID": "routine_a",
                    "Routine_Revision": "1",
                    "Exercise_Order": 0,
                    "App_Exercise_ID": "weighted_squat",
                    "App_Exercise_Name": "Weighted Squat",
                    "Exercise": "Weighted Squat",
                    "Garmin_Category": "SQUAT",
                    "Garmin_Exercise_Name": "WEIGHTED_SQUAT",
                },
                {
                    "Activity_ID": 101,
                    "Routine_ID": "routine_a",
                    "Routine_Revision": "1",
                    "Exercise_Order": 1,
                    "App_Exercise_ID": "bench_press",
                    "App_Exercise_Name": "Bench Press",
                    "Exercise": "Bench Press",
                    "Garmin_Category": "BENCH_PRESS",
                    "Garmin_Exercise_Name": "BENCH_PRESS",
                },
            ]
        )
        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [
                {"app_exercise_id": "box_squat", "name": "Box Squat"},
                {"app_exercise_id": "machine_chest_press", "name": "Machine Chest Press"},
            ],
        }
        refined = refine_routine_exercise_identities(
            history,
            routine_lookup=lambda routine_id, revision: routine,
            user_mappings={},
        )

        self.assertEqual(refined["App_Exercise_ID"].tolist(), ["box_squat", "machine_chest_press"])
        self.assertEqual(refined["App_Exercise_Name"].tolist(), ["Box Squat", "Machine Chest Press"])
        self.assertEqual(refined["Exercise"].tolist(), ["Box Squat", "Machine Chest Press"])

    def test_routine_context_keeps_generic_identity_when_garmin_type_is_incompatible(self):
        history = pd.DataFrame(
            [{
                "Activity_ID": 101,
                "Routine_ID": "routine_a",
                "Routine_Revision": 1,
                "Exercise_Order": 0,
                "App_Exercise_ID": "weighted_squat",
                "App_Exercise_Name": "Weighted Squat",
                "Exercise": "Weighted Squat",
                "Garmin_Category": "SQUAT",
                "Garmin_Exercise_Name": "WEIGHTED_SQUAT",
            }]
        )
        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [{"app_exercise_id": "machine_chest_press", "name": "Machine Chest Press"}],
        }

        refined = refine_routine_exercise_identities(
            history,
            routine_lookup=lambda routine_id, revision: routine,
            user_mappings={
                "Machine Chest Press": {"category": "BENCH_PRESS", "exerciseName": "BENCH_PRESS"},
            },
        )

        self.assertEqual(refined.iloc[0]["App_Exercise_ID"], "weighted_squat")

    def test_routine_context_does_not_relabel_partial_old_workout(self):
        history = pd.DataFrame(
            [{
                "Activity_ID": 101,
                "Routine_ID": "routine_a",
                "Routine_Revision": 1,
                "Exercise_Order": 0,
                "App_Exercise_ID": "weighted_squat",
                "App_Exercise_Name": "Weighted Squat",
                "Exercise": "Weighted Squat",
                "Garmin_Category": "SQUAT",
                "Garmin_Exercise_Name": "WEIGHTED_SQUAT",
            }]
        )
        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [
                {"app_exercise_id": "barbell_bench_press", "name": "Barbell Bench Press", "optional": False},
                {"app_exercise_id": "box_squat", "name": "Box Squat", "optional": False},
            ],
        }

        refined = refine_routine_exercise_identities(
            history,
            routine_lookup=lambda routine_id, revision: routine,
            user_mappings={},
        )

        self.assertEqual(refined.iloc[0]["App_Exercise_ID"], "weighted_squat")

    def test_explicit_gt_identity_wins_over_routine_compatibility(self):
        history = pd.DataFrame(
            [{
                "Activity_ID": 101,
                "Routine_ID": "routine_a",
                "Routine_Revision": 1,
                "Exercise_Order": 0,
                "App_Exercise_ID": "weighted_squat",
                "App_Exercise_Name": "Weighted Squat",
                "Identity_Source": "metadata",
                "Exercise": "Weighted Squat",
                "Garmin_Category": "SQUAT",
                "Garmin_Exercise_Name": "WEIGHTED_SQUAT",
            }]
        )
        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [{"app_exercise_id": "box_squat", "name": "Box Squat"}],
        }

        refined = refine_routine_exercise_identities(
            history,
            routine_lookup=lambda routine_id, revision: routine,
            user_mappings={},
        )

        self.assertEqual(refined.iloc[0]["App_Exercise_ID"], "weighted_squat")

    def test_exact_identity_wins_when_generic_and_precise_ids_share_an_order(self):
        history = pd.DataFrame(
            [
                {
                    "Activity_ID": 101, "Routine_ID": "routine_a", "Routine_Revision": 1,
                    "Exercise_Order": 0, "Set_Index": 0, "App_Exercise_ID": "bench_press",
                    "App_Exercise_Name": "Bench Press", "Exercise": "Bench Press",
                    "Garmin_Category": "BENCH_PRESS", "Garmin_Exercise_Name": "BENCH_PRESS",
                },
                {
                    "Activity_ID": 101, "Routine_ID": "routine_a", "Routine_Revision": 1,
                    "Exercise_Order": 0, "Set_Index": 1, "App_Exercise_ID": "barbell_bench_press",
                    "App_Exercise_Name": "Barbell Bench Press", "Exercise": "Barbell Bench Press",
                    "Garmin_Category": "BENCH_PRESS", "Garmin_Exercise_Name": "BARBELL_BENCH_PRESS",
                },
            ]
        )
        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [{
                "app_exercise_id": "barbell_bench_press",
                "name": "Barbell Bench Press",
                "optional": False,
            }],
        }

        refined = refine_routine_exercise_identities(
            history,
            routine_lookup=lambda routine_id, revision: routine,
            user_mappings={},
        )
        second_pass = refine_routine_exercise_identities(
            refined,
            routine_lookup=lambda routine_id, revision: routine,
            user_mappings={},
        )

        self.assertEqual(refined["App_Exercise_ID"].tolist(), ["bench_press", "barbell_bench_press"])
        self.assertEqual(second_pass["App_Exercise_ID"].tolist(), refined["App_Exercise_ID"].tolist())

    def test_one_garmin_identity_can_match_adjacent_duplicate_routine_entries(self):
        history = pd.DataFrame(
            [
                {
                    "Activity_ID": 101, "Routine_ID": "routine_b", "Routine_Revision": 1,
                    "Exercise_Order": 0, "Set_Index": 0, "App_Exercise_ID": "leg_press",
                    "App_Exercise_Name": "Leg Press", "Exercise": "Leg Press",
                    "Garmin_Category": "SQUAT", "Garmin_Exercise_Name": "LEG_PRESS",
                },
                {
                    "Activity_ID": 101, "Routine_ID": "routine_b", "Routine_Revision": 1,
                    "Exercise_Order": 1, "Set_Index": 1, "App_Exercise_ID": "dumbbell_row",
                    "App_Exercise_Name": "Dumbbell Row", "Exercise": "Dumbbell Row",
                    "Garmin_Category": "ROW", "Garmin_Exercise_Name": "DUMBBELL_ROW",
                },
                {
                    "Activity_ID": 101, "Routine_ID": "routine_b", "Routine_Revision": 1,
                    "Exercise_Order": 2, "Set_Index": 2, "App_Exercise_ID": "flye",
                    "App_Exercise_Name": "Flye", "Exercise": "Flye",
                    "Garmin_Category": "FLYE", "Garmin_Exercise_Name": "FLYE",
                },
            ]
        )
        routine = {
            "routine_id": "routine_b",
            "revision": 1,
            "exercises": [
                {"app_exercise_id": "leg_press", "name": "Leg Press", "optional": False},
                {"app_exercise_id": "alternating_dumbbell_row", "name": "Row right", "optional": False},
                {"app_exercise_id": "alternating_dumbbell_row", "name": "Row left", "optional": False},
                {"app_exercise_id": "pectoral_machine_fly", "name": "Machine Fly", "optional": False},
                {"app_exercise_id": "pectoral_machine_fly", "name": "Machine Fly", "optional": True},
            ],
        }

        refined = refine_routine_exercise_identities(
            history,
            routine_lookup=lambda routine_id, revision: routine,
            user_mappings={},
        )

        self.assertEqual(
            refined["App_Exercise_ID"].tolist(),
            ["leg_press", "alternating_dumbbell_row", "pectoral_machine_fly"],
        )

    def test_sync_prefers_step_metadata_and_keeps_generic_garmin_variants_separate(self):
        class IdentityClient(FakeClient):
            def get_activity_exercise_sets(self, activity_id):
                return {"exerciseSets": [
                    {"setType": "ACTIVE", "weight": 40000, "repetitionCount": 12,
                     "description": "Flye - 4x12\nGT_ID=pectoral_machine_fly\nGT_NAME=Pectoral Machine Fly\nGT_ROUTINE_ID=routine_a\nGT_ROUTINE_REVISION=2",
                     "exercises": [{"category": "FLYE", "exerciseName": "FLYE", "name": "FLYE"}]},
                    {"setType": "ACTIVE", "weight": 18000, "repetitionCount": 12,
                     "description": "Flye - 4x12\nGT_ID=dumbbell_flye\nGT_NAME=Dumbbell Flye",
                     "exercises": [{"category": "FLYE", "exerciseName": "FLYE", "name": "FLYE"}]},
                ]}

        with tempfile.TemporaryDirectory() as tmpdir:
            frame = sync_strength_history_from_client(IdentityClient(), Path(tmpdir) / "history.csv")

        self.assertEqual(frame["App_Exercise_ID"].tolist(), ["pectoral_machine_fly", "dumbbell_flye"])
        self.assertEqual(frame["Exercise"].tolist(), ["Pectoral Machine Fly", "Dumbbell Flye"])
        self.assertEqual(set(frame["Garmin_Exercise_Name"]), {"FLYE"})
        self.assertEqual(frame.iloc[0]["Routine_ID"], "routine_a")
        self.assertEqual(frame.iloc[0]["Routine_Revision"], "2")

    def test_sync_uses_unique_user_mapping_for_legacy_set(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            frame = sync_strength_history_from_client(
                FakeClient(), Path(tmpdir) / "history.csv",
                user_mappings={"Bench Press": {"category": "UNKNOWN", "exerciseName": "Bench Press"}},
            )
        self.assertEqual(frame.iloc[0]["App_Exercise_ID"], "bench_press")

    def test_cached_tokens_can_be_scoped_to_a_user_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            alice_tokens = Path(tmpdir) / "alice" / "garminconnect_tokens"
            bob_tokens = Path(tmpdir) / "bob" / "garminconnect_tokens"
            alice_tokens.mkdir(parents=True)
            (alice_tokens / "oauth.json").write_text("token", encoding="utf-8")

            self.assertTrue(has_cached_tokens(alice_tokens))
            self.assertFalse(has_cached_tokens(bob_tokens))

    def test_get_and_update_garmin_workout_use_validated_id(self):
        class Response:
            def json(self):
                return {"workoutId": 42, "workoutName": "Updated"}

        class HttpClient:
            def __init__(self):
                self.calls = []

            def put(self, service, url, *, json, api):
                self.calls.append((service, url, json, api))
                return Response()

        class WorkoutClient:
            garmin_workouts = "/workout-service"

            def __init__(self):
                self.client = HttpClient()
                self.requested = []

            def get_workout_by_id(self, workout_id):
                self.requested.append(workout_id)
                return {"workoutId": workout_id, "workoutName": "Upper"}

        client = WorkoutClient()

        detail = get_garmin_workout(client, "42")
        result = update_garmin_workout(client, "42", {"workoutName": "Updated"})

        self.assertEqual(detail["workoutId"], 42)
        self.assertEqual(client.requested, [42])
        self.assertEqual(result["workoutName"], "Updated")
        self.assertEqual(
            client.client.calls,
            [("connectapi", "/workout-service/workout/42", {"workoutName": "Updated"}, True)],
        )

    def test_list_garmin_workouts_fetches_all_pages(self):
        class WorkoutClient:
            def __init__(self):
                self.calls = []

            def get_workouts(self, start, limit):
                self.calls.append((start, limit))
                if start == 0:
                    return [{"workoutId": 1}, {"workoutId": 2}]
                if start == 2:
                    return [{"workoutId": 3}]
                return []

        client = WorkoutClient()

        workouts = list_garmin_workouts(client, batch_limit=2)

        self.assertEqual([workout["workoutId"] for workout in workouts], [1, 2, 3])
        self.assertEqual(client.calls, [(0, 2), (2, 2)])

    def test_delete_garmin_workout_validates_id_before_deleting(self):
        class WorkoutClient:
            def __init__(self):
                self.deleted = []

            def delete_workout(self, workout_id):
                self.deleted.append(workout_id)

        client = WorkoutClient()

        delete_garmin_workout(client, "42")

        self.assertEqual(client.deleted, [42])
        with self.assertRaises(ValueError):
            delete_garmin_workout(client, "not-an-id")
        self.assertEqual(client.deleted, [42])

    def test_sync_strength_history_from_client_writes_deduped_history(self):
        client = FakeClient()

        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "garmin_strength_history.csv"
            existing = pd.DataFrame(
                [
                    {
                        "Date": "2026-07-21",
                        "Activity_ID": 99,
                        "Workout_Name": "Legacy",
                        "Exercise": "Squat",
                        "Set_Index": 0,
                        "Reps": 5,
                        "Weight_kg": 100.0,
                    }
                ]
            )
            existing.to_csv(history_path, index=False)

            result = sync_strength_history_from_client(client, history_path)

            self.assertEqual(result["Activity_ID"].nunique(), 2)
            self.assertEqual(len(result[result["Activity_ID"] == 101]), 3)
            synced = result[result["Activity_ID"] == 101].sort_values("Set_Index")
            self.assertEqual(synced["Exercise"].tolist(), ["Bench Press", "Shoulder Press", "Bench Press"])
            self.assertEqual(synced["Exercise_Order"].tolist(), [0, 1, 0])
            self.assertEqual(synced["Workout_Start_Time"].tolist(), ["2026-07-22 07:30:00"] * 3)
            self.assertTrue(history_path.exists())

    def test_sync_classifies_sets_from_authored_step_even_when_work_weight_changes(self):
        class StepAwareClient(FakeClient):
            def get_activities(self, start_index, batch_limit):
                if start_index:
                    return []
                return [{
                    "activityId": 303,
                    "activityName": "Lift A - corrected progressio",
                    "startTimeLocal": "2026-11-26 07:30:00",
                    "activityType": {"typeKey": "strength_training"},
                }]

            def get_workouts(self, start, limit):
                return [{"workoutId": 77, "workoutName": "Lift A - corrected progression"}]

            def get_workout_by_id(self, workout_id):
                def group(order, description):
                    return {
                        "stepOrder": order,
                        "workoutSteps": [{
                            "stepType": {"stepTypeKey": "interval"},
                            "category": "BENCH_PRESS",
                            "exerciseName": "BARBELL_BENCH_PRESS",
                            "description": description,
                        }],
                    }
                return {"workoutSegments": [{"workoutSteps": [
                    group(1, "Bench warm-up\nGT_ID=barbell_bench_press_warm_up\nGT_NAME=Barbell Bench Press Warm-up"),
                    group(4, "Bench work\nGT_ID=barbell_bench_press\nGT_NAME=Barbell Bench Press\nGT_SET_ROLE=REQUIRED"),
                ]}]}

            def get_activity_exercise_sets(self, activity_id):
                return {"exerciseSets": [
                    {"setType": "ACTIVE", "wktStepIndex": 0, "weight": 20000, "repetitionCount": 6,
                     "exercises": [{"category": "BENCH_PRESS", "exerciseName": "BARBELL_BENCH_PRESS"}]},
                    {"setType": "ACTIVE", "wktStepIndex": 3, "weight": 50000, "repetitionCount": 8,
                     "exercises": [{"category": "BENCH_PRESS", "exerciseName": "BARBELL_BENCH_PRESS"}]},
                    {"setType": "ACTIVE", "wktStepIndex": 3, "weight": 55000, "repetitionCount": 6,
                     "exercises": [{"category": "BENCH_PRESS", "exerciseName": "BARBELL_BENCH_PRESS"}]},
                ]}

        with tempfile.TemporaryDirectory() as tmpdir:
            frame = sync_strength_history_from_client(
                StepAwareClient(), Path(tmpdir) / "history.csv"
            ).sort_values("Set_Index")

        self.assertEqual(frame["Set_Role"].tolist(), ["warmup", "required", "required"])
        self.assertEqual(frame["Workout_Step_Index"].tolist(), [0, 3, 3])
        self.assertEqual(frame.iloc[-1]["Weight_kg"], 55.0)

    def test_sync_keeps_activity_when_active_set_has_no_repetition_count(self):
        class MissingRepsClient(FakeClient):
            def get_activity_exercise_sets(self, activity_id):
                return {
                    "exerciseSets": [
                        {
                            "setType": "ACTIVE",
                            "weight": 40000,
                            "repetitionCount": 9,
                            "exercises": [{"name": "Incline Barbell Bench Press"}],
                        },
                        {
                            "setType": "ACTIVE",
                            "weight": 40000,
                            "repetitionCount": None,
                            "exercises": [{"name": "Chest Supported Dumbbell Row"}],
                        },
                    ]
                }

        with tempfile.TemporaryDirectory() as tmpdir:
            frame = sync_strength_history_from_client(
                MissingRepsClient(),
                Path(tmpdir) / "garmin_strength_history.csv",
            )

        self.assertEqual(len(frame), 2)
        self.assertEqual(frame["Reps"].tolist(), [9, 0])

    def test_force_refresh_replaces_remote_workout_and_keeps_missing_cached_workout(self):
        client = FakeClient()

        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "garmin_strength_history.csv"
            existing = pd.DataFrame(
                [
                    {
                        "Date": "2026-07-22",
                        "Activity_ID": 101,
                        "Workout_Name": "Old Push Day",
                        "Exercise": "Removed Exercise",
                        "Set_Index": 7,
                        "Reps": 1,
                        "Weight_kg": 1.0,
                    },
                    {
                        "Date": "2026-07-20",
                        "Activity_ID": 999,
                        "Workout_Name": "Missing From Garmin",
                        "Exercise": "Squat",
                        "Set_Index": 0,
                        "Reps": 5,
                        "Weight_kg": 100.0,
                    },
                ]
            )
            existing.to_csv(history_path, index=False)

            result = sync_strength_history_from_client(
                client,
                history_path,
                force_refresh=True,
            )

            refreshed = result[result["Activity_ID"] == 101].sort_values("Set_Index")
            self.assertEqual(len(refreshed), 3)
            self.assertNotIn("Removed Exercise", refreshed["Exercise"].tolist())
            self.assertEqual(refreshed["Workout_Name"].unique().tolist(), ["Push Day"])
            cached_missing = result[result["Activity_ID"] == 999]
            self.assertEqual(len(cached_missing), 1)
            self.assertEqual(cached_missing.iloc[0]["Workout_Name"], "Missing From Garmin")

    def test_force_refresh_preserves_existing_routine_and_refines_returned_garmin_type(self):
        class RoutineClient(FakeClient):
            def get_activity_exercise_sets(self, activity_id):
                return {
                    "exerciseSets": [{
                        "setType": "ACTIVE",
                        "weight": 70000,
                        "repetitionCount": 12,
                        "exercises": [{
                            "category": "SQUAT",
                            "exerciseName": "WEIGHTED_SQUAT",
                            "name": "WEIGHTED_SQUAT",
                        }],
                    }]
                }

        routine = {
            "routine_id": "routine_a",
            "revision": 1,
            "exercises": [{"app_exercise_id": "box_squat", "name": "Box Squat"}],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "garmin_strength_history.csv"
            pd.DataFrame(
                [{
                    "Date": "2026-07-22",
                    "Activity_ID": 101,
                    "Workout_Name": "A",
                    "Exercise": "Weighted Squat",
                    "App_Exercise_ID": "weighted_squat",
                    "App_Exercise_Name": "Weighted Squat",
                    "Garmin_Category": "SQUAT",
                    "Garmin_Exercise_Name": "WEIGHTED_SQUAT",
                    "Routine_ID": "routine_a",
                    "Routine_Revision": 1,
                    "Exercise_Order": 0,
                    "Set_Index": 0,
                    "Reps": 10,
                    "Weight_kg": 65,
                }]
            ).to_csv(history_path, index=False)

            result = sync_strength_history_from_client(
                RoutineClient(),
                history_path,
                force_refresh=True,
                routine_lookup=lambda routine_id, revision: routine,
                user_mappings={
                    "Box Squat": {"category": "SQUAT", "exerciseName": "WEIGHTED_SQUAT"},
                },
            )

        self.assertEqual(result.iloc[0]["Routine_ID"], "routine_a")
        self.assertEqual(str(result.iloc[0]["Routine_Revision"]), "1")
        self.assertEqual(result.iloc[0]["App_Exercise_ID"], "box_squat")
        self.assertEqual(result.iloc[0]["App_Exercise_Name"], "Box Squat")

    def test_force_refresh_persists_workout_that_now_has_no_active_sets(self):
        class EmptyWorkoutClient(FakeClient):
            def get_activity_exercise_sets(self, activity_id):
                return {"exerciseSets": []}

        with tempfile.TemporaryDirectory() as tmpdir:
            history_path = Path(tmpdir) / "garmin_strength_history.csv"
            pd.DataFrame(
                [{
                    "Date": "2026-07-22",
                    "Activity_ID": 101,
                    "Workout_Name": "Old Push Day",
                    "Exercise": "Bench Press",
                    "Set_Index": 0,
                    "Reps": 8,
                    "Weight_kg": 100.0,
                }]
            ).to_csv(history_path, index=False)

            result = sync_strength_history_from_client(
                EmptyWorkoutClient(),
                history_path,
                force_refresh=True,
            )

            self.assertTrue(result.empty)
            self.assertTrue(pd.read_csv(history_path).empty)


if __name__ == "__main__":
    unittest.main()
