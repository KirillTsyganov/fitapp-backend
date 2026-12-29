#!/usr/bin/env python3
"""Start the database from a clean slate: delete every table except `users`, then create the current ones.

    DATABASE_URL='postgresql://...' python scripts/reset_database.py            # only shows what would go
    DATABASE_URL='postgresql://...' python scripts/reset_database.py --delete   # asks, then deletes for good

Accounts are kept because sign-in tokens refer to user ids; new ids could give an old token to someone else.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))

from sqlalchemy import MetaData, create_engine, func, select

from database import normalize_url
from models import db

KEEP = {'users'}


def main() -> int:
    url = os.environ.get('DATABASE_URL')
    if not url:
        print('Set DATABASE_URL to the database to reset.', file=sys.stderr)
        return 2
    engine = create_engine(normalize_url(url))
    existing = MetaData()
    existing.reflect(engine)
    doomed = [t for t in existing.sorted_tables if t.name not in KEEP]

    print(f'Database: {engine.url.host or engine.url.database} / {engine.url.database}')
    with engine.connect() as connection:
        for table in existing.sorted_tables:
            rows = connection.scalar(select(func.count()).select_from(table))
            print(f"  {'keep  ' if table.name in KEEP else 'DELETE'} {table.name} ({rows} rows)")
    if '--delete' not in sys.argv[1:]:
        print('Nothing changed. Add --delete to delete these tables.')
        return 0
    if input('This cannot be undone. Type "reset" to continue: ').strip() != 'reset':
        print('Cancelled, nothing changed.')
        return 1
    with engine.begin() as connection:  # all or nothing
        existing.drop_all(connection, tables=doomed)
        db.metadata.create_all(connection)
    print('Done. Tables now:', ', '.join(sorted(db.metadata.tables)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
