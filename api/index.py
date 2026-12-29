import math
import os
import random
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

from models import db, User, WorkoutSession, PushupSet, UserSettings, Flow, FlowCustomization
from schemas import (
    UserCreate, SetCreate, RoundCreate,
    CoachChatRequest, CreateFlowRequest, FlowRecordResponse, FlowCustomizationUpdate,
)
from vercel_path import RestoreVercelPath

# --- Circuit Definition ---
CIRCUIT = [
    {'exercise': 'pushups', 'reps': 20},
    {'exercise': 'lunges',  'reps': 20},
]

# --- Config ---
JWT_SECRET = os.environ.get('JWT_SECRET_KEY', 'dev-only-jwt-secret')        # JWT signing
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'http://localhost:5173').rstrip('/')

app = Flask(__name__)
app.wsgi_app = RestoreVercelPath(app.wsgi_app)
CORS(app, origins=[FRONTEND_URL], allow_headers=['Content-Type', 'Authorization'])
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-only-secret')  # Flask session signing

# --- Neon DB Configuration ---
DATABASE_URL = os.environ.get('DATABASE_URL', '')
if DATABASE_URL.startswith('postgres://'):
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)
# SQLAlchemy 2.1 defaults plain postgresql:// to psycopg v3; only psycopg2 is installed.
DATABASE_URL = DATABASE_URL.replace('postgresql+psycopg://', 'postgresql://', 1)
if DATABASE_URL.startswith('postgresql://'):
    DATABASE_URL = DATABASE_URL.replace('postgresql://', 'postgresql+psycopg2://', 1)
# strip channel_binding — not a valid SQLAlchemy/psycopg2 parameter
DATABASE_URL = DATABASE_URL.replace('channel_binding=require&', '').replace('&channel_binding=require', '').replace('channel_binding=require', '')

app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 300,
}

db.init_app(app)

with app.app_context():
    try:
        db.create_all()
        # Inline schema migrations — safe to re-run on every cold start
        with db.engine.connect() as _conn:
            _conn.execute(db.text(
                'ALTER TABLE pushup_sets ADD COLUMN IF NOT EXISTS client_id VARCHAR(36) UNIQUE'
            ))
            # Widen client_id to hold compound round keys ({uuid}_{exercise})
            _conn.execute(db.text(
                'ALTER TABLE pushup_sets ALTER COLUMN client_id TYPE VARCHAR(50)'
            ))
            _conn.execute(db.text(
                "ALTER TABLE pushup_sets ADD COLUMN IF NOT EXISTS exercise_type VARCHAR(50) NOT NULL DEFAULT 'pushups'"
            ))
            _conn.execute(db.text(
                'ALTER TABLE workout_sessions ADD COLUMN IF NOT EXISTS target_rounds INTEGER'
            ))
            _conn.execute(db.text(
                'ALTER TABLE workout_sessions ADD COLUMN IF NOT EXISTS reps_per_exercise INTEGER'
            ))
            _conn.execute(db.text(
                '''CREATE TABLE IF NOT EXISTS user_settings (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER UNIQUE NOT NULL REFERENCES users(id),
                    min_rounds INTEGER NOT NULL DEFAULT 2,
                    max_rounds INTEGER NOT NULL DEFAULT 8,
                    updated_at TIMESTAMP DEFAULT NOW()
                )'''
            ))
            _conn.execute(db.text(
                'ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS reps_per_exercise INTEGER NOT NULL DEFAULT 20'
            ))
            _conn.commit()
    except Exception as _startup_err:  # noqa: BLE001
        import sys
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


DEFAULT_MIN_ROUNDS = 2
DEFAULT_MAX_ROUNDS = 8
DEFAULT_REPS_PER_EXERCISE = 20


def _get_or_create_settings(user: User) -> UserSettings:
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


def _parse_session_day_context():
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
    return WorkoutSession.query.filter(
        WorkoutSession.user_id == user_id,
        WorkoutSession.created_at >= day_context['start_utc'],
        WorkoutSession.created_at < day_context['end_utc'],
    ).order_by(WorkoutSession.created_at.desc()).first()


def _serialize_session(workout: WorkoutSession, date_str: str):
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


@app.route('/api/auth/logout')
def auth_logout():
    """JWT is stateless; the client drops the token. This endpoint exists for completeness."""
    return jsonify({'message': 'Logged out'}), 200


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
# AUTH & USER ROUTES
# ----------------------------------------------------

@app.route('/api/users', methods=['POST'])
def create_user():
    try:
        data = UserCreate(**request.get_json(force=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors()}), 422

    if User.query.filter_by(email=data.email).first():
        return jsonify({'error': 'Email already registered'}), 409

    user = User(username=data.username, email=data.email)
    db.session.add(user)
    db.session.commit()
    return jsonify({'id': user.id, 'username': user.username, 'email': user.email}), 201


# ----------------------------------------------------
# WORKOUT SESSION ROUTES
# ----------------------------------------------------

@app.route('/api/sessions/today', methods=['GET'])
def get_today_session():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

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

@app.route('/api/sessions', methods=['GET'])
def list_sessions():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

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


@app.route('/api/sessions', methods=['POST'])
def start_session():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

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


@app.route('/api/sessions/<int:session_id>/sets', methods=['POST'])
def log_pushup_set(session_id):
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

    workout = db.session.get(WorkoutSession, session_id)
    if not workout:
        return jsonify({'error': 'Session not found'}), 404
    if workout.user_id != user.id:
        return jsonify({'error': 'Forbidden'}), 403

    try:
        data = SetCreate(**request.get_json(force=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors()}), 422

    # Idempotency: if this client_id was already recorded, return the existing result
    if data.client_id:
        existing_set = PushupSet.query.filter_by(client_id=data.client_id).first()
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

    pushup_set = PushupSet(session_id=session_id, reps=data.reps, client_id=data.client_id)
    db.session.add(pushup_set)

    if total_reps >= workout.target_pushups:
        workout.is_completed = True

    db.session.commit()
    return jsonify({
        'set_id': pushup_set.id,
        'reps_logged': data.reps,
        'total_reps': total_reps,
        'target_pushups': workout.target_pushups,
        'session_completed': workout.is_completed,
    }), 201


@app.route('/api/sessions/<int:session_id>/rounds', methods=['POST'])
def log_round(session_id):
    """Log one completed circuit round, writing discrete per-exercise set rows."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

    workout = db.session.get(WorkoutSession, session_id)
    if not workout:
        return jsonify({'error': 'Session not found'}), 404
    if workout.user_id != user.id:
        return jsonify({'error': 'Forbidden'}), 403

    try:
        data = RoundCreate(**request.get_json(force=True, silent=True) or {})
    except Exception as e:
        return jsonify({'error': 'Invalid request body'}), 422

    # Idempotency: check if this round was already recorded via first exercise's client_id
    if data.client_id:
        first_ck = f"{data.client_id}_{CIRCUIT[0]['exercise']}"
        if PushupSet.query.filter_by(client_id=first_ck).first():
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

    # Compute new totals before adding rows (avoids SQLAlchemy autoflush double-counting)
    rpe = workout.reps_per_exercise or DEFAULT_REPS_PER_EXERCISE
    effective_rpr = _session_reps_per_round(workout)
    total_reps_before = sum(s.reps for s in workout.sets)
    total_reps_after = total_reps_before + effective_rpr
    target_rounds = workout.target_rounds or (workout.target_pushups // effective_rpr)
    movement_points = round(min(total_reps_after / workout.target_pushups * 100, 100), 1) if workout.target_pushups else 0

    # Write one row per exercise using this session's reps_per_exercise
    for exercise in CIRCUIT:
        ex_client_id = f"{data.client_id}_{exercise['exercise']}" if data.client_id else None
        db.session.add(PushupSet(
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


@app.route('/api/sessions/<int:session_id>', methods=['DELETE'])
def delete_session(session_id):
    """Delete a session and all its logged sets (allows re-picking energy level)."""
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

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


@app.route('/api/users/<int:user_id>/settings', methods=['GET'])
def get_user_settings(user_id):
    current = _current_user()
    if not current:
        return jsonify({'error': 'Unauthorized'}), 401
    if current.id != user_id:
        return jsonify({'error': 'Forbidden'}), 403

    settings = _get_or_create_settings(current)
    db.session.commit()
    return jsonify({
        'min_rounds': settings.min_rounds,
        'max_rounds': settings.max_rounds,
        'reps_per_exercise': settings.reps_per_exercise,
    })


@app.route('/api/users/<int:user_id>/settings', methods=['PUT'])
def update_user_settings(user_id):
    current = _current_user()
    if not current:
        return jsonify({'error': 'Unauthorized'}), 401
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


@app.route('/api/users/<int:user_id>/stats', methods=['GET'])
def get_user_stats(user_id):
    current = _current_user()
    if not current:
        return jsonify({'error': 'Unauthorized'}), 401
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
        reps_per_round = _session_reps_per_round(active_session)
        target_rounds = active_session.target_rounds or (active_session.target_pushups // reps_per_round)
        movement_points = round(
            min(total_reps / active_session.target_pushups * 100, 100), 1
        ) if active_session.target_pushups else 0.0
        active_data = {
            'id': active_session.id,
            'target_rounds': target_rounds,
            'rounds_completed': total_reps // reps_per_round,
            'movement_points': movement_points,
        }

    return jsonify({
        'user_id': user_id,
        'movement_points': movement_points,
        'total_sessions_completed': len(completed_sessions),
        'active_session': active_data,
    })


# ----------------------------------------------------
# AI COACH ROUTES
# ----------------------------------------------------

def _get_coach_engine():
    """Load the AI SDK only for requests that need generation."""
    from coach import engine
    return engine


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

    coach_engine = _get_coach_engine()
    try:
        result = coach_engine.chat(user.id, data)
    except coach_engine.CoachError as exc:
        return jsonify({'error': str(exc)}), 502
    return jsonify(result.model_dump(mode='json'))


@app.route('/api/coach/flow', methods=['POST'])
def coach_create_flow():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        data = CreateFlowRequest.model_validate(request.get_json(silent=True))
    except ValidationError as e:
        return jsonify({'errors': e.errors(include_url=False, include_context=False)}), 422

    coach_engine = _get_coach_engine()
    try:
        result = coach_engine.generate_flow(user.id, data)
    except coach_engine.CoachError as exc:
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


@app.route('/api/coach/flows', methods=['GET'])
def coach_list_flows():
    user = _current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    flows = Flow.query.filter_by(user_id=user.id).order_by(Flow.created_at.desc()).all()
    return jsonify([_serialize_coach_flow(f) for f in flows])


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
