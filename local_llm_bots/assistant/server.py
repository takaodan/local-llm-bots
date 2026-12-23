import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
from multiprocessing.connection import wait
import socket
import threading
import time

from .chat import events
from .validation import validate


def send_item(pipe, item):
    try:
        pipe.send(item)
    except ConnectionError:
        return False
    return True


def produce(pipe, settings, messages):
    with pipe:
        try:
            for item in events(settings, messages):
                if not send_item(pipe, item):
                    return
        except TimeoutError:
            send_item(pipe, ("error", {"code": "timeout"}))
        except (OSError, ValueError):
            send_item(pipe, ("error", {"code": "generation_failed"}))


def relay(client, settings, messages, producer=produce):
    # 上流の読み取りが止まっても切断・期限を検出できるよう推論通信を子プロセスに分離
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    process = context.Process(target=producer, args=(writer, settings, messages))
    started = time.monotonic()
    deadline = started + settings.timeout
    # 思考中は本文が届かないため、思考有効時は初回も全体期限を適用
    limit = deadline if settings.think else min(deadline, started + 40)
    with reader, writer:
        process.start()
        writer.close()
        watched = [client, reader]
        try:
            while True:
                remaining = limit - time.monotonic()
                # EOF後は送信側だけを閉じた相手にも応答を継続。無通信時はSSEコメントで接続確認
                interval = remaining if client in watched else min(remaining, 2)
                ready = wait(watched, max(0, interval))
                if time.monotonic() >= limit:
                    yield "error", {"code": "timeout"}
                    return
                if client in ready or not ready:
                    try:
                        if client in ready:
                            if client.recv(1, socket.MSG_PEEK):
                                # 同一接続の追加リクエストは非対応
                                return
                            watched.remove(client)
                        client.sendall(b": keep-alive\n\n")
                    except (ConnectionError, TimeoutError):
                        return
                    if reader not in ready:
                        continue
                try:
                    event, data = reader.recv()
                except EOFError:
                    yield "error", {"code": "generation_failed"}
                    return
                yield event, data
                if event != "delta":
                    return
                limit = deadline
        finally:
            if process.is_alive():
                process.kill()
            process.join()
            process.close()


class AssistantServer(ThreadingHTTPServer):
    def __init__(self, address, settings, token):
        if not token or not token.isascii() or not token.isprintable() or token.strip() != token:
            raise ValueError("ASSISTANT_API_TOKEN が不正です")
        self.auth = "Bearer " + token
        self.settings = settings
        self.slots = threading.BoundedSemaphore(8)
        self.inference = threading.BoundedSemaphore(1)
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(5)
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # URL・リクエスト内容の記録を抑止
        pass

    def reply(self, status, code):
        body = json.dumps({"status": code}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, "ok")
        else:
            self.reply(404, "not_found")

    def do_POST(self):
        if self.path != "/chat":
            return self.reply(404, "not_found")
        auth = self.headers.get_all("Authorization", [])
        if len(auth) != 1 or not hmac.compare_digest(auth[0].encode(), self.server.auth.encode()):
            return self.reply(401, "unauthorized")
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, "unsupported_media_type")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or "Transfer-Encoding" in self.headers:
            return self.reply(400, "invalid_length")
        try:
            size = int(lengths[0])
            if not 0 < size <= self.server.settings.body_bytes:
                return self.reply(413, "invalid_size")
            body = self.rfile.read(size)
            if len(body) != size:
                return
            messages = validate(json.loads(body.decode("utf-8")), self.server.settings)
        except (ConnectionError, TimeoutError):
            return
        except (ValueError, RecursionError):
            return self.reply(400, "invalid_input")

        if not self.server.inference.acquire(blocking=False):
            return self.reply(503, "busy")
        stream = relay(self.connection, self.server.settings, messages)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            for event, data in stream:
                payload = json.dumps(data, ensure_ascii=False)
                self.wfile.write(f"event: {event}\ndata: {payload}\n\n".encode())
                self.wfile.flush()
        except (ConnectionError, TimeoutError):
            pass
        finally:
            stream.close()
            self.server.inference.release()
