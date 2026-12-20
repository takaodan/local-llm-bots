from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import benchmark_explain, benchmark_worker_history, evaluate_benchmark


class BenchmarkOutputTests(unittest.TestCase):
    def test_history_budget_matches_request_and_records_cache(self):
        requests = []

        def respond(request, timeout):
            if isinstance(request, str):
                return io.BytesIO(b'{"models":[]}')
            requests.append(json.loads(request.data))
            data = {
                "message": {"content": "回答"}, "done": True, "done_reason": "stop",
                "prompt_eval_count": 4000, "prompt_eval_cached_count": 3200,
            }
            return io.BytesIO(json.dumps(data).encode())

        stress = next(case for case in benchmark_worker_history.cases() if case[0] == "stress")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "results"
            argv = ["history", "http://example.invalid", str(output), "--contexts", "8192",
                    "--seed", "123"]
            with ExitStack() as stack:
                stack.enter_context(patch("sys.argv", argv))
                stack.enter_context(patch.dict(os.environ, OLLAMA_NUM_CTX="16384"))
                stack.enter_context(patch.object(benchmark_worker_history, "cases", return_value=[stress]))
                stack.enter_context(patch("urllib.request.urlopen", side_effect=respond))
                stack.enter_context(patch("sys.stdout", new=io.StringIO()))
                benchmark_worker_history.main()
            row = json.loads((output / "results.jsonl").read_text().splitlines()[-1])
        payload = requests[-1]
        self.assertEqual(payload["options"]["num_ctx"], 8192)
        self.assertEqual(payload["options"]["seed"], 123)
        self.assertTrue(payload["messages"][0]["content"].startswith("[8192-12-stress]"))
        attempt = row["attempts"][0]
        self.assertEqual(attempt["omitted_history"], 6)
        self.assertEqual(attempt["prompt_eval_cached_count"], 3200)
        self.assertLessEqual(attempt["estimated_input_tokens"] + 128 + 1024, 8192)

    def test_generation_and_evaluation_share_run_name_without_overwrite(self):
        # 実モデルやAPI枠を使わず、生成結果と採点結果の対応を検証
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("local_llm_bots.worker.runner.generate_explanation",
                       return_value={"body": "回答", "stats": {"attempt_count": 1}}) as generate:
                benchmark_explain.main([
                    "--repo", str(root), "--model", "qwen3.5:4b",
                    "--thinking", "off", "--limit", "1",
                ])
            self.assertIs(generate.call_args.kwargs["think"], False)
            answers = list((root / "benchmarks" / "qwen3.5-4b").glob("*.answers.jsonl"))
            self.assertEqual(len(answers), 1)
            answer = answers[0]
            self.assertRegex(answer.name, r"^\d{8}T\d{12}[+-]\d{4}_thinking-off\.answers\.jsonl$")
            row = json.loads(answer.read_text(encoding="utf-8"))
            self.assertEqual(row["model"], "qwen3.5:4b")
            self.assertEqual(row["seed"], 42)
            self.assertEqual(row["stats"]["attempt_count"], 1)
            self.assertIn("run_started_at", row)
            with patch.dict(os.environ, {"GEMINI_API_KEY": "test-only"}), patch(
                "scripts.evaluate_benchmark.score_with_fallback",
                return_value=("test-judge", {"overall": 4}),
            ) as score:
                args = [str(answer), "--model", "test-judge", "--interval", "0"]
                evaluate_benchmark.main(args)
                result = answer.with_name(
                    answer.stem.removesuffix(".answers") + ".test-judge.evaluated.jsonl"
                )
                original = result.read_bytes()
                self.assertEqual(json.loads(original)["answer"], "回答")
                with self.assertRaises(FileExistsError):
                    evaluate_benchmark.main(args)
                self.assertEqual(result.read_bytes(), original)
                self.assertEqual(score.call_count, 1)

    def test_explicit_output_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "answers.jsonl"
            output.write_text("existing\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                benchmark_explain.main(["--output", str(output), "--limit", "1"])
            self.assertEqual(output.read_text(encoding="utf-8"), "existing\n")
