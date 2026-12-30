import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))  # makes `coach` importable

from dotenv import load_dotenv
load_dotenv('.env.local')  # first loaded wins: Vercel local overrides .env
load_dotenv('.env')

import jwt as pyjwt
from authlib.integrations.base_client import OAuthError
from authlib.integrations.flask_client import OAuth
from flask import Flask, jsonify, redirect, request, url_for
from flask_cors import CORS
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

import conversations
import usage
import workouts
from database import normalize_url
from models import db, AnimationGap, ChatMessage, Conversation, User, Flow, FlowCustomization, WorkoutLog
from schemas import (
    CoachChatRequest, CoachWorkoutResponse, FlowRecordResponse, FlowCustomizationUpdate,
    ActivityCreate, AnimationGapReport, SaveFlowRequest, WorkoutLogCreate,
)
from vercel_path import RestoreVercelPath

# --- Config ---
DATABASE_URL = os.environ.get('DATABASE_URL', '')
ON_VERCEL = bool(os.environ.get('VERCEL'))
# Localhost and tests: SQLite (or no database configured) and not on Vercel.
IS_LOCAL = not ON_VERCEL and (not DATABASE_URL or DATABASE_URL.startswith('sqlite'))


def _secret(name: str) -> str:
    """The local fallback is public, so anything but a local setup must provide its own value."""
    value = os.environ.get(name)
    if value:
        return value
    if IS_LOCAL:
        return f'local-development-only-{name}-not-a-secret'
    raise RuntimeError(f'{name} must be set when using a real database or running on Vercel.')


JWT_SECRET = _secret('JWT_SECRET_KEY')  # JWT signing
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'http://localhost:5173').rstrip('/')

app = Flask(__name__)
app.wsgi_app = RestoreVercelPath(app.wsgi_app)
CORS(app, origins=[FRONTEND_URL], allow_headers=['Content-Type', 'Authorization'])
app.config['SECRET_KEY'] = _secret('SECRET_KEY')  # Flask session signing

# --- Database: Neon PostgreSQL when deployed, a local SQLite file otherwise ---
if not DATABASE_URL and IS_LOCAL:
    DATABASE_URL = 'sqlite:///' + os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'local.db'))
app.config['SQLALCHEMY_DATABASE_URI'] = normalize_url(DATABASE_URL)
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 300,
}

db.init_app(app)

with app.app_context():
    try:
        db.create_all()  # adds missing tables; it never alters existing ones
    except Exception as _startup_err:  # noqa: BLE001
        print(f'[startup] DB init error (non-fatal): {_startup_err}', file=sys.stderr)

# --- Google OAuth ---
oauth = OAuth(app)
google = oauth.register(
    name='google',
    client_id=os.environ.get('GOOGLE_CLIENT_ID'),
    client_secret=os.environ.get('GOOGLE_CLIENT_SECRET'),
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={'scope': 'openid email profile'},
)


def _make_jwt(user: User) -> str:
    payload = {
        'sub': str(user.id),
        'email': user.email,
        'exp': datetime.now(timezone.utc) + timedelta(days=7),
    }
    return pyjwt.encode(payload, JWT_SECRET, algorithm='HS256')


def _payload_user_id(payload) -> int | None:
    try:
        return int(payload['sub'])
    except (KeyError, TypeError, ValueError):
        return None


def _current_user():
    """Decode the Bearer JWT and return the User, or None if invalid/missing."""
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return None
    try:
        payload = pyjwt.decode(auth[7:], JWT_SECRET, algorithms=['HS256'])
        user_id = _payload_user_id(payload)
        if user_id is None:
            return None
        return db.session.get(User, user_id)
    except pyjwt.PyJWTError:
        return None


# ----------------------------------------------------
# GOOGLE AUTH ROUTES
# ----------------------------------------------------

@app.route('/api/auth/google')
def google_login():
    """Redirect the frontend here to kick off the Google OAuth flow."""
    redirect_uri = url_for('google_callback', _external=True)
    return google.authorize_redirect(redirect_uri)


@app.route('/api/auth/google/callback')
def google_callback():
    """Google redirects here after user consents. Issues a JWT to the frontend."""
    login_failed = redirect(f'{FRONTEND_URL}/login?error=google')
    try:
        token = google.authorize_access_token()
    except OAuthError as exc:  # consent cancelled, or the login state expired
        app.logger.warning('Google sign-in failed: %s', exc.error)
        return login_failed
    userinfo = token.get('userinfo')
    # Accounts are linked by email below, so never trust an address Google has not verified.
    if not userinfo or not userinfo.get('email') or userinfo.get('email_verified') is False:
        return login_failed

    google_id = userinfo['sub']
    email = userinfo['email']
    name = (userinfo.get('name') or email.split('@')[0])[:80]  # users.username is VARCHAR(80)

    # Find by google_id first, then fall back to email (links existing accounts)
    user = User.query.filter_by(google_id=google_id).first()
    if not user:
        user = User.query.filter_by(email=email).first()
        if user:
            user.google_id = google_id
        else:
            user = User(username=name, email=email, google_id=google_id)
            db.session.add(user)
    db.session.commit()

    jwt_token = _make_jwt(user)
    # Use URL fragment so the token is never sent to servers or stored in access logs
    return redirect(f"{FRONTEND_URL}/auth/callback#{jwt_token}")


# Localhost sign-in without Google credentials. Needs an explicit opt-in and never exists on a real deployment.
if IS_LOCAL and os.environ.get('DEV_LOGIN', '').lower() in ('1', 'true'):
    @app.route('/api/auth/dev')
    def dev_login():
        user = User.query.filter_by(email='dev@localhost').first()
        if not user:
            user = User(username='Local Dev', email='dev@localhost')
            db.session.add(user)
            db.session.commit()
        return redirect(f'{FRONTEND_URL}/auth/callback#{_make_jwt(user)}')


@app.route('/api/auth/me')
def auth_me():
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        payload = pyjwt.decode(auth[7:], JWT_SECRET, algorithms=['HS256'])
    except pyjwt.ExpiredSignatureError:
        return jsonify({'error': 'Token expired'}), 401
    except pyjwt.PyJWTError:
        return jsonify({'error': 'Invalid token'}), 401
    user_id = _payload_user_id(payload)
    if user_id is None:
        return jsonify({'error': 'Invalid token'}), 401
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': 'User not found', 'sub': payload.get('sub')}), 401
    return jsonify({'id': user.id, 'name': user.username, 'email': user.email})


# ----------------------------------------------------
# AI COACH ROUTES
# ----------------------------------------------------

def _get_coach_engine():
    """Load the AI SDK only for requests that need generation."""
    from coach import engine
    return engine


def _coach_limit_response(user: User):
    """Count this request against the usage caps; returns a 429 response when one is reached."""
    limit = usage.claim(user.id)
    if limit is None:
        return None
    response = jsonify({'error': limit.message, 'retry_after_seconds': limit.retry_after_seconds})
    response.status_code = 429
    response.headers['Retry-After'] = str(limit.retry_after_seconds)
    return response


def _serialize_coach_flow(flow: Flow):
    result = FlowRecordResponse(
        id=flow.id,
        name=flow.name,
        target_focus=flow.target_focus,
        duration_minutes=flow.duration_minutes,
        routine_data=flow.routine_data,
        customization=flow.customization.data if flow.customization else None,
        customization_version=flow.customization.version if flow.customization else 0,
        created_at=flow.created_at.isoformat(),
    ).model_dump(mode='json')
    # Keep absent override fields absent; null would erase the original value on merge.
    result['customization'] = flow.customization.data if flow.customization else None
    return result


@app.route('/api/coach/chat', methods=['POST'])
def coach_chat():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        data = CoachChatRequest.model_validate(request.get_json(silent=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422

    conversation = None
    if data.conversation_id is not None:
        conversation = _own_conversation(user, data.conversation_id)
        if not conversation:
            return jsonify({'error': 'This chat no longer exists. Start a new one.'}), 404

    limited = _coach_limit_response(user)
    if limited:
        return limited

    user_id = user.id
    coach_engine = _get_coach_engine()
    try:
        reply = coach_engine.chat(
            user_id, data.message, conversations.history(conversation),
            title=conversation.title if conversation else None,
            last_active=conversation.updated_at if conversation else None,
            may_create=conversations.has_open_proposal(conversation),
        )
    except coach_engine.CoachError as exc:
        return jsonify({'error': str(exc)}), 502
    answer = conversations.store_turn(user_id, data.conversation_id, data.message, reply)
    if answer is None:
        return jsonify({'error': 'This chat no longer exists. Start a new one.'}), 404
    return jsonify({
        'conversation': _serialize_conversation(answer.conversation),
        'message': _serialize_chat_message(answer),
    })


def _own_conversation(user: User, conversation_id: int):
    return Conversation.query.filter_by(id=conversation_id, user_id=user.id).first()


def _serialize_conversation(conversation: Conversation):
    return {
        'id': conversation.id,
        'title': conversation.title,
        'updated_at': conversation.updated_at.isoformat() + 'Z',
    }


def _serialize_chat_message(message: ChatMessage):
    flow = None
    if message.flow:
        try:
            flow = _serialize_coach_flow(message.flow)
        except ValidationError:  # one unreadable flow must not hide the conversation
            app.logger.warning('Skipped flow %s: it does not match the current schema', message.flow_id)
    return {'id': message.id, 'role': message.role, 'content': message.content, 'flow': flow}


@app.route('/api/coach/conversations', methods=['GET'])
def coach_list_conversations():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    found = Conversation.query.filter_by(user_id=user.id).order_by(Conversation.updated_at.desc(), Conversation.id.desc())
    return jsonify([_serialize_conversation(c) for c in found])


@app.route('/api/coach/conversations/<int:conversation_id>', methods=['GET'])
def coach_get_conversation(conversation_id):
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    conversation = _own_conversation(user, conversation_id)
    if not conversation:
        return jsonify({'error': 'Chat not found'}), 404
    messages = (
        ChatMessage.query.options(selectinload(ChatMessage.flow))
        .filter_by(conversation_id=conversation.id).order_by(ChatMessage.id)
    )
    return jsonify({
        **_serialize_conversation(conversation),
        'messages': [_serialize_chat_message(m) for m in messages],
    })


@app.route('/api/coach/conversations/<int:conversation_id>', methods=['DELETE'])
def coach_delete_conversation(conversation_id):
    """Delete a chat. Flows created in it stay."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    conversation = _own_conversation(user, conversation_id)
    if not conversation:
        return jsonify({'error': 'Chat not found'}), 404
    db.session.delete(conversation)
    db.session.commit()
    return '', 204


@app.route('/api/coach/flows', methods=['POST'])
def coach_save_flow():
    """Save a finished routine as it is. No AI call, so it does not count against the usage caps."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        routine = SaveFlowRequest.model_validate(request.get_json(silent=True)).routine
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422

    from coach import rules
    if rules.saved_routine_violations(routine):
        return jsonify({'error': 'This routine cannot be saved. Ask the coach for a new one.'}), 422
    rules.fill_missing_rest(routine)
    routine.estimated_total_minutes = rules.total_minutes(routine)
    flow = conversations.new_flow(user.id, routine)
    db.session.add(flow)
    db.session.commit()
    return jsonify(_serialize_coach_flow(flow)), 201


@app.route('/api/workouts', methods=['POST'])
def log_workout():
    """Record a performed routine. Repeating a client_id returns the first record."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        data = WorkoutLogCreate.model_validate(request.get_json(silent=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422

    user_id = user.id
    existing = WorkoutLog.query.filter_by(user_id=user_id, client_id=data.client_id).first()
    if existing:
        return jsonify(_serialize_workout(existing)), 200
    flow = Flow.query.filter_by(id=data.flow_id, user_id=user_id).first()
    if not flow:
        return jsonify({'error': 'Flow not found'}), 404
    try:
        CoachWorkoutResponse.model_validate(flow.routine_data)
    except ValidationError:
        return jsonify({'error': 'This flow can no longer be recorded'}), 422
    log = workouts.build_log(flow, data)
    if log is None:
        return jsonify({'error': 'No completed sets to record'}), 422
    return _store_workout(log)


@app.route('/api/activities', methods=['POST'])
def log_activity():
    """Record training done outside the app. Repeating a client_id returns the first record."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        data = ActivityCreate.model_validate(request.get_json(silent=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422
    existing = WorkoutLog.query.filter_by(user_id=user.id, client_id=data.client_id).first()
    if existing:
        return jsonify(_serialize_workout(existing)), 200
    return _store_workout(workouts.build_activity(user.id, data))


@app.route('/api/animation-gaps', methods=['POST'])
def report_animation_gaps():
    """Remember exercises the app could not illustrate. Details come from the stored flow, not from the client."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        data = AnimationGapReport.model_validate(request.get_json(silent=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422
    flow = Flow.query.filter_by(id=data.flow_id, user_id=user.id).first()
    if not flow:
        return jsonify({'error': 'Flow not found'}), 404

    exercises = {
        f'{block_index}:{index}': exercise
        for block_index, block in enumerate(flow.routine_data.get('blocks') or [])
        for index, exercise in enumerate(block.get('exercises') or [])
    }
    known = {key for (key,) in db.session.query(AnimationGap.name_key).filter_by(user_id=user.id)}
    for exercise_id in data.exercises:
        exercise = exercises.get(exercise_id)
        if not exercise:
            continue
        name = ' '.join(exercise['name'].split())[:200]
        key = name.lower()[:200]
        if not key or key in known:
            continue
        known.add(key)
        db.session.add(AnimationGap(
            user_id=user.id, name_key=key, name=name, notes=exercise.get('notes'),
            animation_slug=(exercise.get('animation_slug') or '')[:80] or None,
        ))
    try:
        db.session.commit()
    except IntegrityError:  # reported twice at once; the next visit reports whatever is still missing
        db.session.rollback()
    return '', 204


def _store_workout(log: WorkoutLog):
    user_id, client_id = log.user_id, log.client_id
    db.session.add(log)
    try:
        db.session.commit()
    except IntegrityError:  # the same workout arrived twice at once
        db.session.rollback()
        log = WorkoutLog.query.filter_by(user_id=user_id, client_id=client_id).one()
        return jsonify(_serialize_workout(log)), 200
    return jsonify(_serialize_workout(log)), 201


@app.route('/api/workouts/<int:workout_id>', methods=['DELETE'])
def delete_workout(workout_id):
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    log = WorkoutLog.query.filter_by(id=workout_id, user_id=user.id).first()
    if not log:
        return jsonify({'error': 'Workout not found'}), 404
    db.session.delete(log)
    db.session.commit()
    return '', 204


RECENT_WORKOUTS = 20


@app.route('/api/body', methods=['GET'])
def body_balance():
    """The same training summary the coach sees, plus the latest entries."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    from coach import memory
    summary = memory.get_training_summary(user.id)
    recent = (
        WorkoutLog.query.options(selectinload(WorkoutLog.exercises)).filter_by(user_id=user.id)
        .order_by(WorkoutLog.performed_at.desc(), WorkoutLog.id.desc()).limit(RECENT_WORKOUTS).all()
    )
    return jsonify({
        'workouts_7d': summary.workouts_7d,
        'workouts_28d': summary.workouts_28d,
        'minutes_7d': summary.minutes_7d,
        'minutes_28d': summary.minutes_28d,
        'typical_minutes': summary.typical_minutes,
        'kind_minutes_28d': summary.kind_minutes_28d,
        'areas': [
            {
                'area': area,
                'sets_7d': load.sets_7d,
                'sets_28d': load.sets_28d,
                'days_since': None if load.days_since is None else int(load.days_since),
                'fatigue': load.fatigue,
            }
            for area, load in summary.areas.items()
        ],
        'low_attention': summary.low_attention,
        # False until there is enough history to call an area neglected.
        'balance_known': summary.workouts_28d >= memory.MIN_WORKOUTS_FOR_BALANCE,
        'recent': [_serialize_workout(w) for w in recent],
    })


def _serialize_workout(log: WorkoutLog):
    return {
        'id': log.id,
        'flow_id': log.flow_id,
        'name': log.name,
        'completed': log.completed,
        'elapsed_seconds': log.elapsed_seconds,
        'performed_at': log.performed_at.isoformat() + 'Z',
        'areas': sorted({area for e in log.exercises for area in e.primary_areas}),
    }


@app.route('/api/coach/flows', methods=['GET'])
def coach_list_flows():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    flows = Flow.query.filter_by(user_id=user.id).order_by(Flow.created_at.desc()).all()
    records = []
    for flow in flows:
        try:
            records.append(_serialize_coach_flow(flow))
        except ValidationError:  # one unreadable flow must not hide the others
            app.logger.warning('Skipped flow %s: it does not match the current schema', flow.id)
    return jsonify(records)


@app.route('/api/coach/flows/<int:flow_id>/customization', methods=['PUT'])
def coach_update_flow_customization(flow_id):
    """Store user adjustments separately from the original AI-generated routine."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    flow = Flow.query.filter_by(id=flow_id, user_id=user.id).first()
    if not flow:
        return jsonify({'error': 'Flow not found'}), 404
    try:
        data = FlowCustomizationUpdate.model_validate(request.get_json(silent=True))
    except ValidationError as exc:
        return jsonify({'errors': exc.errors(include_url=False, include_context=False)}), 422

    original_blocks = flow.routine_data.get('blocks') or []
    expected = {
        f'{block_index}:{exercise_index}'
        for block_index, block in enumerate(original_blocks)
        for exercise_index, _ in enumerate(block.get('exercises') or [])
    }
    submitted = [exercise_id for block in data.blocks for exercise_id in block]
    if (len(data.blocks) != len(original_blocks)
            or any(len(block) != len(original_blocks[i].get('exercises') or []) for i, block in enumerate(data.blocks))
            or len(submitted) != len(expected) or set(submitted) != expected
            or not set(data.edits).issubset(expected)):
        return jsonify({'error': 'Invalid exercise order or adjustments'}), 422

    payload = data.model_dump(mode='json', exclude={'version'}, exclude_none=True)
    if data.version == 0:
        if flow.customization:
            return jsonify({'error': 'Flow changed elsewhere. Reload before saving.'}), 409
        db.session.add(FlowCustomization(flow_id=flow.id, data=payload, version=1))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return jsonify({'error': 'Flow changed elsewhere. Reload before saving.'}), 409
    else:
        updated = FlowCustomization.query.filter_by(flow_id=flow.id, version=data.version).update(
            {FlowCustomization.data: payload, FlowCustomization.version: data.version + 1,
             FlowCustomization.updated_at: datetime.utcnow()}, synchronize_session=False,
        )
        if not updated:
            db.session.rollback()
            return jsonify({'error': 'Flow changed elsewhere. Reload before saving.'}), 409
        db.session.commit()
    db.session.expire(flow, ['customization'])
    return jsonify(_serialize_coach_flow(flow))


@app.route('/api/coach/flows/<int:flow_id>', methods=['DELETE'])
def coach_delete_flow(flow_id):
    """Delete only a flow belonging to the authenticated user."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

    flow = Flow.query.filter_by(id=flow_id, user_id=user.id).first()
    if not flow:
        return jsonify({'error': 'Flow not found'}), 404
    db.session.delete(flow)
    db.session.commit()
    return '', 204


if __name__ == '__main__':
    app.run(debug=os.environ.get('FLASK_DEBUG', 'false').lower() == 'true', port=5000)
