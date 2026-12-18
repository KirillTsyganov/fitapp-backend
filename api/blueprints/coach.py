"""AI Coach routes (chat, flow generation)."""
from flask import Blueprint, jsonify, request
from pydantic import ValidationError

from models import db, Flow
from schemas import CoachChatRequest, CreateFlowRequest, FlowRecordResponse
from coach import engine as coach_engine
from coach.engine import CoachError
from utils import require_auth, get_current_user

coach_bp = Blueprint('coach', __name__, url_prefix='/api/coach')


def _serialize_coach_flow(flow: Flow):
    """Serialize AI-generated flow to JSON."""
    return FlowRecordResponse(
        id=flow.id,
        name=flow.name,
        target_focus=flow.target_focus,
        duration_minutes=flow.duration_minutes,
        routine_data=flow.routine_data,
        created_at=flow.created_at.isoformat(),
    ).model_dump(mode='json')


@coach_bp.route('/chat', methods=['POST'])
@require_auth
def coach_chat():
    """Send a message to the AI coach."""
    user = get_current_user()
    
    try:
        data = CoachChatRequest.model_validate(request.get_json(silent=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422

    try:
        result = coach_engine.chat(user.id, data)
    except CoachError as exc:
        return jsonify({'error': str(exc)}), 502
    return jsonify(result.model_dump(mode='json'))


@coach_bp.route('/flow', methods=['POST'])
@require_auth
def coach_create_flow():
    """Generate and save an AI-created flow."""
    user = get_current_user()
    
    try:
        data = CreateFlowRequest.model_validate(request.get_json(silent=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422

    try:
        result = coach_engine.generate_flow(user.id, data)
    except CoachError as exc:
        return jsonify({'error': str(exc)}), 502

    flow = Flow(
        user_id=user.id,
        name=result.flow_name[:120],
        target_focus=result.target_focus[:120],
        duration_minutes=data.target_duration_minutes,
        routine_data=result.model_dump(mode='json'),
    )
    db.session.add(flow)
    db.session.commit()
    return jsonify(_serialize_coach_flow(flow)), 201


@coach_bp.route('/flows', methods=['GET'])
@require_auth
def coach_list_flows():
    """List user's AI-generated flows."""
    user = get_current_user()
    flows = Flow.query.filter_by(user_id=user.id).order_by(Flow.created_at.desc()).all()
    return jsonify([_serialize_coach_flow(f) for f in flows])
