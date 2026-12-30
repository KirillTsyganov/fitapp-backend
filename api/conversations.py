"""Stored coach conversations: what the coach is told about earlier turns, and how a reply is saved."""
from datetime import datetime

from models import db, ChatMessage, Conversation, Flow
from schemas import CoachReply, CoachWorkoutResponse

HISTORY_MESSAGES = 40  # enough for a long chat while keeping the cost of each request bounded
TITLE_LENGTH = 80


def history(conversation: Conversation | None) -> list[dict]:
    """The latest turns as model messages."""
    if conversation is None:
        return []
    turns = []
    for message in conversation.messages[-HISTORY_MESSAGES:]:
        note = f'\n({message.flow_summary})' if message.flow_summary else ''
        turns.append({'role': message.role, 'content': message.content + note})
    return turns


def has_open_proposal(conversation: Conversation | None) -> bool:
    """Whether exercises were listed since the last created flow, so there is something to say yes to."""
    for message in reversed(conversation.messages if conversation else []):
        if message.flow_summary:
            return False
        if message.lists_exercises:
            return True
    return False


def _flow_summary(routine: CoachWorkoutResponse) -> str:
    exercises = '; '.join(f'{ex.name} {ex.sets} x {ex.reps_or_duration}' for b in routine.blocks for ex in b.exercises)
    return f'Created flow "{routine.flow_name}", {routine.estimated_total_minutes} min: {exercises}'


def store_turn(user_id: int, conversation_id: int | None, text: str, reply: CoachReply) -> ChatMessage | None:
    """Save the question, the answer and any new flow together. None if the conversation was deleted meanwhile."""
    now = datetime.utcnow()
    if conversation_id is None:
        conversation = Conversation(user_id=user_id, title=' '.join(text.split())[:TITLE_LENGTH], created_at=now)
        db.session.add(conversation)
    else:
        conversation = (
            Conversation.query.filter_by(id=conversation_id, user_id=user_id)
            .populate_existing().with_for_update().first()
        )
        if conversation is None:
            return None
    title = ' '.join((reply.conversation_title or '').split())
    if title:
        conversation.title = title[:TITLE_LENGTH]
    conversation.updated_at = now

    answer = ChatMessage(role='assistant', content=reply.message, created_at=now,
                         lists_exercises=bool(reply.proposed_exercises))
    if reply.blocks:
        routine = CoachWorkoutResponse.model_validate(reply.model_dump())  # without the chat-only fields
        answer.flow = new_flow(user_id, routine)
        answer.flow_summary = _flow_summary(routine)
    conversation.messages.append(ChatMessage(role='user', content=text, created_at=now))
    db.session.flush()  # the question gets the lower id, which is the order of the conversation
    conversation.messages.append(answer)
    db.session.commit()
    return answer


def new_flow(user_id: int, routine: CoachWorkoutResponse) -> Flow:
    return Flow(
        user_id=user_id,
        name=routine.flow_name[:120],
        target_focus=routine.target_focus[:120],
        duration_minutes=routine.estimated_total_minutes,  # computed from the timeline, not the request
        routine_data=routine.model_dump(mode='json'),
    )
