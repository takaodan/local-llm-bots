import json
import os
import re
from typing import Generator, Optional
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


def _chat_request(
    messages: list[dict[str, str]],
    *,
    model: Optional[str] = None,
    num_ctx: Optional[int] = None,
    base_url: Optional[str] = None,
    stream: bool,
    num_predict: int = 200,
    temperature: Optional[float] = None,
    repeat_penalty: Optional[float] = None,
    seed: Optional[int] = None,
    think: Optional[bool] = None,
) -> urllib.request.Request:
    base_url = (base_url or "").strip() or configured_url()
    payload = {
        "model": (model or "").strip() or configured_model(),
        "messages": messages,
        "stream": stream,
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
    return urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )


def _response_object(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("応答がJSONオブジェクトではありません")
    return value


def _response_content(response: dict) -> str:
    message = response.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise ValueError("回答本文の形式が不正です")
    return message["content"]


def _validate_output(final: dict, *, has_content: bool, allow_empty_on_limit: bool) -> None:
    # 再試行を判断する呼び出し元に限り、出力上限による空回答を許可
    if has_content or (allow_empty_on_limit and final.get("done_reason") == "length"):
        return
    raise ValueError("回答本文が空です")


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
    request = _chat_request(
        messages, model=model, num_ctx=num_ctx, base_url=base_url,
        stream=False, num_predict=num_predict, temperature=temperature,
        repeat_penalty=repeat_penalty, seed=seed, think=think,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        result = _response_object(json.load(response))

    content = _response_content(result)
    _validate_output(
        result,
        has_content=bool(content.strip()),
        allow_empty_on_limit=allow_empty_on_limit,
    )
    if result.get("done") is not True:
        raise ValueError("生成が完了していません")

    return result


def generate_stream(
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
) -> Generator[dict, None, None]:
    """Ollamaの応答を最終計測値付きの完了チャンクまで順に返す。

    途中で読み取りをやめる場合は呼び出し側で close() を実行。
    timeout は通信の待ち時間に適用。生成全体の期限は呼び出し側で管理。
    """
    request = _chat_request(
        messages, model=model, num_ctx=num_ctx, base_url=base_url,
        stream=True, num_predict=num_predict, temperature=temperature,
        repeat_penalty=repeat_penalty, seed=seed, think=think,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        has_content = False
        for line in response:
            if not line.strip():
                continue
            chunk = _response_object(json.loads(line))
            if "error" in chunk:
                raise ValueError("ストリーミング生成に失敗しました")
            if not isinstance(chunk.get("done"), bool):
                raise ValueError("生成完了フラグが不正です")

            # 先に本文が届いた場合も、後続チャンクの形式を毎回検証
            content = _response_content(chunk)
            has_content = has_content or bool(content.strip())
            if chunk["done"]:
                _validate_output(
                    chunk,
                    has_content=has_content,
                    allow_empty_on_limit=allow_empty_on_limit,
                )
                break
            yield chunk
        else:
            raise ValueError("生成が完了していません")

    # 完了通知の前に上流接続を解放
    yield chunk
