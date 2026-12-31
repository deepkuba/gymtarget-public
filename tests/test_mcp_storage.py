from __future__ import annotations

import json
import multiprocessing
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from file_locking import atomic_write_json, user_lock
from mcp_config import McpConfig


def _locked_append(private_dir: str, output: str, marker: str) -> None:
    with user_lock(private_dir, "alice"):
        path = Path(output)
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        time.sleep(0.05)
        path.write_text(existing + marker, encoding="utf-8")


class McpStorageTests(unittest.TestCase):
    def test_mcp_configuration_rejects_invalid_limits(self):
        with self.assertRaises(ValueError):
            McpConfig(default_page_size=101, max_page_size=100)
        with self.assertRaises(ValueError):
            McpConfig(request_body_bytes=0)
        with self.assertRaises(ValueError):
            McpConfig(issuer_url="http://gym.example", resource_url="https://gym.example/mcp")

    def test_atomic_json_write_never_exposes_partial_payload(self):
        with TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "private" / "state.json"
            atomic_write_json(path, {"version": 1, "items": list(range(100))})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], 1)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_user_lock_serializes_two_processes(self):
        with TemporaryDirectory() as tmpdir:
            output = str(Path(tmpdir) / "result")
            processes = [
                multiprocessing.Process(target=_locked_append, args=(tmpdir, output, marker))
                for marker in ("a", "b")
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(5)
                self.assertEqual(process.exitcode, 0)
            self.assertIn(Path(output).read_text(encoding="utf-8"), {"ab", "ba"})

    def test_user_lock_rejects_path_like_username(self):
        with TemporaryDirectory() as tmpdir, self.assertRaises(ValueError):
            with user_lock(tmpdir, "../alice"):
                pass


if __name__ == "__main__":
    unittest.main()
