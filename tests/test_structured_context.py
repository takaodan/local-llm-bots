import copy
import json
import unittest
from unittest.mock import patch

from local_llm_bots.model.prompts import HISTORY_NOTICE, build_messages, resolve_job_mode
from local_llm_bots.worker.runner import generate_explanation
from local_llm_bots.worker.api import validate_job


class StructuredContextTests(unittest.TestCase):
    def job(self):
        return {
            "schemaVersion": 2, "kind": "followup", "jobId": "test",
            "leaseToken": "token", "leaseExpiresAt": "2099-01-01T00:00:00Z",
            "roomId": 1, "postId": 2,
            "targetPost": {"id": 2, "body": "洋食"},
            "parentPost": None, "question": "英語だとなんていうんだっけ",
            "history": [
                {"role": "user", "content": "卵は使わない"},
                {"role": "assistant", "content": "誤った過去の回答"},
            ],
            "truncation": {"targetPost": {"omitted": False}, "parentPost": None,
                           "history": {"omittedMessages": 0, "messages": []}},
        }

    def test_image_only_post_preserves_missing_and_null_fields(self):
        for body in ({}, {"body": None}, {"body": ""}):
            with self.subTest(body=body):
                job = self.job()
                job["targetPost"] = {
                    "id": 2,
                    "images": [{"id": "cover", "width": None}, {"id": 3}],
                    "extra": {"version": 1},
                    **body,
                }
                original = copy.deepcopy(job)
                messages = build_messages(validate_job(job))
                context = json.loads(messages[1]["content"].split("\n", 1)[1])
                self.assertEqual(context["targetPost"], original["targetPost"])
                self.assertEqual(job, original)

    def test_manual_explanation_accepts_body_without_job_fields(self):
        messages = build_messages({"targetPost": {"body": "同期の試験結果です。"}})
        self.assertIn("同期の試験結果です。", messages[-1]["content"])

    def test_growing_history_preserves_prefix(self):
        from scripts.benchmark_followup_cache import turns

        jobs = [job for job, _ in turns()]
        original = copy.deepcopy(jobs)
        messages = [build_messages(job) for job in jobs]
        self.assertEqual(jobs, original)
        self.assertEqual(messages[0][2]["role"], "assistant")
        for current, following in zip(messages[:2], messages[1:3]):
            self.assertEqual(current, following[:len(current)])
        for turn in messages:
            self.assertEqual(turn[:2], messages[0][:2])
            self.assertNotIn("sourceIndex", turn[1]["content"])
        self.assertEqual(messages[3][-1]["content"], HISTORY_NOTICE + "\n" + jobs[3]["question"])

    def test_post_metadata_survives_and_key_order_is_stable(self):
        job = self.job()
        job["truncation"]["targetPost"]["omitted"] = True
        first = build_messages(job)
        job["targetPost"] = dict(reversed(list(job["targetPost"].items())))
        second = build_messages(job)
        self.assertEqual(first, second)
        data = json.loads(first[1]["content"].split("\n", 1)[1])
        self.assertTrue(data["truncation"]["targetPost"]["omitted"])
        self.assertNotIn("history", data["truncation"])
        self.assertEqual(first[-1]["content"], job["question"])

    @patch("local_llm_bots.worker.runner.generate")
    def test_one_notice_after_api_and_worker_omission_and_retry(self, generate):
        for metadata in [
            {"omittedMessages": 2, "messages": []},
            {"omittedMessages": 0, "messages": [{"omitted": True}]},
        ]:
            with self.subTest(metadata=metadata):
                job = self.job()
                job["history"][0]["content"] = "x" * 4000
                job["truncation"]["history"] = metadata
                generate.reset_mock()
                generate.side_effect = [
                    {"done_reason": "length", "message": {"content": "途中"}},
                    {"done_reason": "stop", "message": {"content": "完成"}},
                ]
                generate_explanation(job, model="gemma4", ollama_url="", timeout=90,
                                     num_ctx=3072, think=False)
                self.assertEqual(generate.call_count, 2)
                for call in generate.call_args_list:
                    sent = call.args[0]
                    self.assertEqual(len(sent), 3)
                    self.assertEqual(sent[-1]["content"].count(HISTORY_NOTICE), 1)
                    self.assertTrue(sent[-1]["content"].endswith(job["question"]))

    def test_short_question_and_roles(self):
        job = validate_job(self.job())
        self.assertEqual(resolve_job_mode(job), "followup")
        messages = build_messages(job)
        self.assertEqual(messages[-1]["content"], job["question"])
        self.assertEqual(messages[2:4], job["history"])
        self.assertIn("訂正", messages[0]["content"])

    def test_verbatim_code(self):
        job = self.job()
        job["question"] = "  curl localhost \\\n\t-H 'a: b'\n\n"
        self.assertEqual(build_messages(job)[-1]["content"], job["question"])

    def test_legacy_and_explicit_kind(self):
        job = self.job()
        del job["schemaVersion"]
        del job["kind"]
        self.assertTrue(build_messages(job))
        job["parentPost"] = {"id": 2, "body": "old context"}
        self.assertEqual(resolve_job_mode(job), "followup")
        job["schemaVersion"] = 2
        job["kind"] = "explanation"
        self.assertEqual(resolve_job_mode(job), "explain")

    def test_explanation_uses_original_post(self):
        job = self.job()
        job.update(kind="explanation", question=None, history=[])
        self.assertEqual(resolve_job_mode(job), "explain")
        self.assertIn("洋食", build_messages(validate_job(job))[-1]["content"])

    def test_invalid_version_and_history(self):
        for field, value in (("schemaVersion", True), ("schemaVersion", 3),
                             ("history", [{}]), ("question", "  ")):
            with self.subTest(field=field, value=value):
                job = self.job()
                job[field] = value
                with self.assertRaises(ValueError):
                    validate_job(job)

    def test_invalid_role(self):
        job = self.job()
        job["history"][0]["role"] = "system"
        with self.assertRaises(ValueError):
            validate_job(job)
