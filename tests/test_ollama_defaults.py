import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from local_llm_bots.cli import chat, explain
from local_llm_bots.model.ollama import generate
from local_llm_bots.worker import runner
from scripts import benchmark_explain, check_ollama


class OllamaDefaultsTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.requests = []
        self.urls = []
        stack.enter_context(patch("urllib.request.urlopen", side_effect=self.respond))

    def respond(self, request, timeout):
        self.urls.append(request.full_url)
        self.requests.append(json.loads(request.data))
        result = {"done": True, "done_reason": "stop", "message": {"content": "回答"}}
        return io.BytesIO(json.dumps(result).encode())

    def call_entry_points(self):
        generate([])
        check_ollama.main()
        with patch("sys.argv", ["chat", "--message", "質問"]):
            self.assertEqual(chat.main(), 0)
        self.assertEqual(explain.main(["投稿"]), 0)
        with tempfile.TemporaryDirectory() as directory:
            benchmark_explain.main(["--output", directory + "/answers.jsonl", "--limit", "1"])

    def test_unconfigured_entry_points_share_runner(self):
        self.call_entry_points()
        self.assertEqual(len(self.requests), 5)
        for payload in self.requests:
            self.assertEqual(payload["model"], "gemma4:e4b-it-qat")
            self.assertEqual(payload["options"]["num_ctx"], 16384)

    def test_environment_and_explicit_model(self):
        os.environ.update(OLLAMA_MODEL="other", OLLAMA_NUM_CTX="8192")
        check_ollama.main()
        self.assertEqual(explain.main(["投稿", "--model", "explicit"]), 0)
        self.assertEqual([p["model"] for p in self.requests], ["other", "explicit"])
        self.assertEqual([p["options"]["num_ctx"] for p in self.requests], [8192, 8192])

    def test_retry_uses_original_context_budget(self):
        os.environ["OLLAMA_NUM_CTX"] = "8192"

        def retry(*args, **kwargs):
            os.environ["OLLAMA_NUM_CTX"] = "4096"
            reason = "length" if not self.requests else "stop"
            self.requests.append(kwargs)
            return {"done_reason": reason, "message": {"content": "回答"}}

        with patch.object(runner, "generate", side_effect=retry), patch.object(
            runner, "fit_context", wraps=runner.fit_context
        ) as fit:
            runner.generate_explanation(
                {"targetPost": {"body": "投稿"}}, model="other", ollama_url="", timeout=90
            )
        self.assertEqual([call.args[1] for call in fit.call_args_list], [8192, 8192])
        self.assertEqual([p["num_ctx"] for p in self.requests], [8192, 8192])

    def test_invalid_context_does_not_send_request(self):
        for value in ("0", "-1", "invalid"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                os.environ["OLLAMA_NUM_CTX"] = value
                generate([])
        self.assertFalse(self.requests)

    def test_environment_url_and_model_across_entry_points(self):
        os.environ.update(
            OLLAMA_URL=" http://dev.example:11435/ ",
            OLLAMA_MODEL=" hf.co/example/Qwen3.5-4B-GGUF:Q4_K_M ",
            OLLAMA_NUM_CTX=" 8192 ",
        )
        self.call_entry_points()
        self.assertEqual(self.urls, ["http://dev.example:11435/api/chat"] * 5)
        for payload in self.requests:
            self.assertEqual(payload["model"], "hf.co/example/Qwen3.5-4B-GGUF:Q4_K_M")
            self.assertEqual(payload["options"]["num_ctx"], 8192)
        for payload in self.requests[1:3]:
            self.assertIs(payload["think"], False)

    def test_blank_environment_uses_defaults(self):
        os.environ.update(OLLAMA_URL=" ", OLLAMA_MODEL="  ", OLLAMA_NUM_CTX="  ")
        check_ollama.main()
        self.assertEqual(self.urls, ["http://127.0.0.1:11434/api/chat"])
        self.assertEqual(self.requests[0]["model"], "gemma4:e4b-it-qat")
        self.assertIs(self.requests[0]["think"], False)
        self.assertEqual(self.requests[0]["options"]["num_ctx"], 16384)

    def test_cli_overrides_environment_url(self):
        os.environ["OLLAMA_URL"] = "http://dev.example"
        url = "http://explicit.example"
        with patch("sys.argv", ["chat", "--base-url", url, "--message", "質問"]):
            self.assertEqual(chat.main(), 0)
        self.assertEqual(explain.main(["投稿", "--ollama-url", url]), 0)
        with patch.object(runner, "WorkerApi") as api, patch.object(runner, "process_one") as process:
            api.return_value.claim.return_value = {"jobId": "test"}
            runner.main(["--once"])
            self.assertEqual(process.call_args.kwargs["ollama_url"], "http://dev.example")
            runner.main(["--once", "--ollama-url", url])
            self.assertEqual(process.call_args.kwargs["ollama_url"], url)
        self.assertEqual(self.urls, [url + "/api/chat"] * 2)

    def test_chat_thinking_budget(self):
        for flags, think, limit in [([], False, 1024), (["--think"], True, 2048)]:
            with patch("sys.argv", ["chat", "--message", "質問", *flags]):
                self.assertEqual(chat.main(), 0)
            self.assertIs(self.requests[-1]["think"], think)
            self.assertEqual(self.requests[-1]["options"]["num_predict"], limit)

    def test_legacy_models_omit_think(self):
        for model in ("gemma3:4b", "qwen30:latest"):
            os.environ["OLLAMA_MODEL"] = model
            check_ollama.main()
            with patch("sys.argv", ["chat", "--message", "質問"]):
                self.assertEqual(chat.main(), 0)
        for payload in self.requests:
            self.assertNotIn("think", payload)

    def test_single_message_reports_length_failure(self):
        for body in ("", "途中"):
            result = {"done": True, "done_reason": "length", "message": {"content": body}}
            response = io.BytesIO(json.dumps(result).encode())
            errors = io.StringIO()
            with patch("urllib.request.urlopen", return_value=response), patch(
                "sys.argv", ["chat", "--message", "質問"]
            ), contextlib.redirect_stderr(errors):
                self.assertEqual(chat.main(), 1)
            self.assertIn("途中終了", errors.getvalue())

    def test_seed_requires_integer_before_request(self):
        for value in (True, False, 1.5, "42"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "seed"):
                generate([], seed=value)
        self.assertFalse(self.requests)
        generate([], seed=0)
        self.assertEqual(self.requests[0]["options"]["seed"], 0)

    def test_direct_context_validated_before_request(self):
        for value in (0, -1, True, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                generate([], num_ctx=value)
        self.assertFalse(self.requests)
        os.environ["OLLAMA_NUM_CTX"] = "invalid"
        generate([], num_ctx=8192)
        self.assertEqual(self.requests[0]["options"]["num_ctx"], 8192)

    def test_interactive_retry_excludes_incomplete_turn(self):
        replies = [
            {"done": True, "done_reason": "length", "message": {"content": "途中"}},
            {"done": True, "done_reason": "stop", "message": {"content": "回答"}},
        ]
        responses = [io.BytesIO(json.dumps(reply).encode()) for reply in replies]
        with patch("urllib.request.urlopen", side_effect=responses) as send, patch(
            "sys.argv", ["chat"]
        ), patch("builtins.input", side_effect=["最初の質問", "次の質問", "/exit"]):
            self.assertEqual(chat.main(), 0)
        self.assertEqual(send.call_count, 2)
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload["messages"], [{"role": "user", "content": "次の質問"}])

    def test_systemd_dropin_defines_16k_and_swa_full(self):
        from pathlib import Path

        dropin = (Path(__file__).resolve().parents[1] / "deploy/systemd/ollama-context.conf").read_text(
            encoding="utf-8"
        )
        self.assertIn('Environment="OLLAMA_CONTEXT_LENGTH=16384"', dropin)
        self.assertIn('Environment="LLAMA_ARG_SWA_FULL=1"', dropin)
