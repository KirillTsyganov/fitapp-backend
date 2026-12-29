"""Coach attempts must fit inside the serverless function limit."""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from coach import engine


class EngineBudgetTests(unittest.TestCase):
    def run_attempts(self, seconds_per_attempt):
        clock = [0.0]
        timeouts = []

        def parse(client, messages, timeout):
            timeouts.append(timeout)
            clock[0] += seconds_per_attempt
            return MagicMock(model_dump_json=lambda: '{}')

        with patch.object(engine, '_parse', side_effect=parse), \
             patch.object(engine, '_client'), \
             patch.object(engine.memory, 'get_user_snapshot'), \
             patch.object(engine, '_build_context_message', return_value=''), \
             patch.object(engine, 'OPENAI_TIMEOUT_SECONDS', 35), \
             patch.object(engine, 'OPENAI_TOTAL_BUDGET_SECONDS', 52), \
             patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]):
            with self.assertRaises(engine.CoachError):
                engine._generate(1, 'hi', None, None, None, validate=lambda r: ['bad'])
        return timeouts

    def test_corrective_attempt_is_shortened_to_the_remaining_budget(self):
        self.assertEqual(self.run_attempts(30), [35, 22])

    def test_corrective_attempt_is_skipped_when_no_time_remains(self):
        with patch.object(engine, 'MIN_ATTEMPT_SECONDS', 20):
            self.assertEqual(self.run_attempts(34), [35])


if __name__ == '__main__':
    unittest.main()
