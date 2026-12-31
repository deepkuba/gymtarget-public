from __future__ import annotations

import unittest

import pandas as pd

from muscle_metrics import compute_muscle_group_metrics


class MuscleMetricsTests(unittest.TestCase):
    def test_aggregates_primary_and_secondary_sets_per_workout_and_week(self):
        history = pd.DataFrame(
            [
                {"Activity_ID": 1, "Date": "2026-11-30", "Workout_Start_Time": "2026-11-30T18:00:00", "Workout_Name": "Push", "Exercise": "Bench Press"},
                {"Activity_ID": 1, "Date": "2026-11-30", "Workout_Start_Time": "2026-11-30T18:00:00", "Workout_Name": "Push", "Exercise": "Bench Press"},
                {"Activity_ID": 2, "Date": "2026-12-02", "Workout_Start_Time": "2026-12-02T18:00:00", "Workout_Name": "Arms", "Exercise": "Triceps Pushdown"},
                {"Activity_ID": 2, "Date": "2026-12-02", "Workout_Start_Time": "2026-12-02T18:00:00", "Workout_Name": "Arms", "Exercise": "Unknown Lift"},
            ]
        )
        mappings = {
            "Bench Press": {"primary": ["Pectoralis Major", "Triceps"], "secondary": ["Front Deltoid"], "labels": ["Chest", "Arms"]},
            "Triceps Pushdown": {"primary": ["Triceps"], "secondary": [], "labels": ["Arms"]},
        }

        result = compute_muscle_group_metrics(history, mappings)

        self.assertEqual(result["workouts"][0]["activity_id"], "1")
        self.assertEqual(
            result["workouts"][0]["muscle_groups"],
            [
                {"muscle_group": "Front Deltoid", "primary_sets": 0, "secondary_sets": 2, "total_sets": 2},
                {"muscle_group": "Pectoralis Major", "primary_sets": 2, "secondary_sets": 0, "total_sets": 2},
                {"muscle_group": "Triceps", "primary_sets": 2, "secondary_sets": 0, "total_sets": 2},
            ],
        )
        self.assertEqual(
            result["workouts"][0]["general_labels"],
            [{"label": "Arms", "set_count": 2}, {"label": "Chest", "set_count": 2}],
        )
        self.assertEqual(result["workouts"][1]["unmapped_set_count"], 1)
        week = result["weeks"][0]
        self.assertEqual(week["week_start"], "2026-11-30")
        self.assertEqual(week["week_end"], "2026-12-06")
        self.assertEqual(
            next(item for item in week["muscle_groups"] if item["muscle_group"] == "Triceps"),
            {"muscle_group": "Triceps", "primary_sets": 3, "secondary_sets": 0, "total_sets": 3},
        )
        self.assertEqual(week["unmapped_set_count"], 1)
        self.assertEqual(
            week["general_labels"],
            [{"label": "Arms", "set_count": 3}, {"label": "Chest", "set_count": 2}],
        )

    def test_filters_inclusively_by_date(self):
        history = pd.DataFrame(
            [
                {"Activity_ID": 1, "Date": "2026-11-30", "Workout_Start_Time": "2026-11-30", "Workout_Name": "Old", "Exercise": "Squat"},
                {"Activity_ID": 2, "Date": "2026-12-01", "Workout_Start_Time": "2026-12-01", "Workout_Name": "Today", "Exercise": "Squat"},
            ]
        )
        result = compute_muscle_group_metrics(
            history,
            {"Squat": {"primary": ["Quadriceps", "Gluteus Maximus"], "secondary": ["Adductor Magnus"]}},
            from_date="2026-12-01",
            to_date="2026-12-01",
        )
        self.assertEqual([item["activity_id"] for item in result["workouts"]], ["2"])
