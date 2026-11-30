"""解説ジョブを取得し、Ollamaの完成結果をAPIへ返す。"""

import argparse
from datetime import datetime, timezone
import os
import sys
import time
import urllib.error

from ..model.ollama import generate
from ..model.prompts import build_messages, resolve_mode
from .api import ApiError, WorkerApi


def generate_explanation(job, *, model, ollama_url, timeout, mode="auto", stats=False,
                         think=None):
    mode = resolve_mode(job["targetPost"]["body"], mode)
    if think is None:
        # Qwen3系は思考文が出力枠を消費して本文が空になる事例があるため通常は無効化
        think = False if model.startswith(("qwen3:", "qwen3.5:")) else None

    result = generate(build_messages(job, mode), model=model, base_url=ollama_url,
                      timeout=timeout,
                      num_predict=550 if mode == "evaluate" else 350,
                      temperature=0.2, repeat_penalty=1.1,
                      think=think)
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
        print(f"生成失敗: {type(error).__name__}", file=sys.stderr)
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
