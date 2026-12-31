from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from analysis_core import (
    compute_progression_targets,
    load_bilateral_exercises,
    load_garmin_exercise_mappings,
    load_completion_targets,
    load_progression_cache,
    load_muscle_group_mappings,
    load_progression_settings,
    normalize_history_dataframe,
    save_progression_settings,
    save_garmin_exercise_mappings,
)


class AnalysisCoreTests(unittest.TestCase):
    def test_muscle_group_mappings_round_trip_with_progression_settings(self):
        with TemporaryDirectory() as tmpdir:
            settings_path = Path(tmpdir) / "progression_settings.json"
            save_progression_settings(
                {"Bench Press": 2.5},
                path=settings_path,
                muscle_group_mappings={
                    "Bench Press": {
                        "primary": ["Pectoralis Major", "Triceps Brachii"],
                        "secondary": ["Triceps", "Front Delts", "Triceps"],
                        "labels": ["Chest", "Arms", "Chest"],
                    }
                },
            )

            self.assertEqual(
                load_muscle_group_mappings(settings_path),
                {"Bench Press": {"primary": ["Pectoralis Major", "Triceps Brachii"], "secondary": ["Triceps", "Front Delts"], "labels": ["Chest", "Arms"]}},
            )

    def test_legacy_single_primary_muscle_loads_as_a_list(self):
        with TemporaryDirectory() as tmpdir:
            settings_path = Path(tmpdir) / "progression_settings.json"
            settings_path.write_text(
                '{"muscle_groups":{"Squat":{"primary":"Quadriceps","secondary":["Glutes"]}}}',
                encoding="utf-8",
            )

            self.assertEqual(
                load_muscle_group_mappings(settings_path),
                {"Squat": {"primary": ["Quadriceps"], "secondary": ["Glutes"], "labels": []}},
            )

    def test_progression_groups_by_app_identity_not_generic_garmin_name(self):
        rows = []
        for index in range(4):
            rows.append({"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push",
                         "Exercise": "Pectoral Machine Fly", "App_Exercise_ID": "pectoral_machine_fly",
                         "App_Exercise_Name": "Pectoral Machine Fly", "Garmin_Category": "FLYE",
                         "Garmin_Exercise_Name": "FLYE", "Set_Index": index, "Reps": 12, "Weight_kg": 40})
            rows.append({"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push",
                         "Exercise": "Dumbbell Flye", "App_Exercise_ID": "dumbbell_flye",
                         "App_Exercise_Name": "Dumbbell Flye", "Garmin_Category": "FLYE",
                         "Garmin_Exercise_Name": "FLYE", "Set_Index": index + 10, "Reps": 8, "Weight_kg": 18})

        report = compute_progression_targets(pd.DataFrame(rows))

        self.assertEqual(set(report["App_Exercise_ID"]), {"pectoral_machine_fly", "dumbbell_flye"})
        targets = report.set_index("App_Exercise_ID")["Suggested_Target_Weight"].to_dict()
        self.assertEqual(targets["pectoral_machine_fly"], 42.5)
        self.assertEqual(targets["dumbbell_flye"], 18)

    def test_progression_preserves_routine_identity_for_filtering(self):
        history = pd.DataFrame(
            [
                {
                    "Date": "2026-12-01", "Activity_ID": 1, "Workout_Name": "Lift A",
                    "Exercise": "Bench Press", "Set_Index": 0, "Reps": 8, "Weight_kg": 80,
                    "Routine_ID": "routine_a", "Routine_Revision": "2",
                }
            ]
        )

        report = compute_progression_targets(history)

        self.assertEqual(report.loc[0, "Routine_ID"], "routine_a")
        self.assertEqual(report.loc[0, "Routine_Revision"], "2")
    def test_normalize_history_maps_canonical_ids_and_underscores(self):
        df = pd.DataFrame(
            [
                {
                    "Date": "2026-07-01",
                    "Activity_ID": 11,
                    "Workout_Name": "Upper Day",
                    "Exercise": "barbell_bench_press",
                    "Set_Index": 0,
                    "Reps": 8,
                    "Weight_kg": 80,
                }
            ]
        )

        normalized = normalize_history_dataframe(df)

        self.assertEqual(normalized.loc[0, "Exercise"], "Barbell Bench Press")
        self.assertEqual(normalized.loc[0, "App_Exercise_ID"], "barbell_bench_press")
        self.assertEqual(normalized.loc[0, "Reps"], 8)
        self.assertEqual(normalized.loc[0, "Weight_kg"], 80.0)

    def test_normalize_history_merges_polish_and_english_exercise_names(self):
        frame = pd.DataFrame(
            [
                {
                    "Date": "2026-07-01", "Activity_ID": 11, "Workout_Name": "A",
                    "Exercise": "Wyciskanie sztangi na ławce płaskiej",
                    "Set_Index": 0, "Reps": 8, "Weight_kg": 80,
                },
                {
                    "Date": "2026-07-08", "Activity_ID": 12, "Workout_Name": "A",
                    "Exercise": "Barbell Bench Press",
                    "Set_Index": 0, "Reps": 8, "Weight_kg": 82.5,
                },
            ]
        )

        normalized = normalize_history_dataframe(frame)

        self.assertEqual(set(normalized["App_Exercise_ID"]), {"barbell_bench_press"})
        self.assertEqual(set(normalized["App_Exercise_Name"]), {"Barbell Bench Press"})

    def test_muscle_mappings_merge_polish_and_english_aliases(self):
        with TemporaryDirectory() as tmpdir:
            settings_path = Path(tmpdir) / "progression_settings.json"
            settings_path.write_text(
                '{"muscle_groups":{'
                '"Barbell Bench Press":{"primary":["Pectoralis Major"],"secondary":[]},'
                '"Wyciskanie sztangi na ławce płaskiej":{"primary":["Pectoralis Major"],"secondary":[]}'
                '}}',
                encoding="utf-8",
            )

            mappings = load_muscle_group_mappings(settings_path)

        self.assertEqual(list(mappings), ["Barbell Bench Press"])

    def test_progression_cache_canonicalizes_existing_polish_names(self):
        with TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "suggested_progression.csv"
            pd.DataFrame([{
                "Activity_ID": 1,
                "Date": "2026-12-01",
                "Exercise": "Wyciskanie sztangi na ławce płaskiej",
                "App_Exercise_ID": "wyciskanie_sztangi_na_lawce_plaskiej",
                "App_Exercise_Name": "Wyciskanie sztangi na ławce płaskiej",
            }]).to_csv(cache_path, index=False)

            cache = load_progression_cache(cache_path)

        self.assertEqual(cache.loc[0, "App_Exercise_ID"], "barbell_bench_press")
        self.assertEqual(cache.loc[0, "Exercise"], "Barbell Bench Press")

    def test_compute_progression_targets_increases_after_four_strong_sets(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 0, "Reps": 12, "Weight_kg": 100},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 1, "Reps": 12, "Weight_kg": 100},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 2, "Reps": 12, "Weight_kg": 100},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 3, "Reps": 12, "Weight_kg": 100},
            ]
        )

        report = compute_progression_targets(df)

        self.assertEqual(len(report), 1)
        self.assertEqual(report.loc[0, "Suggested_Target_Weight"], 102.5)
        self.assertIn("Increase", report.loc[0, "Action_Plan"])

    def test_progression_excludes_warmups_but_keeps_required_and_optional_work(self):
        df = pd.DataFrame([
            {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 0, "Set_Role": "warmup", "Reps": 6, "Weight_kg": 20},
            {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 1, "Set_Role": "required", "Reps": 8, "Weight_kg": 50},
            {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 2, "Set_Role": "optional", "Reps": 6, "Weight_kg": 55},
        ])

        report = compute_progression_targets(df)

        self.assertEqual(report.loc[0, "Max_Weight_Achieved"], 55.0)
        self.assertEqual(report.loc[0, "Performed_Set_Count"], 2)
        self.assertEqual(report.loc[0, "Performed_Required_Set_Count"], 1)
        self.assertEqual(report.loc[0, "Performed_Optional_Set_Count"], 1)
        self.assertNotIn("20.0kg", report.loc[0, "Performed_Sets_Log"])

    def test_compute_progression_targets_uses_exercise_increment_setting(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Dumbbell Curl", "Set_Index": 0, "Reps": 12, "Weight_kg": 12},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Dumbbell Curl", "Set_Index": 1, "Reps": 12, "Weight_kg": 12},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Dumbbell Curl", "Set_Index": 2, "Reps": 12, "Weight_kg": 12},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Dumbbell Curl", "Set_Index": 3, "Reps": 12, "Weight_kg": 12},
            ]
        )

        report = compute_progression_targets(df, progression_increments_kg={"Dumbbell Curl": 1.25})

        self.assertEqual(report.loc[0, "Suggested_Target_Weight"], 13.25)
        self.assertIn("Increase (+1.25kg)", report.loc[0, "Action_Plan"])

    def test_compute_progression_targets_uses_exercise_completion_target(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 0, "Reps": 5, "Weight_kg": 100},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 1, "Reps": 5, "Weight_kg": 100},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 2, "Reps": 5, "Weight_kg": 100},
            ]
        )

        report = compute_progression_targets(df, completion_targets={"Bench Press": {"sets": 3, "reps": 5}})

        self.assertEqual(report.loc[0, "Suggested_Target_Weight"], 102.5)
        self.assertEqual(report.loc[0, "Completion_Target_Sets"], 3)
        self.assertEqual(report.loc[0, "Completion_Target_Reps"], 5)
        self.assertIn("Increase", report.loc[0, "Action_Plan"])

    def test_progression_settings_round_trip(self):
        with TemporaryDirectory() as tmpdir:
            settings_path = Path(tmpdir) / "progression_settings.json"

            save_progression_settings(
                {"dumbbell_curl": 1.25, "Bench Press": 2.5},
                {"dumbbell_curl": {"sets": 3, "reps": 10}, "Bench Press": {"sets": 4, "reps": 12}},
                settings_path,
            )

            self.assertEqual(
                load_progression_settings(settings_path),
                {"Bench Press": 2.5, "Dumbbell Curl": 1.25},
            )
            self.assertEqual(
                load_completion_targets(settings_path),
                {
                    "Bench Press": {"sets": 4, "reps": 12},
                    "Dumbbell Curl": {"sets": 3, "reps": 10},
                },
            )

    def test_progression_settings_round_trip_preserves_bilateral_exercises(self):
        with TemporaryDirectory() as tmpdir:
            settings_path = Path(tmpdir) / "progression_settings.json"

            save_progression_settings(
                {"Dumbbell Curl": 1.25},
                {"Dumbbell Curl": {"sets": 3, "reps": 10}},
                settings_path,
                bilateral_exercises={"dumbbell_curl"},
            )

            self.assertEqual(load_bilateral_exercises(settings_path), {"Dumbbell Curl"})

    def test_garmin_mapping_round_trip_and_progression_save_preserve_each_other(self):
        with TemporaryDirectory() as tmpdir:
            settings_path = Path(tmpdir) / "progression_settings.json"

            save_progression_settings({"Bench Press": 2.5}, settings_path)
            save_garmin_exercise_mappings(
                {
                    "bench_press": {
                        "category": "BENCH_PRESS",
                        "exerciseName": "BARBELL_BENCH_PRESS",
                    }
                },
                settings_path,
            )
            save_progression_settings({"Bench Press": 1.25}, settings_path)

            self.assertEqual(load_progression_settings(settings_path), {"Bench Press": 1.25})
            self.assertEqual(
                load_garmin_exercise_mappings(settings_path),
                {
                    "Bench Press": {
                        "category": "BENCH_PRESS",
                        "exerciseName": "BARBELL_BENCH_PRESS",
                    }
                },
            )

    def test_bilateral_progression_requires_both_sides_of_each_set(self):
        reps_by_side = [12, 11, 12, 11, 12, 12, 12, 12]
        df = pd.DataFrame(
            [
                {
                    "Date": "2026-07-01",
                    "Activity_ID": 1,
                    "Workout_Name": "Arms",
                    "Exercise": "Dumbbell Curl",
                    "Set_Index": idx,
                    "Reps": reps,
                    "Weight_kg": 12,
                }
                for idx, reps in enumerate(reps_by_side)
            ]
        )

        report = compute_progression_targets(
            df,
            progression_increments_kg={"Dumbbell Curl": 1.25},
            completion_targets={"Dumbbell Curl": {"sets": 4, "reps": 12}},
            bilateral_exercises={"Dumbbell Curl"},
        )

        self.assertEqual(report.loc[0, "Suggested_Target_Weight"], 12.0)
        self.assertEqual(report.loc[0, "Target_Sets"], 4)
        self.assertTrue(bool(report.loc[0, "Bilateral"]))
        self.assertIn("2/4 bilateral sets", report.loc[0, "Action_Plan"])

        completed = df.copy()
        completed["Reps"] = 12
        completed_report = compute_progression_targets(
            completed,
            progression_increments_kg={"Dumbbell Curl": 1.25},
            completion_targets={"Dumbbell Curl": {"sets": 4, "reps": 12}},
            bilateral_exercises={"Dumbbell Curl"},
        )

        self.assertEqual(completed_report.loc[0, "Suggested_Target_Weight"], 13.25)
        self.assertIn("Increase (+1.25kg)", completed_report.loc[0, "Action_Plan"])

    def test_compute_progression_targets_holds_when_threshold_is_not_met(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 2, "Workout_Name": "Pull", "Exercise": "Deadlift", "Set_Index": 0, "Reps": 10, "Weight_kg": 120},
                {"Date": "2026-07-01", "Activity_ID": 2, "Workout_Name": "Pull", "Exercise": "Deadlift", "Set_Index": 1, "Reps": 12, "Weight_kg": 120},
                {"Date": "2026-07-01", "Activity_ID": 2, "Workout_Name": "Pull", "Exercise": "Deadlift", "Set_Index": 2, "Reps": 8, "Weight_kg": 120},
            ]
        )

        report = compute_progression_targets(df)

        self.assertEqual(len(report), 1)
        self.assertEqual(report.loc[0, "Suggested_Target_Weight"], 120.0)
        self.assertIn("Hold weight", report.loc[0, "Action_Plan"])

    def test_compute_progression_targets_skips_existing_activity_ids(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 0, "Reps": 12, "Weight_kg": 100},
                {"Date": "2026-07-02", "Activity_ID": 2, "Workout_Name": "Pull", "Exercise": "Deadlift", "Set_Index": 0, "Reps": 12, "Weight_kg": 120},
            ]
        )

        report = compute_progression_targets(df, existing_activity_ids=[1])

        self.assertEqual(len(report), 1)
        self.assertEqual(report.loc[0, "Activity_ID"], 2)

    def test_compute_progression_targets_preserves_exercise_order_and_start_time(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Workout_Start_Time": "2026-07-01 18:45:00", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Shoulder Press", "Exercise_Order": 1, "Set_Index": 1, "Reps": 10, "Weight_kg": 60},
                {"Date": "2026-07-01", "Workout_Start_Time": "2026-07-01 18:45:00", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Exercise_Order": 0, "Set_Index": 0, "Reps": 12, "Weight_kg": 100},
            ]
        )

        report = compute_progression_targets(df)

        self.assertEqual(report["Exercise"].tolist(), ["Bench Press", "Shoulder Press"])
        self.assertEqual(report["Exercise_Order"].tolist(), [0, 1])
        self.assertEqual(str(report.loc[0, "Workout_Start_Time"]), "2026-07-01 18:45:00")

    def test_compute_progression_targets_preserves_original_reps_and_sets(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 0, "Reps": 5, "Weight_kg": 100},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 1, "Reps": 5, "Weight_kg": 100},
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press", "Set_Index": 2, "Reps": 5, "Weight_kg": 100},
            ]
        )

        report = compute_progression_targets(df)

        self.assertEqual(report.loc[0, "Target_Reps"], 5)
        self.assertEqual(report.loc[0, "Target_Sets"], 3)

    def test_compute_progression_targets_recognizes_alternating_superset(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Upper", "Exercise": exercise, "Set_Index": idx, "Reps": 10, "Weight_kg": weight}
                for idx, (exercise, weight) in enumerate(
                    [
                        ("Bench Press", 100),
                        ("Dumbbell Row", 30),
                        ("Bench Press", 100),
                        ("Dumbbell Row", 30),
                        ("Bench Press", 100),
                        ("Dumbbell Row", 30),
                    ]
                )
            ]
        )

        report = compute_progression_targets(df).set_index("Exercise")

        self.assertEqual(report.loc["Bench Press", "Superset_Group"], "superset-1")
        self.assertEqual(report.loc["Dumbbell Row", "Superset_Group"], "superset-1")

    def test_compute_progression_targets_does_not_merge_consecutive_exercise_sets(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Upper", "Exercise": exercise, "Set_Index": idx, "Reps": 10, "Weight_kg": weight}
                for idx, (exercise, weight) in enumerate(
                    [
                        ("Bench Press", 100),
                        ("Bench Press", 100),
                        ("Dumbbell Row", 30),
                        ("Dumbbell Row", 30),
                    ]
                )
            ]
        )

        report = compute_progression_targets(df)

        self.assertTrue(report["Superset_Group"].isna().all())

    def test_compute_progression_targets_recognizes_superset_with_bilateral_sides(self):
        df = pd.DataFrame(
            [
                {"Date": "2026-07-01", "Activity_ID": 1, "Workout_Name": "Upper", "Exercise": exercise, "Set_Index": idx, "Reps": 10, "Weight_kg": weight}
                for idx, (exercise, weight) in enumerate(
                    [
                        ("Dumbbell Curl", 12),
                        ("Dumbbell Curl", 12),
                        ("Tricep Extension", 20),
                        ("Dumbbell Curl", 12),
                        ("Dumbbell Curl", 12),
                        ("Tricep Extension", 20),
                    ]
                )
            ]
        )

        report = compute_progression_targets(
            df,
            bilateral_exercises={"Dumbbell Curl"},
        ).set_index("Exercise")

        self.assertEqual(report.loc["Dumbbell Curl", "Superset_Group"], "superset-1")
        self.assertEqual(report.loc["Tricep Extension", "Superset_Group"], "superset-1")


if __name__ == "__main__":
    unittest.main()
