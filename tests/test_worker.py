from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
import copy
import io
import json
import unittest
from unittest.mock import Mock, patch
import urllib.error

from local_llm_bots.worker.api import ApiError, WorkerApi, validate_job
from local_llm_bots.model.prompts import build_messages
from local_llm_bots.worker.runner import fit_context, generate_explanation, process_one


def job():
    return {
        "jobId": "job-1",
        "leaseToken": "lease-1",
        "leaseExpiresAt": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        "roomId": 1,
        "postId": 42,
        "parentPost": {"id": 41, "body": "親の本文"},
        "targetPost": {"id": 42, "body": "対象の本文"},
    }


class Response(io.BytesIO):
    status = 200


class WorkerTests(unittest.TestCase):
    @patch("local_llm_bots.worker.runner.generate")
    def test_target_precedes_parent_in_text_and_images(self, generate):
        import base64

        generate.return_value = {"message": {"content": "説明"}, "done_reason": "stop"}
        for kind in ("legacy", "legacy_followup", "explanation", "followup"):
            with self.subTest(kind=kind):
                value = job()
                value["targetPost"]["images"] = [{"id": 3}, {"id": 1}]
                value["parentPost"]["images"] = [{"id": 2}]
                if kind == "legacy_followup":
                    value["parentPost"]["id"] = value["postId"]
                elif kind in ("explanation", "followup"):
                    value.update(schemaVersion=2, kind=kind, history=[], truncation={})
                    if kind == "followup":
                        value["question"] = "画像の色は？"
                api = Mock()
                api.fetch_image.side_effect = lambda job_id, image_id, **kw: bytes([image_id])
                process_one(api, value, model="test", ollama_url="", timeout=90)
                messages = generate.call_args.args[0]
                content = messages[1]["content"]
                self.assertLess(content.index("対象の本文"), content.index("親の本文"))
                self.assertIn("先頭の2枚は対象投稿", messages[0]["content"])
                images = [base64.b64decode(image) for image in messages[1]["images"]]
                self.assertEqual(images, [bytes([3]), bytes([1]), bytes([2])])
                if kind == "followup":
                    self.assertEqual(messages[-1]["content"], value["question"])

    @patch("local_llm_bots.worker.runner.generate", side_effect=IncompleteRead(b"partial"))
    def test_interrupted_generation_reports_failure(self, generate):
        api = Mock()
        with patch("sys.stderr", io.StringIO()) as stderr:
            process_one(api, job(), model="test", ollama_url="", timeout=90)
        self.assertIn("reason=connection_error", stderr.getvalue())
        self.assertNotIn("partial", stderr.getvalue())
        self.assertEqual(api.submit.call_args.args[1], {
            "status": "failed", "errorCode": "generation_failed",
        })

    @patch("local_llm_bots.worker.runner.generate")
    def test_image_download_consumes_lease(self, generate):
        value = job()
        value["targetPost"]["images"] = [{"id": 1}]
        start = datetime.now(timezone.utc)
        value["leaseExpiresAt"] = (start + timedelta(seconds=10)).isoformat()
        generate.return_value = {"message": {"content": "完了"}}
        for elapsed in (7, 10, 11):
            with self.subTest(elapsed=elapsed), patch("local_llm_bots.worker.runner.datetime") as clock:
                clock.fromisoformat = datetime.fromisoformat
                clock.now.return_value = start
                api = Mock()

                def download(*args, **kwargs):
                    clock.now.return_value = start + timedelta(seconds=elapsed)
                    return b"image"

                api.fetch_image.side_effect = download
                generate.reset_mock()
                with patch("sys.stderr", io.StringIO()):
                    process_one(api, value, model="test", ollama_url="", timeout=90)
                if elapsed < 10:
                    self.assertEqual(generate.call_args.kwargs["timeout"], 3)
                    api.submit.assert_called_once()
                else:
                    generate.assert_not_called()
                    api.submit.assert_not_called()

    @patch("urllib.request.urlopen")
    def test_image_timeout_is_bounded_by_lease_and_api(self, urlopen):
        api = WorkerApi("http://example.invalid", "test", timeout=10)
        for remaining, expected in ((3, 3), (20, 10)):
            urlopen.return_value = Response(b"image")
            api.fetch_image("job", 1, timeout=remaining)
            self.assertEqual(urlopen.call_args.kwargs["timeout"], expected)

    @patch("urllib.request.urlopen", side_effect=IncompleteRead(b"partial"))
    def test_interrupted_result_submission_is_retried(self, urlopen):
        api = WorkerApi("http://example.invalid", "test")
        with self.assertRaises(ApiError):
            process_one(api, job(), model="test", ollama_url="", timeout=90,
                        fixed_response="完了", sleep=Mock())
        self.assertEqual(urlopen.call_count, 3)

    @patch("local_llm_bots.worker.runner.generate")
    def test_two_message_retry_preserves_post_prefix(self, generate):
        for mode in ("explain", "evaluate", "followup"):
            with self.subTest(mode=mode):
                value = job()
                if mode == "followup":
                    value["parentPost"]["id"] = value["targetPost"]["id"]
                generate.reset_mock()
                generate.side_effect = [
                    {"done_reason": "length", "message": {"content": "途中"}},
                    {"done_reason": "stop", "message": {"content": "完了"}},
                ]
                generate_explanation(value, model="gemma4", ollama_url="", timeout=90,
                                     mode="auto" if mode == "followup" else mode, think=False)
                first, retry = [call.args[0] for call in generate.call_args_list]
                self.assertEqual(len(first), 2)
                self.assertEqual(first[0], retry[0])
                self.assertTrue(retry[1]["content"].startswith(first[1]["content"] + "\n結論"))

    @patch("local_llm_bots.worker.runner.generate")
    def test_cache_miss_and_retry_hit_are_summed(self, generate):
        generate.side_effect = [
            {"done_reason": "length", "prompt_eval_count": 5000, "message": {"content": "途中"}},
            {"done_reason": "stop", "prompt_eval_count": 5030,
             "prompt_eval_cached_count": 4800, "message": {"content": "完了"}},
        ]
        result = generate_explanation(job(), model="gemma4", ollama_url="", timeout=90, stats=True)
        stats = result["stats"]
        self.assertEqual([a["prompt_eval_cached_count"] for a in stats["attempts"]], [0, 4800])
        self.assertEqual(stats["prompt_eval_cached_count"], 4800)

    def test_stress_budget_boundaries(self):
        from scripts.benchmark_worker_history import cases, make_job

        stress = next(case for case in cases() if case[0] == "stress")
        messages = build_messages(make_job(stress, 12))
        previous = 0
        for budget in range(8133, 8193):
            fitted = fit_context(messages, budget, 1024)
            self.assertGreaterEqual(len(fitted), previous, budget)
            previous = len(fitted)
        self.assertEqual(len(fitted), 9)
        self.assertEqual(fit_context(messages, 16384, 1024), messages)

    @patch("local_llm_bots.worker.runner.generate")
    def test_retry_omits_more_history_with_one_notice(self, generate):
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "p"}]
        for role in ["user", "assistant"] * 3:
            messages.append({"role": role, "content": "x" * 100})
        messages.append({"role": "user", "content": "q"})
        original = copy.deepcopy(messages)
        generate.side_effect = [
            {"done_reason": "length", "message": {"content": "途中"}},
            {"done_reason": "stop", "message": {"content": "完了"}},
        ]
        value = dict(job(), schemaVersion=2, kind="followup", question="q", history=[])
        with patch("local_llm_bots.worker.runner.messages_for_mode", return_value=messages), \
                patch.dict("os.environ", OLLAMA_NUM_CTX="1712"):
            generate_explanation(value, model="gemma4", ollama_url="", timeout=90, think=False)
        first, retry = [call.args[0] for call in generate.call_args_list]
        self.assertEqual(messages, original)
        self.assertEqual([len(first), len(retry)], [7, 5])
        for sent in (retry, first):
            self.assertEqual(sum(m["content"].count("一部の古い会話") for m in sent), 1)
            self.assertEqual(sent[:2], original[:2])
            self.assertTrue(sent[-1]["content"].endswith("q"))

    def test_context_protects_question_and_source(self):
        messages = [{"role": role, "content": body} for role, body in [
            ("system", "指示"), ("user", "原文"), ("user", "古い質問" * 300),
            ("assistant", "古い回答"), ("user", "今回の質問"),
        ]]
        fitted = fit_context(messages, 1500, 1024)
        self.assertEqual(fitted[:2], messages[:2])
        self.assertTrue(fitted[-1]["content"].endswith(messages[-1]["content"]))
        self.assertIn("省略", fitted[-1]["content"])
        with self.assertRaisesRegex(ValueError, "コンテキスト"):
            fit_context(messages, 1100, 1024)

    @patch("local_llm_bots.worker.runner.generate")
    def test_retry_preserves_format_and_sums_cost(self, generate):
        generate.side_effect = [
            {"message": {"content": "途中"}, "done_reason": "length", "total_duration": 100},
            {"message": {"content": "```json\n{}\n```"}, "done_reason": "stop", "total_duration": 30},
        ]
        value = dict(job(), schemaVersion=2, kind="followup", history=[],
                     question="JSON形式だけで回答してください", truncation={})
        answer = generate_explanation(value, model="gemma4", ollama_url="", timeout=90,
                                      think=False, stats=True)
        self.assertEqual(answer["body"], "{}")
        self.assertEqual(answer["stats"]["total_duration"], 130)
        self.assertEqual(answer["stats"]["attempt_count"], 2)
        self.assertIsNone(answer["stats"]["prompt_eval_cached_count"])
        self.assertEqual([a["omitted_history"] for a in answer["stats"]["attempts"]], [0, 0])
        first, retry = [call.args[0] for call in generate.call_args_list]
        self.assertEqual(first[0], retry[0])
        self.assertIn("指定された形式", retry[-1]["content"])
        self.assertTrue(retry[-1]["content"].endswith(value["question"]))
        self.assertIs(generate.call_args.kwargs["think"], False)

    @patch("local_llm_bots.worker.runner.generate")
    def test_thinking_retry_requires_room_for_answer(self, generate):
        generate.return_value = {"message": {"content": ""}, "done_reason": "length"}
        with self.assertRaisesRegex(ValueError, "上限"):
            generate_explanation(job(), model="gemma4", ollama_url="", timeout=30, think=True)
        self.assertEqual(generate.call_count, 1)

    def test_input_contains_only_claimed_posts(self):
        messages = build_messages(validate_job(job()))
        self.assertEqual([item["role"] for item in messages], ["system", "user"])
        self.assertIn("親の本文", messages[1]["content"])
        self.assertIn("対象の本文", messages[1]["content"])
        self.assertNotIn("lease-1", json.dumps(messages))

    def test_post_instructions_are_data_for_explanation(self):
        value = job()
        value["targetPost"]["body"] = "端末で pip install example を実行してください"
        messages = build_messages(value)
        self.assertIn("読者への作業指示や手順の実行案内に言い換えない", messages[0]["content"])
        self.assertIn("メタ解説は省いて", messages[0]["content"])
        self.assertIn("技術的な理由", messages[0]["content"])
        self.assertIn(value["targetPost"]["body"], messages[1]["content"])

    def test_short_topic_asks_for_evaluation(self):
        value = job()
        value["targetPost"]["body"] = "ヤフージャパンの技術力について"
        messages = build_messages(value)
        self.assertIn("評価軸", messages[0]["content"])
        self.assertIn("話題そのものに直接答えて", messages[0]["content"])
        self.assertNotIn("投稿の中心的な主張", messages[0]["content"])

    def test_unrelated_question_does_not_receive_token_limit_instructions(self):
        value = job()
        value["parentPost"] = None
        value["targetPost"]["body"] = "今日の晩御飯なにがいい？"
        messages = build_messages(value)
        self.assertNotIn("トークン", json.dumps(messages, ensure_ascii=False))
        self.assertNotIn("利用上限", json.dumps(messages, ensure_ascii=False))
        self.assertIn("質問そのものに", messages[0]["content"])
        self.assertNotIn("評価軸", messages[0]["content"])

    def test_question_instructions_are_independent_of_subject(self):
        value = job()
        instructions = []
        for question in ("植物を育てるコツは？", "実行回数を節約する方法は？"):
            value["targetPost"]["body"] = question
            system, user = build_messages(value)
            self.assertIn(question, user["content"])
            instructions.append((system["content"], user["content"].replace(question, "")))
        self.assertEqual(instructions[0], instructions[1])

    def test_followup_uses_conversation_prompt(self):
        value = job()
        value["parentPost"]["id"] = value["postId"]
        value["targetPost"]["body"] = "具体例を一つ？"
        messages = build_messages(value)
        self.assertIn("追加質問", messages[0]["content"])
        self.assertIn("過去のAI回答を正しいと決めつけず", messages[0]["content"])
        self.assertIn("具体例を一つ？", messages[1]["content"])
        self.assertIn("親の本文", messages[1]["content"])
        self.assertNotIn("lease-1", str(messages))
        self.assertNotIn("追加質問", build_messages(value, "explain")[0]["content"])

    @patch("local_llm_bots.worker.runner.generate")
    def test_short_preferences_follow_job_context(self, generate):
        from local_llm_bots.worker.runner import generate_explanation

        generate.return_value = {"message": {"content": "オムライス"}, "done_reason": "stop"}
        for parent_id, expected in ((42, "followup"), (41, "explain")):
            with self.subTest(parent_id=parent_id):
                value = job()
                value["parentPost"]["id"] = parent_id
                value["targetPost"]["body"] = "洋食\n\n"
                result = generate_explanation(value, model="test", ollama_url="", timeout=5, stats=True)
                self.assertEqual(result["stats"]["mode"], expected)
                system = generate.call_args.args[0][0]["content"]
                self.assertEqual("追加質問" in system, expected == "followup")

    def test_regular_reply_keeps_original_prompt(self):
        value = job()
        value["targetPost"]["body"] = "具体例を一つ？"
        self.assertNotIn("追加質問", build_messages(value)[0]["content"])

    def test_invalid_job_rejected(self):
        value = job()
        value["targetPost"]["id"] = 99
        with self.assertRaises(ValueError):
            validate_job(value)

    def test_auto_questions_and_override(self):
        from local_llm_bots.model.prompts import resolve_mode
        for question in ("上限を節約する方法は？", "復元はどうやって", "速度の違い", "Why?"):
            self.assertEqual(resolve_mode(question), "evaluate")
            self.assertEqual(resolve_mode(question, "explain"), "explain")
        self.assertEqual(resolve_mode("この結果は確か。"), "explain")

    @patch("local_llm_bots.worker.api.urllib.request.urlopen")
    def test_claim_followup_history_limit(self, urlopen):
        api = WorkerApi("http://localhost", "secret")
        history = [
            {"role": role, "content": f"発言{index}"}
            for index, role in enumerate(["user", "assistant"] * 7)
        ]
        value = dict(job(), schemaVersion=2, kind="followup", truncation={},
                     question="最初の方式と比較して")
        for count in (6, 12):
            with self.subTest(count=count):
                value["history"] = history[:count]
                urlopen.return_value = Response(json.dumps(value).encode())
                messages = build_messages(api.claim())
                self.assertEqual(messages[2:-1], history[:count])
                self.assertEqual(messages[-1], {"role": "user", "content": value["question"]})

        value["history"] = history[:13]
        urlopen.return_value = Response(json.dumps(value).encode())
        with self.assertRaisesRegex(ValueError, "履歴が不正"):
            api.claim()

    @patch("local_llm_bots.worker.api.urllib.request.urlopen")
    def test_claim_and_submit_contract(self, urlopen):
        urlopen.return_value = Response(json.dumps(job()).encode())
        api = WorkerApi("http://127.0.0.1:3000", "secret")
        claimed = api.claim()
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertTrue(request.full_url.endswith("/api/bot-worker/jobs/claim"))
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data), {
            "schemaVersion": 2,
            "maxHistoryMessages": 12,
            "supportsImages": True,
        })
        urlopen.return_value = Response(b"{}")
        api.submit(claimed, {"status": "succeeded", "body": "解説"})
        request = urlopen.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/api/bot-worker/jobs/job-1/result"))
        self.assertEqual(json.loads(request.data)["leaseToken"], "lease-1")

    @patch("local_llm_bots.worker.api.urllib.request.urlopen")
    def test_empty_queue(self, urlopen):
        response = Response()
        response.status = 204
        urlopen.return_value = response
        self.assertIsNone(WorkerApi("http://127.0.0.1:3000", "secret").claim())

    @patch("local_llm_bots.worker.runner.generate")
    def test_generate_and_submit(self, generate):
        generate.return_value = {"message": {"content": " 解説文 "}}
        api = Mock()
        process_one(api, job(), model="gemma3:4b", ollama_url="http://localhost:11434", timeout=90)
        self.assertEqual(api.submit.call_args.args[1], {"status": "succeeded", "body": "解説文"})

    @patch("local_llm_bots.worker.runner.generate")
    def test_qwen_disables_thinking(self, generate):
        generate.return_value = {"message": {"content": "解説文"}}
        api = Mock()
        process_one(api, job(), model="qwen3:8b-q4_K_M", ollama_url="http://localhost:11434", timeout=90)
        self.assertIs(generate.call_args.kwargs["think"], False)

    @patch("local_llm_bots.worker.runner.generate")
    def test_qwen35_disables_thinking(self, generate):
        generate.return_value = {"message": {"content": "解説文"}}
        api = Mock()
        process_one(api, job(), model="qwen3.5:4b", ollama_url="http://localhost:11434", timeout=90)
        self.assertIs(generate.call_args.kwargs["think"], False)

    @patch("local_llm_bots.worker.runner.generate")
    def test_huggingface_qwen_disables_thinking(self, generate):
        from local_llm_bots.worker.runner import generate_explanation

        generate.return_value = {"message": {"content": "解説文"}}
        for model in ("hf.co/unsloth/Qwen3.5-9B-GGUF:Q3_K_M",
                      "hf.co/example/Qwen3-8B-GGUF:Q4_K_M"):
            with self.subTest(model=model):
                generate_explanation(job(), model=model, ollama_url="", timeout=90)
                self.assertIs(generate.call_args.kwargs["think"], False)
        generate_explanation(job(), model="hf.co/unsloth/Qwen3.5-9B-GGUF:Q3_K_M",
                             ollama_url="", timeout=90, think=True)
        self.assertIs(generate.call_args.kwargs["think"], True)

    @patch("local_llm_bots.worker.runner.generate")
    def test_gemma4_disables_thinking_and_allows_explicit_override(self, generate):
        from local_llm_bots.worker.runner import generate_explanation

        generate.return_value = {"message": {"content": "解説文"}}
        for model in ("gemma4:e4b-it-qat", "hf.co/example/gemma4-e4b-GGUF:Q4_0"):
            with self.subTest(model=model):
                generate_explanation(job(), model=model, ollama_url="", timeout=90)
                self.assertIs(generate.call_args.kwargs["think"], False)
        generate_explanation(job(), model="gemma4:e4b-it-qat", ollama_url="",
                             timeout=90, think=True)
        self.assertIs(generate.call_args.kwargs["think"], True)
        self.assertEqual(generate.call_args.kwargs["num_predict"], 2048)

    @patch("local_llm_bots.worker.runner.generate")
    def test_short_requests_and_report_routing(self, generate):
        from local_llm_bots.worker.runner import generate_explanation

        generate.return_value = {"message": {"content": "回答"}}
        cases = [
            ("理由を説明してください。これは昨日届いた依頼文です。", "explain"),
            ("理由を説明してください。昨日届いた依頼です。回答は6行以内。", "explain"),
            ("1001は素数か、根拠を1行で提示", "evaluate"),
            ("90以上110以下の素数を列挙", "evaluate"),
            ("理由を説明してください。回答は1行以内にしてください。", "evaluate"),
        ]
        for body, mode in cases:
            with self.subTest(body=body):
                request = job()
                request["parentPost"] = None
                request["targetPost"]["body"] = body
                result = generate_explanation(request, model="gemma4:e4b-it-qat",
                                              ollama_url="", timeout=90, stats=True)
                self.assertEqual(result["stats"]["mode"], mode)
                self.assertIs(generate.call_args.kwargs["think"], False)

    @patch("local_llm_bots.worker.runner.generate")
    def test_gemma4_enables_thinking_only_for_reasoning_or_code_requests(self, generate):
        from local_llm_bots.worker.runner import generate_explanation

        generate.return_value = {"message": {"content": "回答"}}

        # 数学証明・厳密な行数制約はevaluateかつthink=True、num_predict=2048
        proof_job = job()
        proof_job["parentPost"] = None
        proof_job["targetPost"]["body"] = (
            "4で割ると3余る素数が無限に存在することを証明してください。"
            "証明は6行以内にしてください。"
        )
        result = generate_explanation(proof_job, model="gemma4:e4b-it-qat",
                                      ollama_url="", timeout=90, stats=True)
        self.assertEqual(result["stats"]["mode"], "evaluate")
        self.assertIs(generate.call_args.kwargs["think"], True)
        self.assertEqual(generate.call_args.kwargs["num_predict"], 2048)

        # コードブロック付きの解説依頼もevaluateかつthink=True
        code_job = job()
        code_job["parentPost"] = None
        code_job["targetPost"]["body"] = "```python\ndef f(x):\n    return x / 0\n```\nこのコードを解説してください。"
        result = generate_explanation(code_job, model="gemma4:e4b-it-qat",
                                      ollama_url="", timeout=90, stats=True)
        self.assertEqual(result["stats"]["mode"], "evaluate")
        self.assertIs(generate.call_args.kwargs["think"], True)
        self.assertEqual(generate.call_args.kwargs["num_predict"], 2048)

        # コードのみの投稿はexplainのままthink=False、num_predict=1024
        code_only_job = job()
        code_only_job["parentPost"] = None
        code_only_job["targetPost"]["body"] = "```python\nprint('hello')\n```"
        result = generate_explanation(code_only_job, model="gemma4:e4b-it-qat",
                                      ollama_url="", timeout=90, stats=True)
        self.assertEqual(result["stats"]["mode"], "explain")
        self.assertIs(generate.call_args.kwargs["think"], False)
        self.assertEqual(generate.call_args.kwargs["num_predict"], 1024)

        # 軽い一般質問はevaluateのままthink=False、num_predict=550
        casual_job = job()
        casual_job["parentPost"] = None
        casual_job["targetPost"]["body"] = "今日の晩御飯なにがいい？"
        result = generate_explanation(casual_job, model="gemma4:e4b-it-qat",
                                      ollama_url="", timeout=90, stats=True)
        self.assertEqual(result["stats"]["mode"], "evaluate")
        self.assertIs(generate.call_args.kwargs["think"], False)
        self.assertEqual(generate.call_args.kwargs["num_predict"], 550)

        # 明示的なthink=False指定は自動判定を上書き
        generate_explanation(proof_job, model="gemma4:e4b-it-qat",
                             ollama_url="", timeout=90, think=False)
        self.assertIs(generate.call_args.kwargs["think"], False)
        self.assertEqual(generate.call_args.kwargs["num_predict"], 550)

        # 構造化フォーマット指定とコード作成・バグ原因質問もevaluateかつthink=True
        for body in (
            "設定例をYAML形式で作成してください。",
            "メリットを箇条書きで3つ教えてください。",
            "CSVを集計するスクリプトを書いてください。",
            "このバグの原因を教えてください。",
        ):
            with self.subTest(body=body):
                req = job()
                req["parentPost"] = None
                req["targetPost"]["body"] = body
                result = generate_explanation(req, model="gemma4:e4b-it-qat",
                                              ollama_url="", timeout=90, stats=True)
                self.assertEqual(result["stats"]["mode"], "evaluate")
                self.assertIs(generate.call_args.kwargs["think"], True)
                self.assertEqual(generate.call_args.kwargs["num_predict"], 2048)

        # schemaVersion=2のfollowupはコード投稿+原因質問のみthink=True、通常followupはFalse
        for target_body, question, expected_think, expected_predict in (
            ("```python\nx = 1 / 0\n```", "なぜここでエラーになるの？", True, 2048),
            ("通常の投稿本文", "具体例を一つ教えてください", False, 1024),
        ):
            with self.subTest(question=question):
                followup_job = {
                    "schemaVersion": 2,
                    "jobId": "job-followup",
                    "leaseToken": "lease-1",
                    "leaseExpiresAt": "2099-01-01T00:00:00Z",
                    "roomId": 1,
                    "postId": 42,
                    "kind": "followup",
                    "targetPost": {"id": 42, "body": target_body},
                    "parentPost": None,
                    "question": question,
                    "history": [],
                    "truncation": {
                        "targetPost": {"originalBytes": 10, "retainedBytes": 10, "omitted": False, "cut": None},
                        "parentPost": None,
                        "history": {"omittedMessages": 0, "messages": []},
                    },
                }
                result = generate_explanation(followup_job, model="gemma4:e4b-it-qat",
                                              ollama_url="", timeout=90, stats=True)
                self.assertEqual(result["stats"]["mode"], "followup")
                self.assertIs(generate.call_args.kwargs["think"], expected_think)
                self.assertEqual(generate.call_args.kwargs["num_predict"], expected_predict)

    @patch("local_llm_bots.worker.runner.generate")
    def test_other_models_keep_thinking_default(self, generate):
        from local_llm_bots.worker.runner import generate_explanation

        generate.return_value = {"message": {"content": "解説文"}}
        for model in ("gemma3:4b", "example/not-qwen3:latest", "qwen30:latest"):
            with self.subTest(model=model):
                generate_explanation(job(), model=model, ollama_url="", timeout=90)
                self.assertIsNone(generate.call_args.kwargs["think"])

    @patch("local_llm_bots.worker.runner.generate")
    def test_explicit_thinking_setting_overrides_qwen_default(self, generate):
        from local_llm_bots.worker.runner import generate_explanation

        generate.return_value = {"message": {"content": "解説文"}}
        generate_explanation(job(), model="qwen3.5:4b", ollama_url="http://localhost:11434",
                             timeout=90, think=True)
        self.assertIs(generate.call_args.kwargs["think"], True)

    @patch("local_llm_bots.worker.runner.generate")
    def test_long_explanation_retries_with_remaining_time(self, generate):
        value = job()
        value["targetPost"]["body"] = "長文" * 600
        generate.side_effect = [
            {"message": {"content": "途中"}, "done_reason": "length"},
            {"message": {"content": "完成"}, "done_reason": "stop"},
        ]
        api = Mock()
        with patch("local_llm_bots.worker.runner.time.monotonic", side_effect=[0, 60]):
            process_one(api, value, model="gemma4", ollama_url="http://localhost", timeout=90)
        first, retry = generate.call_args_list
        self.assertEqual(first.kwargs["num_predict"], 1536)
        self.assertEqual(retry.kwargs["timeout"], 30)
        self.assertLess(retry.kwargs["num_predict"], 1536)
        self.assertEqual(api.submit.call_args.args[1]["body"], "完成")

    @patch("local_llm_bots.worker.runner.generate")
    def test_truncated_answer_reports_failure(self, generate):
        generate.return_value = {"message": {"content": "途中"}, "done_reason": "length"}
        api = Mock()
        with patch("sys.stderr", io.StringIO()) as stderr:
            process_one(api, job(), model="qwen3:8b-q4_K_M", ollama_url="http://localhost:11434", timeout=90)
        self.assertEqual(generate.call_count, 2)
        self.assertIn("reason=output_limit", stderr.getvalue())
        self.assertNotIn("途中", stderr.getvalue())
        self.assertEqual(api.submit.call_args.args[1]["status"], "failed")

    def test_validate_job_image_rules(self):
        image_only = job()
        image_only["targetPost"]["body"] = ""
        image_only["targetPost"]["images"] = [{"id": 101, "mimeType": "image/webp", "width": 800, "height": 600, "sizeBytes": 1024}]
        self.assertEqual(validate_job(image_only)["targetPost"]["images"][0]["id"], 101)

        too_many = job()
        too_many["targetPost"]["images"] = [{"id": 1}, {"id": 2}, {"id": 3}]
        with self.assertRaises(ValueError):
            validate_job(too_many)

        bad_mime = job()
        bad_mime["targetPost"]["images"] = [{"id": 1, "mimeType": "image/gif"}]
        with self.assertRaises(ValueError):
            validate_job(bad_mime)

    @patch("local_llm_bots.worker.api.urllib.request.urlopen")
    def test_claim_advertises_images_and_fetch_image(self, urlopen):
        from local_llm_bots.worker.api import WorkerApi

        response = Mock()
        response.status = 200
        response.read.return_value = b"RIFFdemoWEBP"
        urlopen.return_value.__enter__.return_value = response
        api = WorkerApi("https://example.test", "secret")
        with patch("json.load", return_value=None):
            api.claim()
        claim_body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertIs(claim_body["supportsImages"], True)

        data = api.fetch_image("job/1", 101)
        self.assertEqual(data, b"RIFFdemoWEBP")
        fetch_req = urlopen.call_args.args[0]
        self.assertTrue(fetch_req.full_url.endswith("/api/bot-worker/jobs/job%2F1/images/101"))

    @patch("local_llm_bots.worker.runner.generate")
    def test_image_posts_and_followup_attach_images_once(self, generate):
        import base64
        from local_llm_bots.worker.runner import fit_context

        generate.return_value = {"message": {"content": "画像の説明"}, "done_reason": "stop"}
        api = Mock()
        api.fetch_image.return_value = b"webp-bytes"

        # 画像＋質問（「なにこれ？」）
        question_job = job()
        question_job["parentPost"] = None
        question_job["targetPost"]["body"] = "なにこれ？"
        question_job["targetPost"]["images"] = [{"id": 55, "mimeType": "image/webp"}]
        process_one(api, question_job, model="gemma4:e4b-it-qat", ollama_url="http://127.0.0.1:11434", timeout=90)
        sent_messages = generate.call_args.args[0]
        self.assertEqual(sent_messages[1]["images"], [base64.b64encode(b"webp-bytes").decode("ascii")])
        self.assertIn("添付画像の内容も踏まえ", sent_messages[1]["content"])

        # 画像のみ（本文空）
        image_only_job = job()
        image_only_job["parentPost"] = None
        image_only_job["targetPost"]["body"] = ""
        image_only_job["targetPost"]["images"] = [{"id": 56, "mimeType": "image/webp"}]
        process_one(api, image_only_job, model="gemma4:e4b-it-qat", ollama_url="http://127.0.0.1:11434", timeout=90)
        self.assertIn("添付された画像の内容を", generate.call_args.args[0][1]["content"])

        # schemaVersion=2のfollowupでは元投稿メッセージ(messages[1])にだけ画像を添付
        followup_job = {
            "schemaVersion": 2,
            "jobId": "job-img-followup",
            "leaseToken": "lease-1",
            "leaseExpiresAt": "2099-01-01T00:00:00Z",
            "roomId": 1,
            "postId": 42,
            "kind": "followup",
            "targetPost": {"id": 42, "body": "なにこれ？", "images": [{"id": 55}]},
            "parentPost": None,
            "question": "右上の文字は？",
            "history": [{"role": "assistant", "content": "案内板です。"}],
            "truncation": {},
        }
        process_one(api, followup_job, model="gemma4:e4b-it-qat", ollama_url="http://127.0.0.1:11434", timeout=90)
        followup_messages = generate.call_args.args[0]
        self.assertIn("images", followup_messages[1])
        self.assertNotIn("images", followup_messages[2])
        self.assertNotIn("images", followup_messages[3])

        # fit_contextは画像分のトークン予算を差し引く
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "target"},
            {"role": "user", "content": "old-q " * 40},
            {"role": "assistant", "content": "old-a " * 40},
            {"role": "user", "content": "new-q"},
        ]
        self.assertEqual(len(fit_context(msgs, 1600, 200, image_count=0)), 5)
        self.assertLess(len(fit_context(msgs, 1600, 200, image_count=1)), 5)

    @patch("local_llm_bots.worker.runner.generate")
    def test_image_fetch_failure_reports_failed(self, generate):
        from local_llm_bots.worker.api import ApiError

        api = Mock()
        api.fetch_image.side_effect = ApiError("API HTTP 404")
        img_job = job()
        img_job["targetPost"]["images"] = [{"id": 99}]
        with patch("sys.stderr", io.StringIO()) as stderr:
            process_one(api, img_job, model="gemma4:e4b-it-qat", ollama_url="http://127.0.0.1:11434", timeout=90)
        generate.assert_not_called()
        self.assertIn("reason=image_fetch_error", stderr.getvalue())
        self.assertEqual(api.submit.call_args.args[1], {"status": "failed", "errorCode": "generation_failed"})

    def test_generation_failure_reports_network_reason(self):
        for error, reason in [(TimeoutError(), "timeout"), (OSError(), "connection_error")]:
            with self.subTest(error=type(error).__name__):
                api = Mock()
                with patch("local_llm_bots.worker.runner.generate", side_effect=error), \
                        patch("sys.stderr", io.StringIO()) as stderr:
                    process_one(api, job(), model="test", ollama_url="", timeout=90)
                self.assertIn(f"reason={reason}", stderr.getvalue())
                self.assertEqual(api.submit.call_args.args[1], {
                    "status": "failed", "errorCode": "generation_failed",
                })

    @patch("local_llm_bots.worker.runner.generate", side_effect=ValueError("回答本文が空です"))
    def test_empty_answer_logs_reason(self, generate):
        with patch("sys.stderr", io.StringIO()) as stderr:
            process_one(Mock(), job(), model="example", ollama_url="", timeout=90)
        self.assertIn("reason=empty_content", stderr.getvalue())

    @patch("local_llm_bots.worker.runner.generate", side_effect=ValueError("private input"))
    def test_unknown_error_does_not_log_private_message(self, generate):
        with patch("sys.stderr", io.StringIO()) as stderr:
            process_one(Mock(), job(), model="example", ollama_url="", timeout=90)
        self.assertIn("reason=invalid_response", stderr.getvalue())
        self.assertNotIn("private input", stderr.getvalue())

    def test_submit_retries_same_result_then_stops(self):
        api = Mock()
        api.submit.side_effect = ApiError("通信失敗")
        with self.assertRaises(ApiError):
            process_one(api, job(), model="gemma3:4b", ollama_url="", timeout=90,
                        fixed_response="固定文", sleep=lambda _: None)
        self.assertEqual(api.submit.call_count, 3)
        self.assertEqual(api.submit.call_args_list[0].args[1], api.submit.call_args_list[2].args[1])

    def test_expired_job_does_not_generate_or_submit(self):
        value = job()
        value["leaseExpiresAt"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        api = Mock()
        process_one(api, value, model="gemma3:4b", ollama_url="", timeout=90)
        api.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
