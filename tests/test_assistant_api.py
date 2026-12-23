from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import MagicMock, patch

from local_llm_bots.assistant.chat import events
from local_llm_bots.assistant.persona import Settings, load_persona
from local_llm_bots.assistant.server import AssistantServer, Handler, produce, relay
from local_llm_bots.assistant.__main__ import main
from local_llm_bots.assistant.validation import validate


MESSAGES = [{"role": "user", "content": "こんにちは"}]


def delayed(pipe, settings, messages):
    pipe.send(("delta", {"content": "開始"}))
    time.sleep(10)


def completed(pipe, settings, messages):
    pipe.send(("delta", {"content": "回答"}))
    pipe.send(("done", {"reason": "stop"}))


class AssistantTests(unittest.TestCase):
    def test_persona_required_and_ordered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ValueError):
                load_persona(root)
            (root / "system.md").write_text("system", encoding="utf-8")
            (root / "profile.md").write_text("ignored", encoding="utf-8")
            self.assertEqual(load_persona(root), "system")
            knowledge = root / "knowledge"
            knowledge.mkdir()
            for name in ("pricing.md", "manual.md", ".hidden.md", "notes.txt"):
                (knowledge / name).write_text(name, encoding="utf-8")
            (knowledge / "link.md").symlink_to(root / "profile.md")
            nested = knowledge / "nested"
            nested.mkdir()
            (nested / "extra.md").write_text("ignored", encoding="utf-8")
            self.assertEqual(load_persona(root), "system\n\nmanual.md\n\npricing.md")
            (knowledge / "large.md").write_bytes(b"x" * 32769)
            with self.assertRaises(ValueError):
                load_persona(root)

    @patch.dict(os.environ, ASSISTANT_PERSONA_DIR="examples/personas/default", clear=True)
    def test_environment(self):
        self.assertFalse(Settings.load().think)
        os.environ.update(
            ASSISTANT_THINK="true",
            ASSISTANT_MAX_INPUT_CHARS="2000",
            ASSISTANT_MAX_ASSISTANT_CHARS="4000",
            ASSISTANT_MAX_BODY_BYTES="65536",
            ASSISTANT_MAX_HISTORY="20",
        )
        settings = Settings.load()
        self.assertTrue(settings.think)
        self.assertEqual(settings.body_bytes, 65536)
        user = {"role": "user", "content": "a" * 2000}
        answer = {"role": "assistant", "content": "b" * 4000}
        for messages in ([user, answer, user], (MESSAGES + [dict(answer, content="ok")]) * 10 + MESSAGES):
            self.assertEqual(validate({"messages": messages}, settings), messages)
        with self.assertRaisesRegex(ValueError, "入力上限"):
            validate({"messages": [user, answer] * 10 + [user]}, settings)
        for key, value in (
            ("THINK", "yes"), ("MAX_HISTORY", "19"), ("MAX_HISTORY", "22"),
            ("MAX_INPUT_CHARS", "2001"), ("MAX_ASSISTANT_CHARS", "4001"),
            ("MAX_BODY_BYTES", "65537"),
        ):
            with self.subTest(key=key), patch.dict(os.environ, {"ASSISTANT_" + key: value}):
                with self.assertRaises(ValueError):
                    Settings.load()

    def test_history(self):
        settings = Settings("案内")
        pair = MESSAGES + [{"role": "assistant", "content": "はい"}]
        full = pair * 3 + MESSAGES
        self.assertEqual(validate({"messages": full}, settings), full)
        for invalid in (
            [], pair, pair + full, MESSAGES * 3,
            [{"role": "system", "content": "設定"}],
            [{"role": "user", "content": "あ" * 301}],
            [{"role": "user", "content": " ", "extra": True}],
        ):
            with self.assertRaises(ValueError):
                validate({"messages": invalid}, settings)

    @patch("local_llm_bots.assistant.chat.generate_stream")
    def test_only_content_and_metrics(self, generate):
        def chunks():
            yield {"done": False, "message": {"thinking": "内部", "content": ""}}
            yield {"done": True, "message": {"content": "回答"}, "done_reason": "length",
                   "load_duration": 1500000, "eval_count": 3}

        generate.return_value = chunks()
        delta, done = events(Settings("案内"), MESSAGES)
        self.assertEqual(delta, ("delta", {"content": "回答"}))
        self.assertEqual(done[1]["reason"], "length")
        self.assertEqual(done[1]["load_duration_ms"], 1.5)
        self.assertNotIn("prompt_eval_cached_count", done[1])
        self.assertIs(generate.call_args.kwargs["think"], False)
        generate.return_value = chunks()
        output = list(events(Settings("案内", think=True), MESSAGES))
        self.assertIs(generate.call_args.kwargs["think"], True)
        self.assertNotIn("内部", str(output))
        self.assertEqual(output[0], delta)
        self.assertEqual(generate.call_args.args[0][0], {"role": "system", "content": "案内"})

    @patch("local_llm_bots.assistant.server.events")
    def test_closed_parent_pipe(self, events):
        for failure in (None, TimeoutError(), ValueError()):
            events.side_effect = failure
            events.return_value = [("delta", {"content": "回答"})]
            pipe = MagicMock()
            pipe.send.side_effect = BrokenPipeError()
            produce(pipe, Settings("案内"), MESSAGES)
            pipe.send.assert_called_once()

    def test_interrupted_body(self):
        for error in (TimeoutError(), ConnectionResetError()):
            handler = MagicMock()
            handler.path = "/chat"
            handler.server.settings = Settings("案内")
            handler.server.auth = "Bearer test"
            handler.headers.get_all.side_effect = [["Bearer test"], ["42"]]
            handler.headers.get_content_type.return_value = "application/json"
            handler.rfile.read.side_effect = error
            Handler.do_POST(handler)
            handler.rfile.read.assert_called_once_with(42)
            handler.server.inference.acquire.assert_not_called()
            handler.reply.assert_not_called()

    @patch.dict(os.environ, ASSISTANT_BIND_HOST="::")
    @patch("sys.argv", ["assistant"])
    @patch("sys.stderr")
    @patch.object(Settings, "load", return_value=Settings("案内"))
    def test_ipv6_wildcard_rejected(self, load, stderr):
        with self.assertRaises(SystemExit) as error:
            main()
        self.assertEqual(error.exception.code, 2)

    def test_disconnect(self):
        client, peer = socket.socketpair()
        with client, peer:
            stream = relay(client, Settings("案内"), MESSAGES, delayed)
            self.assertEqual(next(stream)[0], "delta")
            peer.close()
            self.assertEqual(list(stream), [])

    def test_deadline(self):
        client, peer = socket.socketpair()
        with client, peer:
            result = list(relay(client, Settings("案内", timeout=1), MESSAGES, delayed))
            self.assertEqual(result[-1], ("error", {"code": "timeout"}))


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = AssistantServer(("127.0.0.1", 0), Settings("案内"), "test")
        cls.thread = Thread(target=cls.server.serve_forever)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def request(self, body=None, token="test"):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        self.addCleanup(connection.close)
        if body is None:
            connection.request("GET", "/health")
        else:
            connection.request("POST", "/chat", json.dumps(body), {
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            })
        response = connection.getresponse()
        return response.status, response.read().decode()

    def test_http_half_close_and_next_request(self):
        body = json.dumps({"messages": MESSAGES}).encode()
        headers = (
            "POST /chat HTTP/1.0\r\n"
            "Authorization: Bearer test\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        )

        def respond(client, settings, messages):
            return relay(client, settings, messages, completed)

        with patch("local_llm_bots.assistant.server.relay", respond):
            with socket.create_connection(self.server.server_address, timeout=5) as client:
                client.sendall(headers.encode() + body)
                client.shutdown(socket.SHUT_WR)
                with client.makefile("rb") as response:
                    text = response.read().decode()
            self.assertIn(": keep-alive", text)
            self.assertIn('event: delta\ndata: {"content": "回答"}', text)
            self.assertIn("event: done", text)
            self.assertEqual(self.request({"messages": MESSAGES})[0], 200)

    def test_checks_before_inference(self):
        body = {"messages": MESSAGES}
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.request(body, "other")[0], 401)
        self.assertEqual(self.request(dict(body, model="other"))[0], 400)
        self.assertEqual(self.request("x" * 16384)[0], 413)
        with patch.object(self.server, "settings", Settings("案内", body_bytes=10)):
            self.assertEqual(self.request(body)[0], 413)
        with self.server.inference:
            self.assertEqual(self.request(body)[0], 503)

    @patch("local_llm_bots.assistant.server.relay")
    def test_stream_and_release(self, mock):
        def chunks(*args):
            yield "delta", {"content": "回答\n次"}
            yield "error", {"code": "generation_failed"}

        mock.side_effect = chunks
        for _ in range(2):
            status, text = self.request({"messages": MESSAGES})
            self.assertEqual(status, 200)
            self.assertIn('event: delta\ndata: {"content": "回答\\n次"}\n\n', text)
            self.assertIn("event: error", text)
