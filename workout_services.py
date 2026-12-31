from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from analysis_core import (
    compute_progression_targets, load_bilateral_exercises, load_completion_targets,
    load_garmin_exercise_mappings, load_muscle_group_mappings, load_progression_settings,
)
from file_locking import atomic_write_json, ensure_private_directory, user_lock
from garmin_service import connect_garmin, has_cached_tokens, sync_strength_history_from_client
from garmin_workout_export import fetch_garmin_exercise_lookup
from user_storage import UserPaths
from workout_repository import WorkoutRepository
from muscle_metrics import compute_muscle_group_metrics
from muscle_recovery import compute_muscle_rest_timers


class WorkoutServices:
    def __init__(self, repository: WorkoutRepository, private_dir: str | Path, *, catalog_fetcher: Callable[[], dict] = fetch_garmin_exercise_lookup) -> None:
        self.repository = repository
        self.private_dir = ensure_private_directory(private_dir)
        self.catalog_fetcher = catalog_fetcher
        self._sync_locks: dict[str, threading.Lock] = {}
        self._sync_state_lock = threading.Lock()

    def targets(self, paths: UserPaths, activity_id: str) -> dict[str, Any] | None:
        frame = self.repository._frame(paths)
        selected = frame[frame["Activity_ID"].astype(str) == str(activity_id)]
        if selected.empty:
            return None
        result = compute_progression_targets(
            selected,
            progression_increments_kg=load_progression_settings(paths.progression_settings),
            completion_targets=load_completion_targets(paths.progression_settings),
            bilateral_exercises=load_bilateral_exercises(paths.progression_settings),
        )
        allowed = [
            "Exercise", "App_Exercise_ID", "App_Exercise_Name", "Garmin_Category",
            "Garmin_Exercise_Name", "Suggested_Target_Weight", "Target_Reps", "Target_Sets",
            "Completion_Target_Reps", "Completion_Target_Sets", "Bilateral",
            "Superset_Group", "Action_Plan",
        ]
        return {"activity_id": str(activity_id), "targets": result[[c for c in allowed if c in result]].to_dict("records")}

    def mappings(self, paths: UserPaths, *, search: str | None = None, cursor: str | None = None, page_size: int = 25) -> dict[str, Any]:
        if page_size < 1 or page_size > 100:
            raise ValueError("page_size must be between 1 and 100")
        catalog = self._catalog()
        rows = [
            {"display_label": label, "category": value["category"], "exercise_name": value["exerciseName"], "source": "catalog"}
            for label, value in catalog.items()
        ]
        overrides = load_garmin_exercise_mappings(paths.progression_settings)
        for label, value in overrides.items():
            rows.append({"display_label": label, "category": value["category"], "exercise_name": value["exerciseName"], "source": "user"})
        if search:
            needle = search.casefold().strip()
            rows = [row for row in rows if needle in row["display_label"].casefold()]
        rows.sort(key=lambda row: (row["display_label"].casefold(), row["category"], row["exercise_name"], row["source"]))
        offset = int(cursor or 0)
        selected = rows[offset:offset + page_size]
        next_cursor = str(offset + page_size) if offset + page_size < len(rows) else None
        return {"items": selected, "next_cursor": next_cursor}

    def allowed_mappings(self, paths: UserPaths) -> set[tuple[str, str]]:
        response = self.mappings(paths, page_size=100)
        result = {(item["category"], item["exercise_name"]) for item in response["items"]}
        while response["next_cursor"]:
            response = self.mappings(paths, cursor=response["next_cursor"], page_size=100)
            result.update((item["category"], item["exercise_name"]) for item in response["items"])
        return result

    def muscle_metrics(
        self,
        paths: UserPaths,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        return compute_muscle_group_metrics(
            self.repository._frame(paths),
            load_muscle_group_mappings(paths.progression_settings),
            from_date=from_date,
            to_date=to_date,
        )

    def muscle_rest_timers(self, paths: UserPaths) -> dict[str, Any]:
        return compute_muscle_rest_timers(
            self.repository._frame(paths),
            load_muscle_group_mappings(paths.progression_settings),
        )

    def sync(self, paths: UserPaths) -> dict[str, Any]:
        lock = self._sync_lock(paths.username)
        if not lock.acquire(blocking=False):
            return {"status": "already_running", **self.repository.freshness(paths)}
        try:
            metadata_path = self.private_dir / "sync" / f"{paths.username}.json"
            if metadata_path.exists():
                try:
                    last = datetime.fromisoformat(json.loads(metadata_path.read_text())["last_synced_at"])
                    if (datetime.now(timezone.utc) - last).total_seconds() < 300:
                        return {"status": "cooldown", **self.repository.freshness(paths)}
                except (OSError, ValueError, KeyError, json.JSONDecodeError):
                    pass
            if not has_cached_tokens(paths.garmin_tokens):
                return {"status": "no_garmin_connection", **self.repository.freshness(paths)}
            try:
                client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
                with user_lock(self.private_dir, paths.username):
                    sync_strength_history_from_client(
                        client,
                        paths.history,
                        force_refresh=False,
                        user_mappings=load_garmin_exercise_mappings(paths.progression_settings),
                    )
                now = datetime.now(timezone.utc).isoformat()
                atomic_write_json(metadata_path, {"last_synced_at": now})
                return {"status": "synchronized", **self.repository.freshness(paths)}
            except Exception:
                return {"status": "upstream_failure", **self.repository.freshness(paths)}
        finally:
            lock.release()

    def _catalog(self) -> dict[str, dict[str, str]]:
        cache = self.private_dir / "catalog.json"
        try:
            payload = json.loads(cache.read_text(encoding="utf-8"))
            refreshed = datetime.fromisoformat(payload["refreshed_at"])
            if (datetime.now(timezone.utc) - refreshed).total_seconds() < 86400:
                return payload["items"]
        except (OSError, KeyError, ValueError, json.JSONDecodeError):
            payload = None
        try:
            items = self.catalog_fetcher()
            atomic_write_json(cache, {"refreshed_at": datetime.now(timezone.utc).isoformat(), "items": items})
            return items
        except Exception:
            if payload and isinstance(payload.get("items"), dict):
                return payload["items"]
            raise RuntimeError("Garmin exercise mappings are temporarily unavailable") from None

    def _sync_lock(self, username: str) -> threading.Lock:
        with self._sync_state_lock:
            return self._sync_locks.setdefault(username, threading.Lock())
