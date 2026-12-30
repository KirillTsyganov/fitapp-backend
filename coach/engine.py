"""OpenAI orchestration: memory -> pre-checks -> structured generation -> post-validation."""
import logging
import time
from datetime import datetime
from typing import Callable

from openai import OpenAI, OpenAIError

from schemas import CoachReply

from . import memory, rules
from .config import (
    OPENAI_API_KEY, OPENAI_MAX_OUTPUT_TOKENS, OPENAI_MODEL, OPENAI_REASONING_EFFORT, OPENAI_TIMEOUT_SECONDS,
    OPENAI_TOTAL_BUDGET_SECONDS,
)
from .prompts import CHAT_INSTRUCTIONS, FEW_SHOT_MESSAGES, SYSTEM_PROMPT

MAX_ATTEMPTS = 2
RESUMED_AFTER_HOURS = 12
MIN_ATTEMPT_SECONDS = 8  # not worth starting a corrective attempt with less time than this

logger = logging.getLogger(__name__)


class CoachError(Exception):
    """Raised with a client-safe message when the coach cannot produce a response."""


def _client() -> OpenAI:
    if not OPENAI_API_KEY:
        raise CoachError('Coach is not configured.')
    # No SDK retries: the timeout is per attempt and MAX_ATTEMPTS must fit the function limit.
    return OpenAI(api_key=OPENAI_API_KEY, timeout=OPENAI_TIMEOUT_SECONDS, max_retries=0)


def _parse(client: OpenAI, messages: list[dict], timeout: float) -> CoachReply:
    try:
        completion = client.beta.chat.completions.parse(
            model=OPENAI_MODEL,
            messages=messages,
            response_format=CoachReply,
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
    snapshot: memory.UserSnapshot, title: str | None = None, last_active: datetime | None = None,
) -> str:
    constraints = rules.pre_generation_constraints(snapshot)
    parts = [
        memory.format_context(snapshot),
        '',
        '## Constraints',
        *(f'- {c}' for c in constraints or ['none']),
        '',
        '## Conversation',
        f'- Current title: {title}' if title else '- New conversation, no title yet',
    ]
    if last_active:
        hours = (datetime.utcnow() - last_active).total_seconds() / 3600
        if hours >= RESUMED_AFTER_HOURS:
            ago = f'{hours / 24:.0f} days' if hours >= 48 else f'{hours:.0f} hours'
            parts.append(f'- They are returning to this chat after {ago}: soreness, time or plans from then may be out of date')
    return '\n'.join(parts)


def _generate(
    user_id: int,
    user_message: str,
    validate: Callable[[CoachReply], list[str]],
    history: list[dict] | None = None,
    title: str | None = None,
    last_active: datetime | None = None,
) -> CoachReply:
    snapshot = memory.get_user_snapshot(user_id)
    messages = [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        *FEW_SHOT_MESSAGES,
        {'role': 'system', 'content': _build_context_message(snapshot, title, last_active)},
        {'role': 'system', 'content': CHAT_INSTRUCTIONS},
        *(history or []),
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
                'content': '(From the app, not the user) The reply broke these rules; return a corrected full reply and do not mention the correction:\n'
                + '\n'.join(f'- {v}' for v in violations),
            },
        ]
    raise CoachError('Could not produce a workout that passes safety checks.')


def chat(
    user_id: int, message: str, history: list[dict], title: str | None = None,
    last_active: datetime | None = None, may_create: bool = False,
) -> CoachReply:
    """Answer one message. The reply has `blocks` only when it creates a flow, which needs `may_create`."""
    reply = _generate(
        user_id, message, validate=lambda r: rules.validate_reply(r, may_create),
        history=history, title=title, last_active=last_active,
    )
    if reply.blocks:
        # The runner plays exactly this timeline, so report it rather than the model's own estimate.
        reply.estimated_total_minutes = rules.total_minutes(reply)
    return reply
