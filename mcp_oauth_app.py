from __future__ import annotations

import asyncio
import html
import json
import threading
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from mcp_config import McpConfig
from mcp_oauth import KNOWN_SCOPES, OAuthError, OAuthRegistry
from user_storage import UserStore


SECURITY_HEADERS = [
    (b"cache-control", b"no-store"), (b"pragma", b"no-cache"),
    (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer"),
]
PAGE_CSP = b"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"
REDIRECT_CSP = b"default-src 'none'; frame-ancestors 'none'"
SCOPE_DETAILS = {
    "workouts:read": ("Read fitness data", "View workouts, progression targets, exercise mappings, weight, and available body-composition metrics."),
    "workouts:sync": ("Sync workout history", "Fetch new strength workouts from your connected Garmin account."),
    "workouts:draft": ("Create workout drafts", "Validate and prepare workout previews without uploading them."),
    "garmin:upload": ("Manage Garmin workouts", "Create, update, or delete planned workouts after explicit confirmation."),
}


class OAuthApplication:
    def __init__(self, inner: Any, config: McpConfig, registry: OAuthRegistry, users: UserStore) -> None:
        self.inner, self.config, self.registry, self.users = inner, config, registry, users
        self._registration_attempts: dict[str, deque[float]] = defaultdict(deque)
        self._login_attempts: dict[str, deque[float]] = defaultdict(deque)
        self._rate_lock = threading.Lock()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        path, method = scope.get("path", ""), scope.get("method", "GET")
        if path == "/healthz":
            await self._response(send, 200, b"ok", b"text/plain; charset=utf-8"); return
        if path not in {"/.well-known/oauth-protected-resource", "/.well-known/oauth-authorization-server",
                        "/oauth/register", "/oauth/authorize", "/oauth/token", "/oauth/revoke"}:
            await self.inner(scope, receive, send); return
        try:
            if method == "GET" and path == "/.well-known/oauth-protected-resource":
                await self._json(send, 200, {"resource": self.config.resource_url,
                    "authorization_servers": [self.config.issuer_url], "scopes_supported": sorted(KNOWN_SCOPES)}); return
            if method == "GET" and path == "/.well-known/oauth-authorization-server":
                base = self.config.issuer_url
                await self._json(send, 200, {"issuer": base, "authorization_endpoint": base + "/oauth/authorize",
                    "token_endpoint": base + "/oauth/token", "revocation_endpoint": base + "/oauth/revoke",
                    "registration_endpoint": base + "/oauth/register", "response_types_supported": ["code"],
                    "grant_types_supported": ["authorization_code", "refresh_token"],
                    "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
                    "scopes_supported": sorted(KNOWN_SCOPES)}); return
            if method == "POST" and path == "/oauth/register":
                self._check_registration_rate(scope)
                headers = {k.lower(): v for k, v in scope.get("headers", [])}
                if not headers.get(b"content-type", b"").lower().startswith(b"application/json"):
                    raise OAuthError("invalid_client_metadata", "JSON client metadata is required.")
                body = await self._body(scope, receive, 16_384)
                await self._json(send, 201, self.registry.register_client(json.loads(body or b"{}"))); return
            if method == "GET" and path == "/oauth/authorize":
                await self._authorize_get(scope, send); return
            if method == "POST" and path == "/oauth/authorize":
                await self._authorize_post(scope, receive, send); return
            if method == "POST" and path == "/oauth/token":
                await self._token(scope, receive, send); return
            if method == "POST" and path == "/oauth/revoke":
                form = await self._form(scope, receive); self.registry.revoke_token(self._one(form, "token"));
                await self._response(send, 200, b"", b"application/json"); return
            await self._error(send, 405, "invalid_request", "Method not allowed.")
        except OAuthError as exc:
            await self._error(send, 400, exc.error, exc.description)
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            await self._error(send, 400, "invalid_request", "The OAuth request is invalid.")

    async def _authorize_get(self, scope: dict, send: Any) -> None:
        query = parse_qs(scope.get("query_string", b"").decode("ascii"), keep_blank_values=True, max_num_fields=20)
        if self._one(query, "response_type") != "code": raise OAuthError("unsupported_response_type")
        client_id, redirect = self._one(query, "client_id"), self._one(query, "redirect_uri")
        resource = self._one(query, "resource")
        if resource != self.config.resource_url: raise OAuthError("invalid_target")
        requested = self._one(query, "scope", "workouts:read").split()
        client, scopes = self.registry.validate_authorization(client_id, redirect, requested,
            self._one(query, "code_challenge"), self._one(query, "code_challenge_method"))
        request = {"client_id": client_id, "redirect_uri": redirect, "scopes": sorted(scopes),
            "code_challenge": self._one(query, "code_challenge"), "resource": resource,
            "state": self._one(query, "state", "")}
        handle, csrf = self.registry.create_transaction(request, ttl_seconds=self.config.oauth_transaction_ttl_seconds)
        host = urlsplit(redirect).hostname or "client"
        redirect_parts = urlsplit(redirect)
        redirect_origin = f"{redirect_parts.scheme}://{redirect_parts.netloc}"
        page_csp = ("default-src 'none'; style-src 'unsafe-inline'; form-action 'self' "
                    f"{redirect_origin}; frame-ancestors 'none'").encode("ascii")
        scope_rows = "".join(
            f"<li><span class=\"scope-icon\" aria-hidden=\"true\">✓</span><span><strong>{html.escape(SCOPE_DETAILS[item][0])}</strong>"
            f"<small>{html.escape(SCOPE_DETAILS[item][1])}</small></span></li>" for item in sorted(scopes)
        )
        page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Gym Target - Connect account</title>
<style>
:root {{ color-scheme: dark; --bg:#0d1117; --panel:#161b22; --muted:#8b949e; --border:#30363d; --text:#e6edf3; --accent:#1f6feb; --accent-hover:#2f81f7; }}
* {{ box-sizing:border-box; }} body {{ margin:0; min-height:100vh; display:grid; place-items:center; padding:24px; background:var(--bg); color:var(--text); font:15px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
.oauth-shell {{ width:min(100%,520px); }} .brand {{ display:flex; align-items:center; gap:12px; margin:0 0 18px; font-weight:700; font-size:16px; }}
.brand-mark {{ display:grid; place-items:center; width:36px; height:36px; border-radius:8px; background:var(--accent); color:white; font-size:20px; }}
.oauth-card {{ padding:28px; border:1px solid var(--border); border-radius:10px; background:var(--panel); box-shadow:0 16px 48px rgba(0,0,0,.28); }}
h1 {{ margin:0 0 8px; font-size:24px; line-height:1.25; }} .intro {{ margin:0 0 22px; color:var(--muted); }} .client {{ color:var(--text); font-weight:600; }}
h2 {{ margin:22px 0 10px; font-size:14px; }} ul {{ margin:0; padding:0; list-style:none; border:1px solid var(--border); border-radius:8px; overflow:hidden; }}
li {{ display:flex; gap:11px; padding:12px 14px; }} li+li {{ border-top:1px solid var(--border); }} .scope-icon {{ color:#3fb950; font-weight:700; }} small {{ display:block; margin-top:2px; color:var(--muted); }}
form {{ margin-top:22px; }} label {{ display:block; margin:0 0 14px; font-weight:600; }} input {{ width:100%; margin-top:6px; padding:10px 12px; border:1px solid var(--border); border-radius:6px; background:var(--bg); color:var(--text); font:inherit; }}
input:focus {{ outline:2px solid rgba(47,129,247,.35); border-color:var(--accent-hover); }} .actions {{ display:flex; flex-direction:row-reverse; gap:10px; margin-top:22px; }}
button {{ min-height:40px; padding:8px 16px; border:1px solid var(--border); border-radius:6px; color:white; background:var(--accent); font:inherit; font-size:14px; font-weight:600; cursor:pointer; }} button:hover {{ background:var(--accent-hover); }}
.secondary {{ margin-right:auto; background:#21262d; color:var(--text); }} .secondary:hover {{ background:#30363d; }} .privacy {{ margin:18px 0 0; color:var(--muted); font-size:12px; text-align:center; }}
@media (max-width:520px) {{ body {{ padding:14px; place-items:start center; }} .oauth-card {{ padding:21px; }} .actions {{ flex-direction:column; }} button,.secondary {{ width:100%; margin:0; }} }}
</style></head><body><main class="oauth-shell"><div class="brand"><span class="brand-mark" aria-hidden="true">G</span>Gym Progress Analyzer</div>
<section class="oauth-card"><h1>Connect {html.escape(client['client_name'])}</h1>
<p class="intro"><span class="client">{html.escape(client['client_name'])}</span> wants to access your Gym account. After approval, you will return to <strong>{html.escape(host)}</strong>.</p>
<h2>This connection will be able to:</h2><ul>{scope_rows}</ul>
<form method="post" action="/oauth/authorize"><input type="hidden" name="transaction" value="{handle}"><input type="hidden" name="csrf" value="{csrf}">
<label>Gym username<input name="username" required autocomplete="username" autofocus></label>
<label>Access pass<input name="password" type="password" required autocomplete="current-password"></label>
<div class="actions"><button name="decision" value="approve" type="submit">Approve and continue</button><button class="secondary" name="decision" value="deny" type="submit">Cancel</button></div></form></section>
<p class="privacy">Your access pass is used only to approve this connection and is never shared with the client.</p></main></body></html>"""
        await self._response(send, 200, page.encode(), b"text/html; charset=utf-8", csp=page_csp)

    async def _authorize_post(self, scope: dict, receive: Any, send: Any) -> None:
        form = await self._form(scope, receive)
        transaction, csrf = self._one(form, "transaction"), self._one(form, "csrf")
        request = self.registry.get_transaction(transaction, csrf)
        if self._one(form, "decision") != "approve":
            self.registry.consume_transaction(transaction, csrf)
            await self._redirect(send, request["redirect_uri"], {"error": "access_denied", "state": request["state"]}); return
        username, password = self._one(form, "username"), self._one(form, "password")
        self._check_login_rate(scope, request["client_id"])
        if not await asyncio.to_thread(self.users.authenticate, username, password):
            await self._error(send, 401, "access_denied", "The username or access pass is incorrect."); return
        request = self.registry.consume_transaction(transaction, csrf)
        code = self.registry.issue_code(username, request["client_id"], request["redirect_uri"], request["scopes"],
            request["code_challenge"], request["resource"])
        await self._redirect(send, request["redirect_uri"], {"code": code, "state": request["state"]})

    async def _token(self, scope: dict, receive: Any, send: Any) -> None:
        form = await self._form(scope, receive); grant_type = self._one(form, "grant_type")
        if grant_type == "authorization_code":
            result = self.registry.exchange_code(self._one(form, "code"), self._one(form, "client_id"),
                self._one(form, "redirect_uri"), self._one(form, "code_verifier"), self._one(form, "resource"))
        elif grant_type == "refresh_token":
            result = self.registry.rotate_refresh_token(self._one(form, "refresh_token"), self._one(form, "client_id"),
                self._one(form, "resource"))
        else: raise OAuthError("unsupported_grant_type")
        await self._json(send, 200, result)

    async def _form(self, scope: dict, receive: Any) -> dict[str, list[str]]:
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        if not headers.get(b"content-type", b"").lower().startswith(b"application/x-www-form-urlencoded"):
            raise OAuthError("invalid_request", "Form encoding is required.")
        return parse_qs((await self._body(scope, receive, self.config.request_body_bytes)).decode("utf-8"), keep_blank_values=True, max_num_fields=30)

    @staticmethod
    async def _body(scope: dict, receive: Any, limit: int) -> bytes:
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        try: declared = int(headers.get(b"content-length", b"0"))
        except ValueError: raise OAuthError("invalid_request")
        if declared > limit: raise OAuthError("invalid_request", "Request body is too large.")
        chunks = bytearray()
        while True:
            message = await receive(); chunks.extend(message.get("body", b""))
            if len(chunks) > limit: raise OAuthError("invalid_request", "Request body is too large.")
            if not message.get("more_body"): return bytes(chunks)

    def _check_registration_rate(self, scope: dict) -> None:
        address = str((scope.get("client") or ("unknown",))[0])
        now = time.monotonic()
        with self._rate_lock:
            attempts = self._registration_attempts[address]
            while attempts and attempts[0] <= now - 3600: attempts.popleft()
            if len(attempts) >= self.config.oauth_registrations_per_hour:
                raise OAuthError("temporarily_unavailable", "Registration rate limit exceeded.")
            attempts.append(now)

    def _check_login_rate(self, scope: dict, client_id: str) -> None:
        address = str((scope.get("client") or ("unknown",))[0])
        key, now = f"{client_id}:{address}", time.monotonic()
        with self._rate_lock:
            attempts = self._login_attempts[key]
            while attempts and attempts[0] <= now - 600: attempts.popleft()
            if len(attempts) >= self.config.oauth_login_attempts_per_10_minutes:
                raise OAuthError("temporarily_unavailable", "Please wait before trying again.")
            attempts.append(now)

    @staticmethod
    def _one(values: dict, key: str, default: str | None = None) -> str:
        items = values.get(key)
        if items is None and default is not None: return default
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], str) or not items[0]: raise OAuthError("invalid_request")
        return items[0]

    async def _redirect(self, send: Any, uri: str, values: dict[str, str]) -> None:
        parsed = urlsplit(uri); added = urlencode({k: v for k, v in values.items() if v})
        query = "&".join(part for part in (parsed.query, added) if part)
        location = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, "")).encode()
        await self._response(send, 302, b"", b"text/plain", [(b"location", location)], csp=REDIRECT_CSP)

    async def _json(self, send: Any, status: int, value: dict) -> None:
        await self._response(send, status, json.dumps(value, separators=(",", ":")).encode(), b"application/json")

    async def _error(self, send: Any, status: int, error: str, description: str) -> None:
        await self._json(send, status, {"error": error, "error_description": description})

    @staticmethod
    async def _response(send: Any, status: int, body: bytes, content_type: bytes,
                        extra: list[tuple[bytes, bytes]] | None = None, *, csp: bytes = PAGE_CSP) -> None:
        headers = [(b"content-type", content_type), (b"content-length", str(len(body)).encode()),
                   *SECURITY_HEADERS, (b"content-security-policy", csp), *(extra or [])]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
