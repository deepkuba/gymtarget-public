from __future__ import annotations

import re
import unicodedata
from typing import Any


APP_EXERCISE_ID_PATTERN = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*\Z")
_METADATA_PATTERN = re.compile(r"(?:^|\n)GT_(ID|NAME)=([^\r\n]*)", re.IGNORECASE)
_ROUTINE_PATTERN = re.compile(r"(?:^|\n)GT_ROUTINE_(ID|REVISION)=([^\r\n]*)", re.IGNORECASE)
_SET_ROLE_PATTERN = re.compile(r"(?:^|\n)GT_SET_ROLE=([^\r\n]*)", re.IGNORECASE)
SET_ROLES = frozenset({"warmup", "required", "optional", "work"})


# Stable exercise identity is language-neutral. Display aliases may be localized,
# but every alias in one entry resolves to the same ID and canonical display name.
EXERCISE_CATALOG: dict[str, tuple[str, tuple[str, ...]]] = {
    "alternating_dumbbell_row": (
        "Alternating Dumbbell Row",
        (
            "Wiosłowanie hantlem",
            "Wiosłowanie hantlem — prawa strona",
            "Wiosłowanie hantlem — lewa strona",
            "Wiosłowanie hantlem - prawa strona",
            "Wiosłowanie hantlem - lewa strona",
        ),
    ),
    "band_assisted_pull_up": (
        "Band Assisted Pull Up",
        ("Podciąganie na maszynie z asystą",),
    ),
    "barbell_bench_press": (
        "Barbell Bench Press",
        ("Wyciskanie sztangi na ławce płaskiej",),
    ),
    "barbell_deadlift": ("Barbell Deadlift", ("Martwy ciąg",)),
    "box_squat": ("Box Squat", ("Przysiad do skrzyni",)),
    "cable_crossover": (
        "Cable Crossover",
        ("Rozpiętki na bramie na wysokości klatki",),
    ),
    "calf_raise_on_leg_press": (
        "Calf Raise On Leg Press",
        ("Wspięcia na palce na suwnicy",),
    ),
    "chest_supported_dumbbell_row": (
        "Chest Supported Dumbbell Row",
        ("Wiosłowanie hantlami z podparciem klatki",),
    ),
    "dumbbell_lateral_raise": (
        "Dumbbell Lateral Raise",
        ("Unoszenie hantli bokiem",),
    ),
    "incline_barbell_bench_press": (
        "Incline Barbell Bench Press",
        ("Wyciskanie sztangi na ławce skośnej",),
    ),
    "lat_pulldown": (
        "Lat Pulldown",
        ("Ściąganie drążka wyciągu górnego",),
    ),
    "leg_press": ("Leg Press", ("Wypychanie nóg na suwnicy",)),
    "lying_leg_curl": (
        "Lying Leg Curl",
        ("Uginanie nóg leżąc na maszynie",),
    ),
    "machine_chest_press": (
        "Machine Chest Press",
        ("Wyciskanie na maszynie",),
    ),
    "pectoral_machine_fly": (
        "Pectoral Machine Fly",
        ("Rozpiętki na maszynie",),
    ),
    "rope_triceps_pushdown": (
        "Rope Triceps Pushdown",
        ("Prostowanie ramion z liną na wyciągu",),
    ),
    "weighted_sit_up": (
        "Weighted Sit Up",
        ("Brzuszki z obciążeniem",),
    ),
    "weighted_wall_squat": (
        "Weighted Wall Squat",
        ("Siad przy ścianie z obciążeniem",),
    ),
}


def _identity_key(value: Any) -> str:
    text = str(value or "").casefold().translate(str.maketrans({"ł": "l", "đ": "d"}))
    ascii_name = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_name).strip()


_ALIAS_TO_ID = {
    _identity_key(alias): exercise_id
    for exercise_id, (canonical_name, aliases) in EXERCISE_CATALOG.items()
    for alias in (exercise_id, canonical_name, *aliases)
}


# Garmin often returns a broader completed-activity identity than the one authored
# in Gym Target. These relationships are only safe when an exact routine revision
# and exercise position provide the missing context; they are not global aliases.
ROUTINE_GARMIN_COMPATIBLE_IDS: dict[str, frozenset[str]] = {
    "alternating_dumbbell_row": frozenset({"dumbbell_row", "row"}),
    "band_assisted_pull_up": frozenset({"lat_pulldown"}),
    "barbell_bench_press": frozenset({"bench_press"}),
    "barbell_deadlift": frozenset({"deadlift"}),
    "box_squat": frozenset({"squat", "weighted_squat"}),
    "cable_crossover": frozenset({"flye"}),
    "calf_raise_on_leg_press": frozenset({
        "seated_dumbbell_toe_raise",
        "weighted_seated_calf_raise",
    }),
    "dumbbell_lateral_raise": frozenset({"lateral_raise"}),
    "lying_leg_curl": frozenset({"leg_curl", "weighted_leg_curl"}),
    "machine_chest_press": frozenset({"bench_press", "chest_press_with_band"}),
    "pectoral_machine_fly": frozenset({"dumbbell_flye", "flye"}),
    "rope_triceps_pushdown": frozenset({"cable_kickback", "tricep_kickback"}),
    "weighted_sit_up": frozenset({"sit_up", "weighted_crunch"}),
}


def routine_garmin_identity_compatible(expected_id: Any, observed_id: Any) -> bool:
    expected = str(expected_id or "").strip()
    observed = str(observed_id or "").strip()
    return expected == observed or observed in ROUTINE_GARMIN_COMPATIBLE_IDS.get(expected, frozenset())


def canonical_exercise_id(name: str) -> str:
    """Resolve a known localized alias or build a deterministic fallback ID."""
    key = _identity_key(name)
    return _ALIAS_TO_ID.get(key) or key.replace(" ", "_") or "unknown_exercise"


def canonical_exercise_name(name: Any, app_exercise_id: Any = "") -> str:
    """Return the canonical display name for a known ID or localized alias."""
    exercise_id = _ALIAS_TO_ID.get(_identity_key(app_exercise_id))
    exercise_id = exercise_id or _ALIAS_TO_ID.get(_identity_key(name))
    if exercise_id:
        return EXERCISE_CATALOG[exercise_id][0]
    display_name = " ".join(str(name or app_exercise_id or "Unknown Exercise").replace("_", " ").split())
    return display_name.title()


def canonicalize_exercise_identity(app_exercise_id: Any, app_exercise_name: Any) -> tuple[str, str]:
    """Canonicalize a possibly localized ID/name pair without merging unknown explicit IDs."""
    raw_id = str(app_exercise_id or "").strip()
    raw_name = str(app_exercise_name or "").strip()
    known_id = _ALIAS_TO_ID.get(_identity_key(raw_id)) or _ALIAS_TO_ID.get(_identity_key(raw_name))
    if known_id:
        return known_id, EXERCISE_CATALOG[known_id][0]
    if APP_EXERCISE_ID_PATTERN.fullmatch(raw_id):
        return raw_id, canonical_exercise_name(raw_name, raw_id)
    fallback_name = raw_name or raw_id or "Unknown Exercise"
    return canonical_exercise_id(fallback_name), canonical_exercise_name(fallback_name)


def canonicalize_mapped_exercise_identity(
    app_exercise_id: Any,
    app_exercise_name: Any,
    garmin_exercise_name: Any,
) -> tuple[str, str]:
    """Use explicit identity, a known localized alias, or a language-neutral Garmin ID."""
    raw_id = str(app_exercise_id or "").strip()
    raw_name = str(app_exercise_name or "").strip()
    if raw_id or _ALIAS_TO_ID.get(_identity_key(raw_name)):
        return canonicalize_exercise_identity(raw_id, raw_name)
    garmin_name = str(garmin_exercise_name or "").strip()
    if garmin_name and garmin_name not in {"UNKNOWN", "UNCLASSIFIED"}:
        return canonicalize_exercise_identity("", garmin_name)
    return canonicalize_exercise_identity("", raw_name)


def exercise_metadata(app_exercise_id: str, app_exercise_name: str) -> str:
    exercise_id = str(app_exercise_id).strip()
    exercise_name = " ".join(str(app_exercise_name).splitlines()).strip()
    if not APP_EXERCISE_ID_PATTERN.fullmatch(exercise_id):
        raise ValueError("app_exercise_id must be a lowercase snake_case identifier")
    if not exercise_name:
        raise ValueError("app_exercise_name must not be empty")
    return f"GT_ID={exercise_id}\nGT_NAME={exercise_name}"


def parse_exercise_metadata(value: Any) -> dict[str, str]:
    text = str(value or "")
    parsed = {match.group(1).upper(): match.group(2).strip() for match in _METADATA_PATTERN.finditer(text)}
    exercise_id = parsed.get("ID", "")
    exercise_name = parsed.get("NAME", "")
    routine = {match.group(1).upper(): match.group(2).strip() for match in _ROUTINE_PATTERN.finditer(text)}
    routine_id = routine.get("ID", "")
    try:
        routine_revision = str(int(routine.get("REVISION", "")))
    except ValueError:
        routine_revision = ""
    role_match = _SET_ROLE_PATTERN.search(text)
    set_role = role_match.group(1).strip().lower() if role_match else ""
    return {
        "app_exercise_id": exercise_id if APP_EXERCISE_ID_PATTERN.fullmatch(exercise_id) else "",
        "app_exercise_name": exercise_name,
        "routine_id": routine_id if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", routine_id) else "",
        "routine_revision": routine_revision,
        "set_role": set_role if set_role in SET_ROLES else "",
    }


def metadata_from_mapping(value: Any) -> dict[str, str]:
    """Find GT metadata in a Garmin set/exercise response without trusting arbitrary fields."""
    if isinstance(value, dict):
        for key in ("description", "stepDescription", "exerciseDescription", "notes"):
            parsed = parse_exercise_metadata(value.get(key))
            if any(parsed.values()):
                return parsed
        for nested in value.values():
            parsed = metadata_from_mapping(nested)
            if any(parsed.values()):
                return parsed
    elif isinstance(value, list):
        for nested in value:
            parsed = metadata_from_mapping(nested)
            if any(parsed.values()):
                return parsed
    return {
        "app_exercise_id": "",
        "app_exercise_name": "",
        "routine_id": "",
        "routine_revision": "",
        "set_role": "",
    }


def resolve_exercise_identity(
    *,
    metadata: dict[str, str] | None,
    garmin_category: str,
    garmin_exercise_name: str,
    user_mappings: dict[str, dict[str, str]] | None = None,
) -> tuple[str, str]:
    """Resolve identity in the required metadata -> user map -> Garmin order."""
    metadata = metadata or {}
    metadata_id = str(metadata.get("app_exercise_id") or "").strip()
    metadata_name = str(metadata.get("app_exercise_name") or "").strip()
    if APP_EXERCISE_ID_PATTERN.fullmatch(metadata_id):
        return canonicalize_exercise_identity(metadata_id, metadata_name)
    if metadata_name:
        return canonicalize_exercise_identity("", metadata_name)

    matches = []
    for display_name, mapping in (user_mappings or {}).items():
        if (
            str(mapping.get("category") or "") == garmin_category
            and str(mapping.get("exerciseName") or mapping.get("exercise_name") or "") == garmin_exercise_name
        ):
            matches.append(str(display_name))
    # Ambiguous generic Garmin types must not silently merge distinct app exercises.
    if len(matches) == 1:
        return canonicalize_mapped_exercise_identity("", matches[0], garmin_exercise_name)

    fallback_name = (garmin_exercise_name or garmin_category or "Unclassified Lift").replace("_", " ").title()
    return canonicalize_exercise_identity("", fallback_name)
