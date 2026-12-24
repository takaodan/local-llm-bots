import unittest
from unittest.mock import patch

from scripts.benchmark_assistant import Settings, conversation


class ConversationTests(unittest.TestCase):
    @patch("scripts.benchmark_assistant.events")
    def test_uses_actual_answer_and_evicts_oldest_pair(self, events):
        def reply(settings, messages):
            yield "delta", {"content": "回答"}
            yield "delta", {"content": messages[-1]["content"]}
            yield "done", {"reason": "stop"}

        events.side_effect = reply
        rows = list(conversation(Settings("案内", history=2), ["A", "B", "C"]))
        self.assertEqual(rows[-1]["answer"], "回答C")
        self.assertEqual(events.call_args.args[1], [
            {"role": "user", "content": "B"},
            {"role": "assistant", "content": "回答B"},
            {"role": "user", "content": "C"},
        ])

    @patch("scripts.benchmark_assistant.events")
    def test_missing_completion_is_not_a_success(self, events):
        events.return_value = iter([("delta", {"content": "途中"})])
        with self.assertRaisesRegex(ValueError, "完了通知"):
            list(conversation(Settings("案内"), ["A"]))
