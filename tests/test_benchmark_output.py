import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import benchmark_explain, evaluate_benchmark


class BenchmarkOutputTests(unittest.TestCase):
    def test_generation_and_evaluation_share_run_name_without_overwrite(self):
        # 実モデルやAPI枠を使わず、生成結果と採点結果の対応を検証
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("local_llm_bots.worker.runner.generate_explanation",
                       return_value={"body": "回答"}) as generate:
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
