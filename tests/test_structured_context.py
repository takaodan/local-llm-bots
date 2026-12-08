import unittest
from local_llm_bots.model.prompts import build_messages, resolve_job_mode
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
