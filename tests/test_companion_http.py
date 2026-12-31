import threading
import unittest
from tempfile import TemporaryDirectory
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

import app
from companion_handoff import WorkoutHandoffStore
from user_storage import UserStore


class CompanionHttpTests(unittest.TestCase):
    def test_editor_offers_local_companion_action(self):
        markup = app._render_workout_editor(
            "A",
            "Lift A",
            [{
                "exercise": "Barbell Bench Press",
                "app_exercise_id": "barbell_bench_press",
                "app_exercise_name": "Barbell Bench Press",
                "target_weight": 50,
                "reps": 8,
                "sets_count": 4,
                "rest_seconds": 180,
                "category": "BENCH_PRESS",
                "exercise_name": "BARBELL_BENCH_PRESS",
            }],
        )
        self.assertIn('formaction="/send-workout-companion"', markup)
        self.assertIn("Open Garmin companion", markup)

    def test_download_handoff_needs_no_account_password_and_is_one_time(self):
        with TemporaryDirectory() as tmp:
            store = UserStore(f"{tmp}/users")
            store.initialize()
            handoffs = WorkoutHandoffStore()
            handoff = handoffs.create("alice", "Lift A.fit", b"fit-bytes")
            with patch("app.USER_STORE", store), patch("app.COMPANION_HANDOFFS", handoffs):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.GymRequestHandler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                url = f"http://127.0.0.1:{server.server_port}/companion-download/{handoff.token}"
                try:
                    with urlopen(url, timeout=5) as response:
                        self.assertEqual(response.read(), b"fit-bytes")
                        self.assertEqual(response.headers["Cache-Control"], "no-store")
                        self.assertIn("Lift_A.fit", response.headers["Content-Disposition"])
                    with self.assertRaises(HTTPError) as second:
                        urlopen(url, timeout=5)
                    self.assertEqual(second.exception.code, 404)
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
