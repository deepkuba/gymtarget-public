from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit

from mcp_config import McpConfig
from mcp_server import build_runtime, create_mcp_application


async def request(app, path, *, method="GET", body=b"", content_type=None, headers=()):
    parsed = urlsplit(path); sent = []; delivered = False
    headers = [(b"content-length", str(len(body)).encode()), *headers]
    if content_type: headers.append((b"content-type", content_type.encode()))
    async def receive():
        nonlocal delivered
        if delivered: return {"type": "http.disconnect"}
        delivered = True; return {"type": "http.request", "body": body, "more_body": False}
    async def send(message): sent.append(message)
    await app({"type": "http", "asgi": {"version": "3.0"}, "method": method, "scheme": "https",
        "path": parsed.path, "raw_path": parsed.path.encode(), "query_string": parsed.query.encode(),
        "headers": headers, "client": ("127.0.0.1", 1), "server": ("gym.example", 443)}, receive, send)
    return sent


class OAuthHttpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); root = Path(self.tmp.name); (root / "users" / "alice").mkdir(parents=True)
        config = McpConfig(data_dir=root, public_host="gym.example", issuer_url="https://gym.example", resource_url="https://gym.example/mcp")
        self.runtime = build_runtime(config); self.runtime.store.set_password("alice", "", "correct horse battery")
        _, self.app = create_mcp_application(self.runtime)

    def tearDown(self): self.tmp.cleanup()

    async def test_metadata_and_challenge_use_canonical_external_urls(self):
        response = await request(self.app, "/.well-known/oauth-authorization-server")
        payload = json.loads(response[1]["body"])
        self.assertEqual(payload["issuer"], "https://gym.example")
        self.assertEqual(payload["code_challenge_methods_supported"], ["S256"])
        challenge = await request(self.app, "/mcp", method="POST")
        headers = dict(challenge[0]["headers"])
        self.assertEqual(challenge[0]["status"], 401)
        self.assertIn(b"https://gym.example/.well-known/oauth-protected-resource", headers[b"www-authenticate"])

    async def test_complete_pkce_authorization_refresh_and_revocation(self):
        registration = await request(self.app, "/oauth/register", method="POST", content_type="application/json",
            body=json.dumps({"client_name": "Hosted Client", "redirect_uris": ["https://client.example/cb"]}).encode())
        client_id = json.loads(registration[1]["body"])["client_id"]
        verifier = "x" * 43
        pkce = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = urlencode({"response_type": "code", "client_id": client_id, "redirect_uri": "https://client.example/cb",
            "scope": "workouts:read workouts:sync", "state": "opaque-state", "code_challenge": pkce, "code_challenge_method": "S256"})
        query += "&resource=" + urlencode({"resource": "https://gym.example/mcp"}).split("=", 1)[1]
        page = await request(self.app, "/oauth/authorize?" + query)
        text = page[1]["body"].decode()
        page_headers = dict(page[0]["headers"])
        self.assertIn(b"form-action 'self' https://client.example", page_headers[b"content-security-policy"])
        self.assertIn("<title>Gym Target - Connect account</title>", text)
        self.assertIn("Gym Progress Analyzer", text)
        self.assertIn("class=\"oauth-card\"", text)
        self.assertIn("Read fitness data", text)
        import re
        transaction = re.search(r'name="transaction" value="([^"]+)', text).group(1)
        csrf = re.search(r'name="csrf" value="([^"]+)', text).group(1)
        approved = urlencode({"transaction": transaction, "csrf": csrf, "username": "alice",
            "password": "correct horse battery", "decision": "approve"}).encode()
        redirect = await request(self.app, "/oauth/authorize", method="POST", content_type="application/x-www-form-urlencoded", body=approved)
        redirect_headers = dict(redirect[0]["headers"])
        self.assertNotIn(b"form-action 'self'", redirect_headers[b"content-security-policy"])
        location = dict(redirect[0]["headers"])[b"location"].decode(); code = parse_qs(urlsplit(location).query)["code"][0]
        exchanged = await request(self.app, "/oauth/token", method="POST", content_type="application/x-www-form-urlencoded",
            body=urlencode({"grant_type": "authorization_code", "client_id": client_id, "redirect_uri": "https://client.example/cb",
                "code": code, "code_verifier": verifier, "resource": "https://gym.example/mcp"}).encode())
        tokens = json.loads(exchanged[1]["body"]); self.assertTrue(tokens["access_token"].startswith("gym_oat_"))
        self.assertEqual(tokens["resource"], "https://gym.example/mcp")
        principal = self.runtime.oauth.verify_access_token(tokens["access_token"])
        self.assertEqual(principal.username, "alice")
        revoked = await request(self.app, "/oauth/revoke", method="POST", content_type="application/x-www-form-urlencoded",
            body=urlencode({"token": tokens["access_token"]}).encode())
        self.assertEqual(revoked[0]["status"], 200)
        self.assertIsNone(self.runtime.oauth.verify_access_token(tokens["access_token"]))

    async def test_failed_login_does_not_expire_authorization_request(self):
        _, transaction, csrf = await self._authorization_transaction()
        rejected = await self._approve(transaction, csrf, "wrong password")
        self.assertEqual(rejected[0]["status"], 401)

        approved = await self._approve(transaction, csrf, "correct horse battery")
        self.assertEqual(approved[0]["status"], 302)
        self.assertIn(b"code=", dict(approved[0]["headers"])[b"location"])

    async def test_password_check_does_not_block_event_loop(self):
        _, transaction, csrf = await self._authorization_transaction()
        started = threading.Event()
        release = threading.Event()
        original = self.runtime.store.authenticate

        def slow_authenticate(username, password):
            started.set()
            release.wait(timeout=2)
            return original(username, password)

        self.runtime.store.authenticate = slow_authenticate
        approval = asyncio.create_task(self._approve(transaction, csrf, "correct horse battery"))
        try:
            await asyncio.wait_for(asyncio.to_thread(started.wait, 1), timeout=1.5)
            health = await asyncio.wait_for(request(self.app, "/healthz"), timeout=0.2)
            self.assertEqual(health[0]["status"], 200)
        finally:
            release.set()
            await approval

    async def _authorization_transaction(self):
        registration = await request(self.app, "/oauth/register", method="POST", content_type="application/json",
            body=json.dumps({"client_name": "Hosted Client", "redirect_uris": ["https://client.example/cb"]}).encode())
        client_id = json.loads(registration[1]["body"])["client_id"]
        verifier = "x" * 43
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = urlencode({"response_type": "code", "client_id": client_id, "redirect_uri": "https://client.example/cb",
            "scope": "workouts:read", "state": "state", "code_challenge": challenge,
            "code_challenge_method": "S256", "resource": "https://gym.example/mcp"})
        page = await request(self.app, "/oauth/authorize?" + query)
        import re
        text = page[1]["body"].decode()
        return (client_id, re.search(r'name="transaction" value="([^"]+)', text).group(1),
                re.search(r'name="csrf" value="([^"]+)', text).group(1))

    async def _approve(self, transaction, csrf, password):
        body = urlencode({"transaction": transaction, "csrf": csrf, "username": "alice",
            "password": password, "decision": "approve"}).encode()
        return await request(self.app, "/oauth/authorize", method="POST",
            content_type="application/x-www-form-urlencoded", body=body)


if __name__ == "__main__": unittest.main()
