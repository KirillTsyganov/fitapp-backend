"""Chat and flow requests get their own instructions, and every example fits the response schema."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from coach import engine, prompts
from schemas import CoachChatRequest, CoachWorkoutResponse, CreateFlowRequest


class ChatModeTests(unittest.TestCase):
    def capture(self, call, req):
        with patch.object(engine.memory, 'get_user_snapshot'), \
             patch.object(engine, '_build_context_message', return_value='context'), \
             patch.object(engine, '_client'), \
             patch.object(engine.rules, 'validate_workout', return_value=[]), \
             patch.object(engine.rules, 'validate_flow', return_value=[]), \
             patch.object(engine, '_parse', return_value=prompts._EXAMPLE.model_copy()) as parse:
            call(1, req)
        return [m['content'] for m in parse.call_args.args[1]]

    def test_each_mode_uses_only_its_own_instructions(self):
        chat = self.capture(engine.chat, CoachChatRequest(message='Hi'))
        flow = self.capture(engine.generate_flow, CreateFlowRequest(target_focus='hips'))
        self.assertIn(prompts.CHAT_MODE_INSTRUCTIONS, chat)
        self.assertNotIn(prompts.FLOW_MODE_INSTRUCTIONS, chat)
        self.assertIn(prompts.FLOW_MODE_INSTRUCTIONS, flow)
        self.assertNotIn(prompts.CHAT_MODE_INSTRUCTIONS, flow)

    def test_chat_examples_link_a_routine_except_when_off_topic(self):
        replies = [CoachWorkoutResponse.model_validate_json(m['content'])
                   for m in prompts.CHAT_FEW_SHOT_MESSAGES if m['role'] == 'assistant']
        self.assertEqual([bool(r.target_focus) for r in replies], [True, True, True, False, True])
        self.assertTrue(any(r.quick_replies for r in replies))
        self.assertTrue(all(r.blocks is None and not r.diagnostic_needed for r in replies))


if __name__ == '__main__':
    unittest.main()
