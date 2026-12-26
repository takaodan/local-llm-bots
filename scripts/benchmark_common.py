"""ベンチマークの記録と、未加工の Ollama 応答を測る実験用の通信処理。"""

import json
from typing import TextIO
import urllib.request


def write_jsonl(output: TextIO, row: dict) -> None:
    """長時間の計測を途中で止めても完了済みの行を残す。"""
    output.write(json.dumps(row, ensure_ascii=False) + "\n")
    output.flush()


def chat_request(base_url: str, payload: dict) -> urllib.request.Request:
    # 要求の組み立てを計測区間の外に置けるよう送信と分離
    return urllib.request.Request(
        base_url + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )


def read_chat_result(request: urllib.request.Request, *, timeout: float) -> dict:
    # 境界試験で空回答や途中終了も観測できるよう全項目を保持
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)
