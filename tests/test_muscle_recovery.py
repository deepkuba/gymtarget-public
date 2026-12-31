from __future__ import annotations

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from muscle_recovery import compute_muscle_rest_timers


UTC = ZoneInfo("UTC")


class MuscleRecoveryTests(unittest.TestCase):
    def test_primary_and_secondary_exposures_use_separate_linear_windows(self):
        history = pd.DataFrame([
            {
                "Activity_ID": 7,
                "Workout_Start_Time": "2026-12-05 12:00:00",
                "Exercise": "Bench Press",
                "App_Exercise_Name": "Bench Press",
                "Set_Role": "required",
            },
        ])
        mappings = {
            "Bench Press": {
                "primary": ["Pectoralis Major"],
                "secondary": ["Triceps Brachii"],
            }
        }

        result = compute_muscle_rest_timers(
            history, mappings, as_of=datetime(2026, 12, 6, 12, tzinfo=UTC)
        )
        timers = {item["muscle_group"]: item for item in result["items"]}

        self.assertEqual(timers["Pectoralis Major"]["score"], 50)
        self.assertEqual(timers["Pectoralis Major"]["target_hours"], 48)
        self.assertEqual(timers["Pectoralis Major"]["exposure"], "primary")
        self.assertEqual(timers["Pectoralis Major"]["hours_remaining"], 24.0)
        self.assertEqual(timers["Triceps Brachii"]["score"], 100)
        self.assertEqual(timers["Triceps Brachii"]["target_hours"], 24)

    def test_warmups_and_future_workouts_do_not_reset_timers(self):
        history = pd.DataFrame([
            {
                "Activity_ID": 7,
                "Workout_Start_Time": "2026-12-06 11:00:00",
                "Exercise": "Squat",
                "Set_Role": "warmup",
            },
            {
                "Activity_ID": 8,
                "Workout_Start_Time": "2026-12-07 11:00:00",
                "Exercise": "Squat",
                "Set_Role": "work",
            },
        ])
        mappings = {"Squat": {"primary": ["Quadriceps"], "secondary": []}}

        result = compute_muscle_rest_timers(
            history, mappings, as_of=datetime(2026, 12, 6, 12, tzinfo=UTC)
        )

        self.assertEqual(result["items"][0]["score"], 100)
        self.assertIsNone(result["items"][0]["last_exposure_at"])

    def test_most_restrictive_recent_exposure_controls_the_timer(self):
        history = pd.DataFrame([
            {
                "Activity_ID": 7,
                "Workout_Start_Time": "2026-12-05 00:00:00",
                "Exercise": "Triceps Pushdown",
                "Set_Role": "work",
            },
            {
                "Activity_ID": 8,
                "Workout_Start_Time": "2026-12-06 06:00:00",
                "Exercise": "Bench Press",
                "Set_Role": "optional",
            },
        ])
        mappings = {
            "Triceps Pushdown": {"primary": ["Triceps Brachii"], "secondary": []},
            "Bench Press": {"primary": ["Pectoralis Major"], "secondary": ["Triceps Brachii"]},
        }

        result = compute_muscle_rest_timers(
            history, mappings, as_of=datetime(2026, 12, 6, 12, tzinfo=UTC)
        )
        triceps = next(item for item in result["items"] if item["muscle_group"] == "Triceps Brachii")

        self.assertEqual(triceps["score"], 25)
        self.assertEqual(triceps["exposure"], "secondary")
        self.assertEqual(triceps["source_exercise"], "Bench Press")
        self.assertEqual(triceps["hours_remaining"], 18.0)

    def test_untrained_mapped_muscles_start_at_one_hundred(self):
        result = compute_muscle_rest_timers(
            pd.DataFrame(),
            {"Row": {"primary": ["Latissimus Dorsi"], "secondary": ["Biceps Brachii"]}},
            as_of=datetime(2026, 12, 6, 12, tzinfo=UTC),
        )

        self.assertEqual(
            [(item["muscle_group"], item["score"]) for item in result["items"]],
            [("Biceps Brachii", 100), ("Latissimus Dorsi", 100)],
        )


if __name__ == "__main__":
    unittest.main()
