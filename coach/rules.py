"""Deterministic guardrails run before (constraints) and after (validation) LLM generation."""
import re

from schemas import CoachReply, CoachWorkoutResponse

from .memory import UserSnapshot

HEAVY_PRESS_MIN_RPE = 7
HIGH_VOLUME_MIN_SETS = 3
SHORT_REST_HOURS = 12
# The requested time is a guide: only a routine that clearly misses it is sent back.
FLOW_TIME_TOLERANCE_PERCENT = 25
FLOW_TIME_MIN_TOLERANCE_SECONDS = 120
FLOW_TIME_MAX_TOLERANCE_SECONDS = 600
MAX_ROUTINE_SECONDS = 2 * 3600
MAX_EXERCISES = 20
DEFAULT_REST_SECONDS = 15
MAX_SETS = 50
# Setup time added at every change of exercise; the frontend runner (utils/flowSteps.js) must use the same value.
TRANSITION_BUFFER_SECONDS = 5

BLOCK_ORDER = (
    'Prep / Dynamic Flow',
    'Primary Skill / Strength',
    'Accessory / Hypertrophy',
    'Down-Regulation / Cool Down',
)
_OVERHEAD_PRESS = re.compile(
    r'overhead press|\bohp\b|military press|shoulder press|push press|strict press|\bjerk\b', re.I
)
_STRAIGHT_ARM = re.compile(
    r'planche|front lever|back lever|iron cross|maltese|victorian|straight[- ]arm', re.I
)
_HAS_NUMBER = re.compile(r'\d')


def pre_generation_constraints(snapshot: UserSnapshot) -> list[str]:
    """Hard constraints derived from user state, injected into the prompt."""
    constraints = []
    for area, load in snapshot.areas.items():
        if load.fatigue == 'high':
            name = area.replace('_', ' ')
            constraints.append(
                f'{name}: trained hard in the last 48h ({load.strength_sets_48h:g} sets). No heavy or high-volume '
                f'{name} work today; other areas or light mobility are fine.'
            )
    hours = snapshot.hours_since_last_strength
    if hours is not None and hours < SHORT_REST_HOURS:
        constraints.append(
            f'Last strength work was {hours:.0f}h ago: keep the next routine low intensity (mobility, yoga, light technique work).'
        )
    return constraints


def station_sequence(response: CoachWorkoutResponse) -> list:
    """Exercises in the order the runner plays them, one entry per set (mirrors frontend buildSteps)."""
    sequence = []
    for block in sorted(response.blocks or [], key=lambda b: BLOCK_ORDER.index(b.block_name)):
        if block.structure == 'circuit' and len(block.exercises) > 1:
            for round_number in range(1, max(ex.sets for ex in block.exercises) + 1):
                sequence.extend(ex for ex in block.exercises if round_number <= ex.sets)
        else:
            for ex in block.exercises:
                sequence.extend([ex] * max(ex.sets, 0))
    return sequence


def fill_missing_rest(response: CoachWorkoutResponse) -> None:
    """A forgotten rest is not worth a second AI call; the final set never uses its rest anyway."""
    for block in response.blocks or []:
        for ex in block.exercises:
            if not ex.rest_seconds:
                ex.rest_seconds = DEFAULT_REST_SECONDS


def total_seconds(response: CoachWorkoutResponse) -> int:
    """Work time plus rest after every set but the last, plus a buffer at each exercise change."""
    sequence = station_sequence(response)
    total = 0
    for i, ex in enumerate(sequence):
        total += ex.allocated_seconds
        if i == len(sequence) - 1:
            break
        total += ex.rest_seconds or 0
        if sequence[i + 1] is not ex:
            total += TRANSITION_BUFFER_SECONDS
    return total


def total_minutes(response: CoachWorkoutResponse) -> int:
    return max(1, round(total_seconds(response) / 60))


def _exercise_violations(response: CoachWorkoutResponse, require_rpe: bool = True) -> list[str]:
    violations = []
    heavy_press_seen = None
    for block in response.blocks:
        if block.structure == 'circuit':
            if len(block.exercises) < 2:
                violations.append(f"'{block.block_name}': a circuit needs at least 2 exercises.")
            elif len({ex.sets for ex in block.exercises}) > 1:
                violations.append(
                    f"'{block.block_name}': circuit exercises must share the same sets value (the number of rounds)."
                )
        for ex in block.exercises:
            if ex.sets < 1:
                violations.append(f"'{ex.name}': sets must be at least 1.")
            if not _HAS_NUMBER.search(ex.reps_or_duration):
                violations.append(f"'{ex.name}': reps_or_duration must include a number of reps or seconds.")
            if ex.allocated_seconds < 1:
                violations.append(f"'{ex.name}': allocated_seconds must be at least 1 (active seconds for one set).")
            if not ex.primary_areas and ex.modality != 'yoga':  # yoga includes breathing
                violations.append(f"'{ex.name}': primary_areas needs at least one body area.")
            if ex.rpe is None and require_rpe:
                violations.append(f"'{ex.name}': rpe is required.")

            if (
                ex.modality == 'weights'
                and _OVERHEAD_PRESS.search(ex.name)
                and (ex.rpe or 0) >= HEAVY_PRESS_MIN_RPE
            ):
                heavy_press_seen = heavy_press_seen or ex.name
            elif (
                heavy_press_seen
                and ex.modality == 'calisthenics'
                and _STRAIGHT_ARM.search(ex.name)
                and ex.sets >= HIGH_VOLUME_MIN_SETS
            ):
                violations.append(
                    f"'{ex.name}': high-volume straight-arm work must not follow heavy overhead press "
                    f"('{heavy_press_seen}'); move it before the press or reduce it."
                )
    return violations


def validate_reply(reply: CoachReply, may_create: bool) -> list[str]:
    """Chat validation. `may_create`: exercises were listed since the last flow, so the user had a chance to agree."""
    if not reply.blocks:
        text = reply.message.casefold()
        missing = [name for name in reply.proposed_exercises or [] if name.casefold() not in text]
        if missing:
            return [f'"message" must list every proposed exercise by the same name; missing: {", ".join(missing)}.']
        return []
    if reply.diagnostic_needed:
        return ['Leave blocks null until the safety question is answered.']
    if not may_create:
        return ['Do not create a flow yet: set blocks to null, list the exercises in "message" and in '
                'proposed_exercises, and ask whether they are happy with them.']
    if not reply.flow_name.strip() or not reply.target_focus.strip():
        return ['A flow needs flow_name and target_focus.']
    return validate_flow(reply, reply.estimated_total_minutes)


def saved_routine_violations(response: CoachWorkoutResponse) -> list[str]:
    """A routine sent by the client, such as one entered by hand: the usual rules (effort is optional) plus size limits."""
    exercises = [ex for block in response.blocks or [] for ex in block.exercises]
    if not exercises or not response.flow_name.strip() or not response.target_focus.strip():
        return ['A routine needs a name, a focus and at least one exercise.']
    if len(exercises) > MAX_EXERCISES or any(ex.sets > MAX_SETS for ex in exercises):
        return ['The routine is too large.']
    if total_seconds(response) > MAX_ROUTINE_SECONDS:
        return ['The routine is too long.']
    return _exercise_violations(response, require_rpe=False)


def validate_flow(response: CoachWorkoutResponse, target_minutes: int | None = None) -> list[str]:
    """Blocks, exercises and time bounds must pass."""
    if not response.blocks:
        return ['blocks are required for a flow.']

    violations = _exercise_violations(response)

    # Every exercise that is followed by another set or exercise needs a rest to schedule.
    sequence = station_sequence(response)
    for ex in {id(e): e for e in sequence[:-1]}.values():
        if not ex.rest_seconds:
            violations.append(f"'{ex.name}': rest_seconds is required (only the final exercise may omit it).")

    if target_minutes is None:
        return violations
    target_seconds = target_minutes * 60
    tolerance = min(
        FLOW_TIME_MAX_TOLERANCE_SECONDS,
        max(FLOW_TIME_MIN_TOLERANCE_SECONDS, target_seconds * FLOW_TIME_TOLERANCE_PERCENT // 100),
    )
    total = total_seconds(response)
    if abs(total - target_seconds) > tolerance:
        violations.append(
            f'Computed session time is {total}s ({total / 60:.1f} min): sum of sets x allocated_seconds, '
            f'rest_seconds after every set except the last, and {TRANSITION_BUFFER_SECONDS}s per exercise change. '
            f'It should take about {target_minutes} minutes, so aim for {target_seconds - tolerance}-{target_seconds + tolerance}s. '
            'Adjust sets, allocated_seconds or rest_seconds, or remove an exercise.'
        )
    return violations
