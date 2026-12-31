from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from file_locking import atomic_write_json, ensure_private_directory, registry_lock
from user_storage import UserStore, validate_username


TOKEN_PREFIX = "gym_mcp_"
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class TokenPrincipal:
    username: str
    generation_id: str
    allow_garmin_upload: bool
    scopes: frozenset[str] = frozenset({"workouts:read", "workouts:sync", "workouts:draft", "garmin:upload"})
    grant_id: str | None = None


@dataclass(frozen=True)
class TokenMetadata:
    username: str
    created_at: str
    last_used_hour: str | None
    allow_garmin_upload: bool


class McpTokenRegistry:
    def __init__(self, private_dir: str | Path, *, now: Callable[[], datetime] | None = None) -> None:
        self.private_dir = ensure_private_directory(private_dir)
        self.path = self.private_dir / "tokens.json"
        self._now = now or (lambda: datetime.now(timezone.utc))

    def create(self, store: UserStore, username: str, current_password: str) -> str:
        canonical = validate_username(username)
        if store.authenticate(canonical, ""):
            raise ValueError("Set a non-empty access pass before creating MCP access.")
        if not store.authenticate(canonical, current_password):
            raise PermissionError("Current access pass is incorrect.")
        selector = self._random_component(16)
        secret = self._random_component(32)
        timestamp = self._timestamp()
        with registry_lock(self.private_dir):
            payload = self._read()
            records = payload["tokens"]
            for existing in [key for key, value in records.items() if value.get("username") == canonical]:
                del records[existing]
            records[selector] = {
                "schema_version": SCHEMA_VERSION,
                "generation_id": secrets.token_urlsafe(16),
                "username": canonical,
                "secret_verifier": hashlib.sha256(secret.encode("ascii")).hexdigest(),
                "created_at": timestamp,
                "last_used_hour": None,
                "allow_garmin_upload": False,
            }
            self._write(payload)
        return f"{TOKEN_PREFIX}{selector}_{secret}"

    def verify(self, token: str, *, update_last_used: bool = True) -> TokenPrincipal | None:
        parsed = self._parse(token)
        if parsed is None:
            return None
        selector, secret = parsed
        with registry_lock(self.private_dir):
            payload = self._read()
            record = payload["tokens"].get(selector)
            if not isinstance(record, dict) or record.get("schema_version") != SCHEMA_VERSION:
                return None
            actual = hashlib.sha256(secret.encode("ascii")).hexdigest()
            expected = str(record.get("secret_verifier", ""))
            if not secrets.compare_digest(actual, expected):
                return None
            username = str(record.get("username", ""))
            try:
                validate_username(username)
            except ValueError:
                return None
            if update_last_used:
                hour = self._now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")
                if record.get("last_used_hour") != hour:
                    record["last_used_hour"] = hour
                    self._write(payload)
            return TokenPrincipal(
                username=username,
                generation_id=str(record["generation_id"]),
                allow_garmin_upload=bool(record.get("allow_garmin_upload", False)),
            )

    def metadata(self, username: str) -> TokenMetadata | None:
        canonical = validate_username(username)
        with registry_lock(self.private_dir):
            for record in self._read()["tokens"].values():
                if record.get("username") == canonical:
                    return TokenMetadata(
                        username=canonical,
                        created_at=str(record["created_at"]),
                        last_used_hour=record.get("last_used_hour"),
                        allow_garmin_upload=bool(record.get("allow_garmin_upload", False)),
                    )
        return None

    def set_upload_policy(
        self,
        store: UserStore,
        username: str,
        enabled: bool,
        *,
        current_password: str | None = None,
    ) -> None:
        canonical = validate_username(username)
        if enabled and (current_password is None or not store.authenticate(canonical, current_password)):
            raise PermissionError("Current access pass is required to enable Garmin upload.")
        with registry_lock(self.private_dir):
            payload = self._read()
            record = next(
                (value for value in payload["tokens"].values() if value.get("username") == canonical),
                None,
            )
            if record is None:
                raise FileNotFoundError("MCP access is not configured.")
            record["allow_garmin_upload"] = bool(enabled)
            self._write(payload)

    def revoke(self, username: str) -> bool:
        canonical = validate_username(username)
        with registry_lock(self.private_dir):
            payload = self._read()
            matching = [key for key, value in payload["tokens"].items() if value.get("username") == canonical]
            for key in matching:
                del payload["tokens"][key]
            if matching:
                self._write(payload)
            return bool(matching)

    def _read(self) -> dict:
        if not self.path.exists():
            return {"schema_version": SCHEMA_VERSION, "tokens": {}}
        if self.path.is_symlink() or self.path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("Unsafe MCP token registry")
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid MCP token registry") from exc
        if payload.get("schema_version") != SCHEMA_VERSION or not isinstance(payload.get("tokens"), dict):
            raise ValueError("Unsupported MCP token registry")
        return payload

    def _write(self, payload: dict) -> None:
        atomic_write_json(self.path, payload)

    def _timestamp(self) -> str:
        return self._now().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _random_component(byte_count: int) -> str:
        return secrets.token_urlsafe(byte_count).rstrip("=")

    @staticmethod
    def _parse(token: str) -> tuple[str, str] | None:
        if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
            return None
        remainder = token[len(TOKEN_PREFIX):]
        selector, separator, secret = remainder[:22], remainder[22:23], remainder[23:]
        if separator != "_" or len(selector) != 22 or not secret:
            return None
        return selector, secret
