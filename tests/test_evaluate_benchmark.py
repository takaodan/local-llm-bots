import io
import json
import unittest
from unittest.mock import patch
import urllib.error

from scripts.evaluate_benchmark import (
    RequestPacer,
    anonymize,
    safe_http_error,
    score_row,
    score_with_fallback,
)


class EvaluationTests(unittest.TestCase):
    def test_anonymize_replaces_common_identifiers(self):
        value = anonymize("連絡先 user@example.com https://example.com/a @sample_user 090-1234-5678")
        self.assertNotIn("user@example.com", value)
        self.assertNotIn("https://example.com/a", value)
        self.assertNotIn("@sample_user", value)
        self.assertNotIn("090-1234-5678", value)
        self.assertEqual(value.count("["), 4)

    def test_http_error_details_hide_api_key(self):
        error = urllib.error.HTTPError(
            "https://example.test", 403, "Forbidden", {},
            io.BytesIO(b'{"message":"invalid key test-secret"}'),
        )
        detail = safe_http_error(error, api_key="test-secret")
        self.assertIn("invalid key [REDACTED]", detail)
        self.assertNotIn("test-secret", detail)

    @patch("scripts.evaluate_benchmark.time.sleep")
    @patch("scripts.evaluate_benchmark.time.monotonic", side_effect=[10, 12, 25])
    def test_request_pacer_applies_interval_between_all_calls(self, monotonic, sleep):
        pacer = RequestPacer(interval=15)
        pacer.wait()
        pacer.wait()
        sleep.assert_called_once_with(13)

    @patch("scripts.evaluate_benchmark.random.uniform", return_value=0)
    @patch("scripts.evaluate_benchmark.time.sleep")
    @patch("scripts.evaluate_benchmark.urllib.request.urlopen")
    def test_service_unavailable_uses_longer_backoff(self, urlopen, sleep, _uniform):
        urlopen.side_effect = urllib.error.HTTPError(
            "https://example.test", 503, "Unavailable", {}, None,
        )
        with self.assertRaises(urllib.error.HTTPError):
            score_row({"post": "投稿", "answer": "回答"},
                      api_key="test-key", model="test-model", timeout=1, retries=2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 10])
        self.assertEqual(urlopen.call_count, 3)

    @patch("scripts.evaluate_benchmark.score_row")
    def test_fallback_model_is_used_after_primary_overload(self, score_row_mock):
        score_row_mock.side_effect = [
            urllib.error.HTTPError("https://example.test", 503, "Unavailable", {}, None),
            {"directness": 4, "faithfulness": 4, "clarity": 4, "completeness": 4,
             "overall": 4.0, "rationale": "適切"},
        ]
        model, result = score_with_fallback(
            {"post": "投稿", "answer": "回答"}, api_key="test-key",
            models=["primary", "backup"], timeout=1, retries=0,
        )
        self.assertEqual(model, "backup")
        self.assertEqual(result["overall"], 4.0)
        self.assertEqual([call.kwargs["model"] for call in score_row_mock.call_args_list],
                         ["primary", "backup"])

    @patch("scripts.evaluate_benchmark.urllib.request.urlopen")
    def test_score_row_returns_validated_scores(self, urlopen):
        body = {
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "directness": 4,
                "faithfulness": 5,
                "clarity": 3,
                "completeness": 4,
                "overall": 4,
                "rationale": "概ね適切",
            })}]}}]
        }
        urlopen.return_value = io.BytesIO(json.dumps(body).encode("utf-8"))
        result = score_row({"post": "投稿", "answer": "回答"},
                           api_key="test-key", model="test-model", timeout=10)
        self.assertEqual(result["overall"], 4.0)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("X-goog-api-key"), "test-key")

    @patch("scripts.evaluate_benchmark.urllib.request.urlopen")
    def test_score_row_rejects_invalid_scores(self, urlopen):
        body = {"candidates": [{"content": {"parts": [{"text": json.dumps({
            "directness": 7,
            "faithfulness": 5,
            "clarity": 3,
            "completeness": 4,
            "rationale": "不正な値",
        })}]}}]}
        urlopen.return_value = io.BytesIO(json.dumps(body).encode("utf-8"))
        with self.assertRaises(ValueError):
            score_row({"post": "投稿", "answer": "回答"},
                      api_key="test-key", model="test-model", timeout=10)

    @patch("scripts.evaluate_benchmark.time.sleep")
    @patch("scripts.evaluate_benchmark.urllib.request.urlopen")
    def test_score_row_retries_rate_limit(self, urlopen, sleep):
        body = {"candidates": [{"content": {"parts": [{"text": json.dumps({
            "directness": 4,
            "faithfulness": 5,
            "clarity": 3,
            "completeness": 4,
            "rationale": "概ね適切",
        })}]}}]}
        rate_limit = urllib.error.HTTPError(
            "https://example.test", 429, "Too Many Requests", {"Retry-After": "2"}, None,
        )
        urlopen.side_effect = [rate_limit, io.BytesIO(json.dumps(body).encode("utf-8"))]
        score_row({"post": "投稿", "answer": "回答"},
                  api_key="test-key", model="test-model", timeout=10)
        sleep.assert_called_once_with(2.0)
        self.assertEqual(urlopen.call_count, 2)


if __name__ == "__main__":
    unittest.main()
