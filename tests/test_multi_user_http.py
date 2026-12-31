from __future__ import annotations

import re
import threading
import unittest
from base64 import b64encode
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from unittest.mock import patch

import app
import pandas as pd
from analysis_core import load_garmin_exercise_mappings
from user_storage import UserStore


class MultiUserHttpTests(unittest.TestCase):
    def test_anatomy_asset_requires_authentication_and_is_served_as_png(self):
        with TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            asset_path = root / "anatomy-muscles-front.png"
            asset_path.write_bytes(b"\x89PNG\r\n\x1a\npreview")
            webp_path = root / "start.webp"
            webp_path.write_bytes(b"RIFFpreviewWEBP")
            store = UserStore(root / "users", legacy_username="alice")
            store.initialize()

            with (
                patch("app.USER_STORE", store),
                patch.dict(app.APP_STATES, {}, clear=True),
                patch.dict(
                    app.PUBLIC_ASSETS,
                    {
                        "anatomy-muscles-front.png": asset_path,
                        "exercises/bench-press/start.webp": webp_path,
                    },
                    clear=True,
                ),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.GymRequestHandler)
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()
                url = f"http://127.0.0.1:{server.server_port}/assets/anatomy-muscles-front.png"
                try:
                    with self.assertRaises(HTTPError) as raised:
                        urlopen(url, timeout=5)
                    self.assertEqual(raised.exception.code, 401)

                    request = Request(
                        url,
                        headers={"Authorization": self._authorization("alice", "")},
                    )
                    with urlopen(request, timeout=5) as response:
                        self.assertEqual(response.headers["Content-Type"], "image/png")
                        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                        self.assertEqual(response.read(), asset_path.read_bytes())

                    webp_request = Request(
                        f"http://127.0.0.1:{server.server_port}/assets/exercises/bench-press/start.webp",
                        headers={"Authorization": self._authorization("alice", "")},
                    )
                    with urlopen(webp_request, timeout=5) as response:
                        self.assertEqual(response.headers["Content-Type"], "image/webp")
                        self.assertEqual(response.read(), webp_path.read_bytes())
                finally:
                    server.shutdown()
                    server.server_close()
                    server_thread.join(timeout=5)

    def test_force_refresh_action_requests_full_garmin_refresh(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            user_dir = users_dir / "alice"
            user_dir.mkdir(parents=True)
            store = UserStore(users_dir)
            store.initialize()
            report_df = pd.DataFrame(
                [{"Activity_ID": 1, "Date": "2026-08-01", "Exercise": "Squat"}]
            )

            with (
                patch("app.USER_STORE", store),
                patch.dict(app.APP_STATES, {}, clear=True),
                patch("app.connect_garmin", return_value=object()) as connect,
                patch("app.sync_strength_history_from_client", return_value=report_df) as sync,
                patch("app._rebuild_progression_cache_from_history", return_value=report_df),
                patch("app._settings_page", return_value="<html>settings</html>"),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.GymRequestHandler)
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()
                base_url = f"http://127.0.0.1:{server.server_port}"
                try:
                    self._post(
                        base_url + "/sync",
                        "alice",
                        "",
                        {"force_refresh": "1"},
                    )
                finally:
                    server.shutdown()
                    server.server_close()
                    server_thread.join(timeout=5)

            sync.assert_called_once()
            sync_args, sync_kwargs = sync.call_args
            self.assertEqual(sync_args, (connect.return_value, user_dir / "garmin_strength_history.csv"))
            self.assertTrue(sync_kwargs["force_refresh"])
            self.assertEqual(sync_kwargs["user_mappings"], {})
            self.assertTrue(callable(sync_kwargs["routine_lookup"]))

    def test_first_authenticated_request_syncs_garmin_once(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            user_dir = users_dir / "alice"
            tokens_dir = user_dir / "garminconnect_tokens"
            tokens_dir.mkdir(parents=True)
            (tokens_dir / "oauth1_token.json").write_text("{}", encoding="utf-8")
            store = UserStore(users_dir)
            store.initialize()
            report_df = pd.DataFrame(
                [{
                    "Date": pd.Timestamp("2026-08-01"),
                    "Activity_ID": 1,
                    "Workout_Name": "Day",
                    "Exercise": "Squat",
                    "Performed_Sets_Log": "10kg x [8]",
                }]
            )

            with (
                patch("app.USER_STORE", store),
                patch.dict(app.APP_STATES, {}, clear=True),
                patch("app.connect_garmin", return_value=object()) as connect,
                patch("app.sync_strength_history_from_client", return_value=report_df) as sync,
                patch("app._rebuild_progression_cache_from_history", return_value=report_df) as rebuild,
                patch("app._read_dashboard_data", return_value=report_df),
                patch("app._settings_page", return_value="<html>settings</html>"),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.GymRequestHandler)
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()
                base_url = f"http://127.0.0.1:{server.server_port}"
                try:
                    self._request(base_url + "/settings", "alice", "")
                    self._request(base_url + "/settings", "alice", "")
                finally:
                    server.shutdown()
                    server.server_close()
                    server_thread.join(timeout=5)
                state = app.APP_STATES["alice"]

            connect.assert_called_once_with(
                use_cached_tokens=True,
                token_dir=tokens_dir,
            )
            sync.assert_called_once()
            sync_args, sync_kwargs = sync.call_args
            self.assertEqual(sync_args, (connect.return_value, user_dir / "garmin_strength_history.csv"))
            self.assertEqual(sync_kwargs["user_mappings"], {})
            self.assertTrue(callable(sync_kwargs["routine_lookup"]))
            rebuild.assert_called_once_with(store.user_paths("alice"))
            self.assertIsNotNone(state.last_sync_at)

    def test_automatic_sync_failure_does_not_block_login_or_repeat(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            tokens_dir = users_dir / "alice" / "garminconnect_tokens"
            tokens_dir.mkdir(parents=True)
            (tokens_dir / "token.json").write_text("{}", encoding="utf-8")
            store = UserStore(users_dir)
            store.initialize()

            with (
                patch("app.USER_STORE", store),
                patch.dict(app.APP_STATES, {}, clear=True),
                patch("app.connect_garmin", side_effect=RuntimeError("offline")) as connect,
                patch("app._read_dashboard_data", return_value=pd.DataFrame()),
                patch("app._settings_page", return_value="<html>settings</html>"),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.GymRequestHandler)
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()
                base_url = f"http://127.0.0.1:{server.server_port}"
                try:
                    self._request(base_url + "/settings", "alice", "")
                    self._request(base_url + "/settings", "alice", "")
                finally:
                    server.shutdown()
                    server.server_close()
                    server_thread.join(timeout=5)
                state = app.APP_STATES["alice"]

            connect.assert_called_once()
            self.assertIn("Automatic Garmin sync failed", state.notice)

    def test_history_download_is_scoped_to_authenticated_user(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            for username, exercise in (("alice", "Squat"), ("bob", "Bench Press")):
                user_dir = users_dir / username
                user_dir.mkdir(parents=True)
                pd.DataFrame(
                    [{
                        "Date": "2026-08-01",
                        "Activity_ID": 1,
                        "Workout_Name": "Day",
                        "Exercise": exercise,
                        "Set_Index": 0,
                        "Reps": 8,
                        "Weight_kg": 10,
                    }]
                ).to_csv(user_dir / "garmin_strength_history.csv", index=False)
            store = UserStore(users_dir)
            store.initialize()

            with patch("app.USER_STORE", store), patch.dict(app.APP_STATES, {}, clear=True):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.GymRequestHandler)
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()
                base_url = f"http://127.0.0.1:{server.server_port}"
                try:
                    request = Request(
                        base_url + "/export-history",
                        headers={"Authorization": self._authorization("alice", "")},
                    )
                    with urlopen(request, timeout=5) as response:
                        body = response.read().decode("utf-8")
                        self.assertEqual(response.headers["Content-Type"], "text/plain; charset=utf-8")
                        self.assertIn('attachment; filename="workout-history.txt"', response.headers["Content-Disposition"])
                    self.assertIn("Squat", body)
                    self.assertNotIn("Bench Press", body)
                finally:
                    server.shutdown()
                    server.server_close()
                    server_thread.join(timeout=5)

    def test_account_password_rename_and_delete_flow(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            alice_dir = users_dir / "alice"
            alice_dir.mkdir(parents=True)
            (alice_dir / "progression_settings.json").write_text("{}", encoding="utf-8")
            store = UserStore(users_dir)
            store.initialize()

            with (
                patch("app.USER_STORE", store),
                patch("app._exercise_mapping_rows", return_value=([], "No data")),
                patch.dict(app.APP_STATES, {}, clear=True),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.GymRequestHandler)
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()
                base_url = f"http://127.0.0.1:{server.server_port}"
                try:
                    settings = self._request(base_url + "/settings", "alice", "").decode("utf-8")
                    token = re.search(r'name="account_token" value="([^"]+)"', settings).group(1)

                    self._post(
                        base_url + "/garmin-mappings",
                        "alice",
                        "",
                        {
                            "mapping_token": token,
                            "mapping_row_count": "1",
                            "mapping_exercise_0": "Bench Press",
                            "mapping_category_0": "BENCH_PRESS",
                            "mapping_exercise_name_0": "BARBELL_BENCH_PRESS",
                        },
                    )
                    self.assertEqual(
                        load_garmin_exercise_mappings(
                            alice_dir / "progression_settings.json"
                        )["Bench Press"]["exerciseName"],
                        "BARBELL_BENCH_PRESS",
                    )

                    self._post(
                        base_url + "/account-password",
                        "alice",
                        "",
                        {"account_token": token, "current_password": "", "new_password": "secret phrase"},
                    )
                    self._assert_unauthorized(base_url + "/browse", "alice", "")
                    self._request(base_url + "/browse", "alice", "secret phrase")
                    overview = self._request(base_url + "/overview", "alice", "secret phrase")
                    self.assertIn(b"Training overview", overview)

                    self._post(
                        base_url + "/account-username",
                        "alice",
                        "secret phrase",
                        {
                            "account_token": token,
                            "current_password": "secret phrase",
                            "new_username": "bob",
                        },
                    )
                    self.assertFalse(alice_dir.exists())
                    self.assertTrue((users_dir / "bob" / "progression_settings.json").exists())
                    self._request(base_url + "/browse", "bob", "secret phrase")

                    deleted = self._post(
                        base_url + "/delete-account",
                        "bob",
                        "secret phrase",
                        {
                            "account_token": token,
                            "current_password": "secret phrase",
                            "confirm_username": "bob",
                        },
                    )
                    self.assertIn(b"Account deleted", deleted)
                    self.assertFalse((users_dir / "bob").exists())
                    self._assert_unauthorized(base_url + "/browse", "bob", "secret")
                finally:
                    server.shutdown()
                    server.server_close()
                    server_thread.join(timeout=5)

    @staticmethod
    def _authorization(username: str, password: str) -> str:
        token = b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    def _request(self, url: str, username: str, password: str) -> bytes:
        request = Request(url, headers={"Authorization": self._authorization(username, password)})
        with urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            return response.read()

    def _post(
        self,
        url: str,
        username: str,
        password: str,
        values: dict[str, str],
    ) -> bytes:
        request = Request(
            url,
            data=urlencode(values).encode("utf-8"),
            headers={
                "Authorization": self._authorization(username, password),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        with urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            return response.read()

    def _assert_unauthorized(self, url: str, username: str, password: str) -> None:
        with self.assertRaises(HTTPError) as raised:
            self._request(url, username, password)
        self.assertEqual(raised.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
