"""解説ジョブを取得し、Ollamaの完成結果をAPIへ返す。"""

import argparse
from datetime import datetime, timezone
import os
import re
import sys
import time
import urllib.error

from ..model.ollama import generate
from ..model.prompts import messages_for_mode, requires_thinking, resolve_job_mode
from .api import ApiError, WorkerApi
from .evaluation_log import evaluation_record


def generate_explanation(job, *, model, ollama_url, timeout, mode="auto", stats=False,
                         think=None):
    mode = resolve_job_mode(job, mode)
    if think is None:
        # 思考対応モデルは通常無効化し、推論や厳密制約が必要な依頼のみ有効化
        # 配布元の名前空間を除き、GGUFのリポジトリ名も系列名として判定
        model_name = model.rsplit("/", 1)[-1].lower()
        if re.match(r"^(?:qwen3(?:\.5)?|gemma4)(?:$|[:-])", model_name):
            think = requires_thinking(job, mode)

    messages = messages_for_mode(job, mode)
    # 思考出力もnum_predictを消費するため、有効時は本文用の枠を確保
    if think is True:
        num_predict = 2048
    else:
        num_predict = 350 if mode == "explain" else 550
    settings = {"num_ctx": 4096, "num_predict": num_predict,
                "temperature": 0.2, "repeat_penalty": 1.1, "think": think,
                "mode": mode, "timeout": timeout}
    with evaluation_record(job, model, messages, settings) as record:
        result = generate(messages, model=model, base_url=ollama_url,
                          timeout=timeout, num_predict=settings["num_predict"],
                          temperature=0.2, repeat_penalty=1.1, think=think)
        record["answer"] = result["message"]["content"]
        record["metrics"] = {
            key: result.get(key) for key in (
                "done_reason", "total_duration", "load_duration",
                "prompt_eval_duration", "eval_duration", "prompt_eval_count", "eval_count",
            )
        }
        if result.get("done_reason") == "length":
            raise ValueError("生成が上限で途中終了しました")
        body = result["message"]["content"].strip()
    explanation = {"status": "succeeded", "body": body}
    if stats:
        # 投稿本文や生成本文を含めず、測定情報だけを返却
        explanation["stats"] = {
            "model": result.get("model", model),
            "mode": mode,
            "done_reason": result.get("done_reason"),
            "total_duration": result.get("total_duration"),
            "load_duration": result.get("load_duration"),
            "prompt_eval_count": result.get("prompt_eval_count"),
            "eval_count": result.get("eval_count"),
        }
    return explanation


def process_one(api, job, *, model, ollama_url, timeout, fixed_response=None, sleep=time.sleep):
    """1ジョブを処理し、結果を最大3回送信する。送信不能なら例外で停止する。"""
    expires = datetime.fromisoformat(job["leaseExpiresAt"].replace("Z", "+00:00"))
    if datetime.now(timezone.utc) >= expires:
        return
    try:
        result = (
            {"status": "succeeded", "body": fixed_response}
            if fixed_response is not None
            else generate_explanation(job, model=model, ollama_url=ollama_url, timeout=timeout)
        )
        if not result["body"].strip():
            raise ValueError("生成本文が空です")
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as error:
        # 既知の固定メッセージだけを記録し、入力や接続情報の混入を防止
        safe_reasons = {
            "応答がJSONオブジェクトではありません": "invalid_response",
            "回答本文の形式が不正です": "invalid_content",
            "回答本文が空です": "empty_content",
            "生成が完了していません": "incomplete_generation",
            "生成が上限で途中終了しました": "output_limit",
            "生成本文が空です": "empty_content",
        }
        reason = "generation_error"
        if isinstance(error, TimeoutError):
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
