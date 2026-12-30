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



class Flow(db.Model):
    """AI-generated, time-bound routine."""
    __tablename__ = 'flows'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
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


class WorkoutLog(db.Model):
    """One performed routine, finished or stopped early: the link between a flow and how the body is tracking."""
    __tablename__ = 'workout_logs'
    # client_id makes retries of the same workout harmless.
    __table_args__ = (db.UniqueConstraint('user_id', 'client_id', name='uq_workout_logs_user_client'),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    # Null once the flow is deleted, or for training done without a flow; the history itself stays.
    flow_id = db.Column(db.Integer, db.ForeignKey('flows.id', ondelete='SET NULL'), nullable=True, index=True)
    client_id = db.Column(db.String(36), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    completed = db.Column(db.Boolean, nullable=False)  # every planned set was done
    planned_seconds = db.Column(db.Integer, nullable=False)  # work plus rest, approximate
    elapsed_seconds = db.Column(db.Integer, nullable=False)  # real time spent, without pauses or skipped parts
    performed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    flow = db.relationship('Flow', backref=db.backref('workout_logs', lazy=True))
    exercises = db.relationship(
        'ExerciseLog', back_populates='workout', cascade='all, delete-orphan', order_by='ExerciseLog.position',
    )


class ExerciseLog(db.Model):
    """What was done, copied from the routine so later edits or deletion do not rewrite history."""
    __tablename__ = 'exercise_logs'

    id = db.Column(db.Integer, primary_key=True)
    workout_id = db.Column(db.Integer, db.ForeignKey('workout_logs.id', ondelete='CASCADE'), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False)
    name = db.Column(db.String(200), nullable=False)
    modality = db.Column(db.String(20), nullable=False)
    primary_areas = db.Column(db.JSON, nullable=False)  # values from body_areas.BODY_AREAS
    secondary_areas = db.Column(db.JSON, nullable=False)
    sets_planned = db.Column(db.Integer, nullable=False)
    sets_completed = db.Column(db.Integer, nullable=False)
    active_seconds = db.Column(db.Integer, nullable=False)
    rpe = db.Column(db.Integer, nullable=True)

    workout = db.relationship('WorkoutLog', back_populates='exercises')


class Conversation(db.Model):
    """A chat with the coach that the user can reopen and continue."""
    __tablename__ = 'coach_conversations'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    title = db.Column(db.String(80), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    messages = db.relationship(
        'ChatMessage', back_populates='conversation', cascade='all, delete-orphan', order_by='ChatMessage.id',
    )


class ChatMessage(db.Model):
    __tablename__ = 'coach_messages'

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey('coach_conversations.id', ondelete='CASCADE'), nullable=False, index=True)
    role = db.Column(db.String(10), nullable=False)  # user or assistant
    content = db.Column(db.Text, nullable=False)
    lists_exercises = db.Column(db.Boolean, default=False, nullable=False)  # a proposal the user can confirm
    flow_id = db.Column(db.Integer, db.ForeignKey('flows.id', ondelete='SET NULL'), nullable=True, index=True)
    # What the created flow contained, for the coach; it outlives the flow itself.
    flow_summary = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    conversation = db.relationship('Conversation', back_populates='messages')
    flow = db.relationship('Flow', backref=db.backref('chat_messages', lazy=True))


class CoachRequest(db.Model):
    """One row per AI request, used only to enforce usage caps; old rows are deleted."""
    __tablename__ = 'coach_requests'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)


class AnimationGap(db.Model):
    """An exercise without a fitting illustration, once per user: the to-do list for new animations."""
    __tablename__ = 'animation_gaps'
    __table_args__ = (db.UniqueConstraint('user_id', 'name_key', name='uq_animation_gaps_user_name'),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name_key = db.Column(db.String(200), nullable=False, index=True)  # lower case, single spaces
    name = db.Column(db.String(200), nullable=False)
    animation_slug = db.Column(db.String(80), nullable=True)  # the coach's choice, when the app rejected it
    notes = db.Column(db.Text, nullable=True)  # form cues: what to draw
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
