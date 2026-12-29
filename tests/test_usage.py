"""AI usage caps."""
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index
import usage
from models import CoachRequest, db


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.context = index.app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        users = [index.User(username=n, email=f'{n}@example.com') for n in ('one', 'two')]
        db.session.add_all(users)
        db.session.commit()
        self.user_id, self.other_id = (u.id for u in users)
        self.headers = {'Authorization': f'Bearer {index._make_jwt(users[0])}'}
        for name, value in {'USER_PER_MINUTE': 2, 'USER_PER_DAY': 4, 'TOTAL_PER_DAY': 6}.items():
            patcher = patch.object(usage, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def add(self, user_id, count, **ago):
        db.session.add_all([CoachRequest(user_id=user_id, created_at=datetime.utcnow() - timedelta(**ago))
                            for _ in range(count)])
        db.session.commit()

    def test_burst_limit_applies_per_user_and_rejections_are_not_counted(self):
        self.assertIsNone(usage.claim(self.user_id))
        self.assertIsNone(usage.claim(self.user_id))
        limit = usage.claim(self.user_id)
        self.assertTrue(0 < limit.retry_after_seconds <= 60)
        self.assertEqual(CoachRequest.query.count(), 2)
        self.assertIsNone(usage.claim(self.other_id))

    def test_daily_limit_reports_when_the_oldest_request_expires(self):
        self.add(self.user_id, 4, hours=21)
        limit = usage.claim(self.user_id)
        self.assertIn('about 3 hours', limit.message)
        self.assertAlmostEqual(limit.retry_after_seconds, 3 * 3600, delta=5)

    def test_total_limit_covers_all_users(self):
        self.add(self.other_id, 6, hours=1)
        self.assertIn('fully booked', usage.claim(self.user_id).message)

    def test_old_requests_expire_and_are_deleted(self):
        self.add(self.user_id, 4, hours=25)
        self.assertIsNone(usage.claim(self.user_id))
        self.assertEqual(CoachRequest.query.count(), 1)

    def test_both_ai_endpoints_return_429_without_calling_the_engine(self):
        self.add(self.user_id, 4, hours=1)
        with patch.object(index, '_get_coach_engine') as get_engine:
            for path, body in (('chat', {'message': 'Hi'}), ('flow', {'target_focus': 'hips'})):
                response = index.app.test_client().post(f'/api/coach/{path}', json=body, headers=self.headers)
                self.assertEqual(response.status_code, 429)
                self.assertIn('coach limit', response.json['error'])
                self.assertEqual(response.headers['Retry-After'], str(response.json['retry_after_seconds']))
            get_engine.assert_not_called()

    def test_invalid_requests_are_not_counted(self):
        response = index.app.test_client().post('/api/coach/chat', json={'message': ''}, headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(CoachRequest.query.count(), 0)


if __name__ == '__main__':
    unittest.main()
