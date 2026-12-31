from __future__ import annotations

import unittest
from datetime import datetime, timezone

from workout_naming import resolve_workout_name, strip_generated_suffix


class WorkoutNamingTests(unittest.TestCase):
    NOW = datetime(2026, 9, 20, 10, tzinfo=timezone.utc)

    def test_available_base_name_is_unchanged(self):
        self.assertEqual(resolve_workout_name("Upper Body", set(), now=self.NOW), "Upper Body")

    def test_conflict_adds_utc_ddmm_suffix(self):
        self.assertEqual(resolve_workout_name("Upper Body", {"Upper Body"}, now=self.NOW), "Upper Body - 2009")

    def test_dated_conflict_uses_first_available_counter(self):
        names = {"Upper Body", "Upper Body - 2009", "Upper Body - 2009 (2)"}
        self.assertEqual(resolve_workout_name("Upper Body", names, now=self.NOW), "Upper Body - 2009 (3)")

    def test_generated_suffix_is_stripped_before_editing_or_resolving(self):
        self.assertEqual(strip_generated_suffix("Upper Body - 2009 (3)"), "Upper Body")

    def test_base_is_truncated_without_truncating_suffix(self):
        result = resolve_workout_name("x" * 100, {"x" * 100}, now=self.NOW)
        self.assertEqual(len(result), 100)
        self.assertTrue(result.endswith(" - 2009"))


if __name__ == "__main__":
    unittest.main()
