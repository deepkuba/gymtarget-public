from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path


USERNAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
PASSWORD_ITERATIONS = 600_000
MAX_PASSWORD_LENGTH = 1_024
LEGACY_DATA_FILES = (
    "garmin_strength_history.csv",
    "suggested_progression.csv",
    "progression_settings.json",
)


class InvalidUsername(ValueError):
    pass


@dataclass(frozen=True)
class UserPaths:
    username: str
    root: Path
    history: Path
    progression_cache: Path
    progression_settings: Path
    routines: Path
    garmin_tokens: Path
    access: Path


def validate_username(username: str) -> str:
    if not USERNAME_PATTERN.fullmatch(username or "") or username in {".", ".."}:
        raise InvalidUsername(
            "Username must be 1-64 characters and use only letters, numbers, dots, hyphens, or underscores."
        )
    return username


class UserStore:
    def __init__(
        self,
        root: str | Path,
        *,
        legacy_data_dir: str | Path | None = None,
        legacy_state_dir: str | Path | None = None,
        legacy_username: str = "user",
        legacy_password: str = "",
    ) -> None:
        self.root = Path(root)
        self.legacy_data_dir = Path(legacy_data_dir) if legacy_data_dir is not None else None
        self.legacy_state_dir = Path(legacy_state_dir) if legacy_state_dir is not None else None
        self.legacy_username = validate_username(legacy_username)
        self.legacy_password = legacy_password
        self._lock = threading.RLock()

    def initialize(self) -> None:
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            self._chmod_private(self.root)
            migration_marker = self.root / ".migration-complete"
            if migration_marker.exists():
                return
            legacy_sources = self._legacy_sources()
            if legacy_sources or not self.list_users():
                first_user = self.root / self.legacy_username
                if first_user.exists() and (not first_user.is_dir() or first_user.is_symlink()):
                    raise ValueError(f"User path is not a safe directory: {first_user}")
                first_user.mkdir(exist_ok=True)
                self._chmod_private(first_user)
                paths = self.user_paths(self.legacy_username)
                self._ensure_migration_destinations_available(paths)
                self._migrate_legacy_files(paths)
                if not paths.access.exists() and self.legacy_password:
                    self._write_password(paths.access, self.legacy_password)
            migration_marker.write_text("per-user-storage-v1\n", encoding="utf-8")

    def list_users(self) -> list[str]:
        if not self.root.exists():
            return []
        users: list[str] = []
        for child in self.root.iterdir():
            if child.is_symlink() or not child.is_dir():
                continue
            try:
                validate_username(child.name)
            except InvalidUsername:
                continue
            users.append(child.name)
        return sorted(users, key=str.casefold)

    def user_paths(self, username: str) -> UserPaths:
        username = validate_username(username)
        user_root = self.root / username
        if not user_root.exists() or not user_root.is_dir() or user_root.is_symlink():
            raise FileNotFoundError(f"Unknown user: {username}")
        self._chmod_private(user_root)
        access_path = user_root / "access.json"
        if access_path.exists() and not access_path.is_symlink():
            self._chmod_private(access_path, mode=0o600)
        return UserPaths(
            username=username,
            root=user_root,
            history=user_root / "garmin_strength_history.csv",
            progression_cache=user_root / "suggested_progression.csv",
            progression_settings=user_root / "progression_settings.json",
            routines=user_root / "routines.json",
            garmin_tokens=user_root / "garminconnect_tokens",
            access=access_path,
        )

    def authenticate(self, username: str, password: str) -> bool:
        if len(password) > MAX_PASSWORD_LENGTH:
            return False
        try:
            paths = self.user_paths(username)
        except (InvalidUsername, FileNotFoundError):
            return False
        if not paths.access.exists():
            return secrets.compare_digest(password, "")
        if paths.access.is_symlink() or not paths.access.is_file():
            return False
        try:
            if paths.access.stat().st_size > 65_536:
                return False
            payload = json.loads(paths.access.read_text(encoding="utf-8"))
            if payload.get("algorithm") != "pbkdf2_sha256":
                return False
            salt = base64.b64decode(str(payload["salt"]), validate=True)
            expected = base64.b64decode(str(payload["hash"]), validate=True)
            iterations = int(payload["iterations"])
            if iterations < 100_000 or iterations > 10_000_000:
                return False
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return secrets.compare_digest(actual, expected)

    def set_password(self, username: str, current_password: str, new_password: str) -> None:
        if len(new_password) > MAX_PASSWORD_LENGTH:
            raise ValueError(f"Access pass cannot exceed {MAX_PASSWORD_LENGTH} characters.")
        if len(new_password) < 12:
            raise ValueError("New access pass must contain at least 12 characters.")
        with self._lock:
            if not self.authenticate(username, current_password):
                raise PermissionError("Current access pass is incorrect.")
            self._write_password(self.user_paths(username).access, new_password)

    def rename_user(self, username: str, current_password: str, new_username: str) -> UserPaths:
        new_username = validate_username(new_username)
        with self._lock:
            if not self.authenticate(username, current_password):
                raise PermissionError("Current access pass is incorrect.")
            paths = self.user_paths(username)
            if username == new_username:
                return paths
            if any(existing.casefold() == new_username.casefold() for existing in self.list_users()):
                raise FileExistsError("That username already exists.")
            destination = self.root / new_username
            paths.root.rename(destination)
            return self.user_paths(new_username)

    def delete_user(self, username: str, current_password: str, confirmation: str) -> None:
        with self._lock:
            if not secrets.compare_digest(username, confirmation):
                raise ValueError("Account confirmation does not match the username.")
            if not self.authenticate(username, current_password):
                raise PermissionError("Current access pass is incorrect.")
            paths = self.user_paths(username)
            shutil.rmtree(paths.root)

    def _legacy_sources(self) -> list[Path]:
        sources: list[Path] = []
        if self.legacy_data_dir is not None:
            sources.extend(
                source
                for filename in LEGACY_DATA_FILES
                if (source := self.legacy_data_dir / filename).exists()
            )
        if self.legacy_state_dir is not None:
            token_dir = self.legacy_state_dir / "garminconnect_tokens"
            if token_dir.exists():
                sources.append(token_dir)
        return sources

    def _migrate_legacy_files(self, paths: UserPaths) -> None:
        if self.legacy_data_dir is not None:
            destinations = {
                "garmin_strength_history.csv": paths.history,
                "suggested_progression.csv": paths.progression_cache,
                "progression_settings.json": paths.progression_settings,
            }
            for filename, destination in destinations.items():
                source = self.legacy_data_dir / filename
                if source.exists():
                    source.replace(destination)

        if self.legacy_state_dir is None:
            return
        source_tokens = self.legacy_state_dir / "garminconnect_tokens"
        if not source_tokens.exists():
            return
        paths.garmin_tokens.mkdir(exist_ok=True)
        self._chmod_private(paths.garmin_tokens)
        for source in source_tokens.iterdir():
            destination = paths.garmin_tokens / source.name
            shutil.move(str(source), str(destination))
        if not any(source_tokens.iterdir()):
            source_tokens.rmdir()

    def _ensure_migration_destinations_available(self, paths: UserPaths) -> None:
        if self.legacy_data_dir is not None:
            destinations = {
                "garmin_strength_history.csv": paths.history,
                "suggested_progression.csv": paths.progression_cache,
                "progression_settings.json": paths.progression_settings,
            }
            for filename, destination in destinations.items():
                source = self.legacy_data_dir / filename
                if source.exists() and destination.exists():
                    raise FileExistsError(
                        f"Cannot migrate {source}: destination already exists at {destination}."
                    )
        if self.legacy_state_dir is not None:
            source_tokens = self.legacy_state_dir / "garminconnect_tokens"
            if source_tokens.exists() and paths.garmin_tokens.exists():
                for source in source_tokens.iterdir():
                    destination = paths.garmin_tokens / source.name
                    if destination.exists():
                        raise FileExistsError(
                            f"Cannot migrate {source}: destination already exists at {destination}."
                        )

    def _write_password(self, access_path: Path, password: str) -> None:
        salt = secrets.token_bytes(16)
        password_hash = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            PASSWORD_ITERATIONS,
        )
        payload = {
            "algorithm": "pbkdf2_sha256",
            "iterations": PASSWORD_ITERATIONS,
            "salt": base64.b64encode(salt).decode("ascii"),
            "hash": base64.b64encode(password_hash).decode("ascii"),
        }
        temporary = access_path.with_name(f".{access_path.name}.{secrets.token_hex(8)}.tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.write("\n")
            os.replace(temporary, access_path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _chmod_private(path: Path, *, mode: int = 0o700) -> None:
        try:
            path.chmod(mode)
        except OSError:
            pass
