from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from routines import RoutineStore, compare_routine_workouts


class RoutineStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.path = Path(self.temporary.name) / "routines.json"
        self.store = RoutineStore(self.path)
        self.exercises = [
            {"name": "Squat", "app_exercise_id": "squat", "sets": 4, "optional": False, "superset_group": None},
            {"name": "Calf Raise", "app_exercise_id": "calf_raise", "sets": 3, "optional": True, "superset_group": "A1"},
        ]

    def tearDown(self):
        self.temporary.cleanup()

    def test_update_creates_revision_and_preserves_old_revision(self):
        created = self.store.create("A", self.exercises)
        updated = self.store.update(created["routine_id"], "A Prime", [
            {**self.exercises[0], "sets": 5},
        ])

        self.assertEqual(updated["revision"], 2)
        self.assertEqual(self.store.get(created["routine_id"], revision=1)["exercises"], self.exercises)
        self.assertEqual(self.store.get(created["routine_id"])["name"], "A Prime")
        self.assertEqual(self.store.get(created["routine_id"])["exercises"][0]["sets"], 5)

    def test_polish_exercise_slug_is_normalized_to_language_neutral_id(self):
        routine = self.store.create(
            "A",
            [{
                "name": "Wyciskanie sztangi na ławce płaskiej",
                "app_exercise_id": "wyciskanie_sztangi_na_lawce_plaskiej",
                "sets": 4,
            }],
        )

        self.assertEqual(routine["exercises"][0]["app_exercise_id"], "barbell_bench_press")
        self.assertEqual(routine["exercises"][0]["name"], "Barbell Bench Press")

    def test_legacy_polish_routine_names_are_returned_in_canonical_english(self):
        self.path.write_text(json.dumps({
            "schema_version": 1,
            "routines": [{
                "routine_id": "routine_a",
                "current_revision": 1,
                "revisions": [{
                    "revision": 1,
                    "name": "A",
                    "created_at": "2026-12-01T00:00:00+00:00",
                    "exercises": [{
                        "name": "Martwy ciąg",
                        "app_exercise_id": "barbell_deadlift",
                        "sets": 4,
                        "superset_group": None,
                        "optional": False,
                    }],
                }],
            }],
            "planned_workouts": [],
        }), encoding="utf-8")

        routine = self.store.get("routine_a", revision=1)

        self.assertEqual(routine["revision"], 1)
        self.assertEqual(routine["exercises"][0]["name"], "Barbell Deadlift")

    def test_records_planned_workout_against_exact_revision(self):
        routine = self.store.create("A", self.exercises)
        self.store.record_plan(
            workout_id="42",
            workout_name="Lift A",
            routine_id=routine["routine_id"],
            routine_revision=1,
            exercises=[{"app_exercise_id": "squat", "sets": 4, "reps": 8, "weight_kg": 100}],
        )
        self.store.update(routine["routine_id"], "A", [{**self.exercises[0], "sets": 5}])

        plan = self.store.find_plan(workout_id="42")
        self.assertEqual(plan["routine_revision"], 1)
        self.assertEqual(self.store.get(plan["routine_id"], revision=plan["routine_revision"])["exercises"][0]["sets"], 4)

    def test_difference_is_informative_and_includes_required_optional_and_added_sets(self):
        result = compare_routine_workouts(
            self.exercises,
            planned=[
                {"app_exercise_id": "squat", "sets": 3},
                {"app_exercise_id": "curl", "sets": 2},
            ],
            realized=[
                {"app_exercise_id": "squat", "sets": 4},
                {"app_exercise_id": "calf_raise", "sets": 1},
            ],
        )

        squat = next(item for item in result["exercises"] if item["app_exercise_id"] == "squat")
        calf = next(item for item in result["exercises"] if item["app_exercise_id"] == "calf_raise")
        curl = next(item for item in result["exercises"] if item["app_exercise_id"] == "curl")
        self.assertEqual((squat["routine_required_sets"], squat["planned_sets"], squat["realized_sets"]), (4, 3, 4))
        self.assertEqual(calf["routine_optional_sets"], 3)
        self.assertEqual(curl["routine_sets"], 0)
        self.assertFalse(result["matches_routine"])

    def test_difference_reports_one_missing_weighted_sit_up_set(self):
        result = compare_routine_workouts(
            [{"name": "Weighted Sit Up", "app_exercise_id": "weighted_sit_up", "sets": 3}],
            realized=[{"name": "Weighted Sit Up", "app_exercise_id": "weighted_sit_up", "sets": 2}],
        )

        sit_up = result["exercises"][0]
        self.assertEqual(sit_up["routine_required_sets"], 3)
        self.assertEqual(sit_up["realized_sets"], 2)
        self.assertFalse(result["matches_routine"])

    def test_optional_sets_cannot_compensate_for_missing_required_sets(self):
        routine = [
            {"name": "Bench Press", "app_exercise_id": "bench_press", "sets": 2},
            {"name": "Bench Press", "app_exercise_id": "bench_press", "sets": 2, "optional": True},
        ]
        result = compare_routine_workouts(
            routine,
            realized=[
                {"app_exercise_id": "bench_press", "sets": 1, "set_role": "required"},
                {"app_exercise_id": "bench_press", "sets": 3, "set_role": "optional"},
                {"app_exercise_id": "bench_press", "sets": 1, "set_role": "warmup"},
            ],
        )

        bench = result["exercises"][0]
        self.assertEqual(bench["realized_sets"], 4)
        self.assertEqual(bench["realized_required_sets"], 1)
        self.assertEqual(bench["realized_optional_sets"], 3)
        self.assertFalse(result["matches_routine"])

    def test_required_and_optional_sets_match_independently(self):
        routine = [
            {"name": "Bench Press", "app_exercise_id": "bench_press", "sets": 2},
            {"name": "Bench Press", "app_exercise_id": "bench_press", "sets": 2, "optional": True},
        ]
        result = compare_routine_workouts(
            routine,
            realized=[
                {"app_exercise_id": "bench_press", "sets": 2, "set_role": "required"},
                {"app_exercise_id": "bench_press", "sets": 1, "set_role": "optional"},
            ],
        )

        self.assertTrue(result["matches_routine"])
