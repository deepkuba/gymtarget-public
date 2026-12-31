from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app
from user_storage import UserStore


class PublicSourceTests(unittest.TestCase):
    def test_account_creation_does_not_import_a_predefined_training_plan(self):
        with TemporaryDirectory() as temporary:
            store = UserStore(Path(temporary) / "users", legacy_username="sample")
            store.initialize()
            self.assertFalse(store.user_paths("sample").routines.exists())
            store.initialize()
            self.assertFalse(store.user_paths("sample").routines.exists())

    def test_companion_handoff_uses_explicit_origin_for_remote_installation(self):
        handler = object.__new__(app.GymRequestHandler)
        handler.headers = {"Host": "fitness.example"}
        with patch.object(app, "PUBLIC_BASE_URL", ""):
            with self.assertRaisesRegex(ValueError, "GYM_PUBLIC_BASE_URL"):
                handler._companion_public_base_url()
        with patch.object(app, "PUBLIC_BASE_URL", "https://fitness.example"):
            self.assertEqual(handler._companion_public_base_url(), "https://fitness.example")

    def test_loopback_handoff_remains_available_for_local_development(self):
        handler = object.__new__(app.GymRequestHandler)
        handler.headers = {"Host": "127.0.0.1:8000"}
        with patch.object(app, "PUBLIC_BASE_URL", ""):
            self.assertEqual(handler._companion_public_base_url(), "http://127.0.0.1:8000")
