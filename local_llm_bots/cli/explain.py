"""投稿の解説文をローカルで試すCLI。"""

import argparse
import json
import sys
import urllib.error

from ..model.ollama import configured_model, configured_url
from ..worker.runner import generate_explanation


def main(argv=None):
    parser = argparse.ArgumentParser(description="投稿をOllamaで解説する")
    parser.add_argument("message", help="解説する投稿本文")
    parser.add_argument("--parent", help="必要な場合だけ親投稿の本文を指定")
    parser.add_argument("--model", default=configured_model())
    parser.add_argument("--ollama-url", default=configured_url())
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--stats", action="store_true", help="測定情報を標準エラーへ表示（時間はナノ秒）")
    parser.add_argument("--mode", choices=("auto", "explain", "evaluate"), default="auto",
                        help="自動判定、投稿解説、対象評価を選択")
    args = parser.parse_args(argv)
    if not args.message.strip() or (args.parent is not None and not args.parent.strip()):
        parser.error("空でない投稿本文を指定してください")
    if not 0 < args.timeout <= 120:
        parser.error("--timeout は0より大きく120秒以下にしてください")
    job = {
        "parentPost": {"id": 1, "body": args.parent} if args.parent else None,
        "targetPost": {"id": 2, "body": args.message},
    }
    try:
        result = generate_explanation(
            job, model=args.model, ollama_url=args.ollama_url, timeout=args.timeout,
            mode=args.mode, stats=args.stats
        )
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        print(f"解説の生成に失敗しました: {error}", file=sys.stderr)
        return 1
    print(result["body"])
    if args.stats:
        print(json.dumps(result["stats"], ensure_ascii=False), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
