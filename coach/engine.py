"""OpenAI orchestration: memory -> pre-checks -> structured generation -> post-validation."""
import logging
import time
from typing import Callable

from openai import OpenAI, OpenAIError

from schemas import ChatTurn, CoachChatRequest, CoachWorkoutResponse, CreateFlowRequest

from . import memory, rules
from .config import (
    OPENAI_API_KEY, OPENAI_MAX_OUTPUT_TOKENS, OPENAI_MODEL, OPENAI_REASONING_EFFORT, OPENAI_TIMEOUT_SECONDS,
    OPENAI_TOTAL_BUDGET_SECONDS,
)
from .prompts import (
    CHAT_FEW_SHOT_MESSAGES, CHAT_MODE_INSTRUCTIONS, FEW_SHOT_MESSAGES, FLOW_MODE_INSTRUCTIONS, SYSTEM_PROMPT,
)

MAX_ATTEMPTS = 2
MIN_ATTEMPT_SECONDS = 8  # not worth starting a corrective attempt with less time than this

logger = logging.getLogger(__name__)


class CoachError(Exception):
    """Raised with a client-safe message when the coach cannot produce a response."""


def _client() -> OpenAI:
    if not OPENAI_API_KEY:
        raise CoachError('Coach is not configured.')
    # No SDK retries: the timeout is per attempt and MAX_ATTEMPTS must fit the function limit.
    return OpenAI(api_key=OPENAI_API_KEY, timeout=OPENAI_TIMEOUT_SECONDS, max_retries=0)


def _parse(client: OpenAI, messages: list[dict], timeout: float) -> CoachWorkoutResponse:
    try:
        completion = client.beta.chat.completions.parse(
            model=OPENAI_MODEL,
            messages=messages,
            response_format=CoachWorkoutResponse,
            timeout=timeout,
            max_completion_tokens=OPENAI_MAX_OUTPUT_TOKENS,
            **({'reasoning_effort': OPENAI_REASONING_EFFORT} if OPENAI_REASONING_EFFORT else {}),
        )
    except OpenAIError as exc:
        logger.warning('OpenAI request failed: %s: %s', type(exc).__name__, exc)
        raise CoachError('Coach service is unavailable.') from exc

    message = completion.choices[0].message
    if message.refusal:
        raise CoachError('The coach declined this request.')
    if message.parsed is None:
        raise CoachError('Coach returned an unreadable response.')
    return message.parsed


def _build_context_message(
    snapshot: memory.UserSnapshot,
    equipment: list[str],
    duration_minutes: int | None,
    target_focus: str | None,
    structure: str | None = None,
) -> str:
    constraints = rules.pre_generation_constraints(snapshot, target_focus)
    parts = [
        memory.format_context(snapshot),
        '',
        '## Constraints',
        *(f'- {c}' for c in constraints or ['none']),
        '',
        '## Session parameters',
        f"- Available equipment: {', '.join(equipment) or 'not specified (assume bodyweight only)'}",
        f'- Time available: about {duration_minutes} minutes' if duration_minutes else '- Time available: not specified',
        f'- Preferred structure: {structure}' if structure else '- Preferred structure: not specified (you choose)',
    ]
    return '\n'.join(parts)


def _generate(
    user_id: int,
    user_message: str,
    equipment: list[str] | None,
    duration_minutes: int | None,
    overrides: dict | None,
    validate: Callable[[CoachWorkoutResponse], list[str]],
    target_focus: str | None = None,
    flow_mode: bool = False,
    structure: str | None = None,
    history: list[ChatTurn] | None = None,
) -> CoachWorkoutResponse:
    snapshot = memory.get_user_snapshot(user_id, overrides)
    context = _build_context_message(
        snapshot, memory.clean_list(equipment), duration_minutes, target_focus, structure,
    )

    messages = [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        *FEW_SHOT_MESSAGES,
        *([] if flow_mode else CHAT_FEW_SHOT_MESSAGES),
        {'role': 'system', 'content': context},
        {'role': 'system', 'content': FLOW_MODE_INSTRUCTIONS if flow_mode else CHAT_MODE_INSTRUCTIONS},
        *[{'role': turn.role, 'content': turn.content} for turn in history or []],
        {'role': 'user', 'content': user_message},
    ]

    client = _client()
    deadline = time.monotonic() + OPENAI_TOTAL_BUDGET_SECONDS
    for attempt in range(MAX_ATTEMPTS):
        remaining = deadline - time.monotonic()
        if attempt and remaining < MIN_ATTEMPT_SECONDS:
            logger.warning('No time left for a corrective coach attempt')
            break
        response = _parse(client, messages, min(OPENAI_TIMEOUT_SECONDS, remaining))
        rules.fill_missing_rest(response)
        violations = validate(response)
        if not violations:
            return response
        messages = [
            *messages,
            {'role': 'assistant', 'content': response.model_dump_json()},
            {
                'role': 'user',
                'content': 'The workout broke these rules; return a corrected full response:\n'
                + '\n'.join(f'- {v}' for v in violations),
            },
        ]
    raise CoachError('Could not produce a workout that passes safety checks.')


def chat(user_id: int, req: CoachChatRequest) -> CoachWorkoutResponse:
    result = _generate(
        user_id, req.message, req.available_equipment, req.target_duration_minutes, req.context_overrides,
        validate=rules.validate_workout,
        structure=req.structure_preference,
        history=req.history,
    )
    if result.blocks:
        result.estimated_total_minutes = rules.total_minutes(result)
    return result


def generate_flow(user_id: int, req: CreateFlowRequest) -> CoachWorkoutResponse:
    target_focus = ' '.join(req.target_focus.split())
    result = _generate(
        user_id,
        f'Create a flow targeting: {target_focus}.'
        + (f' I have about {req.target_duration_minutes} minutes.' if req.target_duration_minutes else ''),
        req.available_equipment,
        req.target_duration_minutes,
        req.context_overrides,
        validate=lambda r: rules.validate_flow(r, req.target_duration_minutes),
        target_focus=target_focus,
        flow_mode=True,
        structure=req.structure_preference,
        history=req.history,
    )
    # The runner plays exactly this timeline, so report it rather than the model's own estimate.
    result.estimated_total_minutes = rules.total_minutes(result)
    return result
