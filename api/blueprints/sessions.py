"""Workout session routes (logging, tracking, management)."""
import math
import random
from datetime import datetime, timedelta
from flask import Blueprint, jsonify, request
from pydantic import ValidationError

from models import db, User, WorkoutSession, ExerciseSet, UserSettings
from schemas import SetCreate, RoundCreate
from config import (
    DEFAULT_CIRCUIT_EXERCISES,
    DEFAULT_REPS_PER_ROUND,
    DEFAULT_MIN_ROUNDS,
    DEFAULT_MAX_ROUNDS,
    DEFAULT_REPS_PER_EXERCISE,
)
from utils import require_auth, get_current_user

sessions_bp = Blueprint('sessions', __name__, url_prefix='/api/sessions')

CIRCUIT = DEFAULT_CIRCUIT_EXERCISES
REPS_PER_ROUND = DEFAULT_REPS_PER_ROUND


def _get_or_create_settings(user: User) -> UserSettings:
    """Get or create user settings with defaults."""
    settings = UserSettings.query.filter_by(user_id=user.id).first()
    if not settings:
        settings = UserSettings(
            user_id=user.id,
            min_rounds=DEFAULT_MIN_ROUNDS,
            max_rounds=DEFAULT_MAX_ROUNDS,
            reps_per_exercise=DEFAULT_REPS_PER_EXERCISE,
        )
        db.session.add(settings)
        db.session.flush()
    return settings


def _session_reps_per_round(workout: WorkoutSession) -> int:
    """Effective total reps per completed circuit round for this session."""
    rpe = workout.reps_per_exercise or DEFAULT_REPS_PER_EXERCISE
    return rpe * len(CIRCUIT)


def _compute_target_rounds(min_r: int, max_r: int, energy_level: str) -> int:
    """Adaptive target using tiered thirds of the min/max spread."""
    spread = max_r - min_r
    if energy_level == 'low':
        lo = min_r
        hi = min_r + math.floor(spread * 0.33)
    elif energy_level == 'high':
        lo = min_r + math.ceil(spread * 0.66)
        hi = max_r
    else:  # standard
        lo = min_r + math.ceil(spread * 0.34)
        hi = min_r + math.floor(spread * 0.66)
    # Clamp and ensure valid range
    lo = max(min_r, min(lo, max_r))
    hi = max(min_r, min(hi, max_r))
    if lo > hi:
        lo, hi = min(lo, hi), max(lo, hi)
    return random.randint(lo, hi)


def _parse_session_day_context():
    """Parse date and timezone context from request."""
    data = request.get_json(silent=True) or {}
    date_str = request.args.get('date') or data.get('date')
    tz_offset_raw = request.args.get('tzOffsetMinutes') or data.get('tzOffsetMinutes', 0)

    if not date_str:
        date_str = datetime.utcnow().date().isoformat()

    try:
        tz_offset_minutes = int(tz_offset_raw)
        local_day = datetime.strptime(date_str, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None, jsonify({'error': 'Invalid date context'}), 422

    start_local = datetime(local_day.year, local_day.month, local_day.day)
    start_utc = start_local + timedelta(minutes=tz_offset_minutes)
    end_utc = start_utc + timedelta(days=1)

    return {
        'date': date_str,
        'tz_offset_minutes': tz_offset_minutes,
        'start_utc': start_utc,
        'end_utc': end_utc,
    }, None, None


def _find_session_for_day(user_id: int, day_context):
    """Find workout session for a given day."""
    return WorkoutSession.query.filter(
        WorkoutSession.user_id == user_id,
        WorkoutSession.created_at >= day_context['start_utc'],
        WorkoutSession.created_at < day_context['end_utc'],
    ).order_by(WorkoutSession.created_at.desc()).first()


def _serialize_session(workout: WorkoutSession, date_str: str):
    """Serialize workout session to JSON response."""
    rpe = workout.reps_per_exercise or DEFAULT_REPS_PER_EXERCISE
    effective_rpr = rpe * len(CIRCUIT)  # total reps per round for this session
    total_reps = sum(s.reps for s in workout.sets)
    target_reps = workout.target_pushups
    target_rounds = workout.target_rounds or (target_reps // effective_rpr if effective_rpr else 0)
    rounds_completed = total_reps // effective_rpr if effective_rpr else 0
    movement_points = round(min(total_reps / target_reps * 100, 100), 1) if target_reps else 0

    ordered_sets = sorted(workout.sets, key=lambda s: s.created_at)
    return {
        'session_id': workout.id,
        'date': date_str,
        'target_rounds': target_rounds,
        'target_pushups': target_reps,
        'reps_per_exercise': rpe,
        'is_completed': workout.is_completed,
        'total_reps': total_reps,
        'rounds_completed': rounds_completed,
        'movement_points': movement_points,
        'sets': [
            {
                'id': s.id,
                'reps': s.reps,
                'exercise_type': s.exercise_type or 'pushups',
                'created_at': s.created_at.isoformat(),
            }
            for s in ordered_sets
        ],
        'created_at': workout.created_at.isoformat(),
    }


@sessions_bp.route('/today', methods=['GET'])
@require_auth
def get_today_session():
    """Get today's workout session (or empty if none)."""
    user = get_current_user()
    day_context, error_response, status_code = _parse_session_day_context()
    if error_response:
        return error_response, status_code

    workout = _find_session_for_day(user.id, day_context)
    if not workout:
        settings = _get_or_create_settings(user)
        db.session.commit()
        return jsonify({
            'date': day_context['date'],
            'session': None,
            'settings': {
                'min_rounds': settings.min_rounds,
                'max_rounds': settings.max_rounds,
                'reps_per_exercise': settings.reps_per_exercise,
            },
        })

    return jsonify(_serialize_session(workout, day_context['date']))


@sessions_bp.route('', methods=['GET'])
@require_auth
def list_sessions():
    """List all workout sessions for user."""
    user = get_current_user()
    try:
        tz_offset_minutes = int(request.args.get('tzOffsetMinutes', 0))
    except (TypeError, ValueError):
        tz_offset_minutes = 0

    workouts = (
        WorkoutSession.query
        .filter_by(user_id=user.id)
        .order_by(WorkoutSession.created_at.asc())
        .all()
    )
    return jsonify([
        _serialize_session(w, (w.created_at - timedelta(minutes=tz_offset_minutes)).date().isoformat())
        for w in workouts
    ])


@sessions_bp.route('', methods=['POST'])
@require_auth
def start_session():
    """Start a new workout session with energy level."""
    user = get_current_user()
    day_context, error_response, status_code = _parse_session_day_context()
    if error_response:
        return error_response, status_code

    existing_workout = _find_session_for_day(user.id, day_context)
    if existing_workout:
        return jsonify(_serialize_session(existing_workout, day_context['date'])), 200

    data = request.get_json(silent=True) or {}
    energy_level = data.get('energy_level', 'standard')
    if energy_level not in ('low', 'standard', 'high'):
        energy_level = 'standard'

    settings = _get_or_create_settings(user)
    target_rounds = _compute_target_rounds(settings.min_rounds, settings.max_rounds, energy_level)
    reps_per_round = settings.reps_per_exercise * len(CIRCUIT)
    target_pushups = target_rounds * reps_per_round
    workout = WorkoutSession(
        user_id=user.id,
        target_pushups=target_pushups,
        target_rounds=target_rounds,
        reps_per_exercise=settings.reps_per_exercise,
    )
    db.session.add(workout)
    db.session.commit()
    return jsonify(_serialize_session(workout, day_context['date'])), 201


@sessions_bp.route('/<int:session_id>/sets', methods=['POST'])
@require_auth
def log_exercise_set(session_id):
    """Log a single exercise set."""
    user = get_current_user()
    workout = db.session.get(WorkoutSession, session_id)
    if not workout:
        return jsonify({'error': 'Session not found'}), 404
    if workout.user_id != user.id:
        return jsonify({'error': 'Forbidden'}), 403

    try:
        data = SetCreate(**request.get_json(force=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors()}), 422

    # Idempotency: if this client_id was already recorded, return existing result
    if data.client_id:
        existing_set = ExerciseSet.query.filter_by(client_id=data.client_id).first()
        if existing_set:
            total_reps = sum(s.reps for s in workout.sets)
            return jsonify({
                'set_id': existing_set.id,
                'reps_logged': existing_set.reps,
                'total_reps': total_reps,
                'target_pushups': workout.target_pushups,
                'session_completed': workout.is_completed,
            }), 200

    # Compute total BEFORE db.session.add to avoid SQLAlchemy autoflush double-counting
    total_reps = sum(s.reps for s in workout.sets) + data.reps

    exercise_set = ExerciseSet(session_id=session_id, reps=data.reps, client_id=data.client_id)
    db.session.add(exercise_set)

    if total_reps >= workout.target_pushups:
        workout.is_completed = True

    db.session.commit()
    return jsonify({
        'set_id': exercise_set.id,
        'reps_logged': data.reps,
        'total_reps': total_reps,
        'target_pushups': workout.target_pushups,
        'session_completed': workout.is_completed,
    }), 201


@sessions_bp.route('/<int:session_id>/rounds', methods=['POST'])
@require_auth
def log_round(session_id):
    """Log one completed circuit round (writes discrete per-exercise set rows)."""
    user = get_current_user()
    workout = db.session.get(WorkoutSession, session_id)
    if not workout:
        return jsonify({'error': 'Session not found'}), 404
    if workout.user_id != user.id:
        return jsonify({'error': 'Forbidden'}), 403

    try:
        data = RoundCreate(**request.get_json(force=True, silent=True) or {})
    except Exception:
        return jsonify({'error': 'Invalid request body'}), 422

    # Idempotency: check if this round was already recorded via first exercise's client_id
    if data.client_id:
        first_ck = f"{data.client_id}_{CIRCUIT[0]['exercise']}"
        if ExerciseSet.query.filter_by(client_id=first_ck).first():
            total_reps = sum(s.reps for s in workout.sets)
            effective_rpr = _session_reps_per_round(workout)
            target_rounds = workout.target_rounds or (workout.target_pushups // effective_rpr)
            return jsonify({
                'rounds_completed': total_reps // effective_rpr,
                'target_rounds': target_rounds,
                'movement_points': round(min(total_reps / workout.target_pushups * 100, 100), 1) if workout.target_pushups else 0,
                'total_reps': total_reps,
                'target_pushups': workout.target_pushups,
                'is_completed': workout.is_completed,
            }), 200

    # Compute new totals before adding rows
    rpe = workout.reps_per_exercise or DEFAULT_REPS_PER_EXERCISE
    effective_rpr = _session_reps_per_round(workout)
    total_reps_before = sum(s.reps for s in workout.sets)
    total_reps_after = total_reps_before + effective_rpr
    target_rounds = workout.target_rounds or (workout.target_pushups // effective_rpr)
    movement_points = round(min(total_reps_after / workout.target_pushups * 100, 100), 1) if workout.target_pushups else 0

    # Write one row per exercise using this session's reps_per_exercise
    for exercise in CIRCUIT:
        ex_client_id = f"{data.client_id}_{exercise['exercise']}" if data.client_id else None
        db.session.add(ExerciseSet(
            session_id=session_id,
            reps=rpe,
            exercise_type=exercise['exercise'],
            client_id=ex_client_id,
        ))

    if total_reps_after >= workout.target_pushups:
        workout.is_completed = True

    db.session.commit()
    return jsonify({
        'rounds_completed': total_reps_after // effective_rpr,
        'target_rounds': target_rounds,
        'movement_points': movement_points,
        'total_reps': total_reps_after,
        'target_pushups': workout.target_pushups,
        'is_completed': workout.is_completed,
    }), 201


@sessions_bp.route('/<int:session_id>', methods=['DELETE'])
@require_auth
def delete_session(session_id):
    """Delete a session and all its logged sets."""
    user = get_current_user()
    workout = db.session.get(WorkoutSession, session_id)
    if not workout:
        return jsonify({'error': 'Session not found'}), 404
    if workout.user_id != user.id:
        return jsonify({'error': 'Forbidden'}), 403

    for s in list(workout.sets):
        db.session.delete(s)
    db.session.delete(workout)
    db.session.commit()
    return '', 204
