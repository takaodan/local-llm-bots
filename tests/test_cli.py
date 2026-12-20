import argparse
import contextlib
import io
import unittest
from unittest.mock import patch

from local_llm_bots.cli.chat import answer, main


class CliTests(unittest.TestCase):
    def setUp(self):
        self.args = argparse.Namespace(
            model="gemma3:4b", base_url="http://127.0.0.1:11434",
            timeout=120, debug=False, think=False,
        )

    @patch("local_llm_bots.cli.chat.generate")
    def test_second_turn_contains_previous_exchange(self, generate):
        generate.side_effect = [
            {"message": {"content": "最初の返答"}},
            {"message": {"content": "次の返答"}},
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            history = answer([], "最初の質問", self.args)
            history = answer(history, "次の質問", self.args)
        self.assertEqual(generate.call_args_list[1].args[0], [
            {"role": "user", "content": "最初の質問"},
            {"role": "assistant", "content": "最初の返答"},
            {"role": "user", "content": "次の質問"},
        ])
        self.assertEqual(history[-1], {"role": "assistant", "content": "次の返答"})

    @patch("local_llm_bots.cli.chat.generate", side_effect=TimeoutError("timeout"))
    def test_failure_does_not_change_history(self, generate):
        history = [{"role": "user", "content": "以前の発言"}]
        with self.assertRaises(TimeoutError):
            answer(history, "失敗する発言", self.args)
        self.assertEqual(history, [{"role": "user", "content": "以前の発言"}])

    @patch("local_llm_bots.cli.chat.generate")
    def test_debug_shows_sent_history_only_when_enabled(self, generate):
        generate.return_value = {"message": {"content": "返答"}}
        output = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(output):
            answer([], "質問", self.args)
        self.assertEqual(output.getvalue(), "")
        self.args.debug = True
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(output):
            answer([], "質問", self.args)
        self.assertIn('"role": "user"', output.getvalue())
        self.assertIn('"content": "質問"', output.getvalue())

    @patch("local_llm_bots.cli.chat.generate")
    @patch("builtins.input", side_effect=["質問", "/clear", "次の質問", "/exit"])
    def test_clear_resets_history(self, user_input, generate):
        generate.return_value = {"message": {"content": "返答"}}
        with patch("sys.argv", ["local_llm_bots"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(), 0)
        self.assertEqual(generate.call_args_list[1].args[0], [
            {"role": "user", "content": "次の質問"},
        ])


if __name__ == "__main__":
    unittest.main()
