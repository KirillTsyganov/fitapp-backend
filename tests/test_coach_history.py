"""What the coach is sent, and when it may create a flow."""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from coach import engine, memory, prompts, rules  # noqa: E402
from schemas import CoachReply  # noqa: E402

TALK = CoachReply(flow_name='', estimated_total_minutes=0, target_focus='', message='How long do you have?',
                  diagnostic_needed=False)
LISTED = TALK.model_copy(update={'message': '1. Cat-Cow\n2. Squat\nOkay?', 'proposed_exercises': ['Cat-Cow', 'Squat']})


class CoachReplyTests(unittest.TestCase):
    def test_a_flow_is_created_only_after_exercises_were_listed(self):
        self.assertEqual(rules.validate_reply(prompts._EXAMPLE, may_create=True), [])
        self.assertIn('Do not create a flow yet', rules.validate_reply(prompts._EXAMPLE, may_create=False)[0])

    def test_proposed_exercises_must_be_visible_to_the_user(self):
        self.assertEqual(rules.validate_reply(LISTED, may_create=False), [])
        hidden = LISTED.model_copy(update={'message': 'Okay?'})
        self.assertIn('Cat-Cow, Squat', rules.validate_reply(hidden, may_create=False)[0])

    def test_examples_follow_the_rules(self):
        may_create = False
        for turn in prompts.FEW_SHOT_MESSAGES:
            if turn['role'] == 'assistant':
                reply = CoachReply.model_validate(json.loads(turn['content']))
                self.assertEqual(rules.validate_reply(reply, may_create), [])
                may_create = bool(reply.proposed_exercises) or (may_create and not reply.blocks)

    def test_previous_turns_come_before_the_new_message_and_an_early_flow_is_sent_back(self):
        history = [{'role': 'user', 'content': 'Legs'}, {'role': 'assistant', 'content': 'How long?'}]
        with patch.object(engine.memory, 'get_user_snapshot', return_value=memory.UserSnapshot()), \
             patch.object(engine, '_client'), \
             patch.object(engine, '_parse', side_effect=[prompts._EXAMPLE.model_copy(deep=True), LISTED]) as parse:
            reply = engine.chat(1, '20 minutes', history)
        self.assertIs(reply, LISTED)
        self.assertEqual(parse.call_args_list[0].args[1][-3:], [*history, {'role': 'user', 'content': '20 minutes'}])
        self.assertIn('Do not create a flow yet', parse.call_args_list[1].args[1][-1]['content'])

    def test_context_mentions_a_long_break_only_when_there_was_one(self):
        now = datetime.utcnow()
        old = engine._build_context_message(memory.UserSnapshot(), 'Hips', now - timedelta(days=12))
        self.assertIn('after 12 days', old)
        self.assertNotIn('returning', engine._build_context_message(memory.UserSnapshot(), 'Hips', now))

    def test_generated_flows_are_not_presented_as_completed(self):
        context = memory.format_context(memory.UserSnapshot())
        self.assertIn('not necessarily performed', context)
        self.assertIn('Recently generated flows', context)


if __name__ == '__main__':
    unittest.main()
