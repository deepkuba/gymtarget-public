from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from user_storage import UserStore
from workout_repository import WorkoutRepository


class WorkoutRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        users = root / "users"
        for username, marker in (("alice", "Alice Squat"), ("bob", "Bob Press")):
            user = users / username
            user.mkdir(parents=True)
            pd.DataFrame([
                {"Date": "2026-09-19", "Workout_Start_Time": "2026-09-19T10:00:00", "Activity_ID": 7, "Workout_Name": marker, "Exercise": marker, "Exercise_Order": 0, "Set_Index": 0, "Reps": 8, "Weight_kg": 10, "Forbidden_Health": "secret"},
                {"Date": "2026-09-18", "Workout_Start_Time": "2026-09-18T10:00:00", "Activity_ID": 6, "Workout_Name": "Older " + marker, "Exercise": marker, "Exercise_Order": 0, "Set_Index": 0, "Reps": 6, "Weight_kg": 12},
            ]).to_csv(user / "garmin_strength_history.csv", index=False)
        self.store = UserStore(users)
        self.store.initialize()
        self.repository = WorkoutRepository(root / ".mcp", default_page_size=1)

    def tearDown(self):
        self.temporary.cleanup()

    def test_history_page_contains_only_authenticated_users_workouts(self):
        page = self.repository.list_history(self.store.user_paths("alice"))
        self.assertIn("Alice", str(page))
        self.assertNotIn("Bob", str(page))
        self.assertIsNotNone(page["next_cursor"])

    def test_same_activity_id_resolves_independently_for_two_users(self):
        alice = self.repository.get_workout(self.store.user_paths("alice"), 7)
        bob = self.repository.get_workout(self.store.user_paths("bob"), 7)
        self.assertEqual(alice["workout_name"], "Alice Squat")
        self.assertEqual(bob["workout_name"], "Bob Press")

    def test_other_user_activity_id_is_indistinguishable_from_missing(self):
        self.assertIsNone(self.repository.get_workout(self.store.user_paths("alice"), 999))

    def test_cursor_cannot_be_replayed_by_another_user_or_query(self):
        cursor = self.repository.list_history(self.store.user_paths("alice"))["next_cursor"]
        with self.assertRaises(ValueError):
            self.repository.list_history(self.store.user_paths("bob"), cursor=cursor)
        with self.assertRaises(ValueError):
            self.repository.list_history(self.store.user_paths("alice"), cursor=cursor, page_size=2)

    def test_last_workout_is_most_recent_overall(self):
        latest = self.repository.get_last_workout(self.store.user_paths("alice"))
        self.assertEqual(latest["activity_id"], "7")

    def test_serializers_exclude_unapproved_columns(self):
        result = self.repository.get_workout(self.store.user_paths("alice"), 7)
        self.assertNotIn("Forbidden_Health", str(result))
        self.assertNotIn("secret", str(result))

    def test_performed_sets_expose_app_and_garmin_identities(self):
        path = self.store.user_paths("alice").history
        frame = pd.read_csv(path)
        frame.loc[frame["Activity_ID"] == 7, "App_Exercise_ID"] = "pectoral_machine_fly"
        frame.loc[frame["Activity_ID"] == 7, "App_Exercise_Name"] = "Pectoral Machine Fly"
        frame.loc[frame["Activity_ID"] == 7, "Garmin_Category"] = "FLYE"
        frame.loc[frame["Activity_ID"] == 7, "Garmin_Exercise_Name"] = "FLYE"
        frame.to_csv(path, index=False)

        performed = self.repository.get_last_workout(self.store.user_paths("alice"))["sets"][0]

        self.assertEqual(performed["exercise"], "Pectoral Machine Fly")
        self.assertEqual(performed["app_exercise_id"], "pectoral_machine_fly")
        self.assertEqual(performed["garmin_exercise_name"], "FLYE")

    def test_performed_sets_expose_user_scoped_muscle_groups(self):
        paths = self.store.user_paths("alice")
        paths.progression_settings.write_text(
            '{"muscle_groups":{"Alice Squat":{"primary":["Quadriceps","Gluteus Maximus"],"secondary":["Adductor Magnus"],"labels":["Legs"]}}}',
            encoding="utf-8",
        )

        performed = self.repository.get_last_workout(paths)["sets"][0]

        self.assertEqual(performed["primary_muscle_groups"], ["Quadriceps", "Gluteus Maximus"])
        self.assertEqual(performed["primary_muscle_group"], "Quadriceps")
        self.assertEqual(performed["secondary_muscle_groups"], ["Adductor Magnus"])
        self.assertEqual(performed["muscle_group_labels"], ["Legs"])

    def test_workout_accepts_integer_like_csv_routine_revision(self):
        path = self.store.user_paths("alice").history
        frame = pd.read_csv(path)
        latest = frame["Activity_ID"] == 7
        frame.loc[latest, "Routine_ID"] = "routine-a"
        frame.loc[latest, "Routine_Revision"] = 1
        frame.to_csv(path, index=False)

        performed = self.repository.get_workout(self.store.user_paths("alice"), 7)

        self.assertEqual(performed["sets"][0]["routine_revision"], 1)

    def test_integer_parser_identifies_fractional_routine_revision(self):
        with self.assertRaisesRegex(ValueError, "Routine_Revision must be a whole number"):
            self.repository._integer("1.5", "Routine_Revision")

    def test_assign_routine_updates_only_routine_reference_for_every_performed_set(self):
        paths = self.store.user_paths("alice")
        before = pd.read_csv(paths.history)

        assigned = self.repository.assign_routine(paths, 7, "routine_c", 1)

        after = pd.read_csv(paths.history)
        selected = after[after["Activity_ID"] == 7]
        self.assertEqual(assigned["activity_id"], "7")
        self.assertEqual(assigned["routine_id"], "routine_c")
        self.assertEqual(assigned["routine_revision"], 1)
        self.assertEqual(set(selected["Routine_ID"]), {"routine_c"})
        self.assertEqual(set(selected["Routine_Revision"]), {1})
        pd.testing.assert_frame_equal(
            before.drop(columns=["Routine_ID", "Routine_Revision"], errors="ignore"),
            after.drop(columns=["Routine_ID", "Routine_Revision"]),
            check_dtype=False,
        )

    def test_assign_routine_rejects_an_activity_outside_the_users_history(self):
        paths = self.store.user_paths("alice")
        with self.assertRaisesRegex(ValueError, "Workout not found"):
            self.repository.assign_routine(paths, 999, "routine_c", 1)


if __name__ == "__main__":
    unittest.main()
