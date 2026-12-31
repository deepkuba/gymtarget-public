from __future__ import annotations

import unittest

from mcp_garmin_weight import McpGarminWeightService


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def get_body_composition(self, startdate, enddate):
        self.calls.append((startdate, enddate))
        return self.payload


class McpGarminWeightTests(unittest.TestCase):
    def test_returns_normalized_weight_and_body_composition_without_garmin_ids(self):
        client = FakeClient({
            "startDate": "2026-09-20",
            "endDate": "2026-09-24",
            "dateWeightList": [{
                "samplePk": 123,
                "calendarDate": "2026-09-23",
                "timestampGMT": 1790141400000,
                "weight": 70123,
                "weightDelta": -250,
                "bmi": 22.0,
                "bodyFat": 20.0,
                "bodyWater": 55.0,
                "boneMass": 3000,
                "muscleMass": 50000,
                "visceralFat": 7,
                "metabolicAge": 30,
                "physiqueRating": 5,
                "sourceType": "INDEX_SCALE",
            }],
            "totalAverage": {"weight": 70123, "bmi": 22.0, "muscleMass": 50000},
        })

        result = McpGarminWeightService().get(client, "2026-09-20", "2026-09-24")

        self.assertEqual(client.calls, [("2026-09-20", "2026-09-24")])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["measurements"][0]["weight_kg"], 70.123)
        self.assertEqual(result["measurements"][0]["weight_change_kg"], -0.25)
        self.assertEqual(result["measurements"][0]["muscle_mass_kg"], 50.0)
        self.assertEqual(result["measurements"][0]["bone_mass_kg"], 3.0)
        self.assertEqual(result["measurements"][0]["measured_at"], "2026-09-23T05:30:00Z")
        self.assertNotIn("samplePk", result["measurements"][0])
        self.assertEqual(result["averages"]["weight_kg"], 70.123)

    def test_rejects_invalid_or_unbounded_date_ranges(self):
        service = McpGarminWeightService()
        client = FakeClient({})
        for start, end in (
            ("23-09-2026", "2026-09-24"),
            ("20260923", "2026-09-24"),
            ("2026-09-25", "2026-09-24"),
            ("2025-01-01", "2026-09-24"),
        ):
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    service.get(client, start, end)
        self.assertEqual(client.calls, [])

    def test_rejects_unexpected_garmin_response(self):
        with self.assertRaisesRegex(RuntimeError, "unexpected weight response"):
            McpGarminWeightService().get(FakeClient([]), "2026-09-20", "2026-09-24")


if __name__ == "__main__":
    unittest.main()
