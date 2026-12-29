"""Flow customization API: original data, permissions, validation and concurrency."""
import copy
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index


def exercise(name):
    return {'name': name, 'modality': 'mobility', 'target_pattern': 'mobility',
            'sets': 2, 'reps_or_duration': '10 reps', 'allocated_seconds': 30,
            'primary_areas': ['hips'], 'secondary_areas': []}


class FlowCustomizationTests(unittest.TestCase):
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
        self.original = {
            'flow_name': 'Flow', 'estimated_total_minutes': 10, 'target_focus': 'hips',
            'message': 'Hello', 'diagnostic_needed': False,
            'blocks': [
                {'block_name': 'Prep / Dynamic Flow', 'structure': 'linear', 'exercises': [exercise('A')]},
                {'block_name': 'Primary Skill / Strength', 'structure': 'circuit', 'exercises': [exercise('B'), exercise('C')]},
            ],
        }
        flow = index.Flow(user_id=owner.id, name='Flow', target_focus='hips', duration_minutes=10,
                          routine_data=copy.deepcopy(self.original))
        index.db.session.add(flow)
        index.db.session.commit()
        self.flow_id = flow.id
        self.url = f'/api/coach/flows/{flow.id}/customization'
        self.owner = {'Authorization': f'Bearer {index._make_jwt(owner)}'}
        self.other = {'Authorization': f'Bearer {index._make_jwt(other)}'}
        self.payload = {'version': 0, 'blocks': [['1:0'], ['0:0', '1:1']],
                        'edits': {'0:0': {'sets': 3, 'reps_or_duration': '12 reps', 'allocated_seconds': 45}}}

    def tearDown(self):
        index.db.session.remove()
        index.db.drop_all()
        self.context.pop()

    def test_new_customization_table_can_be_added_without_changing_existing_flow(self):
        index.FlowCustomization.__table__.drop(index.db.engine)
        index.db.create_all()
        index.db.session.expire_all()
        stored = index.db.session.get(index.Flow, self.flow_id)
        self.assertEqual(stored.routine_data, self.original)
        self.assertIsNone(stored.customization)

    def test_saves_changes_without_changing_original_and_checks_version(self):
        response = self.client.put(self.url, json=self.payload, headers=self.owner)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['customization_version'], 1)
        self.assertEqual(response.json['customization']['blocks'], self.payload['blocks'])
        self.assertEqual(response.json['customization']['edits']['0:0']['sets'], 3)
        self.assertEqual(index.db.session.get(index.Flow, self.flow_id).routine_data, self.original)
        self.assertEqual(self.client.put(self.url, json=self.payload, headers=self.owner).status_code, 409)
        self.payload['version'] = 1
        self.payload['edits']['0:0']['sets'] = 4
        self.assertEqual(self.client.put(self.url, json=self.payload, headers=self.owner).json['customization_version'], 2)
        self.payload['version'] = 1
        self.assertEqual(self.client.put(self.url, json=self.payload, headers=self.owner).status_code, 409)
        self.assertEqual(index.db.session.get(index.FlowCustomization, self.flow_id).version, 2)

    def test_partial_overrides_remain_partial_in_list_response(self):
        payload = {'version': 0, 'blocks': [['0:0'], ['1:0', '1:1']], 'edits': {'0:0': {'sets': 3}}}
        self.assertEqual(self.client.put(self.url, json=payload, headers=self.owner).status_code, 200)
        response = self.client.get('/api/coach/flows', headers=self.owner)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json[0]['customization']['edits']['0:0'], {'sets': 3})
        self.assertEqual(response.json[0]['routine_data']['blocks'][0]['exercises'][0]['sets'], 2)

    def test_only_owner_can_update(self):
        self.assertEqual(self.client.put(self.url, json=self.payload).status_code, 401)
        self.assertEqual(self.client.put(self.url, json=self.payload, headers=self.other).status_code, 404)
        self.assertIsNone(index.db.session.get(index.FlowCustomization, self.flow_id))

    def test_rejects_bad_order_invalid_edits_and_unexpected_fields(self):
        for blocks in [[['0:0'], ['0:0', '1:1']], [['0:0', '1:0'], ['1:1']], [['0:0'], ['1:0', '99:99']]]:
            self.assertEqual(self.client.put(self.url, json={**self.payload, 'blocks': blocks}, headers=self.owner).status_code, 422)
        for edits in [{'99:99': {'sets': 3}}, {'0:0': {'sets': 0}}, {'0:0': {'allocated_seconds': -1}},
                      {'0:0': {'reps_or_duration': 'many'}}, {'0:0': {'reps_or_duration': '0 reps'}},
                      {'0:0': {'reps_or_duration': '501 reps'}}, {'0:0': {'name': 'Changed'}}]:
            self.assertEqual(self.client.put(self.url, json={**self.payload, 'edits': edits}, headers=self.owner).status_code, 422)
        self.assertIsNone(index.db.session.get(index.FlowCustomization, self.flow_id))

    def test_delete_removes_customization(self):
        self.assertEqual(self.client.put(self.url, json=self.payload, headers=self.owner).status_code, 200)
        self.assertEqual(self.client.delete(f'/api/coach/flows/{self.flow_id}', headers=self.owner).status_code, 204)
        self.assertIsNone(index.db.session.get(index.FlowCustomization, self.flow_id))


if __name__ == '__main__':
    unittest.main()
