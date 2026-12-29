"""Turns a performed routine into history: which exercises were done, for how long, and which body areas they trained."""
from datetime import datetime, timezone

from models import ExerciseLog, Flow, WorkoutLog
from schemas import ActivityCreate, WorkoutLogCreate

# Training outside the app is entered in minutes; this puts it on the same scale as sets. A rough estimate.
MINUTES_PER_SET = 5
MAX_ESTIMATED_SETS = 12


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
        planned = exercise['sets']
        done = min(data.sets_completed.get(exercise_id, 0), planned)
        seconds = exercise['allocated_seconds']
        planned_seconds += planned * (seconds + exercise['rest_seconds'])
        all_done = all_done and done == planned
        if not done:
            continue
        primary = list(dict.fromkeys(exercise['primary_areas']))
        exercises.append(ExerciseLog(
            position=len(exercises),
            name=exercise['name'][:200],
            modality=exercise['modality'],
            primary_areas=primary,
            secondary_areas=[a for a in dict.fromkeys(exercise['secondary_areas']) if a not in primary],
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
