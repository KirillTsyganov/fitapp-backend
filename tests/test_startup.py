"""Startup and lazy coach import regression tests (no production DB required)."""
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index


class StartupTests(unittest.TestCase):
    def test_import_does_not_load_ai_sdk(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
        env = {**os.environ, 'DATABASE_URL': 'sqlite://'}
        result = subprocess.run(
            [sys.executable, '-c',
             "import sys; import api.index; assert 'openai' not in sys.modules; assert 'coach.engine' not in sys.modules"],
            cwd=root, env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_chat_loads_engine_only_after_authentication_and_validation(self):
        client = index.app.test_client()
        class CoachError(Exception):
            pass
        fake = SimpleNamespace(CoachError=CoachError, chat=lambda user_id, data: SimpleNamespace(
            model_dump=lambda **kwargs: {'message': f'{user_id}: {data.message}'}
        ))
        with patch.object(index, '_get_coach_engine', return_value=fake) as get_engine, \
             patch.object(index.usage, 'claim', return_value=None):
            with patch.object(index, '_current_user', return_value=None):
                self.assertEqual(client.post('/api/coach/chat', json={'message': 'Hello'}).status_code, 401)
            with patch.object(index, '_current_user', return_value=SimpleNamespace(id=7)):
                self.assertEqual(client.post('/api/coach/chat', json={'message': ''}).status_code, 422)
                self.assertEqual(get_engine.call_count, 0)
                response = client.post('/api/coach/chat', json={'message': 'Hello'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json['message'], '7: Hello')
                self.assertEqual(get_engine.call_count, 1)

    def test_coach_errors_remain_client_safe(self):
        class CoachError(Exception):
            pass
        def fail(*args):
            raise CoachError('Coach service is unavailable.')
        fake = SimpleNamespace(CoachError=CoachError, chat=fail)
        with patch.object(index, '_current_user', return_value=SimpleNamespace(id=7)), \
             patch.object(index.usage, 'claim', return_value=None), \
             patch.object(index, '_get_coach_engine', return_value=fake):
            response = index.app.test_client().post('/api/coach/chat', json={'message': 'Hello'})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json['error'], 'Coach service is unavailable.')


if __name__ == '__main__':
    unittest.main()
