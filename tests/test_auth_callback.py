"""Google callback failure handling."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index


class AuthCallbackTests(unittest.TestCase):
    def setUp(self):
        self.context = index.app.app_context()
        self.context.push()
        index.db.drop_all()
        index.db.create_all()
        self.client = index.app.test_client()

    def tearDown(self):
        index.db.session.remove()
        index.db.drop_all()
        self.context.pop()

    def callback(self, **mock):
        with patch.object(index.google, 'authorize_access_token', **mock):
            return self.client.get('/api/auth/google/callback')

    def assert_login_error(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, f'{index.FRONTEND_URL}/login?error=google')
        self.assertEqual(index.User.query.filter(index.User.google_id.isnot(None)).count(), 0)

    def test_cancelled_sign_in_returns_to_login(self):
        self.assert_login_error(self.callback(side_effect=index.OAuthError(error='access_denied')))

    def test_unverified_email_is_not_linked_to_existing_account(self):
        index.db.session.add(index.User(username='Owner', email='owner@example.com'))
        index.db.session.commit()
        info = {'sub': 'attacker', 'email': 'owner@example.com', 'email_verified': False}
        self.assert_login_error(self.callback(return_value={'userinfo': info}))

    def test_sign_in_creates_user_and_limits_name_length(self):
        info = {'sub': 'g1', 'email': 'new@example.com', 'email_verified': True, 'name': 'x' * 100}
        response = self.callback(return_value={'userinfo': info})
        self.assertTrue(response.location.startswith(f'{index.FRONTEND_URL}/auth/callback#'))
        self.assertEqual(len(index.User.query.filter_by(google_id='g1').one().username), 80)


if __name__ == '__main__':
    unittest.main()
