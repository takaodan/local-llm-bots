"""解説ジョブを取得し、Ollamaの完成結果をAPIへ返す。"""

import argparse
import base64
from datetime import datetime, timezone
import json
import os
import re
import sys
import time
import urllib.error

from ..model.ollama import generate
from ..model.prompts import attach_images, messages_for_mode, requires_thinking, resolve_job_mode
from .api import ApiError, WorkerApi
from .evaluation_log import evaluation_record

# 実測(512x384で+90, 1280x720で+407)に対し安全側の見積もりを確保
IMAGE_TOKEN_BUDGET = 768


def output_limit(mode, body, think):
    if think:
        return 2048
    if mode == "followup":
        return 1024
    if mode not in ("explain", "general_topic"):
        return 550
    # 長文と分岐の多いコードでは、例外条件まで説明できる枠を確保
    if len(body) >= 1000 or len(re.findall(r"\b(?:if|elif|case|return)\b", body)) >= 4:
        return 1536
    return 1024


def fit_context(messages, context, output, image_count=0):
    # トークナイザー非依存の概算。日本語は1文字、その他はUTF-8バイト数で見積もり
    def cost(message):
        text = message["content"]
        compact = re.sub(r"[ぁ-ゖァ-ヺ一-龯。、]", "x", text)
        return len(compact.encode("utf-8")) + 16

    # テンプレート用の余白と画像消費分を確保し、元投稿・今回の質問を保護
    remaining = context - output - 128 - (image_count * IMAGE_TOKEN_BUDGET) - sum(map(cost, messages))
    if remaining >= 0:
        return messages
    history = messages[2:-1]
    while remaining < 0 and history:
        remaining += cost(history.pop(0))
        if history and history[0]["role"] == "assistant":
            remaining += cost(history.pop(0))
    notice = "一部の古い会話は省略されています。欠けた内容を推測しないでください。"
    system = dict(messages[0], content=messages[0]["content"] + notice)
    if len(messages) <= 3 or remaining < cost(system) - cost(messages[0]):
        raise ValueError("入力と出力の合計がコンテキスト上限を超えます")
    return [system, messages[1], *history, messages[-1]]


def aggregate_metrics(attempts):
    totals = {"done_reason": attempts[-1]["done_reason"]}
    for key in ("total_duration", "load_duration", "prompt_eval_duration",
                "eval_duration", "prompt_eval_count", "eval_count"):
        values = [attempt[key] for attempt in attempts]
        totals[key] = sum(values) if None not in values else None
    return totals


def fetch_job_images(api, job):
    """元投稿・親投稿の添付画像をメモリ上だけで取得し、Base64文字列の配列で返す。"""
    if api is None:
        return []
    encoded = []
    for post_key in ("targetPost", "parentPost"):
        post = job.get(post_key)
        if not isinstance(post, dict):
            continue
        for image in post.get("images") or []:
            raw = api.fetch_image(job["jobId"], image["id"])
            encoded.append(base64.b64encode(raw).decode("ascii"))
    return encoded


def generate_explanation(job, *, model, ollama_url, timeout, mode="auto", stats=False,
                         think=None, image_fetcher=None):
    mode = resolve_job_mode(job, mode)
    if think is None:
        # 思考対応モデルは通常無効化し、推論や厳密制約が必要な依頼のみ有効化
        # 配布元の名前空間を除き、GGUFのリポジトリ名も系列名として判定
        model_name = model.rsplit("/", 1)[-1].lower()
        if re.match(r"^(?:qwen3(?:\.5)?|gemma4)(?:$|[:-])", model_name):
            think = requires_thinking(job, mode)

    messages = messages_for_mode(job, mode)
    target_body = job["targetPost"].get("body") or ""
    num_predict = output_limit(mode, target_body, think)
    images_b64 = image_fetcher(job) if image_fetcher is not None else []
    settings = {"num_ctx": int(os.getenv("OLLAMA_NUM_CTX", "4096")), "num_predict": num_predict,
                "temperature": 0.2, "repeat_penalty": 1.1, "think": think,
                "mode": mode, "timeout": timeout, "image_count": len(images_b64)}
    fitted = fit_context(messages, settings["num_ctx"], num_predict, image_count=len(images_b64))
    settings["omitted_history"] = len(messages) - len(fitted)
    messages = fitted
    with evaluation_record(job, model, messages, settings) as record:
        deadline = time.monotonic() + timeout
        attempts = []
        record["attempts"] = attempts
        for attempt in range(2):
            result = generate(attach_images(messages, images_b64), model=model, base_url=ollama_url,
                              timeout=timeout, num_predict=num_predict,
                              temperature=0.2, repeat_penalty=1.1, think=think,
                              allow_empty_on_limit=True)
            metrics = {key: result.get(key) for key in (
                "done_reason", "total_duration", "load_duration",
                "prompt_eval_duration", "eval_duration", "prompt_eval_count", "eval_count",
            )}
            attempts.append(dict(metrics, num_predict=num_predict))
            record["metrics"] = aggregate_metrics(attempts)
            if result.get("done_reason") != "length":
                break

            if attempt:
                raise ValueError("生成が上限で途中終了しました")
            # 再入力時間を見込み、残り時間と初回の生成速度から再試行の上限を算出
            timeout = deadline - time.monotonic()
            seconds = timeout - (metrics["prompt_eval_duration"] or 0) / 1e9 - 2
            speed = 20
            if metrics["eval_duration"] and metrics["eval_count"]:
                speed = min(speed, metrics["eval_count"] * 1e9 / metrics["eval_duration"])
            affordable = int(seconds * speed)
            # 思考ありでは通常の追加質問と同等以上の枠を確保
            if affordable < (1024 if think else 256):
                raise ValueError("生成が上限で途中終了しました")
            num_predict = min(num_predict, affordable)
            instruction = "結論と根拠を優先し、重複を省いて完結してください。"
            if mode not in ("explain", "general_topic"):
                instruction += "質問で指定された形式、行数、項目数を厳守してください。"
            if think:
                instruction += "思考を短くし、回答本文のための余裕を確保してください。"
            messages = [dict(messages[0], content=messages[0]["content"] + instruction), *messages[1:]]
            messages = fit_context(messages, settings["num_ctx"], num_predict, image_count=len(images_b64))
            record["retry_messages"] = messages
        body = result["message"]["content"].strip()
        if mode == "followup" and re.search(r"JSON(?:形式)?(?:だけ|のみ)", job.get("question", ""), re.I):
            fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", body, re.I | re.S)
            if fenced:
                candidate = fenced.group(1).strip()
                try:
                    json.loads(candidate)
                except ValueError:
                    pass
                else:
                    body = candidate
        record["answer"] = body
    explanation = {"status": "succeeded", "body": body}
    if stats:
        # 投稿本文や生成本文を含めず、測定情報だけを返却
        explanation["stats"] = {
            "model": result.get("model", model),
            "mode": mode,
            **record["metrics"],
            "attempt_count": len(attempts),
        }
    return explanation


def process_one(api, job, *, model, ollama_url, timeout, fixed_response=None, sleep=time.sleep):
    """1ジョブを処理し、結果を最大3回送信する。送信不能なら例外で停止する。"""
    expires = datetime.fromisoformat(job["leaseExpiresAt"].replace("Z", "+00:00"))
    lease_seconds = (expires - datetime.now(timezone.utc)).total_seconds()
    if lease_seconds <= 0:
        return
    timeout = min(timeout, lease_seconds)
    try:
        result = (
            {"status": "succeeded", "body": fixed_response}
            if fixed_response is not None
            else generate_explanation(
                job, model=model, ollama_url=ollama_url, timeout=timeout,
                image_fetcher=lambda current: fetch_job_images(api, current),
            )
        )
        if not result["body"].strip():
            raise ValueError("生成本文が空です")
    except (ApiError, urllib.error.URLError, TimeoutError, ValueError, KeyError) as error:
        # 既知の固定メッセージだけを記録し、入力や接続情報の混入を防止
        safe_reasons = {
            "応答がJSONオブジェクトではありません": "invalid_response",
            "回答本文の形式が不正です": "invalid_content",
            "回答本文が空です": "empty_content",
            "生成が完了していません": "incomplete_generation",
            "生成が上限で途中終了しました": "output_limit",
            "入力と出力の合計がコンテキスト上限を超えます": "context_limit",
            "生成本文が空です": "empty_content",
        }
        reason = "generation_error"
        if isinstance(error, ApiError):
            reason = "image_fetch_error"
        elif isinstance(error, TimeoutError):
            reason = "timeout"
        elif isinstance(error, urllib.error.URLError):
            reason = "connection_error"
        elif type(error) is ValueError:
            reason = safe_reasons.get(str(error), "invalid_response")
        elif isinstance(error, KeyError):
            reason = "missing_field"
        print(f"生成失敗: {type(error).__name__} reason={reason}", file=sys.stderr)
        result = {"status": "failed", "errorCode": "generation_failed"}
    for attempt in range(3):
        if datetime.now(timezone.utc) >= expires:
            print("リース期限切れのため結果を送信しません", file=sys.stderr)
            return
        try:
            api.submit(job, result)
            return
        except ApiError:
            if attempt == 2:
                raise
            sleep(1)


def main(argv=None):
    parser = argparse.ArgumentParser(description="解説ジョブを1件ずつ処理する")
    parser.add_argument("--once", action="store_true", help="取得を1回だけ試す")
    parser.add_argument("--fixed-response", help="API疎通確認用の固定文")
    parser.add_argument("--model", default=os.getenv("OLLAMA_MODEL", "gemma3:4b"))
    parser.add_argument("--ollama-url", default=os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--poll-interval", type=float, default=3)
    parser.add_argument("--timeout", type=float, default=90)
    args = parser.parse_args(argv)
    if not 0 < args.poll_interval <= 60 or not 0 < args.timeout <= 120:
        parser.error("ポーリング間隔とタイムアウトを確認してください")
    try:
        api = WorkerApi(os.getenv("CHABOT_API_URL", ""), os.getenv("WORKER_TOKEN", ""))
        while True:
            try:
                job = api.claim()
                if job is not None:
                    process_one(api, job, model=args.model, ollama_url=args.ollama_url,
                                timeout=args.timeout, fixed_response=args.fixed_response)
                    print(f"ジョブ処理終了: {job['jobId']}")
                if args.once:
                    return 0
                if job is None:
                    time.sleep(args.poll_interval)
            except ApiError as error:
                print(f"APIエラー: {error}", file=sys.stderr)
                return 1
    except (ValueError, KeyboardInterrupt) as error:
        print(f"ワーカー停止: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
