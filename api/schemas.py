import re
from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator
from datetime import datetime
from typing import Annotated, Optional, List, Literal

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

class ExerciseCustomization(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sets: Optional[int] = Field(None, strict=True, ge=1, le=50)
    allocated_seconds: Optional[int] = Field(None, strict=True, ge=1, le=1800)
    reps_or_duration: Optional[str] = Field(None, min_length=1, max_length=100, pattern=r'\d')

    @field_validator('reps_or_duration')
    @classmethod
    def reasonable_reps(cls, value):
        if value is not None:
            match = re.search(r'\b(\d+)\s*reps?\b', value, re.I)
            if match and not 1 <= int(match.group(1)) <= 500:
                raise ValueError('Repetitions must be between 1 and 500')
        return value


ExerciseId = Annotated[str, StringConstraints(pattern=r'^\d{1,3}:\d{1,3}$')]


class FlowCustomizationData(BaseModel):
    model_config = ConfigDict(extra='forbid')
    # Each entry identifies an exercise in the immutable coach response as "block:index".
    blocks: List[List[ExerciseId]] = Field(..., max_length=50)
    edits: dict[ExerciseId, ExerciseCustomization] = Field(default_factory=dict, max_length=100)

    @field_validator('blocks')
    @classmethod
    def limit_exercises(cls, blocks):
        if sum(len(block) for block in blocks) > 100:
            raise ValueError('Too many exercises')
        return blocks


class FlowCustomizationUpdate(FlowCustomizationData):
    version: int = Field(..., strict=True, ge=0)


class FlowRecordResponse(BaseModel):
    id: int
    name: str
    target_focus: str
    duration_minutes: int
    routine_data: CoachWorkoutResponse
    customization: Optional[FlowCustomizationData] = None
    customization_version: int = 0
    created_at: str
