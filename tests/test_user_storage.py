from __future__ import annotations

import json
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from user_storage import InvalidUsername, UserStore


class UserStoreTests(unittest.TestCase):
    def test_admin_created_folder_accepts_empty_password_until_user_changes_it(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "alice").mkdir(parents=True)
            store = UserStore(users_dir)

            self.assertTrue(store.authenticate("alice", ""))
            self.assertEqual(stat.S_IMODE((users_dir / "alice").stat().st_mode), 0o700)
            self.assertFalse(store.authenticate("alice", "wrong"))

            store.set_password("alice", "", "correct horse battery")

            self.assertFalse(store.authenticate("alice", ""))
            self.assertTrue(store.authenticate("alice", "correct horse battery"))
            access_text = (users_dir / "alice" / "access.json").read_text(encoding="utf-8")
            self.assertNotIn("correct horse", access_text)
            self.assertEqual(json.loads(access_text)["algorithm"], "pbkdf2_sha256")

    def test_initialize_moves_legacy_data_and_tokens_into_first_user(self):
        with TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            data_dir = root / "data"
            state_dir = root / "state"
            users_dir = data_dir / "users"
            data_dir.mkdir()
            token_dir = state_dir / "garminconnect_tokens"
            token_dir.mkdir(parents=True)
            for filename in (
                "garmin_strength_history.csv",
                "suggested_progression.csv",
                "progression_settings.json",
            ):
                (data_dir / filename).write_text(filename, encoding="utf-8")
            (token_dir / "oauth1_token.json").write_text("token", encoding="utf-8")

            store = UserStore(
                users_dir,
                legacy_data_dir=data_dir,
                legacy_state_dir=state_dir,
                legacy_username="sample",
                legacy_password="legacy-pass",
            )
            store.initialize()
            paths = store.user_paths("sample")

            self.assertEqual(paths.history.read_text(encoding="utf-8"), "garmin_strength_history.csv")
            self.assertEqual(paths.progression_cache.read_text(encoding="utf-8"), "suggested_progression.csv")
            self.assertEqual(paths.progression_settings.read_text(encoding="utf-8"), "progression_settings.json")
            self.assertEqual((paths.garmin_tokens / "oauth1_token.json").read_text(encoding="utf-8"), "token")
            self.assertTrue(store.authenticate("sample", "legacy-pass"))
            self.assertFalse(data_dir.joinpath("garmin_strength_history.csv").exists())
            self.assertFalse(token_dir.exists())

            store.initialize()
            self.assertTrue(store.authenticate("sample", "legacy-pass"))

    def test_user_paths_are_isolated(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "alice").mkdir(parents=True)
            (users_dir / "bob").mkdir()
            store = UserStore(users_dir)

            alice = store.user_paths("alice")
            bob = store.user_paths("bob")

            self.assertNotEqual(alice.root, bob.root)
            self.assertEqual(alice.history.parent, alice.root)
            self.assertEqual(bob.garmin_tokens.parent, bob.root)

    def test_migration_never_overwrites_existing_user_data(self):
        with TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            data_dir = root / "data"
            users_dir = data_dir / "users"
            user_dir = users_dir / "sample"
            user_dir.mkdir(parents=True)
            (data_dir / "progression_settings.json").write_text("legacy", encoding="utf-8")
            destination = user_dir / "progression_settings.json"
            destination.write_text("current", encoding="utf-8")

            store = UserStore(users_dir, legacy_data_dir=data_dir, legacy_username="sample")

            with self.assertRaises(FileExistsError):
                store.initialize()
            self.assertEqual(destination.read_text(encoding="utf-8"), "current")
            self.assertEqual(
                (data_dir / "progression_settings.json").read_text(encoding="utf-8"),
                "legacy",
            )
            self.assertFalse((users_dir / ".migration-complete").exists())

    def test_user_can_rename_and_delete_account_with_current_password(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "alice").mkdir(parents=True)
            store = UserStore(users_dir)
            store.initialize()
            store.set_password("alice", "", "secret phrase")
            (users_dir / "alice" / "progression_settings.json").write_text("{}", encoding="utf-8")

            store.rename_user("alice", "secret phrase", "alice-renamed")

            self.assertFalse((users_dir / "alice").exists())
            self.assertTrue((users_dir / "alice-renamed" / "progression_settings.json").exists())
            self.assertTrue(store.authenticate("alice-renamed", "secret phrase"))
            with self.assertRaises(PermissionError):
                store.delete_user("alice-renamed", "wrong", "alice-renamed")

            store.delete_user("alice-renamed", "secret phrase", "alice-renamed")
            self.assertFalse((users_dir / "alice-renamed").exists())

            store.initialize()
            self.assertEqual(store.list_users(), [])

    def test_usernames_reject_path_traversal_and_case_collisions(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "Alice").mkdir(parents=True)
            store = UserStore(users_dir)

            for username in ("../alice", ".", "name/child", " name", ""):
                with self.assertRaises(InvalidUsername):
                    store.user_paths(username)
            with self.assertRaises(FileExistsError):
                store.rename_user("Alice", "", "alice")


if __name__ == "__main__":
    unittest.main()
