from __future__ import annotations

import base64
import hashlib
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp_oauth import OAuthError, OAuthRegistry


def challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class OAuthRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.registry = OAuthRegistry(Path(self.tmp.name) / ".mcp", now=lambda: datetime(2026, 9, 23, tzinfo=timezone.utc))
        self.client = self.registry.register_client({
            "client_name": "Test client", "redirect_uris": ["https://client.example/callback"],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_dcr_rejects_unsafe_redirect_uris_and_unknown_grants(self):
        for uri in ("http://example.com/cb", "https://user@example.com/cb", "https://example.com/cb#x",
                    "https://*.example.com/cb", "https://example.com/cb\r\nx-test: injected"):
            with self.subTest(uri=uri), self.assertRaises(OAuthError):
                self.registry.register_client({"redirect_uris": [uri]})
        with self.assertRaises(OAuthError):
            self.registry.register_client({"redirect_uris": ["https://example.com/cb"], "grant_types": ["client_credentials"]})

    def test_unknown_and_dependent_scopes_are_rejected(self):
        with self.assertRaises(OAuthError):
            self.registry._scopes({"health:read"})
        with self.assertRaises(OAuthError):
            self.registry._scopes({"workouts:sync"})

    def test_code_exchange_pkce_rotation_and_reuse_detection(self):
        verifier = "v" * 43
        code = self.registry.issue_code("alice", self.client["client_id"], "https://client.example/callback", {"workouts:read"}, challenge(verifier), "https://localhost/mcp")
        issued = self.registry.exchange_code(code, self.client["client_id"], "https://client.example/callback", verifier, "https://localhost/mcp")
        with self.assertRaises(OAuthError):
            self.registry.exchange_code(code, self.client["client_id"], "https://client.example/callback", verifier, "https://localhost/mcp")
        principal = self.registry.verify_access_token(issued["access_token"])
        self.assertEqual((principal.username, principal.scopes), ("alice", frozenset({"workouts:read"})))
        rotated = self.registry.rotate_refresh_token(issued["refresh_token"], self.client["client_id"], "https://localhost/mcp")
        with self.assertRaises(OAuthError):
            self.registry.rotate_refresh_token(issued["refresh_token"], self.client["client_id"], "https://localhost/mcp")
        self.assertIsNone(self.registry.verify_access_token(rotated["access_token"]))

    def test_registry_never_stores_plaintext_credentials(self):
        verifier = "secret-verifier-value-that-is-long-enough-123456"
        code = self.registry.issue_code("alice", self.client["client_id"], "https://client.example/callback", {"workouts:read"}, challenge(verifier), "https://localhost/mcp")
        tokens = self.registry.exchange_code(code, self.client["client_id"], "https://client.example/callback", verifier, "https://localhost/mcp")
        raw = (Path(self.tmp.name) / ".mcp" / "oauth.json").read_text()
        for secret in (code, verifier, tokens["access_token"], tokens["refresh_token"]):
            self.assertNotIn(secret, raw)
        self.assertEqual(json.loads(raw)["schema_version"], 1)


if __name__ == "__main__":
    unittest.main()
