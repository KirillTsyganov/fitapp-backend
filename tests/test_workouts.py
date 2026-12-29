"""The link from a routine to body balance: logging workouts, summarizing them and saving chat routines."""
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index
from body_areas import infer_areas
from coach import memory, prompts, rules
from models import CoachRequest, ExerciseLog, Flow, FlowCustomization, WorkoutLog, db


def exercise(name, sets, areas=None, **extra):
    return {'name': name, 'modality': 'calisthenics', 'target_pattern': 'x', 'sets': sets, 'reps_or_duration': '10 reps',
            'allocated_seconds': 40, 'rest_seconds': 20, 'rpe': 6, 'primary_areas': areas, 'secondary_areas': [], **extra}


class WorkoutTests(unittest.TestCase):
    def setUp(self):
        self.context = index.app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        self.client = index.app.test_client()
        users = [index.User(username=n, email=f'{n}@example.com') for n in ('owner', 'other')]
        db.session.add_all(users)
        db.session.flush()
        self.user_id = users[0].id
        flow = Flow(user_id=self.user_id, name='Legs', target_focus='legs', duration_minutes=10, routine_data={
            'flow_name': 'Legs', 'estimated_total_minutes': 10, 'target_focus': 'legs', 'message': 'm',
            'diagnostic_needed': False, 'blocks': [
                {'block_name': 'Primary Skill / Strength', 'exercises': [
                    exercise('Squat', 3, ['quads', 'glutes'], secondary_areas=['core']),
                    exercise('Bodyweight Row', 2),  # saved before exercises had areas
                ]}]})
        db.session.add(flow)
        db.session.commit()
        self.flow_id = flow.id
        self.owner, self.other = ({'Authorization': f'Bearer {index._make_jwt(u)}'} for u in users)
        self.payload = {'client_id': 'workout-0001', 'flow_id': flow.id, 'elapsed_seconds': 300,
                        'sets_completed': {'0:0': 3, '0:1': 2}}

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def post(self, headers=None, **changes):
        return self.client.post('/api/workouts', json={**self.payload, **changes}, headers=headers or self.owner)

    def test_records_time_sets_and_areas_once(self):
        response = self.post()
        self.assertEqual(response.status_code, 201, response.json)
        self.assertTrue(response.json['completed'])
        self.assertEqual(response.json['areas'], ['glutes', 'quads', 'upper_back'])
        self.assertEqual(self.post().status_code, 200)
        log = WorkoutLog.query.one()
        self.assertEqual((log.elapsed_seconds, log.exercises[0].active_seconds), (300, 120))
        self.assertEqual(log.exercises[0].secondary_areas, ['core'])

    def test_partial_workout_records_only_what_was_done(self):
        response = self.post(sets_completed={'0:0': 1})
        self.assertFalse(response.json['completed'])
        self.assertEqual([(e.name, e.sets_completed) for e in ExerciseLog.query], [('Squat', 1)])

    def test_uses_saved_edits_and_caps_sets(self):
        db.session.add(FlowCustomization(flow_id=self.flow_id, version=1, data={
            'blocks': [['0:1', '0:0']], 'edits': {'0:0': {'sets': 5}}}))
        db.session.commit()
        self.post(sets_completed={'0:0': 50, '0:1': 2})
        self.assertEqual([(e.name, e.sets_completed) for e in WorkoutLog.query.one().exercises],
                         [('Bodyweight Row', 2), ('Squat', 5)])

    def test_rejects_other_users_empty_and_invalid_workouts(self):
        self.assertEqual(self.client.post('/api/workouts', json=self.payload).status_code, 401)
        self.assertEqual(self.post(self.other).status_code, 404)
        self.assertEqual(self.post(sets_completed={}).status_code, 422)
        self.assertEqual(self.post(elapsed_seconds=0).status_code, 422)
        self.assertEqual(WorkoutLog.query.count(), 0)

    def test_history_survives_deleting_the_flow(self):
        self.post()
        self.assertEqual(self.client.delete(f'/api/coach/flows/{self.flow_id}', headers=self.owner).status_code, 204)
        log = WorkoutLog.query.one()
        self.assertIsNone(log.flow_id)
        self.assertEqual(len(log.exercises), 2)

    def test_coach_context_shows_time_and_neglected_areas(self):
        for i in range(3):
            self.post(client_id=f'workout-{i:04}', elapsed_seconds=600 + 60 * i, sets_completed={'0:0': 3})
        first = WorkoutLog.query.first()
        first.performed_at = datetime.utcnow() - timedelta(days=10)
        db.session.commit()
        snapshot = memory.get_user_snapshot(self.user_id)
        self.assertEqual((snapshot.workouts_7d, snapshot.workouts_28d, snapshot.typical_minutes), (2, 3, 11))
        self.assertEqual((snapshot.areas['quads'].sets_7d, snapshot.areas['quads'].sets_28d), (6, 9))
        self.assertEqual(snapshot.areas['core'].sets_28d, 4.5)
        self.assertIn('chest', snapshot.low_attention)
        self.assertNotIn('quads', snapshot.low_attention)
        context = memory.format_context(snapshot)
        self.assertIn('Usual session length: about 11 min', context)
        self.assertRegex(context, r'little attention: .*upper back')
        self.assertEqual(memory.get_user_snapshot(self.user_id + 1).workouts_28d, 0)

    def test_balance_is_not_judged_from_little_history(self):
        self.post()
        snapshot = memory.get_user_snapshot(self.user_id)
        self.assertEqual(snapshot.low_attention, [])
        self.assertIn('Too few workouts', memory.format_context(snapshot))

    def test_recent_hard_work_becomes_a_constraint_but_mobility_does_not(self):
        log = WorkoutLog(user_id=self.user_id, client_id='a' * 8, name='x', completed=True, planned_seconds=1,
                         elapsed_seconds=600, performed_at=datetime.utcnow() - timedelta(hours=20))
        log.exercises = [ExerciseLog(position=i, name='x', modality=modality, primary_areas=[area], secondary_areas=[],
                                     sets_planned=10, sets_completed=10, active_seconds=400)
                         for i, (modality, area) in enumerate([('weights', 'quads'), ('yoga', 'hips')])]
        db.session.add(log)
        db.session.commit()
        constraints = ' '.join(rules.pre_generation_constraints(memory.get_user_snapshot(self.user_id)))
        self.assertIn('quads: trained hard', constraints)
        self.assertNotIn('hips', constraints)

    def activity(self, headers=None, **changes):
        body = {'client_id': 'activity-01', 'name': 'Running', 'modality': 'cardio', 'minutes': 40,
                'primary_areas': ['quads', 'calves'], 'secondary_areas': ['glutes', 'quads']}
        return self.client.post('/api/activities', json={**body, **changes}, headers=headers or self.owner)

    def test_outside_training_counts_towards_balance(self):
        when = (datetime.utcnow() - timedelta(days=3)).isoformat() + 'Z'
        self.assertEqual(self.activity(performed_at=when).status_code, 201)
        self.assertEqual(self.activity().status_code, 200)  # a retry
        log = WorkoutLog.query.one()
        self.assertIsNone(log.flow_id)
        self.assertEqual((datetime.utcnow() - log.performed_at).days, 3)
        body = self.client.get('/api/body', headers=self.owner).json
        areas = {a['area']: a for a in body['areas']}
        self.assertEqual((body['workouts_7d'], body['minutes_28d'], body['kind_minutes_28d']), (1, 40, {'cardio': 40}))
        self.assertEqual((areas['calves']['sets_7d'], areas['calves']['days_since'], areas['glutes']['sets_7d']), (8, 3, 4))
        self.assertEqual(areas['calves']['fatigue'], 'low')
        self.assertFalse(body['balance_known'])
        self.assertEqual(self.client.get('/api/body', headers=self.other).json['recent'], [])

    def test_invalid_activities_are_rejected(self):
        future = (datetime.utcnow() + timedelta(days=2)).isoformat() + 'Z'
        for changes in ({'minutes': 0}, {'primary_areas': []}, {'primary_areas': ['tail']}, {'name': '  '},
                        {'performed_at': future}, {'performed_at': '2026-01-01T10:00:00'}, {'modality': 'chess'}):
            self.assertEqual(self.activity(**changes).status_code, 422, changes)
        self.assertEqual(self.client.post('/api/activities', json={}).status_code, 401)
        self.assertEqual(self.client.get('/api/body').status_code, 401)
        self.assertEqual(WorkoutLog.query.count(), 0)

    def test_only_the_owner_can_delete_an_entry(self):
        workout_id = self.activity().json['id']
        url = f'/api/workouts/{workout_id}'
        self.assertEqual(self.client.delete(url, headers=self.other).status_code, 404)
        self.assertEqual(self.client.delete(url, headers=self.owner).status_code, 204)
        self.assertEqual((WorkoutLog.query.count(), ExerciseLog.query.count()), (0, 0))

    def test_a_single_exercise_can_be_saved_and_tracked(self):
        item = exercise('Pull-Up', 3, ['upper_back'], rpe=None)
        response = self.save({'flow_name': 'Pull-Up', 'target_focus': 'Upper back', 'estimated_total_minutes': 0, 'message': '',
                              'diagnostic_needed': False, 'blocks': [{'block_name': 'Primary Skill / Strength',
                                                                     'structure': 'linear', 'exercises': [item]}]})
        self.assertEqual(response.status_code, 201, response.json)
        logged = self.post(flow_id=response.json['id'], sets_completed={'0:0': 3})
        self.assertEqual(logged.json['areas'], ['upper_back'])

    def save(self, routine, headers=None):
        return self.client.post('/api/coach/flows', json={'routine': routine}, headers=headers or self.owner)

    def test_chat_routine_is_saved_unchanged_without_using_ai(self):
        routine = prompts._EXAMPLE.model_dump(mode='json')
        with patch.object(index, '_get_coach_engine') as engine:
            response = self.save({**routine, 'estimated_total_minutes': 5})
            engine.assert_not_called()
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json['routine_data']['blocks'], routine['blocks'])
        self.assertEqual(response.json['duration_minutes'], 20)
        self.assertEqual(CoachRequest.query.count(), 0)

    def test_unusable_routines_are_not_saved(self):
        routine = prompts._EXAMPLE.model_dump(mode='json')
        self.assertEqual(self.save({**routine, 'blocks': None}).status_code, 422)
        self.assertEqual(self.save({**routine, 'flow_name': ' '}).status_code, 422)
        routine['blocks'][0]['exercises'][0]['sets'] = 100000
        self.assertEqual(self.save(routine).status_code, 422)
        self.assertEqual(self.client.post('/api/coach/flows', json={'routine': routine}).status_code, 401)
        self.assertEqual(Flow.query.count(), 1)


class InferenceTests(unittest.TestCase):
    def test_common_movements(self):
        cases = {'Goblet Squat': 'quads', 'Push-Up': 'chest', 'Romanian Deadlift': 'hamstrings', 'Dead Bug': 'core',
                 'Hamstring Walkout': 'hamstrings', 'Glute Bridge': 'glutes', 'Prone Swimmer': 'upper_back',
                 'Overhead Press': 'shoulders', 'Quadruped Hip CAR': 'hips', 'Calf Raise': 'calves',
                 'Biceps Curl': 'arms', 'Single-Arm Row': 'upper_back', 'Pike Push-Up': 'shoulders'}
        for name, area in cases.items():
            self.assertEqual(infer_areas(name)[0][0], area, name)
        self.assertEqual(infer_areas('Mystery', 'hip_hinge')[0][0], 'hamstrings')
        self.assertEqual(infer_areas('Mystery', 'unknown'), ([], []))


class SchemaTests(unittest.TestCase):
    def test_response_schema_is_accepted_by_the_openai_sdk(self):
        from openai.lib._parsing._completions import type_to_response_format_param
        schema = type_to_response_format_param(prompts.CoachWorkoutResponse)
        text = str(schema)
        self.assertIn('upper_back', text)
        self.assertNotIn("'default'", text)


if __name__ == '__main__':
    unittest.main()
