from pydantic import BaseModel, EmailStr, Field
from datetime import datetime
from typing import Optional, List, Literal

# ----------------------------------------------------
# USER SCHEMAS
# ----------------------------------------------------
class UserCreate(BaseModel):
    username: str = Field(..., min_length=2, max_length=80)
    email: EmailStr

class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    created_at: datetime

    class Config:
        from_attributes = True


# ----------------------------------------------------
# WORKOUT & SET SCHEMAS
# ----------------------------------------------------
class SessionCreate(BaseModel):
    user_id: int

class SetCreate(BaseModel):
    reps: int = Field(..., gt=0, le=150)  # Must be greater than 0, reasonable cap
    client_id: Optional[str] = Field(None, max_length=50)

class RoundCreate(BaseModel):
    client_id: Optional[str] = Field(None, max_length=50)

class SetResponse(BaseModel):
    id: int
    session_id: int
    reps: int
    created_at: datetime

    class Config:
        from_attributes = True

class SessionResponse(BaseModel):
    id: int
    user_id: int
    target_pushups: int
    is_completed: bool
    created_at: datetime
    sets: List[SetResponse] = []

    class Config:
        from_attributes = True


# ----------------------------------------------------
# STATISTICS / DASHBOARD SCHEMAS
# ----------------------------------------------------
class UserStatsResponse(BaseModel):
    user_id: int
    movement_points: float
    total_sessions_completed: int
    active_session: Optional[SessionResponse] = None


# ----------------------------------------------------
# COACH SCHEMAS
# ----------------------------------------------------
class ExerciseItem(BaseModel):
    name: str
    modality: Literal["weights", "calisthenics", "mobility", "yoga"]
    target_pattern: str  # e.g. "hip_hinge", "knee_flexion", "active_mobility"
    # Movement archetype for the frontend pose library; Optional so flows saved before this field existed still load.
    animation_slug: Optional[str] = None
    sets: int
    reps_or_duration: str  # e.g. "8 reps", "45s hold"
    # Active seconds for one set; Optional only so flows saved before this field existed still load.
    allocated_seconds: Optional[int] = None
    rpe: Optional[int] = Field(None, ge=1, le=10)
    rest_seconds: Optional[int] = None
    transition_notes: Optional[str] = None
    notes: Optional[str] = None  # form cues: starting setup first, then movement, optional regression

class WorkoutBlock(BaseModel):
    block_name: Literal[
        "Prep / Dynamic Flow",
        "Primary Skill / Strength",
        "Accessory / Hypertrophy",
        "Down-Regulation / Cool Down",
    ]
    # linear: all sets of an exercise in turn. circuit: cycle the exercises for `sets` rounds. None means linear.
    structure: Optional[Literal["linear", "circuit"]] = None
    exercises: List[ExerciseItem]

# ExerciseItem, WorkoutBlock and CoachWorkoutResponse go to OpenAI strict parsing: no non-None defaults.
class CoachWorkoutResponse(BaseModel):
    flow_name: str
    estimated_total_minutes: int
    target_focus: str
    message: str
    diagnostic_needed: bool
    diagnostic_question: Optional[str] = None
    workout_summary: Optional[str] = None
    blocks: Optional[List[WorkoutBlock]] = None

class ChatTurn(BaseModel):
    role: Literal['user', 'assistant']
    content: str = Field(..., min_length=1, max_length=2000)

class CoachChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: List[ChatTurn] = Field(default_factory=list, max_length=12)
    available_equipment: Optional[List[str]] = None
    target_duration_minutes: Optional[int] = Field(None, ge=5, le=45)
    structure_preference: Optional[Literal["linear", "circuit"]] = None
    context_overrides: Optional[dict] = None

class CreateFlowRequest(BaseModel):
    history: List[ChatTurn] = Field(default_factory=list, max_length=12)
    target_focus: str = Field(..., min_length=2, max_length=120)  # e.g. "hamstrings", "shoulder mobility"
    target_duration_minutes: int = Field(20, ge=5, le=45)  # 20 is only the fallback when omitted
    available_equipment: Optional[List[str]] = None
    structure_preference: Optional[Literal["linear", "circuit"]] = None
    context_overrides: Optional[dict] = None

class FlowRecordResponse(BaseModel):
    id: int
    name: str
    target_focus: str
    duration_minutes: int
    routine_data: CoachWorkoutResponse
    created_at: str
