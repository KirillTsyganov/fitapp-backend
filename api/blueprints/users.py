"""User management routes (settings, stats)."""
from flask import Blueprint, jsonify, request

from models import db, User, WorkoutSession, UserSettings
from config import (
    DEFAULT_MIN_ROUNDS,
    DEFAULT_MAX_ROUNDS,
    DEFAULT_REPS_PER_EXERCISE,
)
from utils import require_auth, get_current_user

users_bp = Blueprint('users', __name__, url_prefix='/api/users')

REPS_PER_ROUND = 40  # Default: 20 pushups + 20 lunges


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


@users_bp.route('/<int:user_id>/settings', methods=['GET'])
@require_auth
def get_user_settings(user_id):
    """Get user's workout settings."""
    current = get_current_user()
    if current.id != user_id:
        return jsonify({'error': 'Forbidden'}), 403

    settings = _get_or_create_settings(current)
    db.session.commit()
    return jsonify({
        'min_rounds': settings.min_rounds,
        'max_rounds': settings.max_rounds,
        'reps_per_exercise': settings.reps_per_exercise,
    })


@users_bp.route('/<int:user_id>/settings', methods=['PUT'])
@require_auth
def update_user_settings(user_id):
    """Update user's workout settings."""
    current = get_current_user()
    if current.id != user_id:
        return jsonify({'error': 'Forbidden'}), 403

    body = request.get_json(silent=True) or {}
    try:
        min_r = int(body.get('min_rounds', DEFAULT_MIN_ROUNDS))
        max_r = int(body.get('max_rounds', DEFAULT_MAX_ROUNDS))
        rpe   = int(body.get('reps_per_exercise', DEFAULT_REPS_PER_EXERCISE))
    except (TypeError, ValueError):
        return jsonify({'error': 'Settings values must be integers'}), 422

    if min_r < 1 or max_r < 1:
        return jsonify({'error': 'Round values must be at least 1'}), 422
    if min_r > max_r:
        return jsonify({'error': 'min_rounds must not exceed max_rounds'}), 422
    if max_r > 50:
        return jsonify({'error': 'max_rounds must not exceed 50'}), 422
    if rpe < 1 or rpe > 100:
        return jsonify({'error': 'reps_per_exercise must be between 1 and 100'}), 422

    settings = _get_or_create_settings(current)
    settings.min_rounds = min_r
    settings.max_rounds = max_r
    settings.reps_per_exercise = rpe
    db.session.commit()
    return jsonify({
        'min_rounds': settings.min_rounds,
        'max_rounds': settings.max_rounds,
        'reps_per_exercise': settings.reps_per_exercise,
    })


@users_bp.route('/<int:user_id>/stats', methods=['GET'])
@require_auth
def get_user_stats(user_id):
    """Get user's workout statistics."""
    current = get_current_user()
    if current.id != user_id:
        return jsonify({'error': 'Forbidden'}), 403

    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    completed_sessions = WorkoutSession.query.filter_by(
        user_id=user_id, is_completed=True
    ).all()

    active_session = WorkoutSession.query.filter_by(
        user_id=user_id, is_completed=False
    ).order_by(WorkoutSession.created_at.desc()).first()

    # Movement Points for today's active session (or 0 if none)
    movement_points = 0.0
    active_data = None
    if active_session:
        total_reps = sum(s.reps for s in active_session.sets)
        target_rounds = active_session.target_rounds or (active_session.target_pushups // REPS_PER_ROUND)
        movement_points = round(
            min(total_reps / active_session.target_pushups * 100, 100), 1
        ) if active_session.target_pushups else 0.0
        active_data = {
            'id': active_session.id,
            'target_rounds': target_rounds,
            'rounds_completed': total_reps // REPS_PER_ROUND,
            'movement_points': movement_points,
        }

    return jsonify({
        'user_id': user_id,
        'movement_points': movement_points,
        'total_sessions_completed': len(completed_sessions),
        'active_session': active_data,
    })
