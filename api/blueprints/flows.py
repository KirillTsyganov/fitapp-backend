"""Flow sequence routes (custom exercise sequences)."""
from flask import Blueprint, jsonify, request

from models import db, FlowSequence, FlowExercise
from utils import require_auth, get_current_user

flows_bp = Blueprint('flows', __name__, url_prefix='/api/flows')


def _serialize_flow(flow: FlowSequence):
    """Serialize flow sequence to JSON."""
    return {
        'id': flow.id,
        'name': flow.name,
        'total_duration': flow.total_duration,
        'created_at': flow.created_at.isoformat(),
        'exercises': [
            {
                'id': ex.exercise_id,
                'name': ex.exercise_name,
                'duration': ex.duration,
                'repeats': ex.repeats,
            }
            for ex in sorted(flow.exercises, key=lambda e: e.position)
        ],
    }


@flows_bp.route('', methods=['GET'])
@require_auth
def list_flows():
    """List user's custom flow sequences."""
    user = get_current_user()
    flows = (
        FlowSequence.query
        .filter_by(user_id=user.id)
        .order_by(FlowSequence.created_at.desc())
        .all()
    )
    return jsonify([_serialize_flow(f) for f in flows])


@flows_bp.route('', methods=['POST'])
@require_auth
def create_flow():
    """Create a new custom flow sequence."""
    user = get_current_user()
    body = request.get_json(silent=True) or {}
    name = str(body.get('name', '')).strip()[:120]
    if not name:
        return jsonify({'error': 'name is required'}), 422

    exercises_data = body.get('exercises', [])
    if not isinstance(exercises_data, list) or len(exercises_data) == 0:
        return jsonify({'error': 'exercises must be a non-empty list'}), 422
    if len(exercises_data) > 50:
        return jsonify({'error': 'Too many exercises (max 50)'}), 422

    flow = FlowSequence(user_id=user.id, name=name)
    db.session.add(flow)
    db.session.flush()

    total_duration = 0
    for i, ex in enumerate(exercises_data):
        try:
            duration = max(1, int(ex.get('duration', 30)))
            repeats = max(1, int(ex.get('repeats', 1)))
        except (TypeError, ValueError):
            return jsonify({'error': f'Invalid duration or repeats at position {i}'}), 422
        db.session.add(FlowExercise(
            sequence_id=flow.id,
            position=i,
            exercise_id=str(ex.get('exercise_id', ''))[:20],
            exercise_name=str(ex.get('exercise_name', ''))[:120],
            duration=duration,
            repeats=repeats,
        ))
        total_duration += duration * repeats

    flow.total_duration = total_duration
    db.session.commit()
    return jsonify(_serialize_flow(flow)), 201


@flows_bp.route('/<int:flow_id>', methods=['GET'])
@require_auth
def get_flow(flow_id):
    """Get a specific custom flow sequence."""
    user = get_current_user()
    flow = db.session.get(FlowSequence, flow_id)
    if not flow:
        return jsonify({'error': 'Not found'}), 404
    if flow.user_id != user.id:
        return jsonify({'error': 'Forbidden'}), 403
    return jsonify(_serialize_flow(flow))


@flows_bp.route('/<int:flow_id>', methods=['DELETE'])
@require_auth
def delete_flow(flow_id):
    """Delete a custom flow sequence."""
    user = get_current_user()
    flow = db.session.get(FlowSequence, flow_id)
    if not flow:
        return jsonify({'error': 'Not found'}), 404
    if flow.user_id != user.id:
        return jsonify({'error': 'Forbidden'}), 403
    db.session.delete(flow)
    db.session.commit()
    return '', 204
