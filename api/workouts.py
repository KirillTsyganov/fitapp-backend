"""Turns a performed routine into history: which exercises were done, for how long, and which body areas they trained."""
from datetime import datetime, timezone

from body_areas import BODY_AREAS, infer_areas
from models import ExerciseLog, Flow, WorkoutLog
from schemas import ActivityCreate, WorkoutLogCreate

# Training outside the app is entered in minutes; this puts it on the same scale as sets. A rough estimate.
MINUTES_PER_SET = 5
MAX_ESTIMATED_SETS = 12
LEGACY_SET_SECONDS = 30  # routines saved before allocated_seconds existed


def performed_exercises(flow: Flow) -> list[tuple[str, dict]]:
    """(original id, exercise with the user's edits applied), in the user's saved order."""
    originals = {
        f'{block_index}:{index}': exercise
        for block_index, block in enumerate(flow.routine_data.get('blocks') or [])
        for index, exercise in enumerate(block.get('exercises') or [])
    }
    saved = flow.customization.data if flow.customization else {}
    order = [i for block in saved.get('blocks') or [] for i in block] or list(originals)
    edits = saved.get('edits') or {}
    return [(i, {**originals[i], **edits.get(i, {})}) for i in order if i in originals]


def build_log(flow: Flow, data: WorkoutLogCreate) -> WorkoutLog | None:
    """None when no set was done. Areas come from the stored routine, never from the client."""
    exercises, planned_seconds, all_done = [], 0, True
    for exercise_id, exercise in performed_exercises(flow):
        planned = max(1, exercise.get('sets') or 1)
        done = min(data.sets_completed.get(exercise_id, 0), planned)
        seconds = exercise.get('allocated_seconds') or LEGACY_SET_SECONDS
        planned_seconds += planned * (seconds + (exercise.get('rest_seconds') or 0))
        all_done = all_done and done == planned
        if not done:
            continue
        primary, secondary = exercise.get('primary_areas'), exercise.get('secondary_areas')
        if primary is None:
            primary, secondary = infer_areas(exercise.get('name'), exercise.get('target_pattern'))
        primary = [a for a in dict.fromkeys(primary) if a in BODY_AREAS]
        exercises.append(ExerciseLog(
            position=len(exercises),
            name=str(exercise.get('name') or 'Exercise')[:200],
            modality=exercise.get('modality') or 'calisthenics',
            primary_areas=primary,
            secondary_areas=[a for a in dict.fromkeys(secondary or []) if a in BODY_AREAS and a not in primary],
            sets_planned=planned,
            sets_completed=done,
            active_seconds=done * seconds,
            rpe=exercise.get('rpe'),
        ))
    if not exercises:
        return None
    return WorkoutLog(
        user_id=flow.user_id, flow_id=flow.id, client_id=data.client_id, name=flow.name, completed=all_done,
        planned_seconds=planned_seconds, elapsed_seconds=data.elapsed_seconds, exercises=exercises,
    )


def build_activity(user_id: int, data: ActivityCreate) -> WorkoutLog:
    """Training done outside the app, such as a run or a gym session."""
    seconds = data.minutes * 60
    sets = data.sets or min(MAX_ESTIMATED_SETS, max(1, round(data.minutes / MINUTES_PER_SET)))
    primary = list(dict.fromkeys(data.primary_areas))
    performed_at = data.performed_at or datetime.now(timezone.utc)
    return WorkoutLog(
        user_id=user_id, flow_id=None, client_id=data.client_id, name=data.name, completed=True,
        planned_seconds=seconds, elapsed_seconds=seconds,
        performed_at=performed_at.astimezone(timezone.utc).replace(tzinfo=None),
        exercises=[ExerciseLog(
            position=0, name=data.name, modality=data.modality, primary_areas=primary,
            secondary_areas=[a for a in dict.fromkeys(data.secondary_areas) if a not in primary],
            sets_planned=sets, sets_completed=sets, active_seconds=seconds,
        )],
    )
