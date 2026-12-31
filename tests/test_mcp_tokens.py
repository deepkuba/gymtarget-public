from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp_tokens import McpTokenRegistry
from user_storage import UserStore


class McpTokenRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        users = root / "users"
        (users / "alice").mkdir(parents=True)
        self.store = UserStore(users)
        self.store.initialize()
        self.registry = McpTokenRegistry(root / ".mcp")

    def tearDown(self):
        self.temporary.cleanup()

    def _secure_account(self):
        self.store.set_password("alice", "", "correct horse battery")

    def test_mcp_token_is_shown_once_and_stored_only_as_verifier(self):
        self._secure_account()
        token = self.registry.create(self.store, "alice", "correct horse battery")
        stored = self.registry.path.read_text(encoding="utf-8")
        self.assertNotIn(token, stored)
        self.assertNotIn(token.rsplit("_", 1)[1], stored)
        self.assertEqual(self.registry.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.registry.verify(token).username, "alice")

    def test_mcp_token_does_not_encode_username_or_path(self):
        self._secure_account()
        token = self.registry.create(self.store, "alice", "correct horse battery")
        self.assertNotIn("alice", token)
        self.assertNotIn("/", token)

    def test_replacement_invalidates_previous_token_atomically(self):
        self._secure_account()
        first = self.registry.create(self.store, "alice", "correct horse battery")
        second = self.registry.create(self.store, "alice", "correct horse battery")
        self.assertIsNone(self.registry.verify(first))
        self.assertIsNotNone(self.registry.verify(second))
        self.assertFalse(self.registry.verify(second).allow_garmin_upload)

    def test_empty_password_account_cannot_create_mcp_token(self):
        with self.assertRaises(ValueError):
            self.registry.create(self.store, "alice", "")

    def test_upload_permission_defaults_off_and_enable_requires_password(self):
        self._secure_account()
        token = self.registry.create(self.store, "alice", "correct horse battery")
        with self.assertRaises(PermissionError):
            self.registry.set_upload_policy(self.store, "alice", True)
        self.registry.set_upload_policy(
            self.store, "alice", True, current_password="correct horse battery"
        )
        self.assertTrue(self.registry.verify(token).allow_garmin_upload)
        self.registry.set_upload_policy(self.store, "alice", False)
        self.assertFalse(self.registry.verify(token).allow_garmin_upload)

    def test_revoke_is_immediate(self):
        self._secure_account()
        token = self.registry.create(self.store, "alice", "correct horse battery")
        self.assertTrue(self.registry.revoke("alice"))
        self.assertIsNone(self.registry.verify(token))
        self.assertEqual(json.loads(self.registry.path.read_text(encoding="utf-8"))["tokens"], {})


if __name__ == "__main__":
    unittest.main()
