from __future__ import annotations

import unittest

from exercise_identity import (
    EXERCISE_CATALOG,
    canonical_exercise_id,
    canonical_exercise_name,
    resolve_exercise_identity,
    routine_garmin_identity_compatible,
)


class ExerciseIdentityTests(unittest.TestCase):
    def test_routine_garmin_compatibility_does_not_create_global_alias(self):
        self.assertTrue(routine_garmin_identity_compatible("box_squat", "weighted_squat"))
        self.assertEqual(canonical_exercise_id("Weighted Squat"), "weighted_squat")

    def test_polish_and_english_names_share_canonical_identity(self):
        self.assertEqual(
            canonical_exercise_id("Wyciskanie sztangi na ławce płaskiej"),
            "barbell_bench_press",
        )
        self.assertEqual(canonical_exercise_id("Barbell Bench Press"), "barbell_bench_press")
        self.assertEqual(
            canonical_exercise_name("Wyciskanie sztangi na ławce płaskiej"),
            "Barbell Bench Press",
        )

    def test_side_specific_polish_row_names_share_one_exercise_identity(self):
        self.assertEqual(
            canonical_exercise_id("Wiosłowanie hantlem — prawa strona"),
            "alternating_dumbbell_row",
        )
        self.assertEqual(
            canonical_exercise_id("Wiosłowanie hantlem — lewa strona"),
            "alternating_dumbbell_row",
        )

    def test_every_catalog_alias_resolves_to_its_language_neutral_id(self):
        for exercise_id, (canonical_name, aliases) in EXERCISE_CATALOG.items():
            with self.subTest(exercise_id=exercise_id):
                self.assertEqual(canonical_exercise_id(canonical_name), exercise_id)
                self.assertEqual(canonical_exercise_id(exercise_id), exercise_id)
                for alias in aliases:
                    self.assertEqual(canonical_exercise_id(alias), exercise_id)

    def test_imported_polish_metadata_is_canonicalized(self):
        self.assertEqual(
            resolve_exercise_identity(
                metadata={
                    "app_exercise_id": "wyciskanie_sztangi_na_lawce_plaskiej",
                    "app_exercise_name": "Wyciskanie sztangi na ławce płaskiej",
                },
                garmin_category="BENCH_PRESS",
                garmin_exercise_name="BARBELL_BENCH_PRESS",
            ),
            ("barbell_bench_press", "Barbell Bench Press"),
        )


if __name__ == "__main__":
    unittest.main()
