"""Local defaults must never apply to a real deployment."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
POSTGRES = 'postgresql://u:p@127.0.0.1:1/none'
SECRETS = {'JWT_SECRET_KEY': 'a' * 40, 'SECRET_KEY': 'b' * 40}
HAS_DEV_LOGIN = "import api.index as i; print('/api/auth/dev' in [r.rule for r in i.app.url_map.iter_rules()])"


class LocalModeTests(unittest.TestCase):
    def run_app(self, code='import api.index', **env):
        # Blank rather than absent, so a developer's .env files cannot fill the values in.
        blank = dict.fromkeys(('DATABASE_URL', 'JWT_SECRET_KEY', 'SECRET_KEY', 'VERCEL', 'DEV_LOGIN'), '')
        return subprocess.run([sys.executable, '-c', code], cwd=ROOT, env={**os.environ, **blank, **env},
                              capture_output=True, text=True, timeout=30)

    def test_local_sqlite_needs_no_secrets(self):
        result = self.run_app(DATABASE_URL='sqlite://')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('DB init error', result.stderr)

    def test_missing_secrets_stop_a_real_deployment(self):
        for env in ({'DATABASE_URL': POSTGRES}, {'VERCEL': '1'},
                    {'DATABASE_URL': POSTGRES, 'JWT_SECRET_KEY': 'a' * 40}):
            result = self.run_app(**env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('must be set', result.stderr)

    def test_dev_login_exists_only_locally_and_when_enabled(self):
        cases = [
            ({'DATABASE_URL': 'sqlite://', 'DEV_LOGIN': '1'}, 'True'),
            ({'DATABASE_URL': 'sqlite://'}, 'False'),
            ({'DATABASE_URL': POSTGRES, 'DEV_LOGIN': '1', **SECRETS}, 'False'),
            ({'DATABASE_URL': 'sqlite://', 'VERCEL': '1', 'DEV_LOGIN': '1', **SECRETS}, 'False'),
        ]
        for env, expected in cases:
            result = self.run_app(HAS_DEV_LOGIN, **env)
            self.assertEqual(result.stdout.strip(), expected, result.stderr)


if __name__ == '__main__':
    unittest.main()
