"""Builds the user's training snapshot from logged workouts and formats it for prompt injection."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median

from sqlalchemy.orm import selectinload

from body_areas import BODY_AREAS
from models import Flow, WorkoutLog

WEEK_DAYS = 7
HISTORY_DAYS = 28
FATIGUE_WINDOW_HOURS = 48
FATIGUE_MODERATE_SETS = 5
FATIGUE_HIGH_SETS = 10
SECONDARY_WEIGHT = 0.5  # a set counts half for areas that only assist
# Below this there is too little history to call any area neglected.
MIN_WORKOUTS_FOR_BALANCE = 3
LOW_ATTENTION_SHARE = 0.25  # of the average sets per area
FLOW_LOOKBACK_DAYS = 14
FLOW_HISTORY_LIMIT = 5

TRAINING_KINDS = {'weights': 'strength', 'calisthenics': 'strength', 'mobility': 'mobility', 'yoga': 'mobility',
                  'cardio': 'cardio'}


@dataclass
class RecentFlow:
    name: str
    target_focus: str
    duration_minutes: int
    hours_ago: float
    exercises: list[str]


@dataclass
class AreaLoad:
    sets_7d: float = 0
    sets_28d: float = 0
    strength_sets_48h: float = 0
    days_since: float | None = None  # last time it was a primary area

    @property
    def fatigue(self) -> str:
        if self.strength_sets_48h >= FATIGUE_HIGH_SETS:
            return 'high'
        return 'moderate' if self.strength_sets_48h >= FATIGUE_MODERATE_SETS else 'low'


@dataclass
class UserSnapshot:
    areas: dict[str, AreaLoad] = field(default_factory=lambda: {a: AreaLoad() for a in BODY_AREAS})
    workouts_7d: int = 0
    workouts_28d: int = 0
    minutes_7d: int = 0
    minutes_28d: int = 0
    typical_minutes: int | None = None
    kind_minutes_28d: dict[str, int] = field(default_factory=dict)
    hours_since_last_workout: float | None = None
    hours_since_last_strength: float | None = None
    last_workout: str | None = None
    low_attention: list[str] = field(default_factory=list)
    flagged_joints: list[str] = field(default_factory=list)
    skill_goals: list[str] = field(default_factory=list)
    recent_flows: list[RecentFlow] = field(default_factory=list)


def _one_line(text, max_len: int) -> str:
    return ' '.join(str(text).split())[:max_len]


def clean_list(value, max_items: int = 10, max_len: int = 60) -> list[str]:
    """Normalize untrusted client input into short single-line strings."""
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value[:max_items]:
        if isinstance(item, str):
            text = _one_line(item, max_len)
            if text:
                cleaned.append(text)
    return cleaned


def _exercise_names(routine_data) -> list[str]:
    """Tolerant of malformed or older routine_data shapes."""
    blocks = routine_data.get('blocks') if isinstance(routine_data, dict) else None
    names = []
    for block in blocks if isinstance(blocks, list) else []:
        exercises = block.get('exercises') if isinstance(block, dict) else None
        for ex in exercises if isinstance(exercises, list) else []:
            if isinstance(ex, dict) and isinstance(ex.get('name'), str):
                names.append(_one_line(ex['name'], 60))
    return names


def _recent_flows(user_id: int, now: datetime) -> list[RecentFlow]:
    flows = (
        Flow.query
        .filter(Flow.user_id == user_id, Flow.created_at >= now - timedelta(days=FLOW_LOOKBACK_DAYS))
        .order_by(Flow.created_at.desc())
        .limit(FLOW_HISTORY_LIMIT)
        .all()
    )
    return [
        RecentFlow(
            name=_one_line(f.name, 120),
            target_focus=_one_line(f.target_focus, 120),
            duration_minutes=f.duration_minutes,
            hours_ago=(now - f.created_at).total_seconds() / 3600,
            exercises=_exercise_names(f.routine_data),
        )
        for f in flows
    ]


def _low_attention(areas: dict[str, AreaLoad], workouts: int) -> list[str]:
    """Areas far below the user's own average, least trained first."""
    average = sum(load.sets_28d for load in areas.values()) / len(areas)
    if workouts < MIN_WORKOUTS_FOR_BALANCE or not average:
        return []
    low = [a for a, load in areas.items() if load.sets_28d < average * LOW_ATTENTION_SHARE]
    return sorted(low, key=lambda a: areas[a].sets_28d)


def summarize(workouts: list[WorkoutLog], now: datetime) -> UserSnapshot:
    """Aggregate the logged workouts of the last HISTORY_DAYS days."""
    snapshot = UserSnapshot()
    seconds_7d = seconds_28d = 0
    kind_seconds = defaultdict(int)
    for workout in workouts:
        hours = (now - workout.performed_at).total_seconds() / 3600
        this_week = hours <= WEEK_DAYS * 24
        snapshot.workouts_28d += 1
        seconds_28d += workout.elapsed_seconds
        if this_week:
            snapshot.workouts_7d += 1
            seconds_7d += workout.elapsed_seconds
        if snapshot.hours_since_last_workout is None or hours < snapshot.hours_since_last_workout:
            snapshot.hours_since_last_workout = hours
            snapshot.last_workout = _one_line(workout.name, 120)
        for exercise in workout.exercises:
            kind = TRAINING_KINDS.get(exercise.modality, 'strength')
            kind_seconds[kind] += exercise.active_seconds
            if kind == 'strength':
                previous = snapshot.hours_since_last_strength
                snapshot.hours_since_last_strength = hours if previous is None else min(previous, hours)
            weighted = [(a, 1) for a in exercise.primary_areas] + [(a, SECONDARY_WEIGHT) for a in exercise.secondary_areas]
            for area, weight in weighted:
                load = snapshot.areas.get(area)
                if load is None:
                    continue
                sets = exercise.sets_completed * weight
                load.sets_28d += sets
                if this_week:
                    load.sets_7d += sets
                if kind == 'strength' and hours <= FATIGUE_WINDOW_HOURS:
                    load.strength_sets_48h += sets
                if weight == 1:
                    load.days_since = hours / 24 if load.days_since is None else min(load.days_since, hours / 24)
    snapshot.minutes_7d, snapshot.minutes_28d = round(seconds_7d / 60), round(seconds_28d / 60)
    snapshot.kind_minutes_28d = {kind: round(s / 60) for kind, s in kind_seconds.items()}
    if workouts:
        snapshot.typical_minutes = max(1, round(median(w.elapsed_seconds for w in workouts) / 60))
    snapshot.low_attention = _low_attention(snapshot.areas, snapshot.workouts_28d)
    return snapshot


def get_training_summary(user_id: int, now: datetime | None = None) -> UserSnapshot:
    """The user's logged training only; also shown on the Body page. Needs a Flask app context."""
    now = now or datetime.utcnow()
    workouts = WorkoutLog.query.options(selectinload(WorkoutLog.exercises)).filter(
        WorkoutLog.user_id == user_id, WorkoutLog.performed_at >= now - timedelta(days=HISTORY_DAYS),
    ).all()
    return summarize(workouts, now)


def get_user_snapshot(user_id: int, overrides: dict | None = None) -> UserSnapshot:
    """Training summary plus everything else the coach should know."""
    now = datetime.utcnow()
    snapshot = get_training_summary(user_id, now)
    overrides = overrides or {}
    snapshot.flagged_joints = clean_list(overrides.get('flagged_joints'))
    snapshot.skill_goals = clean_list(overrides.get('skill_goals'))
    snapshot.recent_flows = _recent_flows(user_id, now)
    return snapshot


def _label(area: str) -> str:
    return area.replace('_', ' ')


def format_context(snapshot: UserSnapshot) -> str:
    """Concise markdown block for prompt injection."""
    lines = ['## User context', '### Logged training']
    if not snapshot.workouts_28d:
        lines.append(f'- No workouts logged in the last {HISTORY_DAYS} days, so body balance and usual session length are unknown.')
    else:
        kinds = ', '.join(f'{kind} {minutes} min' for kind, minutes in sorted(snapshot.kind_minutes_28d.items()))
        lines += [
            f'- Last {WEEK_DAYS} days: {snapshot.workouts_7d} workouts, {snapshot.minutes_7d} min in total',
            f'- Last {HISTORY_DAYS} days: {snapshot.workouts_28d} workouts, {snapshot.minutes_28d} min in total',
            f'- Usual session length: about {snapshot.typical_minutes} min',
            f'- Active time by type ({HISTORY_DAYS} days): {kinds or "none"}',
            f'- Last workout: "{snapshot.last_workout}", {snapshot.hours_since_last_workout:.0f}h ago',
            '',
            f'| Body area | Sets {WEEK_DAYS}d | Sets {HISTORY_DAYS}d | Last trained | Fatigue |',
            '|---|---|---|---|---|',
        ]
        for area, load in snapshot.areas.items():
            last = 'not directly' if load.days_since is None else f'{load.days_since:.0f}d ago'
            lines.append(f'| {_label(area)} | {load.sets_7d:g} | {load.sets_28d:g} | {last} | {load.fatigue} |')
        lines.append('')
        if snapshot.low_attention:
            lines.append(f"- Areas getting little attention: {', '.join(map(_label, snapshot.low_attention))}")
        elif snapshot.workouts_28d < MIN_WORKOUTS_FOR_BALANCE:
            lines.append('- Too few workouts to judge balance between body areas yet.')
        else:
            lines.append('- No area stands out as neglected.')
    lines += [
        '- Training outside the app (running, sport, gym) is included only if the user logged it; its sets are estimated from minutes.',
        '',
        f"- Flagged joints: {', '.join(snapshot.flagged_joints) or 'none reported'}",
        f"- Skill goals: {', '.join(snapshot.skill_goals) or 'none reported'}",
        '',
        f'## Recently generated flows (last {FLOW_LOOKBACK_DAYS} days)',
        '- These flows were saved, not necessarily performed; do not treat them as completed workouts.',
    ]
    if snapshot.recent_flows:
        for f in snapshot.recent_flows:
            lines.append(
                f'- {f.hours_ago:.0f}h ago: "{f.name}" | focus: {f.target_focus} | {f.duration_minutes} min | '
                f"{', '.join(f.exercises) or 'no exercise detail'}"
            )
    else:
        lines.append('- none')
    return '\n'.join(lines)
