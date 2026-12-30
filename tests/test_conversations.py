"""Stored coach conversations, using an isolated in-memory database and a fake coach."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'api')))
with patch.dict(os.environ, {'DATABASE_URL': 'sqlite://', 'JWT_SECRET_KEY': 'test-only-secret-at-least-32-bytes-long'}):
    import index
from coach import engine, prompts
from models import ChatMessage, Conversation, Flow, db
from schemas import CoachReply


def talk(message, **fields):
    return CoachReply(flow_name='', estimated_total_minutes=0, target_focus='', message=message,
                      diagnostic_needed=False, **fields)


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.context = index.app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        users = [index.User(username=n, email=f'{n}@example.com') for n in ('one', 'two')]
        db.session.add_all(users)
        db.session.commit()
        self.headers, self.other = ({'Authorization': f'Bearer {index._make_jwt(u)}'} for u in users)
        self.client = index.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def say(self, text, reply, conversation_id=None, headers=None):
        body = {'message': text, **({'conversation_id': conversation_id} if conversation_id else {})}
        with patch.object(engine, '_client'), patch.object(engine, '_parse', side_effect=[reply]) as parse:
            response = self.client.post('/api/coach/chat', json=body, headers=headers or self.headers)
        self.sent = parse.call_args.args[1] if parse.called else None
        return response

    def create_flow(self):
        first = self.say('Hamstrings, 20 min', talk('1. Hinge. Okay?', proposed_exercises=['Hinge'], conversation_title='Hamstrings'))
        chat_id = first.json['conversation']['id']
        self.assertIsNone(first.json['message']['flow'])
        return chat_id, self.say('Yes', prompts._EXAMPLE.model_copy(deep=True), chat_id)

    def test_confirming_the_list_creates_the_flow_in_the_same_chat(self):
        chat_id, created = self.create_flow()
        flow = created.json['message']['flow']
        self.assertEqual((created.json['conversation']['id'], flow['duration_minutes']), (chat_id, 20))
        self.assertNotIn('proposed_exercises', Flow.query.one().routine_data)
        chat = self.client.get(f'/api/coach/conversations/{chat_id}', headers=self.headers).json
        self.assertEqual(chat['title'], 'Hamstrings')
        self.assertEqual([m['role'] for m in chat['messages']], ['user', 'assistant', 'user', 'assistant'])
        self.assertEqual(chat['messages'][3]['flow']['id'], flow['id'])

    def test_a_later_change_needs_a_new_list_and_makes_a_second_flow(self):
        chat_id, _ = self.create_flow()
        with patch.object(engine, 'MAX_ATTEMPTS', 1):
            self.assertEqual(self.say('Thanks', prompts._EXAMPLE.model_copy(deep=True), chat_id).status_code, 502)
        self.say('Swap the hinge', talk('1. Bridge. Okay?', proposed_exercises=['Bridge']), chat_id)
        self.assertIn('Romanian Deadlift 3 x 8 reps', self.sent[-2]['content'])  # the coach still knows the original
        self.say('Yes', prompts._EXAMPLE.model_copy(deep=True), chat_id)
        self.assertEqual(Flow.query.count(), 2)

    def test_deleting_a_flow_keeps_the_chat_and_deleting_a_chat_keeps_the_flow(self):
        chat_id, created = self.create_flow()
        _, second = self.create_flow()
        flow_id = created.json['message']['flow']['id']
        self.assertEqual(self.client.delete(f'/api/coach/flows/{flow_id}', headers=self.headers).status_code, 204)
        chat = self.client.get(f'/api/coach/conversations/{chat_id}', headers=self.headers).json
        self.assertIsNone(chat['messages'][3]['flow'])
        other_id = second.json['conversation']['id']
        self.assertEqual(self.client.delete(f'/api/coach/conversations/{other_id}', headers=self.headers).status_code, 204)
        self.assertEqual((Flow.query.count(), Conversation.query.count(), ChatMessage.query.count()), (1, 1, 4))

    def test_a_failed_reply_stores_nothing(self):
        self.assertEqual(self.say('Hi', engine.CoachError('Coach service is unavailable.')).status_code, 502)
        self.assertEqual(Conversation.query.count(), 0)

    def test_chats_are_private_and_listed_newest_first(self):
        first = self.say('Hi', talk('Hello!')).json['conversation']
        second = self.say('Hips', talk('Sure', conversation_title='Hips')).json['conversation']
        self.assertEqual(first['title'], 'Hi')  # falls back to the first message
        self.say('Still there?', talk('Yes!'), first['id'])
        listed = self.client.get('/api/coach/conversations', headers=self.headers).json
        self.assertEqual([c['id'] for c in listed], [first['id'], second['id']])

        url = f"/api/coach/conversations/{first['id']}"
        self.assertEqual(self.client.get('/api/coach/conversations', headers=self.other).json, [])
        self.assertEqual(self.client.get(url, headers=self.other).status_code, 404)
        self.assertEqual(self.client.delete(url, headers=self.other).status_code, 404)
        self.assertEqual(self.say('Hi', talk('x'), first['id'], self.other).status_code, 404)
        self.assertIsNone(self.sent)
        for method, path in (('get', url), ('delete', url), ('get', '/api/coach/conversations')):
            self.assertEqual(getattr(self.client, method)(path).status_code, 401)


if __name__ == '__main__':
    unittest.main()
