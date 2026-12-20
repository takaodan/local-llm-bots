import json
import os
import re
from typing import Optional
import urllib.request


DEFAULT_MODEL = "gemma4:e4b-it-qat"
DEFAULT_NUM_CTX = 16384
DEFAULT_URL = "http://127.0.0.1:11434"


def configured_model() -> str:
    return os.getenv("OLLAMA_MODEL", "").strip() or DEFAULT_MODEL


def configured_url() -> str:
    return os.getenv("OLLAMA_URL", "").strip() or DEFAULT_URL


def is_thinking_model(model: str) -> bool:
    # 配布元の名前空間を除き、GGUF のリポジトリ名も系列名として判定
    name = model.strip().rsplit("/", 1)[-1].lower()
    return bool(re.match(r"^(?:qwen3(?:\.5)?|gemma4)(?:$|[:-])", name))


def configured_num_ctx(value: Optional[int] = None) -> int:
    if value is None:
        raw = os.getenv("OLLAMA_NUM_CTX", "").strip()
        try:
            value = int(raw) if raw else DEFAULT_NUM_CTX
        except ValueError as error:
            raise ValueError("OLLAMA_NUM_CTX には正の整数を指定してください") from error
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("OLLAMA_NUM_CTX には正の整数を指定してください")
    return value


def generate(
    messages: list[dict[str, str]],
    *,
    model: Optional[str] = None,
    num_ctx: Optional[int] = None,
    base_url: Optional[str] = None,
    timeout: float = 120,
    num_predict: int = 200,
    temperature: Optional[float] = None,
    repeat_penalty: Optional[float] = None,
    seed: Optional[int] = None,
    think: Optional[bool] = None,
    allow_empty_on_limit: bool = False,
) -> dict:
    """会話履歴を送り、回答と測定情報を返す"""
    base_url = (base_url or "").strip() or configured_url()
    payload = {
        "model": (model or "").strip() or configured_model(),
        "messages": messages,
        "stream": False,
        "options": {
            "num_ctx": configured_num_ctx(num_ctx),
            "num_predict": num_predict,
        },
    }
    if temperature is not None:
        payload["options"]["temperature"] = temperature
    if repeat_penalty is not None:
        payload["options"]["repeat_penalty"] = repeat_penalty
    if seed is not None:
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed には整数を指定してください")
        payload["options"]["seed"] = seed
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
