from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pandas as pd

from analysis_core import load_history_csv, load_muscle_group_mappings
from file_locking import atomic_write_bytes, ensure_private_directory, file_lock
from user_storage import UserPaths


@dataclass(frozen=True)
class HistoryQuery:
    from_date: date | None = None
    to_date: date | None = None
    page_size: int = 25

    def fingerprint(self) -> str:
        canonical = json.dumps(
            {
                "from": self.from_date.isoformat() if self.from_date else None,
                "to": self.to_date.isoformat() if self.to_date else None,
                "size": self.page_size,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()


class WorkoutRepository:
    SUMMARY_FIELDS = ("activity_id", "date", "start_time", "workout_name", "exercise_count", "set_count")
    DETAIL_FIELDS = (
        "set_index", "exercise_order", "exercise", "app_exercise_id", "app_exercise_name",
        "garmin_exercise_name", "garmin_category", "reps", "weight_kg", "bilateral", "superset_group",
        "primary_muscle_groups", "primary_muscle_group", "secondary_muscle_groups", "muscle_group_labels",
        "routine_id", "routine_revision",
        "set_role", "workout_step_index",
    )

    def __init__(self, private_dir: str | Path, *, default_page_size: int = 25, max_page_size: int = 100) -> None:
        self.private_dir = ensure_private_directory(private_dir)
        self.key_path = self.private_dir / "cursor.key"
        self.default_page_size = default_page_size
        self.max_page_size = max_page_size

    def list_history(
        self,
        paths: UserPaths,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
        cursor: str | None = None,
        page_size: int | None = None,
    ) -> dict[str, Any]:
        size = page_size or self.default_page_size
        if size < 1 or size > self.max_page_size:
            raise ValueError(f"page_size must be between 1 and {self.max_page_size}")
        if from_date and to_date and from_date > to_date:
            raise ValueError("from_date cannot be after to_date")
        query = HistoryQuery(from_date, to_date, size)
        frame = self._frame(paths)
        if from_date:
            frame = frame[frame["Date"].dt.date >= from_date]
        if to_date:
            frame = frame[frame["Date"].dt.date <= to_date]
        summaries = self._summaries(frame)
        if cursor:
            boundary = self._decode_cursor(cursor, paths.username, query.fingerprint())
            summaries = [item for item in summaries if self._key(item) < tuple(boundary)]
        selected = summaries[: size + 1]
        has_more = len(selected) > size
        items = selected[:size]
        next_cursor = None
        if has_more and items:
            next_cursor = self._encode_cursor(self._key(items[-1]), paths.username, query.fingerprint())
        return {"items": items, "next_cursor": next_cursor, "freshness": self.freshness(paths)}

    def get_workout(self, paths: UserPaths, activity_id: str | int) -> dict[str, Any] | None:
        frame = self._frame(paths)
        selected = frame[frame["Activity_ID"].astype(str) == str(activity_id)]
        if selected.empty:
            return None
        selected = selected.sort_values(["Exercise_Order", "Set_Index"], kind="stable")
        muscle_mappings = load_muscle_group_mappings(paths.progression_settings)
        first = selected.iloc[0]
        sets = []
        for _, row in selected.iterrows():
            item = {
                "set_index": self._integer(row.get("Set_Index"), "Set_Index"),
                "exercise_order": self._integer(row.get("Exercise_Order"), "Exercise_Order"),
                "exercise": str(row.get("Exercise", "")),
                "app_exercise_id": str(row.get("App_Exercise_ID", "")),
                "app_exercise_name": str(row.get("App_Exercise_Name", row.get("Exercise", ""))),
                "garmin_exercise_name": str(row.get("Garmin_Exercise_Name", "")),
                "garmin_category": str(row.get("Garmin_Category", "")),
                "reps": self._integer(row.get("Reps"), "Reps"),
                "weight_kg": self._number(row.get("Weight_kg")),
                "bilateral": bool(row.get("Bilateral", False)),
                "superset_group": self._optional_text(row.get("Superset_Group")),
                "routine_id": self._optional_text(row.get("Routine_ID")),
                "routine_revision": self._integer(row.get("Routine_Revision"), "Routine_Revision") if self._optional_text(row.get("Routine_Revision")) else None,
                "set_role": str(row.get("Set_Role") or "work").strip().lower(),
                "workout_step_index": self._integer(row.get("Workout_Step_Index"), "Workout_Step_Index") if self._optional_text(row.get("Workout_Step_Index")) else None,
            }
            muscle_mapping = muscle_mappings.get(item["app_exercise_name"], {})
            item["primary_muscle_groups"] = list(muscle_mapping.get("primary", []))
            item["primary_muscle_group"] = self._optional_text(
                item["primary_muscle_groups"][0] if item["primary_muscle_groups"] else None
            )
            item["secondary_muscle_groups"] = list(muscle_mapping.get("secondary", []))
            item["muscle_group_labels"] = list(muscle_mapping.get("labels", []))
            sets.append({key: item[key] for key in self.DETAIL_FIELDS})
        return {
            "activity_id": str(first["Activity_ID"]),
            "date": first["Date"].date().isoformat(),
            "start_time": self._timestamp(first["Workout_Start_Time"]),
            "workout_name": str(first.get("Workout_Name", "")),
            "sets": sets,
            "freshness": self.freshness(paths),
        }

    def get_last_workout(self, paths: UserPaths) -> dict[str, Any] | None:
        frame = self._frame(paths)
        summaries = self._summaries(frame)
        return self.get_workout(paths, summaries[0]["activity_id"]) if summaries else None

    def assign_routine(
        self,
        paths: UserPaths,
        activity_id: str | int,
        routine_id: str,
        routine_revision: int,
    ) -> dict[str, Any]:
        """Attach an immutable routine reference without changing performed sets."""
        normalized_routine_id = str(routine_id).strip()
        if not normalized_routine_id or len(normalized_routine_id) > 100:
            raise ValueError("routine_id is invalid")
        if type(routine_revision) is not int or routine_revision < 1:
            raise ValueError("routine_revision must be a positive integer")
        if not paths.history.exists() or paths.history.stat().st_size == 0:
            raise ValueError("Workout not found")

        lock_path = paths.history.with_suffix(paths.history.suffix + ".lock")
        with file_lock(lock_path):
            frame = pd.read_csv(paths.history)
            if "Activity_ID" not in frame.columns:
                raise ValueError("Workout not found")
            selected = frame["Activity_ID"].astype(str) == str(activity_id)
            if not selected.any():
                raise ValueError("Workout not found")
            frame.loc[selected, "Routine_ID"] = normalized_routine_id
            frame.loc[selected, "Routine_Revision"] = routine_revision
            atomic_write_bytes(paths.history, frame.to_csv(index=False).encode("utf-8"))

        return {
            "activity_id": str(activity_id),
            "routine_id": normalized_routine_id,
            "routine_revision": routine_revision,
            "set_count": int(selected.sum()),
        }

    def freshness(self, paths: UserPaths) -> dict[str, str | None]:
        synced = self.private_dir / "sync" / f"{paths.username}.json"
        last_synced = None
        if synced.exists() and not synced.is_symlink():
            try:
                last_synced = json.loads(synced.read_text(encoding="utf-8")).get("last_synced_at")
            except (OSError, json.JSONDecodeError):
                pass
        modified = datetime.fromtimestamp(paths.history.stat().st_mtime, timezone.utc).isoformat() if paths.history.exists() else None
        return {"history_modified_at": modified, "last_synced_at": last_synced}

    def _frame(self, paths: UserPaths) -> pd.DataFrame:
        if not paths.history.exists():
            return pd.DataFrame()
        return load_history_csv(paths.history)

    def _summaries(self, frame: pd.DataFrame) -> list[dict[str, Any]]:
        if frame.empty:
            return []
        result = []
        for activity_id, group in frame.groupby(frame["Activity_ID"].astype(str), sort=False):
            first = group.sort_values(["Workout_Start_Time", "Exercise_Order"], kind="stable").iloc[0]
            item = {
                "activity_id": str(activity_id),
                "date": first["Date"].date().isoformat(),
                "start_time": self._timestamp(group["Workout_Start_Time"].max()),
                "workout_name": str(first.get("Workout_Name", "")),
                "exercise_count": int(group["App_Exercise_ID"].nunique()),
                "set_count": int(len(group)),
            }
            result.append({key: item[key] for key in self.SUMMARY_FIELDS})
        result.sort(key=self._key, reverse=True)
        return result

    @staticmethod
    def _key(item: dict[str, Any]) -> tuple[str, str]:
        return str(item["start_time"]), str(item["activity_id"])

    def _key_bytes(self) -> bytes:
        if not self.key_path.exists():
            atomic_write_bytes(self.key_path, secrets.token_bytes(32))
        return self.key_path.read_bytes()

    def _encode_cursor(self, key: tuple[str, str], username: str, fingerprint: str) -> str:
        body = json.dumps(list(key), separators=(",", ":")).encode()
        signature = hmac.new(self._key_bytes(), body + username.encode() + fingerprint.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(body + signature).decode().rstrip("=")

    def _decode_cursor(self, cursor: str, username: str, fingerprint: str) -> list[str]:
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            body, actual = raw[:-32], raw[-32:]
            expected = hmac.new(self._key_bytes(), body + username.encode() + fingerprint.encode(), hashlib.sha256).digest()
            if not hmac.compare_digest(actual, expected):
                raise ValueError
            value = json.loads(body)
            if not isinstance(value, list) or len(value) != 2 or not all(isinstance(x, str) for x in value):
                raise ValueError
            return value
        except Exception as exc:
            raise ValueError("Invalid or expired cursor") from exc

    @staticmethod
    def _timestamp(value: Any) -> str:
        return pd.Timestamp(value).isoformat()

    @staticmethod
    def _integer(value: Any, field: str = "value") -> int:
        if pd.isna(value):
            return 0
        try:
            numeric = Decimal(str(value).strip())
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"{field} must be a whole number; got {value!r}") from exc
        if not numeric.is_finite() or numeric != numeric.to_integral_value():
            raise ValueError(f"{field} must be a whole number; got {value!r}")
        return int(numeric)

    @staticmethod
    def _number(value: Any) -> float:
        return float(value) if not pd.isna(value) else 0.0

    @staticmethod
    def _optional_text(value: Any) -> str | None:
        return None if value is None or pd.isna(value) or str(value).strip() == "" else str(value)
