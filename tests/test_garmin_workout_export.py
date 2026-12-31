from __future__ import annotations

import unittest

import pandas as pd

from garmin_workout_export import (
    build_strength_workout_payload,
    build_strength_workout_payload_from_rows,
    build_workout_draft_rows,
    garmin_strength_workout_rows,
    resolve_garmin_identifiers,
    upload_strength_workout,
)


class FakeClient:
    def __init__(self, existing=None):
        self.existing = existing or []
        self.uploaded = None

    def get_workouts(self, start, limit):
        return self.existing

    def upload_workout(self, payload):
        self.uploaded = payload
        return {"workoutId": 12345}


class GarminWorkoutExportTests(unittest.TestCase):
    def test_garmin_strength_workout_rows_fetches_details_and_mapping(self):
        workout = {
            "workoutName": "Upper",
            "sportType": {"sportTypeId": 5, "sportTypeKey": "strength_training"},
            "workoutSegments": [
                {
                    "workoutSteps": [
                        {
                            "type": "RepeatGroupDTO",
                            "numberOfIterations": 3,
                            "workoutSteps": [
                                {
                                    "type": "ExecutableStepDTO",
                                    "description": "Bench Press - 3x8 at 100kg",
                                    "category": "BENCH_PRESS",
                                    "exerciseName": "BARBELL_BENCH_PRESS",
                                    "weightValue": 100.0,
                                    "endConditionValue": 8.0,
                                },
                                {
                                    "type": "ExecutableStepDTO",
                                    "description": "Dumbbell Row - 3x10 at 30kg",
                                    "category": "ROW",
                                    "exerciseName": "ONE_ARM_DUMBBELL_ROW",
                                    "weightValue": 30.0,
                                    "endConditionValue": 10.0,
                                },
                                {
                                    "type": "ExecutableStepDTO",
                                    "stepType": {"stepTypeKey": "rest"},
                                    "endConditionValue": 90.0,
                                },
                            ],
                        }
                    ]
                }
            ],
        }

        rows = garmin_strength_workout_rows(workout)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["exercise"], "Bench Press")
        self.assertEqual(rows[0]["sets_count"], 3)
        self.assertEqual(rows[0]["reps"], 8)
        self.assertEqual(rows[0]["rest_seconds"], 90)
        self.assertEqual(rows[0]["category"], "BENCH_PRESS")
        self.assertEqual(rows[0]["exercise_name"], "BARBELL_BENCH_PRESS")
        self.assertEqual(rows[0]["superset_group"], "garmin-group-1")
        self.assertEqual(rows[1]["exercise_name"], "ONE_ARM_DUMBBELL_ROW")

    def test_garmin_strength_workout_rows_translates_legacy_polish_metadata(self):
        workout = {
            "workoutId": 42,
            "workoutName": "A",
            "sportType": {"sportTypeKey": "strength_training"},
            "workoutSegments": [{
                "workoutSteps": [{
                    "type": "RepeatGroupDTO",
                    "numberOfIterations": 4,
                    "workoutSteps": [{
                        "type": "ExecutableStepDTO",
                        "stepType": {"stepTypeKey": "interval"},
                        "description": "Martwy ciąg - 4x8 at 70kg\nGT_ID=barbell_deadlift\nGT_NAME=Martwy ciąg",
                        "category": "DEADLIFT",
                        "exerciseName": "BARBELL_DEADLIFT",
                        "endConditionValue": 8,
                        "weightValue": 70,
                    }],
                }],
            }],
        }

        rows = garmin_strength_workout_rows(workout)

        self.assertEqual(rows[0]["exercise"], "Barbell Deadlift")
        self.assertEqual(rows[0]["app_exercise_name"], "Barbell Deadlift")

    def test_build_payload_preserves_mapping_fetched_from_garmin_workout(self):
        rows = [
            {
                "exercise": "My Bench Label",
                "target_weight": 100,
                "reps": 8,
                "sets_count": 3,
                "category": "BENCH_PRESS",
                "exercise_name": "BARBELL_BENCH_PRESS",
            }
        ]

        payload = build_strength_workout_payload_from_rows("Upper", rows, lookup={})

        work_step = payload["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"][0]
        self.assertEqual(work_step["category"], "BENCH_PRESS")
        self.assertEqual(work_step["exerciseName"], "BARBELL_BENCH_PRESS")

    def test_resolve_garmin_identifiers_prefers_exact_lookup_match(self):
        lookup = {
            "barbell bench press": {"category": "CHEST", "exerciseName": "BARBELL_BENCH_PRESS"}
        }

        resolved = resolve_garmin_identifiers("Bench Press", lookup)

        self.assertEqual(resolved["category"], "CHEST")
        self.assertEqual(resolved["exerciseName"], "BARBELL_BENCH_PRESS")

    def test_resolve_lat_pulldown_ignores_hyphen_and_avoids_generic_sled_pull(self):
        lookup = {
            "pull": {"category": "SLED", "exerciseName": "PULL"},
            "lat pull-down": {"category": "PULL_UP", "exerciseName": "LAT_PULLDOWN"},
        }

        resolved = resolve_garmin_identifiers("Lat Pulldown", lookup)

        self.assertEqual(
            resolved,
            {"category": "PULL_UP", "exerciseName": "LAT_PULLDOWN"},
        )

    def test_resolve_garmin_identifiers_uses_fallback_for_explicit_empty_lookup(self):
        resolved = resolve_garmin_identifiers("Custom Lift", {})

        self.assertEqual(resolved, {"category": "UNKNOWN", "exerciseName": "CUSTOM_LIFT"})

    def test_build_strength_workout_payload_uses_target_weight_and_repeat_groups(self):
        df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                },
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Squat",
                    "Suggested_Target_Weight": 120.0,
                    "Max_Weight_Achieved": 117.5,
                },
            ]
        )
        lookup = {
            "bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"},
            "squat": {"category": "LEGS", "exerciseName": "SQUAT"},
        }

        payload = build_strength_workout_payload(df, "Push Day", lookup=lookup)

        self.assertEqual(payload["workoutName"], "Push Day")
        self.assertEqual(len(payload["workoutSegments"][0]["workoutSteps"]), 2)
        self.assertEqual(payload["workoutSegments"][0]["workoutSteps"][0]["numberOfIterations"], 4)
        self.assertIn("102.5kg", payload["description"])
        self.assertIn("120kg", payload["description"])

    def test_build_workout_draft_rows_provides_editable_defaults(self):
        df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        rows = build_workout_draft_rows(df, lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}})

        self.assertEqual(rows[0]["exercise"], "Bench Press")
        self.assertEqual(rows[0]["target_weight"], 102.5)
        self.assertEqual(rows[0]["reps"], 8)
        self.assertEqual(rows[0]["sets_count"], 4)
        self.assertEqual(rows[0]["rest_seconds"], 120)

    def test_build_workout_draft_rows_preserves_report_reps_and_sets(self):
        df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                    "Target_Reps": 5,
                    "Target_Sets": 3,
                }
            ]
        )

        rows = build_workout_draft_rows(df, lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}})

        self.assertEqual(rows[0]["reps"], 5)
        self.assertEqual(rows[0]["sets_count"], 3)

    def test_build_workout_draft_rows_prefers_saved_mapping_override(self):
        df = pd.DataFrame(
            [
                {
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 100,
                    "Target_Reps": 8,
                    "Target_Sets": 4,
                }
            ]
        )

        rows = build_workout_draft_rows(
            df,
            lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}},
            mapping_overrides={
                "Bench Press": {
                    "category": "BENCH_PRESS",
                    "exerciseName": "BARBELL_BENCH_PRESS",
                }
            },
        )

        self.assertEqual(rows[0]["category"], "BENCH_PRESS")
        self.assertEqual(rows[0]["exercise_name"], "BARBELL_BENCH_PRESS")

    def test_build_workout_draft_rows_preserves_inferred_superset_group(self):
        df = pd.DataFrame(
            [
                {
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 100,
                    "Target_Reps": 8,
                    "Target_Sets": 3,
                    "Superset_Group": "superset-1",
                }
            ]
        )

        rows = build_workout_draft_rows(
            df,
            lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}},
        )

        self.assertEqual(rows[0]["superset_group"], "superset-1")

    def test_build_workout_draft_rows_recovers_reps_and_sets_from_existing_cache_log(self):
        df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                    "Performed_Sets_Log": "100.0kg x [12, 12, 12, 12]",
                }
            ]
        )

        rows = build_workout_draft_rows(df, lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}})

        self.assertEqual(rows[0]["reps"], 12)
        self.assertEqual(rows[0]["sets_count"], 4)

    def test_build_strength_workout_payload_from_rows_uses_edited_values(self):
        rows = [
            {
                "exercise": "Bench Press",
                "target_weight": 105.0,
                "reps": 6,
                "sets_count": 5,
                "rest_seconds": 90,
            }
        ]

        payload = build_strength_workout_payload_from_rows(
            "Push Day",
            rows,
            lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}},
        )

        step = payload["workoutSegments"][0]["workoutSteps"][0]
        self.assertEqual(step["numberOfIterations"], 5)
        self.assertEqual(step["workoutSteps"][0]["endConditionValue"], 6.0)
        self.assertEqual(step["workoutSteps"][1]["endConditionValue"], 90.0)
        self.assertIn("5x6 at 105kg", payload["description"])

    def test_export_embeds_required_optional_and_warmup_roles(self):
        rows = [
            {"exercise": "Barbell Bench Press Warm-up", "app_exercise_id": "barbell_bench_press_warm_up",
             "target_weight": 20, "reps": 6, "sets_count": 1},
            {"exercise": "Barbell Bench Press", "app_exercise_id": "barbell_bench_press",
             "target_weight": 50, "reps": 8, "sets_count": 2},
            {"exercise": "Barbell Bench Press", "app_exercise_id": "barbell_bench_press",
             "target_weight": 50, "reps": 8, "sets_count": 2, "optional": True},
        ]

        payload = build_strength_workout_payload_from_rows("Bench", rows, lookup={})
        descriptions = [
            group["workoutSteps"][0]["description"]
            for group in payload["workoutSegments"][0]["workoutSteps"]
        ]

        self.assertIn("GT_SET_ROLE=WARMUP", descriptions[0])
        self.assertIn("GT_SET_ROLE=REQUIRED", descriptions[1])
        self.assertIn("GT_SET_ROLE=OPTIONAL", descriptions[2])

    def test_known_polish_row_name_is_english_in_garmin_description_and_metadata(self):
        payload = build_strength_workout_payload_from_rows(
            "Routine A",
            [{
                "exercise": "Wyciskanie sztangi na ławce płaskiej",
                "app_exercise_id": "barbell_bench_press",
                "app_exercise_name": "Wyciskanie sztangi na ławce płaskiej",
                "target_weight": 50.0,
                "reps": 8,
                "sets_count": 4,
                "rest_seconds": 90,
                "category": "BENCH_PRESS",
                "exercise_name": "BARBELL_BENCH_PRESS",
            }],
            lookup={},
        )

        work_step = payload["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"][0]
        self.assertTrue(work_step["description"].startswith("Barbell Bench Press - 4x8 at 50kg\n"))
        self.assertIn("GT_NAME=Barbell Bench Press", work_step["description"])
        self.assertNotIn("Wyciskanie", payload["description"])

    def test_bilateral_exercise_adds_left_and_right_work_to_each_set(self):
        rows = [
            {
                "exercise": "Dumbbell Curl",
                "target_weight": 12.0,
                "reps": 12,
                "sets_count": 4,
                "rest_seconds": 90,
                "bilateral": True,
            }
        ]

        payload = build_strength_workout_payload_from_rows(
            "Arms",
            rows,
            lookup={"dumbbell curl": {"category": "BICEPS", "exerciseName": "DUMBBELL_CURL"}},
        )

        repeat = payload["workoutSegments"][0]["workoutSteps"][0]
        self.assertEqual(repeat["numberOfIterations"], 4)
        self.assertEqual(len(repeat["workoutSteps"]), 3)
        self.assertEqual(repeat["workoutSteps"][0]["exerciseName"], "DUMBBELL_CURL")
        self.assertEqual(repeat["workoutSteps"][0]["endConditionValue"], 12.0)
        self.assertTrue(repeat["workoutSteps"][0]["description"].startswith("Dumbbell Curl (left) - 4x12 at 12kg\n"))
        self.assertIn("GT_ID=dumbbell_curl", repeat["workoutSteps"][0]["description"])
        self.assertEqual(repeat["workoutSteps"][1]["exerciseName"], "DUMBBELL_CURL")
        self.assertEqual(repeat["workoutSteps"][1]["endConditionValue"], 12.0)
        self.assertTrue(repeat["workoutSteps"][1]["description"].startswith("Dumbbell Curl (right) - 4x12 at 12kg\n"))
        self.assertEqual(repeat["workoutSteps"][2]["endConditionValue"], 90.0)

    def test_workout_name_removes_legacy_target_prefixes_when_editing(self):
        payload = build_strength_workout_payload_from_rows(
            "target target target Push Day",
            [{"exercise": "Bench Press", "target_weight": 100, "reps": 5, "sets_count": 3}],
            lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}},
        )

        self.assertEqual(payload["workoutName"], "Push Day")

    def test_superset_rows_export_as_one_repeat_group(self):
        rows = [
            {"exercise": "Bench Press", "target_weight": 100, "reps": 8, "sets_count": 3, "rest_seconds": 90, "superset_group": "superset-1"},
            {"exercise": "Dumbbell Row", "target_weight": 30, "reps": 10, "sets_count": 3, "rest_seconds": 90, "superset_group": "superset-1"},
        ]
        lookup = {
            "bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"},
            "dumbbell row": {"category": "BACK", "exerciseName": "DUMBBELL_ROW"},
        }

        payload = build_strength_workout_payload_from_rows("Upper", rows, lookup=lookup)

        groups = payload["workoutSegments"][0]["workoutSteps"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["numberOfIterations"], 3)
        self.assertEqual(
            [step.get("exerciseName") for step in groups[0]["workoutSteps"][:-1]],
            ["BENCH_PRESS", "DUMBBELL_ROW"],
        )
        self.assertEqual(groups[0]["workoutSteps"][-1]["endConditionValue"], 90.0)

    def test_superset_export_keeps_both_sides_of_bilateral_exercise(self):
        rows = [
            {"exercise": "Dumbbell Curl", "target_weight": 12, "reps": 10, "sets_count": 3, "bilateral": True, "superset_group": "superset-1"},
            {"exercise": "Tricep Extension", "target_weight": 20, "reps": 10, "sets_count": 3, "superset_group": "superset-1"},
        ]
        lookup = {
            "dumbbell curl": {"category": "BICEPS", "exerciseName": "DUMBBELL_CURL"},
            "tricep extension": {"category": "TRICEPS", "exerciseName": "TRICEP_EXTENSION"},
        }

        payload = build_strength_workout_payload_from_rows("Arms", rows, lookup=lookup)

        steps = payload["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"]
        self.assertEqual(
            [step.get("exerciseName") for step in steps[:-1]],
            ["DUMBBELL_CURL", "DUMBBELL_CURL", "TRICEP_EXTENSION"],
        )

    def test_upload_strength_workout_suffixes_existing_template_and_uploads(self):
        df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )
        client = FakeClient(existing=[{"workoutName": "Push Day", "workoutId": 99}])

        result = upload_strength_workout(
            client,
            df,
            "Push Day",
            lookup={"bench press": {"category": "CHEST", "exerciseName": "BENCH_PRESS"}},
        )

        self.assertEqual(result["status"], "uploaded")
        self.assertRegex(result["workoutName"], r"^Push Day - \d{4}$")
        self.assertEqual(client.uploaded["workoutName"], result["workoutName"])


if __name__ == "__main__":
    unittest.main()
