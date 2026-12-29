#!/usr/bin/env python3
"""List the exercises people were shown without an illustration, most needed first.

    python scripts/missing_animations.py
    python scripts/missing_animations.py --clear "Relaxed breathing"   # after adding its animation

A cleared exercise comes back by itself if the app still cannot illustrate it.
The connection is found the same way as in reset_database.py.
"""
import argparse
import os
import sys

from dotenv import dotenv_values
from sqlalchemy import create_engine, delete, func, inspect, select

from reset_database import ROOT, find_database
from models import AnimationGap


def main() -> int:
    parser = argparse.ArgumentParser(description='Exercises without an illustration.')
    parser.add_argument('--clear', metavar='NAME', help='remove an exercise from the list')
    args = parser.parse_args()
    local = {'DATABASE_URL': f"sqlite:///{os.path.join(ROOT, 'local.db')}"}
    url, _ = find_database([os.environ, *(dotenv_values(os.path.join(ROOT, n)) for n in ('.env.local', '.env')), local])
    engine = create_engine(url)
    print(f'Database: {engine.url.host or engine.url.database}')
    if not inspect(engine).has_table(AnimationGap.__tablename__):
        print('No reports yet: the table is created when the updated server starts.')
        return 0

    gap = AnimationGap
    if args.clear:
        with engine.begin() as connection:
            count = connection.execute(delete(gap).where(gap.name_key == ' '.join(args.clear.split()).lower())).rowcount
        print(f'Removed {count} report(s).')
        return 0 if count else 1
    query = (
        select(func.max(gap.name).label('name'), func.count().label('users'), func.max(gap.animation_slug).label('slug'),
               func.max(gap.notes).label('notes'))
        .group_by(gap.name_key).order_by(func.count().desc(), gap.name_key)
    )
    with engine.connect() as connection:
        rows = connection.execute(query).all()
    for row in rows:
        print(f"\n{row.name} ({row.users} user{'s' if row.users > 1 else ''})")
        if row.slug:
            print(f'  Coach suggested: {row.slug}')
        if row.notes:
            print(f'  Cues: {row.notes}')
    print(f'\n{len(rows)} exercise(s) without an illustration.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
