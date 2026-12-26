from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

from scripts.benchmark_common import chat_request, read_chat_result, write_jsonl


class BenchmarkCommonTests(unittest.TestCase):
    def test_benchmark_entry_points(self):
        root = Path(__file__).resolve().parents[1]
        scripts = root / "scripts"
        names = (
            "benchmark_assistant", "benchmark_attention", "benchmark_context_limit",
            "benchmark_explain", "benchmark_explanation_quality", "benchmark_followup_cache",
            "benchmark_worker_history", "evaluate_benchmark",
        )
        with tempfile.TemporaryDirectory() as outside:
            for name in names:
                for cwd, args in (
                    (outside, [str(scripts / f"{name}.py")]),
                    (root, ["-m", f"scripts.{name}"]),
                ):
                    with self.subTest(args=args):
                        result = subprocess.run(
                            [sys.executable, "-E", *args, "--help"],
                            cwd=cwd, capture_output=True, text=True, timeout=10,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)

    def test_jsonl_preserves_missing_null_zero_and_embedded_newline(self):
        output = io.StringIO()
        output.flush = Mock()
        row = {"answer": "回答\n次の行", "cached": 0, "duration": None}
        write_jsonl(output, row)
        output.flush.assert_called_once_with()
        self.assertEqual(
            output.getvalue(),
            '{"answer": "回答\\n次の行", "cached": 0, "duration": null}\n',
        )

    def test_raw_http_keeps_empty_answer_and_measurements(self):
        payload = {"messages": [{"role": "user", "content": "計測"}], "stream": False}
        result = {
            "message": {"content": ""},
            "done_reason": "length",
            "prompt_eval_cached_count": 0,
            "eval_duration": 123456789,
        }
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                received.append((self.path, self.headers["Content-Type"], body))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

            def log_message(self, format, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.timeout = 3
            thread = threading.Thread(target=server.handle_request)
            thread.start()
            try:
                request = chat_request(f"http://127.0.0.1:{server.server_port}", payload)
                self.assertEqual(read_chat_result(request, timeout=3), result)
            finally:
                thread.join()
        self.assertEqual(received, [("/api/chat", "application/json", json.dumps(payload).encode())])
