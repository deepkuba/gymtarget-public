from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class McpConfig:
    data_dir: Path = Path("data")
    request_body_bytes: int = 64 * 1024
    title_chars: int = 100
    description_chars: int = 500
    max_exercises: int = 50
    max_steps: int = 200
    default_page_size: int = 25
    max_page_size: int = 100
    draft_ttl_seconds: int = 30 * 60
    sync_cooldown_seconds: int = 5 * 60
    read_calls_per_minute: int = 120
    draft_calls_per_hour: int = 20
    upload_calls_per_hour: int = 10
    audit_retention_days: int = 30
    catalog_ttl_seconds: int = 24 * 60 * 60
    public_host: str = "localhost"
    issuer_url: str = "https://localhost"
    resource_url: str = "https://localhost/mcp"
    oauth_code_ttl_seconds: int = 300
    oauth_access_ttl_seconds: int = 900
    oauth_refresh_idle_ttl_seconds: int = 30 * 86400
    oauth_refresh_absolute_ttl_seconds: int = 90 * 86400
    oauth_transaction_ttl_seconds: int = 600
    oauth_max_clients: int = 1000
    oauth_registrations_per_hour: int = 20
    oauth_login_attempts_per_10_minutes: int = 10

    def __post_init__(self) -> None:
        positive = {
            name: value
            for name, value in vars(self).items()
            if isinstance(value, int)
        }
        invalid = [name for name, value in positive.items() if value <= 0]
        if invalid:
            raise ValueError(f"MCP limits must be positive: {', '.join(sorted(invalid))}")
        if self.default_page_size > self.max_page_size:
            raise ValueError("default_page_size cannot exceed max_page_size")
        if self.max_steps < self.max_exercises:
            raise ValueError("max_steps cannot be smaller than max_exercises")
        if not self.public_host or "/" in self.public_host or "://" in self.public_host:
            raise ValueError("public_host must be a hostname")
        for name, url, allow_path in (("issuer_url", self.issuer_url, False), ("resource_url", self.resource_url, True)):
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.netloc or parsed.fragment or parsed.query:
                raise ValueError(f"{name} must be an absolute HTTPS URL")
            if not allow_path and parsed.path not in ("", "/"):
                raise ValueError("issuer_url must not contain a path")

    @property
    def private_dir(self) -> Path:
        return self.data_dir / ".mcp"

    @property
    def users_dir(self) -> Path:
        return Path(os.environ.get("GYM_USERS_DIR", str(self.data_dir / "users")))

    @classmethod
    def from_env(cls) -> "McpConfig":
        def integer(name: str, default: int) -> int:
            try:
                return int(os.environ.get(name, str(default)))
            except ValueError as exc:
                raise ValueError(f"{name} must be an integer") from exc

        data_dir = Path(os.environ.get("GYM_DATA_DIR", "data"))
        public_host = os.environ.get("GYM_PUBLIC_HOST", "localhost")
        issuer = os.environ.get("GYM_OAUTH_ISSUER", f"https://{public_host}").rstrip("/")
        return cls(
            data_dir=data_dir,
            request_body_bytes=integer("GYM_MCP_MAX_BODY_BYTES", 64 * 1024),
            title_chars=integer("GYM_MCP_MAX_TITLE_CHARS", 100),
            description_chars=integer("GYM_MCP_MAX_DESCRIPTION_CHARS", 500),
            max_exercises=integer("GYM_MCP_MAX_EXERCISES", 50),
            max_steps=integer("GYM_MCP_MAX_STEPS", 200),
            default_page_size=integer("GYM_MCP_DEFAULT_PAGE_SIZE", 25),
            max_page_size=integer("GYM_MCP_MAX_PAGE_SIZE", 100),
            draft_ttl_seconds=integer("GYM_MCP_DRAFT_TTL_SECONDS", 1800),
            sync_cooldown_seconds=integer("GYM_MCP_SYNC_COOLDOWN_SECONDS", 300),
            read_calls_per_minute=integer("GYM_MCP_READS_PER_MINUTE", 120),
            draft_calls_per_hour=integer("GYM_MCP_DRAFTS_PER_HOUR", 20),
            upload_calls_per_hour=integer("GYM_MCP_UPLOADS_PER_HOUR", 10),
            audit_retention_days=integer("GYM_MCP_AUDIT_RETENTION_DAYS", 30),
            catalog_ttl_seconds=integer("GYM_MCP_CATALOG_TTL_SECONDS", 86400),
            public_host=public_host,
            issuer_url=issuer,
            resource_url=os.environ.get("GYM_MCP_RESOURCE_URL", issuer + "/mcp"),
            oauth_code_ttl_seconds=integer("GYM_OAUTH_CODE_TTL_SECONDS", 300),
            oauth_access_ttl_seconds=integer("GYM_OAUTH_ACCESS_TTL_SECONDS", 900),
            oauth_refresh_idle_ttl_seconds=integer("GYM_OAUTH_REFRESH_IDLE_TTL_SECONDS", 2592000),
            oauth_refresh_absolute_ttl_seconds=integer("GYM_OAUTH_REFRESH_ABSOLUTE_TTL_SECONDS", 7776000),
            oauth_transaction_ttl_seconds=integer("GYM_OAUTH_TRANSACTION_TTL_SECONDS", 600),
            oauth_max_clients=integer("GYM_OAUTH_MAX_CLIENTS", 1000),
            oauth_registrations_per_hour=integer("GYM_OAUTH_REGISTRATIONS_PER_HOUR", 20),
            oauth_login_attempts_per_10_minutes=integer("GYM_OAUTH_LOGIN_ATTEMPTS_PER_10_MINUTES", 10),
        )
