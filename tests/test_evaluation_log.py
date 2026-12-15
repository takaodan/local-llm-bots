import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_llm_bots.worker.evaluation_log import evaluation_record, EvaluationFileHandler


class EvaluationLogTests(unittest.TestCase):
    def test_records_inputs_failure_and_partial_answer_without_lease_token(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evaluation.jsonl"
            with patch.dict(os.environ, {"WORKER_EVALUATION_LOG": str(path)}):
                with self.assertRaises(ValueError):
                    with evaluation_record({"jobId": "test", "leaseToken": "secret"},
                                           "model", [{"role": "user", "content": "質問"}],
                                           {"think": False}) as record:
                        record["answer"] = "途中の回答"
                        raise ValueError("生成が上限で途中終了しました")
            saved = json.loads(path.read_text())
            self.assertEqual(saved["status"], "failed")
            self.assertEqual(saved["answer"], "途中の回答")
            self.assertNotIn("secret", path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            handler = EvaluationFileHandler(path, maxBytes=1, backupCount=1)
            try:
                handler.doRollover()
            finally:
                handler.close()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(Path(str(path) + ".1").stat().st_mode & 0o777, 0o600)

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            with evaluation_record({}, "model", [], {}) as record:
                self.assertEqual(record, {})

    def test_strips_base64_images_from_logged_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evaluation.jsonl"
            with patch.dict(os.environ, {"WORKER_EVALUATION_LOG": str(path)}):
                with evaluation_record(
                    {"jobId": "img-1"},
                    "model",
                    [{"role": "user", "content": "質問", "images": ["BASE64_SECRET_PAYLOAD"]}],
                    {"image_count": 1},
                ) as record:
                    record["answer"] = "回答"
            saved_text = path.read_text()
            self.assertNotIn("BASE64_SECRET_PAYLOAD", saved_text)
            saved = json.loads(saved_text)
            self.assertEqual(saved["messages"][0]["image_count"], 1)
