import unittest

from local_llm_bots.model import prompt_templates, prompts, routing


class ExplanationPromptTests(unittest.TestCase):
    def test_legacy_exports(self):
        self.assertIs(prompts.resolve_job_mode, routing.resolve_job_mode)
        self.assertIs(prompts.requires_thinking, routing.requires_thinking)
        self.assertEqual(prompts.HISTORY_NOTICE, prompt_templates.HISTORY_NOTICE)

    def test_post_whitespace_and_image_note(self):
        job = {
            "parentPost": {"id": 1, "body": " 親\n"},
            "targetPost": {"id": 2, "body": "\t本文  ", "images": [{"id": 3}]},
        }
        messages = prompts.build_messages(job, "explain")
        self.assertEqual(messages[1]["content"], (
            "<parent_post>\n 親\n\n</parent_post>\n\n"
            "<target_post>\n\t本文  \n</target_post>\n\n"
            "要点と、その理由や成立条件を直接説明してください。"
            "添付画像の内容も踏まえ、親投稿は文脈としてのみ使ってください。"
        ))

    def test_historical_instruction_only_for_general_topic(self):
        job = {"targetPost": {"body": "日本の鉄道の歴史"}}
        self.assertEqual(routing.resolve_job_mode(job), "general_topic")
        instruction = prompt_templates.HISTORICAL_INSTRUCTION
        self.assertIn(instruction, prompts.build_messages(job)[1]["content"])
        self.assertNotIn(instruction, prompts.build_messages(job, "explain")[1]["content"])
