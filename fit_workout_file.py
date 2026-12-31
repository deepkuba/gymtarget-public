from __future__ import annotations

import secrets
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

from garmin_fit_sdk import Decoder, Encoder, Profile, Stream


MAX_FIT_BYTES = 1024 * 1024

FIT_EXERCISE_ALIASES = {
    ("sled_exercise_name", "pull"): "backward_drag",
}


@dataclass(frozen=True)
class WorkoutFitSummary:
    name: str
    steps: int
    serial_number: int
    created_at: datetime
    size: int


def _enum_value(type_name: str, label: str) -> int:
    normalized = unicodedata.normalize("NFKC", label).strip().lower()
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized).strip("_")
    normalized = FIT_EXERCISE_ALIASES.get((type_name, normalized), normalized)
    values = Profile["types"].get(type_name, {})
    for value, name in values.items():
        if str(name).lower() == normalized:
            return int(value)
    raise ValueError(f"Unknown FIT {type_name}: {label}")


def _positive_int(value: object, field: str, *, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer") from exc
    if not 1 <= parsed <= maximum:
        raise ValueError(f"{field} is out of range")
    return parsed


def _weight(value: object) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("target_weight must be numeric") from exc
    if not 0 <= parsed <= 10000:
        raise ValueError("target_weight is out of range")
    return parsed


def encode_strength_workout_fit(
    name: str,
    rows: Iterable[dict[str, object]],
    *,
    description: str = "",
    now: Callable[[], datetime] | None = None,
    serial_number: int | None = None,
) -> bytes:
    """Encode editable Gym Target rows as one self-contained Garmin FIT workout."""
    title = str(name).strip()
    if not title or len(title) > 100:
        raise ValueError("Workout name is required and must not exceed 100 characters")
    source_rows = list(rows)
    if not source_rows or len(source_rows) > 50:
        raise ValueError("Workout must contain between 1 and 50 exercises")

    created_at = (now or (lambda: datetime.now(timezone.utc)))()
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    created_at = created_at.astimezone(timezone.utc)
    identity = int(serial_number if serial_number is not None else secrets.randbits(32)) & 0xFFFFFFFF
    if identity == 0:
        identity = 1

    steps: list[dict[str, object]] = []
    titles: list[tuple[str, str, str]] = []
    seen_titles: set[tuple[str, str]] = set()

    def add_active(row: dict[str, object], suffix: str = "") -> int:
        category = str(row.get("category") or "").strip().lower()
        exercise = str(row.get("exercise_name") or "").strip().lower()
        if not category or not exercise:
            raise ValueError("Every exercise requires Garmin category and exercise_name")
        exercise_value = _enum_value(f"{category}_exercise_name", exercise)
        display = str(row.get("app_exercise_name") or row.get("exercise") or exercise).strip()
        if not display:
            raise ValueError("Every exercise requires a display name")
        reps = _positive_int(row.get("reps", 8), "reps", maximum=1000)
        weight = _weight(row.get("target_weight", row.get("weight_kg", 0)))
        sets = _positive_int(row.get("sets_count", row.get("sets", 1)), "sets_count", maximum=50)
        role = "optional" if bool(row.get("optional", False)) else "required"
        notes = (
            f"{display}{suffix} - {sets}x{reps} at {weight:g}kg\n"
            f"GT_ID={str(row.get('app_exercise_id') or '').strip()}\n"
            f"GT_NAME={display}\nGT_SET_ROLE={role}"
        )
        index = len(steps)
        steps.append({
            "mesg_num": Profile["mesg_num"]["WORKOUT_STEP"],
            "message_index": index,
            "duration_type": "reps",
            "duration_value": reps,
            "target_type": "open",
            "target_value": 0,
            "intensity": "active",
            "notes": notes,
            "exercise_category": category,
            "exercise_name": exercise_value,
            "exercise_weight": weight,
            "weight_display_unit": "kilogram",
        })
        key = (category, exercise)
        if key not in seen_titles:
            seen_titles.add(key)
            titles.append((category, exercise, display))
        return index

    for row in source_rows:
        start = add_active(row, " (left)" if row.get("bilateral") else "")
        if row.get("bilateral"):
            add_active(row, " (right)")
        rest_seconds = int(row.get("rest_seconds", 90) or 0)
        if not 0 <= rest_seconds <= 86400:
            raise ValueError("rest_seconds is out of range")
        if rest_seconds:
            steps.append({
                "mesg_num": Profile["mesg_num"]["WORKOUT_STEP"],
                "message_index": len(steps),
                "duration_type": "time",
                "duration_value": rest_seconds * 1000,
                "target_type": "open",
                "target_value": 0,
                "intensity": "rest",
                "notes": f"Rest {rest_seconds // 60}:{rest_seconds % 60:02d}",
            })
        steps.append({
            "mesg_num": Profile["mesg_num"]["WORKOUT_STEP"],
            "message_index": len(steps),
            "duration_type": "repeat_until_steps_cmplt",
            "duration_value": start,
            "target_type": "open",
            "target_value": _positive_int(row.get("sets_count", row.get("sets", 1)), "sets_count", maximum=50),
        })

    encoder = Encoder()
    encoder.write_mesg({
        "mesg_num": Profile["mesg_num"]["FILE_ID"],
        "type": "workout",
        "manufacturer": "development",
        "product": 1,
        "serial_number": identity,
        "time_created": created_at,
    })
    encoder.write_mesg({
        "mesg_num": Profile["mesg_num"]["WORKOUT"],
        "wkt_name": title,
        "wkt_description": str(description)[:500],
        "sport": "training",
        "sub_sport": "strength_training",
        "num_valid_steps": len(steps),
    })
    for step in steps:
        encoder.write_mesg(step)
    for index, (category, exercise, display) in enumerate(titles):
        encoder.write_mesg({
            "mesg_num": Profile["mesg_num"]["EXERCISE_TITLE"],
            "message_index": index,
            "exercise_category": category,
            "exercise_name": _enum_value(f"{category}_exercise_name", exercise),
            "wkt_step_name": display,
        })
    payload = bytes(encoder.close())
    validate_workout_fit(payload)
    return payload


def validate_workout_fit(payload: bytes, *, max_bytes: int = MAX_FIT_BYTES) -> WorkoutFitSummary:
    if not isinstance(payload, bytes) or not payload or len(payload) > max_bytes:
        raise ValueError("File is not a valid FIT workout")
    try:
        integrity = Decoder(Stream.from_byte_array(bytearray(payload))).check_integrity()
        messages, errors = Decoder(Stream.from_byte_array(bytearray(payload))).read()
    except Exception as exc:
        raise ValueError("File is not a valid FIT workout") from exc
    if not integrity or errors:
        raise ValueError("File is not a valid FIT workout")
    file_ids = messages.get("file_id_mesgs", [])
    workouts = messages.get("workout_mesgs", [])
    steps = messages.get("workout_step_mesgs", [])
    if not file_ids or file_ids[0].get("type") != "workout" or not workouts or not steps:
        raise ValueError("File is not a valid FIT workout")
    created = file_ids[0].get("time_created")
    if not isinstance(created, datetime):
        created = datetime.now(timezone.utc)
    return WorkoutFitSummary(
        name=str(workouts[0].get("wkt_name") or "Workout"),
        steps=len(steps),
        serial_number=int(file_ids[0].get("serial_number") or 0),
        created_at=created,
        size=len(payload),
    )
