import io
import json
import unittest
from unittest.mock import patch

from local_llm_bots.model.ollama import generate, generate_stream


def encode_chunk(content, done=False, **fields):
    chunk = {"message": {"content": content}, "done": done, **fields}
    return (json.dumps(chunk, ensure_ascii=False) + "\n").encode("utf-8")


class OllamaStreamTests(unittest.TestCase):
    def setUp(self):
        opener = patch("local_llm_bots.model.ollama.urllib.request.urlopen")
        self.urlopen = opener.start()
        self.addCleanup(opener.stop)
        self.messages = [{"role": "user", "content": "こんにちは"}]

    def test_stream_matches_batch_request_except_stream_flag(self):
        options = dict(
            model="test-model", num_ctx=4096, num_predict=128,
            temperature=0.6, repeat_penalty=1.1, seed=0, think=False,
            timeout=12, base_url="http://example.invalid/",
        )
        final = encode_chunk("回答", True)
        self.urlopen.side_effect = [io.BytesIO(final), io.BytesIO(final)]
        batch = generate(self.messages, **options)
        self.assertEqual(list(generate_stream(self.messages, **options)), [batch])
        first, second = self.urlopen.call_args_list
        expected = json.loads(first.args[0].data)
        self.assertIs(expected["stream"], False)
        expected["stream"] = True
        self.assertEqual(json.loads(second.args[0].data), expected)
        self.assertIs(expected["think"], False)
        self.assertEqual(second.args[0].full_url, "http://example.invalid/api/chat")
        self.assertEqual(second.kwargs["timeout"], 12)

    def test_batch_and_stream_report_the_same_content_errors(self):
        for payload, reason in (
            (b"[]", "応答がJSONオブジェクトではありません"),
            (encode_chunk(None, True), "回答本文の形式が不正です"),
            (encode_chunk("  ", True), "回答本文が空です"),
        ):
            for stream in (False, True):
                with self.subTest(stream=stream, reason=reason):
                    response = io.BytesIO(payload)
                    self.urlopen.return_value = response
                    with self.assertRaisesRegex(ValueError, reason):
                        if stream:
                            list(generate_stream(self.messages))
                        else:
                            generate(self.messages)
                    self.assertTrue(response.closed)

    def test_stream_validates_intermediate_content_after_first_delta(self):
        response = io.BytesIO(
            encode_chunk("先頭") + encode_chunk(None) + encode_chunk("完了", True)
        )
        self.urlopen.return_value = response
        stream = generate_stream(self.messages)
        self.assertEqual(next(stream)["message"]["content"], "先頭")
        with self.assertRaisesRegex(ValueError, "回答本文の形式が不正です"):
            next(stream)
        self.assertTrue(response.closed)

    def test_incremental_read_preserves_spaces_and_final_metrics(self):
        first = encode_chunk("こんにちは")
        final = encode_chunk("", True, done_reason="stop", eval_count=3, load_duration=42)
        response = io.BytesIO(first + b"\n" + encode_chunk(" ") + final)
        self.urlopen.return_value = response
        stream = generate_stream(self.messages)
        self.assertEqual(next(stream)["message"]["content"], "こんにちは")
        self.assertEqual(response.tell(), len(first))
        self.assertEqual(next(stream)["message"]["content"], " ")
        self.assertEqual(next(stream), json.loads(final))
        self.assertTrue(response.closed)
        self.assertEqual(list(stream), [])

    def test_close_before_done_releases_connection(self):
        response = io.BytesIO(encode_chunk("途中"))
        self.urlopen.return_value = response
        stream = generate_stream(self.messages)
        next(stream)
        stream.close()
        self.assertTrue(response.closed)

    def test_invalid_or_interrupted_stream_closes_connection(self):
        for suffix in (
            b"", b"invalid\n", b"[]\n", b'{"error":"failed"}\n',
            b'{"done":true}\n', encode_chunk(None, True), encode_chunk("", "false"),
        ):
            with self.subTest(suffix=suffix):
                response = io.BytesIO(encode_chunk("途中") + suffix)
                self.urlopen.return_value = response
                stream = generate_stream(self.messages)
                next(stream)
                with self.assertRaises(ValueError):
                    next(stream)
                self.assertTrue(response.closed)

    def test_empty_output_only_allowed_for_explicit_length_limit(self):
        for reason, allow in (("stop", True), ("length", False)):
            self.urlopen.return_value = io.BytesIO(encode_chunk(" ", True, done_reason=reason))
            with self.assertRaisesRegex(ValueError, "回答本文が空"):
                list(generate_stream(self.messages, allow_empty_on_limit=allow))
        final = encode_chunk("", True, done_reason="length")
        self.urlopen.return_value = io.BytesIO(final)
        self.assertEqual(list(generate_stream(self.messages, allow_empty_on_limit=True)), [json.loads(final)])
