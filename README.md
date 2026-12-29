# Backend

Flask + SQLAlchemy API for Quokka. PostgreSQL in deployment, SQLite in tests.

## Quick start

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python api/index.py                        # needs DATABASE_URL etc. in .env
python -m unittest discover -s tests       # no external services needed
```

## Tables

| table                 | purpose                                      |
|-----------------------|----------------------------------------------|
| `users`               | accounts, linked to Google sign-in           |
| `flows`               | AI-generated routines (original, unmodified) |
| `flow_customizations` | user order and exercise edits per flow       |
| `workout_sessions`    | legacy pushup/lunge circuit sessions         |
| `pushup_sets`         | legacy logged sets; feeds coach fatigue data |
| `user_settings`       | legacy circuit targets                       |

Tables are created and altered inline at startup in `api/index.py`; there is no migration tool.
