from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlsplit

from file_locking import atomic_write_json, ensure_private_directory, registry_lock
from mcp_tokens import TokenPrincipal
from user_storage import validate_username


SCHEMA_VERSION = 1
CODE_PREFIX = "gym_oac_"
ACCESS_PREFIX = "gym_oat_"
REFRESH_PREFIX = "gym_ort_"
KNOWN_SCOPES = frozenset({"workouts:read", "workouts:sync", "workouts:draft", "garmin:upload"})


class OAuthError(ValueError):
    def __init__(self, error: str, description: str = "The OAuth request is invalid.") -> None:
        super().__init__(description)
        self.error = error
        self.description = description


@dataclass(frozen=True)
class GrantMetadata:
    grant_id: str
    client_id: str
    client_name: str
    scopes: frozenset[str]
    created_at: str
    last_used_hour: str | None


class OAuthRegistry:
    def __init__(self, private_dir: str | Path, *, now: Callable[[], datetime] | None = None,
                 code_ttl: int = 300, access_ttl: int = 900, refresh_idle_ttl: int = 30 * 86400,
                 refresh_absolute_ttl: int = 90 * 86400, max_clients: int = 1000,
                 unused_client_ttl: int = 90 * 86400, resource_url: str = "https://localhost/mcp") -> None:
        self.private_dir = ensure_private_directory(private_dir)
        self.path = self.private_dir / "oauth.json"
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.code_ttl, self.access_ttl = code_ttl, access_ttl
        self.refresh_idle_ttl, self.refresh_absolute_ttl = refresh_idle_ttl, refresh_absolute_ttl
        self.max_clients = max_clients
        self.unused_client_ttl = unused_client_ttl
        self.resource_url = resource_url

    def register_client(self, metadata: dict) -> dict:
        if not isinstance(metadata, dict) or len(json.dumps(metadata)) > 16_384:
            raise OAuthError("invalid_client_metadata")
        redirects = metadata.get("redirect_uris")
        if not isinstance(redirects, list) or not redirects or len(redirects) > 10:
            raise OAuthError("invalid_redirect_uri")
        redirects = [self._redirect_uri(value) for value in redirects]
        grants = metadata.get("grant_types", ["authorization_code", "refresh_token"])
        responses = metadata.get("response_types", ["code"])
        if not isinstance(grants, list) or not set(grants) <= {"authorization_code", "refresh_token"} or "authorization_code" not in grants:
            raise OAuthError("invalid_client_metadata")
        if responses != ["code"] or metadata.get("token_endpoint_auth_method", "none") != "none":
            raise OAuthError("invalid_client_metadata")
        name = str(metadata.get("client_name", "OAuth client")).strip()
        if not name or len(name) > 100:
            raise OAuthError("invalid_client_metadata")
        with registry_lock(self.private_dir):
            payload = self._read()
            self._cleanup(payload)
            if len(payload["clients"]) >= self.max_clients:
                raise OAuthError("temporarily_unavailable")
            client_id = "gym_oc_" + self._random(24)
            now = self._timestamp()
            payload["clients"][client_id] = {"client_name": name, "redirect_uris": redirects,
                "grant_types": grants, "response_types": ["code"], "token_endpoint_auth_method": "none",
                "created_at": now, "last_used_at": now, "revoked_at": None}
            self._write(payload)
        return {"client_id": client_id, "client_name": name, "redirect_uris": redirects,
                "grant_types": grants, "response_types": ["code"], "token_endpoint_auth_method": "none"}

    def validate_authorization(self, client_id: str, redirect_uri: str, scopes: Iterable[str],
                               code_challenge: str, method: str) -> tuple[dict, frozenset[str]]:
        requested = self._scopes(scopes)
        if method != "S256" or len(code_challenge) != 43 or not self._urlsafe(code_challenge):
            raise OAuthError("invalid_request", "PKCE S256 is required.")
        with registry_lock(self.private_dir):
            payload = self._read(); client = payload["clients"].get(client_id)
            if not isinstance(client, dict) or client.get("revoked_at") or redirect_uri not in client.get("redirect_uris", []):
                raise OAuthError("invalid_request", "The client or redirect URI is invalid.")
            client["last_used_at"] = self._timestamp(); self._write(payload)
            return dict(client), requested

    def issue_code(self, username: str, client_id: str, redirect_uri: str, scopes: Iterable[str],
                   code_challenge: str, resource: str) -> str:
        canonical, granted = validate_username(username), self._scopes(scopes)
        if resource != self.resource_url: raise OAuthError("invalid_target")
        selector, secret = self._random(16), self._random(32)
        now = self._now_utc()
        with registry_lock(self.private_dir):
            payload = self._read(); client = payload["clients"].get(client_id)
            if not isinstance(client, dict) or client.get("revoked_at") or redirect_uri not in client.get("redirect_uris", []):
                raise OAuthError("invalid_grant")
            payload["codes"][selector] = {"secret_verifier": self._hash(secret), "username": canonical,
                "client_id": client_id, "redirect_uri": redirect_uri, "resource": resource, "scopes": sorted(granted),
                "code_challenge": code_challenge, "issued_at": self._format(now),
                "expires_at": self._format(now + timedelta(seconds=self.code_ttl)), "consumed_at": None}
            self._write(payload)
        return CODE_PREFIX + selector + "_" + secret

    def create_transaction(self, request: dict, *, ttl_seconds: int = 600) -> tuple[str, str]:
        handle, csrf = self._random(24), self._random(24)
        now = self._now_utc()
        with registry_lock(self.private_dir):
            payload = self._read(); self._cleanup(payload)
            payload["transactions"][handle] = {**request, "csrf_verifier": self._hash(csrf),
                "expires_at": self._format(now + timedelta(seconds=ttl_seconds))}
            self._write(payload)
        return handle, csrf

    def consume_transaction(self, handle: str, csrf: str) -> dict:
        with registry_lock(self.private_dir):
            payload = self._read(); record = payload["transactions"].get(handle)
            self._validate_transaction(record, csrf)
            del payload["transactions"][handle]
            self._write(payload)
            return self._public_transaction(record)

    def get_transaction(self, handle: str, csrf: str) -> dict:
        """Validate an authorization transaction without consuming it."""
        with registry_lock(self.private_dir):
            record = self._read()["transactions"].get(handle)
            self._validate_transaction(record, csrf)
            return self._public_transaction(record)

    def _validate_transaction(self, record: object, csrf: str) -> None:
        if (not isinstance(record, dict) or self._parse_time(record["expires_at"]) <= self._now_utc()
                or not secrets.compare_digest(self._hash(csrf), str(record.get("csrf_verifier", "")))):
            raise OAuthError("invalid_request", "The authorization request expired.")

    @staticmethod
    def _public_transaction(record: dict) -> dict:
        return {k: v for k, v in record.items() if k not in {"csrf_verifier", "expires_at"}}

    def exchange_code(self, code: str, client_id: str, redirect_uri: str, verifier: str, resource: str) -> dict:
        if not 43 <= len(verifier) <= 128 or not self._urlsafe(verifier):
            raise OAuthError("invalid_grant")
        parsed = self._parse(code, CODE_PREFIX)
        if parsed is None: raise OAuthError("invalid_grant")
        selector, secret = parsed
        with registry_lock(self.private_dir):
            payload = self._read(); record = payload["codes"].get(selector); now = self._now_utc()
            if not self._valid_secret(record, secret) or record.get("consumed_at") or self._parse_time(record["expires_at"]) <= now:
                raise OAuthError("invalid_grant")
            expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
            if (record.get("client_id") != client_id or record.get("redirect_uri") != redirect_uri or
                    record.get("resource") != resource or resource != self.resource_url or
                    not secrets.compare_digest(expected, str(record.get("code_challenge", "")))):
                raise OAuthError("invalid_grant")
            record["consumed_at"] = self._format(now)
            grant_id = self._random(18); family_id = self._random(18)
            payload["grants"][grant_id] = {"username": record["username"], "client_id": client_id,
                "resource": resource, "scopes": record["scopes"], "created_at": self._format(now),
                "last_used_hour": None, "revoked_at": None}
            result = self._issue_tokens(payload, grant_id, family_id, 0, now, now)
            self._write(payload); return result

    def rotate_refresh_token(self, token: str, client_id: str, resource: str) -> dict:
        parsed = self._parse(token, REFRESH_PREFIX)
        if parsed is None: raise OAuthError("invalid_grant")
        selector, secret = parsed
        with registry_lock(self.private_dir):
            payload = self._read(); record = payload["refresh_tokens"].get(selector); now = self._now_utc()
            if (not self._valid_secret(record, secret) or record.get("client_id") != client_id
                    or record.get("resource") != resource or resource != self.resource_url):
                raise OAuthError("invalid_grant")
            family = record["family_id"]
            if record.get("replaced_at") or record.get("revoked_at"):
                self._revoke_family(payload, family, now); self._write(payload)
                raise OAuthError("invalid_grant")
            if self._parse_time(record["idle_expires_at"]) <= now or self._parse_time(record["absolute_expires_at"]) <= now:
                record["revoked_at"] = self._format(now); self._write(payload); raise OAuthError("invalid_grant")
            grant = payload["grants"].get(record["grant_id"])
            if not isinstance(grant, dict) or grant.get("revoked_at"):
                raise OAuthError("invalid_grant")
            record["replaced_at"] = self._format(now)
            result = self._issue_tokens(payload, record["grant_id"], family, int(record["rotation"]) + 1,
                                        self._parse_time(record["family_issued_at"]), now)
            self._write(payload); return result

    def verify_access_token(self, token: str, *, update_last_used: bool = True) -> TokenPrincipal | None:
        parsed = self._parse(token, ACCESS_PREFIX)
        if parsed is None: return None
        selector, secret = parsed
        with registry_lock(self.private_dir):
            payload = self._read(); record = payload["access_tokens"].get(selector); now = self._now_utc()
            if (not self._valid_secret(record, secret) or record.get("revoked_at")
                    or record.get("resource") != self.resource_url or self._parse_time(record["expires_at"]) <= now):
                return None
            grant = payload["grants"].get(record["grant_id"])
            if not isinstance(grant, dict) or grant.get("revoked_at"): return None
            if update_last_used:
                hour = now.strftime("%Y-%m-%dT%H:00:00Z")
                if grant.get("last_used_hour") != hour: grant["last_used_hour"] = hour; self._write(payload)
            scopes = frozenset(record["scopes"])
            return TokenPrincipal(username=grant["username"], generation_id=record["grant_id"],
                allow_garmin_upload="garmin:upload" in scopes, scopes=scopes, grant_id=record["grant_id"])

    def revoke_token(self, token: str) -> None:
        now = self._now_utc()
        with registry_lock(self.private_dir):
            payload = self._read(); changed = False
            for prefix, bucket in ((ACCESS_PREFIX, "access_tokens"), (REFRESH_PREFIX, "refresh_tokens")):
                parsed = self._parse(token, prefix)
                if parsed:
                    record = payload[bucket].get(parsed[0])
                    if self._valid_secret(record, parsed[1]):
                        if bucket == "refresh_tokens": self._revoke_family(payload, record["family_id"], now)
                        else: record["revoked_at"] = self._format(now)
                        changed = True
            if changed: self._write(payload)

    def list_grants(self, username: str) -> list[GrantMetadata]:
        canonical = validate_username(username)
        with registry_lock(self.private_dir):
            payload = self._read(); result = []
            for grant_id, grant in payload["grants"].items():
                if grant.get("username") == canonical and not grant.get("revoked_at"):
                    client = payload["clients"].get(grant["client_id"], {})
                    result.append(GrantMetadata(grant_id, grant["client_id"], client.get("client_name", "OAuth client"),
                        frozenset(grant["scopes"]), grant["created_at"], grant.get("last_used_hour")))
            return result

    def revoke_grant(self, username: str, grant_id: str) -> bool:
        canonical = validate_username(username)
        with registry_lock(self.private_dir):
            payload = self._read(); grant = payload["grants"].get(grant_id)
            if not isinstance(grant, dict) or grant.get("username") != canonical or grant.get("revoked_at"): return False
            grant["revoked_at"] = self._timestamp()
            for record in payload["access_tokens"].values():
                if record.get("grant_id") == grant_id: record["revoked_at"] = grant["revoked_at"]
            for record in payload["refresh_tokens"].values():
                if record.get("grant_id") == grant_id: record["revoked_at"] = grant["revoked_at"]
            self._write(payload); return True

    def revoke_user(self, username: str) -> int:
        count = 0
        for grant in self.list_grants(username): count += int(self.revoke_grant(username, grant.grant_id))
        return count

    def revoke_client(self, client_id: str) -> bool:
        with registry_lock(self.private_dir):
            payload = self._read(); client = payload["clients"].get(client_id)
            if not isinstance(client, dict) or client.get("revoked_at"): return False
            stamp = self._timestamp(); client["revoked_at"] = stamp
            for grant in payload["grants"].values():
                if grant.get("client_id") == client_id and not grant.get("revoked_at"):
                    grant["revoked_at"] = stamp
                    for bucket in ("access_tokens", "refresh_tokens"):
                        for record in payload[bucket].values():
                            if record.get("grant_id") in payload["grants"] and payload["grants"][record["grant_id"]].get("client_id") == client_id:
                                record["revoked_at"] = stamp
            self._write(payload); return True

    def _issue_tokens(self, payload: dict, grant_id: str, family_id: str, rotation: int,
                      family_issued: datetime, now: datetime) -> dict:
        access_selector, access_secret = self._random(16), self._random(32)
        refresh_selector, refresh_secret = self._random(16), self._random(32)
        grant = payload["grants"][grant_id]; scopes = list(grant["scopes"])
        payload["access_tokens"][access_selector] = {"secret_verifier": self._hash(access_secret), "grant_id": grant_id,
            "family_id": family_id, "resource": grant["resource"], "scopes": scopes, "issued_at": self._format(now),
            "expires_at": self._format(now + timedelta(seconds=self.access_ttl)), "revoked_at": None}
        absolute = family_issued + timedelta(seconds=self.refresh_absolute_ttl)
        payload["refresh_tokens"][refresh_selector] = {"secret_verifier": self._hash(refresh_secret), "grant_id": grant_id,
            "client_id": grant["client_id"], "resource": grant["resource"], "family_id": family_id, "rotation": rotation,
            "family_issued_at": self._format(family_issued), "issued_at": self._format(now),
            "idle_expires_at": self._format(min(now + timedelta(seconds=self.refresh_idle_ttl), absolute)),
            "absolute_expires_at": self._format(absolute), "replaced_at": None, "revoked_at": None}
        return {"access_token": ACCESS_PREFIX + access_selector + "_" + access_secret,
            "refresh_token": REFRESH_PREFIX + refresh_selector + "_" + refresh_secret,
            "token_type": "Bearer", "expires_in": self.access_ttl, "scope": " ".join(sorted(scopes)),
            "resource": grant["resource"]}

    def _revoke_family(self, payload: dict, family_id: str, now: datetime) -> None:
        stamp = self._format(now)
        for bucket in ("access_tokens", "refresh_tokens"):
            for record in payload[bucket].values():
                if record.get("family_id") == family_id: record["revoked_at"] = stamp

    def _read(self) -> dict:
        empty = {"schema_version": SCHEMA_VERSION, "clients": {}, "transactions": {}, "codes": {}, "grants": {}, "access_tokens": {}, "refresh_tokens": {}}
        if not self.path.exists(): return empty
        if self.path.is_symlink() or self.path.stat().st_size > 8 * 1024 * 1024: raise ValueError("Unsafe OAuth registry")
        try: payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc: raise ValueError("Invalid OAuth registry") from exc
        if payload.get("schema_version") != SCHEMA_VERSION or any(not isinstance(payload.get(k), dict) for k in empty if k != "schema_version"):
            raise ValueError("Unsupported OAuth registry")
        return payload

    def _cleanup(self, payload: dict) -> None:
        now = self._now_utc()
        payload["codes"] = {k: v for k, v in payload["codes"].items() if self._parse_time(v["expires_at"]) > now}
        payload["transactions"] = {k: v for k, v in payload["transactions"].items() if self._parse_time(v["expires_at"]) > now}
        active_clients = {g.get("client_id") for g in payload["grants"].values() if not g.get("revoked_at")}
        payload["clients"] = {k: v for k, v in payload["clients"].items()
            if k in active_clients or self._parse_time(v["last_used_at"]) > now - timedelta(seconds=self.unused_client_ttl)}

    def _write(self, payload: dict) -> None: atomic_write_json(self.path, payload)
    def _now_utc(self) -> datetime: return self._now().astimezone(timezone.utc)
    def _timestamp(self) -> str: return self._format(self._now_utc())
    @staticmethod
    def _format(value: datetime) -> str: return value.isoformat().replace("+00:00", "Z")
    @staticmethod
    def _parse_time(value: str) -> datetime: return datetime.fromisoformat(value.replace("Z", "+00:00"))
    @staticmethod
    def _random(count: int) -> str: return secrets.token_urlsafe(count).rstrip("=")
    @staticmethod
    def _hash(secret: str) -> str: return hashlib.sha256(secret.encode("ascii")).hexdigest()
    @staticmethod
    def _urlsafe(value: str) -> bool: return bool(value) and all(c.isalnum() or c in "-_" for c in value)
    @classmethod
    def _parse(cls, token: str, prefix: str) -> tuple[str, str] | None:
        if not isinstance(token, str) or not token.startswith(prefix): return None
        value = token[len(prefix):]
        selector, separator, secret = value[:22], value[22:23], value[23:]
        return (selector, secret) if separator == "_" and secret and cls._urlsafe(value) else None
    @classmethod
    def _valid_secret(cls, record: object, secret: str) -> bool:
        return isinstance(record, dict) and secrets.compare_digest(cls._hash(secret), str(record.get("secret_verifier", "")))
    @staticmethod
    def _scopes(scopes: Iterable[str]) -> frozenset[str]:
        result = frozenset(scopes)
        if not result: result = frozenset({"workouts:read"})
        if not result <= KNOWN_SCOPES or "workouts:read" not in result: raise OAuthError("invalid_scope")
        return result
    @staticmethod
    def _redirect_uri(value: object) -> str:
        if not isinstance(value, str) or len(value) > 2048 or "*" in value: raise OAuthError("invalid_redirect_uri")
        try: value.encode("ascii")
        except UnicodeEncodeError: raise OAuthError("invalid_redirect_uri")
        if any(ord(character) < 0x20 or ord(character) == 0x7f for character in value):
            raise OAuthError("invalid_redirect_uri")
        parsed = urlsplit(value)
        if parsed.fragment or parsed.username or parsed.password or not parsed.hostname: raise OAuthError("invalid_redirect_uri")
        try: address = ipaddress.ip_address(parsed.hostname)
        except ValueError: address = None
        loopback = bool(address and address.is_loopback)
        if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback): raise OAuthError("invalid_redirect_uri")
        if address and (address.is_private or address.is_link_local or address.is_reserved) and not loopback: raise OAuthError("invalid_redirect_uri")
        return value
