import unittest

from local_llm_bots.worker.runner import output_limit

from local_llm_bots.model.prompts import build_messages, resolve_job_mode


def explanation(body):
    return {
        "schemaVersion": 2,
        "kind": "explanation",
        "targetPost": {"id": 1, "body": body},
        "parentPost": None,
        "history": [],
        "truncation": {},
    }


class GeneralTopicTests(unittest.TestCase):
    def test_topic_prompt(self):
        for body in ("php のフレームワーク推移", "Dockerとは？", "RustとGoの違い", "PHPの最新シェア"):
            with self.subTest(body=body):
                job = explanation(body)
                system, user = build_messages(job)
                self.assertIn("一般知識", system["content"])
                self.assertIn("確認できない場合", system["content"])
                self.assertIn(body, user["content"])
                self.assertIn("省略情報", user["content"])
                self.assertEqual(resolve_job_mode(job, "explain"), "explain")

    def test_chronology_only_for_historical_topics(self):
        history = build_messages(explanation("php のフレームワーク推移"))
        comparison = build_messages(explanation("RustとGoの違い"))
        self.assertIn("初期・中期・近年", history[1]["content"])
        self.assertNotIn("初期・中期・近年", comparison[1]["content"])

    def test_output_budget(self):
        job = explanation("php のフレームワーク推移")
        body = job["targetPost"]["body"]
        mode = resolve_job_mode(job)
        self.assertEqual(output_limit(mode, body, False), 1024)
        self.assertEqual(output_limit(mode, body, True), 2048)

    def test_character_boundary(self):
        for size in (30, 50, 51, 100):
            job = explanation("技" * (size - 2) + "推移")
            self.assertEqual(resolve_job_mode(job) == "general_topic", size <= 50)

    def test_existing_routes(self):
        for body in ("昨日の障害の原因は？", "この実装の特徴", "それはなぜ？",
                     "PHPを更新した。", "Laravelはもう終わった", "PHPについて",
                     "https://example.org の歴史", "「`foo`」の仕組み",
                     "~~~php~~~の特徴", "x = 1 の意味とは", "PHPの歴史を3行で説明して"):
            with self.subTest(body=body):
                self.assertNotEqual(resolve_job_mode(explanation(body)), "general_topic")

    def test_context(self):
        for change in (
            {"parentPost": {"id": 2, "body": "返信元"}},
            {"history": [{"role": "assistant", "content": "回答"}]},
            {"truncation": {"targetPost": {"omitted": True}}},
            {"inputTruncated": True},
            {"kind": "followup", "question": "詳細は？"},
        ):
            job = explanation("PHPの歴史")
            job.update(change)
            self.assertNotEqual(resolve_job_mode(job), "general_topic")
        job = explanation("PHPの歴史")
        job["targetPost"]["attachments"] = [{"type": "image"}]
        self.assertEqual(resolve_job_mode(job), "explain")
