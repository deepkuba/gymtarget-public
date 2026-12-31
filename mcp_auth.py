from __future__ import annotations

import contextvars
from typing import Any

from mcp_oauth import ACCESS_PREFIX, OAuthRegistry
from mcp_tokens import McpTokenRegistry, TokenPrincipal
from user_storage import UserStore


REQUEST_PRINCIPAL: contextvars.ContextVar[TokenPrincipal] = contextvars.ContextVar("mcp_principal")


class BearerAuthMiddleware:
    def __init__(self, app: Any, static_tokens: McpTokenRegistry, oauth: OAuthRegistry, *, max_body_bytes: int,
                 resource_metadata_url: str) -> None:
        self.app, self.static_tokens, self.oauth = app, static_tokens, oauth
        self.max_body_bytes, self.resource_metadata_url = max_body_bytes, resource_metadata_url
        self.users: UserStore | None = None

    def with_user_store(self, users: UserStore) -> "BearerAuthMiddleware":
        self.users = users
        return self

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or scope.get("path") != "/mcp":
            await self.app(scope, receive, send); return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        try: length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            await self._response(send, 400, b"Invalid request"); return
        if length > self.max_body_bytes:
            await self._response(send, 413, b"Request too large"); return
        authorization = headers.get(b"authorization", b"").decode("latin-1")
        principal = None
        if authorization.startswith("Bearer ") and authorization.count(" ") == 1:
            token = authorization[7:]
            principal = self.oauth.verify_access_token(token) if token.startswith(ACCESS_PREFIX) else self.static_tokens.verify(token)
        if principal is not None and self.users is not None:
            try: self.users.user_paths(principal.username)
            except (ValueError, FileNotFoundError): principal = None
        if principal is None:
            challenge = f'Bearer resource_metadata="{self.resource_metadata_url}"'.encode()
            await self._response(send, 401, b"Authentication required", [(b"www-authenticate", challenge)]); return
        marker = REQUEST_PRINCIPAL.set(principal)
        try: await self.app(scope, receive, send)
        finally: REQUEST_PRINCIPAL.reset(marker)

    @staticmethod
    async def _response(send: Any, status: int, body: bytes, headers: list[tuple[bytes, bytes]] | None = None) -> None:
        response_headers = [(b"content-type", b"text/plain; charset=utf-8"), *(headers or []),
                            (b"content-length", str(len(body)).encode())]
        await send({"type": "http.response.start", "status": status, "headers": response_headers})
        await send({"type": "http.response.body", "body": body})


def require_scope(principal: TokenPrincipal, scope: str) -> None:
    if scope not in principal.scopes:
        raise PermissionError("This OAuth grant does not permit that operation.")
