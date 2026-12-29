from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

class User(db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    google_id = db.Column(db.String(128), unique=True, nullable=True)
    username = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    sessions = db.relationship('WorkoutSession', backref='user', lazy=True)


# WorkoutSession and PushupSet are history from the retired circuit tracker: no endpoint writes them,
# but coach/memory.py still reads them for training context.
class WorkoutSession(db.Model):
    __tablename__ = 'workout_sessions'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    target_pushups = db.Column(db.Integer, nullable=False)
    target_rounds = db.Column(db.Integer, nullable=True)
    reps_per_exercise = db.Column(db.Integer, nullable=True)
    is_completed = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    sets = db.relationship('PushupSet', backref='session', lazy=True)


class PushupSet(db.Model):
    __tablename__ = 'pushup_sets'

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('workout_sessions.id'), nullable=False)
    reps = db.Column(db.Integer, nullable=False)
    exercise_type = db.Column(db.String(50), nullable=False, server_default='pushups')
    client_id = db.Column(db.String(50), unique=True, nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Flow(db.Model):
    """AI-generated, time-bound routine."""
    __tablename__ = 'flows'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    target_focus = db.Column(db.String(120), nullable=False)  # e.g., "Hamstrings & Hip Mobility"
    duration_minutes = db.Column(db.Integer, nullable=False, default=20)
    routine_data = db.Column(db.JSON, nullable=False)  # Serialized CoachWorkoutResponse
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship('User', backref=db.backref('flows', lazy=True))
    customization = db.relationship(
        'FlowCustomization', back_populates='flow', uselist=False,
        cascade='all, delete-orphan', lazy='joined',
    )


class FlowCustomization(db.Model):
    """User changes, stored separately so the coach's original routine stays intact."""
    __tablename__ = 'flow_customizations'

    flow_id = db.Column(db.Integer, db.ForeignKey('flows.id', ondelete='CASCADE'), primary_key=True)
    data = db.Column(db.JSON, nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    flow = db.relationship('Flow', back_populates='customization')


class CoachRequest(db.Model):
    """One row per AI request, used only to enforce usage caps; old rows are deleted."""
    __tablename__ = 'coach_requests'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
