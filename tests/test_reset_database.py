"""The reset script must keep accounts, drop everything else and do nothing without confirmation."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'api'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
from database import normalize_url
from reset_database import find_database


class ResetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, 'old.db')
        self.sql("CREATE TABLE users (id INTEGER PRIMARY KEY, google_id TEXT, username TEXT, email TEXT, created_at TEXT)",
                 "INSERT INTO users (id, username) VALUES (7, 'Owner')",
                 "CREATE TABLE workout_sessions (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id))",
                 "CREATE TABLE pushup_sets (id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES workout_sessions(id))",
                 "CREATE TABLE flows (id INTEGER PRIMARY KEY, name TEXT)", "INSERT INTO flows VALUES (1, 'Old')")

    def sql(self, *statements):
        connection = sqlite3.connect(self.path)
        rows = [connection.execute(s).fetchall() for s in statements][-1]
        connection.commit()
        connection.close()
        return rows

    def tables(self):
        return {name for (name,) in self.sql("SELECT name FROM sqlite_master WHERE type='table'")}

    def run_script(self, *args, answer=''):
        return subprocess.run([sys.executable, 'scripts/reset_database.py', *args], cwd=ROOT, input=answer, text=True,
                              capture_output=True, env={**os.environ, 'DATABASE_URL': f'sqlite:///{self.path}'}, timeout=30)

    def test_nothing_changes_without_confirmation(self):
        before = self.tables()
        self.assertIn('DELETE flows (1 rows)', self.run_script().stdout)
        self.assertEqual(self.run_script('--delete', answer='yes\n').returncode, 1)
        self.assertEqual(self.tables(), before)

    def test_reset_keeps_accounts_and_creates_current_tables(self):
        result = self.run_script('--delete', answer='reset\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.tables(), {'users', 'flows', 'flow_customizations', 'workout_logs', 'exercise_logs', 'coach_requests',
                                         'coach_conversations', 'coach_messages',
                                         'animation_gaps'})
        self.assertEqual(self.sql('SELECT id, username FROM users'), [(7, 'Owner')])
        self.assertEqual(self.sql('SELECT count(*) FROM flows'), [(0,)])

    def test_finds_the_variables_vercel_provides(self):
        def found(*sources):
            url, name = find_database(sources)
            return (url if isinstance(url, str) else url.render_as_string(hide_password=False)), name
        self.assertEqual(found({'POSTGRES_URL': 'postgres://u:p@h/other', 'DATABASE_URL': 'postgres://u:p@h/db'}),
                         ('postgresql+psycopg2://u:p@h/db', 'DATABASE_URL'))
        self.assertEqual(found({'DATABASE_URL': ''}, {'POSTGRES_URL': 'postgres://u:p@h/db'}),
                         ('postgresql+psycopg2://u:p@h/db', 'POSTGRES_URL'))
        self.assertEqual(found({'PGHOST': 'h', 'PGUSER': 'u', 'PGPASSWORD': 'p@/', 'PGDATABASE': 'db'}),
                         ('postgresql+psycopg2://u:p%40%2F@h/db?sslmode=require', 'PGHOST'))
        self.assertIsNone(find_database([{}, {'PGHOST': 'h'}]))

    def test_url_forms(self):
        expected = 'postgresql+psycopg2://u:p@h/db?sslmode=require'
        for url in ('postgres://u:p@h/db?sslmode=require', 'postgresql://u:p@h/db?sslmode=require&channel_binding=require',
                    'postgresql+psycopg://u:p@h/db?channel_binding=require&sslmode=require', expected):
            self.assertEqual(normalize_url(url), expected)
        self.assertEqual(normalize_url('sqlite://'), 'sqlite://')


if __name__ == '__main__':
    unittest.main()
