"""Authentication routes (Google OAuth, JWT management)."""
from datetime import datetime, timedelta, timezone
from flask import Blueprint, jsonify, redirect, request, url_for, current_app
import jwt as pyjwt
from authlib.integrations.flask_client import OAuth

from models import db, User

# Will be initialized in app
oauth = None
google = None

auth_bp = Blueprint('auth', __name__, url_prefix='/api/auth')


def init_oauth(app, frontend_url: str):
    """Initialize OAuth configuration."""
    global oauth, google
    oauth = OAuth(app)
    google = oauth.register(
        name='google',
        client_id=app.config.get('GOOGLE_CLIENT_ID'),
        client_secret=app.config.get('GOOGLE_CLIENT_SECRET'),
        server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
        client_kwargs={'scope': 'openid email profile'},
    )


def make_jwt(user: User, secret: str) -> str:
    """Create a signed JWT for a user."""
    payload = {
        'sub': str(user.id),
        'email': user.email,
        'exp': datetime.now(timezone.utc) + timedelta(days=7),
    }
    return pyjwt.encode(payload, secret, algorithm='HS256')


@auth_bp.route('/google')
def google_login():
    """Redirect here to start Google OAuth flow."""
    if not google:
        return jsonify({'error': 'OAuth not configured'}), 500
    redirect_uri = url_for('auth.google_callback', _external=True)
    return google.authorize_redirect(redirect_uri)


@auth_bp.route('/google/callback')
def google_callback():
    """Google redirects here after user consent. Issues a JWT."""
    if not google:
        return jsonify({'error': 'OAuth not configured'}), 500
        
    token = google.authorize_access_token()
    userinfo = token.get('userinfo')
    if not userinfo:
        return jsonify({'error': 'Failed to retrieve user info from Google'}), 400

    google_id = userinfo['sub']
    email = userinfo['email']
    name = userinfo.get('name', email.split('@')[0])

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

    jwt_token = make_jwt(user, current_app.config['JWT_SECRET_KEY'])
    frontend_url = current_app.config.get('FRONTEND_URL', 'http://localhost:5173').rstrip('/')
    # Use URL fragment so token is never sent to servers
    return redirect(f"{frontend_url}/auth/callback#{jwt_token}")


@auth_bp.route('/logout', methods=['POST'])
def logout():
    """JWT is stateless; client drops token. This endpoint exists for completeness."""
    return jsonify({'message': 'Logged out'}), 200


@auth_bp.route('/me', methods=['GET'])
def get_me():
    """Get current authenticated user info."""
    from utils import get_current_user
    user = get_current_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    return jsonify({'id': user.id, 'name': user.username, 'email': user.email})
