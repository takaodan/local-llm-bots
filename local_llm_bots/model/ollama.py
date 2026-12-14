import json
import os
from typing import Optional
import urllib.request


def generate(
    messages: list[dict[str, str]],
    *,
    model: str = "gemma3:4b",
    base_url: str = "http://127.0.0.1:11434",
    timeout: float = 120,
    num_predict: int = 200,
    temperature: Optional[float] = None,
    repeat_penalty: Optional[float] = None,
    think: Optional[bool] = None,
    allow_empty_on_limit: bool = False,
) -> dict:
    """会話履歴を送り、回答と測定情報を返す"""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "num_ctx": int(os.getenv("OLLAMA_NUM_CTX", "4096")),
            "num_predict": num_predict,
        },
    }
    if temperature is not None:
        payload["options"]["temperature"] = temperature
    if repeat_penalty is not None:
        payload["options"]["repeat_penalty"] = repeat_penalty
    if think is not None:
        payload["think"] = think
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        result = json.load(response)

    if not isinstance(result, dict):
        raise ValueError("応答がJSONオブジェクトではありません")

    message = result.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise ValueError("回答本文の形式が不正です")
    if not message["content"].strip() and not (allow_empty_on_limit and result.get("done_reason") == "length"):
        raise ValueError("回答本文が空です")
    if result.get("done") is not True:
        raise ValueError("生成が完了していません")

    return result
