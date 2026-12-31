from __future__ import annotations

from typing import Final


OPEN_EXERCISE_SOURCE_URL: Final = "https://github.com/MarvinNazari/exercise-images"
OPEN_EXERCISE_LICENSE_URL: Final = (
    "https://github.com/MarvinNazari/exercise-images/blob/main/LICENSE"
)
WGER_LICENSE_URL: Final = "https://creativecommons.org/licenses/by-sa/4.0/"


# Every entry is reviewed as an explicit Gym Target identity mapping. Do not
# infer media by name at render time: a plausible but different exercise is
# more harmful than an unavailable preview.
EXERCISE_MEDIA: Final[dict[str, dict[str, object]]] = {
    "alternating_dumbbell_row": {
        "illustration": {"slug": "dumbbell-row", "frames": ("start", "end"), "source_name": "Dumbbell Row"},
        "video": {"exercise_id": 81, "source_name": "Bent Over Dumbbell Rows (Single Arm)", "url": "https://wger.de/media/exercise-video/81/e77555c7-8165-44c9-904d-2007471d8232.mp4"},
    },
    "band_assisted_pull_up": {
        "illustration": {"slug": "assisted-pull-up", "frames": ("start", "end"), "source_name": "Assisted Pull-Up"},
        "video": {"exercise_id": 477, "source_name": "Pull Ups on Machine", "url": "https://wger.de/media/exercise-video/477/ad0da0a4-fe77-4c21-ba44-abb85a603f5f.mp4"},
    },
    "barbell_bench_press": {
        "illustration": {"slug": "bench-press", "frames": ("start", "end"), "source_name": "Barbell Bench Press"},
        "video": {"exercise_id": 73, "source_name": "Bench Press", "url": "https://wger.de/media/exercise-video/73/636fc5a2-b156-4de7-9c1a-6f9ff8a74ccb.MP4"},
    },
    "barbell_deadlift": {
        "illustration": {"slug": "deadlift", "frames": ("start", "end"), "source_name": "Deadlift"},
        "video": {"exercise_id": 184, "source_name": "Deadlifts", "url": "https://wger.de/media/exercise-video/184/264851ae-0fa3-4ff8-9f55-4208c7fe1f2d.mp4"},
    },
    "box_squat": {
        "illustration": {"slug": "box-squat", "frames": ("start", "end"), "source_name": "Box Squat"},
    },
    "cable_crossover": {
        "illustration": {"slug": "cable-crossover", "frames": ("start", "end"), "source_name": "Cable Crossover"},
    },
    "calf_raise_on_leg_press": {
        "illustration": {"slug": "leg-press-calf-raise", "frames": ("start", "end"), "source_name": "Leg Press Calf Raise"},
    },
    "chest_supported_dumbbell_row": {
        "illustration": {"slug": "chest-supported-dumbbell-row", "frames": ("start", "end"), "source_name": "Chest-Supported Dumbbell Row"},
    },
    "dumbbell_lateral_raise": {
        "illustration": {"slug": "lateral-raises", "frames": ("start", "end"), "source_name": "Lateral Raise"},
        "video": {"exercise_id": 348, "source_name": "Lateral Raises", "url": "https://wger.de/media/exercise-video/348/db747ec0-6f38-4735-a0e4-5e5048a7536c.mp4"},
    },
    "incline_barbell_bench_press": {
        "illustration": {"slug": "incline-bench-press", "frames": ("start", "end"), "source_name": "Incline Bench Press"},
        "video": {"exercise_id": 538, "source_name": "Incline Bench Press - Barbell", "url": "https://wger.de/media/exercise-video/538/1add5513-4c51-49d1-affe-e8ccfc6a4526.mp4"},
    },
    "lat_pulldown": {
        "illustration": {"slug": "lat-pulldown", "frames": ("start", "end"), "source_name": "Lat Pulldown"},
        "video": {"exercise_id": 355, "source_name": "Lat Pull Down (Straight Back)", "url": "https://wger.de/media/exercise-video/355/f4e760e3-bc34-4aa1-a1b4-650a07338377.mp4"},
    },
    "leg_press": {
        "illustration": {"slug": "leg-press", "frames": ("start", "end"), "source_name": "Leg Press"},
        "video": {"exercise_id": 371, "source_name": "Leg Press", "url": "https://wger.de/media/exercise-video/371/ead7ed04-41e9-46f2-86c4-72694229ba72.mp4"},
    },
    "lying_leg_curl": {
        "illustration": {"slug": "leg-curl", "frames": ("start", "end"), "source_name": "Leg Curl"},
        "video": {"exercise_id": 365, "source_name": "Leg Curls (laying)", "url": "https://wger.de/media/exercise-video/365/61c8c988-2a61-4254-b992-52f68b822eff.mp4"},
    },
    "machine_chest_press": {
        "illustration": {"slug": "chest-press-machine", "frames": ("start", "end"), "source_name": "Machine Chest Press"},
        "video": {"exercise_id": 1694, "source_name": "Flat Machine Press", "url": "https://wger.de/media/exercise-video/1694/f6e35627-9e39-4feb-92be-21e7837afe0c.MP4"},
    },
    "pectoral_machine_fly": {
        "illustration": {"slug": "pec-deck", "frames": ("start", "end"), "source_name": "Pec Deck"},
    },
    "rope_triceps_pushdown": {
        "illustration": {"slug": "tricep-pushdowns", "frames": ("start", "end"), "source_name": "Tricep Pushdown"},
        "video": {"exercise_id": 1900, "source_name": "Tricep Rope Pushdowns", "url": "https://wger.de/media/exercise-video/1900/f7a3e1ae-0cc7-4988-a82e-58e7a5a8e215.MP4"},
    },
    "weighted_sit_up": {
        "illustration": {"slug": "sit-up", "frames": ("start", "end"), "source_name": "Sit-Up", "note": "The movement is shown without the external load; the recorded load appears beside it."},
    },
    "weighted_wall_squat": {
        "illustration": {"slug": "wall-sit", "frames": ("hold",), "source_name": "Wall Sit", "note": "The hold is shown without the external load; the recorded load appears beside it."},
    },
}


def illustration_asset_names() -> dict[str, str]:
    """Return public asset name -> repository-relative path for reviewed media."""
    assets: dict[str, str] = {}
    for media in EXERCISE_MEDIA.values():
        illustration = media.get("illustration")
        if not isinstance(illustration, dict):
            continue
        slug = str(illustration["slug"])
        for frame in illustration["frames"]:
            public_name = f"exercises/{slug}/{frame}.webp"
            assets[public_name] = f"exercise-illustrations/{slug}/{frame}.webp"
    return assets
