#!/usr/bin/env python3
"""Start the database from a clean slate: delete every table except `users`, then create the current ones.

    python scripts/reset_database.py            # only shows what would go
    python scripts/reset_database.py --delete   # asks, then deletes for good

The connection comes from the variables Vercel and Neon provide (see find_database), read from the shell first,
then `.env.local`, then `.env`.

Accounts are kept because sign-in tokens refer to user ids; new ids could give an old token to someone else.
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'api'))

from dotenv import dotenv_values
from sqlalchemy import URL, MetaData, create_engine, func, select

from database import normalize_url
from models import db

KEEP = {'users'}
# DATABASE_URL first: it is the one the app itself uses.
URL_NAMES = ('DATABASE_URL', 'POSTGRES_URL', 'DATABASE_URL_UNPOOLED', 'POSTGRES_URL_NON_POOLING')
PART_NAMES = (('PGHOST', 'PGUSER', 'PGPASSWORD', 'PGDATABASE'),
              ('POSTGRES_HOST', 'POSTGRES_USER', 'POSTGRES_PASSWORD', 'POSTGRES_DATABASE'))


def find_database(sources):
    """Return (connection URL, variable used) from the first source that has one, or None. Sources are never mixed."""
    for values in sources:
        for name in URL_NAMES:
            if values.get(name):
                return normalize_url(values[name]), name
        for names in PART_NAMES:
            host, user, password, database = (values.get(name) for name in names)
            if host and user and password and database:
                return URL.create('postgresql+psycopg2', user, password, host, database=database,
                                  query={'sslmode': 'require'}), names[0]
    return None


def main() -> int:
    found = find_database([os.environ, *(dotenv_values(os.path.join(ROOT, name)) for name in ('.env.local', '.env'))])
    if not found:
        print(f"No database found. Put one of these in {os.path.join(ROOT, '.env')}: {', '.join(URL_NAMES)}", file=sys.stderr)
        return 2
    url, source = found
    engine = create_engine(url)
    existing = MetaData()
    existing.reflect(engine)
    doomed = [t for t in existing.sorted_tables if t.name not in KEEP]

    print(f'Database: {engine.url.host or engine.url.database} / {engine.url.database} (from {source})')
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
