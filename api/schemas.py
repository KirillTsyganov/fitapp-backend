import re
from datetime import datetime, timedelta, timezone
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator
from typing import Annotated, Optional, List, Literal

from animations import AnimationSlug, known_slug
from body_areas import BodyArea

MIN_MINUTES, MAX_MINUTES = 5, 90
Modality = Literal["weights", "calisthenics", "mobility", "yoga", "cardio"]

# ----------------------------------------------------
# COACH SCHEMAS
# ----------------------------------------------------
class ExerciseItem(BaseModel):
    name: str
    modality: Modality
    target_pattern: str  # e.g. "hip_hinge", "knee_flexion", "active_mobility"
    primary_areas: List[BodyArea]  # what the exercise trains; empty only for breathing and relaxation
    secondary_areas: List[BodyArea]
    # Movement archetype for the frontend pose library; None when no illustration fits.
    animation_slug: Annotated[Optional[AnimationSlug], BeforeValidator(known_slug)] = None
    sets: int
    reps_or_duration: str  # e.g. "8 reps", "45s hold"
    allocated_seconds: int  # active seconds for one set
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
    quick_replies: Optional[List[str]] = None  # tappable answers to the question in `message`
    workout_summary: Optional[str] = None
    blocks: Optional[List[WorkoutBlock]] = None

class ChatTurn(BaseModel):
    role: Literal['user', 'assistant']
    content: str = Field(..., min_length=1, max_length=2000)

class CoachChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: List[ChatTurn] = Field(default_factory=list, max_length=12)
    target_duration_minutes: Optional[int] = Field(None, ge=MIN_MINUTES, le=MAX_MINUTES)
    structure_preference: Optional[Literal["linear", "circuit"]] = None

class CreateFlowRequest(BaseModel):
    history: List[ChatTurn] = Field(default_factory=list, max_length=12)
    target_focus: str = Field(..., min_length=2, max_length=120)  # e.g. "hamstrings", "shoulder mobility"
    # A guide, not an exact bracket; when omitted the coach picks a length from the conversation and history.
    target_duration_minutes: Optional[int] = Field(None, ge=MIN_MINUTES, le=MAX_MINUTES)
    structure_preference: Optional[Literal["linear", "circuit"]] = None

class SaveFlowRequest(BaseModel):
    """Keep a routine the coach already wrote in chat, without generating another one."""
    routine: CoachWorkoutResponse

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


class WorkoutLogCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_id: str = Field(..., min_length=8, max_length=36)
    flow_id: int
    elapsed_seconds: int = Field(..., strict=True, ge=1, le=6 * 3600)
    # Sets actually done, keyed by the exercise's "block:index" in the original routine.
    sets_completed: dict[ExerciseId, Annotated[int, Field(strict=True, ge=0, le=50)]] = Field(..., max_length=100)


class AnimationGapReport(BaseModel):
    """Exercises of a saved flow that the app could not illustrate, as "block:index" in the original routine."""
    model_config = ConfigDict(extra='forbid')
    flow_id: int
    exercises: List[ExerciseId] = Field(..., min_length=1, max_length=100)


class ActivityCreate(BaseModel):
    """Training done outside the app."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    client_id: str = Field(..., min_length=8, max_length=36)
    name: str = Field(..., min_length=1, max_length=120)
    modality: Modality
    minutes: int = Field(..., strict=True, ge=1, le=600)
    primary_areas: List[BodyArea] = Field(..., min_length=1, max_length=11)
    secondary_areas: List[BodyArea] = Field(default_factory=list, max_length=11)
    sets: Optional[int] = Field(None, strict=True, ge=1, le=50)  # estimated from minutes when omitted
    performed_at: Optional[AwareDatetime] = None  # now when omitted

    @field_validator('performed_at')
    @classmethod
    def plausible_time(cls, value):
        now = datetime.now(timezone.utc)
        if value is not None and not now - timedelta(days=366) <= value <= now + timedelta(minutes=5):
            raise ValueError('The date must be within the last year and not in the future')
        return value


class FlowRecordResponse(BaseModel):
    id: int
    name: str
    target_focus: str
    duration_minutes: int
    routine_data: CoachWorkoutResponse
    customization: Optional[FlowCustomizationData] = None
    customization_version: int = 0
    created_at: str
