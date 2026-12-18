"""Helper utilities and decorators for API layer."""
import jwt as pyjwt
from functools import wraps
from flask import request, jsonify
from models import db, User


JWT_SECRET = None  # Will be set by app


def require_auth(f):
    """Decorator to require JWT authentication."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        return f(*args, **kwargs)
    return decorated_function


def get_current_user() -> User | None:
    """Decode the Bearer JWT and return the User, or None if invalid/missing."""
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return None
    try:
        payload = pyjwt.decode(auth[7:], JWT_SECRET, algorithms=['HS256'])
        user_id = payload.get('sub')
        if not user_id:
            return None
        return db.session.get(User, int(user_id))
    except (pyjwt.PyJWTError, ValueError, TypeError):
        return None


def set_jwt_secret(secret: str):
    """Set the JWT secret (should be called by app initialization)."""
    global JWT_SECRET
    JWT_SECRET = secret
