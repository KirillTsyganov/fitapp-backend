# Backend

Flask + SQLAlchemy API for Quokka. PostgreSQL in deployment, SQLite in tests.

## Quick start

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
DEV_LOGIN=1 python api/index.py            # localhost:5000, no configuration needed
python -m unittest discover -s tests       # no external services needed
```

Without `DATABASE_URL` the server uses a local SQLite file (`local.db`) and built-in development secrets.
`DEV_LOGIN=1` enables "Local dev sign-in" on the Vite login page, so Google credentials are optional. It never
works on Vercel or with a PostgreSQL database. Set `OPENAI_API_KEY` in `.env` to use the coach.

With PostgreSQL or on Vercel, `JWT_SECRET_KEY` and `SECRET_KEY` are required and the app refuses to start without them.

## Coach usage caps

| variable                   | default | meaning                                    |
|----------------------------|---------|--------------------------------------------|
| `COACH_USER_PER_MINUTE`    | 6       | requests per user per minute               |
| `COACH_USER_PER_DAY`       | 40      | requests per user per rolling 24 hours     |
| `COACH_TOTAL_PER_DAY`      | 400     | requests by all users per rolling 24 hours |
| `OPENAI_MAX_OUTPUT_TOKENS` | 8000    | output ceiling per OpenAI call             |

A chat message or a generated routine is one request; each can use up to two OpenAI calls.

## Tables

| table                 | purpose                                      |
|-----------------------|----------------------------------------------|
| `users`               | accounts, linked to Google sign-in           |
| `flows`               | AI-generated routines (original, unmodified) |
| `flow_customizations` | user order and exercise edits per flow       |
| `coach_requests`      | last 24 hours of AI requests, for usage caps |
| `workout_sessions`    | history from the retired tracker, read-only  |
| `pushup_sets`         | retired tracker sets; feeds coach context    |

Existing databases also keep an unused `user_settings` table.

Tables are created and altered inline at startup in `api/index.py`; there is no migration tool.
