import unittest
from datetime import datetime, timedelta, timezone

from companion_handoff import WorkoutHandoffStore


class WorkoutHandoffStoreTests(unittest.TestCase):
    def test_handoff_is_user_opaque_one_time_and_bounded(self):
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        store = WorkoutHandoffStore(ttl_seconds=60, now=lambda: now, max_bytes=20)

        created = store.create("alice", "Lift A.fit", b"fit-bytes")
        item = store.consume(created.token)

        self.assertEqual(item.username, "alice")
        self.assertEqual(item.filename, "Lift_A.fit")
        self.assertEqual(item.payload, b"fit-bytes")
        with self.assertRaises(FileNotFoundError):
            store.consume(created.token)
        with self.assertRaisesRegex(ValueError, "too large"):
            store.create("alice", "large.fit", b"x" * 21)

    def test_expired_handoff_cannot_be_consumed(self):
        current = [datetime(2026, 12, 8, tzinfo=timezone.utc)]
        store = WorkoutHandoffStore(ttl_seconds=5, now=lambda: current[0])
        created = store.create("alice", "Lift.fit", b"fit")
        current[0] += timedelta(seconds=6)

        with self.assertRaises(FileNotFoundError):
            store.consume(created.token)


if __name__ == "__main__":
    unittest.main()
