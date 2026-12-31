from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class PlannedExerciseInput(BaseModel):
    """One editable strength exercise accepted by Garmin write tools."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, description="Human-readable exercise label.")]
    app_exercise_id: Annotated[str | None, Field(description="Stable Gym Target snake_case exercise identifier.")] = None
    app_exercise_name: Annotated[str | None, Field(description="Gym Target display name used in history and progression.")] = None
    category: Annotated[str, Field(min_length=1, description="Garmin exercise category from list_exercise_mappings.")]
    exercise_name: Annotated[str, Field(min_length=1, description="Garmin exercise name from list_exercise_mappings.")]
    sets: Annotated[int, Field(ge=1, description="Number of work sets.")]
    reps: Annotated[int, Field(ge=1, le=1000, description="Repetitions in each work set.")]
    weight_kg: Annotated[float, Field(ge=0, le=10000, description="Target weight in kilograms.")]
    rest_seconds: Annotated[int, Field(ge=0, le=86400, description="Rest after each work set.")] = 90
    bilateral: bool = False
    superset_group: Annotated[str | None, Field(description="Shared label for adjacent exercises in one superset.")] = None


class PlannedWorkoutInput(BaseModel):
    """Editable representation returned by get_planned_garmin_workout."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    routine_id: Annotated[
        str,
        Field(min_length=1, description="Required user-scoped routine identifier; the current revision is captured when previewed."),
    ]

    name: Annotated[
        str,
        Field(
            min_length=1,
            validation_alias=AliasChoices("name", "title"),
            description="Workout name. The legacy input key 'title' is also accepted.",
        ),
    ]
    description: str = ""
    sport_type: Literal["strength_training"] = "strength_training"
    exercises: Annotated[list[PlannedExerciseInput], Field(min_length=1)]

    def as_authored_workout(self) -> dict:
        """Convert the public read/write DTO to the draft builder's canonical shape."""
        value = self.model_dump()
        return {
            "routine_id": value["routine_id"],
            "title": value["name"],
            "description": value["description"],
            "exercises": value["exercises"],
        }


class RoutineExerciseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=120)]
    app_exercise_id: Annotated[str, Field(min_length=1, max_length=100)]
    sets: Annotated[int, Field(ge=1, le=50)]
    superset_group: Annotated[str | None, Field(max_length=30)] = None
    optional: bool = False


class RoutineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=80)]
    exercises: Annotated[list[RoutineExerciseInput], Field(min_length=1, max_length=50)]

    def as_routine(self) -> tuple[str, list[dict]]:
        value = self.model_dump()
        return value["name"], value["exercises"]
