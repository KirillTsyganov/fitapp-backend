"""Usage caps for AI requests. Stored in the database because serverless instances share no memory."""
import os
from dataclasses import dataclass
from datetime import datetime, timedelta

from models import db, CoachRequest

# One chat message or one generated routine is one request. Override with environment variables.
USER_PER_MINUTE = int(os.environ.get('COACH_USER_PER_MINUTE', '6'))
USER_PER_DAY = int(os.environ.get('COACH_USER_PER_DAY', '40'))
# Across all users: the ceiling on what the app can spend in a day.
TOTAL_PER_DAY = int(os.environ.get('COACH_TOTAL_PER_DAY', '400'))

DAY = timedelta(days=1)


@dataclass
class LimitReached:
    message: str
    retry_after_seconds: int


def _wait_text(seconds: int) -> str:
    if seconds < 3600:
        minutes = max(1, round(seconds / 60))
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = round(seconds / 3600)
    return f"{hours} hour{'s' if hours != 1 else ''}"


def claim(user_id: int) -> LimitReached | None:
    """Record a request, or return the reached limit. Failed AI calls count too, as they may still be billed."""
    now = datetime.utcnow()
    CoachRequest.query.filter(CoachRequest.created_at < now - DAY).delete(synchronize_session=False)
    # Insert before counting: simultaneous requests then see each other and cannot slip past a cap.
    row = CoachRequest(user_id=user_id, created_at=now)
    db.session.add(row)
    db.session.commit()

    mine = CoachRequest.user_id == user_id
    checks = (
        ((mine,), timedelta(minutes=1), USER_PER_MINUTE, "That's a lot at once. Give the coach {wait} and try again."),
        ((mine,), DAY, USER_PER_DAY, "You've reached today's coach limit. Try again in about {wait}. Your saved flows still work."),
        ((), DAY, TOTAL_PER_DAY, 'The coach is fully booked right now. Try again in about {wait}. Your saved flows still work.'),
    )
    for filters, window, cap, message in checks:
        recent = CoachRequest.query.filter(*filters, CoachRequest.created_at >= now - window)
        if recent.count() <= cap:
            continue
        oldest = recent.order_by(CoachRequest.created_at).first()
        wait = max(1, int((oldest.created_at + window - now).total_seconds()))
        db.session.delete(row)  # rejected requests cost nothing, so they do not extend the wait
        db.session.commit()
        return LimitReached(message.format(wait=_wait_text(wait)), wait)
    return None
