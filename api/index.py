"""
FitFlow API - AI-powered fitness flow app
Main application entry point with blueprint registration.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from dotenv import load_dotenv
load_dotenv('.env.local')  # first loaded wins: Vercel local overrides .env
load_dotenv('.env')

from flask import Flask, jsonify
from flask_cors import CORS

# Import models and initialize DB
from models import db

# Import blueprints
from blueprints.auth import auth_bp, init_oauth, make_jwt
from blueprints.sessions import sessions_bp
from blueprints.users import users_bp
from blueprints.flows import flows_bp
from blueprints.coach import coach_bp

# Import utilities
from utils import set_jwt_secret
from vercel_path import RestoreVercelPath

# --- Configuration ---
JWT_SECRET = os.environ.get('JWT_SECRET_KEY', 'dev-only-jwt-secret')
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'http://localhost:5173').rstrip('/')
DATABASE_URL = os.environ.get('DATABASE_URL', '')

# Fix PostgreSQL URL format for SQLAlchemy + psycopg2
if DATABASE_URL.startswith('postgres://'):
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)
DATABASE_URL = DATABASE_URL.replace('postgresql+psycopg://', 'postgresql://', 1)
if DATABASE_URL.startswith('postgresql://'):
    DATABASE_URL = DATABASE_URL.replace('postgresql://', 'postgresql+psycopg2://', 1)
# Strip channel_binding parameter (not supported by psycopg2)
DATABASE_URL = DATABASE_URL.replace('channel_binding=require&', '').replace('&channel_binding=require', '').replace('channel_binding=require', '')

# --- Flask App Setup ---
app = Flask(__name__)
app.wsgi_app = RestoreVercelPath(app.wsgi_app)

CORS(app, origins=[FRONTEND_URL], allow_headers=['Content-Type', 'Authorization'])

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-only-secret')
app.config['JWT_SECRET_KEY'] = JWT_SECRET
app.config['FRONTEND_URL'] = FRONTEND_URL
app.config['GOOGLE_CLIENT_ID'] = os.environ.get('GOOGLE_CLIENT_ID')
app.config['GOOGLE_CLIENT_SECRET'] = os.environ.get('GOOGLE_CLIENT_SECRET')
app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 300,
}

# Initialize database
db.init_app(app)

# Initialize utilities
set_jwt_secret(JWT_SECRET)

# Initialize OAuth
init_oauth(app, FRONTEND_URL)

# --- Database Initialization ---
with app.app_context():
    try:
        db.create_all()
        # Schema migrations (safe to re-run on cold start)
        with db.engine.connect() as conn:
            conn.execute(db.text(
                'ALTER TABLE pushup_sets ADD COLUMN IF NOT EXISTS client_id VARCHAR(36) UNIQUE'
            ))
            conn.execute(db.text(
                'ALTER TABLE pushup_sets ALTER COLUMN client_id TYPE VARCHAR(50)'
            ))
            conn.execute(db.text(
                "ALTER TABLE pushup_sets ADD COLUMN IF NOT EXISTS exercise_type VARCHAR(50) NOT NULL DEFAULT 'pushups'"
            ))
            conn.execute(db.text(
                'ALTER TABLE workout_sessions ADD COLUMN IF NOT EXISTS target_rounds INTEGER'
            ))
            conn.execute(db.text(
                'ALTER TABLE workout_sessions ADD COLUMN IF NOT EXISTS reps_per_exercise INTEGER'
            ))
            conn.execute(db.text(
                '''CREATE TABLE IF NOT EXISTS user_settings (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER UNIQUE NOT NULL REFERENCES users(id),
                    min_rounds INTEGER NOT NULL DEFAULT 2,
                    max_rounds INTEGER NOT NULL DEFAULT 8,
                    updated_at TIMESTAMP DEFAULT NOW()
                )'''
            ))
            conn.execute(db.text(
                'ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS reps_per_exercise INTEGER NOT NULL DEFAULT 20'
            ))
            conn.commit()
    except Exception as err:
        import sys
        print(f'[startup] DB init error (non-fatal): {err}', file=sys.stderr)

# --- Register Blueprints ---
app.register_blueprint(auth_bp)
app.register_blueprint(sessions_bp)
app.register_blueprint(users_bp)
app.register_blueprint(flows_bp)
app.register_blueprint(coach_bp)

# --- Health Check ---
@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check endpoint."""
    return jsonify({'status': 'ok', 'timestamp': datetime.utcnow().isoformat()})

# --- Error Handlers ---
@app.errorhandler(404)
def not_found(e):
    return jsonify({'error': 'Not found'}), 404

@app.errorhandler(500)
def internal_error(e):
    db.session.rollback()
    return jsonify({'error': 'Internal server error'}), 500

if __name__ == '__main__':
    debug = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'
    app.run(debug=debug, port=5000)
