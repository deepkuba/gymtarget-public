from __future__ import annotations

import unittest

from mcp_garmin_activities import McpGarminActivitiesService


class FakeActivitiesClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def get_activities_by_date(self, start: str, end: str):
        self.calls.append((start, end))
        return [
            {
                "activityId": 10,
                "activityName": "Evening Run",
                "startTimeLocal": "2026-12-05 18:30:00",
                "activityType": {"typeKey": "running"},
                "duration": 2_730.0,
                "distance": 8_120.0,
                "calories": 612.0,
                "averageHR": 151.0,
                "maxHR": 174.0,
                "aerobicTrainingEffect": 3.4,
                "anaerobicTrainingEffect": 0.8,
                "activityTrainingLoad": 121.5,
            },
            {
                "activityId": 11,
                "activityName": "Push Day",
                "startTimeLocal": "2026-12-04 18:30:00",
                "activityType": {"typeKey": "strength_training"},
                "duration": 3_600.0,
            },
        ]


class McpGarminActivitiesServiceTests(unittest.TestCase):
    def test_lists_minimized_non_strength_activity_context(self):
        client = FakeActivitiesClient()

        result = McpGarminActivitiesService().list(client, "2026-12-01", "2026-12-06")

        self.assertEqual(client.calls, [("2026-12-01", "2026-12-06")])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["activities"], [{
            "activity_id": "10",
            "name": "Evening Run",
            "activity_type": "running",
            "started_at": "2026-12-05 18:30:00",
            "duration_minutes": 45.5,
            "distance_km": 8.12,
            "calories": 612.0,
            "average_heart_rate_bpm": 151.0,
            "max_heart_rate_bpm": 174.0,
            "aerobic_training_effect": 3.4,
            "anaerobic_training_effect": 0.8,
            "training_load": 121.5,
        }])

    def test_rejects_invalid_or_excessive_date_ranges(self):
        service = McpGarminActivitiesService()
        client = FakeActivitiesClient()

        with self.assertRaisesRegex(ValueError, "from_date"):
            service.list(client, "01-12-2026", "2026-12-06")
        with self.assertRaisesRegex(ValueError, "must not be after"):
            service.list(client, "2026-12-06", "2026-12-01")
        with self.assertRaisesRegex(ValueError, "90 days"):
            service.list(client, "2026-01-01", "2026-12-06")

    def test_rejects_clients_without_date_activity_support(self):
        with self.assertRaisesRegex(RuntimeError, "does not support"):
            McpGarminActivitiesService().list(object(), "2026-12-01", "2026-12-06")


if __name__ == "__main__":
    unittest.main()
