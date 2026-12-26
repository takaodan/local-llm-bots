import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_llm_bots.model.routing import requires_thinking, resolve_job_mode
from scripts.check_similarity import candidates
from scripts.evaluate_benchmark import main
from scripts.validate_cases import read_cases, validate_case


def fixture():
    return {
        "id": "a", "family_id": "f", "category": "general_topic", "split": "dev",
        "generator": "test", "reviewed": False,
        "input": {"schemaVersion": 2, "kind": "explanation", "history": [],
                  "targetPost": {"id": 1, "body": "雨の仕組み"}, "truncation": {}},
        "criteria": {"must_include": ["雨"], "must_not_include": ["雪"],
                     "max_lines": 1, "judge": ["簡潔"]},
        "reference_answer": "雨", "bad_example": "雨と雪",
    }


class RoutingTests(unittest.TestCase):
    def test_mode_and_thinking(self):
        job = fixture()["input"]
        for text, expected, thinking in [
            ("雨" * 47 + "の特徴", "general_topic", False),
            ("雨" * 48 + "の特徴", "explain", False),
            ("この手順の特徴", "explain", False),
            ("証明の記録", "explain", False),
            ("帰納法で証明して。3行以内", "evaluate", True),
            ("色は？", "evaluate", False),
            ("JSON形式で答えて", "evaluate", True),
        ]:
            with self.subTest(text=text):
                job["targetPost"]["body"] = text
                self.assertEqual(resolve_job_mode(job), expected)
                self.assertEqual(requires_thinking(job, expected), thinking)

    def test_followup(self):
        job = fixture()["input"]
        job.update(kind="followup", question="補足は？")
        job["targetPost"]["body"] = "```x```"
        self.assertEqual(resolve_job_mode(job), "followup")
        self.assertFalse(requires_thinking(job, "followup"))
        job["question"] = "なぜ？"
        self.assertTrue(requires_thinking(job, "followup"))


class CaseTests(unittest.TestCase):
    def test_constraints(self):
        row = fixture()
        validate_case(row)
        for change in (dict(reference_answer="雨\n雨"), dict(bad_example=1),
                       dict(reviewed=1), dict(category="truncated_context"),
                       dict(category="long_explanation"), dict(category="answer_correction")):
            with self.assertRaises(ValueError):
                validate_case(row | change)
        row["input"]["targetPost"]["body"] = "雨" * 1000
        validate_case(row | dict(category="long_explanation"))
        row["input"]["truncation"] = {"history": {"omittedMessages": 1}}
        validate_case(row | dict(category="truncated_context"))

    def test_history(self):
        row = fixture()
        row["category"] = "answer_correction"
        job = row["input"]
        job.update(kind="followup", question="本当？")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test"
            for size in (11, 12, 13):
                job["history"] = [{"role": "assistant", "content": "雪"}] * size
                path.write_text(json.dumps(row))
                if size == 12:
                    self.assertEqual(list(read_cases([path], True)), [row])
                else:
                    with self.assertRaises(ValueError):
                        list(read_cases([path], True))

    def test_similarity(self):
        rows = [fixture(), fixture() | dict(id="b", split="train")]
        self.assertEqual(list(candidates(rows, 1, True, 1)), [("a", "b", 1)])
        rows[1]["split"] = "dev"
        self.assertFalse(list(candidates(rows, 1, True)))

    @patch.dict("os.environ", GEMINI_API_KEY="test")
    @patch("scripts.evaluate_benchmark.score_with_fallback")
    def test_resume(self, judge):
        judge.return_value = ("test", {"passed": True})
        with TemporaryDirectory() as directory:
            source = Path(directory) / "in"
            output = Path(directory) / "out"
            source.write_text(json.dumps(fixture() | dict(answer="雪")))
            args = [str(source), "--output", str(output)]
            main(args)
            main(args + ["--resume"])
            self.assertEqual(judge.call_count, 1)
            self.assertFalse(json.loads(output.read_text())["passed"])


class PipelineTests(unittest.TestCase):
    def test_omission_and_semantic_error(self):
        row = fixture() | dict(category="truncated_context", bad_example="雨だけ")
        for key, value in (("targetPost", {"omitted": True}), ("parentPost", {"omitted": True}),
                           ("history", {"omittedMessages": 1})):
            row["input"]["truncation"] = {key: value}
            validate_case(row)
        for meta in ({"history": {"omittedMessages": True}}, {"history": {"omittedMessages": -1}},
                     {"targetPost": {"omitted": 1}}, {"history": {"omittedMessages": 0}},
                     {"body": {"omitted": True}}):
            row["input"]["truncation"] = meta
            with self.assertRaises(ValueError):
                validate_case(row)

    @patch("local_llm_bots.worker.runner.generate")
    def test_cases_use_worker(self, generate):
        from local_llm_bots.model.prompts import build_messages
        from scripts.benchmark_explain import main as generate_answers

        generate.return_value = {"message": {"content": "雨"}, "done_reason": "stop"}
        with TemporaryDirectory() as directory:
            source = Path(directory) / "cases.jsonl"
            source.write_text("".join(json.dumps(fixture() | dict(id=str(i))) + "\n"
                                      for i in range(11)))
            generate_answers(["--cases", str(source), "--model", "qwen3.5:4b"])
            output, = source.parent.glob("*/*.answers.jsonl")
            rows = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual(len(rows), 11)
            self.assertEqual(rows[-1]["id"], "10")
            self.assertEqual(rows[-1]["mode"], "general_topic")
            self.assertEqual(rows[-1]["answer"], "雨")
            validate_case(rows[-1])
            self.assertEqual(generate.call_args.args[0], build_messages(fixture()["input"]))
            self.assertIs(generate.call_args.kwargs["think"], False)
            args = ["--cases", str(source), "--model", "qwen3.5:4b",
                    "--output", str(output), "--limit", "11", "--resume"]
            output.write_text(json.dumps(rows[0]) + "\n")
            generate.reset_mock()
            generate_answers(args)
            self.assertEqual(generate.call_count, 10)
            self.assertEqual(len(output.read_text().splitlines()), 11)
            with self.assertRaises(ValueError):
                generate_answers(args + ["--seed", "99"])

    def test_calibration(self):
        from io import StringIO
        from scripts.judge_calibration import calibration_rows, report

        with TemporaryDirectory() as directory:
            dev = Path(directory) / "dev"
            pairs = Path(directory) / "pairs"
            results = Path(directory) / "scores"
            dev.write_text(json.dumps(fixture()))
            label = dict(pair_id="p", case_id="a", answer="雨", expected_pass=True,
                         reason="判定理由", reviewed=True)
            pairs.write_text(json.dumps(label))
            with self.assertRaises(ValueError):
                list(calibration_rows(dev, pairs))
            pairs.write_text(json.dumps(label) + "\n" +
                             json.dumps(label | dict(answer="雪", expected_pass=False)))
            rows = list(calibration_rows(dev, pairs))
            results.write_text("".join(json.dumps(case | dict(gemini_evaluation={"passed": True}))
                                       + "\n" for case, _ in rows))
            with patch("sys.stdout", new_callable=StringIO) as out:
                report(rows, results)
                self.assertIn("一致率 1/2", out.getvalue())
                self.assertIn("見逃し率 1/1", out.getvalue())
            for _, item in rows:
                item["reviewed"] = False
            with patch("sys.stdout", new_callable=StringIO) as out:
                report(rows, results)
                self.assertIn("算出不可", out.getvalue())
                report(rows, results, include_unreviewed=True)
                self.assertIn("一致率 1/2", out.getvalue())

    def test_holdout_filter(self):
        from scripts.check_similarity import filter_holdout

        cases = [fixture() | dict(split=s, id=s) for s in ("dev", "train", "holdout")]
        other = fixture() | dict(id="other")
        other["input"]["targetPost"]["body"] = "電車の歴史"
        with TemporaryDirectory() as directory:
            dest = Path(directory) / "filtered"
            filter_holdout(cases + [other], 0.65, dest)
            self.assertEqual(json.loads((dest / "dev.jsonl").read_text()), other)
            self.assertEqual((dest / "train_candidates.jsonl").read_text(), "")
            self.assertFalse((dest / "holdout.jsonl").exists())
