"""Check tracked source for accidental personal data and deployment files.

This focused publication guard complements, rather than replaces, a secret scan.
It prints file/line locations, never candidate values.
"""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_NAMES = {"Dockerfile", "Caddyfile", ".dockerignore", ".env", "cred.txt"}
FORBIDDEN_PARTS = {"users", "data", "state", ".local-data", ".local-state", "backups", "dist", "build", "__pycache__", ".venv", "garminconnect_tokens"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "example.invalid"}


def forbidden_path(name: str) -> bool:
    path = Path(name)
    return bool(
        path.name in FORBIDDEN_NAMES
        or path.name.startswith((".env.", "docker-compose", "compose."))
        or set(path.parts) & FORBIDDEN_PARTS
        or path.suffix.lower() in {".csv", ".fit", ".pem", ".key", ".pyc", ".log", ".jsonl"}
    )


def main() -> None:
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    failures = []
    for name in filter(None, names):
        if forbidden_path(name):
            failures.append(f"{name}: runtime or deployment file")
        raw = (ROOT / name).read_bytes()
        if b"\x00" in raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            if any(match.group(1).lower() not in ALLOWED_EMAIL_DOMAINS for match in EMAIL.finditer(line)):
                failures.append(f"{name}:{number}: non-example email address")
            if re.search(r"/(?:home|Users)/[A-Za-z0-9._-]+", line):
                failures.append(f"{name}:{number}: absolute personal home path")
    if failures:
        raise SystemExit("\n".join(failures))
    print("Tracked source publication checks passed.")


if __name__ == "__main__":
    main()
