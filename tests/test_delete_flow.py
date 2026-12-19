"""Exercise the flow deletion endpoint using an isolated in-memory database."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index


class DeleteFlowTests(unittest.TestCase):
    def setUp(self):
        self.context = index.app.app_context()
        self.context.push()
        index.db.drop_all()
        index.db.create_all()
        self.client = index.app.test_client()
        owner = index.User(username='Owner', email='owner@example.com')
        other = index.User(username='Other', email='other@example.com')
        index.db.session.add_all([owner, other])
        index.db.session.flush()
        flow = index.Flow(user_id=owner.id, name='My flow', target_focus='hips',
                          duration_minutes=20, routine_data={})
        index.db.session.add(flow)
        index.db.session.commit()
        self.flow_id = flow.id
        self.owner_token = index._make_jwt(owner)
        self.other_token = index._make_jwt(other)

    def tearDown(self):
        index.db.session.remove()
        index.db.drop_all()
        self.context.pop()

    @staticmethod
    def headers(token):
        return {'Authorization': f'Bearer {token}'}

    def test_owner_can_delete(self):
        response = self.client.delete(f'/api/coach/flows/{self.flow_id}', headers=self.headers(self.owner_token))
        self.assertEqual(response.status_code, 204)
        self.assertIsNone(index.db.session.get(index.Flow, self.flow_id))
        self.assertEqual(self.client.delete(f'/api/coach/flows/{self.flow_id}', headers=self.headers(self.owner_token)).status_code, 404)

    def test_unauthenticated_or_other_user_cannot_delete(self):
        url = f'/api/coach/flows/{self.flow_id}'
        self.assertEqual(self.client.delete(url).status_code, 401)
        self.assertEqual(self.client.delete(url, headers=self.headers(self.other_token)).status_code, 404)
        self.assertIsNotNone(index.db.session.get(index.Flow, self.flow_id))


if __name__ == '__main__':
    unittest.main()
