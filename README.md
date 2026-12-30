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

Each chat message is one request and can use up to two OpenAI calls.

## Tables

| table                 | purpose                                      |
|-----------------------|----------------------------------------------|
| `users`               | accounts, linked to Google sign-in           |
| `flows`               | AI-generated routines (original, unmodified) |
| `flow_customizations` | user order and exercise edits per flow       |
| `coach_conversations` | saved coach chats, with a title             |
| `coach_messages`      | their messages, linked to any flow created   |
| `coach_requests`      | last 24 hours of AI requests, for usage caps |
| `workout_logs`        | one row per performed routine: time, completed or stopped early, flow |
| `exercise_logs`       | what was done in it: sets, active time, body areas |
| `animation_gaps`      | exercises shown without an illustration, once per user |

Missing tables are created at startup by `create_all` in `api/index.py`, which never alters or drops existing ones;
there is no migration tool.

### Reset to a clean slate

Deletes every table except `users`, then creates the current ones. The first command only shows what would go.

```sh
python scripts/reset_database.py
python scripts/reset_database.py --delete
```

It uses the connection variables from Vercel or Neon (`DATABASE_URL`, `POSTGRES_URL`, or `PGHOST` and the rest) in the
shell, `.env.local` or `.env`. Remove `DATABASE_URL` from those files afterwards: the local server uses it too, and
would work on the live database.

## Missing illustrations

The app never shows an unrelated figure. Exercises it cannot illustrate, including ones entered by hand, are collected in
`animation_gaps`:

```sh
python scripts/missing_animations.py                             # most needed first, with form cues
python scripts/missing_animations.py --clear "Relaxed breathing" # after adding its animation
```

How to add one: `docs/movement-animations.md` in the frontend repository.

## From routine to body balance

1. The coach tags every exercise with primary and secondary areas from `api/body_areas.py`.
2. `POST /api/workouts` copies the exercises that were really done, with areas and time, into the log tables.
   `POST /api/activities` adds training done outside the app, with sets estimated from minutes.
3. `coach/memory.py` summarizes the last 28 days (time, usual session length, sets per area, areas getting little
   attention) and gives that to the coach on every request. The Body page shows the same summary through `GET /api/body`.

`OPENAI_MODEL` defaults to `gpt-6.1-terra`.
