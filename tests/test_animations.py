"""The coach may only name illustrations that exist, and missing ones are collected for later."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'api'))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index
from animations import ANIMATION_SLUGS
from coach import prompts
from models import AnimationGap, Flow, db
from schemas import CoachWorkoutResponse, ExerciseItem
from sqlalchemy import create_engine

LIBRARY = os.path.join(ROOT, '..', 'fitapp-frontend', 'src', 'assets', 'poses', 'poseLibrary.json')


class SlugTests(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(LIBRARY), 'needs the frontend repository next to this one')
    def test_slugs_match_the_frontend_library(self):
        with open(LIBRARY) as file:
            drawn = {slug for slug, entry in json.load(file).items() if 'alias_of' not in entry}
        self.assertEqual(set(ANIMATION_SLUGS), drawn)

    def test_the_model_is_limited_to_existing_slugs(self):
        from openai.lib._parsing._completions import type_to_response_format_param
        schema = type_to_response_format_param(CoachWorkoutResponse)['json_schema']['schema']
        field = schema['$defs']['ExerciseItem']['properties']['animation_slug']
        self.assertEqual(field['anyOf'][0]['enum'], list(ANIMATION_SLUGS))
        for slug in ANIMATION_SLUGS:
            self.assertIn(slug, prompts.SYSTEM_PROMPT)

    def test_an_unknown_slug_in_a_stored_routine_becomes_none(self):
        item = prompts._EXAMPLE.blocks[1].exercises[0].model_dump()
        self.assertEqual(ExerciseItem.model_validate(item).animation_slug, 'hip_hinge')
        for slug in ('standing_person', 3, [], None):
            self.assertIsNone(ExerciseItem.model_validate({**item, 'animation_slug': slug}).animation_slug)


class GapTests(unittest.TestCase):
    def setUp(self):
        self.context = index.app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        users = [index.User(username=n, email=f'{n}@example.com') for n in ('owner', 'other')]
        db.session.add_all(users)
        db.session.flush()
        flow = Flow(user_id=users[0].id, name='x', target_focus='x', duration_minutes=20,
                    routine_data=prompts._EXAMPLE.model_dump(mode='json'))
        db.session.add(flow)
        db.session.commit()
        self.flow_id = flow.id
        self.owner, self.other = ({'Authorization': f'Bearer {index._make_jwt(u)}'} for u in users)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def report(self, headers=None, **changes):
        return index.app.test_client().post(
            '/api/animation-gaps', json={'flow_id': self.flow_id, 'exercises': ['0:0', '9:9'], **changes}, headers=headers)

    def test_stores_each_exercise_once_from_the_saved_flow(self):
        self.assertEqual(self.report(self.owner).status_code, 204)
        self.assertEqual(self.report(self.owner).status_code, 204)
        gap = AnimationGap.query.one()
        self.assertEqual(gap.name, 'Active Straight-Leg Raise')
        self.assertIn('Lie flat on your back', gap.notes)

    def test_rejects_strangers_and_invalid_reports(self):
        self.assertEqual(self.report().status_code, 401)
        self.assertEqual(self.report(self.other).status_code, 404)
        self.assertEqual(self.report(self.owner, exercises=[]).status_code, 422)
        self.assertEqual(self.report(self.owner, exercises=['a']).status_code, 422)
        self.assertEqual(AnimationGap.query.count(), 0)


class ScriptTests(unittest.TestCase):
    def test_lists_the_most_needed_first_and_clears(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        url = f"sqlite:///{os.path.join(folder.name, 'gaps.db')}"

        def run(*args):
            return subprocess.run([sys.executable, 'scripts/missing_animations.py', *args], cwd=ROOT, text=True,
                                  capture_output=True, env={**os.environ, 'DATABASE_URL': url}, timeout=30)
        self.assertIn('No reports yet', run().stdout)
        engine = create_engine(url)
        db.metadata.create_all(engine)
        with engine.begin() as connection:
            for user, name in ((1, 'Bird Dog'), (1, 'Wall Sit'), (2, 'Wall Sit')):
                connection.execute(AnimationGap.__table__.insert().values(user_id=user, name=name, name_key=name.lower()))
        output = run().stdout
        self.assertLess(output.index('Wall Sit (2 users)'), output.index('Bird Dog (1 user)'))
        self.assertEqual(run('--clear', 'wall  sit').returncode, 0)
        self.assertNotIn('Wall Sit', run().stdout)


if __name__ == '__main__':
    unittest.main()
