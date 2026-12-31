import unittest
from datetime import datetime, timezone

from garmin_fit_sdk import Decoder, Stream

from fit_workout_file import encode_strength_workout_fit, validate_workout_fit


class FitWorkoutFileTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{
            "exercise": "Barbell Bench Press",
            "app_exercise_id": "barbell_bench_press",
            "app_exercise_name": "Barbell Bench Press",
            "target_weight": 50.0,
            "reps": 8,
            "sets_count": 4,
            "rest_seconds": 180,
            "category": "BENCH_PRESS",
            "exercise_name": "BARBELL_BENCH_PRESS",
            "bilateral": False,
            "superset_group": None,
        }]

    def _decode(self, payload):
        messages, errors = Decoder(Stream.from_byte_array(bytearray(payload))).read()
        self.assertEqual(errors, [])
        return messages

    def test_encodes_strength_workout_with_titles_and_repeats(self):
        payload = encode_strength_workout_fit("Lift A", self.rows, description="Plan")

        summary = validate_workout_fit(payload)
        messages = self._decode(payload)

        self.assertEqual(summary.name, "Lift A")
        self.assertEqual(messages["file_id_mesgs"][0]["type"], "workout")
        self.assertEqual(messages["workout_mesgs"][0]["sub_sport"], "strength_training")
        self.assertEqual(messages["exercise_title_mesgs"][0]["wkt_step_name"], "Barbell Bench Press")
        self.assertEqual(messages["workout_step_mesgs"][-1]["duration_type"], "repeat_until_steps_cmplt")
        self.assertEqual(messages["workout_step_mesgs"][-1]["target_value"], 4)

    def test_identity_is_unique_even_when_generated_in_same_second(self):
        fixed_now = lambda: datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)

        first = self._decode(encode_strength_workout_fit("First", self.rows, now=fixed_now))
        second = self._decode(encode_strength_workout_fit("Second", self.rows, now=fixed_now))

        self.assertNotEqual(
            first["file_id_mesgs"][0]["serial_number"],
            second["file_id_mesgs"][0]["serial_number"],
        )

    def test_rejects_non_fit_or_non_workout_bytes(self):
        with self.assertRaisesRegex(ValueError, "valid FIT"):
            validate_workout_fit(b"not-fit")

    def test_translates_garmin_sled_pull_to_supported_fit_profile_value(self):
        payload = encode_strength_workout_fit(
            "Lift B",
            [{
                "exercise": "Sled Pull",
                "app_exercise_id": "sled_pull",
                "app_exercise_name": "Sled Pull",
                "target_weight": 50,
                "reps": 10,
                "sets_count": 3,
                "rest_seconds": 90,
                "category": "SLED",
                "exercise_name": "PULL\ufffc",
            }],
        )

        summary = validate_workout_fit(payload)
        messages = self._decode(payload)

        self.assertEqual(summary.name, "Lift B")
        self.assertEqual(
            messages["workout_step_mesgs"][0]["exercise_name"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
