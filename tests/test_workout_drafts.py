from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from workout_drafts import WorkoutDraftStore


class FakeClient:
    def __init__(self):
        self.uploaded = []

    def get_workouts(self, start, limit):
        return []

    def upload_workout(self, payload):
        self.uploaded.append(payload)
        return {"workoutId": 42}


class WorkoutDraftTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 9, 20, tzinfo=timezone.utc)
        self.store = WorkoutDraftStore(now=lambda: self.now)
        self.workout = {"title": "Leg Day", "description": "Plan", "exercises": [{
            "name": "Squat", "category": "SQUAT", "exercise_name": "BARBELL_BACK_SQUAT",
            "sets": 3, "reps": 8, "weight_kg": 100.0, "rest_seconds": 90,
        }]}
        self.allowed = {("SQUAT", "BARBELL_BACK_SQUAT")}

    def test_valid_authored_workout_returns_exact_preview_and_user_bound_draft(self):
        preview = self.store.create("alice", "g1", self.workout, allowed_mappings=self.allowed, existing_names=set())
        self.assertEqual(preview["previewed_name"], "Leg Day")
        with self.assertRaises(FileNotFoundError):
            self.store.upload(preview["draft_id"], username="bob", generation_id="g1", allow_upload=True, confirm_upload=True, client=FakeClient())

    def test_explicit_app_identity_is_embedded_in_each_garmin_work_step(self):
        workout = {**self.workout, "exercises": [{
            **self.workout["exercises"][0],
            "name": "Flye",
            "app_exercise_id": "pectoral_machine_fly",
            "app_exercise_name": "Pectoral Machine Fly",
            "category": "FLYE",
            "exercise_name": "FLYE",
        }]}
        preview = self.store.create(
            "alice", "g1", workout,
            allowed_mappings={("FLYE", "FLYE")}, existing_names=set(),
        )
        step = preview["workout"]["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"][0]
        self.assertIn("GT_ID=pectoral_machine_fly", step["description"])
        self.assertIn("GT_NAME=Pectoral Machine Fly", step["description"])
        self.assertEqual(step["category"], "FLYE")
        self.assertEqual(step["exerciseName"], "FLYE")

    def test_polish_exercise_name_uses_canonical_english_identity(self):
        workout = {**self.workout, "exercises": [{
            **self.workout["exercises"][0],
            "name": "Wyciskanie sztangi na ławce płaskiej",
            "category": "BENCH_PRESS",
            "exercise_name": "BARBELL_BENCH_PRESS",
        }]}
        preview = self.store.create(
            "alice", "g1", workout,
            allowed_mappings={("BENCH_PRESS", "BARBELL_BENCH_PRESS")},
            existing_names=set(),
        )

        step = preview["workout"]["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"][0]
        self.assertTrue(step["description"].startswith("Barbell Bench Press - 3x8 at 100kg\n"))
        self.assertIn("GT_ID=barbell_bench_press", step["description"])
        self.assertIn("GT_NAME=Barbell Bench Press", step["description"])

    def test_unknown_polish_label_uses_language_neutral_garmin_identity(self):
        workout = {**self.workout, "exercises": [{
            **self.workout["exercises"][0],
            "name": "Wyciskanie hantli nad głowę",
            "category": "SHOULDER_PRESS",
            "exercise_name": "DUMBBELL_SHOULDER_PRESS",
        }]}
        preview = self.store.create(
            "alice", "g1", workout,
            allowed_mappings={("SHOULDER_PRESS", "DUMBBELL_SHOULDER_PRESS")},
            existing_names=set(),
        )

        step = preview["workout"]["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"][0]
        self.assertIn("GT_ID=dumbbell_shoulder_press", step["description"])
        self.assertIn("GT_NAME=Dumbbell Shoulder Press", step["description"])

    def test_routine_reference_and_difference_are_embedded_without_enforcing_match(self):
        workout = {
            **self.workout,
            "routine_id": "routine_a",
            "routine_revision": 3,
            "routine_exercises": [
                {"name": "Squat", "app_exercise_id": "squat", "sets": 4, "optional": False, "superset_group": None},
            ],
        }
        preview = self.store.create(
            "alice", "g1", workout,
            allowed_mappings=self.allowed, existing_names=set(),
        )

        step = preview["workout"]["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"][0]
        self.assertIn("GT_ROUTINE_ID=routine_a", step["description"])
        self.assertIn("GT_ROUTINE_REVISION=3", step["description"])
        self.assertFalse(preview["routine_difference"]["matches_routine"])

    def test_unknown_fields_and_nonfinite_numbers_are_rejected(self):
        invalid = {**self.workout, "unknown": True}
        with self.assertRaises(ValueError):
            self.store.create("alice", "g1", invalid, allowed_mappings=self.allowed, existing_names=set())

    def test_read_shape_is_accepted_after_removing_server_generated_id(self):
        editable = {
            "name": "Leg Day",
            "description": "Plan",
            "sport_type": "strength_training",
            "exercises": self.workout["exercises"],
        }

        preview = self.store.create(
            "alice", "g1", editable,
            allowed_mappings=self.allowed, existing_names=set(),
        )

        self.assertEqual(preview["previewed_name"], "Leg Day")

    def test_validation_error_identifies_the_invalid_field_path(self):
        invalid = {
            "name": "Leg Day",
            "sport_type": "strength_training",
            "exercises": [{**self.workout["exercises"][0], "sets": 0}],
        }

        with self.assertRaisesRegex(ValueError, r"workout\.exercises\[0\]\.sets"):
            self.store.create(
                "alice", "g1", invalid,
                allowed_mappings=self.allowed, existing_names=set(),
            )
        invalid = {**self.workout, "exercises": [{**self.workout["exercises"][0], "weight_kg": float("nan")}]}
        with self.assertRaises(ValueError):
            self.store.create("alice", "g1", invalid, allowed_mappings=self.allowed, existing_names=set())

    def test_draft_expires_and_replacement_generation_cannot_access_it(self):
        preview = self.store.create("alice", "g1", self.workout, allowed_mappings=self.allowed, existing_names=set())
        with self.assertRaises(FileNotFoundError):
            self.store.upload(preview["draft_id"], username="alice", generation_id="g2", allow_upload=True, confirm_upload=True, client=FakeClient())
        self.now += timedelta(minutes=31)
        with self.assertRaises(ValueError):
            self.store.upload(preview["draft_id"], username="alice", generation_id="g1", allow_upload=True, confirm_upload=True, client=FakeClient())

    def test_successful_upload_consumes_draft_once(self):
        preview = self.store.create("alice", "g1", self.workout, allowed_mappings=self.allowed, existing_names=set())
        client = FakeClient()
        result = self.store.upload(preview["draft_id"], username="alice", generation_id="g1", allow_upload=True, confirm_upload=True, client=client)
        self.assertEqual(result["workout_id"], 42)
        with self.assertRaises(ValueError):
            self.store.upload(preview["draft_id"], username="alice", generation_id="g1", allow_upload=True, confirm_upload=True, client=client)
        self.assertEqual(len(client.uploaded), 1)


if __name__ == "__main__":
    unittest.main()
