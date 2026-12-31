from __future__ import annotations

import unittest

from mcp_garmin_workouts import McpGarminWorkoutService
from workout_drafts import WorkoutDraftStore


def strength_detail(workout_id=42, name="Upper"):
    return {
        "workoutId": workout_id, "workoutName": name, "description": "Plan",
        "sportType": {"sportTypeId": 5, "sportTypeKey": "strength_training"},
        "workoutSegments": [{"workoutSteps": [{
            "numberOfIterations": 3,
            "workoutSteps": [
                {"stepType": {"stepTypeKey": "interval"}, "description": "Bench Press - 3x8 at 50kg",
                 "category": "BENCH_PRESS", "exerciseName": "BARBELL_BENCH_PRESS", "weightValue": 50,
                 "endConditionValue": 8},
                {"stepType": {"stepTypeKey": "rest"}, "endConditionValue": 90},
            ],
        }]}],
    }


class FakeClient:
    def __init__(self):
        self.workouts = [strength_detail(), {"workoutId": 99, "workoutName": "Run", "sportType": {"sportTypeKey": "running"}}]
        self.deleted = []
        self.updated = []
        self.client = self
        self.garmin_workouts = "/workout-service"

    def get_workouts(self, start, limit): return self.workouts[start:start + limit]
    def get_workout_by_id(self, workout_id): return strength_detail(workout_id)
    def delete_workout(self, workout_id): self.deleted.append(workout_id)
    def put(self, service, path, *, json, api):
        self.updated.append((service, path, json, api))
        return json


class McpGarminWorkoutTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.service = McpGarminWorkoutService(WorkoutDraftStore())

    def test_list_and_get_return_bounded_normalized_plans(self):
        page = self.service.list(self.client, page_size=1)
        self.assertEqual(page["workouts"][0]["workout_id"], 42)
        self.assertEqual(page["next_cursor"], "1")
        detail = self.service.get(self.client, "42")
        self.assertEqual(detail["exercises"][0]["name"], "Bench Press")
        self.assertNotIn("workoutSegments", detail)

    def test_update_requires_confirmation_and_rebuilds_validated_strength_payload(self):
        authored = {"title": "Upper revised", "description": "Plan", "exercises": [{
            "name": "Bench Press", "category": "BENCH_PRESS", "exercise_name": "BARBELL_BENCH_PRESS",
            "sets": 4, "reps": 6, "weight_kg": 55,
        }]}
        with self.assertRaises(ValueError):
            self.service.update(self.client, "42", authored, allowed_mappings={("BENCH_PRESS", "BARBELL_BENCH_PRESS")}, confirm=False)
        result = self.service.update(self.client, "42", authored,
            allowed_mappings={("BENCH_PRESS", "BARBELL_BENCH_PRESS")}, confirm=True)
        self.assertEqual(result, {"status": "updated", "workout_id": 42, "workout_name": "Upper revised"})
        self.assertEqual(self.client.updated[0][1], "/workout-service/workout/42")
        self.assertEqual(self.client.updated[0][2]["workoutId"], 42)

    def test_delete_requires_confirmation_and_existing_user_workout(self):
        with self.assertRaises(ValueError): self.service.delete(self.client, "42", confirm=False)
        result = self.service.delete(self.client, "42", confirm=True)
        self.assertEqual(result, {"status": "deleted", "workout_id": 42, "workout_name": "Upper"})
        self.assertEqual(self.client.deleted, [42])
        with self.assertRaises(ValueError): self.service.delete(self.client, "777", confirm=True)


if __name__ == "__main__": unittest.main()
