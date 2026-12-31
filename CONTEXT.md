# Gym Target

Gym Target plans strength training, sends editable plans to Garmin, and compares those plans with performed workouts.

## Language

**Routine**:
A user-named, versioned prescription of exercises and set counts. It excludes reps and weights.
_Avoid_: Workout group, automatically detected template

**Routine revision**:
An immutable snapshot of a routine used as the reference for planned and realized workouts. Editing a routine creates a new revision.

**Planned workout**:
An editable workout derived from a routine revision, with progression-calculated or user-edited reps and weights.
_Avoid_: Routine, target

**Realized workout**:
The sets, reps, and weights recorded for a performed workout session.
_Avoid_: Planned workout, routine

**Routine difference**:
A descriptive comparison of routine, planned, and realized exercise-set totals. A difference is informative and does not invalidate a workout.

**Primary muscle**:
A muscle identified as a main mover for an exercise. An exercise can have multiple primary muscles, and each receives credit for every performed set.

**Secondary muscle**:
A muscle identified as an assisting mover for an exercise. It receives secondary-set credit and is distinct from a stabilizer.

**General muscle label**:
A broad anatomical region such as Chest, Back, Legs, Shoulders, Arms, or Core. Labels are stored separately from specific primary and secondary muscles, and each label receives one set of label volume per performed set.
